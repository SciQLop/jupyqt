# tests/test_thread.py
from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time

import pytest

from jupyqt.kernel.thread import KernelThread


@pytest.fixture
def kernel_thread(shell):
    kt = KernelThread(shell)
    yield kt
    if kt.is_alive():
        kt.stop()


def test_kernel_thread_starts_and_stops(kernel_thread):
    kernel_thread.start()
    assert kernel_thread.is_alive()
    kernel_thread.stop()
    assert not kernel_thread.is_alive()


def test_kernel_thread_runs_on_separate_thread(kernel_thread):
    kernel_thread.start()
    assert kernel_thread.thread_id != threading.main_thread().ident


def test_kernel_thread_has_event_loop(kernel_thread):
    kernel_thread.start()
    assert kernel_thread.loop is not None


def test_thread_safe_push(kernel_thread):
    kernel_thread.start()
    kernel_thread.push({"injected": 999})
    # Ensure push is processed by running a sync barrier on the kernel thread
    kernel_thread.run_sync(lambda: None)
    assert kernel_thread.shell.user_ns["injected"] == 999


def test_run_on_kernel_thread(kernel_thread):
    """Verify that run_sync executes code on the kernel thread."""
    kernel_thread.start()
    result = kernel_thread.run_sync(lambda: threading.current_thread().ident)
    assert result == kernel_thread.thread_id


def _raise_keyboard_interrupt():
    raise KeyboardInterrupt


def _still_runs_code(kernel_thread):
    return kernel_thread.run_sync(lambda: 42, timeout=5) == 42


def test_interrupt_without_a_running_cell_keeps_the_kernel(kernel_thread):
    """Lab's stop button works at any time; on an idle kernel it must do nothing."""
    kernel_thread.start()
    for _ in range(3):
        kernel_thread.interrupt()
    time.sleep(0.1)
    assert _still_runs_code(kernel_thread)


def test_interrupt_arriving_after_the_cell_ended_keeps_the_kernel(kernel_thread):
    """The KeyboardInterrupt may land in the event loop itself, just after the cell."""
    kernel_thread.start()
    kernel_thread.loop.call_soon_threadsafe(_raise_keyboard_interrupt)
    time.sleep(0.1)
    assert _still_runs_code(kernel_thread)


def test_interrupt_stops_a_cell_that_awaits(kernel_thread):
    kernel_thread.start()
    awaiting = threading.Event()
    ended = []

    async def cell():
        awaiting.set()
        await asyncio.sleep(30)

    def run():
        try:
            kernel_thread.run_coroutine(cell())
        except (asyncio.CancelledError, concurrent.futures.CancelledError) as error:
            ended.append(error)

    runner = threading.Thread(target=run, daemon=True)
    runner.start()
    assert awaiting.wait(5)
    kernel_thread.interrupt()
    runner.join(timeout=5)
    assert ended
    assert _still_runs_code(kernel_thread)


def test_stop_after_an_interrupt(kernel_thread):
    kernel_thread.start()
    kernel_thread.loop.call_soon_threadsafe(_raise_keyboard_interrupt)
    kernel_thread.stop()
    assert not kernel_thread.is_alive()
