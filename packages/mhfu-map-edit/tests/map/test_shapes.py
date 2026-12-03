# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Add panel's shapes: their size, place, winding and the OBJ they are written as."""

from collections import Counter

import numpy as np
import pytest
from mhfu_map_edit import shapes
from mhfu_map_edit.scene import MapScene

KINDS = [
    ("box", {}),
    ("box", {"size": (100.0, 40.0, 60.0), "position": (5, 6, 7)}),
    ("plane", {}),
    ("plane", {"divisions": 3}),
    ("ramp", {}),
    ("cylinder", {}),
    ("cylinder", {"segments": 5, "closed": False}),
    ("cylinder", {"segments": 3}),
    ("cylinder", {"segments": 2}),
    ("sphere", {}),
    ("sphere", {"rings": 3, "segments": 4}),
    ("sphere", {"rings": 2, "segments": 3}),
    ("sphere", {"rings": 1, "segments": 2}),
]
SOLIDS = [
    ("box", {"size": (400.0, 300.0, 200.0)}, 400 * 300 * 200),
    ("ramp", {"size": (400.0, 200.0, 800.0)}, 400 * 200 * 800 / 2),
    ("cylinder", {"radius": 100.0, "height": 50.0, "segments": 4}, 2 * 100**2 * 50),
    ("sphere", {"radius": 100.0, "rings": 8, "segments": 16}, None),
]
UNWRAP = [(0, 1), (1, 1), (1, 0), (0, 0)]


def normals(mesh):
    verts, tris, _ = mesh
    corner = verts[tris].astype(np.float64)
    return np.cross(corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0]), corner.mean(1)


def inside_volume(mesh):
    """The volume a closed mesh encloses, signed by its winding (negative: faces point in)."""
    verts, tris, _ = mesh
    corner = verts[tris].astype(np.float64)
    return float(
        np.einsum("ij,ij->i", corner[:, 0], np.cross(corner[:, 1], corner[:, 2])).sum() / 6
    )


def unpaired_edges(mesh):
    """Directed edges (by position) whose reverse is not drawn as often: none on a closed mesh."""
    verts, tris, _ = mesh
    corner = np.round(verts[tris].astype(np.float64), 2)
    edges = Counter(
        (tuple(face[first]), tuple(face[second]))
        for face in corner
        for first, second in ((0, 1), (1, 2), (2, 0))
    )
    return [edge for edge, count in edges.items() if edges[edge[::-1]] != count]


@pytest.mark.parametrize(
    ("kind", "kwargs"), KINDS, ids=[f"{kind}-{len(kwargs)}" for kind, kwargs in KINDS]
)
def test_triangle_count(kind, kwargs):
    verts, tris, uvs = shapes.make(kind, **kwargs)
    assert shapes.triangle_count(kind, **kwargs) == len(tris)
    assert len(uvs) == len(verts) and tris.min() >= 0 and tris.max() < len(verts)
    assert 0 <= uvs.min() and uvs.max() <= 1


def test_unknown_shape():
    with pytest.raises(KeyError, match="torus"):
        shapes.triangle_count("torus")


@pytest.mark.parametrize(("kind", "kwargs", "volume"), SOLIDS, ids=[row[0] for row in SOLIDS])
def test_solid_winds_outward(kind, kwargs, volume):
    mesh = shapes.make(kind, **kwargs)
    assert unpaired_edges(mesh) == []  # closed; a positive volume winds outward, as retail
    if volume is None:  # a tessellated sphere holds less than the true one
        assert 0.7 * 4 / 3 * np.pi * 100**3 < inside_volume(mesh) < 4 / 3 * np.pi * 100**3
    else:
        assert inside_volume(mesh) == pytest.approx(volume, rel=1e-4)


@pytest.mark.parametrize("height", [0.0, 50.0])
def test_cylinder_caps(height):
    verts, tris, _ = shapes.cylinder(100.0, 50.0, segments=6)
    flat = np.all(verts[tris][:, :, 1] == height, axis=1)
    area = 0.5 * np.linalg.norm(normals((verts, tris, None))[0][flat], axis=1).sum()
    assert flat.sum() == 6 and area == pytest.approx(6 / 2 * 100**2 * np.sin(np.pi / 3), rel=1e-4)


def test_defaults():
    bounds = {kind: (mesh[0].min(0), mesh[0].max(0)) for kind, mesh in map(_made, shapes.SHAPES)}
    assert bounds["box"][0].tolist() == [-200, 0, -200] and bounds["box"][1].tolist() == [
        200,
        300,
        200,
    ]
    assert bounds["plane"][1].tolist() == [500, 0, 500]
    assert bounds["ramp"][1].tolist() == [200, 200, 400]
    assert bounds["cylinder"][1].tolist() == pytest.approx([200, 400, 200], abs=1e-3)
    assert bounds["sphere"][1].tolist() == pytest.approx([200, 200, 200], abs=1e-3)


def _made(kind):
    return kind, shapes.make(kind)


@pytest.mark.parametrize("kind", ["box", "plane", "ramp"])
def test_turns_about_y(kind):
    plain, turned = (shapes.make(kind, rotate_y=angle) for angle in (0, 90))
    assert np.allclose(turned[0][:, 1], plain[0][:, 1])
    assert np.allclose(turned[0][:, 0], plain[0][:, 2], atol=1e-3)  # +z becomes +x
    assert np.allclose(turned[0][:, 2], -plain[0][:, 0], atol=1e-3)  # +x becomes -z


def test_turned_stays_in_place():
    verts = shapes.box((100.0, 100.0, 100.0), (7, 8, 9), rotate_y=45)[0]
    assert np.allclose(verts.mean(0), [7, 58, 9], atol=1e-3)
    assert verts.dtype == np.float32


def test_plane_area():
    mesh = shapes.plane((1000.0, 600.0), divisions=3)
    assert 0.5 * np.linalg.norm(normals(mesh)[0], axis=1).sum() == pytest.approx(600000)
    assert len(set(map(tuple, mesh[0].tolist()))) == 16 and len(np.unique(mesh[1])) == 16


def test_unwrap():
    box_uvs, ramp_uvs = shapes.box()[2], shapes.ramp()[2]
    assert box_uvs.tolist() == [list(corner) for corner in UNWRAP * 6]
    wedge = [[0, 1], [1, 1], [0.5, 0]]
    assert ramp_uvs.tolist() == [list(corner) for corner in UNWRAP * 3] + wedge * 2
    assert shapes.box()[1].dtype == np.int32 and box_uvs.dtype == np.float32


def test_cylinder_side_and_poles():
    verts, tris, _ = shapes.cylinder(100.0, 50.0, (1, 2, 3), segments=6)
    assert verts[-2].tolist() == [1, 52, 3] and verts[-1].tolist() == [1, 2, 3]  # cap centres
    side = shapes.cylinder(100.0, 50.0, segments=6, closed=False)
    area = 0.5 * np.linalg.norm(normals(side)[0], axis=1).sum()
    assert area == pytest.approx(6 * 2 * 100 * np.sin(np.pi / 6) * 50, rel=1e-4)
    assert len(np.unique(side[1])) == len(side[0])


def test_cylinder_ring_starts_at_x():
    verts, _, uvs = shapes.cylinder(100.0, 50.0, (1, 2, 3), segments=4, closed=False)
    assert verts[0].tolist() == [101, 2, 3] and verts[1].tolist() == [101, 52, 3]
    assert np.allclose(verts[2], [1, 2, 103], atol=1e-3)  # a quarter turn on
    assert np.allclose(uvs, [(seg / 4, edge) for seg in range(5) for edge in (1.0, 0.0)])


def test_sphere_rings():
    verts, _, uvs = shapes.sphere(100.0, rings=2, segments=4)
    middle = verts[5:10]  # the equator
    assert np.allclose(middle[:, 1], 0, atol=1e-3)
    assert np.allclose(middle[:4, [0, 2]], [[100, 0], [0, 100], [-100, 0], [0, -100]], atol=1e-3)
    assert np.allclose(uvs[5:10], [(seg / 4, 0.5) for seg in range(5)])
    assert verts[0, 1] == pytest.approx(100) and verts[-1, 1] == pytest.approx(-100)


def test_box_position():
    verts, tris, _ = shapes.box((400.0, 300.0, 200.0), (10, 20, 30))
    assert (len(verts), len(tris)) == (24, 12)
    assert verts.min(0).tolist() == [-190, 20, -70] and verts.max(0).tolist() == [210, 320, 130]


def test_box_rotates():
    verts, _, _ = shapes.box((400.0, 300.0, 200.0), (10, 0, 30), rotate_y=90)
    assert np.allclose(verts.min(0), [10 - 100, 0, 30 - 200], atol=1e-3)
    assert np.allclose(verts.max(0), [10 + 100, 300, 30 + 200], atol=1e-3)


def test_plane_flat():
    mesh = shapes.plane((1000.0, 600.0), (0, 5, 0), divisions=2)
    verts, tris, _ = mesh
    assert (len(verts), len(tris)) == (9, 8)
    assert (verts[:, 1] == 5).all()
    assert verts[:, 0].min() == -500 and verts[:, 0].max() == 500 and verts[:, 2].max() == 300
    assert (normals(mesh)[0][:, 1] > 0).all()


def test_ramp_rises():
    verts, _, _ = shapes.ramp((400.0, 200.0, 800.0), (0, 0, 0))
    assert verts[:, 1].max() == 200 and verts[:, 2].min() == -400 and verts[:, 2].max() == 400
    assert verts[verts[:, 1] == 200][:, 2].min() == 400  # only the back is tall


def test_cylinder_ring():
    verts, tris, _ = shapes.cylinder(100.0, 300.0, (0, 10, 0), segments=6)
    assert len(tris) == 24
    rim = verts[(verts[:, 0] ** 2 + verts[:, 2] ** 2) > 1]
    assert np.allclose(np.hypot(rim[:, 0], rim[:, 2]), 100.0, atol=1e-3)
    assert verts[:, 1].min() == 10 and verts[:, 1].max() == 310


def test_cylinder_closed():
    assert len(shapes.cylinder(segments=5, closed=False)[1]) == 10
    assert len(shapes.cylinder(segments=5, closed=True)[1]) == 20
    assert len(shapes.cylinder(segments=1)[1]) == 12  # fewer than three is three


def test_sphere_shell():
    verts, _, _ = shapes.sphere(150.0, (10, 20, 30), rings=5, segments=7)
    assert np.allclose(np.linalg.norm(verts - [10, 20, 30], axis=1), 150.0, atol=1e-3)


def test_write_obj(tmp_path):
    verts = np.array([[0, 0, 0], [1, 2, 3], [4.5, 5, 6]], np.float32)
    uvs = np.array([[0, 0], [1, 0], [0.5, 1]], np.float32)
    path = shapes.write_obj(
        tmp_path / "deep" / "deeper" / "tri.obj", verts, np.array([[0, 1, 2]]), uvs, "tri"
    )
    assert path.read_text(encoding="utf-8").splitlines() == [
        "# mhfu studio shape",
        "o tri",
        "v 0.000 0.000 0.000",
        "v 1.000 2.000 3.000",
        "v 4.500 5.000 6.000",
        "vt 0.00000 0.00000",
        "vt 1.00000 0.00000",
        "vt 0.50000 1.00000",
        "f 1/1 2/2 3/3",
    ]


def test_obj_plain_faces(tmp_path):
    verts = np.zeros((3, 3), np.float32)
    path = shapes.write_obj(tmp_path / "a.obj", verts, np.array([[0, 1, 2]]), np.zeros((2, 2)))
    text = path.read_text(encoding="utf-8")
    assert "vt" not in text and "f 1 2 3" in text and text.splitlines()[1] == "o shape"
    assert (
        "vt" not in shapes.write_obj(tmp_path / "b.obj", verts, np.array([[0, 1, 2]])).read_text()
    )


def test_next_asset_name(tmp_path):
    assert shapes.next_asset_name(tmp_path, "box") == "assets/box_1.obj"
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "box_1.obj").write_text("x")
    (tmp_path / "assets" / "box_3.obj").write_text("x")
    assert shapes.next_asset_name(tmp_path, "box") == "assets/box_2.obj"
    assert shapes.next_asset_name(tmp_path, "rock", ".png") == "assets/rock_1.png"


def crate(scene: MapScene):
    """The second crate of the synthetic section: its group and vertex ids."""
    group = scene.group(0, 1)
    return group, group.component_vertices(1)


def test_from_group_rebases(scene: MapScene):
    group, ids = crate(scene)
    verts, tris, uvs = shapes.from_group(scene, (0, 1), ids, (10, 20, 30))
    assert len(verts) == len(ids) and len(tris) == len(group.component_faces(1)) == 72
    assert verts.min(0)[1] == 20 and np.allclose((verts.min(0) + verts.max(0))[[0, 2]], [20, 60])
    assert np.allclose(np.ptp(verts, 0), np.ptp(group.positions[ids], 0))
    assert np.array_equal(uvs, group.uvs[ids]) and tris.max() == len(ids) - 1


def test_from_group_in_place(scene: MapScene):
    group, ids = crate(scene)
    verts = shapes.from_group(scene, (0, 1), ids)[0]
    assert np.allclose(verts, group.positions[ids], atol=1e-3)


def test_from_group_scales_and_turns(scene: MapScene):
    group, ids = crate(scene)
    size = np.ptp(group.positions[ids], 0)
    big = shapes.from_group(scene, (0, 1), ids, (0, 0, 0), scale=2.0)[0]
    assert np.allclose(np.ptp(big, 0), 2 * size, atol=1e-3)
    turned = shapes.from_group(scene, (0, 1), ids, (0, 0, 0), rotate_y=45)[0]
    assert np.allclose(np.ptp(turned, 0)[[0, 2]], (size[0] + size[2]) / np.sqrt(2), atol=1e-2)


def test_from_group_takes_whole_faces(scene: MapScene):
    group, ids = crate(scene)
    stray = group.component_vertices(0)[:1]
    verts, tris, _ = shapes.from_group(scene, (0, 1), np.concatenate([ids, stray]), (0, 0, 0))
    assert len(verts) == len(ids) and len(tris) == 72


def test_from_group_without_faces(scene: MapScene):
    group, ids = crate(scene)
    group.triangles = np.zeros((0, 3), np.int32)
    verts, tris, _ = shapes.from_group(scene, (0, 1), ids[:3], (0, 0, 0))
    assert len(verts) == 3 and tris.shape == (0, 3)


def test_from_group_loose_vertices(scene: MapScene):
    group = scene.group(0, 1)
    verts, tris, _ = shapes.from_group(scene, (0, 1), np.array([0, 1]), (0, 0, 0))
    assert len(verts) == 2 and len(tris) == 0
    scene.group(0, 1).uvs = None
    assert shapes.from_group(scene, (0, 1), np.array([0, 1]), (0, 0, 0))[2].tolist() == [[0, 0]] * 2
    assert group.uvs is None
