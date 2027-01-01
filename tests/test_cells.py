"""Cells run by the host application."""

from __future__ import annotations

import threading

import pytest

from jupyqt.api import EmbeddedJupyter
from jupyqt.cells import NotebookOutputs


@pytest.fixture
def jupyter(shell, monkeypatch):
    monkeypatch.setattr("jupyqt.api.create_shell", lambda: shell)
    embedded = EmbeddedJupyter()
    embedded.start()
    yield embedded
    embedded.shutdown()


def test_run_cell_gives_notebook_outputs(jupyter):
    result = jupyter.run_cell("print('hello')\n21 * 2").result(5)
    assert result.success
    assert result.outputs == [
        {"output_type": "stream", "name": "stdout", "text": "hello\n"},
        {"output_type": "execute_result", "execution_count": 1, "data": {"text/plain": "42"}, "metadata": {}},
    ]


def test_run_cell_reports_an_error(jupyter):
    result = jupyter.run_cell("1 / 0").result(5)
    assert not result.success
    assert result.error == "ZeroDivisionError: division by zero"
    assert result.outputs[-1]["output_type"] == "error"


def test_run_cell_shares_variables_awaits_and_says_when_it_starts(jupyter):
    started = threading.Event()
    jupyter.run_cell("x = 40").result(5)
    result = jupyter.run_cell("import asyncio; await asyncio.sleep(0.01); x + 2", on_start=started.set).result(5)
    assert started.is_set()
    assert result.outputs[0]["data"]["text/plain"] == "42"


def test_interrupt_stops_a_cell_of_the_application(jupyter):
    started = threading.Event()
    running = jupyter.run_cell("print('before')\nimport asyncio; await asyncio.sleep(30)", on_start=started.set)
    assert started.wait(5)
    jupyter.interrupt()
    result = running.result(5)
    assert not result.success


def test_outputs_follow_updates_and_clears():
    shown = NotebookOutputs()
    shown.add("display_data", {"data": {"a": 1}, "metadata": {}, "transient": {"display_id": "x"}})
    shown.add("display_data", {"data": {"b": 1}, "metadata": {}, "transient": {}})
    shown.add("update_display_data", {"data": {"a": 2}, "metadata": {}, "transient": {"display_id": "x"}})
    assert [output["data"] for output in shown.outputs] == [{"a": 2}, {"b": 1}]
    shown.add("clear_output", {"wait": True})
    assert len(shown.outputs) == 2
    shown.add("stream", {"name": "stdout", "text": "new"})
    assert shown.outputs == [{"output_type": "stream", "name": "stdout", "text": "new"}]


def test_run_in_lab_answers_none_without_lab(jupyter):
    answers = []
    jupyter.run_in_lab("1 + 1", answers.append)
    assert answers == [None]


def test_open_notebook_needs_the_collaborative_mode(jupyter):
    with pytest.raises(RuntimeError, match="collaborative=True"):
        jupyter.open_notebook("a.ipynb")


def test_theme_is_the_one_lab_starts_with(jupyter, tmp_path):
    import json
    import urllib.request

    def saved_theme():
        url = f"http://127.0.0.1:{launcher.port}/lab/api/settings/@jupyterlab/apputils-extension:themes"
        with urllib.request.urlopen(url, timeout=5) as answer:
            return json.load(answer)["settings"]["theme"]

    jupyter._cwd = str(tmp_path)
    jupyter.set_theme("JupyterLab Dark")
    launcher = jupyter._ensure_server()
    assert saved_theme() == "JupyterLab Dark"
    jupyter.set_theme("JupyterLab Light")
    assert saved_theme() == "JupyterLab Light"


def test_a_theme_that_cannot_be_saved_does_not_stop_lab(jupyter, tmp_path, monkeypatch, caplog):
    import urllib.error

    def refuse(*_args, **_options):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr("jupyqt.server.launcher.urllib.request.urlopen", refuse)
    jupyter._cwd = str(tmp_path)
    jupyter.set_theme("JupyterLab Dark")
    launcher = jupyter._ensure_server()
    assert jupyter._ensure_server() is launcher
    assert "theme" in caplog.text
