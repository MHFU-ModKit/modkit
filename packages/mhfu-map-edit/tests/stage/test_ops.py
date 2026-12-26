# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from pathlib import Path

import pytest
from mhfu_map_edit import evidence
from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.file import StageFile
from PIL import Image

GOOD = [
    {
        "op": "transform",
        "sub": 0,
        "group": 0,
        "vertices": [0, 1],
        "pivot": [0, 0, 0],
        "by": [1, 2, 3],
        "rotate": [0, 90, 0],
        "scale": [1, 1, 1],
        "matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        "selection": {"kind": "group", "parts": [0]},
    },
    {
        "op": "move",
        "group": 0,
        "sphere": [0, 0, 0, 100],
        "by": [10, 0, 0],
        "solid": True,
        "collision": {"chunks": [1]},
    },
    {"op": "move", "group": None, "box": [0, 0, 0, 1, 1, 1], "by": [0, 5, 0]},
    {
        "op": "pack",
        "group": 0,
        "obj": "quad.obj",
        "prims": [0, 1],
        "uv": "planar",
        "colour": [10, 20, 30],
        "collapse": True,
        "reindex": True,
        "solid": "box",
        "chunk": None,
    },
    {"op": "sculpt", "group": 1, "obj": "tetra.obj", "first": 1, "collapse": False},
    {"op": "replace", "sub": 2, "group": 0, "obj": "quad.obj", "uv": "obj"},
    {"op": "clear", "group": 0, "prims": [3], "solid": True, "box": [0, 0, 0, 9, 9, 9]},
    {"op": "material", "group": 1, "rgba": [1, 2, 3, 4], "ambient": [5, 6, 7, 8], "texture": 1},
    {
        "op": "collision",
        "group": None,
        "chunk": 1,
        "tri": 0,
        "verts": [[0, 0, 0], [0, 0, 9], [9, 0, 0]],
        "flags": {"material": 10},
    },
    {"op": "collision", "chunk": 0, "tris": [0, 1], "delete": True},
    {"op": "collision", "group": None, "chunk": None, "add": [[[0, 0, 0], [0, 0, 9], [9, 0, 0]]]},
    {
        "op": "collision",
        "group": None,
        "solid_box": [0, 0, 0, 9, 9, 9],
        "inflate": 2,
        "flags": 0x10500,
    },
    {"op": "texture", "slot": 0, "png": "img.png", "keep_palette": True},
    {"op": "texture", "slot": 1, "from": {"stage": 2, "slot": 0}},
    {"op": "texture", "slot": 1, "rgb": [255, 0, 255]},
]


def _codes(ops: list[dict], **kwargs) -> list[str]:
    return [finding.code for finding in stage_ops.check(ops, **kwargs)]


def test_every_kind_passes():
    assert {operation["op"] for operation in GOOD} == set(stage_ops.KINDS)
    assert stage_ops.check(GOOD) == []


@pytest.mark.parametrize(
    ("operation", "code"),
    [
        ({"op": "add", "group": 0, "obj": "x.obj"}, "retired-op"),
        ({"op": "climb", "group": None, "chunk": 0, "tri": 1}, "retired-op"),
        ({"op": "warp"}, "unknown-op"),
        ({"op": "move", "group": 0, "by": [1, 2]}, "bad-value"),
        ({"op": "move", "group": 0, "box": [0, 0, 0, 1, 1, 1]}, "no-offset"),
        ({"op": "move", "group": 0, "by": [0, 0, 0]}, "no-selector"),
        ({"op": "transform", "group": 0, "vertices": [0], "matrix": [1, 2, 3]}, "bad-value"),
        ({"op": "transform", "vertices": [0]}, "no-group"),
        ({"op": "transform", "group": None, "vertices": [0]}, "no-group"),
        ({"op": "pack", "group": 0}, "no-obj"),
        ({"op": "pack", "group": 0, "obj": "a.obj", "uv": "zero"}, "bad-value"),
        ({"op": "clear", "group": 0, "sub": 1}, "bad-sub"),
        ({"op": "clear", "group": -1}, "bad-value"),
        ({"op": "material", "group": 0, "texture": 300}, "bad-value"),
        ({"op": "collision", "group": 3, "tri": 0}, "not-collision-only"),
        ({"op": "collision", "chunk": 0}, "no-selector"),
        (
            {"op": "collision", "tris": [1, 2], "verts": [[0, 0, 0], [1, 0, 0], [0, 0, 1]]},
            "bad-value",
        ),
        ({"op": "collision", "tri": 1, "flags": {"material": 300}}, "bad-value"),
        ({"op": "collision", "tri": 1, "flags": {"colour": 3}}, "bad-value"),
        ({"op": "collision", "chunk": None, "tri": 1}, "bad-value"),
        ({"op": "texture", "png": "a.png"}, "no-slot"),
        ({"op": "texture", "slot": 0}, "no-source"),
        ({"op": "texture", "slot": 0, "png": "a.png", "rgb": [0, 0, 0]}, "no-source"),
        ({"op": "texture", "slot": 0, "rgb": [0, 0, 0], "group": 1}, "unknown-key"),
    ],
)
def test_faults(operation: dict, code: str):
    assert code in _codes([operation])


TRI = [[0, 0, 0], [1, 0, 0], [0, 0, 1]]
RETIRED_ADD = (
    "no writer acts on `add`: the editor's Add panel writes `pack`: "
    "an OBJ packed into a group's primitives"
)
RETIRED_CLIMB = (
    "no writer acts on `climb`: a climbable wall is a `collision` op with flags.climb true"
)
UNKNOWN_WARP = "`warp` is not an op (" + ", ".join(stage_ops.KINDS) + ")"
UNKNOWN_NONE = "`None` is not an op (" + ", ".join(stage_ops.KINDS) + ")"
MOVE = {"op": "move", "group": 0, "by": [1, 2, 3]}


def bad(message: str) -> list[tuple[str, str, str]]:
    return [("error", "bad-value", message)]


SAID = [
    (
        {"op": "clear", "group": 0, "sub": 1},
        [("error", "bad-sub", "sub is 0 (terrain) or 2 (props), not 1")],
    ),
    (
        {"op": "transform", "vertices": [0]},
        [("error", "no-group", "transform needs a group (null for collision only)")],
    ),
    (
        {"op": "transform", "group": None, "vertices": [0]},
        [("error", "no-group", "transform edits a group; only move and clear take null")],
    ),
    ({"op": "clear", "group": -1}, bad("group is a vertex group index")),
    ({"op": "clear", "group": None}, []),
    (
        {**MOVE, "group": 0},
        [("error", "no-selector", "move needs vertices, sphere or box")],
    ),
    ({**MOVE, "collision": {"box": [0] * 6}}, []),
    ({**MOVE, "collision": {"sphere": [0, 0, 0, 1]}}, []),
    (
        {**MOVE, "vertices": [0], "collision": 5},
        bad("collision is {sphere, box, chunks}"),
    ),
    (
        {**MOVE, "vertices": [0], "collision": {"huh": 1}},
        bad("collision is {sphere, box, chunks}"),
    ),
    (
        {**MOVE, "vertices": [0], "collision": {"sphere": [1, 2, 3]}},
        bad("collision sphere is [x, y, z, radius]"),
    ),
    (
        {**MOVE, "vertices": [0], "collision": {"box": [1, 2]}},
        bad("collision box is [x0, y0, z0, x1, y1, z1]: 6 numbers"),
    ),
    (
        {**MOVE, "vertices": [0], "collision": {"chunks": "a"}},
        bad("collision is a list of indices"),
    ),
    (
        {
            **MOVE,
            "vertices": [0],
            "collision": {"sphere": [0, 0, 0, 0], "box": [0] * 6, "chunks": [1]},
        },
        [],
    ),
    ({"op": "pack", "group": 0}, [("error", "no-obj", "pack needs an `obj`")]),
    ({"op": "sculpt", "group": 0}, [("error", "no-obj", "sculpt needs an `obj`")]),
    ({"op": "replace", "group": 0}, [("error", "no-obj", "replace needs an `obj`")]),
    ({"op": "replace", "group": 0, "obj": "a.obj"}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "prims": [1], "first": 1},
        [("warning", "prims-and-range", "`prims` overrides `first` and `count`")],
    ),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "prims": [1], "count": 1},
        [("warning", "prims-and-range", "`prims` overrides `first` and `count`")],
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "prims": [1]}, []),
    ({"op": "pack", "group": 0, "obj": "a.obj", "first": 1, "count": 1}, []),
    (
        {"op": "material", "group": 0},
        [("warning", "no-change", "material changes nothing without rgba, ambient or texture")],
    ),
    ({"op": "material", "group": 0, "rgba": [1, 2, 3, 4]}, []),
    ({"op": "material", "group": 0, "ambient": [1, 2, 3, 4]}, []),
    ({"op": "material", "group": 0, "texture": 3}, []),
    (
        {"op": "collision", "group": 3, "tri": 0},
        [("error", "not-collision-only", "a collision op carries `group: null` or none")],
    ),
    (
        {"op": "collision", "sub": 0, "tri": 0},
        [("warning", "unknown-key", "`sub` means nothing to `collision`")],
    ),
    (
        {"op": "collision", "chunk": 0},
        [("error", "no-selector", "collision needs tri, tris, add or solid_box")],
    ),
    ({"op": "collision", "tri": 1, "tris": [2]}, []),
    ({"op": "collision", "tri": 1}, []),
    ({"op": "collision", "tris": [1]}, []),
    ({"op": "collision", "add": [TRI]}, []),
    ({"op": "collision", "solid_box": [0] * 6}, []),
    ({"op": "collision", "tri": 1, "verts": TRI}, []),
    (
        {"op": "collision", "tris": [1, 2], "verts": TRI},
        bad("verts moves one triangle: give `tri`, not `tris`"),
    ),
    (
        {"op": "collision", "tri": 1, "tris": [2], "verts": TRI},
        bad("verts moves one triangle: give `tri`, not `tris`"),
    ),
    (
        {"op": "collision", "add": [TRI], "verts": TRI},
        bad("verts moves one triangle: give `tri`, not `tris`"),
    ),
    (
        {"op": "collision", "add": [TRI], "delete": True},
        [("error", "no-selector", "delete needs tri or tris")],
    ),
    ({"op": "collision", "tri": 1, "delete": True}, []),
    ({"op": "collision", "tris": [1], "delete": True}, []),
    ({"op": "collision", "add": [TRI], "delete": False}, []),
    (
        {"op": "collision", "chunk": None, "tri": 1},
        bad("a triangle is named within a chunk, not null"),
    ),
    ({"op": "collision", "chunk": None, "add": [TRI]}, []),
    ({"op": "add", "group": 0}, [("error", "retired-op", RETIRED_ADD)]),
    ({"op": "climb"}, [("error", "retired-op", RETIRED_CLIMB)]),
    ({"op": "warp"}, [("error", "unknown-op", UNKNOWN_WARP)]),
    ({}, [("error", "unknown-op", UNKNOWN_NONE)]),
    (
        {**MOVE, "vertices": [0], "huh": 1},
        [("warning", "unknown-key", "`huh` means nothing to `move`")],
    ),
    ({**MOVE, "vertices": [0], "sub": 2}, []),
    (
        {"op": "texture", "slot": 0, "rgb": [0, 0, 0], "group": 1},
        [("warning", "unknown-key", "`group` means nothing to `texture`")],
    ),
    (
        {**MOVE, "vertices": [0], "by": [1, 2]},
        bad("by is [x, y, z]: 3 numbers"),
    ),
    (
        {**MOVE, "vertices": [0], "by": [1, 2, True]},
        bad("by is [x, y, z]: 3 numbers"),
    ),
    (
        {**MOVE, "vertices": [0], "by": [1, 2, float("inf")]},
        bad("by is [x, y, z]: 3 numbers"),
    ),
    ({**MOVE, "vertices": [0], "by": (1, 2, 3)}, []),
    ({**MOVE, "vertices": [0], "by": [1, 2, 3.5]}, []),
    ({**MOVE, "vertices": "a"}, bad("vertices is a list of indices")),
    ({**MOVE, "vertices": [0, -1]}, bad("vertices is a list of indices")),
    ({**MOVE, "vertices": [True]}, bad("vertices is a list of indices")),
    ({**MOVE, "vertices": []}, []),
    ({**MOVE, "sphere": [1, 2, 3]}, bad("sphere is [x, y, z, radius]")),
    ({**MOVE, "sphere": [1, 2, 3, -1]}, bad("sphere is [x, y, z, radius]")),
    ({**MOVE, "sphere": [1, 2, 3, 0]}, []),
    (
        {**MOVE, "box": [1] * 5},
        bad("box is [x0, y0, z0, x1, y1, z1]: 6 numbers"),
    ),
    ({"op": "pack", "group": 0, "obj": ""}, bad("obj is a file name")),
    ({"op": "pack", "group": 0, "obj": 5}, bad("obj is a file name")),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "first": -1},
        bad("first is an index"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "first": 0}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "collapse": 1},
        bad("collapse is true or false"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "reindex": False}, []),
    ({"op": "pack", "group": 0, "obj": "a.obj", "uv": "obj"}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "uv": "x"},
        bad("uv is one of keep, obj, planar"),
    ),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "colour": [1, 2]},
        bad("colour is 3 or 4 values 0..255"),
    ),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "colour": [1, 2, 300]},
        bad("colour is 3 or 4 values 0..255"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "colour": [0, 255, 7, 8]}, []),
    (
        {"op": "material", "group": 0, "rgba": [1, 2, 3]},
        bad("rgba is 4 values 0..255"),
    ),
    ({"op": "material", "group": 0, "texture": 255}, []),
    (
        {"op": "material", "group": 0, "texture": 256},
        bad("texture is a bank slot 0..255"),
    ),
    (
        {"op": "material", "group": 0, "texture": -1},
        bad("texture is a bank slot 0..255"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "solid": "box"}, []),
    ({"op": "pack", "group": 0, "obj": "a.obj", "solid": False}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "solid": "yes"},
        bad('solid is true, false or "box"'),
    ),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "inflate": -1},
        bad("inflate is a number >= 0"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "inflate": 0}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "chunk": "x"},
        bad("chunk is a chunk number, or null to sort by normal"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "chunk": None}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "chunk": -1},
        bad("chunk is a chunk number, or null to sort by normal"),
    ),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "flags": 1 << 32},
        bad("flags is {climb, surface, material, exclude} or the whole word"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "flags": 0xFFFFFFFF}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "flags": {"surface": 256}},
        bad("flags has surface out of range"),
    ),
    (
        {
            "op": "pack",
            "group": 0,
            "obj": "a.obj",
            "flags": {"surface": 255, "exclude": 0x10000, "material": 256},
        },
        bad("flags has material, exclude out of range"),
    ),
    ({"op": "pack", "group": 0, "obj": "a.obj", "flags": {"exclude": 0xFFFF}}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "flags": {"huh": 1}},
        bad("flags is {climb, surface, material, exclude} or the whole word"),
    ),
    ({"op": "collision", "tri": 1, "flags": {"climb": False, "material": 0}}, []),
    (
        {"op": "collision", "tri": 1, "flags": {"climb": 1}},
        bad("flags has climb neither true nor false"),
    ),
    (
        {"op": "collision", "tri": 1, "flags": {"climb": True, "surface": 1}},
        bad("flags has both climb and surface: climb picks the surface"),
    ),
    ({"op": "transform", "group": 0, "vertices": [0], "matrix": [[1, 0, 0, 0]] * 4}, []),
    ({"op": "transform", "group": 0, "vertices": [0], "matrix": [1] * 16}, []),
    (
        {"op": "transform", "group": 0, "vertices": [0], "matrix": [[1] * 4] * 3},
        bad("matrix is 16 numbers"),
    ),
    (
        {"op": "transform", "group": 0, "vertices": [0], "matrix": [[1] * 4] * 3 + [[True] * 4]},
        bad("matrix is 16 numbers"),
    ),
    (
        {"op": "transform", "group": 0, "vertices": [0], "matrix": "x"},
        bad("matrix is 16 numbers"),
    ),
    (
        {"op": "collision", "add": [[[0, 0, 0], [1, 0, 0]]]},
        bad("add is triangles of three [x, y, z]"),
    ),
    (
        {"op": "collision", "add": [[[0, 0, 0], [1, 0, 0], [0, 0]]]},
        bad("add is triangles of three [x, y, z]"),
    ),
    ({"op": "collision", "add": [TRI, TRI]}, []),
    (
        {"op": "collision", "add": "x"},
        bad("add is triangles of three [x, y, z]"),
    ),
    (
        {"op": "collision", "tri": 1, "verts": [[0, 0, 0], [1, 0, 0]]},
        bad("verts is three [x, y, z]"),
    ),
    ({"op": "collision", "tri": 1, "verts": TRI}, []),
    (
        {"op": "texture", "slot": 0, "from": {"stage": 1}},
        bad("from is {stage, slot}"),
    ),
    (
        {"op": "texture", "slot": 0, "from": {"stage": 1, "slot": -1}},
        bad("from is {stage, slot}"),
    ),
    ({"op": "texture", "slot": 0, "from": {"stage": 1, "slot": 0}}, []),
    (
        {"op": "texture", "slot": 0, "from": [1, 0]},
        bad("from is {stage, slot}"),
    ),
    ({"op": "texture", "slot": 0, "png": ""}, bad("png is a file name")),
    (
        {"op": "texture", "slot": 0, "rgb": [1, 2]},
        bad("rgb is 3 values 0..255"),
    ),
    (
        {"op": "texture", "slot": 0, "rgb": [1, 2, 256]},
        bad("rgb is 3 values 0..255"),
    ),
    (
        {"op": "texture", "slot": 0, "rgb": [0, 255, 7], "keep_palette": 1},
        bad("keep_palette is true or false"),
    ),
    ({"op": "texture", "slot": -1, "rgb": [0, 0, 0]}, bad("slot is an index")),
    ({"op": "texture", "slot": 0, "rgb": [0, 0, 0], "keep_palette": True}, []),
    (
        {"op": "transform", "group": 0, "vertices": [0], "margin": -1},
        bad("margin is a number >= 0"),
    ),
    ({"op": "transform", "group": 0, "vertices": [0], "margin": 0}, []),
    ({"op": "transform", "group": 0, "vertices": [0], "selection": {"any": 1}}, []),
    (
        {"op": "transform", "group": 0, "vertices": [0], "rotate": [0, 0]},
        bad("rotate is degrees about x, y, z: 3 numbers"),
    ),
    (
        {"op": "transform", "group": 0, "vertices": [0], "pivot": [0, 0]},
        bad("pivot is [x, y, z]: 3 numbers"),
    ),
    ({"op": "clear", "group": 0, "collision": {"chunks": [0, 1]}}, []),
    ({"op": "clear", "group": 0, "prims": [0], "chunks": [1]}, []),
    (
        {"op": "pack", "group": 0, "obj": "a.obj", "collision_obj": ""},
        bad("collision_obj is a file name"),
    ),
]


@pytest.mark.parametrize(("operation", "said"), SAID, ids=range(len(SAID)))
def test_said(operation: dict, said: list):
    assert [(item.level, item.code, item.message) for item in stage_ops.check([operation])] == said


def test_levels_and_where():
    (finding,) = stage_ops.check([{"op": "material", "group": 0}], where="st098")
    assert (finding.level, finding.code, finding.target) == ("warning", "no-change", (None, 0))
    assert finding.where == "st098, edit 1"
    assert stage_ops.check([{"op": "move", "group": 0, "box": [0] * 6, "by": [0] * 3, "huh": 1}])[
        0
    ].level == ("warning")


def test_missing_assets(tmp_path: Path):
    (tmp_path / "quad.obj").write_text("")
    ops = [
        {"op": "pack", "group": 0, "obj": "quad.obj"},
        {"op": "texture", "slot": 0, "png": "no.png"},
    ]
    assert _codes(ops, base_dir=tmp_path) == ["missing-asset"]


def test_halves():
    assert [stage_ops.sub_of(operation) for operation in GOOD[:6]] == [0, 0, None, 0, 0, 2]
    assert (
        stage_ops.sub_of(GOOD[8]) is None
        and stage_ops.sub_of({"op": "clear", "group": 0, "sub": 1}) is None
    )
    assert [stage_ops.touches_collision(operation) for operation in GOOD[:6]] == [
        True,
        True,
        True,
        True,
        False,
        False,
    ]
    assert stage_ops.touches_collision(GOOD[8]) and not stage_ops.touches_collision(GOOD[12])
    assert stage_ops.touches_textures(GOOD[12]) and not stage_ops.touches_textures(GOOD[0])


def test_parse_and_load(tmp_path: Path):
    assert stage_ops.parse({"ops": [{"op": "texture"}]}) == [{"op": "texture"}]
    assert stage_ops.parse({"op": "texture"}) == [{"op": "texture"}]
    with pytest.raises(ValueError):
        stage_ops.parse([1, 2])
    path = tmp_path / "st001.json"
    path.write_text(json.dumps(GOOD))
    assert stage_ops.load(path) == GOOD
    path.write_text("[{")
    with pytest.raises(ValueError):
        stage_ops.load(path)


def test_vertex_range(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "transform", "group": 1, "vertices": [0, 15, 16, 40], "by": [1, 0, 0]},
        {"op": "move", "group": 1, "vertices": [3], "by": [1, 0, 0]},
        {"op": "move", "group": 1, "sphere": [0, 0, 0, 1], "by": [1, 0, 0]},
    ]
    (finding,) = evidence.check(ops, base_dir=assets, stage=stage_file)
    assert (finding.level, finding.code, finding.target) == ("error", "vertex-range", (1, 0))
    assert finding.message == "2 vertex ids past g1's 16 vertices"


def test_resized(stage_file: StageFile, assets: Path):
    Image.new("RGBA", (16, 8)).save(assets / "fits.png")
    Image.new("RGBA", (4, 4)).save(assets / "small.png")
    ops = [
        {"op": "texture", "slot": 0, "png": "fits.png"},
        {"op": "texture", "slot": 0, "png": "small.png"},
    ]
    (finding,) = evidence.check(ops, base_dir=assets, stage=stage_file)
    assert (finding.level, finding.code, finding.target) == ("info", "resized", (1, 1))
    assert finding.message == "small.png is 4x4; slot 0 is 16x8, so it is resized"


def test_evidence(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "transform", "group": 7, "vertices": [0]},
        {"op": "collision", "chunk": 1, "tri": 99, "flags": {"material": 10}},
        {"op": "texture", "slot": 9, "rgb": [1, 2, 3]},
        {"op": "pack", "group": 1, "obj": "tetra.obj", "prims": [3]},
    ]
    found = evidence.check(ops, base_dir=assets, stage=stage_file)
    assert [(finding.code, finding.target) for finding in found] == [
        ("refused", (1, 0)),
        ("did-not-fit", (1, 3)),
        ("no-triangle", (1, 1)),
        ("refused", (1, 2)),
    ]
    assert _codes([{"op": "warp"}, *ops], stage=stage_file) == ["unknown-op"]
    assert found[0].where == "st001, edit 1"
    assert (
        evidence.check(ops, base_dir=assets, stage=stage_file, where="Camp")[1].where
        == "Camp, edit 4"
    )
    assert stage_ops.place("", 0) == "Edit 1"


def test_writers_refuse_a_malformed_op(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "move", "group": 0, "vertices": [0]},
        {"op": "move", "group": None, "box": [0, 0, 0, 1, 1, 1]},
        {"op": "texture", "rgb": [1, 2, 3]},
    ]
    found = evidence.evidence(stage_file, ops, assets)
    assert sorted((finding.code, finding.target, finding.message) for finding in found) == [
        ("refused", (1, 0), "move: move needs `by`"),  # the mesh's and the collision's
        ("refused", (1, 0), "move: move needs `by`"),
        ("refused", (1, 1), "move: move needs `by`"),
        ("refused", (1, 2), "texture: texture needs a `slot`"),
    ]


def test_evidence_needs_clean_list(stage_file: StageFile, assets: Path):
    refused = {"op": "transform", "group": 7, "vertices": [0], "by": [1, 0, 0]}
    found = evidence.check([refused], base_dir=assets, stage=stage_file, where="Camp")
    assert [(item.code, item.where, item.focus) for item in found] == [
        ("refused", "Camp, edit 1", stage_ops.EDIT)
    ]
    assert evidence.check([refused], base_dir=assets, stage=stage_file)[0].where == "st001, edit 1"
    assert [item.code for item in evidence.check([refused], stage=None)] == []
    broken = [{"op": "warp"}, refused]
    assert [item.code for item in evidence.check(broken, stage=stage_file)] == ["unknown-op"]
    assert evidence.check([], stage=stage_file) == []
    assert evidence.evidence(stage_file, [refused], assets)[0].where == "st001, edit 1"
    assert evidence.evidence(stage_file, [], assets) == []


def test_evidence_places_targets(stage_file: StageFile, assets: Path):
    stage_findings = evidence.check(
        [{"op": "texture", "slot": 9, "rgb": [1, 2, 3]}], base_dir=assets, stage=stage_file
    )
    assert [(item.code, item.target) for item in stage_findings] == [("refused", (1, 0))]
    assert stage_findings[0].focus == stage_ops.EDIT


def test_check_names_the_stage(stage_file: StageFile):
    bad = {"op": "warp"}
    (finding,) = stage_ops.check([bad], stage=stage_file)
    assert (finding.where, finding.target, finding.focus) == ("st001, edit 1", (1, 0), "edit")
    (placed,) = stage_ops.check([{"op": "move"}, bad][1:], stage=stage_file, where="Camp")
    assert (placed.where, placed.target) == ("Camp, edit 1", (1, 0))
    (loose,) = stage_ops.check([bad])
    assert (loose.where, loose.target, loose.focus) == ("Edit 1", (None, 0), "edit")
    named = stage_ops.check([bad, bad], where="Camp")
    assert [(item.where, item.target) for item in named] == [
        ("Camp, edit 1", (None, 0)),
        ("Camp, edit 2", (None, 1)),
    ]
    assert stage_ops.edit_number(0) == 1 and stage_ops.place("", 4) == "Edit 5"
    assert stage_ops.place("st9", 4) == "st9, edit 5"


def test_parse_load_errors(tmp_path: Path):
    with pytest.raises(ValueError, match=r"^an edit list is a JSON array of objects$"):
        stage_ops.parse({"ops": 5})
    with pytest.raises(ValueError, match=r"^an edit list is a JSON array of objects$"):
        stage_ops.parse("x")
    assert stage_ops.parse({"ops": []}) == [] and stage_ops.parse([]) == []
    path = tmp_path / "bad.json"
    path.write_text("[{")
    with pytest.raises(ValueError, match=r"^.*bad\.json: Expecting") as error:
        stage_ops.load(path)
    assert error.value.__cause__ is None and error.value.__suppress_context__
    path.write_text('{"ops": [{"op": "texture"}]}')
    assert stage_ops.load(path) == [{"op": "texture"}]
    path.write_bytes('[{"op": "texture", "png": "ä.png"}]'.encode())
    assert stage_ops.load(path)[0]["png"] == "ä.png"


def test_missing_assets_are_named(tmp_path: Path):
    (tmp_path / "there.obj").write_text("")
    ops = [
        {"op": "pack", "group": 0, "obj": "gone.obj", "collision_obj": "there.obj"},
        {"op": "texture", "slot": 0, "png": "gone.png"},
    ]
    found = stage_ops.check(ops, base_dir=tmp_path)
    assert [(item.level, item.code, item.message) for item in found] == [
        ("error", "missing-asset", "obj names gone.obj, which is not there"),
        ("error", "missing-asset", "png names gone.png, which is not there"),
    ]
    assert stage_ops.check(ops) == []
    assert stage_ops.malformed(ops[0]) == "" and stage_ops.malformed({"op": "move"}) != ""
    assert stage_ops.malformed({"op": "move", "group": 0}).count(";") == 1
