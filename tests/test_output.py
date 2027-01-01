"""What a cell shows reaches the notebook live, once, and in order."""

from __future__ import annotations

import sys
import threading
import time

import anyio
import pytest

from jupyqt.kernel.messages import create_message, deserialize_message, feed_identities, serialize_message
from jupyqt.kernel.protocol import KernelProtocol
from jupyqt.kernel.thread import KernelThread


@pytest.fixture
def kernel_thread(shell):
    thread = KernelThread(shell)
    thread.start()
    yield thread
    thread.stop()


@pytest.fixture
def protocol(shell, kernel_thread):
    protocol = KernelProtocol(shell, kernel_thread=kernel_thread)
    yield protocol
    protocol.close()


def _raw(msg_type, **content):
    return serialize_message(create_message(msg_type, content=content), "0")


def _message(raw):
    return deserialize_message(feed_identities(raw)[1])


def _iopub(protocol):
    messages = []
    while True:
        try:
            messages.append(_message(protocol.iopub_receive.receive_nowait()))
        except anyio.WouldBlock:
            return messages


async def _ask(protocol, msg_type, **content):
    return _message(await protocol.handle_message("shell", _raw(msg_type, **content)))["content"]


def _shown(protocol, code, **request):
    """The reply to running *code*, and what it showed."""
    async def main():
        return await _ask(protocol, "execute_request", code=code, **request), _iopub(protocol)

    reply, messages = anyio.run(main)
    return reply, [(m["msg_type"], m["content"]) for m in messages if m["msg_type"] != "status"]


def test_output_comes_while_the_cell_runs(protocol, shell):
    go_on = threading.Event()
    shell.user_ns["go_on"] = go_on

    async def main():
        async with anyio.create_task_group() as tg:
            async def run():
                await protocol.handle_message("shell", _raw("execute_request", code="print('early'); go_on.wait(10)"))

            tg.start_soon(run)
            with anyio.fail_after(5):
                while True:
                    message = _message(await protocol.iopub_receive.receive())
                    if message["msg_type"] == "stream":
                        break
            assert message["content"] == {"name": "stdout", "text": "early\n"}
            assert not go_on.is_set()
            go_on.set()

    anyio.run(main)


def test_everything_arrives_in_order(protocol):
    _, shown = _shown(protocol, "from IPython.display import display\nprint('a'); display('b'); print('c')\n'd'")
    assert [(kind, content.get("text") or content["data"]["text/plain"]) for kind, content in shown] == [
        ("stream", "a\n"), ("display_data", "'b'"), ("stream", "c\n"), ("execute_result", "'d'"),
    ]


def test_many_prints_are_sent_together(protocol):
    _, shown = _shown(protocol, "for i in range(2000): print(i)")
    assert "".join(content["text"] for _, content in shown).split() == [str(i) for i in range(2000)]
    assert len(shown) < 100


def test_updating_a_display_replaces_it(protocol):
    _, shown = _shown(protocol, "from IPython.display import display\nh = display('a', display_id='x'); h.update('b')")
    assert [kind for kind, _ in shown] == ["display_data", "update_display_data"]
    assert [content["transient"] for _, content in shown] == [{"display_id": "x"}] * 2


def test_clear_output(protocol):
    _, shown = _shown(protocol, "from IPython.display import clear_output\nprint('a'); clear_output(wait=True); print('b')")
    assert [kind for kind, _ in shown] == ["stream", "clear_output", "stream"]
    assert shown[1][1] == {"wait": True}


def test_a_trailing_semicolon_hides_the_result(protocol):
    assert _shown(protocol, "41 + 1;")[1] == []


@pytest.mark.parametrize(("code", "name"), [("1 +", "SyntaxError"), ("1 / 0", "ZeroDivisionError"), ("%nomagic", "UsageError")])
def test_an_error_is_reported_once_without_ipython_frames(protocol, code, name):
    reply, shown = _shown(protocol, code)
    assert reply["status"] == "error"
    assert reply["ename"] == name
    assert [kind for kind, _ in shown] == ["error"]
    assert name in "\n".join(reply["traceback"])
    assert "interactiveshell.py" not in "\n".join(reply["traceback"])


def test_cells_that_await_keep_their_own_output_and_give_stdout_back(shell, kernel_thread):
    """Two notebooks share the kernel thread: their cells overlap when they await."""
    first, second = (KernelProtocol(shell, kernel_thread=kernel_thread) for _ in range(2))
    stdout = sys.stdout

    async def main():
        code = "import asyncio\nfor _ in range(3):\n    await asyncio.sleep({pause})\n    print('{name}')"
        async with anyio.create_task_group() as tg:
            for protocol, name, pause in ((first, "first", 0.05), (second, "second", 0.03)):
                # no history: IPython < 9 numbers overlapping cells the same, and says so on stdout
                request = _raw("execute_request", code=code.format(name=name, pause=pause), store_history=False)
                tg.start_soon(protocol.handle_message, "shell", request)

    anyio.run(main)
    for protocol, name in ((first, "first"), (second, "second")):
        text = "".join(m["content"]["text"] for m in _iopub(protocol) if m["msg_type"] == "stream")
        assert text == f"{name}\n" * 3
    assert sys.stdout is stdout


def test_what_a_thread_prints_goes_to_the_running_cell(protocol):
    _, shown = _shown(protocol, "import threading\nt = threading.Thread(target=print, args=('from thread',)); t.start(); t.join()")
    assert shown == [("stream", {"name": "stdout", "text": "from thread\n"})]


def test_interrupting_input(protocol, kernel_thread):
    async def main():
        threading.Timer(0.3, kernel_thread.interrupt).start()
        with anyio.fail_after(5):
            return await _ask(protocol, "execute_request", code="input()", allow_stdin=True)

    assert anyio.run(main)["ename"] == "KeyboardInterrupt"


def test_user_expressions(protocol):
    async def main():
        return await _ask(protocol, "execute_request", code="x = 20", user_expressions={"double": "x * 2", "bad": "nope"})

    answers = anyio.run(main)["user_expressions"]
    assert answers["double"]["data"]["text/plain"] == "40"
    assert answers["bad"]["ename"] == "NameError"


def test_history(protocol):
    async def main():
        for code in ("first = 1", "second = 2"):
            await _ask(protocol, "execute_request", code=code)
        tail = await _ask(protocol, "history_request", hist_access_type="tail", n=2, raw=True, output=False)
        found = await _ask(protocol, "history_request", hist_access_type="search", pattern="first*", n=5)
        part = await _ask(protocol, "history_request", hist_access_type="range", session=0, start=1, stop=2)
        return [[entry[-1] for entry in reply["history"]] for reply in (tail, found, part)]

    assert anyio.run(main) == [["first = 1", "second = 2"], ["first = 1"], ["first = 1"]]


def test_help_inside_a_call(protocol, shell):
    shell.user_ns["time"] = time

    async def main():
        return await _ask(protocol, "inspect_request", code="time.sleep(", cursor_pos=11)

    reply = anyio.run(main)
    assert reply["found"]
    assert "Delay execution" in reply["data"]["text/plain"]


def test_a_closed_kernel_drops_what_still_comes(protocol):
    protocol.close()
    protocol.publish("stream", {"name": "stdout", "text": "late"}, {})


def test_message_sent_from_another_thread_wakes_the_reader(protocol):
    async def main():
        await _ask(protocol, "kernel_info_request")
        _iopub(protocol)
        threading.Timer(0.1, protocol.publish, ("comm_msg", {"data": {}}, {})).start()
        with anyio.fail_after(2):
            return _message(await protocol.iopub_receive.receive())["msg_type"]

    assert anyio.run(main) == "comm_msg"


def test_getpass_asks_in_the_notebook(protocol):
    """Also when it was imported by an earlier cell."""
    asked = []

    def answer(prompt, *, parent, password=False):
        asked.append((prompt, password, parent["header"]["msg_id"]))
        return "secret"

    protocol._raw_input = answer
    for code in ("from getpass import getpass; a = getpass('first ')", "b = getpass()"):
        reply, _ = _shown(protocol, code, allow_stdin=True)
        assert reply["status"] == "ok"
    assert [(prompt, password) for prompt, password, _ in asked] == [("first ", True), ("Password: ", True)]
    assert asked[0][2] != asked[1][2]


@pytest.mark.parametrize("code", ["exit", "quit()"])
def test_exit_says_what_to_do_instead(protocol, code):
    reply, shown = _shown(protocol, code)
    assert reply["status"] == "ok"
    assert "close the notebook" in "".join(content.get("text", "") for _, content in shown)


@pytest.fixture
def cell_events(shell):
    """What the callbacks IPython runs after each cell got, and one that displays something."""
    from IPython.display import display

    called = []
    callbacks = {
        "post_execute": lambda: (called.append("post_execute"), display("from a callback")),
        "post_run_cell": lambda result: called.append(result.success),
    }
    for event, callback in callbacks.items():
        shell.events.register(event, callback)
    yield called
    for event, callback in callbacks.items():
        shell.events.unregister(event, callback)


@pytest.mark.parametrize(("code", "success"), [("x = 1", True), ("1 / 0", False), ("import asyncio; await asyncio.sleep(0)", True)])
def test_what_runs_after_a_cell_shows_in_that_cell(protocol, cell_events, code, success):
    _, shown = _shown(protocol, code)
    assert cell_events == ["post_execute", success]
    assert "from a callback" in str([content for kind, content in shown if kind == "display_data"])


def test_a_silent_cell_runs_post_execute_only(protocol, cell_events):
    _shown(protocol, "x = 1", silent=True)
    assert cell_events == ["post_execute"]


@pytest.mark.parametrize("end", ["", "\n1 / 0"])
def test_a_figure_shows_without_plt_show(protocol, end):
    pytest.importorskip("matplotlib")
    _, shown = _shown(protocol, "import matplotlib.pyplot as plt\n_ = plt.plot([1, 3, 2])" + end)
    assert ["image/png" in content["data"] for kind, content in shown if kind == "display_data"] == [True]
    assert _shown(protocol, "x = 1")[1] == []
