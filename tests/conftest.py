# tests/conftest.py
"""Shared fixtures for jupyqt tests."""

from __future__ import annotations

import gc
from types import SimpleNamespace

import jedi
import pytest
from IPython.core.interactiveshell import InteractiveShell

from jupyqt.kernel.shell import create_shell


@pytest.fixture
def shell(tmp_path, monkeypatch):
    """Create a fresh InteractiveShell, cleaning up the singleton after."""
    # Use a per-worker temp dir for IPython to avoid SQLite "database is locked"
    # errors when pytest-xdist runs multiple workers concurrently.
    monkeypatch.setenv("IPYTHONDIR", str(tmp_path / "ipython"))
    gc.collect()  # what earlier tests left warns on stderr when collected, which could be while a cell runs
    s = create_shell()
    yield s
    InteractiveShell.clear_instance()


@pytest.fixture(autouse=True)
def _isolated_kernelspec_cleanup(tmp_path, monkeypatch):
    """Keep the server's old-kernelspec cleanup off the real sys.prefix and user data dir."""
    monkeypatch.setattr("jupyqt.server.kernelspec.sys", SimpleNamespace(prefix=str(tmp_path / "prefix")))
    monkeypatch.setenv("JUPYTER_DATA_DIR", str(tmp_path / "jupyter_data"))


@pytest.fixture(scope="session", autouse=True)
def _own_jedi_cache(tmp_path_factory):
    """Jedi finds no completion while another test process writes the cache file it reads."""
    jedi.settings.cache_directory = str(tmp_path_factory.mktemp("jedi"))
