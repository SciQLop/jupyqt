"""Jupyverse module for the documents open in collaborative mode, whose files can disappear.

In jupyverse's own ``yrooms`` module a file that can't be read or saved stops
the whole server. It can also take its own save for a change made outside, and
undo what was typed meanwhile, or save over a change made outside.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from functools import partial
from typing import TYPE_CHECKING, Any

from anyio import CancelScope, Lock, sleep
from fps_yrooms.main import YRoomsModule  # ty: ignore[import-not-found]
from fps_yrooms.yrooms import YRoom  # ty: ignore[import-not-found]
from jupyverse_contents import Contents
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_yrooms import YRoomFactory  # ty: ignore[import-not-found]
from jupyverse_ystore import YStoreFactory  # ty: ignore[import-not-found]

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from anyio.abc import TaskStatus

log = logging.getLogger(__name__)


class _Room(YRoom):
    """Keeps a document and its file the same. When both changed, the document wins: it is what the user sees."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Nothing is saved yet."""
        super().__init__(*args, **kwargs)
        self._synchronising = Lock()
        self._synchronised: Any = None

    async def _write_to_file_later(self) -> None:
        """Save once the user pauses; each change cancels the previous wait."""
        with CancelScope() as self._write_to_file_cancel_scope:
            await sleep(self._config.document_save_delay)
            await self._synchronise(self._save_if_edited)

    async def _watch_file(self, *, task_status: TaskStatus[None]) -> None:
        """Like upstream's, which stops following the file once it was renamed."""
        path = await self._get_file_path(self._id_of_file)
        watcher = self._file_id.watch(path)
        task_status.started()
        try:
            async for _ in watcher:
                await self._synchronise(self._save_or_load)
        finally:
            self._file_id.unwatch(path, watcher)

    async def _synchronise(self, how: Callable[[str], Awaitable[None]]) -> None:
        path = await self._get_file_path(self._id_of_file)
        with CancelScope(shield=True):
            async with self._synchronising:
                try:
                    await how(path)
                except Exception as error:  # noqa: BLE001 -- deleted, read-only, disk full...: the next change tries again
                    log.warning("could not save or read %s: %r", path, error)

    async def _save_if_edited(self, path: str) -> None:
        in_file = await self._read(path, untrust=False)
        in_room = self._jupyter_ydoc.get()
        if in_room not in (in_file, self._synchronised):
            content = deepcopy(in_room)  # the save hooks may change it
            saved = {"content": content, "format": self._file_format, "path": path, "type": self._file_type}
            await self._contents.write_content(saved)
            await self._file_id.index(path)  # so that the watcher leaves our own save out
            self._jupyter_ydoc.dirty = False
        self._synchronised = in_room

    async def _save_or_load(self, path: str) -> None:
        """After a change that is not our own save."""
        await self._save_if_edited(path)
        content = await self._read(path)
        if self._jupyter_ydoc.get() != self._synchronised:
            return  # typed meanwhile: to be saved after a pause
        self._jupyter_ydoc.set(content)
        self._jupyter_ydoc.dirty = False
        self._synchronised = self._jupyter_ydoc.get()
        await self._ystore.encode_state_as_update(self.doc)

    async def _read(self, path: str, *, untrust: bool = True) -> Any:
        return (await self._contents.read_content(path, True, self._file_format, untrust=untrust)).content  # noqa: FBT003


class JupyQtRoomsModule(YRoomsModule):
    """Upstream's module, which names its room class in ``prepare``."""

    async def prepare(self) -> None:
        """Serve the rooms."""
        needs: list[Any] = [await self.get(kind) for kind in (Contents, FileId, YStoreFactory)]  # ty: ignore[invalid-argument-type]
        self.put(YRoomFactory(partial(_Room, *needs, self.config)))
