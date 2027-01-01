"""A notebook shared, live, between JupyterLab and the host application.

jupyverse keeps one shared copy of each open notebook, its room. Lab edits that
copy, and so does :class:`LiveNotebook`: it joins the room as one more client,
so edits merge with what the user types, saved or not, and each side's undo
leaves the other's edits alone.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import anyio
from jupyverse_yrooms import AsyncChannel  # ty: ignore[import-not-found]
from pycrdt import Awareness, Doc, Map, Text, create_awareness_message

from jupyqt.cells import CellResult, CellRunner, NotebookOutputs

if TYPE_CHECKING:
    import concurrent.futures
    from collections.abc import Coroutine

    from jupyverse_yrooms import YRoom  # ty: ignore[import-not-found]

    from jupyqt.server.collaboration import Rooms

# Lab forgets a collaborator it has not heard of for 30 s, and one that opens the
# notebook later learns who is there from the next announcement.
ANNOUNCE_EVERY_S = 5.0
_EVERYONE = "JupyterLab:globalAwareness"  # the room behind Lab's Collaborators panel


class CellChangedError(RuntimeError):
    """The cell is gone, or its source is not the expected one any more."""


@dataclass(frozen=True)
class Collaborator:
    """Who Lab shows as working on the notebook. *color* is a CSS color."""

    name: str
    color: str = "#ff7a1a"

    def state(self, path: str) -> dict[str, Any]:
        """The awareness state Lab's collaboration extension reads."""
        initials = "".join(word[0] for word in self.name.split()[:2]).upper()
        names = dict.fromkeys(("username", "name", "display_name"), self.name)
        user = {**names, "initials": initials, "color": self.color, "avatar_url": None}
        return {"user": user, "current": f"notebook:{path}", "documents": [path]}


class _Seat(AsyncChannel):
    """A place in a room: while it is served, the room stays open."""

    def __init__(self, room_id: str) -> None:
        self._id = room_id
        self._say, self._said = anyio.create_memory_object_stream[bytes](math.inf)
        self._presence = Awareness(Doc())

    @property
    def id(self) -> str:
        return self._id

    async def send(self, message: bytes) -> None:
        """Ignore what the room says: the room's own document is read directly."""

    async def receive(self) -> bytes:
        return await self._said.receive()

    def announce(self, state: dict[str, Any] | None) -> None:
        """Tell the room who sits here, None when leaving."""
        self._presence.set_local_state(state)
        update = self._presence.encode_awareness_update([self._presence.client_id])
        self._say.send_nowait(create_awareness_message(update))

    def leave(self) -> None:
        self._say.close()


def _edit_text(text: Text, new: str) -> None:
    """Change only the words that differ, so the other side's typing and undo survive.

    Not ``YNotebook.set_cell(source=...)``: it replaces the whole text when the two differ a lot.
    """
    old_words, new_words = (re.findall(r"\w+|\W", source) for source in (str(text), new))
    changes = SequenceMatcher(a=old_words, b=new_words).get_opcodes()
    for tag, old_start, old_end, new_start, new_end in reversed(changes):  # from the end: offsets stay right
        if tag == "equal":
            continue
        start, end = (len("".join(old_words[:i]).encode()) for i in (old_start, old_end))  # pycrdt counts bytes
        if end > start:
            del text[start:end]
        if new_end > new_start:
            text.insert(start, "".join(new_words[new_start:new_end]))


def _show(youtputs: Any, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> None:
    """Bring the shared outputs from *old* to *new*, sending only what changed."""
    if len(youtputs) != len(old):  # someone else cleared them
        old = []
        youtputs.clear()
    same = next((i for i, (a, b) in enumerate(zip(old, new, strict=False)) if a != b), min(len(old), len(new)))
    if same == len(old) - 1 and same < len(new) and _only_grew(old[same], new[same]):
        text = youtputs[same]["text"]
        text.insert(len(old[same]["text"].encode()), new[same]["text"][len(old[same]["text"]):])
        same += 1
    del youtputs[same:]
    youtputs.extend(
        Map({**output, "text": Text(output["text"])} if output["output_type"] == "stream" else output)
        for output in new[same:]
    )


def _only_grew(old: dict[str, Any], new: dict[str, Any]) -> bool:
    return (
        old["output_type"] == new["output_type"] == "stream"
        and old["name"] == new["name"]
        and new["text"].startswith(old["text"])
    )


class LiveNotebook:
    """One notebook, edited live with the user. Get one from ``EmbeddedJupyter.open_notebook()``.

    Every method returns a ``concurrent.futures.Future`` at once and can be called
    from any thread; ``asyncio.wrap_future`` makes it awaitable. Cells are named by
    their id, since others can add or remove cells at any time. With *expected*, a
    method does nothing but raise :class:`CellChangedError` if the cell's source is
    not that one: use it to act only on what the user has seen and approved.
    """

    def __init__(
        self, path: str, rooms: Rooms, loop: asyncio.AbstractEventLoop, runner: CellRunner,
        collaborator: Collaborator | None,
    ) -> None:
        """*path* is relative to the server's root directory."""
        self.path = path
        self._rooms = rooms
        self._loop = loop
        self._runner = runner
        self._collaborator = collaborator
        self._room: YRoom | None = None
        self._joining = asyncio.Lock()
        self._seats: list[_Seat] = []
        self._tasks: set[asyncio.Task[None]] = set()

    def _submit(self, coro: Coroutine[Any, Any, Any]) -> concurrent.futures.Future[Any]:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def cells(self) -> concurrent.futures.Future[list[dict[str, Any]]]:
        """The cells as they are now, unsaved changes included: ``id``, ``cell_type``, ``source``, ``outputs``..."""
        return self._submit(self._cells())

    def insert_cell(
        self, source: str, index: int | None = None, cell_type: str = "code",
    ) -> concurrent.futures.Future[str]:
        """Add a cell before the one at *index*, at the end by default. Gives its id."""
        return self._submit(self._insert_cell(source, index, cell_type))

    def set_source(
        self, cell_id: str, source: str, expected: str | None = None,
    ) -> concurrent.futures.Future[None]:
        """Change a cell's source; only the parts that differ are touched."""
        return self._submit(self._set_source(cell_id, source, expected))

    def delete_cell(self, cell_id: str, expected: str | None = None) -> concurrent.futures.Future[None]:
        """Remove a cell."""
        return self._submit(self._delete_cell(cell_id, expected))

    def run_cell(self, cell_id: str, expected: str | None = None) -> concurrent.futures.Future[CellResult]:
        """Run a code cell in the shared kernel; its outputs show in the notebook as they come."""
        return self._submit(self._run_cell(cell_id, expected))

    def close(self) -> concurrent.futures.Future[None]:
        """Leave the notebook. Changes are saved on their own, about a second after the last one."""
        return self._submit(self._close())

    async def _document(self) -> Any:
        async with self._joining:
            if self._room is None:
                self._room = await self._rooms.notebook(self.path)
                await self._sit_in(self._room)
                if self._collaborator is not None:
                    await self._sit_in(await self._rooms.get(_EVERYONE))
                    self._start(self._stay_visible(self._collaborator.state(self.path)))
            return self._room.jupyter_ydoc

    async def _sit_in(self, room: YRoom) -> None:
        seat = _Seat(room.id)
        self._seats.append(seat)
        self._start(self._serve(room, seat))

    @staticmethod
    async def _serve(room: YRoom, seat: _Seat) -> None:
        with contextlib.suppress(RuntimeError):  # the server stopped, and its rooms first
            await room.serve(seat)

    def _start(self, coro: Coroutine[Any, Any, None]) -> None:
        task = self._loop.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _stay_visible(self, state: dict[str, Any]) -> None:
        with contextlib.suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
            while True:
                for seat in self._seats:
                    seat.announce(state)
                await anyio.sleep(ANNOUNCE_EVERY_S)

    async def _close(self) -> None:
        seats, self._seats, self._room = self._seats, [], None
        for seat in seats:
            if self._collaborator is not None:
                seat.announce(None)
            seat.leave()

    async def _cells(self) -> list[dict[str, Any]]:
        document = await self._document()
        return [document.get_cell(index) for index in range(document.cell_number)]

    async def _insert_cell(self, source: str, index: int | None, cell_type: str) -> str:
        document = await self._document()
        cell_id = str(uuid4())
        cell: dict[str, Any] = {"id": cell_id, "cell_type": cell_type, "source": source, "metadata": {}}
        if cell_type == "code":
            cell |= {"outputs": [], "execution_count": None}
        at = document.cell_number if index is None else max(0, min(index, document.cell_number))
        document.ycells.insert(at, document.create_ycell(cell))
        return cell_id

    async def _set_source(self, cell_id: str, source: str, expected: str | None) -> None:
        document = await self._document()
        cell = document.ycells[_index_of(document, cell_id, expected)]
        with document.ydoc.transaction():
            _edit_text(cell["source"], source)

    async def _delete_cell(self, cell_id: str, expected: str | None) -> None:
        document = await self._document()
        del document.ycells[_index_of(document, cell_id, expected)]

    async def _run_cell(self, cell_id: str, expected: str | None) -> CellResult:
        document = await self._document()
        cell = document.ycells[_index_of(document, cell_id, expected)]
        if cell["cell_type"] != "code":
            raise ValueError(f"cell {cell_id} is not a code cell")
        shown = NotebookOutputs()
        self._edit(document, cell_id, execution_count=None, execution_state="running", outputs=(None, []))

        def show(msg_type: str, content: dict[str, Any]) -> None:
            before = shown.outputs
            shown.add(msg_type, content)
            self._edit(document, cell_id, outputs=(before, shown.outputs))

        def on_message(msg_type: str, content: dict[str, Any]) -> None:
            self._loop.call_soon_threadsafe(show, msg_type, content)

        try:
            result = await asyncio.wrap_future(self._runner.submit(str(cell["source"]), on_message=on_message))
        finally:
            self._edit(document, cell_id, execution_state="idle")
        self._edit(document, cell_id, execution_count=result.execution_count)
        return result

    @staticmethod
    def _edit(
        document: Any, cell_id: str, outputs: tuple[list | None, list] | None = None, **values: Any,
    ) -> None:
        """Change a cell in one go, unless it was deleted. *outputs* is what it showed and what it shows now."""
        cell = next((cell for cell in document.ycells if cell.get("id") == cell_id), None)
        if cell is None:
            return
        with document.ydoc.transaction():
            for key, value in values.items():
                cell[key] = value
            if outputs is not None:
                before, now = outputs
                if before is None:
                    cell["outputs"].clear()
                _show(cell["outputs"], before or [], now)


def _index_of(document: Any, cell_id: str, expected: str | None) -> int:
    for index, cell in enumerate(document.ycells):
        if cell.get("id") == cell_id:
            if expected is not None and str(cell["source"]) != expected:
                raise CellChangedError(f"cell {cell_id} has changed")
            return index
    raise CellChangedError(f"there is no cell {cell_id}")
