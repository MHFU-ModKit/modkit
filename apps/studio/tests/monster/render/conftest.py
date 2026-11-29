# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A synthetic skinned monster, the data-free subject of the render tests and their golden.

Seven joints: root 0, hip 1 (it carries the travel), spine 2 (the fork), neck 3 and head 4 in
skeleton part 0, tail 5 and 6 in part 1; joint 7 is a second root no clip drives. A textured
tube along +Z blends between adjacent joints (two influences per vertex, two textures), and a
box hangs on joint 7. Slot 1 walks (looping, whole rig), slot 2 strikes (one-shot, part 0
only).
"""

import math
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import pytest
from mhfu_port import mesh
from mhfu_port.mesh import Part, Skinned
from mhfu_studio.monster.core.scene import Scene
from mhp_formats import Channel, Clip, Keyframe, Pac, Tmh, TmhImage, Track, fu
from mhp_formats.anim import quantize
from mhp_formats.skeleton import Bone, Skeleton

ROT = {"x": 0x008, "y": 0x010, "z": 0x020}
LOC = {"x": 0x040, "y": 0x080, "z": 0x100}
#: (parent, local offset, skeleton part)
JOINTS = [
    (-1, (0.0, 0.0, 0.0), 0),
    (0, (0.0, 300.0, 0.0), 0),
    (1, (0.0, 0.0, 100.0), 0),
    (2, (0.0, 0.0, 200.0), 0),
    (3, (0.0, 0.0, 200.0), 0),
    (2, (0.0, 0.0, -200.0), 1),
    (5, (0.0, 0.0, -200.0), 1),
    (-1, (300.0, 0.0, 0.0), 0),
]
#: chain joints and their world z along the tube's axis (y = 300)
FRONT = [(2, 100.0), (3, 300.0), (4, 500.0)]
REAR = [(2, 100.0), (5, -100.0), (6, -300.0)]


def channel(bit: int, kind: str, keys: list[tuple[int, float]]) -> Channel:
    return Channel(bit, [Keyframe(quantize(kind, value), frame) for frame, value in keys])  # type: ignore[arg-type]


def tube(chain: list[tuple[int, float]], z_start: float, z_end: float, texture: int) -> Skinned:
    """Rings from z0 to z1 around y = 300, each vertex blended between its two joints."""
    segs, radius = 12, 60.0
    z_values = np.linspace(z_start, z_end, 9)
    pos, nrm, uvs, infl = [], [], [], []
    order = sorted(chain, key=lambda pair: pair[1])
    for ring, z in enumerate(z_values):
        lower_index = next(
            index
            for index in range(len(order) - 1)
            if z <= order[index + 1][1] or index == len(order) - 2
        )
        (lower_joint, lower_z), (upper_joint, upper_z) = order[lower_index], order[lower_index + 1]
        blend = min(max((z - lower_z) / (upper_z - lower_z), 0.0), 1.0)
        for segment in range(segs):
            angle = 2 * math.pi * segment / segs
            cosine, sine = math.cos(angle), math.sin(angle)
            pos.append((radius * cosine, 300.0 + radius * sine, float(z)))
            nrm.append((cosine, sine, 0.0))
            uvs.append((segment / segs, ring / (len(z_values) - 1)))
            infl.append(
                [(lower_joint, 1.0 - blend), (upper_joint, blend)]
                if 0 < blend < 1
                else [(lower_joint if blend == 0 else upper_joint, 1.0)]
            )
    tris = []
    for ring in range(len(z_values) - 1):
        for segment in range(segs):
            angle, next_corner = ring * segs + segment, ring * segs + (segment + 1) % segs
            tris += [
                (angle, next_corner, angle + segs),
                (next_corner, next_corner + segs, angle + segs),
            ]
    part = Part(pos, nrm, uvs, [], tris, infl, texture)
    return Skinned(part, infl)


def box(centre: tuple[float, float, float], half: float, joint: int, texture: int) -> Skinned:
    centre_x, centre_y, centre_z = centre
    signs = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    corners = [(centre_x + x * half, centre_y + y * half, centre_z + z * half) for x, y, z in signs]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1)]
    faces += [(2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    nrm = [(x * 0.577, y * 0.577, z * 0.577) for x, y, z in signs]
    infl = [[(joint, 1.0)] for _ in corners]
    part = Part(corners, nrm, [(0.0, 0.0)] * 8, [], faces, infl, texture)
    return Skinned(part, infl)


def texture(kind: int) -> TmhImage:
    """16x16 RGBA8888: a checker (0) or stripes (1)."""
    pixels = bytearray()
    for y in range(16):
        for x in range(16):
            checker_on = (x // 4 + y // 4) % 2 if kind == 0 else (y // 2) % 2
            pixels += bytes((220, 160, 60, 255) if checker_on else (60, 90, 170, 255))
    return TmhImage(3, 16, 16, bytes(16 * 16 * 4)).encode(bytes(pixels))


def walk() -> tuple[Clip, Clip]:
    """Slot 1, 40 frames, looping: the hip travels 240 along +Z, the neck dips, the head
    and tail sway."""
    part0 = [
        Track(),
        Track([channel(LOC["z"], "loc", [(0, 0.0), (40, 240.0)])]),
        Track([channel(ROT["x"], "rot", [(0, 0.0), (20, -0.15), (40, 0.0)])]),
        Track([channel(ROT["x"], "rot", [(0, 0.0), (20, 0.6), (40, 0.0)])]),
        Track([channel(ROT["y"], "rot", [(0, 0.0), (20, 0.7), (40, 0.0)])]),
    ]
    part1 = [
        Track([channel(ROT["y"], "rot", [(0, 0.0), (20, -0.5), (40, 0.0)])]),
        Track([channel(ROT["y"], "rot", [(0, 0.0), (20, 0.9), (40, 0.0)])]),
    ]
    return Clip(part0, 1), Clip(part1, 1)


def strike() -> Clip:
    """Slot 2, 30 frames, one-shot, part 0 only: the spine rears, the neck lunges."""
    return Clip(
        [
            Track(),
            Track(),
            Track([channel(ROT["x"], "rot", [(0, 0.0), (15, -0.4), (30, 0.0)])]),
            Track([channel(ROT["x"], "rot", [(0, 0.0), (15, 0.9), (30, 0.2)])]),
        ]
    )


def rig_pac(**override: Any) -> bytes:
    """The PAC; `override` replaces `joints` (a JOINTS-like list) or `textures`."""
    joints = override.get("joints", JOINTS)
    bones = [
        Bone(parent=parent, position=offset, stream=segment) for parent, offset, segment in joints
    ]
    skel = Skeleton(bones, [0, 7])
    parts = [
        tube(FRONT, 100.0, 550.0, 0),
        tube(REAR, -350.0, 100.0, 1),
        box((300.0, 40.0, 0.0), 40.0, 7, 0),
    ]
    model = mesh.build(parts, (1024.0, 1024.0, 1024.0), tip=None)
    body, tail = walk()
    anim = fu.Anim([[None, body, strike()], [None, None, None], [None, tail, None]])
    images = override.get("textures", [texture(0), texture(1)])
    entries = [skel.to_bytes(), model.to_bytes(), Tmh(images).to_bytes(), anim.to_bytes()]
    return Pac(entries).to_bytes()


@pytest.fixture(scope="session")
def rig_bytes() -> bytes:
    return rig_pac()


@pytest.fixture
def rig(rig_bytes: bytes) -> Scene:
    return Scene.from_bytes(rig_bytes, "rig")


@pytest.fixture
def make_rig() -> Callable[..., Scene]:
    return lambda **kwargs: Scene.from_bytes(rig_pac(**kwargs), "rig")


@pytest.fixture
def lit() -> Callable[[Any, Any], int]:
    """Pixels further than 12 levels from the clear colour."""

    def count(img: Any, clear: Any) -> int:
        background = np.round(np.asarray(clear[:3]) * 255)
        return int((np.abs(img[..., :3].astype(int) - background).max(axis=2) > 12).sum())

    return count


@pytest.fixture
def viewport(gl_context: Any) -> Iterator[Any]:
    from mhfu_studio.monster.render.viewport import MonsterViewport

    with MonsterViewport(gl_context, (320, 240), 0) as monster_viewport:
        yield monster_viewport
