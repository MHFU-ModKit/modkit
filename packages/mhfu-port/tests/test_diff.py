# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json

import numpy as np
import pytest
from mhfu import files
from mhfu_port import cli
from mhfu_port.diff import Finding, Report, diff
from mhp_formats import fu, pmo
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.psp.vtype import (
    BITS8,
    BITS16,
    FLOAT,
    VertexType,
    Vertices,
    quantize_vertices,
)
from mhp_formats.skeleton import Bone, Skeleton

POINTS = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0), (0.0, 0.0, 10.0)]
TRIANGLES = [(0, 1, 2), (0, 2, 3), (0, 3, 4)]
VTYPE = VertexType(texture=BITS16, position=BITS16, weight=BITS8, weight_count=2)
NORMAL_VTYPE = VertexType(
    texture=BITS16, position=BITS16, weight=BITS8, weight_count=2, normal=BITS8
)
COLOR_VTYPE = VertexType(texture=BITS16, position=BITS16, weight=BITS8, weight_count=2, color=7)
FLOAT_VTYPE = VertexType(texture=BITS16, position=FLOAT, weight=BITS8, weight_count=2)
ANISOTROPIC = (100.0, 200.0, 400.0)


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
    *,
    vtype=VTYPE,
    normals=None,
    colors=None,
    material=None,
    mesh=None,
    scale=(100.0,) * 3,
    clip=100.0,
    bone=None,
    pmo_tail=b"",
    groups=1,
    materials=1,
) -> bytes:
    weights = weights or [(1.0, 0.0)] * len(points)
    uvs = uvs or [(x / 10, y / 10) for x, y, _ in points]
    kinds = {"weights": weights, "uvs": uvs, "normals": normals, "colors": colors}
    vertices = quantize_vertices(
        vtype, points, scale, **{key: rows for key, rows in kinds.items() if rows is not None}
    )
    group = pmo.Group(
        pmo.Block.build(vertices, triangles), 0, [pmo.BoneSlot(0, 0), pmo.BoneSlot(1, 1)]
    )
    model = pmo.Pmo(
        [pmo.Mesh([group] * groups, [0], **(mesh or {}))],
        [material or pmo.Material()] * materials,
        scale,
        clip,
    )
    model.tail = pmo_tail
    skeleton = Skeleton([Bone(parent=parent) for parent in parents], [0, len(parents)])
    if bone:
        skeleton.bones[1] = Bone(**{"parent": 0, **bone})
    clip_ = Clip([Track([Channel(0x008, [Keyframe(0, 0), Keyframe(value, 10)])])], 1, loop_start)
    anim = fu.Anim([[clip_, None], [None, None]])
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


BASE = build()
HALVES = [(0.5, 0.5)] * 5


def _all(old: bytes, new: bytes) -> list[tuple]:
    return [
        (item.kind, item.where, item.count, item.detail, item.layout)
        for item in diff(old, new).findings
    ]


def _shifted(axis: int, shift: float, **kwargs) -> bytes:
    """The standard build, vertex 4 moved by `shift` along `axis`."""
    point = list(POINTS[4])
    point[axis] += shift
    return build([*POINTS[:4], tuple(point)], **kwargs)


def _entry(base: bytes, index: int, value: bytes) -> bytes:
    pac = Pac.from_bytes(base)
    pac.entries[index] = value
    return pac.to_bytes()


NO_STEP = "0 vertices ride other joints, "
_MOVED = "1 of 5 vertices, max "
GROUP_FINDINGS = {
    "material": (
        BASE,
        build(material=pmo.Material(color=0x80FFFFFF, shadow=0x112233)),
        [("pmo.material", (0,), 1, "ffffffff/007f7f7f -> 80ffffff/00112233", False)],
    ),
    "texture": (
        BASE,
        build(material=pmo.Material(texture=3)),
        [("pmo.texture", (0,), 1, "0 -> 3", False)],
    ),
    "lighting and blend": (
        BASE,
        build(mesh={"lighting": 1, "blend": 5}),
        [("pmo.mesh", (0,), 1, "lighting/blend 0x80000003/0x0 -> 0x1/0x5", False)],
    ),
    "scale and clip": (
        BASE,
        build(scale=(200.0, 100.0, 100.0), clip=50.0),
        [
            (
                "pmo.positions",
                (0,),
                2,
                "2 of 5 vertices, max 0.003052 (0.50 steps), relative 0.000305",
                False,
            ),
            (
                "pmo.layout",
                (),
                1,
                "scale (100.0, 100.0, 100.0) -> (200.0, 100.0, 100.0), clip 100.0 -> 50.0",
                True,
            ),
        ],
    ),
    "uv scale": (
        BASE,
        build(mesh={"uv_scale": (2.0, 2.0)}),
        [
            ("pmo.uvs", (0,), 3, "3 of 5 vertices, max 1", False),
            ("pmo.layout", (0,), 1, "uv scale (1.0, 1.0) -> (2.0, 2.0)", True),
        ],
    ),
    "a vertex fewer": (
        BASE,
        build(POINTS[:4], TRIANGLES[:2]),
        [
            ("pmo.vertices", (0,), 1, "5 -> 4, 1 old and 0 new without a match", False),
            ("pmo.triangles.missing", (0,), 1, "1; 3 -> 2 triangles", False),
            ("pmo.layout", (0,), 1, "indices 5 -> 4, vertex bytes 60 -> 48", True),
            ("pmo.layout", (), 1, "bytes 288 -> 272", True),
        ],
    ),
    "other uvs": (
        BASE,
        build(uvs=[(0.0, 0.0)] * 5),
        [("pmo.uvs", (0,), 3, "3 of 5 vertices, max 1", False)],
    ),
    "other joints": (
        BASE,
        build(weights=[(1.0, 0.0)] * 3 + [(0.0, 1.0)] * 2),
        [("pmo.weights", (0,), 2, "2 vertices ride other joints, 0 other weights (max 0)", False)],
    ),
    "other weights": (
        build(weights=HALVES),
        build(weights=[(0.5, 0.5)] * 3 + [(0.25, 0.75), (0.3, 0.7)]),
        [("pmo.weights", (0,), 2, NO_STEP + "2 other weights (max 0.25)", False)],
    ),
    "a model tail": (
        BASE,
        build(pmo_tail=bytes(32)),
        [("pmo.layout", (), 1, "bytes 288 -> 320", True)],
    ),
    "normals gone": (
        build(vtype=NORMAL_VTYPE, normals=[(0.0, 0.0, 1.0)] * 5),
        BASE,
        [
            ("pmo.normals", (0,), 5, "3 -> 0 components", False),
            ("pmo.layout", (0,), 1, "vtype 0x004b22 -> 0x004b02, vertex bytes 80 -> 60", True),
            ("pmo.layout", (), 1, "bytes 304 -> 288", True),
        ],
    ),
    "a vertex far off": (
        BASE,
        _shifted(0, 2.0, uvs=[(x / 10, y / 10) for x, y, _ in POINTS]),
        [
            (
                "pmo.positions",
                (0,),
                1,
                "1 of 5 vertices, max 1.999 (655.00 steps), relative 0.2",
                False,
            ),
        ],
    ),
    "a group more": (
        BASE,
        build(groups=2),
        [
            ("pmo.groups", (), 1, "1 -> 2", False),
            ("pmo.layout", (), 1, "bytes 288 -> 304", True),
        ],
    ),
    "a group fewer": (
        build(groups=2),
        BASE,
        [
            ("pmo.groups", (), 1, "2 -> 1", False),
            ("pmo.layout", (), 1, "bytes 304 -> 288", True),
        ],
    ),
    "a material more": (
        BASE,
        build(materials=2),
        [("pmo.layout", (), 1, "bytes 288 -> 304, materials 1 -> 2", True)],
    ),
    "a normal turned": (
        build(vtype=NORMAL_VTYPE, normals=[(0.0, 0.0, 1.0)] * 5),
        build(vtype=NORMAL_VTYPE, normals=[(0.0, 0.0, 1.0)] * 4 + [(0.0, 1.0, 0.0)]),
        [("pmo.normals", (0,), 1, _MOVED + "0.9922", False)],
    ),
    "a colour changed": (
        build(vtype=COLOR_VTYPE, colors=[(255, 0, 0, 255)] * 5),
        build(vtype=COLOR_VTYPE, colors=[(255, 0, 0, 255)] * 4 + [(0, 0, 255, 255)]),
        [("pmo.colors", (0,), 1, _MOVED + "255", False)],
    ),
}


@pytest.mark.parametrize("name", GROUP_FINDINGS)
def test_group_findings(name):
    old, new, want = GROUP_FINDINGS[name]
    assert _all(old, new) == want


def test_float_step():
    shift = 2.0**-16
    found = _all(build(vtype=FLOAT_VTYPE), _shifted(2, shift, vtype=FLOAT_VTYPE))
    assert found == [
        (
            "pmo.positions",
            (0,),
            1,
            "1 of 5 vertices, max 1.49e-05 (1.49 steps), relative 1.49e-06",
            False,
        )
    ]


@pytest.mark.parametrize(("axis", "step"), [(0, 100.0), (1, 200.0), (2, 400.0)])
def test_quantised_step(axis, step):
    shift = step / 32768 * 2
    [moved, *_] = _all(build(scale=ANISOTROPIC), _shifted(axis, shift, scale=ANISOTROPIC))
    assert (moved[0], moved[2]) == ("pmo.positions", 1)
    assert f"max {shift:.4g} (2.00 steps), relative" in moved[3]


def _anim_pac(*streams: list, **fields) -> bytes:
    anim = fu.Anim([list(stream) for stream in streams])
    for name, value in fields.items():
        setattr(anim, name, value)
    return _entry(BASE, 3, anim.to_bytes())


def _plain(value: int = 100) -> Clip:
    return Clip([_track((8, value))], 1, 0.0)


SHARED = _plain()
EXTRA_ENTRY = Pac.from_bytes(BASE)
EXTRA_ENTRY.entries.append(b"x")
EXTRA_ENTRY = EXTRA_ENTRY.to_bytes()
PAC_FINDINGS = {
    "an entry more": (BASE, EXTRA_ENTRY, [("pac.entries", (), 1, "4 -> 5", False)]),
    "a longer unknown entry": (
        EXTRA_ENTRY,
        _entry(EXTRA_ENTRY, 4, b"yy"),
        [("pac.entry", (4,), 1, "1 -> 2 bytes", False)],
    ),
    "an entry that does not decode": (
        BASE,
        _entry(BASE, 1, b"junk!"),
        [("pac.entry", (1,), 1, "does not decode: not a PMO b'1.0\\x00'", False)],
    ),
    "alignment": (
        Pac([b"a" * 20, b"b" * 20], 16).to_bytes(),
        Pac([b"a" * 20, b"b" * 20], 8).to_bytes(),
        [("pac.align", (), 1, "16 -> 8", False)],
    ),
    "textures": (BASE, build(textures=b"TEXT"), [("tmh", (), 1, "3 -> 4 bytes", False)]),
    "tail": (BASE, build(tail=bytes(16)), [("pac.tail", (), 1, "0 -> 16 bytes", False)]),
    "streams": (
        _anim_pac([_plain(), None], [None, None]),
        _anim_pac([_plain(), None]),
        [("anim.streams", (), 1, "2 -> 1 streams", False)],
    ),
    "slots": (
        _anim_pac([_plain(), None], [None, None]),
        _anim_pac([_plain(), None, None], [None, None]),
        [("anim.streams", (0,), 1, "2 -> 3 slots", False)],
    ),
    "a clip added": (
        _anim_pac([_plain(), None]),
        _anim_pac([_plain(), _plain()]),
        [("anim.clip.added", (0, 1), 1, "", False)],
    ),
    "a clip missing": (
        _anim_pac([_plain(), _plain()]),
        _anim_pac([_plain(), None]),
        [("anim.clip.missing", (0, 1), 1, "", False)],
    ),
    "slots that share": (
        _anim_pac([_plain(), _plain()]),
        _anim_pac([SHARED, SHARED]),
        [("anim.layout", (0,), 1, "slots share other clips", True)],
    ),
    "an animation tail": (
        _anim_pac([_plain(), None]),
        _anim_pac([_plain(), None], tail=bytes(16)),
        [("anim.layout", (), 1, "tail 0 -> 16 bytes", True)],
    ),
    "a bone more": (
        build(),
        build(parents=(-1, 0, 1)),
        [
            ("skeleton.bones", (), 1, "2 -> 3", False),
            (
                "skeleton.params",
                (),
                1,
                "([0, 2], None, 3221225472) -> ([0, 3], None, 3221225472)",
                False,
            ),
        ],
    ),
    "a bone moved": (
        BASE,
        build(bone={"position": (1.0, 2.0, 3.0)}),
        [("skeleton.position", (1,), 1, "(0.0, 0.0, 0.0) -> (1.0, 2.0, 3.0)", False)],
    ),
    "a bone on another stream": (
        BASE,
        build(bone={"stream": 1}),
        [("skeleton.stream", (1,), 1, "0 -> 1", False)],
    ),
    "a bone of another kind": (
        BASE,
        build(bone={"kind": 2}),
        [("skeleton.kind", (1,), 1, "1 -> 2", False)],
    ),
    "a bone relinked": (
        BASE,
        build(bone={"child": 0, "sibling": 1, "link": 0}),
        [("skeleton.links", (1,), 1, "(-1, -1, -1) -> (0, 1, 0)", False)],
    ),
    "a bone bound differently": (
        BASE,
        build(bone={"rotation": (1.0, 0.0, 0.0), "scale": (2.0, 1.0, 1.0)}),
        [
            (
                "skeleton.bind",
                (1,),
                1,
                "((0.0, 0.0, 0.0), (1.0, 1.0, 1.0), None) -> "
                "((1.0, 0.0, 0.0), (2.0, 1.0, 1.0), None)",
                False,
            )
        ],
    ),
}


@pytest.mark.parametrize("name", PAC_FINDINGS)
def test_pac_findings(name):
    old, new, want = PAC_FINDINGS[name]
    assert _all(old, new) == want


def test_skeleton_tail():
    skeleton = Skeleton.from_bytes(Pac.from_bytes(BASE).entries[0])
    skeleton.tail = bytes(16)
    found = _all(BASE, _entry(BASE, 0, skeleton.to_bytes()))
    assert found == [("skeleton.tail", (), 1, "0 -> 16 bytes", False)]


MIXED = Report(
    [
        Finding("skeleton.parent", (3,), 1, "0 -> -1"),
        Finding("pmo.positions", (2,), 4, "4 of 9"),
        Finding("pmo.weights", (2,), 1),
        Finding("pmo.vertices", (5,), 2, layout=True),
        Finding("anim.keyframes", (1, 7), 3, "tracks 0"),
        Finding("anim.layout", (1,), 1, "tail", layout=True),
        Finding("pac.entry", (4,), 1),
        Finding("tmh", (), 1, "3 -> 4 bytes"),
    ]
)


def test_report_counts_and_views():
    assert MIXED.counts() == {
        "skeleton.parent": 1,
        "pmo.positions": 1,
        "pmo.weights": 1,
        "pmo.vertices": 1,
        "anim.keyframes": 1,
        "anim.layout": 1,
        "pac.entry": 1,
        "tmh": 1,
    }
    assert {group: [item.kind for item in found] for group, found in MIXED.groups().items()} == {
        2: ["pmo.positions", "pmo.weights"],
        5: ["pmo.vertices"],
    }
    assert {key: [item.kind for item in found] for key, found in MIXED.clips().items()} == {
        (1, 7): ["anim.keyframes"]
    }
    assert Report().groups() == {} and not Report()


def test_finding_place():
    assert [item.place() for item in MIXED.findings] == [
        "b3",
        "g2",
        "g2",
        "g5",
        "s1/7",
        "s1",
        "e4",
        "tmh",
    ]
    assert Finding("pmo.layout").place() == "pmo"


def test_report_text_and_json():
    assert MIXED.text(limit=1).splitlines() == [
        "6 model findings, 2 layout-only",
        "model:",
        "  skeleton.parent: 1 findings, 1 items",
        "    b3: 0 -> -1",
        "  pmo.positions: 1 findings, 4 items",
        "    g2: 4 of 9",
        "  pmo.weights: 1 findings, 1 items",
        "    g2",
        "  anim.keyframes: 1 findings, 3 items",
        "    s1/7: tracks 0",
        "  pac.entry: 1 findings, 1 items",
        "    e4",
        "  tmh: 1 findings, 1 items",
        "    tmh: 3 -> 4 bytes",
        "layout only:",
        "  pmo.vertices: 1 findings, 2 items",
        "    g5",
        "  anim.layout: 1 findings, 1 items",
        "    s1: tail",
    ]
    body = MIXED.to_json()
    assert body["counts"] == MIXED.counts()
    assert body["findings"][1] == {
        "kind": "pmo.positions",
        "where": (2,),
        "count": 4,
        "detail": "4 of 9",
        "layout": False,
    }


def test_report_text_limit():
    found = [Finding("pmo.mesh", (index,), 1, f"d{index}") for index in (3, 2, 1)]
    text = Report([Finding("pmo.mesh", (), 1, "whole"), *found]).text(limit=2)
    assert text.splitlines()[2:] == [
        "  pmo.mesh: 4 findings, 4 items",
        "    pmo: whole",
        "    g3: d3",
        "    ... 2 more",
    ]


TWIN_POINTS = [*POINTS, POINTS[0]]
TWIN_TRIANGLES = [*TRIANGLES, (5, 4, 1)]
TWINS = {
    "uvs": {"uvs": [(0.0, 0.0)] * 5 + [(0.9, 0.9)]},
    "weights": {"weights": [(1.0, 0.0)] * 5 + [(0.0, 1.0)]},
    "normals": {
        "vtype": NORMAL_VTYPE,
        "normals": [(0.0, 0.0, 1.0)] * 5 + [(0.0, 1.0, 0.0)],
    },
    "colors": {
        "vtype": COLOR_VTYPE,
        "colors": [(255, 0, 0, 255)] * 5 + [(0, 0, 255, 255)],
    },
}


@pytest.mark.parametrize("name", TWINS)
def test_twin_vertices_pair(name):
    """Two vertices share a position and differ in one attribute; the new model lists them the
    other way round."""
    fields = TWINS[name]
    swap = {0: 5, 5: 0}
    swapped = {
        key: [rows[swap.get(index, index)] for index in range(6)]
        if isinstance(rows, list)
        else rows
        for key, rows in fields.items()
    }
    triangles = [tuple(swap.get(vertex, vertex) for vertex in tri) for tri in TWIN_TRIANGLES]
    old = build(TWIN_POINTS, TWIN_TRIANGLES, **fields)
    assert kinds(old, build(TWIN_POINTS, triangles, **swapped)) == {}
