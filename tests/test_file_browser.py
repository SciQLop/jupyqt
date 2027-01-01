"""What Lab's file browser asks the server, over HTTP."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

import pytest

from jupyqt.server.launcher import ServerLauncher


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "root"
    (folder / "sub").mkdir(parents=True)
    return folder


@pytest.fixture
def ask(shell, root):
    """Send one Contents API request; gives the status and the answer."""
    launcher = ServerLauncher(shell, cwd=str(root))
    launcher.start()

    def send(method, path, body=None, query=""):
        request = urllib.request.Request(
            f"http://127.0.0.1:{launcher.port}/api/contents/{quote(path)}{query}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                text = answer.read()
                return answer.status, json.loads(text) if text else None
        except urllib.error.HTTPError as error:
            return error.code, None

    yield send
    launcher.stop()


def test_renaming_onto_another_file_is_refused(ask, root):
    """Lab asks the user whether to overwrite when it gets a 409."""
    (root / "a.txt").write_text("a")
    (root / "b.txt").write_text("b")
    (root / "sub" / "a.txt").write_text("other a")
    assert ask("PATCH", "a.txt", {"path": "b.txt"})[0] == 409
    assert ask("PATCH", "a.txt", {"path": "sub/a.txt"})[0] == 409
    assert [(root / name).read_text() for name in ("a.txt", "b.txt", "sub/a.txt")] == ["a", "b", "other a"]
    assert ask("PATCH", "a.txt", {"path": "sub/c.txt"})[0] == 200
    assert (root / "sub" / "c.txt").read_text() == "a"


def test_copying_a_folder(ask, root):
    (root / "sub" / "deep").mkdir()
    (root / "sub" / "deep" / "x.txt").write_text("x")
    status, model = ask("POST", "", {"copy_from": "/sub"})
    assert (status, model["type"]) == (201, "directory")
    assert (root / model["path"] / "deep" / "x.txt").read_text() == "x"
    assert ask("POST", "sub/deep", {"copy_from": "/sub"})[0] == 400


def test_reverting_to_a_checkpoint(ask, root):
    """Two notebooks with the same name must not share their checkpoint."""
    for folder in ("", "sub/"):
        (root / folder / "n.ipynb").write_text(json.dumps({"cells": [], "metadata": {"in": folder}}))
        assert ask("POST", f"{folder}n.ipynb/checkpoints")[0] == 201
    (root / "n.ipynb").write_text("changed")
    [checkpoint] = ask("GET", "n.ipynb/checkpoints")[1]
    assert ask("POST", f"n.ipynb/checkpoints/{checkpoint['id']}") == (204, None)
    assert json.loads((root / "n.ipynb").read_text())["metadata"] == {"in": ""}
    assert ask("POST", "sub/nope.ipynb/checkpoints/checkpoint")[0] == 404


def test_a_checkpoint_follows_its_file(ask, root):
    (root / "sub" / "a.txt").write_text("old")
    ask("POST", "sub/a.txt/checkpoints")
    ask("PATCH", "sub/a.txt", {"path": "b.txt"})
    assert ask("GET", "sub/a.txt/checkpoints")[1] == []
    assert len(ask("GET", "b.txt/checkpoints")[1]) == 1
    ask("DELETE", "b.txt")
    (root / "b.txt").write_text("unrelated")
    assert ask("GET", "b.txt/checkpoints")[1] == []


def test_old_encodings_open_read_only(ask, root):
    """Saving would turn the file into UTF-8, so it opens read-only."""
    (root / "old.txt").write_bytes("température °C".encode("latin-1"))
    (root / "raw.bin").write_bytes(bytes(range(256)))
    status, model = ask("GET", "old.txt", query="?type=file&content=1&format=text")
    assert (status, model["content"], model["writable"]) == (200, "température °C", False)
    assert ask("GET", "raw.bin", query="?type=file&content=1&format=text")[0] == 404


@pytest.mark.skipif(sys.platform == "win32", reason="links need special rights on Windows")
@pytest.mark.parametrize("kind", ["checkpoint", "opened"])
def test_a_checkpoint_does_not_write_through_a_link(tmp_path, monkeypatch, kind):
    import asyncio

    from jupyverse_auth import User

    from jupyqt.server.contents import _JupyQtContents

    monkeypatch.chdir(tmp_path)
    (tmp_path / "n.ipynb").write_text("notebook", encoding="utf-8")
    (tmp_path / "precious").write_text("precious", encoding="utf-8")
    (tmp_path / ".ipynb_checkpoints").mkdir()
    checkpoint = tmp_path / ".ipynb_checkpoints" / f"n-{kind}.ipynb"
    checkpoint.symlink_to(tmp_path / "precious")
    contents = _JupyQtContents.__new__(_JupyQtContents)
    contents._kept_as_opened = set()
    keep = contents.keep_as_opened("n.ipynb") if kind == "opened" else contents.create_checkpoint("n.ipynb", User())
    asyncio.run(keep)
    assert (tmp_path / "precious").read_text(encoding="utf-8") == "precious"
    assert checkpoint.read_text(encoding="utf-8") == "notebook"
    assert [file.name for file in checkpoint.parent.iterdir()] == [checkpoint.name]
