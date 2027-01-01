"""Jupyverse module giving each opened file an id that follows it when it is renamed.

Instead of jupyverse's ``file_id`` module, which lists every file under the root
at start (34 s for 100,000 files) and forgets a file that disappears, even for
the time of a ``git checkout``: the rooms then stop the whole server.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from anyio import Event, create_task_group
from fps import Module
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_file_watcher import FileWatcher

if TYPE_CHECKING:
    from collections.abc import Iterable

log = logging.getLogger(__name__)


class Watcher:
    """Iterates once per batch of changes, however many came meanwhile."""

    def __init__(self) -> None:
        """Nothing changed yet."""
        self._changed = Event()

    def __aiter__(self) -> Watcher:
        """Wait for the changes from now on."""
        return self

    async def __anext__(self) -> None:
        """Wait for the next change."""
        await self._changed.wait()
        self._changed = Event()

    def notify(self) -> None:
        """Tell that the file changed."""
        self._changed.set()


def _mark(path: str) -> tuple[int, int] | None:
    """What a file keeps when it is renamed, None without a file. A new file can get a deleted one's inode."""
    try:
        status = Path(path).stat()
    except OSError:
        return None
    return status.st_ino, status.st_mtime_ns


@dataclass
class _File:
    path: str
    mark: tuple[int, int] | None
    watchers: list[Watcher] = field(default_factory=list)


def _places(path: str, changed: Iterable[str]) -> Iterable[str]:
    """Where *path* may be now: a changed file, or under a changed folder."""
    parts = PurePosixPath(path).parts
    for place in changed:
        yield place
        for depth in range(1, len(parts)):
            yield str(PurePosixPath(place, *parts[depth:]))


class OpenedFiles(FileId):
    """The files opened since the server started, by paths relative to its root."""

    def __init__(self) -> None:
        """Know no file."""
        self._files: dict[str, _File] = {}

    def _find(self, path: str) -> str | None:
        return next((file_id for file_id, file in self._files.items() if file.path == path), None)

    async def get_path(self, file_id: str) -> str | None:
        """Where the file is, or was before it was deleted."""
        file = self._files.get(file_id)
        return file and file.path

    async def get_id(self, file_path: str) -> str | None:
        """The id of a file that was opened and still exists."""
        return self._find(file_path) if _mark(file_path) else None

    async def index(self, path: str) -> str | None:
        """Give the file an id if it has none, and remember its current state to recognise it once renamed."""
        mark = _mark(path)
        if mark is None:
            return None
        file_id = self._find(path) or uuid4().hex
        self._files.setdefault(file_id, _File(path, mark)).mark = mark
        return file_id

    def watch(self, path: str) -> Watcher:
        """Follow an opened file, also once it is renamed."""
        watcher = Watcher()
        self._files[self._find(path) or ""].watchers.append(watcher)
        return watcher

    def unwatch(self, path: str, watcher: Watcher) -> None:  # noqa: ARG002 -- the file may have another path now
        """Stop following."""
        for file in self._files.values():
            if watcher in file.watchers:
                file.watchers.remove(watcher)

    def follow(self, changed: set[str]) -> None:
        """Update the opened files after changes at these paths."""
        for file in self._files.values():
            mark = _mark(file.path)
            if mark is None:
                new_path = next((place for place in _places(file.path, changed) if _mark(place) == file.mark), None)
                if new_path is None:
                    continue
                file.path = new_path
            elif mark == file.mark:
                continue
            else:
                file.mark = mark
            for watcher in file.watchers:
                watcher.notify()


class JupyQtFileIdModule(Module):
    """Serves the ids and keeps them up to date."""

    def __init__(self, name: str, **_settings: Any) -> None:
        """Take no setting."""
        super().__init__(name)
        self._end_watch = Event()
        self._watch_ended = Event()

    async def prepare(self) -> None:
        """Serve the ids until the server stops."""
        file_watcher = await self.get(FileWatcher)  # ty: ignore[invalid-argument-type]
        files = OpenedFiles()
        async with create_task_group() as tasks:
            tasks.start_soon(self._follow_changes, file_watcher, files)
            self.put(files, FileId)
            self.done()
        self._watch_ended.set()

    async def stop(self) -> None:
        """Stop watching the files."""
        self._end_watch.set()
        await self._watch_ended.wait()

    async def _follow_changes(self, file_watcher: FileWatcher, files: OpenedFiles) -> None:
        root = Path.cwd()
        try:
            async for changes in file_watcher.watch(root, stop_event=self._end_watch):  # ty: ignore[not-iterable]
                files.follow({Path(path).relative_to(root).as_posix() for _, path in changes})
        except Exception:  # the system may limit how many folders can be watched
            log.exception("changes made outside JupyterLab will not show in open notebooks")
