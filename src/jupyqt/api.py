"""Public API for jupyqt — embed JupyterLab in PySide6 applications."""

from __future__ import annotations

import json
import logging
import threading
from typing import TYPE_CHECKING, Any

from jupyqt.cells import CellRunner
from jupyqt.kernel.shell import create_shell
from jupyqt.kernel.thread import KernelThread
from jupyqt.qt.proxy import MainThreadInvoker, QtProxy

if TYPE_CHECKING:
    import concurrent.futures
    from collections.abc import Callable

    from IPython.core.interactiveshell import InteractiveShell

    from jupyqt.cells import CellResult
    from jupyqt.live_notebook import Collaborator, LiveNotebook
    from jupyqt.server.contents import NotebookHooks
    from jupyqt.server.launcher import ServerLauncher


log = logging.getLogger(__name__)


class EmbeddedJupyter:
    """Batteries-included JupyterLab embedding for PySide6 apps.

    Usage::

        jupyter = EmbeddedJupyter()
        jupyter.shell.push({"my_data": data})
        jupyter.start()                      # starts kernel only
        layout.addWidget(jupyter.widget())    # starts server on first call
    """

    def __init__(self, *, collaborative: bool = False) -> None:
        """Create a new EmbeddedJupyter instance with a kernel and invoker.

        *collaborative* lets the application edit notebooks live, next to the user
        (see :meth:`open_notebook`). It needs the ``jupyqt[collaboration]`` extra.
        """
        self._collaborative = collaborative
        self._theme: str | None = None
        self._shell = create_shell()
        self._kernel_thread = KernelThread(self._shell)
        self._cells = CellRunner(self._kernel_thread)
        self._invoker = MainThreadInvoker()
        self._launcher = None
        self._widget = None
        self._port = 0
        self._cwd: str | None = None
        self._started = False
        self._setup_extensions()

    def _setup_extensions(self) -> None:
        """Configure optional integrations (matplotlib Qt backend, comm/widgets)."""
        try:
            from jupyqt.matplotlib.backend import set_invoker  # noqa: PLC0415
            set_invoker(self._invoker)
        except ImportError:
            pass
        from jupyqt.kernel.comm import install as install_comm  # noqa: PLC0415
        install_comm()

    @property
    def shell(self) -> InteractiveShell:
        """The underlying IPython interactive shell."""
        return self._shell

    @property
    def kernel_thread(self) -> KernelThread:
        """The background KernelThread that owns the shell after start()."""
        return self._kernel_thread

    @property
    def notebook_hooks(self) -> NotebookHooks:
        """Callbacks the server runs when a notebook is saved or opened.

        Register with ``notebook_hooks.add_save_hook(fn)`` (``fn(path, nb) -> nb``)
        or ``notebook_hooks.add_open_hook(fn)`` (``fn(path, nb)``). Hooks run in
        the server thread, not the Qt main thread.
        """
        from jupyqt.server.contents import NOTEBOOK_HOOKS  # noqa: PLC0415
        return NOTEBOOK_HOOKS

    @property
    def invoker(self) -> MainThreadInvoker:
        """Calls a function on the Qt main thread, from any thread, and returns its result."""
        return self._invoker

    def run_cell(
        self, code: str, on_start: Callable[[], None] | None = None,
    ) -> concurrent.futures.Future[CellResult]:
        """Run *code* in the notebooks' kernel, without waiting for it.

        *on_start* is called on the kernel thread once the cells before this one are done.
        """
        return self._cells.submit(code, on_start)

    def interrupt(self) -> None:
        """Stop the running cell, whoever started it; does nothing when none runs."""
        self._kernel_thread.interrupt()

    def push(self, variables: dict[str, Any]) -> None:
        """Thread-safe variable injection into the kernel namespace."""
        self._kernel_thread.push(variables)

    def wrap_qt(self, obj: Any) -> QtProxy:
        """Wrap a QObject so it can be safely accessed from the kernel thread."""
        return QtProxy(obj, self._invoker)

    def _ensure_server(self) -> ServerLauncher:
        """Return the running jupyverse server, starting or replacing a dead one.

        JupyterLab's File > Shut Down exits the fps app and ends the server
        thread. Reusing that launcher would leave the panel pointing at a closed
        port with no way back, so a dead one is joined and replaced.
        """
        if self._launcher is not None:
            if self._launcher.is_running:
                return self._launcher
            self._launcher.stop()
            self._launcher = None
        if not self._started:
            raise RuntimeError("Call start() before requesting widget or browser")
        from jupyqt.server.launcher import ServerLauncher  # noqa: PLC0415
        launcher = ServerLauncher(
            self._shell, self._kernel_thread, port=self._port, cwd=self._cwd, collaborative=self._collaborative,
            notify=self._notify_in_lab,
        )
        launcher.start()
        if self._theme is not None:
            launcher.save_theme(self._theme)
        self._launcher = launcher
        return launcher

    def widget(self) -> Any:
        """Return the JupyterLab QWidget, starting or relaunching the server if needed.

        Navigates back to Lab only when the view isn't already there — after a
        server restart (new port) or after Lab's File > Log Out sent it to
        /logout. Reloading unconditionally would throw away the running Lab's
        state every time the panel is re-shown.
        """
        lab_url = self._ensure_server().url
        widget = self._lab_widget()
        if not widget.is_on(lab_url.split("?")[0]):
            widget.load(lab_url)
        return widget

    def open_file(self, path: str) -> Any:
        """Open *path*, relative to the server's root directory, in the embedded Lab.

        Notebooks open as notebooks, other files with Lab's default viewer. A
        running Lab opens the file without reloading; otherwise Lab is loaded
        straight on that file. Returns the JupyterLab QWidget, as widget() does.
        """
        lab_url = self._ensure_server().url
        widget = self._lab_widget()
        widget.open_file(path, lab_url)
        return widget

    def open_notebook(self, path: str, collaborator: Collaborator | None = None) -> LiveNotebook:
        """Edit the notebook at *path*, relative to the server's root, live with the user.

        Lab shows *collaborator*, if given, among the people working on it. Needs
        ``EmbeddedJupyter(collaborative=True)``.
        """
        if not self._collaborative:
            raise RuntimeError("open_notebook() needs EmbeddedJupyter(collaborative=True)")
        launcher = self._ensure_server()
        if launcher.rooms is None or launcher.loop is None:
            raise RuntimeError("the server has no shared notebooks")
        from jupyqt.live_notebook import LiveNotebook  # noqa: PLC0415
        return LiveNotebook(path, launcher.rooms, launcher.loop, self._cells, collaborator)

    def run_in_lab(self, script: str, answer: Callable[[Any], None] | None = None) -> None:
        """Run JavaScript in Lab's page; *answer* gets its value, None when Lab was never shown.

        Lab's application object is ``window.jupyterapp`` once Lab has started.
        """
        if self._widget is not None:
            self._widget.run_javascript(script, answer)
        elif answer is not None:
            answer(None)

    def _notify_in_lab(self, message: str) -> None:
        """Show a message that stays until the user closes it. From any thread, without waiting for the main one."""
        log.warning(message)
        options = json.dumps({"message": message, "type": "warning", "options": {"autoClose": False}})
        script = f"window.jupyterapp?.commands.execute('apputils:notify', {options}); true"
        threading.Thread(target=self._invoker, args=(self.run_in_lab, script), daemon=True).start()

    def set_theme(self, theme: str) -> None:
        """Use a Lab theme, e.g. ``"JupyterLab Dark"``, now and at each start of the server."""
        self._theme = theme
        if self._launcher is not None and self._launcher.is_running:
            self._launcher.save_theme(theme)
        if self._widget is not None:
            self._widget.set_theme(theme)

    def _lab_widget(self) -> Any:
        """Return the widget, creating it if needed, without navigating it."""
        if self._widget is None:
            from jupyqt.qt.widget import JupyterLabWidget  # noqa: PLC0415
            self._widget = JupyterLabWidget()
        return self._widget

    def open_in_browser(self) -> None:
        """Open the JupyterLab URL in the system default browser."""
        lab_url = self._ensure_server().url
        from PySide6.QtCore import QUrl  # noqa: PLC0415
        from PySide6.QtGui import QDesktopServices  # noqa: PLC0415
        QDesktopServices.openUrl(QUrl(lab_url))

    def start(self, port: int = 0, cwd: str | None = None) -> None:
        """Start the kernel thread. The server starts lazily on first widget()/open_in_browser()."""
        self._port = port
        self._cwd = cwd
        self._kernel_thread.start()
        self._started = True

    def shutdown(self) -> None:
        """Stop the server and kernel thread, releasing resources."""
        if self._launcher is not None:
            self._launcher.stop()
            self._launcher = None
        self._kernel_thread.stop()
        self._started = False
