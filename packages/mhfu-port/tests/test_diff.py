# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json

import numpy as np
from mhfu import files
from mhfu_port import cli
from mhfu_port.diff import diff
from mhp_formats import fu, pmo
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.psp.vtype import BITS8, BITS16, VertexType, Vertices, quantize_vertices
from mhp_formats.skeleton import Bone, Skeleton

POINTS = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0), (0.0, 0.0, 10.0)]
TRIANGLES = [(0, 1, 2), (0, 2, 3), (0, 3, 4)]
VTYPE = VertexType(texture=BITS16, position=BITS16, weight=BITS8, weight_count=2)


def build(
    points=POINTS,
    triangles=TRIANGLES,
    weights=None,
    parents=(-1, 0),
    loop_start=0.0,
    value=100,
    tail=b"",
    textures=b"tex",
    uvs=None,
) -> bytes:
    weights = weights or [(1.0, 0.0)] * len(points)
    uvs = uvs or [(x / 10, y / 10) for x, y, _ in points]
    vertices = quantize_vertices(VTYPE, points, (100.0,) * 3, uvs=uvs, weights=weights)
    group = pmo.Group(
        pmo.Block.build(vertices, triangles), 0, [pmo.BoneSlot(0, 0), pmo.BoneSlot(1, 1)]
    )
    model = pmo.Pmo([pmo.Mesh([group], [0])], [pmo.Material()], (100.0,) * 3, 100.0)
    skeleton = Skeleton([Bone(parent=parent) for parent in parents], [0, len(parents)])
    clip = Clip([Track([Channel(0x008, [Keyframe(0, 0), Keyframe(value, 10)])])], 1, loop_start)
    anim = fu.Anim([[clip, None], [None, None]])
    return Pac(
        [skeleton.to_bytes(), model.to_bytes(), textures, anim.to_bytes()], 16, tail
    ).to_bytes()


def kinds(old: bytes, new: bytes) -> dict[str, int]:
    """Items per model finding kind."""
    out: dict[str, int] = {}
    for finding in diff(old, new).findings:
        if not finding.layout:
            out[finding.kind] = out.get(finding.kind, 0) + finding.count
    return out


def test_same():
    report = diff(build(), build())
    assert not report
    assert report.text() == "no differences"


def test_restrip_is_layout():
    order = [3, 0, 4, 2, 1]
    points = [POINTS[index] for index in order]
    new_index = {old: new for new, old in enumerate(order)}
    triangles = [
        (new_index[second], new_index[third], new_index[first])
        for first, second, third in reversed(TRIANGLES)
    ]
    report = diff(build(), build(points, triangles))
    assert report
    assert all(finding.layout for finding in report.findings)


def test_triangle_kinds():
    new = [(0, 2, 1), (0, 3, 4), (0, 3, 4)]
    assert kinds(build(), build(triangles=new)) == {
        "pmo.triangles.mirrored": 1,
        "pmo.triangles.duplicated": 1,
        "pmo.triangles.missing": 1,
    }


def test_added():
    old = [TRIANGLES[0], TRIANGLES[2]]
    assert kinds(build(triangles=old), build()) == {"pmo.triangles.added": 1}


def test_moved_vertex():
    points = [*POINTS[:4], (0.0, 0.5, 10.0)]
    report = diff(build(), build(points, uvs=[(x / 10, y / 10) for x, y, _ in POINTS]))
    [found] = [finding for finding in report.findings if not finding.layout]
    assert (found.kind, found.where, found.count) == ("pmo.positions", (0,), 1)


def test_scale_drift():
    points = [(x * 1.0005, y, z) for x, y, z in POINTS]
    uvs = [(x / 10, y / 10) for x, y, _ in POINTS]
    [found] = diff(build(), build(points, uvs=uvs)).findings
    assert (found.kind, found.count) == ("pmo.positions", 2)
    assert "(1.00 steps)" in found.detail


def test_extra_vertex():
    points, triangles = [*POINTS, (5.0, 5.0, 5.0)], [*TRIANGLES, (2, 1, 5)]
    assert kinds(build(), build(points, triangles)) == {
        "pmo.vertices": 1,
        "pmo.triangles.added": 1,
    }


def test_weights():
    weights = [(1.0, 0.0)] * 4 + [(0.0, 1.0)]
    assert kinds(build(), build(weights=weights)) == {"pmo.weights": 1}


def test_skeleton():
    [found] = diff(build(), build(parents=(-1, -1))).findings
    assert (found.kind, found.where) == ("skeleton.parent", (1,))


def test_animation():
    report = diff(build(), build(loop_start=4.0, value=99))
    assert report.counts() == {"anim.loop_start": 1, "anim.keyframes": 1}
    assert list(report.clips()) == [(0, 0)]


def test_clip_gone():
    old, new = Pac.from_bytes(build()), Pac.from_bytes(build())
    anim = fu.Anim.from_bytes(new.entries[3])
    anim.streams[0][0] = None
    new.entries[3] = anim.to_bytes()
    assert diff(old.to_bytes(), new.to_bytes()).counts() == {"anim.clip.missing": 1}


def test_pac_and_textures():
    report = diff(build(), build(tail=bytes(16), textures=b"TEX"))
    assert report.counts() == {"pac.tail": 1, "tmh": 1}


def test_text_limit():
    text = diff(build(parents=(-1, 0, 1)), build(parents=(-1, -1, 0))).text(limit=1)
    assert text.splitlines() == [
        "2 model findings, 0 layout-only",
        "model:",
        "  skeleton.parent: 2 findings, 2 items",
        "    b1: 0 -> -1",
        "    ... 1 more",
    ]


def test_cli(tmp_path, capsys):
    old, new = tmp_path / "old.bin", tmp_path / "new.bin"
    old.write_bytes(build())
    new.write_bytes(build(parents=(-1, -1)))
    assert cli.main(["diff", str(old), str(new), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"] == {"skeleton.parent": 1}


def test_native_restrip(game):
    """Every block of the Tigrex with its vertices shuffled and re-stripped: layout only."""
    raw = game.read(files.monster_pac(75))
    pac = Pac.from_bytes(raw)
    model = pmo.Pmo.from_bytes(pac.entries[1])
    rng = np.random.default_rng(0)
    for group in model.groups():
        vertices = group.block.vertices
        order = [int(index) for index in rng.permutation(len(vertices))]
        new_index = {old: new for new, old in enumerate(order)}
        rows = [
            [column[index] for index in order] if column else column
            for column in (vertices.weight, vertices.texture, vertices.normal)
        ]
        colors = [vertices.color[index] for index in order] if vertices.color else vertices.color
        shuffled = Vertices(
            vertices.vtype,
            rows[0],
            rows[1],
            colors,
            rows[2],
            [vertices.position[index] for index in order],
        )
        triangles = [
            (new_index[first], new_index[second], new_index[third])
            for first, second, third in group.block.triangles()
        ]
        group.block = pmo.Block.build(
            shuffled, [triangle for triangle in triangles if len(set(triangle)) == 3]
        )
    pac.entries[1] = model.to_bytes()
    assert not diff(raw, raw)
    report = diff(raw, pac.to_bytes())
    assert report
    assert all(finding.layout for finding in report.findings)


def _with_clip(clip: Clip) -> bytes:
    """The standard build with its first clip replaced."""
    pac = Pac.from_bytes(build())
    anim = fu.Anim.from_bytes(pac.entries[3])
    anim.streams[0][0] = clip
    pac.entries[3] = anim.to_bytes()
    return pac.to_bytes()


def _track(*channels: tuple[int, int]) -> Track:
    """A track of channels `(bit, last value)`, each with two keyframes."""
    return Track([Channel(bit, [Keyframe(0, 0), Keyframe(value, 10)]) for bit, value in channels])


def _findings(old: Clip, new: Clip) -> list[tuple]:
    found = diff(_with_clip(old), _with_clip(new)).findings
    return [(item.kind, item.where, item.count, item.detail, item.layout) for item in found]


def test_clip_tracks():
    old = Clip([_track((8, 100))], 1, 0.0)
    new = Clip([_track((8, 100)), _track((8, 100)), _track((8, 100))], 1, 0.0)
    assert _findings(old, new) == [("anim.tracks", (0, 0), 2, "1 -> 3", False)]
    assert _findings(new, old) == [("anim.tracks", (0, 0), 2, "3 -> 1", False)]


def test_clip_loop():
    old = Clip([_track((8, 100))], 1, 0.0)
    assert _findings(old, Clip(old.tracks, 0, 0.0)) == [("anim.loop", (0, 0), 1, "1 -> 0", False)]
    assert _findings(old, Clip(old.tracks, 1, 4.0)) == [
        ("anim.loop_start", (0, 0), 1, "0.0 -> 4.0", False)
    ]


def test_clip_channels_keys():
    old = Clip([_track((8, 100)), _track((8, 100)), _track((8, 100)), _track((8, 100))], 1, 0.0)
    moved = Clip(
        [_track((8, 100)), _track((8, 90)), _track((8, 80)), _track((8, 100), (16, 5))], 1, 0.0
    )
    assert _findings(old, moved) == [
        ("anim.channels", (0, 0), 1, "tracks 3", False),
        ("anim.keyframes", (0, 0), 2, "tracks 1-2, max value change 20", False),
    ]
    spread = Clip([_track((8, 99)), _track((8, 100)), _track((8, 98)), _track((8, 97))], 1, 0.0)
    assert _findings(old, spread) == [
        ("anim.keyframes", (0, 0), 3, "tracks 0,2-3, max value change 3", False)
    ]


def test_clip_channel_order():
    old = Clip([_track((8, 100), (16, 5))], 1, 0.0)
    new = Clip([_track((16, 5), (8, 100))], 1, 0.0)
    assert _findings(old, new) == [("anim.layout", (0, 0), 1, "channel order", True)]


def test_clip_longer_keys():
    old = Clip([_track((8, 100))], 1, 0.0)
    longer = Clip(
        [Track([Channel(8, [Keyframe(0, 0), Keyframe(100, 10), Keyframe(7, 20)])])], 1, 0.0
    )
    assert _findings(old, longer) == [
        ("anim.keyframes", (0, 0), 1, "tracks 0, max value change 0", False)
    ]
