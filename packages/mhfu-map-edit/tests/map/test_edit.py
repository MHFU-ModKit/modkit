# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from mhfu.files import Extracted
from mhfu_map_edit import mesh, shapes, testing
from mhfu_map_edit.edit import (
    FACE,
    GROUP,
    OBJECT,
    CollisionSelection,
    EditError,
    EditSession,
    Selection,
    apply,
    compose,
    count,
    decompose,
    describe_op,
    op_key,
    transform_op,
    triangle_name,
)
from mhfu_map_edit.pick import in_rect, pick, pick_collision, ray_faces
from mhfu_map_edit.scene import CLIMB, MapScene, build, open_stage
from mhp_formats.fu.stage import Tri
from mhp_formats.pmo import Pmo
from PIL import Image

QUANTUM = 30000.0 / 32768.0
"""One step of the synthetic stage's positions."""


def _rgb(rgba: bytes) -> bytes:
    """The colour bytes of a 4-byte-per-pixel image, alpha dropped."""
    return np.frombuffer(rgba, np.uint8).reshape(-1, 4)[:, :3].tobytes()


def test_compose_decompose():
    pivot = (100.0, 20.0, -50.0)
    for shift, rot, scale in (
        ((10, 0, 0), (0, 0, 0), (1, 1, 1)),
        ((0, 5, 0), (0, 45, 0), (1, 1, 1)),
        ((3, 4, 5), (10, -20, 30), (2, 0.5, 1.5)),
        ((0, 0, 0), (0, 0, 90), (1, 1, 1)),
    ):
        matrix = compose(pivot=pivot, by=shift, rotate=rot, scale=scale)
        decomposed = decompose(matrix, pivot)
        assert np.allclose(decomposed["by"], shift) and np.allclose(decomposed["rotate"], rot)
        assert np.allclose(decomposed["scale"], scale)
        assert np.allclose(apply(matrix, np.array([pivot]))[0], np.add(pivot, shift), atol=1e-3)
    matrix = compose(pivot=(1, 2, 3), by=(4, 5, 6), rotate=(10, 20, 30))
    assert np.allclose(mesh.transform_matrix(transform_op((0, 1), [0], matrix, (1, 2, 3))), matrix)
    operation = transform_op((0, 1), [0], matrix, (1, 2, 3))
    del operation["matrix"]
    assert np.allclose(mesh.transform_matrix(operation), matrix, atol=1e-6)


def test_picking():
    vertices = np.array([[0, 0, 0], [10, 0, 0], [0, 0, 10]], np.float32)
    triangles = np.array([[0, 1, 2]], np.int32)
    for direction in ((0, -1, 0), (0, 1, 0)):
        distances, hit = ray_faces((2.0, -5.0 * direction[1], 2.0), direction, vertices, triangles)
        assert hit[0] and abs(distances[0] - 5.0) < 1e-6
    assert np.isinf(ray_faces((20.0, 5.0, 20.0), (0, -1, 0), vertices, triangles)[0][0])
    points = np.array([[10, 10, 0.5], [50, 50, 0.5], [30, 30, 2.0], [-5, 30, 0.5]])
    assert in_rect(points, 0, 0, 40, 40).tolist() == [True, False, False, False]


def test_pick_scene(scene: MapScene):
    down = (0, -1, 0)
    hit = pick(scene, (400.0, 5000.0, 400.0), down)
    assert hit is not None and hit.key == (0, 1) and abs(hit.point[1] - 100) < 1.0
    under = pick(scene, (400.0, 5000.0, 400.0), down, hidden=[(0, 1)])
    assert under is not None and under.key == (0, 0)
    assert pick(scene, (-8000.0, 5000.0, -8000.0), down) is None
    assert pick(scene, (-8000.0, 5000.0, -8000.0), down, backdrop=True) is not None
    assert pick_collision(scene, (500.0, 100.0, 500.0), down) == (1, 1, pytest.approx(100.0))
    assert pick_collision(scene, (500.0, 100.0, 500.0), down, chunks=[0]) is None


def test_selection_algebra(scene: MapScene):
    first = Selection.object(scene, (0, 1), 0)
    second = Selection.object(scene, (0, 1), 1)
    both = first.add(second)
    assert both.vertex_count == 98 and both.parts[(0, 1)] == [0, 1] and both.straddling(scene) == 0
    assert both.face_count(scene) == 144 and both.describe() == "2 objects in group 1"
    back = both.toggle(scene, second)
    assert back.vertex_count == 49 and back.parts[(0, 1)] == [0]
    assert back.toggle(scene, first).empty
    group = Selection.group(scene, (0, 0))
    assert group.kind == GROUP and group.vertex_count == 81
    assert group.remove(scene, (0, 0), 0).empty
    face = Selection.face(scene, (0, 0), 0)
    assert face.kind == FACE and face.vertex_count == 3 and face.straddling(scene) > 0
    two = face.add(Selection.face(scene, (0, 0), 1))
    assert two.remove(scene, (0, 0), 1).vertex_count == 3
    assert Selection.from_pick(scene, OBJECT, (0, 1), 100).parts == {(0, 1): [1]}
    low, high = second.bounds(scene)
    assert np.allclose(high - low, (300, 0, 300), atol=1)
    assert Selection().describe() == "nothing selected" and group.describe() == "group 0"


def test_session_preview_commit_undo(scene: MapScene):
    sess = EditSession(scene)
    sel = Selection.object(scene, (0, 1), 1)
    ids = sel.vertices[(0, 1)].copy()
    before = sel.positions(scene).copy()
    matrix = compose(pivot=sel.centroid(scene), by=(550, 193, -1250), rotate=(0, 45, 0))
    sess.begin(sel)
    sess.preview(compose(by=(1, 0, 0)))
    assert np.allclose(sel.positions(scene)[:, 0], before[:, 0] + 1) and sess.previewing
    ops = sess.commit(matrix)
    assert [operation["op"] for operation in ops] == ["transform"] and ops[0]["selection"][
        "parts"
    ] == [1]
    assert 0 in sess.rebuilt and (0, 1) in sess.dirty and sess.can_undo()
    after = scene.group(0, 1).positions[ids].copy()
    assert np.abs(after - apply(matrix, before)).max() < QUANTUM
    again = sel.refresh(scene)
    assert again.vertices[(0, 1)].tolist() == ids.tolist() and len(again.parts[(0, 1)]) == 1
    assert sess.undo() == ops and sess.step_count == 0 and not sess.ops
    assert np.allclose(scene.group(0, 1).positions[ids], before, atol=1e-3)
    assert sess.redo() == ops and len(sess.ops) == 1
    assert np.allclose(scene.group(0, 1).positions[ids], after)
    sess.begin(again)
    sess.preview(compose(by=(9, 9, 9)))
    assert sess.commit(np.eye(4)) == [] and np.allclose(scene.group(0, 1).positions[ids], after)
    budget = sess.budget()
    assert budget["spent"] == 0 and budget["total"] == 128 + 144 + 2 + 8 + 8 and budget["free"] == 0
    assert sess.range_check() == {}
    said = describe_op(ops[0])
    assert said.startswith("group 1: moved by") and said.endswith("turned 0, 45, 0\N{DEGREE SIGN}")


def test_two_transforms_compose(scene: MapScene):
    sess = EditSession(scene)
    sel = Selection.object(scene, (0, 1), 0)
    ids = sel.vertices[(0, 1)]
    before = scene.group(0, 1).positions[ids].copy()
    sess.apply_now(sel, compose(by=(500, 0, 0)))
    sess.apply_now(sel.refresh(scene), compose(by=(0, 300, 0)))
    moved = (scene.group(0, 1).positions[ids] - before).mean(0)
    assert np.abs(moved - (500, 300, 0)).max() < QUANTUM


def test_range_check(scene: MapScene):
    sess = EditSession(scene)
    sess.apply_now(Selection.object(scene, (0, 1), 0), compose(by=(60000, 0, 0)))
    assert sess.range_check() == {} or sess.range_check()[(0, 1)] <= 25


def test_refused_step(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    with pytest.raises(EditError, match="group 9"):
        sess.push([{"op": "transform", "sub": 0, "group": 9, "vertices": [0], "by": [1, 0, 0]}])
    with pytest.raises(EditError, match="needs vertices"):
        sess.push([{"op": "transform", "sub": 0, "group": 1}])
    assert not sess.ops and not sess.can_undo()
    assert sess.push([]) == []


def test_add_remove_budget(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    sel = Selection.object(scene, (0, 1), 1)
    faces0 = scene.group(0, 1).face_count
    cap = sess.capacity((0, 1), sel)
    assert cap == 72 and sess.capacity((0, 1)) == 0
    centroid = sel.centroid(scene)
    vertices, triangles, uvs = shapes.box(
        size=(150, 150, 150), position=(centroid[0], centroid[1], centroid[2])
    )
    name = shapes.next_asset_name(tmp_path, "box")
    shapes.write_obj(tmp_path / name, vertices, triangles, uvs)
    with pytest.raises(EditError, match="no free primitive"):
        sess.add_mesh((0, 1), name, 12)
    with pytest.raises(EditError, match="needs 80"):
        sess.add_mesh((0, 1), name, 80, sacrifice=sel)
    new = sess.add_mesh((0, 1), name, 12, sacrifice=sel, solid="box", colour=(1, 2, 3))
    assert new.vertex_count == 24 and new.face_count(scene) == 12
    low, high = new.bounds(scene)
    assert np.allclose(high - low, (150, 150, 150), atol=2 * QUANTUM)
    assert scene.group(0, 1).face_count == faces0 - 72 + 12
    budget = sess.budget()
    assert budget["spent"] == 1 and budget["free"] <= cap - 12
    assert sum(chunk.triangle_count - chunk.shipped_count for chunk in scene.collision) == 12
    assert sess.ops[-1]["op"] == "pack" and sess.ops[-1]["prims"] == [6, 7, 8, 9, 10, 11]
    ops = sess.remove(new, solid=True)
    assert ops[0]["op"] == "clear" and ops[0]["solid"] and len(ops[0]["box"]) == 6
    assert scene.group(0, 1).face_count == faces0 - 72 and sess.budget()["free"] == cap
    with pytest.raises(EditError, match="no whole primitive"):
        sess.remove(Selection.face(scene, (0, 0), 0))
    sess.undo()
    sess.undo()
    assert scene.group(0, 1).face_count == faces0 and not sess.ops
    assert sum(chunk.triangle_count - chunk.shipped_count for chunk in scene.collision) == 0


def test_add_needs_a_folder(scene: MapScene):
    with pytest.raises(EditError, match="save the document"):
        EditSession(scene).add_mesh((0, 1), "assets/box_1.obj", 12)
    with pytest.raises(EditError, match="save the document"):
        EditSession(scene).import_texture(0, png="a.png")


def test_material_and_texture(scene: MapScene):
    sess = EditSession(scene)
    sess.set_material((0, 1), texture=0)
    assert (
        scene.group(0, 1).texture == 0
        and sess.ops[-1]["mat"] == 1
        and sess.textures_changed is False
    )
    assert sess.material_sharers((0, 3)) == [(0, 2)] and sess.material_sharers((0, 0)) == []
    with pytest.raises(EditError, match="nothing to change"):
        sess.set_material((0, 1))
    sess.undo()
    assert scene.group(0, 1).texture == 1
    pixels = scene.textures[0].rgba
    sess.import_texture(0, rgb=(200, 40, 40))
    assert sess.textures_changed and _rgb(scene.textures[0].rgba) != _rgb(pixels)
    sess.undo()
    assert scene.textures[0].rgba == pixels
    with pytest.raises(EditError, match="needs a png"):
        sess.import_texture(0)
    sess.import_texture(1, from_=(139, 0))
    assert sess.findings == [] or all(finding.level != "error" for finding in sess.findings)


def test_collision_ops(scene: MapScene):
    sess = EditSession(scene)
    sess.set_climbable([(0, 1)])
    assert scene.chunk(0).klass[1] == CLIMB and (0, 1) in scene.climbable()
    sess.set_climbable([(0, 0), (0, 1)], enabled=False)
    assert not scene.climbable()
    sess.collision_delete([(1, 3)])
    assert not scene.chunk(1).alive[3] and 3 not in scene.chunk(1).cells_of(3)
    sess.collision_box((100, 0, 100), (300, 200, 300), flags={"material": 3}, inflate=5)
    assert sum(chunk.triangle_count - chunk.shipped_count for chunk in scene.collision) == 12
    wall = [[100, 0, 1000], [100, 500, 1000], [600, 500, 1000]]
    sess.collision_add([wall], flags={"climb": True}, chunk=0)
    added = scene.chunk(0).triangle_count - 1
    assert scene.chunk(0).klass[added] == CLIMB
    sess.collision_set(0, [added], verts=[[100, 0, 1000], [100, 600, 1000], [600, 600, 1000]])
    assert scene.chunk(0).verts[added][1][1] == 600 and scene.chunk(0).cells_of(added)
    sess.begin_collision(CollisionSelection([(0, added)]))
    sess.preview(compose(by=(0, 100, 0)))
    assert scene.chunk(0).verts[added][0][1] == 100 and sess.collision_preview
    sess.commit(compose(by=(0, 100, 0)))
    assert abs(scene.chunk(0).verts[added][0][1] - 100) < 0.01
    for args in ((0, []), (0, [1, 2])):
        with pytest.raises(EditError):
            sess.collision_set(*args, verts=wall)
    with pytest.raises(EditError):
        sess.collision_delete([])
    with pytest.raises(EditError):
        sess.collision_add([])
    while sess.undo():
        pass
    assert not sess.ops and scene.chunk(1).alive.all() and scene.chunk(0).triangle_count == 2
    assert sess.climb_warnings([(1, 0)]) and sess.climb_warnings([(0, 0), (0, 1)])


def test_replay(scene: MapScene, synth: object, game: Extracted):
    ops = [
        {"op": "transform", "sub": 0, "group": 1, "vertices": [0, 1], "by": [0, 50, 0]},
        {"op": "transform", "sub": 0, "group": 9, "vertices": [0], "by": [0, 50, 0]},
    ]
    sess = EditSession(scene, ops)
    assert sess.ops is ops and not sess.can_undo()
    assert [finding.code for finding in sess.findings if finding.level == "error"] == ["refused"]
    assert scene.group(0, 1).positions[0][1] == pytest.approx(150, abs=QUANTUM)


def test_session_bytes_are_the_writers(camp: MapScene):
    """What the viewport shows after a commit is what the writer exports."""
    sess = EditSession(open_stage(camp.file.game, 98) if camp.file.game else camp)
    session_scene = sess.scene
    sel = Selection.object(session_scene, (0, 11), 17)
    ops = sess.apply_now(
        sel,
        compose(
            pivot=sel.centroid(session_scene),
            by=(550, 193, -1250),
            rotate=(0, 45, 0),
            scale=(1.2,) * 3,
        ),
    )
    ids = np.asarray(ops[0]["vertices"])
    edit = mesh.edit(session_scene.file, 0, json.loads(json.dumps(ops)), Path("."))
    assert edit.safe and len(edit.data) == session_scene.sub_sizes[0]
    pmo = Pmo.from_bytes(edit.data)
    got = np.asarray(pmo.positions(11), np.float32)
    assert np.array_equal(got[ids], session_scene.group(0, 11).positions[ids])


def test_pick_camp(camp: MapScene):
    s30 = next(x for x in camp.spheres if x.id == 30)
    origin, direction = (s30.pos[0], 20000.0, s30.pos[2]), (0, -1, 0)
    hit = pick(camp, origin, direction)
    assert hit is not None and hit.key == (0, 11)
    g11 = camp.group(0, 11)
    assert int((g11.components == g11.components[g11.triangles[hit.face][0]]).sum()) == 169
    below = pick(camp, origin, direction, hidden=[(0, 11)])
    assert below is not None and below.key != (0, 11) and below.distance > hit.distance
    col = pick_collision(camp, origin, direction, chunks=[1])
    assert col is not None and col[0] == 1


DEGREE, TIMES = "\N{DEGREE SIGN}", "\N{MULTIPLICATION SIGN}"

CASES = [
    ({"op": "transform", "group": 8, "by": (0, 100, 0)}, "group 8: moved by 0, 100, 0"),
    ({"op": "move", "group": 8, "by": (0.4, 0.4, 0.4)}, "group 8: no change"),
    ({"op": "move", "group": 8, "by": (0, 0, 1)}, "group 8: moved by 0, 0, 1"),
    ({"op": "transform", "group": 3, "rotate": (0, 45, 0)}, f"group 3: turned 0, 45, 0{DEGREE}"),
    ({"op": "transform", "group": 3, "rotate": (0, 0.4, 0)}, "group 3: no change"),
    ({"op": "transform", "group": 3, "scale": (2, 1, 1)}, f"group 3: scaled {TIMES}2, 1, 1"),
    ({"op": "transform", "group": 3, "scale": (1.004, 1, 1)}, "group 3: no change"),
    (
        {"op": "transform", "group": 3, "by": (5, 0, 0), "rotate": (0, 9, 0), "scale": (1, 1, 3)},
        f"group 3: moved by 5, 0, 0; turned 0, 9, 0{DEGREE}; scaled {TIMES}1, 1, 3",
    ),
    (
        {"op": "move", "group": 4, "sub": 2, "by": (7, 0, 0)},
        "group 4 (second model): moved by 7, 0, 0",
    ),
    ({"op": "move", "group": None, "by": (7, 0, 0)}, "collision: moved by 7, 0, 0"),
    ({"op": "pack", "group": 2, "obj": "/some/dir/rock.obj"}, "added rock.obj into group 2"),
    (
        {"op": "pack", "group": 2, "obj": "rock.obj", "solid": True},
        "added rock.obj into group 2, solid",
    ),
    ({"op": "pack", "group": 2}, "added ? into group 2"),
    ({"op": "clear", "group": 5}, "removed group 5"),
    ({"op": "clear", "group": 5, "prims": [1]}, "removed from group 5 (1 drawing slot)"),
    ({"op": "clear", "group": 5, "prims": [1, 2]}, "removed from group 5 (2 drawing slots)"),
    ({"op": "material", "group": 1}, "group 1: material"),
    ({"op": "material", "group": 1, "texture": 4}, "group 1: texture slot 4"),
    ({"op": "material", "group": 1, "rgba": (1, 2, 3, 4)}, "group 1: colour 1, 2, 3, 4"),
    (
        {"op": "material", "group": 1, "texture": 0, "rgba": (9, 8, 7, 6)},
        "group 1: texture slot 0, colour 9, 8, 7, 6",
    ),
    ({"op": "texture", "slot": 3, "png": "/x/y/wall.png"}, "texture slot 3: wall.png"),
    (
        {"op": "texture", "slot": 3, "from": {"slot": 7, "stage": 98}},
        "texture slot 3: slot 7 of st098",
    ),
    ({"op": "texture", "slot": 3, "rgb": (10, 20, 30)}, "texture slot 3: flat colour 10, 20, 30"),
    ({"op": "texture", "slot": 3}, "texture slot 3: flat colour "),
    ({"op": "collision", "group": None, "solid_box": [0, 1]}, "added a box collider"),
    ({"op": "collision", "group": None, "add": [1]}, "added 1 collision triangle"),
    ({"op": "collision", "group": None, "add": [1, 2]}, "added 2 collision triangles"),
    (
        {"op": "collision", "group": None, "add": [1], "flags": {"climb": True, "material": 9}},
        "added 1 collision triangle: climbable",
    ),
    ({"op": "collision", "group": None, "chunk": 0, "tri": 4}, "changed 1 wall triangle"),
    ({"op": "collision", "group": None, "tri": 4}, "changed 1 floor triangle"),
    ({"op": "collision", "group": None, "chunk": 7, "tri": 4}, "changed 1 collision triangle"),
    (
        {"op": "collision", "group": None, "chunk": 0, "tris": [1, 2], "tri": 9},
        "changed 3 wall triangles",
    ),
    (
        {"op": "collision", "group": None, "tris": [1, 2], "delete": True},
        "deleted 2 floor triangles",
    ),
    ({"op": "collision", "group": None, "tri": 1, "verts": [[0, 0, 0]]}, "moved 1 floor triangle"),
    (
        {"op": "collision", "group": None, "tri": 1, "flags": {"climb": False, "material": 0}},
        "changed 1 floor triangle: not climbable",
    ),
    (
        {"op": "collision", "group": None, "tri": 1, "flags": {"climb": True}},
        "changed 1 floor triangle: climbable",
    ),
    (
        {"op": "collision", "group": None, "tri": 1, "flags": {"material": 5}},
        "changed 1 floor triangle: material 5",
    ),
    (
        {"op": "collision", "group": None, "tri": 1, "flags": {"material": 0, "slope": 2}},
        "changed 1 floor triangle: material 0, slope 2",
    ),
    ({"op": "collision", "group": None, "tri": 1, "flags": {}}, "changed 1 floor triangle"),
    ({"op": "weird", "group": 6}, "weird group 6"),
    ({"op": "weird", "group": None}, "weird collision"),
]


# ASCII ids: pytest escapes a non-ASCII id again on every run after the first in one process
# (mutmut's workers), so the nodeids it recorded would not be found
IDS = [said.encode("ascii", "replace").decode() for _, said in CASES]


@pytest.mark.parametrize(("operation", "said"), CASES, ids=IDS)
def test_describe_op(operation, said):
    assert describe_op(operation) == said


def test_op_key():
    assert op_key({"group": 8}) == (0, 8) and op_key({"group": 8, "sub": 2}) == (2, 8)
    assert op_key({}) == (0, 0) and op_key({"group": None}) is None


def test_count_and_triangle_name():
    assert (count(1, "x"), count(0, "x"), count(2, "x")) == ("1 x", "0 xs", "2 xs")
    assert triangle_name(0, 3) == "wall triangle 3" and triangle_name(1, 3) == "floor triangle 3"
    assert triangle_name(5, 3) == "chunk 5 triangle 3"


def test_transform_op_record():
    matrix = compose(pivot=(1.23456, 2, 3), by=(4.56789, 5, 6), rotate=(10.123456, 20, 30))
    operation = transform_op((2, 7), np.array([4, 5]), matrix, (1.23456, 2, 3), FACE, [3, 9])
    decomposed = decompose(matrix, (1.23456, 2, 3))
    assert operation == {
        "op": "transform",
        "sub": 2,
        "group": 7,
        "vertices": [4, 5],
        "pivot": [1.235, 2.0, 3.0],
        "by": [round(value, 3) for value in decomposed["by"]],
        "rotate": [round(value, 4) for value in decomposed["rotate"]],
        "scale": [1.0, 1.0, 1.0],
        "matrix": [[round(float(value), 8) for value in row] for row in matrix],
        "selection": {"kind": "face", "parts": [3, 9]},
    }
    assert operation["by"] == [4.568, 5.0, 6.0] and operation["rotate"] == [10.1235, 20.0, 30.0]
    assert len({len(str(value)) for value in operation["matrix"][0]}) > 1
    assert transform_op((0, 1), [0], matrix, (0, 0, 0))["selection"] == {
        "kind": "object",
        "parts": [],
    }


def test_decompose_edge_cases():
    flat = decompose(compose(rotate=(0, 90, 0)), (0, 0, 0))
    assert flat["rotate"] == pytest.approx((0, 90, 0)) and flat["scale"] == pytest.approx((1, 1, 1))
    mirrored = decompose(compose(scale=(-2, 1, 1)), (0, 0, 0))
    assert mirrored["scale"] == pytest.approx((-2, 1, 1)) and mirrored["rotate"] == pytest.approx(
        (0, 0, 0)
    )
    zero = decompose(np.diag([0.0, 1.0, 1.0, 1.0]), (0, 0, 0))
    assert zero["scale"] == (0.0, 1.0, 1.0)
    shifted = decompose(compose(pivot=(5, 0, 0), by=(1, 2, 3), scale=(2, 2, 2)), (5, 0, 0))
    assert shifted["by"] == pytest.approx((1, 2, 3))
    assert compose(by=(1, 2, 3))[:3, 3].tolist() == [1, 2, 3]
    assert compose(scale=(2, 3, 4)).diagonal().tolist() == [2, 3, 4, 1]
    points = apply(compose(by=(1, 2, 3)), [[0, 0, 0], [1, 1, 1]])
    assert points.dtype == np.float32 and points.tolist() == [[1, 2, 3], [2, 3, 4]]


def test_selection_kinds_and_ids(scene: MapScene):
    group = Selection.group(scene, (0, 1))
    assert (group.kind, group.vertices[(0, 1)].dtype, group.parts) == (
        GROUP,
        np.int64,
        {(0, 1): [0]},
    )
    assert group.vertices[(0, 1)].tolist() == list(range(98))
    crate = Selection.object(scene, (0, 1), 1)
    assert crate.kind == OBJECT and crate.vertices[(0, 1)].dtype == np.int64
    assert crate.parts == {(0, 1): [1]} and crate.vertices[(0, 1)].tolist() == list(range(49, 98))
    face = Selection.face(scene, (0, 1), 0)
    assert face.kind == FACE and face.parts == {(0, 1): [0]} and face.vertex_count == 3
    assert face.vertices[(0, 1)].tolist() == sorted(scene.group(0, 1).triangles[0].tolist())
    assert Selection().kind == OBJECT and Selection().vertices == {} and Selection().parts == {}
    assert Selection.from_pick(scene, GROUP, (0, 1), 5).kind == GROUP
    assert Selection.from_pick(scene, FACE, (0, 1), 5).parts == {(0, 1): [5]}
    assert Selection.from_pick(scene, OBJECT, (0, 1), 5).parts == {(0, 1): [0]}
    assert Selection.from_pick(scene, "anything", (0, 1), 100).parts == {(0, 1): [1]}


def test_selection_add_keeps_both(scene: MapScene):
    first, second = Selection.object(scene, (0, 1), 0), Selection.object(scene, (0, 1), 1)
    merged = first.add(second).add(first)
    assert merged.parts == {(0, 1): [0, 1]} and merged.vertices[(0, 1)].tolist() == list(range(98))
    assert first.parts == {(0, 1): [0]} and first.vertex_count == 49  # the operands stay whole
    other_group = first.add(Selection.object(scene, (0, 0), 0))
    assert set(other_group.vertices) == {(0, 1), (0, 0)} and other_group.vertex_count == 49 + 81
    assert Selection().add(first).same(first) and other_group.kind == OBJECT
    assert not first.same(second) and not first.same(other_group)
    assert first.same(Selection.object(scene, (0, 1), 0)) and not Selection().same(first)
    assert first.add(second).describe() == "2 objects in group 1"
    assert other_group.describe() == "2 objects in 2 groups"


def test_selection_toggle_and_remove(scene: MapScene):
    first, second = Selection.object(scene, (0, 1), 0), Selection.object(scene, (0, 1), 1)
    both = first.add(second)
    assert both.toggle(scene, first).parts == {(0, 1): [1]}
    assert first.toggle(scene, second).parts == {(0, 1): [0, 1]}
    assert both.remove(scene, (0, 1), 7) is not both and both.remove(scene, (0, 1), 7).same(both)
    assert both.remove(scene, (0, 5), 0).same(both) and both.parts == {(0, 1): [0, 1]}
    group = Selection.group(scene, (0, 1))
    assert group.remove(scene, (0, 1), 0).empty and group.vertex_count == 98
    kept = Selection.face(scene, (0, 0), 0).add(Selection.face(scene, (0, 0), 1))
    shared = set(scene.group(0, 0).triangles[0]) & set(scene.group(0, 0).triangles[1])
    assert shared
    only_first = kept.remove(scene, (0, 0), 1)
    assert only_first.vertices[(0, 0)].tolist() == sorted(scene.group(0, 0).triangles[0].tolist())
    assert only_first.parts == {(0, 0): [0]}
    first_face = Selection.face(scene, (0, 0), 0)
    shared_vertices = kept.remove(scene, (0, 0), 0).vertices[(0, 0)].tolist()
    assert shared_vertices == sorted(scene.group(0, 0).triangles[1].tolist())
    assert set(kept.vertices[(0, 0)].tolist()) >= shared and first_face.kind == FACE


def test_selection_measures(scene: MapScene):
    crate = Selection.object(scene, (0, 1), 1)
    group = scene.group(0, 1)
    assert crate.faces(scene)[(0, 1)].tolist() == group.component_faces(1).tolist()
    assert crate.face_count(scene) == 72 and crate.straddling(scene) == 0
    face = Selection.face(scene, (0, 1), 0)
    assert face.face_count(scene) >= 1 and face.straddling(scene) > 0
    assert crate.positions(scene).shape == (49, 3) and crate.positions(scene).dtype == np.float32
    assert Selection().positions(scene).shape == (0, 3)
    low, high = crate.bounds(scene)
    assert low.tolist() == group.positions[49:].min(0).tolist()
    assert high.tolist() == group.positions[49:].max(0).tolist()
    assert crate.centroid(scene).dtype == np.float64
    assert crate.centroid(scene).tolist() == ((low.astype(np.float64) + high) / 2).tolist()
    empty_low, empty_high = Selection().bounds(scene)
    assert empty_low.tolist() == empty_high.tolist() == [0, 0, 0] and empty_low.dtype == np.float32
    assert Selection().centroid(scene).tolist() == [0, 0, 0] and Selection().empty


def test_selection_refresh(scene: MapScene):
    crate = Selection.object(scene, (0, 1), 1)
    again = crate.refresh(scene)
    assert again.kind == OBJECT and again.vertices[(0, 1)].tolist() == list(range(49, 98))
    assert again.parts == {(0, 1): [1]}
    stale = Selection(OBJECT, {(0, 1): np.array([3, 500, 60]), (7, 7): np.array([1])}, {})
    fresh = stale.refresh(scene)
    assert fresh.vertices[(0, 1)].tolist() == [3, 60] and (7, 7) not in fresh.vertices
    assert fresh.parts == {(0, 1): [0, 1]}
    lonely = scene.group(0, 1)
    lonely.triangles = lonely.triangles[lonely.triangles.max(1) < 49]
    lonely.components = lonely.components.copy()
    assert Selection(OBJECT, {(0, 1): np.array([60])}).refresh(scene).empty
    face = Selection.face(scene, (0, 0), 0)
    refreshed = face.refresh(scene)
    assert refreshed.kind == FACE and refreshed.parts[(0, 0)] == [0]
    assert refreshed.vertices[(0, 0)].tolist() == face.vertices[(0, 0)].tolist()
    whole = Selection(GROUP, {(0, 0): np.array([1]), (3, 3): np.array([1])}).refresh(scene)
    assert whole.vertices[(0, 0)].tolist() == list(range(81)) and whole.parts == {(0, 0): [0]}
    assert (3, 3) not in whole.vertices and whole.vertices[(0, 0)].dtype == np.int64


def test_selection_words(scene: MapScene):
    one = Selection.object(scene, (0, 1), 0)
    assert one.describe() == "1 object in group 1" and Selection().describe() == "nothing selected"
    props = Selection(OBJECT, {(2, 0): np.array([0])}, {(2, 0): [0]})
    assert props.describe() == "1 object in group 0 (second model)"
    faces = Selection.face(scene, (0, 1), 0).add(Selection.face(scene, (0, 1), 1))
    assert faces.describe() == "2 triangles in group 1"
    assert Selection.face(scene, (0, 1), 0).describe() == "1 triangle in group 1"
    assert Selection.group(scene, (0, 0)).add(Selection.group(scene, (0, 1))).describe() == (
        "2 groups"
    )
    assert Selection(GROUP, {(0, 0): np.array([0])}, {(0, 0): [0]}).describe() == "group 0"
    assert count(1, "x") == "1 x" and triangle_name(7, 2) == "chunk 7 triangle 2"


def test_session_starts_clean(scene: MapScene):
    sess = EditSession(scene)
    assert (sess.ops, sess.dirty, sess.rebuilt, sess.findings, sess.log) == (
        [],
        set(),
        set(),
        [],
        [],
    )
    assert not (sess.textures_changed or sess.collision_changed or sess.collision_preview)
    assert sess.revision == 0 and sess.step_count == 0 and not sess.previewing
    assert (
        not sess.can_undo() and not sess.can_redo() and sess.undo() is None and sess.redo() is None
    )
    assert sess.base_dir is None and sess.commit(np.eye(4)) == [] and sess.warnings() == []
    ops = [{"op": "transform", "sub": 0, "group": 1, "vertices": [0], "by": [0, 50, 0]}]
    replayed = EditSession(scene, ops)
    assert replayed.revision == 1 and replayed.rebuilt == {0} and not replayed.can_undo()
    assert replayed.dirty == {(0, 0), (0, 1), (0, 2), (0, 3)}


def test_preview_cancel_and_dirty(scene: MapScene):
    sess = EditSession(scene)
    sel = Selection.object(scene, (0, 1), 0).add(Selection.object(scene, (0, 0), 0))
    before = {key: scene.group(*key).positions[ids].copy() for key, ids in sel.vertices.items()}
    sess.begin(sel)
    assert sess.previewing and not sess.dirty
    sess.preview(compose(by=(0, 10, 0)))
    assert sess.dirty == {(0, 0), (0, 1)}
    for key, ids in sel.vertices.items():
        assert np.allclose(scene.group(*key).positions[ids], before[key] + (0, 10, 0))
    sess.dirty.clear()
    sess.cancel()
    assert sess.dirty == {(0, 0), (0, 1)} and not sess.previewing
    for key, ids in sel.vertices.items():
        assert np.array_equal(scene.group(*key).positions[ids], before[key])
    sess.preview(compose(by=(0, 10, 0)))
    assert sess.dirty == {(0, 0), (0, 1)} and not sess.collision_preview


def test_commit_pivot_and_records(scene: MapScene):
    sess = EditSession(scene)
    sel = Selection.object(scene, (0, 1), 1)
    sess.begin(sel)
    sess.preview(compose(pivot=(5, 5, 5), rotate=(0, 90, 0)))
    (operation,) = sess.commit(compose(pivot=(5, 5, 5), rotate=(0, 90, 0)), pivot=(5, 5, 5))
    assert operation["pivot"] == [5.0, 5.0, 5.0] and operation["selection"] == {
        "kind": "object",
        "parts": [1],
    }
    assert operation["vertices"] == list(range(49, 98)) and operation["sub"] == 0
    assert operation["rotate"][1] == pytest.approx(90) and sess.revision == 1
    assert sess.step_count == 1 and sess.ops == [operation]
    refreshed = sel.refresh(scene)
    centroid = [round(float(value), 3) for value in refreshed.centroid(scene)]
    sess.begin(refreshed)
    (operation,) = sess.commit(compose(by=(1, 0, 0)))
    assert operation["pivot"] == centroid
    sess.begin(sel.refresh(scene).add(Selection.object(scene, (0, 0), 0)))
    assert [item["group"] for item in sess.commit(compose(by=(1, 0, 0)))] == [1, 0]
    assert sess.step_count == 3


def test_push_refusals_and_redo_reset(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    with pytest.raises(EditError, match="`warp` is not an op"):
        sess.push([{"op": "warp"}])
    move = {"op": "transform", "sub": 0, "group": 1, "vertices": [0], "by": [0, 5, 0]}
    (first,) = sess.push([move])
    assert first == move and first is not move
    sess.undo()
    assert sess.can_redo()
    sess.push([move, {**move, "vertices": [1]}])
    assert not sess.can_redo() and sess.step_count == 1 and len(sess.ops) == 2
    assert sess.undo() == sess.redo() and len(sess.ops) == 2 and sess.step_count == 1
    bad = {"op": "transform", "sub": 0, "group": 9, "vertices": [0], "by": [1, 0, 0]}
    revision = sess.revision
    with pytest.raises(EditError, match="group 9"):
        sess.push([bad])
    assert len(sess.ops) == 2 and sess.step_count == 1 and sess.revision == revision + 2
    assert sess.warnings() == [] or all(": " in line for line in sess.warnings())


def test_partial_packs_stay(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    (tmp_path / "tri.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3\n")
    sess.push([{"op": "sculpt", "group": 0, "obj": "tri.obj", "first": 99}])
    assert [finding.code for finding in sess.findings] == ["did-not-fit"] and sess.ops
    assert sess.warnings()[0].startswith("st139, edit 1: ")


def test_add_mesh_records_the_op(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    sel = Selection.object(scene, (0, 1), 1)
    name = shapes.next_asset_name(tmp_path, "box")
    centroid = sel.centroid(scene)
    shapes.write_obj(tmp_path / name, *shapes.box(size=(150, 150, 150), position=tuple(centroid)))
    with pytest.raises(EditError, match="group 1 has no free primitive: select an object in it"):
        sess.add_mesh((0, 1), name, 12)
    with pytest.raises(EditError) as refused:
        sess.add_mesh((0, 1), "assets/big.obj", 80, sacrifice=sel)
    assert str(refused.value) == (
        "big.obj needs 80 triangles; group 1 can draw 72 in those primitives: select more "
        "objects to replace, or a simpler shape"
    )
    assert not sess.ops
    new = sess.add_mesh((0, 1), name, 12, sacrifice=sel, uv="obj", colour=[1, 2, 3], solid="box")
    assert sess.ops == [
        {
            "op": "pack",
            "sub": 0,
            "group": 1,
            "obj": name,
            "prims": [6, 7, 8, 9, 10, 11],
            "uv": "obj",
            "collapse": True,
            "reindex": True,
            "colour": [1, 2, 3],
            "solid": "box",
        }
    ]
    assert new.kind == OBJECT and new.vertices[(0, 1)].dtype == np.int64
    assert new.parts == {(0, 1): [1]} and new.describe() == "1 object in group 1"
    sess.undo()
    plain = sess.add_mesh((0, 1), name, 12, sacrifice=sel)
    assert sess.ops[0] == {
        "op": "pack",
        "sub": 0,
        "group": 1,
        "obj": name,
        "prims": [6, 7, 8, 9, 10, 11],
        "uv": "planar",
        "collapse": True,
        "reindex": True,
    }
    assert plain.vertex_count == 24
    assert sess.capacity((0, 1), sel) == 72 and sess.candidate_prims((0, 1)).tolist() == []
    assert sess.candidate_prims((0, 1), sel).tolist() == [6, 7, 8, 9, 10, 11]
    assert sess.candidate_prims((0, 1), Selection.object(scene, (0, 0), 0)).tolist() == []


def test_remove_records_the_op(scene: MapScene):
    sess = EditSession(scene)
    crate = Selection.object(scene, (0, 1), 1)
    (operation,) = sess.remove(crate, solid=True)
    low, high = scene.group(0, 1).positions[49:98].min(0), scene.group(0, 1).positions[49:98].max(0)
    assert operation["prims"] == [6, 7, 8, 9, 10, 11] and operation["solid"] is True
    assert operation["op"] == "clear" and (operation["sub"], operation["group"]) == (0, 1)
    assert len(operation["box"]) == 6 and operation["box"][0] <= low[0] - 0.9
    assert operation["box"][3] >= high[0] + 0.9
    sess.undo()
    (plain,) = sess.remove(crate)
    assert plain == {"op": "clear", "sub": 0, "group": 1, "prims": [6, 7, 8, 9, 10, 11]}
    sess.undo()
    mixed = Selection.face(scene, (0, 0), 0).add(crate)
    assert [item["group"] for item in sess.remove(mixed)] == [1]
    with pytest.raises(EditError, match="holds no whole primitive to clear"):
        EditSession(scene).remove(Selection())


def test_material_ops(scene: MapScene):
    sess = EditSession(scene)
    (operation,) = sess.set_material((0, 1), texture=0, rgba=(1, 2, 3, 4), ambient=(5, 6))
    assert operation == {
        "op": "material",
        "sub": 0,
        "group": 1,
        "mat": 1,
        "texture": 0,
        "rgba": [1, 2, 3, 4],
        "ambient": [5, 6, 0, 0],
    }
    assert sess.set_material((0, 0), rgba=[9, 9, 9, 9])[0]["rgba"] == [9, 9, 9, 9]
    assert "texture" not in sess.ops[-1] and "ambient" not in sess.ops[-1]
    scene.group(0, 1).material = None
    with pytest.raises(EditError, match="group 1's material record cannot be resolved"):
        sess.set_material((0, 1), texture=0)
    with pytest.raises(EditError, match="^nothing to change$"):
        sess.set_material((0, 0))
    assert sess.material_sharers((0, 1)) == [] or (0, 1) not in sess.material_sharers((0, 1))


def test_texture_ops(scene: MapScene, tmp_path: Path):
    sess = EditSession(scene, base_dir=tmp_path)
    Image.new("RGBA", (16, 16), (9, 9, 9, 255)).save(tmp_path / "wall.png")
    assert sess.import_texture(0, png="wall.png", keep_palette=True) == [
        {"op": "texture", "slot": 0, "png": "wall.png", "keep_palette": True}
    ]
    assert sess.import_texture(1, from_=(98, 0)) == [
        {"op": "texture", "slot": 1, "from": {"stage": 98, "slot": 0}}
    ]
    assert sess.import_texture(1, rgb=(1, 2, 3)) == [{"op": "texture", "slot": 1, "rgb": [1, 2, 3]}]
    assert sess.import_texture(0, rgb=(1, 2, 3), keep_palette=False)[0] == {
        "op": "texture",
        "slot": 0,
        "rgb": [1, 2, 3],
    }
    with pytest.raises(EditError, match="^a texture op needs a png, a source slot or a colour$"):
        sess.import_texture(0)
    with pytest.raises(EditError, match="^no document folder to hold the image: save the document"):
        EditSession(scene).import_texture(0, png="wall.png")
    assert sess.textures_changed and sess.step_count == 4


def test_collision_op_records(scene: MapScene):
    sess = EditSession(scene)
    wall = [[100.123, 0, 1000], [100, 500.456, 1000], [600, 500, 1000.789]]
    assert sess.collision_add([wall], flags={"climb": True}, chunk=0) == [
        {
            "op": "collision",
            "group": None,
            "chunk": 0,
            "add": [[[100.12, 0.0, 1000.0], [100.0, 500.46, 1000.0], [600.0, 500.0, 1000.79]]],
            "flags": {"climb": True},
        }
    ]
    assert sess.collision_add([wall])[0]["chunk"] is None
    assert "flags" not in sess.ops[-1]
    assert sess.collision_box((100.04, 0, 100), (300, 200.06, 300)) == [
        {
            "op": "collision",
            "group": None,
            "chunk": None,
            "solid_box": [100.0, 0.0, 100.0, 300.0, 200.1, 300.0],
        }
    ]
    assert sess.collision_box((0, 0, 0), (9, 9, 9), flags={"surface": 2}, chunk=1, inflate=3)[
        0
    ] == {
        "op": "collision",
        "group": None,
        "chunk": 1,
        "solid_box": [0.0, 0.0, 0.0, 9.0, 9.0, 9.0],
        "flags": {"surface": 2},
        "inflate": 3.0,
    }
    assert "inflate" not in sess.collision_box((0, 0, 0), (9, 9, 9), inflate=0)[0]
    assert sess.collision_set(1, [2], flags={"material": 4}) == [
        {"op": "collision", "group": None, "chunk": 1, "tri": 2, "flags": {"material": 4}}
    ]
    assert sess.collision_set(1, [2, 3], flags={"surface": 1})[0]["tris"] == [2, 3]
    only_verts = sess.collision_set(1, [0], verts=[[0, 1.234, 2], [3, 4, 5.678], [6, 7, 8]])
    assert only_verts[0]["verts"] == [[0.0, 1.23, 2.0], [3.0, 4.0, 5.68], [6.0, 7.0, 8.0]]
    assert "flags" not in only_verts[0] and "tri" in only_verts[0] and "tris" not in only_verts[0]
    with pytest.raises(EditError, match="^no collision triangle selected$"):
        sess.collision_set(1, [], flags={"material": 1})
    with pytest.raises(EditError, match="^vertices can be set on one triangle at a time$"):
        sess.collision_set(1, [1, 2], verts=wall)
    with pytest.raises(EditError, match="^nothing to change$"):
        sess.collision_set(1, [1])
    with pytest.raises(EditError, match="^no triangles to add$"):
        sess.collision_add([])
    with pytest.raises(EditError, match="^no collision triangle selected$"):
        sess.collision_delete([])
    assert sess.collision_delete([(1, 3), (0, 1), (1, 1)]) == [
        {"op": "collision", "group": None, "chunk": 0, "tris": [1], "delete": True},
        {"op": "collision", "group": None, "chunk": 1, "tris": [3, 1], "delete": True},
    ]


def test_climbable_ops(scene: MapScene):
    sess = EditSession(scene)
    climbable = {"climb": True, "material": 10}
    assert sess.set_climbable([(0, 1)]) == [
        {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": climbable}
    ]
    assert sess.set_climbable([(0, 0), (0, 1)], material=9)[0] == {
        "op": "collision",
        "group": None,
        "chunk": 0,
        "tris": [0, 1],
        "flags": {"climb": True, "material": 9},
    }
    off = sess.set_climbable([(0, 0), (1, 2)], enabled=False)
    assert [(item["chunk"], item["flags"]) for item in off] == [
        (0, {"climb": False, "material": 0}),
        (1, {"climb": False, "material": 0}),
    ]
    assert "tris" not in off[0] and off[1]["tri"] == 2
    with pytest.raises(EditError, match="^no collision triangle selected$"):
        sess.set_climbable([])


def test_whole_walls_adds_the_rest_of_the_flat_wall(scene: MapScene):
    sess = EditSession(scene)
    wall = sess.whole_walls([(0, 1)])
    assert wall[0] == (0, 1) and len(wall) > 1 and len(set(wall)) == len(wall)
    normals = scene.chunk(0).normals
    assert all(normals[index] @ normals[1] > 0.98 for _, index in wall)
    assert set(sess.whole_walls(wall)) == set(wall)
    assert sess.whole_walls([(1, 0)]) == [(1, 0)]
    scene.chunk(0).alive[wall[1][1]] = False
    assert wall[1] not in sess.whole_walls([(0, 1)])


def test_climb_warnings_say_why(scene: MapScene):
    sess = EditSession(scene)
    assert sess.climb_warnings([(0, 0)]) == []
    assert sess.climb_warnings([]) == []
    assert sess.climb_warnings([(1, 0)]) == [
        "floor triangle 0 is too flat to climb: 0 degrees, a wall needs 70",
        "floor triangle 0 is only 0 units tall: too short to climb",
    ]
    wall = scene.chunk(0)
    wall.verts[1][:, 1] = [0, 99, 50]
    assert sess.climb_warnings([(0, 1)]) == [
        "wall triangle 1 is only 99 units tall: too short to climb",
    ]
    wall.verts[1][:, 1] = [0, 100, 50]
    assert sess.climb_warnings([(0, 1)]) == []
    assert sess.climb_warnings([(0, 0), (0, 1)]) == ["the selected triangles mix materials [0, 10]"]
    assert sess.climb_warnings([(0, 1), (0, 1)]) == []


def test_collision_commit_records(scene: MapScene):
    sess = EditSession(scene)
    sess.begin_collision(CollisionSelection([(0, 1)]))
    sess.preview(compose(by=(0, 0.004, 0)))
    ops = sess.commit(compose(by=(0, 0.004, 0)))
    assert not sess.collision_preview or sess.collision_changed
    (operation,) = ops
    assert operation["op"] == "collision" and operation["group"] is None
    assert (operation["chunk"], operation["tri"]) == (0, 1)
    assert operation["verts"][0][1] == 0.0 and len(operation["verts"]) == 3
    assert all(
        len(str(value).split(".")[-1]) <= 2 for corner in operation["verts"] for value in corner
    )
    assert sess.collision_changed and not sess.previewing
    sess.begin_collision(CollisionSelection([(0, 1)]))
    assert sess.commit(np.eye(4)) == [] and sess.collision_changed
    sess.begin_collision(CollisionSelection([(0, 0), (0, 1)]))
    assert [item["tri"] for item in sess.commit(compose(by=(5, 0, 0)))] == [0, 1]


def test_range_check_counts(scene: MapScene):
    sess = EditSession(scene)
    limit = 30000.0 * 1.0001
    group = scene.group(0, 0)
    group.positions[0] = (limit - 0.5, 0, 0)
    group.positions[1] = (0, -(limit - 0.5), 0)
    assert sess.range_check() == {}
    group.positions[2] = (0, 0, limit + 0.5)
    group.positions[3] = (-(limit + 0.5), 0, 0)
    group.positions[4] = (0, -(limit + 0.5), limit + 0.5)
    assert sess.range_check() == {(0, 0): 3}
    scene.group(0, 1).positions[0] = (limit + 1, 0, 0)
    assert sess.range_check() == {(0, 0): 3, (0, 1): 1}
    assert sess.range_check((0, 1)) == {(0, 1): 1} and sess.range_check((0, 3)) == {}
    scene.group(2, 0).positions[0] = (-(limit + 1), 0, 0)
    assert sess.range_check((2, 0)) == {(2, 0): 1}
    scene.pmo_scale[2] = (10.0, 10.0, 10.0)
    assert sess.range_check((2, 0)) == {(2, 0): scene.group(2, 0).vertex_count}


def test_budget_lists_every_group(scene: MapScene):
    sess = EditSession(scene)
    budget = sess.budget()
    assert set(budget["per_group"]) == {group.key for group in scene.groups}
    crates = budget["per_group"][(0, 1)]
    group = scene.group(0, 1)
    assert crates == {
        "strip": group.budget.triangles,
        "drawn": group.face_count,
        "free": 0,
        "slots": group.budget.slots,
    }
    for stat in ("strip", "drawn", "free", "slots"):
        assert budget[stat] == sum(entry[stat] for entry in budget["per_group"].values())
    assert budget["total"] == budget["strip"] and budget["spent"] == 0
    sess.ops.append({"op": "pack"})
    sess.ops.append({"op": "move"})
    assert sess.budget()["spent"] == 1


TRIANGLE_VERTS = np.array([[0, 0, 0], [10, 0, 0], [0, 0, 10]], np.float32)
TRIANGLE_FACES = np.array([[0, 1, 2]], np.int32)


@pytest.mark.parametrize(
    ("x", "z", "height", "hit"),
    [
        (0.0, 0.0, 5.0, True),  # a corner
        (5.0, 0.0, 5.0, True),  # on an edge
        (0.0, 5.0, 5.0, True),
        (5.0, 5.0, 5.0, True),  # on the long edge
        (-5e-6, 0.0, 5.0, True),  # within the tolerance
        (0.0, -5e-6, 5.0, True),
        (-2e-5, 5.0, 5.0, False),
        (5.0, -2e-5, 5.0, False),
        (5.0, 5.0001, 5.0, False),
        (9.0, 9.0, 5.0, False),
        (3.0, 3.0, 0.5, True),
        (3.0, 3.0, 0.0, False),  # a ray starting on the face
        (3.0, 3.0, -5.0, True),  # (upwards, below it)
    ],
)
def test_ray_hits_the_edges(x: float, z: float, height: float, hit: bool):
    direction = (0, 1, 0) if height < 0 else (0, -1, 0)
    _, found = ray_faces((x, height, z), direction, TRIANGLE_VERTS, TRIANGLE_FACES)
    assert found.tolist() == [hit]


def test_ray_distance_and_small_faces():
    distances, _ = ray_faces((3.0, 0.5, 3.0), (0, -1, 0), TRIANGLE_VERTS, TRIANGLE_FACES)
    assert distances.tolist() == pytest.approx([0.5])
    tiny = (TRIANGLE_VERTS * 1e-3).astype(np.float64)
    _, found = ray_faces((3e-3, 5.0, 3e-3), (0, -1, 0), tiny, TRIANGLE_FACES)
    assert found.tolist() == [True]
    parallel = ray_faces((3.0, 5.0, 3.0), (1, 0, 0), TRIANGLE_VERTS, TRIANGLE_FACES)
    assert parallel[1].tolist() == [False] and np.isinf(parallel[0]).all()
    behind = ray_faces((3.0, -5.0, 3.0), (0, -1, 0), TRIANGLE_VERTS, TRIANGLE_FACES)
    assert behind[1].tolist() == [False]


def test_pick_filters_and_ties(scene: MapScene):
    down, origin = (0, -1, 0), (400.0, 5000.0, 400.0)
    first = pick(scene, origin, down)
    assert first is not None and first.key == (0, 1) and isinstance(first.face, int)
    assert np.allclose(first.point, np.add(origin, np.multiply(down, first.distance)))
    assert first.face == int(
        np.argmin(
            ray_faces(origin, down, scene.group(0, 1).positions, scene.group(0, 1).triangles)[0]
        )
    )
    assert pick(scene, origin, down, keys=[(0, 0)]).key == (0, 0)
    assert pick(scene, origin, down, keys=iter([(0, 0), (0, 1)])).key == (0, 1)
    assert pick(scene, origin, down, keys=[]) is None
    assert pick(scene, origin, down, hidden=[(0, 1), (0, 0)]) is None
    scene.group(0, 0).triangles = np.zeros((0, 3), np.int32)
    assert pick(scene, origin, down).key == (0, 1)  # an empty group before it is skipped
    assert pick(scene, origin, down, hidden=[(0, 1)]) is None
    twin = replace(scene.group(0, 1), vg_rec=9)
    scene.groups.insert(0, twin)
    assert pick(scene, origin, down).key == (0, 9)  # a tie keeps the first
    scene.group(0, 2).backdrop = False
    assert pick(scene, (-8000.0, 5000.0, -8000.0), down) is not None


def test_pick_collision_filters(scene: MapScene):
    down = (0, -1, 0)
    wall_and_floor = pick_collision(scene, (1500.0, 100.0, 500.0), (0, -1, 0))
    assert wall_and_floor is not None and wall_and_floor[0] == 1
    assert pick_collision(scene, (500.0, 100.0, 500.0), down, chunks=[1]) == (
        1,
        1,
        pytest.approx(100.0),
    )
    scene.chunk(1).alive[1] = False
    assert pick_collision(scene, (500.0, 100.0, 500.0), down) is None
    scene.chunk(1).alive[:] = False
    assert pick_collision(scene, (500.0, 100.0, 500.0), down) is None
    sideways = pick_collision(scene, (1000.0, 400.0, 500.0), (1, 0, 0))
    assert sideways is not None and sideways[0] == 0 and sideways[2] == pytest.approx(500.0)
    scene.collision = [chunk for chunk in scene.collision if chunk.index == 1]
    assert pick_collision(scene, (1000.0, 400.0, 500.0), (1, 0, 0)) is None


def test_pick_collision_empty_chunk():
    tri = Tri.from_verts((0.0, 0.0, 0.0), (0.0, 0.0, 100.0), (100.0, 0.0, 0.0))
    scene = build(testing.small_stage_file(floors=[tri]))
    assert scene.chunk(0).triangle_count == 0
    assert pick_collision(scene, (10.0, 50.0, 10.0), (0, -1, 0)) == (1, 0, pytest.approx(50.0))


def test_in_rect_closed_box():
    points = np.array(
        [
            [10, 20, 0.5],
            [0, 20, 0.5],
            [40, 20, 0.5],
            [10, 0, 0.5],
            [10, 40, 0.5],
            [10, 20, 0.0],
            [10, 20, 1.0],
            [10, 20, -0.1],
            [10, 20, 1.1],
            [-1, 20, 0.5],
            [41, 20, 0.5],
            [10, -1, 0.5],
            [10, 41, 0.5],
        ]
    )
    expected = [True] * 7 + [False] * 6
    assert in_rect(points, 0, 0, 40, 40).tolist() == expected
    assert in_rect(points, 40, 40, 0, 0).tolist() == expected
    assert in_rect(points, 0, 40, 40, 0).tolist() == expected
    assert in_rect(points, 40, 0, 0, 40).tolist() == expected
