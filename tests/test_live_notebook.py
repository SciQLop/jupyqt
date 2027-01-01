"""The application edits a notebook live. Lab's side is played by a second LiveNotebook: both are clients of the room."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import urllib.request

import anyio
import pytest

pytest.importorskip("fps_yjs", reason="needs jupyqt[collaboration]")

from jupyqt.api import EmbeddedJupyter
from jupyqt.live_notebook import CellChangedError, Collaborator


def _code(cell_id, source):
    return {"id": cell_id, "cell_type": "code", "source": source, "metadata": {}, "outputs": [], "execution_count": None}


@pytest.fixture
def path(tmp_path):
    notebook = {"cells": [_code("one", "x = 1")], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    file = tmp_path / "root" / "n.ipynb"
    file.parent.mkdir()
    file.write_text(json.dumps(notebook))
    return file


@pytest.fixture
def jupyter(shell, monkeypatch, path):
    monkeypatch.setattr("jupyqt.api.create_shell", lambda: shell)
    embedded = EmbeddedJupyter(collaborative=True)
    embedded.start(cwd=str(path.parent))
    yield embedded
    embedded.shutdown()


@pytest.fixture
def notebook(jupyter):
    return jupyter.open_notebook("n.ipynb", Collaborator("Test Agent"))


def _wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def _saved(path):
    """The notebook on disk, an empty one while it is being written."""
    with contextlib.suppress(json.JSONDecodeError):
        return json.loads(path.read_text("utf-8"))
    return {"cells": [{"source": None, "outputs": None}], "metadata": {}}


def _sources(notebook):
    return [cell["source"] for cell in notebook.cells().result(10)]


def test_edits_are_shared_and_saved(jupyter, notebook, path):
    other = jupyter.open_notebook("n.ipynb")
    new = notebook.insert_cell("é = '😀'").result(10)
    notebook.insert_cell("# Title", index=0, cell_type="markdown").result(5)
    notebook.set_source(new, "é = '😀!'  # edited").result(5)
    expected = ["# Title", "x = 1", "é = '😀!'  # edited"]
    assert _sources(other) == expected
    other.delete_cell("one").result(5)
    assert _sources(notebook) == [expected[0], expected[2]]
    _wait_until(lambda: [c["source"] for c in _saved(path)["cells"]] == [expected[0], expected[2]])
    assert {file.name for file in path.parent.iterdir()} == {"n.ipynb", ".ipynb_checkpoints"}


def test_a_cell_the_user_changed_is_left_alone(notebook):
    for act in (
        lambda: notebook.set_source("one", "y = 2", expected="x = 0"),
        lambda: notebook.delete_cell("one", expected="x = 0"),
        lambda: notebook.run_cell("one", expected="x = 0"),
        lambda: notebook.run_cell("no such cell"),
    ):
        with pytest.raises(CellChangedError):
            act().result(10)
    assert _sources(notebook) == ["x = 1"]


def test_running_a_cell_shows_its_output_live(jupyter, notebook, path):
    jupyter.run_cell("import threading; go_on = threading.Event()").result(5)
    cell = notebook.insert_cell("print('é early'); go_on.wait(10); print('late')\n41 + 1").result(10)
    running = notebook.run_cell(cell)

    def outputs():
        return notebook.cells().result(5)[1]["outputs"]

    _wait_until(lambda: outputs() == [{"output_type": "stream", "name": "stdout", "text": "é early\n"}])
    jupyter.push({"unused": 0})
    jupyter.shell.user_ns["go_on"].set()
    result = running.result(10)
    assert result.success
    assert outputs()[0]["text"] == "é early\nlate\n"
    assert outputs() == result.outputs
    _wait_until(lambda: _saved(path)["cells"][-1]["outputs"] == result.outputs)


def test_running_again_replaces_the_output_and_errors_show(notebook):
    cell = notebook.insert_cell("print('first')").result(10)
    notebook.run_cell(cell).result(5)
    notebook.set_source(cell, "1 / 0").result(5)
    result = notebook.run_cell(cell).result(5)
    assert result.error == "ZeroDivisionError: division by zero"
    assert [o["output_type"] for o in notebook.cells().result(5)[1]["outputs"]] == ["error"]


def test_a_cell_deleted_while_it_runs(notebook):
    cell = notebook.insert_cell("import time\nfor i in range(5): print(i); time.sleep(0.06)").result(10)
    running = notebook.run_cell(cell)
    notebook.delete_cell(cell).result(5)
    assert running.result(5).success
    assert _sources(notebook) == ["x = 1"]


def test_closing_then_using_it_again(notebook):
    notebook.cells().result(10)
    notebook.close().result(5)
    assert _sources(notebook) == ["x = 1"]


def test_a_missing_notebook(jupyter):
    with pytest.raises(FileNotFoundError):
        jupyter.open_notebook("nope.ipynb").cells().result(10)


def test_saving_runs_the_save_hooks(jupyter, notebook, path):
    jupyter.notebook_hooks.add_save_hook(lambda _path, saved: {**saved, "metadata": {"stamp": "1.2"}})
    try:
        notebook.insert_cell("y = 1").result(10)
        _wait_until(lambda: _saved(path)["metadata"] == {"stamp": "1.2"})
    finally:
        jupyter.notebook_hooks.clear()


def test_opening_in_lab_runs_the_open_hooks(jupyter, path):
    import urllib.request

    opened = []
    jupyter.notebook_hooks.add_open_hook(lambda path, notebook: opened.append((path, len(notebook["cells"]))))
    try:
        launcher = jupyter._ensure_server()
        request = urllib.request.Request(
            f"http://127.0.0.1:{launcher.port}/api/collaboration/session/n.ipynb", method="PUT",
            data=json.dumps({"format": "json", "type": "notebook"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5):
            pass
    finally:
        jupyter.notebook_hooks.clear()
    assert opened == [(str(path), 1)]


@pytest.mark.parametrize("new", ["x = 1 + 41  # a much longer line, edited by the agent", "", "é = '😀'\nx = 1", "totally different"])
def test_an_edit_survives_the_users_undo(new):
    """The user typed `` + 41``, the agent edited, the user undoes their typing."""
    from pycrdt import Doc, Text, UndoManager

    from jupyqt.live_notebook import edit_text

    document = Doc()
    document["source"] = text = Text("x = 1")
    undo = UndoManager(scopes=[text], capture_timeout_millis=0)
    undo.include_origin("user")
    with document.transaction(origin="user"):
        text.insert(5, " + 41")
    with document.transaction(origin="agent"):
        edit_text(text, new)
    assert str(text) == new
    undo.undo()
    assert str(text) == new.replace(" + 41", "")


def test_lab_knows_who_the_user_is(jupyter):
    import urllib.request

    with urllib.request.urlopen(f"http://127.0.0.1:{jupyter._ensure_server().port}/api/me", timeout=5) as answer:
        assert json.load(answer)["identity"]["username"]


def test_each_print_shows_as_it_comes(jupyter, notebook):
    jupyter.run_cell("import threading; steps = [threading.Event() for _ in range(3)]").result(5)
    cell = notebook.insert_cell("for i, step in enumerate(steps): print('é', i); step.wait(10)").result(10)
    running = notebook.run_cell(cell)
    for count, step in enumerate(jupyter.shell.user_ns["steps"], start=1):
        text = "".join(f"é {i}\n" for i in range(count))
        _wait_until(lambda text=text: [o["text"] for o in notebook.cells().result(5)[1]["outputs"]] == [text])
        assert not running.done()
        step.set()
    assert running.result(5).success


@pytest.mark.parametrize("collaborative", [False, True])
def test_lab_loads_the_collaboration_extensions_only_when_on(shell, monkeypatch, path, collaborative):
    """Installed but off, they kept every notebook from loading."""
    import re
    import urllib.request

    monkeypatch.setattr("jupyqt.api.create_shell", lambda: shell)
    embedded = EmbeddedJupyter(collaborative=collaborative)
    embedded.start(cwd=str(path.parent))
    try:
        with urllib.request.urlopen(embedded._ensure_server().url, timeout=5) as answer:
            page = answer.read().decode()
    finally:
        embedded.shutdown()
    found = re.search(r'<script id="jupyter-config-data"[^>]*>(.*?)</script>', page, re.DOTALL)
    assert found is not None
    config = json.loads(found.group(1))
    assert ("@jupyter/docprovider-extension" in [e["name"] for e in config["federated_extensions"]]) is collaborative
    assert ("@jupyterlab/filebrowser-extension:defaultFileBrowser" in config["disabledExtensions"]) is collaborative


def test_starting_does_not_list_the_files(jupyter, monkeypatch):
    def refuse(*_args, **_options):
        raise AssertionError("a workspace can hold 100,000 files")

    monkeypatch.setattr("anyio.Path.rglob", refuse)
    assert _sources(jupyter.open_notebook("n.ipynb")) == ["x = 1"]


def _source_saved(path):
    return _saved(path)["cells"][0]["source"]


def _change_outside(path, old, new):
    content = path.read_text("utf-8")
    assert old in content
    path.write_text(content.replace(old, new), "utf-8")


@pytest.mark.parametrize("moment", [0.3, 0.9])
def test_a_change_made_outside_after_a_save_shows(notebook, path, moment):
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _source_saved(path) == "x = 2")
    time.sleep(moment)
    _change_outside(path, "x = 2", "x = 3")
    _wait_until(lambda: _sources(notebook) == ["x = 3"])
    time.sleep(1.5)
    assert _source_saved(path) == "x = 3"


@pytest.fixture
def slow_disk(monkeypatch):
    from jupyqt.server.contents import _JupyQtContents

    read_content = _JupyQtContents.read_content

    async def slow(*args, **options):
        content = await read_content(*args, **options)
        await anyio.sleep(0.4)
        return content

    monkeypatch.setattr(_JupyQtContents, "read_content", slow)


def _stays(notebook, path, source):
    for _ in range(15):
        assert _sources(notebook) == [source]
        time.sleep(0.2)
    _wait_until(lambda: _source_saved(path) == source)


def test_what_is_typed_during_a_save_stays(notebook, path, slow_disk):
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _source_saved(path) == "x = 2")
    notebook.set_source("one", "x = 3").result(10)
    _stays(notebook, path, "x = 3")


@pytest.mark.parametrize("moment", [0, 0.2])
def test_a_cell_typed_in_while_the_file_changes_keeps_both_versions(notebook, path, slow_disk, moment):
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _source_saved(path) == "x = 2")
    time.sleep(2.5)
    _change_outside(path, "x = 2", "x = 3")
    time.sleep(moment)
    notebook.set_source("one", "x = 4").result(10)
    _wait_until(lambda: _sources(notebook) == ["x = 4", "x = 3"], timeout=10)
    _wait_until(lambda: [cell["source"] for cell in _saved(path)["cells"]] == ["x = 4", "x = 3"])


def _add_outside(path, *cells):
    notebook = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**notebook, "cells": [*notebook["cells"], *cells]}), "utf-8")


@pytest.mark.parametrize("moment", [0, 0.5, 1.5])
def test_changes_to_different_cells_are_both_kept(notebook, path, moment):
    """From the first second after opening."""
    notebook.cells().result(10)
    time.sleep(moment)
    _add_outside(path, _code("two", "y = 1"))
    notebook.set_source("one", "x = 2").result(10)
    both = ["x = 2", "y = 1"]
    _wait_until(lambda: [cell["source"] for cell in _saved(path)["cells"]] == both)
    _wait_until(lambda: _sources(notebook) == both)


@pytest.mark.parametrize(("typed", "program", "expected"), [
    ("edit", lambda cells: [*cells, _code("new", "PROGRAM")], ["one USER", "two", "PROGRAM"]),
    ("add", lambda cells: [cells[0], {**cells[1], "source": "two PROGRAM"}], ["one", "USER", "two PROGRAM"]),
    ("edit", lambda cells: [{**cells[0], "source": "one PROGRAM"}, cells[1]], ["one USER", "one PROGRAM", "two"]),
    ("edit", lambda cells: cells, ["one USER", "one", "two"]),  # the older file as it was, as git checkout does
    ("add", lambda cells: cells, ["one", "USER", "two"]),
])
def test_a_program_that_writes_back_an_older_version(jupyter, path, typed, program, expected):
    old = {"cells": [_code("1", "one"), _code("2", "two")], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}
    path.write_text(json.dumps(old))
    notebook = jupyter.open_notebook("n.ipynb")
    (notebook.set_source("1", "one USER") if typed == "edit" else notebook.insert_cell("USER", 1)).result(10)
    _wait_until(lambda: "USER" in path.read_text("utf-8"))
    time.sleep(0.5)
    path.write_text(json.dumps({**old, "cells": program(old["cells"])}))
    _wait_until(lambda: _sources(notebook) == expected)
    _wait_until(lambda: [cell["source"] for cell in _saved(path)["cells"]] == expected)


def test_an_older_version_shows_when_nothing_was_typed_since(notebook, path):
    _sources(notebook)
    old = path.read_text("utf-8")
    time.sleep(1.5)
    _add_outside(path, _code("two", "y = 1"))
    _wait_until(lambda: _sources(notebook) == ["x = 1", "y = 1"])
    time.sleep(0.5)
    path.write_text(old, "utf-8")
    _wait_until(lambda: _sources(notebook) == ["x = 1"])


def test_a_program_that_edits_what_was_just_typed(notebook, path):
    notebook.set_source("one", "result = compute(data, 1)").result(10)
    _wait_until(lambda: "compute" in _source_saved(path))
    time.sleep(0.5)
    _change_outside(path, "compute(data, 1)", "compute(data, 2)")
    _wait_until(lambda: _sources(notebook) == ["result = compute(data, 2)"])


def test_a_change_made_outside_right_after_opening_shows(notebook, path):
    notebook.cells().result(10)
    _change_outside(path, "x = 1", "x = 2")
    _wait_until(lambda: _sources(notebook) == ["x = 2"])
    time.sleep(1.5)
    assert _source_saved(path) == "x = 2"


def test_what_was_just_typed_is_saved_when_the_server_stops(jupyter, notebook, path):
    notebook.cells().result(10)
    time.sleep(1.5)
    notebook.set_source("one", "x = 2").result(10)
    jupyter.shutdown()
    assert _source_saved(path) == "x = 2"


def test_the_user_hears_about_a_conflict(shell, monkeypatch, path):
    monkeypatch.setattr("jupyqt.api.create_shell", lambda: shell)
    heard = []
    monkeypatch.setattr(EmbeddedJupyter, "_notify_in_lab", lambda _self, message: heard.append(message))
    jupyter = EmbeddedJupyter(collaborative=True)
    jupyter.start(cwd=str(path.parent))
    try:
        notebook = jupyter.open_notebook("n.ipynb")
        notebook.cells().result(10)
        _change_outside(path, "x = 1", "x = 2")
        notebook.set_source("one", "x = 3").result(10)
        _wait_until(lambda: _sources(notebook) == ["x = 3", "x = 2"])
        _wait_until(lambda: heard)
        assert "n.ipynb" in heard[0]
        assert "below cell 1" in heard[0]
    finally:
        jupyter.shutdown()


def _in_room(jupyter, use):
    """What *use* gives for the notebook's room, on the server's loop."""
    async def call():
        return await use(await jupyter._launcher.rooms.notebook("n.ipynb"))

    return asyncio.run_coroutine_threadsafe(call(), jupyter._launcher.loop).result(10)


def _save_from_lab(jupyter):
    """What Lab's collaboration extension sends for Save, and the answer it gets."""
    from types import SimpleNamespace

    from pycrdt import read_message, write_message, write_var_uint

    answers = []

    async def send(message):
        answers.append(message)

    request = bytes([2]) + write_message(b"save") + write_var_uint(300)
    _in_room(jupyter, lambda room: room.handle_message(request, SimpleNamespace(send=send)))
    (answer,) = answers
    assert answer[0] == 2
    return json.loads(read_message(answer[1:]))


def test_saving_from_lab_saves_at_once(jupyter, notebook, path):
    notebook.set_source("one", "x = 2").result(10)
    assert _save_from_lab(jupyter) == {"type": "save", "responseTo": 300, "status": "success"}
    assert _source_saved(path) == "x = 2"


def test_lab_hears_that_a_save_failed(jupyter, notebook, path, monkeypatch):
    from jupyqt.server.contents import _JupyQtContents

    async def full_disk(*_args, **_options):
        raise OSError("no space left")

    notebook.set_source("one", "x = 2").result(10)
    with monkeypatch.context() as patched:
        patched.setattr(_JupyQtContents, "write_document", full_disk)
        assert _save_from_lab(jupyter)["status"] == "failed"
    assert _save_from_lab(jupyter)["status"] == "success"
    assert _source_saved(path) == "x = 2"


def test_lab_is_told_about_each_save(jupyter, notebook, path):
    """Or its Save would ask whether to overwrite a file changed on disk."""
    async def state(room):
        return room.jupyter_ydoc.hash

    notebook.cells().result(10)
    _wait_until(lambda: _in_room(jupyter, state))
    before = _in_room(jupyter, state)
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _in_room(jupyter, state) != before)
    assert _source_saved(path) == "x = 2"


def test_a_notebook_without_cell_ids_is_updated_in_place(jupyter, path):
    cells = [{key: value for key, value in _code("", f"x{i} = 1").items() if key != "id"} for i in range(3)]
    path.write_text(json.dumps({"cells": cells, "metadata": {}, "nbformat": 4, "nbformat_minor": 4}))

    async def ids(room):
        return [cell["id"] for cell in room.jupyter_ydoc.ycells]

    notebook = jupyter.open_notebook("n.ipynb")
    before = _in_room(jupyter, ids)
    time.sleep(1.5)
    _change_outside(path, "x1 = 1", "x1 = 2")
    _wait_until(lambda: _sources(notebook) == ["x0 = 1", "x1 = 2", "x2 = 1"])
    assert _in_room(jupyter, ids) == before
    assert "id" not in json.loads(path.read_text("utf-8"))["cells"][0]


def _open_text(jupyter, name):
    """The shared document of a text file, and what runs a function on the server's loop."""
    async def document():
        file_id = await jupyter._launcher.rooms._file_id.index(name)
        return (await jupyter._launcher.rooms.get(f"text:file:{file_id}")).jupyter_ydoc

    async def type_in(shared, text):
        shared.source = text

    def call(coro):
        return asyncio.run_coroutine_threadsafe(coro, jupyter._launcher.loop).result(10)

    jupyter.open_notebook("n.ipynb").cells().result(10)  # starts the server
    shared = call(document())
    return lambda text: call(type_in(shared, text))


def test_a_text_file_changed_on_both_sides_keeps_both_versions(jupyter, path):
    text = path.with_name("t.txt")
    text.write_text("one")
    type_in = _open_text(jupyter, "t.txt")
    text.write_text("outside é", "utf-8")
    type_in("typed")
    _wait_until(lambda: text.read_text("utf-8") == "typed")
    assert path.with_name("t-from-file.txt").read_text("utf-8") == "outside é"


@pytest.mark.parametrize("written", ["one", "one PROGRAM"])
def test_a_text_file_written_back_from_an_older_version_keeps_both(jupyter, path, written):
    text, other = path.with_name("t.txt"), path.with_name("t-from-file.txt")
    text.write_text("one")
    type_in = _open_text(jupyter, "t.txt")
    type_in("one USER")
    _wait_until(lambda: text.read_text("utf-8") == "one USER")
    time.sleep(0.5)
    text.write_text(written)
    _wait_until(other.exists)
    _wait_until(lambda: text.read_text("utf-8") == "one USER")
    assert other.read_text("utf-8") == written


def _request(jupyter, method, path):
    launcher = jupyter._launcher
    request = urllib.request.Request(
        f"http://127.0.0.1:{launcher.port}/api/contents/{path}", method=method, headers={"Authorization": f"token {launcher.token}"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read() or "null")


def test_going_back_to_the_notebook_as_it_was_opened(jupyter, notebook, path):
    _sources(notebook)
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _source_saved(path) == "x = 2")
    _request(jupyter, "POST", "n.ipynb/checkpoints")
    assert [checkpoint["id"] for checkpoint in _request(jupyter, "GET", "n.ipynb/checkpoints")] == ["opened", "checkpoint"]
    time.sleep(0.3)
    _request(jupyter, "POST", "n.ipynb/checkpoints/opened")
    _wait_until(lambda: _sources(notebook) == ["x = 1"])
    _request(jupyter, "POST", "n.ipynb/checkpoints/checkpoint")
    _wait_until(lambda: _sources(notebook) == ["x = 2"])


def test_a_save_hook_that_changes_the_notebook_runs_once_per_save(jupyter, notebook, path):
    saves = []

    def stamp(_path, content):
        saves.append(content)
        content["metadata"]["saves"] = len(saves)
        return content

    jupyter.notebook_hooks.add_save_hook(stamp)
    try:
        notebook.set_source("one", "x = 2").result(10)
        _wait_until(lambda: _saved(path)["metadata"].get("saves"))
        time.sleep(3)
        assert len(saves) == 1
    finally:
        jupyter.notebook_hooks.clear()


@pytest.mark.parametrize("new_name", ["renamed.ipynb", "../moved/n.ipynb"])
def test_a_renamed_notebook_is_followed(jupyter, path, new_name):
    from jupyqt.server.file_id import mark

    folder = path.parent / "folder"
    folder.mkdir()
    path = path.rename(folder / path.name)
    notebook = jupyter.open_notebook("folder/n.ipynb")
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _saved(path)["cells"][0]["source"] == "x = 2")
    files = jupyter._launcher.rooms._file_id
    _wait_until(lambda: [file.mark for file in files._files.values()] == [mark(str(path))])  # the save is complete
    renamed = (folder / new_name).resolve()
    if new_name.startswith(".."):
        folder.rename(renamed.parent)
    else:
        path.rename(renamed)
    _wait_until(lambda: files._find(renamed.relative_to(path.parents[1].resolve()).as_posix()))
    notebook.set_source("one", "x = 3").result(10)
    _wait_until(lambda: _saved(renamed)["cells"][0]["source"] == "x = 3")
    assert not path.exists()
    time.sleep(0.3)  # the save is complete
    _change_outside(renamed, "x = 3", "x = 4")
    _wait_until(lambda: _sources(notebook) == ["x = 4"])


def test_a_deleted_notebook_can_come_back(jupyter, notebook, path):
    content = path.read_text("utf-8")
    notebook.cells().result(10)
    time.sleep(1.5)
    path.unlink()
    time.sleep(1)
    path.write_text(content.replace("x = 1", "x = 9"), "utf-8")
    _wait_until(lambda: _sources(notebook) == ["x = 9"])
    assert jupyter._launcher.is_running


def test_edits_made_while_the_file_is_gone_are_saved_when_it_is_back(notebook, path, caplog):
    content = path.read_text("utf-8")
    notebook.cells().result(10)
    path.unlink()
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: "could not save or read" in caplog.text)
    assert not path.exists()
    path.write_text(content, "utf-8")
    _wait_until(lambda: _source_saved(path) == "x = 2")


def test_a_notebook_that_cannot_be_read_does_not_stop_the_server(jupyter, path):
    path.with_name("bad.ipynb").write_text("{")
    with pytest.raises(Exception):  # noqa: B017, PT011 -- whatever jupyverse raises
        jupyter.open_notebook("bad.ipynb").cells().result(10)
    assert _sources(jupyter.open_notebook("n.ipynb")) == ["x = 1"]


def test_another_file_is_not_taken_for_a_deleted_one(tmp_path, monkeypatch):
    import asyncio

    from jupyqt.server.file_id import OpenedFiles

    monkeypatch.chdir(tmp_path)
    old, other = tmp_path / "old.ipynb", tmp_path / "other.ipynb"
    old.write_text("{}")
    files = OpenedFiles()
    file_id = asyncio.run(files.index("old.ipynb")) or ""
    old.unlink()
    time.sleep(0.05)
    other.write_text("{}")  # often gets the inode of the deleted one
    files.follow({"old.ipynb", "other.ipynb"})
    assert asyncio.run(files.get_path(file_id)) == "old.ipynb"
    assert asyncio.run(files.get_id("old.ipynb")) is None
