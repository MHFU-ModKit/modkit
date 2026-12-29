# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
import struct

import pytest
from mhp_formats import FormatError
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.frontier import Anim, Fmod, WideChannel
from mhp_formats.frontier.anim import narrow
from mhp_formats.fu import Anim as FuAnim
from mhp_formats.testing import fmod, fmod_mesh

SQUARE = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0)]
FLOATS = [(1.5, 0.0, 0.25, -0.5), (0.5, 12.0, 0.0, 0.0)]


def clip(*channels):
    return Clip([Track(list(channels))], 1, 3.0)


@pytest.mark.parametrize(
    ("form", "keys", "tag", "size"),
    [
        (0x11, [(-5, 7)], 0x80000002, 4),
        (0x13, [(1, 2, 3, 4, 5, -6)], 0x80000002, 12),
        (0x22, FLOATS, 0x80000001, 16),
        (0x23, [(1.0, 2.0, 3.0, 4.0, 5.0)], 0x80000001, 20),
    ],
)
def test_key_forms(form, keys, tag, size):
    pack = Anim([[clip(WideChannel(0x40, form=form, keys=keys))]])
    data = pack.to_bytes()
    first = struct.unpack_from("<I", data, 16)[0]
    assert struct.unpack_from("<I", data, first)[0] == tag
    channel = first + 20 + 12
    assert struct.unpack_from("<3I", data, channel) == (
        0x80000000 | form << 16 | 0x40,
        len(keys),
        12 + size * len(keys),
    )
    assert Anim.sniff(data) and Anim.from_bytes(data) == pack
    assert Anim.from_bytes(data).to_bytes() == data


def test_mhfu_keys_are_shared():
    data = FuAnim([[clip(Channel(0x8, [Keyframe(4096, 0, 1, 2)]))]]).to_bytes()
    pack = Anim.from_bytes(data)
    assert pack.to_bytes() == data
    only = pack.streams[0][0]
    assert narrow(only) is only


def test_rejects_a_channel_past_its_track():
    data = bytearray(Anim([[clip(WideChannel(0x40, keys=FLOATS))]]).to_bytes())
    first = struct.unpack_from("<I", data, 16)[0]
    struct.pack_into("<I", data, first + 20 + 12 + 4, 3)
    with pytest.raises(FormatError, match="channel at"):
        Anim.from_bytes(bytes(data))


def test_narrow_scales_each_kind():
    keys = [(1.0, 4.4, 0.5, -0.5)]
    source = clip(*(WideChannel(bit, keys=keys) for bit in (0x1, 0x10, 0x100)))
    size, rotation, location = narrow(source).tracks[0].channels
    assert size == Channel(0x1, [Keyframe(16, 4, 8, -8)])
    quarter = 4096 / (math.pi / 2)
    assert rotation.keyframes == [
        Keyframe(round(quarter), 4, round(quarter / 2), -round(quarter / 2))
    ]
    assert location.keyframes == size.keyframes
    assert (narrow(source).loop, narrow(source).loop_start) == (1, 3.0)


def test_narrow_refuses_what_it_does_not_know():
    assert narrow(clip(WideChannel(0x40, form=0x11, keys=[(1, 2)]))) is None
    with pytest.raises(FormatError, match="0x18 has no unit"):
        narrow(clip(WideChannel(0x18, keys=FLOATS)))


def test_mesh():
    body = fmod_mesh(
        SQUARE,
        [(0, [0, 1, 2, 3]), (1, [0, 1, 2, 2])],
        [[(0, 100.0)], [(1, 25.0), (0, 75.0)], [(1, 0.0), (0, 100.0)], [(1, 100.0)]],
        materials=[3, 1],
        strip_materials=[0, 1],
        palette=[7, 9],
    )
    data = fmod([body], [0, None], [2])
    model = Fmod.from_bytes(data)
    (mesh,) = model.meshes()
    assert mesh.positions == SQUARE
    assert mesh.triangles == {3: [(0, 1, 2), (2, 1, 3)], 1: [(1, 0, 2)]}
    assert mesh.influences == [[(7, 1.0)], [(9, 0.25), (7, 0.75)], [(7, 1.0)], [(9, 1.0)]]
    assert mesh.normals[0] == (0.0, 1.0, 0.0) and mesh.uvs[3] == (0.25, 0.5)
    assert model.materials() == [0, None] and model.textures() == [2]
    assert model.to_bytes() == data


def test_weights_without_a_palette_name_bones():
    body = fmod_mesh(SQUARE[:1], [], [[(5, 100.0)]])
    assert Fmod.from_bytes(fmod([body], [0], [0])).meshes()[0].influences == [[(5, 1.0)]]


def test_rejects_model():
    data = fmod([fmod_mesh(SQUARE[:1], [], [[(0, 100.0)]])], [0], [0])
    with pytest.raises(FormatError, match="does not span"):
        Fmod.from_bytes(data[:-4])
    longer = bytearray(data)
    struct.pack_into("<I", longer, 12 + 16 + 8, len(data))
    with pytest.raises(FormatError, match="size"):
        Fmod.from_bytes(bytes(longer))
    more = bytearray(data)
    struct.pack_into("<I", more, 12 + 16 + 4, 2)
    with pytest.raises(FormatError):
        Fmod.from_bytes(bytes(more))
    bare = fmod_mesh(SQUARE[:1], [], [])
    assert Fmod.from_bytes(fmod([bare], [0], [0])).meshes()[0].influences == [[]]
    bare.children = [child for child in bare.children if child.tag != 0x80000]
    bare.count -= 1
    with pytest.raises(FormatError, match="has no 0x80000"):
        Fmod.from_bytes(fmod([bare], [0], [0])).meshes()
