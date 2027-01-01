"""Three-way merge of a document open in Lab with its file, changed by another program.

Each side is compared with its own last version: a save hook can make the file
differ from the document on purpose, which is a change of neither.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any
from uuid import uuid4

FROM_FILE = "from-file"
_ABSENT: Any = object()
_TEXT = ("cell_type", "source", "attachments")
_RUN = ("outputs", "execution_count")

Notebook = dict[str, Any]
Cell = dict[str, Any]
Cells = dict[str, Cell]


@dataclass(frozen=True)
class Side:
    """A document when both sides were last the same, and now."""

    was: Any
    now: Any


@dataclass(frozen=True)
class Merged:
    """*conflicts* are the numbers of the cells changed on both sides, each followed by the file's version."""

    content: Any
    conflicts: tuple[int, ...] = ()


def merge_notebooks(room: Side, file: Side) -> Merged:
    """Keep what both sides changed. A cell edited on both keeps the room's text, the file's goes below it."""
    room_was = _named(room.was["cells"], {})
    file_was = _named(file.was["cells"], room_was)
    room_now = _named(room.now["cells"], room_was)
    file_now = _named(file.now["cells"], file_was)
    cells: list[Cell] = []
    conflicts = []
    for name in _order(list(room_was), list(room_now), list(file_was), list(file_now)):
        sides = [cells_by_name.get(name) for cells_by_name in (room_was, room_now, file_was, file_now)]
        merged = _merge_cell(*sides)
        if len(merged) > 1:
            conflicts.append(len(cells) + 1)
        cells += merged
    rest = _merge_values(*(_without_cells(notebook) for notebook in (room.was, room.now, file.was, file.now)))
    return Merged({**rest, "cells": cells}, tuple(conflicts))


def keep_both(room: Notebook, file: Notebook) -> Merged:
    """All the cells of two notebooks, the file's version below the room's where they differ."""
    room_cells = _named(room["cells"], {})
    file_cells = _named(file["cells"], room_cells)
    names = list(room_cells), list(room_cells), list(file_cells), list(file_cells)
    cells: list[Cell] = []
    conflicts = []
    for name in _order(*names):
        ours, theirs = room_cells.get(name), file_cells.get(name)
        cells.append(ours or theirs or {})
        if ours and theirs and _text(ours) != _text(theirs):
            conflicts.append(len(cells))
            cells.append(_from_file(theirs))
    return Merged({**room, "cells": cells}, tuple(conflicts))


def distance(version: Any, file: Any) -> float:
    """How unlikely it is that a program started from *version* to write *file*. 0 when they are the same.

    A word that is gone counts more than a new one: a program that had read what the user typed would have kept it.
    """
    old, new = _sources(version), _sources(file)
    if old == new:
        return 0
    gone, come = Counter(old) - Counter(new), Counter(new) - Counter(old)
    words_gone, words_come = _words(gone), _words(come)
    return 1 + (words_gone - words_come).total() + (words_come - words_gone).total() / 2


def _sources(content: Any) -> list[str]:
    return ["".join(cell["source"]) for cell in content["cells"]] if isinstance(content, dict) else [content]


def _words(sources: Counter[str]) -> Counter[str]:
    return Counter(word for source in sources.elements() for word in re.findall(r"\w+|[^\w\s]", source))


def _without_cells(notebook: Notebook) -> Notebook:
    return {key: value for key, value in notebook.items() if key != "cells"}


def _text(cell: Cell | None) -> list[Any]:
    return [(cell or {}).get(key) for key in _TEXT]


def _run(cell: Cell) -> dict[str, Any]:
    return {key: cell[key] for key in _RUN if key in cell}


def _named(cells: list[Cell], reference: Cells) -> Cells:
    """Name each cell after the one of *reference* it was, by its id, or by its text when ids are absent or new."""
    ids = [cell.get("id") for cell in cells]
    known = {cell.get("id"): name for name, cell in reference.items() if cell.get("id")}
    names = [known.pop(cell_id, None) if cell_id else None for cell_id in ids]
    unnamed = [index for index, name in enumerate(names) if name is None]
    found = set(names)
    missing = [name for name in reference if name not in found]
    old, new = [_text(reference[name]) for name in missing], [_text(cells[index]) for index in unnamed]
    for tag, old_start, old_end, new_start, new_end in SequenceMatcher(
        a=[repr(text) for text in old], b=[repr(text) for text in new], autojunk=False,
    ).get_opcodes():
        if tag == "equal" or (tag == "replace" and old_end - old_start == new_end - new_start):
            for name, index in zip(missing[old_start:old_end], unnamed[new_start:new_end], strict=True):
                names[index] = name
    taken = {*reference, *names}
    fresh = (cell_id if cell_id and cell_id not in taken else str(uuid4()) for cell_id in ids)
    return dict(zip((name or new_name for name, new_name in zip(names, fresh, strict=True)), cells, strict=True))


def _order(room_was: list[str], room_now: list[str], file_was: list[str], file_now: list[str]) -> list[str]:
    """The names of both sides, in the order of the one that moved cells, the room's if both did."""
    everywhere = set(room_was) & set(room_now) & set(file_was) & set(file_now)

    def common(names: list[str]) -> list[str]:
        return [name for name in names if name in everywhere]

    file_moved_alone = common(room_now) == common(room_was) and common(file_now) != common(file_was)
    first, second = (file_now, room_now) if file_moved_alone else (room_now, file_now)
    order, placed = list(first), set(first)
    for index, name in enumerate(second):
        if name not in placed:
            placed.add(name)
            at = next((order.index(other) + 1 for other in reversed(second[:index]) if other in placed), 0)
            if second is file_now:  # the room's own new cells stay next to the cell they were added after
                at = next((i for i in range(at, len(order)) if order[i] in file_was), len(order))
            order.insert(at, name)
    return order


def _merge_cell(room_was: Cell | None, room: Cell | None, file_was: Cell | None, file: Cell | None) -> list[Cell]:
    room_edited, file_edited = _text(room) != _text(room_was), _text(file) != _text(file_was)
    if room is None or file is None:
        kept, edited = (file, file_edited) if room is None else (room, room_edited)
        return [kept] if kept is not None and edited else []
    conflict = room_edited and file_edited and _text(room) != _text(file)
    text = file if file_edited and not room_edited else room
    ran_in_file_only = not room_edited and not file_edited and _run(room) == _run(room_was or {})
    run = _run(file if ran_in_file_only else text)
    metadata = _merge_values(*((cell or {}).get("metadata", {}) for cell in (room_was, room, file_was, file)))
    merged = {key: value for key, value in text.items() if key not in _RUN} | run | {"metadata": metadata}
    if text is file or (ran_in_file_only and _run(file) != _run(room)):
        metadata["trusted"] = False  # Lab runs the scripts in a trusted cell's outputs: only for what the user ran
    if "id" in room:
        merged["id"] = room["id"]
    return [merged, _from_file(file)] if conflict else [merged]


def _from_file(cell: Cell) -> Cell:
    metadata = cell.get("metadata", {})
    return {**cell, "id": str(uuid4()), "metadata": {**metadata, "tags": [*metadata.get("tags", []), FROM_FILE], "trusted": False}}


def _merge_values(room_was: Any, room: Any, file_was: Any, file: Any) -> Any:
    """Merge dictionaries key by key; for anything else, the file's value if only the file changed it."""
    if not (isinstance(room, dict) and isinstance(file, dict)):
        return file if room == room_was and file != file_was else room
    was = [value if isinstance(value, dict) else {} for value in (room_was, file_was)]
    merged = {
        key: _merge_values(
            was[0].get(key, _ABSENT), room.get(key, _ABSENT), was[1].get(key, _ABSENT), file.get(key, _ABSENT),
        )
        for key in {**room, **file}
    }
    return {key: value for key, value in merged.items() if value is not _ABSENT}
