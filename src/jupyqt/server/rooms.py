"""Jupyverse module for the documents open in collaborative mode, which other programs can change on disk.

In jupyverse's own ``yrooms`` module a file that can't be read or saved stops
the whole server, and when the file and the document both changed, one of them
is lost.
"""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from anyio import CancelScope, Lock, get_cancelled_exc_class, sleep
from fps_yrooms.main import YRoomsModule  # ty: ignore[import-not-found]
from fps_yrooms.yrooms import YRoom  # ty: ignore[import-not-found]
from jupyverse_contents import Contents
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_yrooms import YRoomFactory  # ty: ignore[import-not-found]
from jupyverse_ystore import YStoreFactory  # ty: ignore[import-not-found]
from pycrdt import Decoder, write_message

from jupyqt.live_notebook import edit_text
from jupyqt.server.file_id import mark
from jupyqt.server.merge import Merged, Side, distance, keep_both, merge_notebooks

if TYPE_CHECKING:
    from collections.abc import Callable

    from anyio.abc import TaskStatus
    from jupyverse_yrooms import AsyncChannel  # ty: ignore[import-not-found]

log = logging.getLogger(__name__)

_REQUEST = 2  # the kind of message Lab's collaboration extension asks for a save with


class _Ready:
    """A task status that first calls *then*."""

    def __init__(self, task_status: TaskStatus[None], then: Callable[[], None]) -> None:
        self._task_status = task_status
        self._then = then

    def started(self, value: None = None) -> None:
        self._then()
        self._task_status.started(value)


def _cells_with_ids(document: Any, content: dict[str, Any]) -> dict[str, Any]:
    """Before nbformat 4.5 the document hides its cells' ids; with them a cell is updated, not replaced."""
    if len(content["cells"]) != document.cell_number:
        return content
    ids = [cell.get("id") for cell in document.ycells]
    return {**content, "cells": [{**cell, "id": cell_id} for cell, cell_id in zip(content["cells"], ids, strict=True)]}


def _content(document: Any) -> Any:
    content = document.get()
    return _cells_with_ids(document, content) if isinstance(content, dict) else content


def _as_read(content: Any) -> Any:
    """What was written, with the mark that jupyverse puts on each cell it reads."""
    if isinstance(content, dict):
        for cell in content["cells"]:
            cell["metadata"] = {**cell.get("metadata", {}), "trusted": False}
    return content


def _merge(room: Side, file: Side) -> Merged:
    if isinstance(room.now, dict):
        return merge_notebooks(room, file)
    return Merged(file.now if room.now == room.was else room.now)


def _update(document: Any, content: Any) -> None:
    """Change only what differs: the cursors and the undo history stay."""
    with document.ydoc.transaction():
        if isinstance(content, dict):
            sources = {cell.get("id"): cell["source"] for cell in content["cells"]}
            for cell in document.ycells:
                if cell.get("id") in sources:
                    edit_text(cell["source"], sources[cell["id"]])
        document.set(content)


def _keep_both(room: Any, file: Any) -> Merged:
    return keep_both(room, file) if isinstance(room, dict) else Merged(room)


_VERSIONS = 100


@dataclass(frozen=True)
class _Version:
    """*same*: the document (was) and the file as read (now), when they were the same. *saved*: after typing here."""

    same: Side
    saved: bool


def _shared(content: Any, previous: Any) -> Any:
    """*content*, with the cells of *previous* that did not change: outputs can be large, and versions are many."""
    if not isinstance(content, dict) or not isinstance(previous, dict):
        return content
    known = {cell.get("id"): cell for cell in previous["cells"]}
    same = (known.get(cell.get("id")) for cell in content["cells"])
    return {**content, "cells": [old if old == cell else cell for old, cell in zip(same, content["cells"], strict=True)]}


class _Room(YRoom):
    """Keeps a document and its file the same, merging what changed on both sides."""

    def __init__(self, notify: Callable[[str], None], *args: Any, **kwargs: Any) -> None:
        """*notify* tells the user something."""
        super().__init__(*args, **kwargs)
        self._notify = notify
        self._synchronising = Lock()
        self._versions: list[_Version] = []

    async def run(self, *, task_status: TaskStatus[None]) -> None:
        """Keep the file as it is, and remember what was read: it can change from the first moment."""
        if self.id.count(":") >= 2:  # noqa: PLR2004 -- format:type:file_id, upstream's test for a document
            path = await self._file_id.get_path(self.id.split(":", 2)[2])
            await self._contents.keep_as_opened(path)
        await super().run(task_status=_Ready(task_status, self._opened))

    def _opened(self) -> None:
        if self._id_of_file is not None:
            content = _content(self._jupyter_ydoc)
            self._remember(Side(content, content))

    def _remember(self, same: Side, *, saved: bool = False) -> None:
        last = self._versions[-1].same if self._versions else same
        self._versions.append(_Version(Side(_shared(same.was, last.was), _shared(same.now, last.now)), saved=saved))
        del self._versions[1:-_VERSIONS]  # the first one is the file as opened

    async def _write_to_file_later(self) -> None:
        """Save once the user pauses; each change cancels the previous wait."""
        with CancelScope() as scope:
            self._write_to_file_cancel_scope = scope
            try:
                await sleep(self._config.document_save_delay)
            except get_cancelled_exc_class():
                if not scope.cancel_called:  # the server stops: last chance to save
                    await self._synchronise()
                raise
            await self._synchronise()

    async def _watch_file(self, *, task_status: TaskStatus[None]) -> None:
        """Like upstream's, which stops following the file once it was renamed."""
        path = await self._get_file_path(self._id_of_file)
        watcher = self._file_id.watch(path)
        task_status.started()
        try:
            async for _ in watcher:
                await self._synchronise()
        finally:
            self._file_id.unwatch(path, watcher)

    async def handle_message(self, message: bytes, client: AsyncChannel) -> None:
        """Answer Lab's Save too: upstream ignores it, and Lab waits for the answer."""
        if message[0] != _REQUEST:
            await super().handle_message(message, client)
            return
        request = Decoder(message[1:])
        if request.read_var_string() == "save":
            status = "success" if await self._synchronise() else "failed"
            answer = json.dumps({"type": "save", "responseTo": request.read_var_uint(), "status": status})
            await client.send(bytes([_REQUEST]) + write_message(answer.encode()))

    async def _synchronise(self) -> bool:
        """Save and load what changed. False when that failed."""
        with CancelScope(shield=True):
            async with self._synchronising:
                path = await self._get_file_path(self._id_of_file)
                try:
                    while self._versions and not await self._merge_and_save(path):
                        pass
                    self._tell_lab_it_is_our_save(path)
                except Exception as error:  # noqa: BLE001 -- deleted, read-only, disk full...: the next change tries again
                    log.warning("could not save or read %s: %r", path, error)
                    return False
        return True

    def _tell_lab_it_is_our_save(self, path: str) -> None:
        """Lab asks for the file's date when this changes; otherwise its Save says that the file changed on disk."""
        state = str(mark(path))
        if self._jupyter_ydoc.hash != state:
            self._jupyter_ydoc.hash = state

    async def _merge_and_save(self, path: str) -> bool:
        """False when the file changed meanwhile: to do again."""
        read_mark = mark(path)
        read = (await self._contents.read_content(path, True, self._file_format)).content  # noqa: FBT003
        restored = self._contents.was_restored(path)
        if read != self._versions[-1].same.now:
            self._remember(await self._take_in(path, read, self._versions[-1] if restored else self._written_from(read)))
        in_room = _content(self._jupyter_ydoc)
        if in_room == self._versions[-1].same.was:
            return True
        if mark(path) != read_mark:
            return False
        written = await self._contents.write_document(path, self._file_type, self._file_format, deepcopy(self._jupyter_ydoc.get()))
        await self._file_id.index(path)  # so that the watcher leaves our own save out
        self._remember(Side(in_room, _as_read(written)), saved=True)
        self._jupyter_ydoc.dirty = False
        return True

    async def _take_in(self, path: str, read: Any, base: _Version) -> Side:
        """Merge the file's changes into the document. What only the document has is then left to save."""
        went_back = base is not self._versions[-1] and distance(base.same.now, read) == 0
        room = Side(base.same.was, _content(self._jupyter_ydoc))
        file = Side(None if went_back else self._as_document(base.same.now), self._as_document(read))
        merged = _keep_both(room.now, file.now) if went_back else _merge(room, file)
        if merged.content != room.now:
            _update(self._jupyter_ydoc, merged.content)
        if room.now == room.was:
            return Side(_content(self._jupyter_ydoc), read)
        if went_back and isinstance(read, dict):
            self._notify(f"{path} went back to an earlier version on disk. What was typed here since is kept: please check it.")
        else:
            await self._tell_conflicts(path, merged, room, file)
        return Side(file.now, read)

    def _written_from(self, read: Any) -> _Version:
        """The version another program started from: it can have read the file before the last things typed here."""
        latest = self._versions[-1]
        best, smallest = latest, distance(latest.same.now, read)
        typed_since = latest.saved
        for version in reversed(self._versions[:-1]):
            if typed_since and (other := distance(version.same.now, read)) < smallest:
                best, smallest = version, other
            typed_since = typed_since or version.saved
        return best

    def _as_document(self, content: Any) -> Any:
        """What the document would hold after loading *content*, to compare like with like."""
        document = type(self._jupyter_ydoc)()
        document.set(content)
        return _content(document)

    async def _tell_conflicts(self, path: str, merged: Merged, room: Side, file: Side) -> None:
        if merged.conflicts:
            numbers = ", ".join(map(str, merged.conflicts))
            self._notify(
                f"{path} was changed by another program while you edited the same cell. "
                f"Both versions are kept: the other one is just below cell {numbers}.",
            )
        elif isinstance(room.now, str) and room.now != room.was and file.now not in (file.was, room.now):
            copy = await self._contents.keep_copy(path, file.now)
            self._notify(f"{path} was changed by another program while you edited it. Its version is saved as {copy}.")


class JupyQtRoomsModule(YRoomsModule):
    """Upstream's module, which names its room class in ``prepare``."""

    def __init__(self, name: str, notify: Callable[[str], None] = log.warning, **settings: Any) -> None:
        """*notify* shows a message to the user."""
        super().__init__(name, **settings)
        self._notify = notify

    async def prepare(self) -> None:
        """Serve the rooms."""
        needs: list[Any] = [await self.get(kind) for kind in (Contents, FileId, YStoreFactory)]  # ty: ignore[invalid-argument-type]
        self.put(YRoomFactory(partial(_Room, self._notify, *needs, self.config)))
