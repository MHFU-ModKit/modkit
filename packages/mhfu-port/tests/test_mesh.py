# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
from dataclasses import replace

import pytest
from mhfu_port import mesh, p3monster
from mhfu_port.data import Data
from mhfu_port.mesh import Part, Skinned
from mhfu_port.rig import Tip
from mhp_formats import p3rd, pmo
from mhp_formats.pac import Pac
from mhp_formats.pmo import Block, BoneSlot, Group, Material, block_commands
from mhp_formats.psp.ge import Command, Prim
from mhp_formats.psp.vtype import (
    BITS8,
    BITS16,
    COLOR_4444,
    VertexType,
    Vertices,
    quantize_vertices,
)

SCALE = (64.0, 64.0, 64.0)
VERTEX_TYPE = VertexType(
    texture=BITS16, normal=BITS8, position=BITS16, weight=BITS8, weight_count=2
)


def _vertices(vertex_type: VertexType, count: int, **extra: object) -> Vertices:
    return quantize_vertices(
        vertex_type,
        [(float(index), 2.0 * index, -float(index)) for index in range(count)],
        SCALE,
        uvs=[(index / 8, 0.5) for index in range(count)],
        weights=[(0.75, 0.25)] * count if vertex_type.weight else None,
        **extra,  # type: ignore[arg-type]
    )


def _strips() -> Block:
    """Two unindexed strips after one VADDR: the second starts where the first ends."""
    commands = block_commands(
        VERTEX_TYPE, [Command.prim(Prim.TRIANGLE_STRIP, 4), Command.prim(Prim.TRIANGLE_STRIP, 3)]
    )
    return Block(commands, _vertices(VERTEX_TYPE, 7, normals=[(0.0, 0.5, 0.0)] * 7))


def _list() -> Block:
    """An indexed triangle list of two triangles, which does not alternate winding."""
    vertex_type = VertexType(
        texture=BITS16, color=COLOR_4444, position=BITS16, weight=BITS8, index=1
    )
    commands = block_commands(vertex_type, [Command.prim(Prim.TRIANGLES, 6)])
    colors = [(255, 0, 0, 255)] * 4
    vertices = quantize_vertices(
        vertex_type,
        [(0.0, 0.0, 0.0), (8.0, 0.0, 0.0), (0.0, 0.0, 8.0), (8.0, 0.0, 8.0)],
        (16.0, 16.0, 16.0),
        uvs=[(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)],
        weights=[(1.0,)] * 4,
        colors=colors,
    )
    return Block(commands, vertices, [0, 1, 2, 2, 1, 3])


def _donor() -> p3rd.Pmo:
    first = p3rd.Mesh([Group(_strips(), 0, [BoneSlot(0, 4), BoneSlot(1, 7)])], [0])
    first.scale = SCALE
    second = p3rd.Mesh([Group(_list(), 0, [BoneSlot(0, 9)])], [1], uv_scale=(0.5, 0.25))
    second.scale, second.uv_offset = (16.0, 16.0, 16.0), (0.25, 0.5)
    materials = [Material(texture=6), Material(texture=2)]
    return p3rd.Pmo([first, second], materials, SCALE, 60.0, remap_table=False)


def test_parts():
    strips, quad = mesh.parts(_donor())
    assert strips.triangles == [(0, 1, 2), (2, 1, 3), (4, 5, 6)]
    assert strips.positions[6] == (6.0, 12.0, -6.0) and strips.normals[0] == (0.0, 0.5, 0.0)
    assert strips.influences[0] == [(4, 0.75), (7, 0.25)] and strips.texture == 6
    assert strips.colors == [] and strips.uvs[4] == (0.5, 0.5)
    assert quad.triangles == [(0, 1, 2), (2, 1, 3)]
    assert quad.uvs == [(0.25, 0.5), (0.75, 0.5), (0.25, 0.75), (0.75, 0.75)]
    assert quad.normals == [] and quad.colors[0] == (255, 0, 0, 255)
    assert quad.positions[3] == (8.0, 0.0, 8.0) and quad.texture == 2


def test_donor():
    main = _donor()
    low = p3rd.Pmo([p3rd.Mesh([Group(_list())], [0])], [Material()], remap_table=False)
    pac = Pac([b"\0" * 16, low.to_bytes(), main.to_bytes()]).to_bytes()
    assert len(mesh.donor(pac).meshes) == 2
    assert len(mesh.donor(main.to_bytes()).meshes) == 2
    main.external = True  # the low-detail one may have more meshes
    low = p3rd.Pmo([p3rd.Mesh([Group(_list())], [0])] * 3, [Material()])
    pac = Pac([main.to_bytes(), low.to_bytes()]).to_bytes()
    assert len(mesh.donor(pac, main.geometry_bytes()).meshes) == 2
    with pytest.raises(ValueError):
        mesh.donor(Pac([b"\0" * 16]).to_bytes())


def _part(influences: list[list[tuple[int, float]]], texture: int = 0) -> Part:
    vertex_count = len(influences)
    positions = [(float(index), 0.0, float(index % 2)) for index in range(vertex_count)]
    triangles = [(index, index + 1, index + 2) for index in range(vertex_count - 2)]
    return Part(positions, [], [(0.0, 0.0)] * vertex_count, [], triangles, influences, texture)


def test_dominant():
    assert _part([[(3, 0.4), (5, 0.6)], [(3, 0.4), (5, 0.1)], [(8, 1e-5)]]).dominant() == 3
    assert _part([[(2, 0.5), (1, 0.5)]] * 3).dominant() == 2
    assert _part([[(-1, 1.0)]] * 3).dominant() == -1


def test_drop():
    parts = [_part([[(bone, 1.0)]] * 3) for bone in (1, 2, 3)]
    assert mesh.drop(parts, {2, 9}) == [parts[0], parts[2]]


def test_palette():
    part = _part([[(5, 0.5), (2, 0.5)], [(2, 1.0)], [(7, 0.0), (-1, 1.0), (3, 1.0)]])
    assert mesh.palette(Skinned(part, part.influences)) == [5, 2, 3]
    assert mesh.palette(Skinned(part, [[], [], []])) == [0]


def test_overflow():
    part = _part([[(0, 1.0)]] * 3)
    part.positions = [(63.99, 0.0, -64.0), (64.0, -64.5, 0.0), (0.0, 0.0, 0.0)]
    over = mesh.overflow([part], SCALE)
    assert [(overflow.group, overflow.vertex, overflow.axis) for overflow in over] == [
        (0, 1, 0),
        (0, 1, 1),
    ]
    assert over[0].lost == pytest.approx(64.0 / 32768) and over[1].lost == pytest.approx(-0.5)


def test_build():
    parts = mesh.parts(_donor())
    joint_of = {4: 1, 7: 2, 9: 3}
    built = mesh.build(p3monster.skin(parts, joint_of), SCALE, tip=None)
    back = pmo.Pmo.from_bytes(built.to_bytes())
    assert back == built and back.clip == max(SCALE) and back.scale == SCALE
    assert [material.texture for material in back.materials] == [2, 6]
    assert {(material.color, material.shadow) for material in back.materials} == {
        (mesh.COLOR, mesh.SHADOW)
    }
    assert back.meshes[0].materials == [0, 1] and back.meshes[0].lighting == mesh.LIGHTING
    assert [group.material for group in back.groups()] == [1, 0]
    assert back.groups()[0].bones == [BoneSlot(0, 1), BoneSlot(1, 2)]
    assert back.influences(0)[0] == [(1, 0.75), (2, 0.25)]
    assert back.positions(0) == parts[0].positions
    assert back.triangles(0) == [(0, 1, 2), (2, 1, 3), (4, 5, 6)]
    assert back.positions(1) == parts[1].positions and back.influences(1)[0] == [(3, 1.0)]
    assert back.groups()[1].block.vertices.normals()[0] == mesh.NO_NORMAL
    assert back.groups()[1].block.vertices.uvs() == parts[1].uvs
    tris = back.triangles(1)
    assert sorted(triangle for triangle in tris if len(set(triangle)) == 3) == [
        (0, 1, 2),
        (2, 1, 3),
    ]


def _shape(positions, triangles, joint: int, texture: int = 0) -> Skinned:
    vertex_count = len(positions)
    part = Part(
        positions,
        [],
        [(0.0, 0.0)] * vertex_count,
        [],
        triangles,
        [[(joint, 1.0)]] * vertex_count,
        texture,
    )
    return Skinned(part, part.influences)


RING = [(1.0, 1.0), (-1.0, 1.0), (-1.0, -1.0), (1.0, -1.0)]
FAN = [(4, 0, 1), (4, 1, 2), (4, 2, 3), (4, 3, 0)]


def _tail() -> list[Skinned]:
    """A body ending in a ring at z 0 on joint 1, and a tip (chain joints 5, 6) stored 10 up z:
    its tube, its cap (a fan with its centre off the seam), and a fin welded at the seam that
    faces sideways."""
    body = _shape([(x, y, 0.0) for x, y in RING] + [(0.0, 0.0, 20.0)], FAN, 1)
    tube = [(x, y, z) for z in (10.0, 0.0) for x, y in RING]
    sides = [(corner, (corner + 1) % 4, 4 + corner) for corner in range(4)]
    cap = [(x, y, 10.0) for x, y in RING] + [(0.0, 0.0, 10.5)]
    fin = [(1.0, 1.0, 10.0), (1.0, -1.0, 10.0), (1.0, 0.0, 4.0)]
    return [
        body,
        _shape(tube, sides, 5, texture=3),
        _shape(cap, FAN, 6, texture=3),
        _shape(fin, [(0, 1, 2)], 6, texture=1),
    ]


TIP = Tip(((4, 1), (5, 1), (6, 1)), (0.0, 0.0, -10.0))


def test_tip_parts():
    rows = [part.influences for part in _tail()]
    assert mesh.tip_parts(rows, TIP.joints) == [1, 2, 3]
    assert mesh.split(rows, TIP) == ([0], [1, 2, 3]) and mesh.split(rows, None) == (
        [0, 1, 2, 3],
        [],
    )
    rows[1] = [[(5, 0.5), (1, 0.5)]] * 8
    with pytest.raises(ValueError, match="part 1 blends"):
        mesh.tip_parts(rows, TIP.joints)


def test_cut_parts():
    parts = _tail()
    assert mesh.cut_parts(parts, [1, 2, 3], TIP.offset) == [2]
    assert mesh.cut_parts(parts, [1, 2, 3], (0.0, 0.0, -11.0)) == []
    assert mesh.cut_parts(parts, [], TIP.offset) == []


def test_build_tip():
    built = pmo.Pmo.from_bytes(mesh.build(_tail(), SCALE, tip=TIP).to_bytes())
    body, tip = built.meshes
    assert len(body.groups) == 1 and body.materials == [0]
    assert tip.materials == [1, 2, 3] and [group.material for group in tip.groups] == [2, 1, 0]
    assert [material.texture for material in built.materials] == [0, 1, 3, 3]
    alone = mesh.build(_tail()[:2], SCALE, tip=TIP)
    assert [
        alone.materials[material_index].texture for material_index in alone.meshes[1].materials
    ] == [3, 3]
    assert len(mesh.build(_tail(), SCALE, tip=None).meshes) == 1
    parts = _tail()
    parts[2].part.texture = 4
    parts[3] = _shape([(x, y, 10.0) for x, y in RING] + [(0.0, 0.0, 10.5)], FAN, 6, texture=2)
    with pytest.raises(ValueError, match="cut face spans"):
        mesh.build(parts, SCALE, tip=TIP)


def test_build_glow():
    parts = _tail()
    glowing = _part([[(1, 1.0)]] * 3, texture=0)
    glowing.glow = True
    parts.append(Skinned(glowing, glowing.influences))
    built = pmo.Pmo.from_bytes(mesh.build(parts, SCALE, tip=TIP).to_bytes())
    assert [(record.lighting, record.blend) for record in built.meshes] == [
        (mesh.LIGHTING, 0),
        (mesh.LIGHTING, 0),
        (mesh.GLOW_LIGHTING, mesh.GLOW_BLEND),
    ]
    assert built.meshes[2].materials == [4] and built.materials[4].texture == 0
    assert [material.shadow for material in built.materials] == [0] * 4 + [mesh.GLOW_SHADOW]
    parts[1].part.glow = True
    with pytest.raises(ValueError, match="glowing part rides the tail tip"):
        mesh.build(parts, SCALE, tip=TIP)


def test_group():
    part = _part([[(5, 0.5), (2, 0.5)]] * 4, texture=3)
    skinned = Skinned(part, part.influences)
    group = mesh.group(skinned, SCALE, 7)
    assert group == replace(mesh.build([skinned], SCALE, tip=None).groups()[0], material=7)
    assert group.bones == [BoneSlot(0, 5), BoneSlot(1, 2)]


def test_palette_limit():
    part = _part([[(joint, 1.0)] for joint in range(9)] + [[(0, 1.0)]])
    with pytest.raises(ValueError, match="more than"):
        mesh.build([Skinned(part, part.influences)], SCALE, tip=None)
    assert (
        len(
            mesh.build(
                p3monster.skin([part], {joint: joint for joint in range(9)}), SCALE, tip=None
            ).groups()
        )
        == 1
    )


DONORS = {  # model, geometry: groups, vertices, triangles, sha256 of our PMO on an identity map
    "brute": (5248, 5249, 88, 2862, 2973, "ccc9f32546fdfcbb"),
    "zinogre": (5339, 5340, 181, 4336, 4426, "09fd2847cff33e01"),
}


@pytest.mark.parametrize("name", DONORS)
def test_game(data: Data, name: str):
    model, geometry, groups, vertices, triangles, digest = DONORS[name]
    donor = mesh.donor(data.p3rd.read(model), data.p3rd.read(geometry))
    parts = mesh.parts(donor)
    assert len(parts) == groups and sum(len(part.positions) for part in parts) == vertices
    assert sum(len(part.triangles) for part in parts) == triangles
    assert not mesh.overflow(parts, donor.scale)
    bones = {bone for part in parts for row in part.influences for bone, _ in row}
    built = mesh.build(
        p3monster.skin(parts, {bone: bone for bone in bones}), donor.scale, tip=None
    ).to_bytes()
    back = pmo.Pmo.from_bytes(built)
    assert [back.positions(group_index) for group_index in range(groups)] == [
        part.positions for part in parts
    ]
    assert hashlib.sha256(built).hexdigest()[:16] == digest
