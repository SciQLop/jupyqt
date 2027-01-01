"""Jupyverse module for the documents open in collaborative mode, whose files can disappear.

In jupyverse's own ``yrooms`` module a file that can't be read or saved stops the whole server.
"""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING, Any

from fps_yrooms.main import YRoomsModule  # ty: ignore[import-not-found]
from fps_yrooms.yrooms import YRoom  # ty: ignore[import-not-found]
from jupyverse_contents import Contents
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_yrooms import YRoomFactory  # ty: ignore[import-not-found]
from jupyverse_ystore import YStoreFactory  # ty: ignore[import-not-found]

if TYPE_CHECKING:
    from anyio.abc import TaskStatus

log = logging.getLogger(__name__)


class _Room(YRoom):
    async def _write_to_file_later(self) -> None:
        path = await self._get_file_path(self._id_of_file)
        try:
            await super()._write_to_file_later()
        except Exception as error:  # noqa: BLE001 -- deleted, read-only, disk full...: the next edit tries again
            log.warning("could not save %s: %r", path, error)
        else:
            await self._file_id.index(path)

    async def _watch_file(self, *, task_status: TaskStatus[None]) -> None:
        """Like upstream's, which stops following the file once it was renamed."""
        path = await self._get_file_path(self._id_of_file)
        watcher = self._file_id.watch(path)
        task_status.started()
        try:
            async for _ in watcher:
                await self._read_changed_file()
        finally:
            self._file_id.unwatch(path, watcher)

    async def _read_changed_file(self) -> None:
        path = await self._get_file_path(self._id_of_file)
        try:
            await self._read_file(path)
        except Exception as error:  # noqa: BLE001 -- gone again, or half written: its next change tries again
            log.warning("could not read %s: %r", path, error)


class JupyQtRoomsModule(YRoomsModule):
    """Upstream's module, which names its room class in ``prepare``."""

    async def prepare(self) -> None:
        """Serve the rooms."""
        needs: list[Any] = [await self.get(kind) for kind in (Contents, FileId, YStoreFactory)]  # ty: ignore[invalid-argument-type]
        self.put(YRoomFactory(partial(_Room, *needs, self.config)))
