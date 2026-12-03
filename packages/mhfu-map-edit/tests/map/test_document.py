# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import tomllib
from pathlib import Path

import pytest
from mhfu import points
from mhfu.files import Extracted
from mhfu.points import Point
from mhfu.stage import stage_title
from mhfu_map_edit import mesh, textures
from mhfu_map_edit.document import DocumentError, MapDocument, check_file
from mhfu_map_edit.edit import EditSession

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


def manifest_of(folder: Path, text: str) -> Path:
    folder.mkdir(exist_ok=True)
    (folder / "map.toml").write_text(text, encoding="utf-8")
    return folder / "map.toml"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("[map\n", "map.toml: "),
        ("[x]\nname = 1\n", "a [map] table with a name is required"),
        ("[map]\nrow = 1\n", "a [map] table with a name is required"),
        ('[map]\nname = "a"\nrow = "1"\n', "map.row must be an integer"),
        ('[map]\nname = "a"\nrow = true\n', "map.row must be an integer"),
        ('[map]\nname = "a"\n[[stage]]\nops = "x.json"\n', "[[stage]] 0 needs an integer `number`"),
        ('[map]\nname = "a"\n[[stage]]\nnumber = "9"\n', "[[stage]] 0 needs an integer `number`"),
        ('[map]\nname = "a"\n[[stage]]\nnumber = 9\n', "st009 names "),
        (
            '[map]\nname = "a"\n[[stage]]\nnumber = 9\nops = "o.json"\n'
            '[[stage]]\nnumber = 9\nops = "o.json"\n',
            "st009 is listed twice",
        ),
        ('[map]\nname = "a"\n[[point]]\nname = ""\n', "map.toml: "),
    ],
)
def test_load_refuses(tmp_path: Path, text: str, said: str):
    (tmp_path / "doc").mkdir()
    (tmp_path / "doc" / "o.json").write_text("[]")
    path = manifest_of(tmp_path / "doc", text)
    with pytest.raises(DocumentError) as error:
        MapDocument.load(path)
    assert said in str(error.value) and str(path) in str(error.value)


def test_load_refuses_bad_lists(tmp_path: Path):
    with pytest.raises(DocumentError, match=r"^no map.toml at .*empty.map\.toml$"):
        MapDocument.load(tmp_path / "empty.map.toml")
    folder = tmp_path / "doc"
    manifest_of(folder, '[map]\nname = "a"\n[[stage]]\nnumber = 9\n')
    with pytest.raises(DocumentError, match=r"st009 names .*st009\.json, which does not exist"):
        MapDocument.load(folder)
    (folder / "st009.json").write_text("[{")
    with pytest.raises(DocumentError, match="st009.json"):
        MapDocument.load(folder)
    (folder / "st009.json").write_text("5")
    with pytest.raises(DocumentError, match="an edit list is a JSON array"):
        MapDocument.load(folder)


def test_load_reads_everything_it_names(tmp_path: Path):
    folder = tmp_path / "doc"
    manifest_of(
        folder,
        '[map]\nname = "camp"\nrow = 3\ndescription = "d"\nauthor = "me"\n'
        '[[stage]]\nnumber = 98\n[[stage]]\nnumber = 99\nops = "shared.json"\n'
        '[[stage]]\nnumber = 100\nops = "shared.json"\n'
        '[[point]]\nname = "spot"\nstage = 98\nat = [1.0, 2.0, 3.0]\n',
    )
    (folder / "st098.json").write_text(json.dumps([MOVE_OP]))
    (folder / "shared.json").write_text(json.dumps({"ops": [MOVE_OP, MOVE_OP]}))
    doc = MapDocument.load(folder / "map.toml")
    assert (doc.name, doc.row, doc.description, doc.extra) == ("camp", 3, "d", {"author": "me"})
    assert doc.directory == folder and doc.path == folder / "map.toml"
    assert [(entry.number, entry.ops_file, len(entry.ops)) for entry in doc.stages] == [
        (98, "st098.json", 1),
        (99, "shared.json", 2),
        (100, "shared.json", 2),
    ]
    assert doc.stage(99).ops is doc.stage(100).ops and doc.stage(98).label == "st098"
    assert [(point.name, point.stage, point.position) for point in doc.points] == [
        ("spot", 98, (1.0, 2.0, 3.0))
    ]
    assert not doc.dirty and doc.session is None and doc.game is None
    assert MapDocument.untitled(4).row == 4 and MapDocument.untitled().name == "untitled"
    assert MapDocument.untitled().path is None


def test_save_where_asked(tmp_path: Path):
    doc = MapDocument.untitled(2)
    doc.ensure_stage(98).ops.append(MOVE_OP)
    with pytest.raises(ValueError, match=r"^the document has no folder yet: pick one \(Save As"):
        doc.save()
    path = doc.save(tmp_path / "a" / "b" / "snow")
    assert path == tmp_path / "a" / "b" / "snow" / "map.toml" and doc.name == "snow"
    assert doc.directory == tmp_path / "a" / "b" / "snow" and not doc.dirty
    assert (tmp_path / "a" / "b" / "snow" / "st098.json").read_text() == (
        json.dumps([MOVE_OP], indent=1) + "\n"
    )
    again = doc.save(tmp_path / "elsewhere" / "any.toml")
    assert again == tmp_path / "elsewhere" / "map.toml" and doc.name == "snow"
    assert (tmp_path / "elsewhere" / "st098.json").is_file()
    doc.save(tmp_path / "third" / "map.toml")
    assert (tmp_path / "third" / "map.toml").is_file() and doc.directory == tmp_path / "third"
    named = MapDocument("fixed", None, tmp_path / "x")
    named.save(tmp_path / "y")
    assert named.name == "fixed"


def test_save_nested_lists_and_encoding(tmp_path: Path):
    doc = MapDocument("camp", None, tmp_path / "doc")
    entry = doc.ensure_stage(98, "lists/deep/st098.json")
    entry.ops.append({"op": "texture", "slot": 0, "png": "täx.png"})
    path = doc.save()
    assert (tmp_path / "doc" / "lists" / "deep" / "st098.json").read_bytes().decode("utf-8") == (
        json.dumps(entry.ops, indent=1) + "\n"
    )
    assert "t\\u00e4x" in (tmp_path / "doc" / "lists" / "deep" / "st098.json").read_text()
    assert tomllib.loads(path.read_text()) == {
        "map": {"name": "camp"},
        "stage": [{"number": 98, "ops": "lists/deep/st098.json"}],
    }
    assert not doc.dirty


def test_save_sets_session_folder(scene, tmp_path: Path):
    doc = MapDocument("camp", None, tmp_path / "doc")
    doc.session = EditSession(scene)
    assert doc.session.base_dir is None
    doc.save()
    assert doc.session.base_dir == tmp_path / "doc"


def test_manifest_and_dirty(tmp_path: Path):
    doc = MapDocument("camp", 7, tmp_path, "words", {"zeta": 1})
    assert doc.manifest() == {"map": {"name": "camp", "row": 7, "description": "words", "zeta": 1}}
    assert MapDocument("a").manifest() == {"map": {"name": "a"}}
    doc.ensure_stage(98, ops=[MOVE_OP])
    doc.ensure_stage(99)
    assert doc.manifest()["stage"] == [{"number": 98, "ops": "st098.json"}]
    assert [entry.number for entry in doc.kept()] == [98] and doc.dirty
    doc.points.append(Point("spot", 98, (1.0, 2.0, 3.0)))
    assert doc.manifest()["point"] == points.dump(doc.points)
    doc.save()
    assert not doc.dirty
    doc.stage(98).ops.append(MOVE_OP)
    assert not doc.dirty  # nothing told the document: the answer is cached
    doc.touch()
    assert doc.dirty
    doc.save()
    assert not doc.dirty


def test_a_row_alone_is_not_a_change(tmp_path: Path):
    doc = MapDocument("camp", 7, tmp_path)
    doc.touch()
    assert not doc.dirty
    doc.ensure_stage(98, ops=[MOVE_OP], row=3)
    assert doc.row == 7 and doc.dirty
    assert MapDocument("a").ensure_stage(5, row=3).number == 5


def test_ensure_stage_shares_lists():
    doc = MapDocument.untitled()
    first = doc.ensure_stage(98, row=11)
    assert doc.row == 11 and first.ops == [] and first.ops_file == "st098.json"
    twin = doc.ensure_stage(107, "st098.json")
    assert twin.ops is first.ops and doc.ensure_stage(98) is first
    own = doc.ensure_stage(110, ops=[MOVE_OP])
    assert own.ops == [MOVE_OP] and own.ops_file == "st110.json"
    assert doc.ensure_stage(120, "st098.json", row=99).ops is first.ops and doc.row == 11
    assert doc.shared_lists() == {"st098.json": [98, 107, 120], "st110.json": [110]}


def test_points(tmp_path: Path):
    doc = MapDocument.untitled()
    spot = Point("spot", 98, (1.0, 2.0, 3.0))
    doc.put_point(spot)
    assert doc.point("spot") is spot and doc.point("none") is None and doc.dirty
    other = Point("other", 98, (4.0, 5.0, 6.0))
    doc.put_point(other)
    with pytest.raises(points.PointError, match="a point is already named other"):
        doc.put_point(Point("other", 98, (0.0, 0.0, 0.0)))
    renamed = Point("moved", 98, (7.0, 8.0, 9.0))
    doc.put_point(renamed, replacing="spot")
    assert [point.name for point in doc.points] == ["moved", "other"]
    doc.put_point(Point("other", 98, (0.0, 0.0, 1.0)), replacing="other")
    assert doc.point("other").position == (0.0, 0.0, 1.0) and len(doc.points) == 2
    with pytest.raises(points.PointError):
        doc.put_point(Point("", 98, (0.0, 0.0, 0.0)))
    assert len(doc.points) == 2
    doc.remove_point("moved")
    assert [point.name for point in doc.points] == ["other"]
    assert doc.new_point_name() == "point_1" and doc.new_point_name("wall") == "wall_1"
    doc.points.append(Point("point_1", 98, (0.0, 0.0, 0.0)))
    assert doc.new_point_name() == "point_2"


def test_findings_say_what_is_missing(tmp_path: Path, game: Extracted):
    empty = MapDocument("a", None, tmp_path)
    (finding,) = empty.findings()
    assert (finding.level, finding.code, finding.message) == (
        "warning",
        "no-stages",
        "the document names no stage",
    )
    assert finding.fix == "Open an area in Areas and edit it: the document names it then."
    assert MapDocument.untitled().findings() == []
    doc = MapDocument("a", None, tmp_path)
    doc.ensure_stage(98, ops=[MOVE_OP])
    doc.ensure_stage(139, "st098.json")
    by_code = {item.code: item for item in doc.findings()}
    shared = by_code["shared-list"]
    assert (shared.level, shared.message, shared.where) == (
        "info",
        "st098.json is used by st098, st139",
        "st098.json",
    )
    assert shared.fix == "Nothing to change if you meant it."
    skipped = by_code["no-evidence"]
    assert skipped.level == "warning" and skipped.message.endswith(
        "checks that need a stage were skipped"
    )
    assert skipped.fix == "Set MHFU_DATA to the extracted game and start the studio again."
    doc.game = game
    doc.ensure_stage(5)
    bad = [item for item in doc.findings() if item.code == "no-stage"]
    assert len(bad) == 1 and bad[0].level == "error" and bad[0].target == (5, None)
    assert bad[0].fix == "Check the area's number in map.toml, or extract the game again."
    assert bad[0].where == stage_title(5)
    with pytest.raises(ValueError, match="^no extracted game: set MHFU_DATA$"):
        MapDocument("a").file(98)


def test_check_file(tmp_path: Path):
    doc = MapDocument("a", None, tmp_path / "doc")
    doc.ensure_stage(98, ops=[{**MOVE_OP, "vertices": [0]}])
    path = doc.save()
    assert check_file(path).name == "a"
    doc.stage(98).ops.append({"op": "warp"})
    path = doc.save()
    with pytest.raises(DocumentError, match="`warp` is not an op"):
        check_file(path)


def test_export(tmp_path: Path, game: Extracted):
    doc = MapDocument("camp", 11, tmp_path / "doc")
    doc.game = game
    ops = [
        {"op": "move", "group": 1, "vertices": [0, 1], "by": [0, 40, 0]},
        {"op": "collision", "group": None, "solid_box": [100, 0, 100, 300, 200, 300]},
        {"op": "texture", "slot": 1, "rgb": [9, 9, 9]},
    ]
    doc.ensure_stage(139, ops=ops)
    doc.ensure_stage(98)
    out = tmp_path / "out"
    manifest = doc.export(out)
    assert json.loads((out / "export.json").read_text()) == manifest
    assert (manifest["schema"], manifest["name"], manifest["row"]) == (1, "camp", 11)
    (entry,) = manifest["stages"]
    assert (entry["stage"], entry["ops"]) == (139, 3)
    sub0 = entry["mesh"]["0"]
    assert sub0["file"] == "st139_sub0.bin" and sub0["safe"] is True and sub0["applied"] == 1
    assert sub0["size"] == (out / "st139_sub0.bin").stat().st_size
    edited = mesh.edit(doc.file(139), 0, ops, tmp_path)
    assert (sub0["bytes"], sub0["runs"]) == (
        sum(length for _, length in edited.runs()),
        len(edited.runs()),
    )
    assert (out / "st139_sub0.bin").read_bytes() == edited.data
    assert set(entry["mesh"]) == {"0"} and sub0["runs"] >= 1 and sub0["bytes"] >= 1
    plan = json.loads((out / "st139_collision.json").read_text())
    assert entry["collision"] == {
        "file": "st139_collision.json",
        "moved": 0,
        "added": 12,
        "cells": sum(len(cells) for cells in plan["cells"].values()),
    }
    bank = textures.build(doc.file(139), ops, tmp_path)
    assert entry["texture"] == {"file": "st139_sub1.bin", "size": len(bank.data)}
    assert (out / "st139_sub1.bin").read_bytes() == bank.data
    assert sorted(path.name for path in out.iterdir()) == [
        "export.json",
        "st139_collision.json",
        "st139_sub0.bin",
        "st139_sub1.bin",
    ]


def test_export_skips_unsafe(tmp_path: Path, game: Extracted):
    doc = MapDocument("camp", None, None)
    doc.game = game
    doc.ensure_stage(139, ops=[{"op": "texture", "slot": 1, "rgb": [9, 9, 9]}])
    manifest = doc.export(tmp_path / "nested" / "out")
    (entry,) = manifest["stages"]
    assert entry["mesh"] == {} and entry["collision"] is None
    assert entry["texture"]["file"] == "st139_sub1.bin" and manifest["row"] is None
    assert sorted(path.name for path in (tmp_path / "nested" / "out").iterdir()) == [
        "export.json",
        "st139_sub1.bin",
    ]
