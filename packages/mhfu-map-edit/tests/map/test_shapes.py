# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Add panel's shapes: their size, place, winding and the OBJ they are written as."""

from collections import Counter

import numpy as np
import pytest
from mhfu_map_edit import shapes

KINDS = [
    ("box", {}),
    ("box", {"size": (100.0, 40.0, 60.0), "position": (5, 6, 7)}),
    ("plane", {}),
    ("plane", {"divisions": 3}),
    ("ramp", {}),
    ("cylinder", {}),
    ("cylinder", {"segments": 5, "closed": False}),
    ("sphere", {}),
    ("sphere", {"rings": 3, "segments": 4}),
]
SOLIDS = [("box", {}), ("ramp", {}), ("cylinder", {"segments": 4}), ("sphere", {})]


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
    with pytest.raises(KeyError):
        shapes.triangle_count("torus")


def test_box_position():
    verts, tris, _ = shapes.box((400.0, 300.0, 200.0), (10, 20, 30))
    assert (len(verts), len(tris)) == (24, 12)
    assert verts.min(0).tolist() == [-190, 20, -70] and verts.max(0).tolist() == [210, 320, 130]


@pytest.mark.parametrize(("kind", "kwargs"), SOLIDS, ids=[kind for kind, _ in SOLIDS])
def test_solid_winds_outward(kind, kwargs):
    mesh = shapes.make(kind, **kwargs)
    assert unpaired_edges(mesh) == [] and inside_volume(mesh) > 0  # as retail collision winds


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
    path = shapes.write_obj(tmp_path / "deep" / "tri.obj", verts, np.array([[0, 1, 2]]), uvs, "tri")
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
