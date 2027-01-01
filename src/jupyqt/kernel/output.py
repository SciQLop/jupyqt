"""What a running cell shows, sent as it comes.

A :class:`CellOutput` turns prints, displays and results into iopub message
contents. :func:`showing_in` makes one current for the code that runs inside it.
"""

from __future__ import annotations

import base64
import contextlib
import io
import sys
import threading
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

# Lab draws each stream message, so a cell printing in a loop would flood it:
# text is sent together at most this often.
FLUSH_EVERY_S = 0.05


def encode_display_data(format_dict: dict[str, Any]) -> dict[str, Any]:
    """Base64-encode bytes values for the Jupyter wire protocol."""
    return {
        mime: base64.b64encode(value).decode("ascii") if isinstance(value, bytes) else value
        for mime, value in format_dict.items()
    }


class CellOutput:
    """Sends one cell's output through *publish*, called with a message type and its content, from any thread."""

    def __init__(self, publish: Callable[[str, dict[str, Any]], None], execution_count: int = 0) -> None:
        """Nothing is sent until the cell shows something."""
        self._publish = publish
        self._execution_count = execution_count
        self._lock = threading.RLock()
        self._text: list[tuple[str, str]] = []
        self.traceback: list[str] | None = None

    def write(self, name: str, text: str) -> None:
        """Add *text* to the stream called *name*, ``stdout`` or ``stderr``."""
        with self._lock:
            if not self._text:
                timer = threading.Timer(FLUSH_EVERY_S, self.flush)
                timer.daemon = True
                timer.start()
            if self._text and self._text[-1][0] == name:
                self._text[-1] = (name, self._text[-1][1] + text)
            else:
                self._text.append((name, text))

    def flush(self) -> None:
        """Send the text written so far."""
        with self._lock:
            text, self._text = self._text, []
            for name, part in text:
                self._publish("stream", {"name": name, "text": part})

    def send(self, msg_type: str, content: dict[str, Any]) -> None:
        """Send a message after the text written before it."""
        with self._lock:
            self.flush()
            self._publish(msg_type, content)

    def display(
        self, data: dict[str, Any], metadata: dict[str, Any], transient: dict[str, Any], *, update: bool,
    ) -> None:
        """Show *data*, or replace what the same ``display_id`` shows."""
        content = {"data": encode_display_data(data), "metadata": metadata, "transient": transient}
        self.send("update_display_data" if update else "display_data", content)

    def result(self, data: dict[str, Any], metadata: dict[str, Any]) -> None:
        """Show the value of the cell's last expression."""
        content = {"execution_count": self._execution_count, "data": encode_display_data(data), "metadata": metadata}
        self.send("execute_result", content)


_current: ContextVar[CellOutput | None] = ContextVar("jupyqt_cell_output", default=None)
_running: list[CellOutput] = []


def current_output() -> CellOutput | None:
    """The output of the cell this code runs in.

    Threads and Qt callbacks belong to no cell: what they show goes to the latest
    cell still running, if any.
    """
    return _current.get() or (_running[-1] if _running else None)


class _Stream(io.TextIOBase):
    """Stands for ``sys.stdout`` or ``sys.stderr`` while cells run; what no cell writes goes to *original*."""

    def __init__(self, name: str, original: Any) -> None:
        self._name = name
        self.original = original

    def write(self, text: str) -> int:
        output = current_output()
        if output is not None and text:
            output.write(self._name, text)
        elif output is None and self.original is not None:
            self.original.write(text)
        return len(text)

    def writable(self) -> bool:
        return True

    def flush(self) -> None:
        """Nothing to do: text is sent on its own shortly after it is written."""


def _install_streams() -> None:
    for name in ("stdout", "stderr"):
        setattr(sys, name, _Stream(name, getattr(sys, name)))


def _remove_streams() -> None:
    """Put the original streams back, unless someone else replaced ours meanwhile."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if isinstance(stream, _Stream):
            setattr(sys, name, stream.original)


@contextlib.contextmanager
def showing_in(output: CellOutput) -> Generator[None]:
    """Send what the code inside shows to *output*. Cells that await may overlap."""
    if not _running:
        _install_streams()
    _running.append(output)
    token = _current.set(output)
    try:
        yield
    finally:
        _current.reset(token)
        _running.remove(output)
        if not _running:
            _remove_streams()
        output.flush()
