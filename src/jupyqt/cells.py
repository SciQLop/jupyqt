"""Running cells for the host application, and the outputs they leave in a notebook."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from jupyqt.kernel.execution import run_cell
from jupyqt.kernel.output import CellOutput

if TYPE_CHECKING:
    import concurrent.futures
    from collections.abc import Callable

    from jupyqt.kernel.thread import KernelThread


@dataclass(frozen=True)
class CellResult:
    """What a cell run by the host application gave.

    *outputs* are notebook outputs (https://nbformat.readthedocs.io), *error* is
    ``"ZeroDivisionError: division by zero"`` or None.
    """

    outputs: list[dict[str, Any]]
    error: str | None
    execution_count: int

    @property
    def success(self) -> bool:
        """Whether the cell ended without an error."""
        return self.error is None


class NotebookOutputs:
    """Turns a cell's iopub messages into the outputs a notebook stores.

    Each message makes a new list, so the one from before can be compared with it.
    """

    def __init__(self) -> None:
        """Start with a cell that has shown nothing."""
        self.outputs: list[dict[str, Any]] = []
        self._display_ids: list[str | None] = []  # of each output
        self._clear_before_next = False

    def add(self, msg_type: str, content: dict[str, Any]) -> None:
        """Apply one message."""
        if msg_type == "update_display_data":
            self._update(content)
            return
        if msg_type == "clear_output":
            self._clear_before_next = content["wait"]
            if not content["wait"]:
                self._clear()
            return
        if self._clear_before_next:
            self._clear()
        last = self.outputs[-1] if self.outputs else {}
        if msg_type == "stream" and last.get("output_type") == "stream" and last["name"] == content["name"]:
            self.outputs = [*self.outputs[:-1], {**last, "text": last["text"] + content["text"]}]
            return
        output = {"output_type": msg_type, **{k: v for k, v in content.items() if k != "transient"}}
        self.outputs = [*self.outputs, output]
        self._display_ids = [*self._display_ids, content.get("transient", {}).get("display_id")]

    def _clear(self) -> None:
        self._clear_before_next = False
        self.outputs, self._display_ids = [], []

    def _update(self, content: dict[str, Any]) -> None:
        shown = {"data": content["data"], "metadata": content["metadata"]}
        display_id = content["transient"].get("display_id")
        self.outputs = [
            {**output, **shown} if display_id is not None and its_id == display_id else output
            for output, its_id in zip(self.outputs, self._display_ids, strict=True)
        ]


class CellRunner:
    """Runs the host application's cells on the kernel thread, in turn with the notebooks' cells."""

    def __init__(self, kernel_thread: KernelThread) -> None:
        """Cells run in *kernel_thread*'s shell."""
        self._kernel_thread = kernel_thread
        self._counter = itertools.count(1)

    def submit(
        self,
        code: str,
        on_start: Callable[[], None] | None = None,
        on_message: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> concurrent.futures.Future[CellResult]:
        """Run *code* without waiting for it. Both callbacks are called from the kernel's side, not the caller's."""
        execution_count = next(self._counter)
        shown = NotebookOutputs()

        def publish(msg_type: str, content: dict[str, Any]) -> None:
            shown.add(msg_type, content)
            if on_message is not None:
                on_message(msg_type, content)

        async def run() -> CellResult:
            if on_start is not None:
                on_start()
            output = CellOutput(publish, execution_count)
            execution = await run_cell(self._kernel_thread.shell, code, output, store_history=False)
            error = execution.error
            return CellResult(
                outputs=shown.outputs,
                error=None if error is None else f"{error['ename']}: {error['evalue']}",
                execution_count=execution_count,
            )

        return self._kernel_thread.submit(run())
