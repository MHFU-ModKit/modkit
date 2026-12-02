# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import tomllib
from pathlib import Path

from mhfu_map_edit.document import MapDocument

MOVE_OP = {"op": "move", "group": 1, "by": [100.0, 0.0, 0.0]}


def test_round_trip(tmp_path: Path):
    doc = MapDocument("camp", 11, tmp_path / "camp", "the crate at the spawn", {"author": "x"})
    doc.ensure_stage(98).ops.append(MOVE_OP)
    doc.ensure_stage(107, "st098.json")
    assert doc.stage(107).ops is doc.stage(98).ops and doc.dirty
    path = doc.save()
    assert not doc.dirty and not (tmp_path / "camp" / "st107.json").exists()
    assert tomllib.loads(path.read_text()) == {
        "map": {"name": "camp", "row": 11, "description": "the crate at the spawn", "author": "x"},
        "stage": [{"number": 98, "ops": "st098.json"}, {"number": 107, "ops": "st098.json"}],
    }
    back = MapDocument.load(tmp_path / "camp")
    assert (back.name, back.row, back.description, back.extra) == (
        "camp",
        11,
        doc.description,
        {"author": "x"},
    )
    assert [stage.number for stage in back.stages] == [98, 107] and back.stage(98).ops == [MOVE_OP]
    assert back.stage(107).ops is back.stage(98).ops
    assert back.shared_lists() == {"st098.json": [98, 107]} and not back.dirty
    back.stage(107).ops.append(dict(MOVE_OP))
    back.touch()
    assert back.dirty and len(back.stage(98).ops) == 2
