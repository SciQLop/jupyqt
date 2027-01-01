"""The application edits a notebook live. Lab's side is played by a second LiveNotebook: both are clients of the room."""

from __future__ import annotations

import contextlib
import json
import time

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
    assert [file.name for file in path.parent.iterdir()] == ["n.ipynb"]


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

    from jupyqt.live_notebook import _edit_text

    document = Doc()
    document["source"] = text = Text("x = 1")
    undo = UndoManager(scopes=[text], capture_timeout_millis=0)
    undo.include_origin("user")
    with document.transaction(origin="user"):
        text.insert(5, " + 41")
    with document.transaction(origin="agent"):
        _edit_text(text, new)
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


@pytest.mark.parametrize("moment", [0.1, 0.4, 0.7])
def test_what_is_typed_while_the_file_changes_stays(notebook, path, slow_disk, moment):
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _source_saved(path) == "x = 2")
    time.sleep(2.5)
    _change_outside(path, "x = 2", "x = 3")
    time.sleep(moment)
    notebook.set_source("one", "x = 4").result(10)
    _stays(notebook, path, "x = 4")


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
    from jupyqt.server.file_id import _mark

    folder = path.parent / "folder"
    folder.mkdir()
    path = path.rename(folder / path.name)
    notebook = jupyter.open_notebook("folder/n.ipynb")
    notebook.set_source("one", "x = 2").result(10)
    _wait_until(lambda: _saved(path)["cells"][0]["source"] == "x = 2")
    files = jupyter._launcher.rooms._file_id
    _wait_until(lambda: [file.mark for file in files._files.values()] == [_mark(str(path))])  # the save is complete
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
