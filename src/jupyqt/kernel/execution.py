"""Runs one cell in the shell, for a notebook or for the host application."""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import getpass
import sys
import traceback
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from jupyqt.kernel.output import CellOutput, showing_in

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from IPython.core.interactiveshell import InteractiveShell


@dataclass(frozen=True)
class Execution:
    """How a cell ended. *error* is the content of its ``error`` message, None if it went well."""

    error: dict[str, Any] | None = None
    user_expressions: dict[str, Any] = field(default_factory=dict)


def _transform_cell(shell: Any, code: str) -> tuple[str, Any]:
    """Pre-transform a cell for ``run_cell_async``.

    IPython 9.16 removed the implicit ``transform_cell`` call (deprecated since
    7.17) and raises ``TypeError`` when ``transformed_cell`` is None. A failing
    transform (e.g. a syntax error in a magic) is reported through
    ``preprocessing_exc_tuple`` rather than propagating out of the kernel.
    """
    try:
        return shell.transform_cell(code), None
    except Exception:  # noqa: BLE001
        return code, sys.exc_info()


_read_line: ContextVar[Callable[..., str] | None] = ContextVar("read_line", default=None)
_terminal_getpass = getpass.getpass


def _ask_password(prompt: str = "Password: ", stream: Any = None, **options: Any) -> str:
    """Ask in the running cell's notebook. Cells may keep this function, so it looks up who asks each time."""
    read_line = _read_line.get()
    if read_line is None:
        return _terminal_getpass(prompt, stream, **options)
    return read_line(prompt, password=True)


@contextlib.contextmanager
def _answering_input(read_line: Callable[..., str] | None) -> Generator[None]:
    """Let the cell's ``input()`` and ``getpass()`` ask through *read_line*."""
    original = builtins.input
    asking = _read_line.set(read_line)
    if read_line is not None:
        builtins.input = lambda prompt="": read_line(str(prompt))  # ty: ignore[invalid-assignment]
        getpass.getpass = _ask_password  # ty: ignore[invalid-assignment]
    try:
        yield
    finally:
        builtins.input = original
        getpass.getpass = _terminal_getpass
        _read_line.reset(asking)


def _error_content(error: BaseException, shown: list[str] | None) -> dict[str, Any]:
    """*shown* is the traceback IPython made, without its own frames."""
    return {
        "ename": type(error).__name__,
        "evalue": str(error),
        "traceback": shown or traceback.format_exception(type(error), error, error.__traceback__),
    }


@contextlib.contextmanager
def _telling_when_done(shell: InteractiveShell, *, silent: bool) -> Generator[list[Any]]:
    """Trigger IPython's end-of-cell events: matplotlib shows its figures on them.

    ``run_cell`` triggers them, ``run_cell_async`` leaves it to its caller. The
    list takes the cell's result, and stays empty when the cell was interrupted.
    """
    results: list[Any] = []
    try:
        yield results
    finally:
        shell.events.trigger("post_execute")
        if results and not silent:
            shell.events.trigger("post_run_cell", results[0])


async def run_cell(
    shell: InteractiveShell,
    code: str,
    output: CellOutput,
    *,
    silent: bool = False,
    store_history: bool = True,
    read_line: Callable[..., str] | None = None,
    user_expressions: dict[str, str] | None = None,
) -> Execution:
    """Run *code*, sending what it shows to *output* as it comes, then its error if it fails."""
    transformed_cell, preprocessing_exc_tuple = _transform_cell(shell, code)
    expressions: dict[str, Any] = {}
    with showing_in(output):
        try:
            with _answering_input(read_line), _telling_when_done(shell, silent=silent) as done:
                result = await shell.run_cell_async(
                    code,
                    store_history=store_history,
                    silent=silent,
                    transformed_cell=transformed_cell,
                    preprocessing_exc_tuple=preprocessing_exc_tuple,
                )
                done.append(result)
            error = result.error_before_exec or result.error_in_exec
            if error is None:
                expressions = shell.user_expressions(user_expressions or {})
        except (KeyboardInterrupt, asyncio.CancelledError) as interrupted:
            # interrupted outside the user's code, where IPython does not catch it
            error = interrupted
        if error is None and output.traceback:  # shown by a hook or a library, the cell went on
            output.write("stderr", "\n".join(output.traceback) + "\n")
        if error is None:
            return Execution(user_expressions=expressions)
        content = _error_content(error, output.traceback)
        output.send("error", content)
        return Execution(error=content)
