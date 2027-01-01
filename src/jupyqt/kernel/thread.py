"""Background thread for the IPython kernel.

The kernel thread owns the InteractiveShell after start(). It runs an asyncio
event loop for message dispatch and provides thread-safe access methods.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import ctypes
import threading
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from IPython.core.interactiveshell import InteractiveShell

T = TypeVar("T")

# An idle event loop answers in well under a millisecond; one still silent after
# this long is running a cell that computes.
LOOP_ANSWERS_WITHIN_S = 0.1


class KernelThread:
    """Background thread with its own asyncio loop for kernel execution."""

    def __init__(self, shell: InteractiveShell) -> None:
        """Bind the kernel thread to the given IPython shell."""
        self._shell = shell
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()
        self._thread_id: int | None = None
        self._stopping = False
        self._coroutines: set[asyncio.Task[Any]] = set()  # touched on the kernel thread only

    @property
    def shell(self) -> InteractiveShell:
        """The IPython shell running on this thread."""
        return self._shell

    @property
    def loop(self) -> asyncio.AbstractEventLoop | None:
        """The asyncio event loop owned by this thread, or None if not started."""
        return self._loop

    @property
    def thread_id(self) -> int | None:
        """OS thread identifier, or None if the thread has not started."""
        return self._thread_id

    def is_alive(self) -> bool:
        """Return True if the kernel thread is currently running."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the kernel thread and block until its event loop is ready."""
        self._stopping = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="jupyqt-kernel")
        self._thread.start()
        self._started.wait(timeout=10)

    def stop(self) -> None:
        """Stop the kernel thread's event loop and join the thread."""
        self._stopping = True
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
            self._loop = None
            self._thread_id = None

    def push(self, variables: dict[str, Any]) -> None:
        """Thread-safe variable injection into the shell namespace."""
        if self._loop is None:
            self._shell.push(variables)
        else:
            self._loop.call_soon_threadsafe(self._shell.push, variables)

    def run_sync(self, func: Callable[..., T], *args: Any, timeout: float = 30.0) -> T:
        """Run a synchronous callable on the kernel thread, blocking until done.

        Raises ``concurrent.futures.TimeoutError`` if the kernel thread is busy
        (e.g. running a long synchronous cell) and cannot run ``func`` within
        ``timeout`` seconds. Callers that must not fail on a busy kernel — such
        as completion/inspection on the control path — should catch it.
        """
        if self._loop is None:
            raise RuntimeError("KernelThread is not running")
        future: concurrent.futures.Future[T] = concurrent.futures.Future()

        def _wrapper() -> None:
            try:
                future.set_result(func(*args))
            except Exception as e:  # noqa: BLE001
                future.set_exception(e)

        self._loop.call_soon_threadsafe(_wrapper)
        return future.result(timeout=timeout)

    def submit(self, coro: Awaitable[T]) -> concurrent.futures.Future[T]:
        """Schedule a coroutine on the kernel thread's loop, where :meth:`interrupt` can stop it."""
        if self._loop is None:
            raise RuntimeError("KernelThread is not running")
        return asyncio.run_coroutine_threadsafe(self._interruptible(coro), self._loop)

    def run_coroutine(self, coro: Awaitable[T]) -> T:
        """Schedule a coroutine on the kernel thread's loop, blocking until done."""
        return self.submit(coro).result()

    async def _interruptible(self, coro: Awaitable[T]) -> T:
        """Await *coro* in a task that :meth:`interrupt` can cancel."""
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("coroutines must run in a task")
        self._coroutines.add(task)
        try:
            return await coro
        finally:
            self._coroutines.discard(task)

    def interrupt(self) -> None:
        """Stop the running cell; does nothing when no cell runs.

        A cell that awaits leaves the loop free and is cancelled. One that computes
        gets a KeyboardInterrupt. Blocks the caller for up to LOOP_ANSWERS_WITHIN_S.
        """
        loop = self._loop
        if loop is None:
            return
        loop_is_free = threading.Event()

        def cancel_awaiting() -> None:
            loop_is_free.set()
            for task in self._coroutines:
                task.cancel()

        probe = loop.call_soon_threadsafe(cancel_awaiting)
        if not loop_is_free.wait(LOOP_ANSWERS_WITHIN_S):
            probe.cancel()
            self._raise_keyboard_interrupt()

    def _raise_keyboard_interrupt(self) -> None:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(self._thread_id or 0), ctypes.py_object(KeyboardInterrupt),
        )

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._thread_id = threading.current_thread().ident
        self._started.set()
        # A KeyboardInterrupt can land just after its cell ended, in the loop itself.
        while not self._stopping:
            with contextlib.suppress(KeyboardInterrupt):
                self._loop.run_forever()
        self._loop.close()
