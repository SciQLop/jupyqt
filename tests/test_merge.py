"""What a notebook open in Lab becomes when its file changes too."""

from __future__ import annotations

import pytest

from jupyqt.server.merge import FROM_FILE, Side, merge_notebooks


def _cell(name, source=None, *, cell_id=True, **more):
    cell = {"cell_type": "code", "source": name if source is None else source, "metadata": {}, "outputs": [], "execution_count": None}
    return {**cell, **({"id": name} if cell_id else {}), **more}


def _notebook(cells, **metadata):
    cells = [_cell(cell) if isinstance(cell, str) else cell for cell in cells]
    return {"cells": cells, "metadata": metadata, "nbformat": 4, "nbformat_minor": 5}


def _merge(was, room, file):
    was, room, file = (_notebook(cells) if isinstance(cells, (list, str)) else cells for cells in (was, room, file))
    return merge_notebooks(Side(was, room), Side(was, file))


def _sources(merged):
    return [cell["source"] for cell in merged.content["cells"]]


@pytest.mark.parametrize(("was", "room", "file", "expected"), [
    ("abc", "abc", "abc", "abc"),
    ("abc", "xabc", "abcy", "xabcy"),  # added
    ("abc", "axbc", "aybc", "axybc"),  # added at the same place
    ("abc", "ac", "ab", "a"),  # removed
    ("abc", "abc", "cab", "cab"),  # moved in the file
    ("abc", "bca", "abc", "bca"),  # moved in the room
    ("abc", "bca", "cab", "bca"),  # moved in both
    ("abc", "axbc", "cab", "caxb"),  # moved in the file, added in the room
    ("abc", "", "abc", ""),
    ("", "a", "b", "ab"),
])
def test_cells_added_removed_and_moved(was, room, file, expected):
    merged = _merge(list(was), list(room), list(file))
    assert "".join(_sources(merged)) == expected
    assert not merged.conflicts


def test_different_cells_edited():
    merged = _merge("ab", [_cell("a", "A"), _cell("b")], [_cell("a"), _cell("b", "B")])
    assert _sources(merged) == ["A", "B"]
    assert not merged.conflicts


def test_the_same_cell_edited_keeps_both_versions():
    merged = _merge("ab", [_cell("a", "room"), _cell("b")], [_cell("a", "file"), _cell("b")])
    assert _sources(merged) == ["room", "file", "b"]
    assert merged.conflicts == (1,)
    first, second, _ = merged.content["cells"]
    assert first["id"] == "a" != second["id"]
    assert second["metadata"]["tags"] == [FROM_FILE]


def test_the_same_edit_on_both_sides_is_no_conflict():
    merged = _merge("a", [_cell("a", "same")], [_cell("a", "same")])
    assert _sources(merged) == ["same"]
    assert not merged.conflicts


@pytest.mark.parametrize("edited_in", ["room", "file"])
def test_a_cell_deleted_on_one_side_and_edited_on_the_other_stays(edited_in):
    sides = {"room": "a", "file": "a", edited_in: [_cell("a"), _cell("b", "B")]}
    assert _sources(_merge("ab", sides["room"], sides["file"])) == ["a", "B"]


def _ran(source, text):
    return _cell("a", source, outputs=[{"output_type": "stream", "name": "stdout", "text": text}], execution_count=1)


@pytest.mark.parametrize(("room", "file", "shown"), [
    (_ran("a", "room"), _cell("a"), "room"),
    (_cell("a"), _ran("a", "file"), "file"),
    (_ran("a", "room"), _ran("a", "file"), "room"),
    (_ran("a", "room"), _ran("edited", "file"), "file"),  # the output goes with the code
    (_ran("edited", "room"), _ran("a", "file"), "room"),
])
def test_outputs(room, file, shown):
    (cell,) = _merge("a", [room], [file]).content["cells"]
    assert cell["outputs"][0]["text"] == shown


def test_metadata_is_merged_key_by_key():
    was = _notebook("a", kept=1, room=1, file=1, both={"room": 1, "file": 1}, gone=1)
    room = _notebook("a", kept=1, room=2, file=1, both={"room": 2, "file": 1}, gone=1)
    file = _notebook([_cell("a", metadata={"tags": ["t"]})], kept=1, room=1, file=2, both={"room": 1, "file": 2}, new=1)
    merged = _merge(was, room, file).content
    assert merged["metadata"] == {"kept": 1, "room": 2, "file": 2, "both": {"room": 2, "file": 2}, "new": 1}
    assert merged["cells"][0]["metadata"] == {"tags": ["t"]}


def test_what_a_save_hook_wrote_is_no_change():
    room, stamped = _notebook("a"), _notebook([_cell("a", "a  # stamp")], saves=1)
    typed = _notebook([_cell("a", "typed")])
    merged = merge_notebooks(Side(room, typed), Side(stamped, stamped))
    assert merged.content == typed
    assert not merged.conflicts


@pytest.mark.parametrize("new_ids", [False, True])
def test_a_file_without_ids_or_with_new_ones(new_ids):
    def rewritten(*sources):
        return [_cell(f"new {i}" if new_ids else "", source, cell_id=new_ids) for i, source in enumerate(sources)]

    was, room = _notebook("abcd"), _notebook([_cell("a", "A"), *"bcd"])
    merged = merge_notebooks(Side(was, room), Side(_notebook(rewritten(*"abcd")), _notebook(rewritten("a", "B", "c", "x", "d"))))
    assert _sources(merged) == ["A", "B", "c", "x", "d"]
    assert not merged.conflicts
    assert [cell.get("id") for cell in merged.content["cells"]][:3] == ["a", "b", "c"]


def test_both_sides_starting_from_cells_with_the_same_text():
    merged = _merge([_cell("1", ""), _cell("2", "")], [_cell("1", "room"), _cell("2", "")], [_cell("1", ""), _cell("2", "file")])
    assert _sources(merged) == ["room", "file"]


def test_nothing_typed_or_written_is_ever_lost():
    """Random edits on both sides: each new text is in the merge."""
    import random

    rng = random.Random(1)  # noqa: S311 -- a test
    for _ in range(2000):
        was = [_cell(name) for name in "abcde"]
        sides, new = [], []
        for side in "RF":
            cells = list(was)
            for step in range(rng.randint(0, 4)):
                text, at = f"{side}{step}", rng.randrange(len(cells) + 1)
                action = rng.choice(["add", "edit", "delete", "move"])
                if action == "add":
                    cells.insert(at, _cell(text))
                elif at < len(cells):
                    cell = cells.pop(at)
                    if action == "edit":
                        cells.insert(at, {**cell, "source": text})
                    elif action == "move":
                        cells.insert(rng.randrange(len(cells) + 1), cell)
            sides.append(cells)
            new += [cell["source"] for cell in cells if cell["source"] not in "abcde"]
        merged = _merge(was, *sides)
        assert set(new) <= set(_sources(merged))
        ids = [cell["id"] for cell in merged.content["cells"]]
        assert len(ids) == len(set(ids))


@pytest.mark.parametrize(("room", "file", "trusted"), [
    (_ran("a", "same"), _ran("a", "same"), True),
    (_ran("typed", "room"), _ran("a", "same"), True),
    (_ran("a", "same"), _ran("a", "file"), False),
    (_ran("a", "same"), _ran("edited", "same"), False),
])
def test_what_comes_from_the_file_is_not_trusted(room, file, trusted):
    """Lab runs the HTML and JavaScript of a trusted cell's outputs."""
    was = _ran("a", "same")
    (cell,) = merge_notebooks(
        Side(*(_notebook([{**cell, "metadata": {"trusted": True}}]) for cell in (was, room))),
        Side(*(_notebook([{**cell, "metadata": {"trusted": False}}]) for cell in (was, file))),
    ).content["cells"]
    assert cell["metadata"]["trusted"] is trusted


def test_a_conflicting_version_from_the_file_is_not_trusted():
    _, other = _merge("a", [_cell("a", "room")], [_cell("a", "file", metadata={"trusted": True})]).content["cells"]
    assert other["metadata"]["trusted"] is False
