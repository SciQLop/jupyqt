"""Manages jupyverse server lifecycle in a background thread."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import socket
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from IPython.core.interactiveshell import InteractiveShell

    from jupyqt.kernel.thread import KernelThread
    from jupyqt.server.collaboration import Rooms


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


log = logging.getLogger(__name__)

# Modules replaced by jupyqt's own implementations: the in-process kernel
# (jupyqt_kernel) supersedes kernel_subprocess, and JupyQtContentsModule
# supersedes contents. nbconvert is kept so JupyterLab's "Save and Export
# Notebook As" menu can list export formats (the old tornado/SSL import
# crash that forced its removal no longer occurs).
_EXCLUDED_MODULES = frozenset({
    "kernel_subprocess",
    "contents",
})

# Installed by the jupyqt[collaboration] extra, loaded in collaborative mode only.
_COLLABORATION_MODULES = frozenset({"file_id", "yjs", "yrooms", "ystore_sqlite"})


def _collaboration_config(
    data_dir: str, on_ready: Callable[[Rooms], None], notify: Callable[[str], None],
) -> dict[str, dict[str, Any]]:
    """The modules' settings for the collaborative mode.

    The edit history is not worth keeping once the server stops: it is stored
    under file ids, new at each start.
    """
    return {
        "frontend": {"config": {"collaborative": True}},
        "file_id": {"type": "jupyqt.server.file_id:JupyQtFileIdModule"},
        "yrooms": {"type": "jupyqt.server.rooms:JupyQtRoomsModule", "config": {"notify": notify}},
        "ystore_sqlite": {"config": {"db_path": str(Path(data_dir) / "ystore.db")}},
        "jupyqt_collaboration": {
            "type": "jupyqt.server.collaboration:JupyQtCollaborationModule",
            "config": {"on_ready": on_ready},
        },
    }


def _check_collaboration_is_installed(modules: dict[str, Any]) -> None:
    if missing := _COLLABORATION_MODULES - set(modules):
        raise RuntimeError(f"the collaborative mode needs jupyqt[collaboration] (missing: {', '.join(sorted(missing))})")


def _build_config(port: int, collaboration: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build the fps config dict for jupyverse with our kernel and contents modules."""
    from importlib.metadata import entry_points  # noqa: PLC0415

    jupyverse_modules = {
        ep.name: {"type": ep.value}
        for ep in entry_points(group="jupyverse.modules")
        if ep.name not in _EXCLUDED_MODULES
        and (collaboration is not None or ep.name not in _COLLABORATION_MODULES)
    }
    jupyverse_modules["jupyqt_kernel"] = {
        "type": "jupyqt.server.plugin:JupyQtKernelModule",
    }
    jupyverse_modules["contents"] = {
        "type": "jupyqt.server.contents:JupyQtContentsModule",
    }
    jupyverse_modules["jupyqt_kernelspecs"] = {
        "type": "jupyqt.server.kernelspec:JupyQtKernelspecsModule",
    }
    jupyverse_modules["jupyqt_lab"] = {
        "type": "jupyqt.server.lab:JupyQtLabModule",
    }
    if collaboration is not None:
        _check_collaboration_is_installed(jupyverse_modules)
        for name, settings in collaboration.items():
            jupyverse_modules[name] = {**jupyverse_modules.get(name, {}), **settings}
    return {
        "jupyverse": {
            "type": "jupyverse_api.main:JupyverseModule",
            "config": {
                "host": "127.0.0.1",
                "port": port,
            },
            "modules": jupyverse_modules,
        },
    }


def _hand_shell_to_kernel_module(shell: InteractiveShell, kernel_thread: KernelThread | None) -> None:
    """Give the in-process kernel module the shell it runs cells in."""
    from jupyqt.server.plugin import JupyQtKernelModule  # noqa: PLC0415

    if JupyQtKernelModule is None:
        raise RuntimeError("jupyverse is required to run the JupyterLab server")
    JupyQtKernelModule.set_shell(shell, kernel_thread)


class ServerLauncher:
    """Starts and stops a jupyverse server in a background thread."""

    def __init__(
        self,
        shell: InteractiveShell,
        kernel_thread: KernelThread | None = None,
        port: int = 0,
        token: str | None = None,
        cwd: str | None = None,
        *,
        collaborative: bool = False,
        notify: Callable[[str], None] = log.warning,
    ) -> None:
        """Configure the server launcher with shell, optional kernel thread, port, and token.

        *notify* gets messages for the user, on the server's thread.
        """
        self._collaborative = collaborative
        self._notify = notify
        self.rooms: Rooms | None = None
        self._shell = shell
        self._kernel_thread = kernel_thread
        self._port = port if port != 0 else _find_free_port()
        self._token = token or secrets.token_hex(16)
        self._cwd = cwd
        self._thread: threading.Thread | None = None
        self._root_module: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()
        self._error: BaseException | None = None

    @property
    def port(self) -> int:
        """The port on which the jupyverse server is listening."""
        return self._port

    @property
    def token(self) -> str:
        """The authentication token for the jupyverse server."""
        return self._token

    @property
    def url(self) -> str:
        """The full JupyterLab URL including the authentication token."""
        return f"http://localhost:{self._port}/lab?token={self._token}"

    @property
    def is_running(self) -> bool:
        """Whether the server thread is alive and started without error.

        JupyterLab's File > Shut Down exits the whole fps app, so a launcher can
        die without anyone calling stop(). Callers must check this before reusing
        one.
        """
        return (
            self._thread is not None
            and self._thread.is_alive()
            and self._error is None
        )

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        """The server's event loop, None until it runs."""
        return self._loop

    def save_theme(self, theme: str) -> None:
        """Make *theme* the one Lab starts with."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self._port}/lab/api/settings/@jupyterlab/apputils-extension:themes",
            data=json.dumps({"raw": json.dumps({"theme": theme})}).encode(),
            method="PUT",
            headers={"Authorization": f"token {self._token}", "Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(request, timeout=5).close()  # noqa: S310
        except OSError as error:
            log.warning("could not save JupyterLab's theme: %s", error)

    def _receive_rooms(self, rooms: Rooms) -> None:
        self.rooms = rooms

    def start(self) -> None:
        """Launch the server thread and block until the server is ready."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="jupyqt-server")
        self._thread.start()
        if not self._started.wait(timeout=60):
            raise TimeoutError("Server did not start within 60 seconds")
        if self._error is not None:
            raise RuntimeError("Server thread failed to start") from self._error

    def stop(self) -> None:
        """Signal the server to stop and join the server thread."""
        if self._root_module is not None and self._loop is not None:
            with contextlib.suppress(RuntimeError):
                self._loop.call_soon_threadsafe(self._root_module._exit.set)
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None

    def _run(self) -> None:
        """Start jupyverse via fps. Runs in the server thread."""
        prev_cwd = Path.cwd()
        data_dir = tempfile.TemporaryDirectory(prefix="jupyqt-", ignore_cleanup_errors=True)
        try:
            if self._cwd is not None:
                os.chdir(self._cwd)

            _hand_shell_to_kernel_module(self._shell, self._kernel_thread)

            from jupyqt.server.kernelspec import remove_old_jupyqt_kernelspecs  # noqa: PLC0415

            remove_old_jupyqt_kernelspecs()

            import fps  # noqa: PLC0415

            collaboration = (
                _collaboration_config(data_dir.name, self._receive_rooms, self._notify) if self._collaborative else None
            )
            config = _build_config(self._port, collaboration)
            self._root_module = fps.get_root_module(config)
            # Increase timeouts — jupyverse has many modules to prepare
            self._root_module._prepare_timeout = 60
            self._root_module._start_timeout = 60

            # Run the module, signalling _started once the event loop is up
            import anyio  # noqa: PLC0415

            async def _main() -> None:
                self._loop = asyncio.get_running_loop()
                async with self._root_module:
                    self._started.set()
                    await self._root_module._exit.wait()

            anyio.run(_main)
        except BaseException as exc:  # noqa: BLE001
            self._error = exc
            self._started.set()
        finally:
            os.chdir(prev_cwd)
            data_dir.cleanup()
