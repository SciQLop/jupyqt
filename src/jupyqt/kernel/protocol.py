"""Jupyter wire protocol handler for jupyqt.

Dispatches incoming Jupyter messages to handlers and publishes
results/output on the iopub channel. When a KernelThread is provided,
cells run there. Without one (unit tests), they run in the current thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import sys
import threading
from typing import TYPE_CHECKING, Any

import anyio
import anyio.lowlevel
import anyio.to_thread
from IPython.core.completer import provisionalcompleter
from IPython.utils.tokenutil import token_at_cursor

from jupyqt.kernel.comm import CommManager, get_comm_manager, set_current_kernel
from jupyqt.kernel.execution import run_cell
from jupyqt.kernel.messages import (
    create_message,
    deserialize_message,
    feed_identities,
    serialize_message,
)
from jupyqt.kernel.output import CellOutput

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable

    from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
    from IPython.core.interactiveshell import InteractiveShell

    from jupyqt.kernel.thread import KernelThread


def _get_version() -> str:
    try:
        from importlib.metadata import version  # noqa: PLC0415
        return version("jupyqt")
    except Exception:  # noqa: BLE001
        return "0.0.0"


# An interrupt reaches a thread only between two steps of Python code, never inside a wait.
_INTERRUPTIBLE_WAIT_S = 0.1


class KernelProtocol:
    """Handles Jupyter wire protocol messages using an InteractiveShell."""

    def __init__(
        self,
        shell: InteractiveShell,
        key: str = "0",
        kernel_thread: KernelThread | None = None,
    ) -> None:
        """Set up the protocol handler with the given shell and optional kernel thread."""
        self._shell = shell
        self._key = key
        self._kernel_thread = kernel_thread
        # Control-path ops (complete/inspect/is_complete) share the single
        # kernel thread with cell execution. If a long synchronous cell keeps
        # it busy past this deadline, those ops give up gracefully instead of
        # blocking forever — see _run_on_shell.
        self._control_timeout = 30.0
        self._execution_count = 0
        self._server_loop: asyncio.AbstractEventLoop | None = None
        self._comm_manager: CommManager = get_comm_manager()
        self._iopub_send: MemoryObjectSendStream[list[bytes]]
        self._iopub_recv: MemoryObjectReceiveStream[list[bytes]]
        self._iopub_send, self._iopub_recv = anyio.create_memory_object_stream[list[bytes]](
            max_buffer_size=math.inf,
        )
        self._stdin_send: MemoryObjectSendStream[list[bytes]]
        self._stdin_recv: MemoryObjectReceiveStream[list[bytes]]
        self._stdin_send, self._stdin_recv = anyio.create_memory_object_stream[list[bytes]](
            max_buffer_size=math.inf,
        )
        self._stdin_reply_event = threading.Event()
        self._stdin_reply_value: str = ""
        self._handlers = {
            "kernel_info_request": self._handle_kernel_info,
            "execute_request": self._handle_execute,
            "complete_request": self._handle_complete,
            "inspect_request": self._handle_inspect,
            "is_complete_request": self._handle_is_complete,
            "shutdown_request": self._handle_shutdown,
            "history_request": self._handle_history,
            "comm_info_request": self._handle_comm_info,
            "comm_open": self._handle_comm_open,
            "comm_msg": self._handle_comm_msg,
            "comm_close": self._handle_comm_close,
        }

    @property
    def iopub_receive(self) -> MemoryObjectReceiveStream[list[bytes]]:
        """Stream of serialized iopub messages produced by this protocol."""
        return self._iopub_recv

    @property
    def stdin_receive(self) -> MemoryObjectReceiveStream[list[bytes]]:
        """Stream of serialized stdin request messages (input_request)."""
        return self._stdin_recv

    def supply_stdin_reply(self, value: str) -> None:
        """Provide a reply to a pending input_request (called from stdin channel)."""
        self._stdin_reply_value = value
        self._stdin_reply_event.set()

    async def handle_message(self, channel: str, raw_msg: list[bytes]) -> list[bytes] | None:  # noqa: ARG002
        """Deserialize, dispatch, and serialize a Jupyter wire protocol message."""
        self._server_loop = asyncio.get_running_loop()
        _, parts = feed_identities(raw_msg)
        msg = deserialize_message(parts)
        set_current_kernel(self.publish, msg)
        msg_type = msg["msg_type"]
        handler = self._handlers.get(msg_type)
        if handler is None:
            reply = create_message(
                msg_type.replace("_request", "_reply"),
                parent=msg,
                content={
                    "status": "error",
                    "ename": "NotImplementedError",
                    "evalue": f"Unknown: {msg_type}",
                    "traceback": [],
                },
            )
            return serialize_message(reply, self._key)
        self._publish_status("busy", msg)
        try:
            reply = await handler(msg)
        except Exception as e:  # a handler fault must not crash dispatch
            log.exception("kernel handler for %s failed", msg_type)
            reply = create_message(
                msg_type.replace("_request", "_reply"),
                parent=msg,
                content={
                    "status": "error",
                    "ename": type(e).__name__,
                    "evalue": str(e),
                    "traceback": [],
                },
            )
        finally:
            self._publish_status("idle", msg)
            await anyio.lowlevel.checkpoint()  # the messages above leave on the loop's next turn
        if reply is None:
            return None
        return serialize_message(reply, self._key)

    def _raw_input(self, prompt: str = "", parent: dict[str, Any] | None = None, *, password: bool = False) -> str:
        """Send input_request on stdin and block until reply arrives.

        Called from the kernel thread (via patched builtins.input) so it must
        use thread-safe synchronisation, not async.
        """
        parent = parent or {}
        msg = create_message(
            "input_request",
            parent=parent,
            content={"prompt": prompt, "password": password},
        )
        self._stdin_reply_event.clear()
        self._send(self._stdin_send, msg)
        while not self._stdin_reply_event.wait(_INTERRUPTIBLE_WAIT_S):
            pass
        return self._stdin_reply_value

    def _send(self, stream: MemoryObjectSendStream[list[bytes]], msg: dict[str, Any]) -> None:
        """Send *msg* from any thread, in order. Dropped once the kernel is closed.

        anyio's memory streams belong to the server's loop: another thread would
        add the message without waking the reader.
        """
        raw = serialize_message(msg, self._key)

        def send() -> None:
            with contextlib.suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
                stream.send_nowait(raw)

        if self._server_loop is None:
            send()
        else:
            with contextlib.suppress(RuntimeError):  # the server's loop is closed
                self._server_loop.call_soon_threadsafe(send)

    def close(self) -> None:
        """Drop what widgets or threads still send: nobody reads it any more."""
        self._iopub_send.close()
        self._stdin_send.close()

    def publish(
        self,
        msg_type: str,
        content: dict[str, Any],
        parent: dict[str, Any],
        metadata: dict[str, Any] | None = None,
        buffers: list[bytes] | None = None,
    ) -> None:
        """Publish a message on iopub, from any thread."""
        msg = create_message(msg_type, parent=parent, content=content, metadata=metadata, buffers=buffers)
        self._send(self._iopub_send, msg)

    def _publish_status(self, status: str, parent: dict[str, Any]) -> None:
        self.publish("status", {"execution_state": status}, parent)

    async def _handle_kernel_info(self, msg: dict[str, Any]) -> dict[str, Any]:
        return create_message(
            "kernel_info_reply",
            parent=msg,
            content={
                "status": "ok",
                "protocol_version": "5.4",
                "implementation": "jupyqt",
                "implementation_version": _get_version(),
                "language_info": {
                    "name": "python",
                    "version": sys.version.split()[0],
                    "mimetype": "text/x-python",
                    "file_extension": ".py",
                    "pygments_lexer": "ipython3",
                    "codemirror_mode": {"name": "ipython", "version": 3},
                    "nbconvert_exporter": "python",
                },
                "banner": f"jupyqt kernel (Python {sys.version})",
                "help_links": [],
            },
        )

    async def _handle_execute(self, msg: dict[str, Any]) -> dict[str, Any]:
        content = msg["content"]
        silent = content.get("silent", False)
        if not silent:
            self._execution_count += 1

        def publish(msg_type: str, content: dict[str, Any]) -> None:
            self.publish(msg_type, content, msg)

        def read_line(prompt: str, *, password: bool = False) -> str:
            return self._raw_input(prompt, parent=msg, password=password)

        cell = run_cell(
            self._shell,
            content["code"],
            CellOutput(publish, self._execution_count),
            silent=silent,
            store_history=content.get("store_history", True) and not silent,
            read_line=read_line if content.get("allow_stdin", False) else None,
            user_expressions=content.get("user_expressions"),
        )
        kernel_thread = self._kernel_thread
        if kernel_thread is None:
            execution = await cell
        else:
            execution = await anyio.to_thread.run_sync(kernel_thread.run_coroutine, cell)
        reply = (
            {"status": "ok", "user_expressions": execution.user_expressions}
            if execution.error is None
            else {"status": "error", **execution.error}
        )
        return create_message("execute_reply", parent=msg, content={**reply, "execution_count": self._execution_count})

    async def _run_on_shell(
        self, func: Callable[..., Any], *args: Any, default: Any = None,
    ) -> Any:
        """Run ``func`` on the kernel thread, degrading to ``default`` on timeout.

        Returns ``default`` if the kernel is too busy to service ``func`` within
        ``self._control_timeout``. Used by the control-path handlers (complete/inspect/is_complete), which
        share the single kernel thread with cell execution. A long synchronous
        cell would otherwise make ``run_sync`` time out and raise, crashing the
        dispatch loop; instead we degrade to ``default`` (e.g. no completions).
        """
        kernel_thread = self._kernel_thread
        if kernel_thread is not None:
            try:
                return await anyio.to_thread.run_sync(
                    lambda: kernel_thread.run_sync(func, *args, timeout=self._control_timeout),
                )
            except TimeoutError:
                log.warning(
                    "kernel busy: '%s' skipped (kernel thread did not free within %.0fs)",
                    getattr(func, "__name__", func), self._control_timeout,
                )
                return default
        return func(*args)

    async def _handle_complete(self, msg: dict[str, Any]) -> dict[str, Any]:
        content = msg["content"]
        code = content["code"]
        cursor_pos = content["cursor_pos"]

        def _do_complete() -> tuple[list[str], int]:
            with provisionalcompleter():
                completions = list(self._shell.Completer.completions(code, cursor_pos))
            matches = [c.text for c in completions]
            cursor_start = completions[0].start if completions else cursor_pos
            return matches, cursor_start

        matches, cursor_start = await self._run_on_shell(
            _do_complete, default=([], cursor_pos),
        )
        return create_message(
            "complete_reply",
            parent=msg,
            content={
                "status": "ok",
                "matches": matches,
                "cursor_start": cursor_start,
                "cursor_end": cursor_pos,
                "metadata": {},
            },
        )

    async def _handle_inspect(self, msg: dict[str, Any]) -> dict[str, Any]:
        content = msg["content"]
        name = token_at_cursor(content["code"], content["cursor_pos"])

        def _do_inspect() -> dict[str, Any]:
            try:
                return self._shell.object_inspect_mime(name, detail_level=content.get("detail_level", 0))
            except KeyError:
                return {}

        data = await self._run_on_shell(_do_inspect, default={})
        return create_message(
            "inspect_reply",
            parent=msg,
            content={"status": "ok", "found": bool(data), "data": data, "metadata": {}},
        )

    async def _handle_is_complete(self, msg: dict[str, Any]) -> dict[str, Any]:
        code = msg["content"]["code"]

        def _do_check() -> tuple[str, str]:
            return self._shell.input_transformer_manager.check_complete(code)

        result = await self._run_on_shell(_do_check, default=("unknown", ""))
        status = result[0]
        indent = result[1] if len(result) > 1 else ""
        reply_content = {"status": status}
        if status == "incomplete":
            reply_content["indent"] = indent or ""
        return create_message("is_complete_reply", parent=msg, content=reply_content)

    async def _handle_comm_info(self, msg: dict[str, Any]) -> dict[str, Any]:
        target_name = msg["content"].get("target_name") or None
        return create_message(
            "comm_info_reply",
            parent=msg,
            content={"status": "ok", "comms": self._comm_manager.comm_info(target_name)},
        )

    async def _handle_comm_open(self, msg: dict[str, Any]) -> None:
        await self._run_on_shell(self._comm_manager.handle_comm_open, msg)

    async def _handle_comm_msg(self, msg: dict[str, Any]) -> None:
        await self._run_on_shell(self._comm_manager.handle_comm_msg, msg)

    async def _handle_comm_close(self, msg: dict[str, Any]) -> None:
        await self._run_on_shell(self._comm_manager.handle_comm_close, msg)

    async def _handle_shutdown(self, msg: dict[str, Any]) -> dict[str, Any]:
        restart = msg["content"].get("restart", False)
        return create_message(
            "shutdown_reply",
            parent=msg,
            content={"status": "ok", "restart": restart},
        )

    async def _handle_history(self, msg: dict[str, Any]) -> dict[str, Any]:
        history = await self._run_on_shell(self._read_history, msg["content"], default=[])
        return create_message("history_reply", parent=msg, content={"status": "ok", "history": history})

    def _read_history(self, asked: dict[str, Any]) -> list[tuple]:
        """The ``(session, line, input)`` entries a history_request asks for.

        https://jupyter-client.readthedocs.io/en/stable/messaging.html#history
        """
        manager = self._shell.history_manager
        if manager is None:
            return []
        form = {"raw": asked.get("raw", True), "output": asked.get("output", False)}
        access = asked.get("hist_access_type")
        if access == "tail":
            return list(manager.get_tail(asked["n"], include_latest=True, **form))
        if access == "range":
            return list(manager.get_range(asked.get("session", 0), asked.get("start", 1), asked.get("stop"), **form))
        if access == "search":
            pattern, unique = asked.get("pattern", "*"), asked.get("unique", False)
            return list(manager.search(pattern, n=asked.get("n"), unique=unique, **form))
        return []
