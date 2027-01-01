"""Jupyverse module giving each opened file its id, without listing every file at start."""

from __future__ import annotations

from anyio import Event
from fps_file_id.file_id import _FileId  # ty: ignore[import-not-found]
from fps_file_id.main import FileIdModule  # ty: ignore[import-not-found]
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_file_watcher import FileWatcher


class _OpenedFilesOnly(_FileId):
    """Knows a file once it is opened.

    Upstream first lists the whole root directory, 34 s for 100,000 files. It
    stores absolute paths, and looks files up by relative path: no use is lost.
    """

    async def init_db(self) -> None:
        """Start with no file."""
        async with await self._db.cursor() as cursor:
            await cursor.execute("DROP TABLE IF EXISTS fileids")
            await cursor.execute(
                "CREATE TABLE fileids (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, mtime REAL NOT NULL)",
            )
            await self._db.commit()


class JupyQtFileIdModule(FileIdModule):
    """Upstream's module, which names its class in ``prepare``."""

    async def prepare(self) -> None:
        """Serve the file ids until the server stops."""
        file_watcher = await self.get(FileWatcher)  # ty: ignore[invalid-argument-type]
        self._stop_event0 = Event()
        self._stop_event1 = Event()
        async with _OpenedFilesOnly(file_watcher, self.config.db_path, self._stop_event0) as file_id:
            self.put(file_id, FileId)
            self.done()
        self._stop_event1.set()
