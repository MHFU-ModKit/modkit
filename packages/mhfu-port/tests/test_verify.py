# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import pytest
from mhfu import checkout
from mhfu.files import monster_pac
from mhfu_port import build, manifest, mesh, motion, verify
from mhfu_port.cli import main
from mhfu_port.mesh import Part, Skinned
from mhp_formats import Channel, Clip, Keyframe, Pac, fu
from mhp_formats.anim import quantize
from mhp_formats.skeleton import Bone, Skeleton

PORTS = checkout.ports()
TIGREX = 75
LOC_Y = 0x080
LOC_Z = 0x100
FRAMES = 8
# a root, a pelvis forking into a front leg (with a foot) and a rear leg
PARENTS = [-1, 0, 1, 1, 2]
LOCAL = [
    (0.0, 0.0, 0.0),
    (0.0, 100.0, 0.0),
    (50.0, 0.0, 0.0),
    (-50.0, 0.0, 0.0),
    (0.0, -100.0, 0.0),
]
VERTICES = [(50.0, 100.0, 0.0), (-50.0, 100.0, 0.0), (0.0, 120.0, 0.0), (50.0, 0.0, 0.0)]
JOINT = [2, 3, 1, 4]
TRIANGLES = [(0, 1, 2), (0, 2, 3)]
AT_6 = 3 * 0.75**2 - 2 * 0.75**3
"""How far a lift has risen at frame 6 of FRAMES: the spline between two keys without eases."""


def skeleton(parents=PARENTS, local=LOCAL, streams=None):
    streams = streams or [0] * len(parents)
    bones = [
        Bone(parent=parent, position=offset, stream=stream)
        for parent, offset, stream in zip(parents, local, streams, strict=True)
    ]
    return Skeleton(bones, [0])


def model(joints=JOINT):
    part = Part(
        VERTICES, [], [(0.0, 0.0)] * 4, [], TRIANGLES, [[(joint, 1.0)] for joint in joints], 0
    )
    return mesh.build([Skinned(part, part.influences)], (256.0, 256.0, 256.0), tip=None)


def lifted(joint, units):
    """A clip raising `joint` by `units` over FRAMES frames; every other joint rests."""
    tracks = [motion.rest(FRAMES) for _ in PARENTS]
    bind = LOCAL[joint][1]
    keys = [Keyframe(quantize("loc", bind), 0), Keyframe(quantize("loc", bind + units), FRAMES)]
    tracks[joint].channels.append(Channel(LOC_Y, keys))
    return Clip(tracks)


def pac(*clips, skel=None, pmo=None):
    anim = fu.Anim([list(clips)])
    entries = [(skel or skeleton()).to_bytes(), (pmo or model()).to_bytes(), b"", anim.to_bytes()]
    return Pac(entries).to_bytes()


def port(*clips, skel=None, pmo=None):
    return verify.Port(pac(*clips, skel=skel, pmo=pmo))


def rest():
    return lifted(0, 0.0)


def checks(ported, *donor):
    return {check.name: check for check in verify.audit(ported, *donor)}


def test_branches():
    assert verify.branches(PARENTS, 1) == {2: 2, 4: 2, 3: 3}


def test_tear():
    ported = port(rest(), lifted(3, 400.0))
    tear = verify.tear(ported)
    assert tear is not None and (tear.slot, tear.frame, tear.joints) == (1, 6, (2, 3))
    assert tear.growth == pytest.approx(math.hypot(100, 400 * AT_6) - 100, abs=0.5)
    assert verify.tear(port(rest())).growth == pytest.approx(0.0, abs=1e-6)


def test_worst_and_faces():
    ported = port(rest(), lifted(4, -50.0))
    (top, *_) = verify.worst(ported)
    assert (top.slot, top.frame, top.joints) == (1, 6, (2, 4))
    assert top.growth == pytest.approx(50 * AT_6, abs=0.1)
    (face, ratio), *more = verify.faces(ported, 1, FRAMES)
    assert not more and face.joints == (2, 4) and ratio == pytest.approx(1.5, rel=1e-3)
    with pytest.raises(ValueError, match="slot 5 is empty"):
        verify.faces(ported, 5, 0)


def test_audit():
    ok = checks(port(rest()))
    assert all(check.ok for check in ok.values()), [check for check in ok.values() if not check.ok]
    assert ok["location channels vs the body fork (report)"].detail.startswith("fork 1")
    torn = checks(port(rest(), lifted(3, 400.0)))
    assert not torn["clips do not tear the mesh across the body fork"].ok
    narrow = checks(port(Clip([motion.rest(FRAMES)] * 4)))
    assert not narrow["each animation stream carries its part's joints"].ok
    split = checks(port(rest(), skel=skeleton(streams=[0, 0, 1, 0, 1])))
    assert not split["the animated joints' streams form contiguous runs"].ok
    late = checks(port(rest(), skel=skeleton(parents=[-1, 0, 4, 1, 2])))
    assert not late["every parent precedes its child"].ok
    still = checks(port(rest(), skel=Skeleton(skeleton().bones, [0, 2])))
    assert not still["little geometry on a joint the animation does not reach"].ok


def test_correspondence():
    donor = Skeleton([Bone(parent=-1), Bone(parent=0, position=(0.0, 5.0, 0.0))])
    donor.bones += [Bone(parent=1, position=(1.0, 0.0, 0.0)), Bone(position=(9.0, 5.0, 0.0))]
    donor.bones.insert(2, Bone(parent=1, position=(-1.0, 0.0, 0.0)))
    # a pad above the root, the two children swapped, the orphan re-parented under bone 1
    parents = [-1, 0, 1, 2, 2, 2]
    local = [(0.0, 0.0, 0.0)] * 2 + [(0.0, 5.0, 0.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)]
    local.append((9.0, 0.0, 0.0))
    matching = verify.correspondence(donor, skeleton(parents, local))
    assert (matching.joint_of, matching.pad, matching.by_position) == (
        {0: 1, 1: 2, 2: 4, 3: 3, 4: 5},
        1,
        {4},
    )
    assert matching.tree == {0: 1, 1: 2, 2: 4, 3: 3}


def test_correspondence_second_root():
    """A second root at the origin goes onto the port's, not onto the pad above the first."""
    donor = Skeleton([Bone(parent=-1), Bone(parent=0, position=(0.0, 5.0, 0.0)), Bone()])
    donor.bones.append(Bone(parent=2, position=(0.0, 0.0, 9.0)))
    parents = [-1, 0, 1, -1, 3]
    local = [(0.0, 0.0, 0.0)] * 2 + [(0.0, 5.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 9.0)]
    matching = verify.correspondence(donor, skeleton(parents, local))
    assert (matching.joint_of, matching.pad, matching.by_position) == (
        {0: 1, 1: 2, 2: 3, 3: 4},
        1,
        {2, 3},
    )


def test_audit_donor():
    parts = [Part(VERTICES, [], [], [], TRIANGLES, [[(joint, 1.0)] for joint in JOINT], 0)]
    good = checks(port(rest()), skeleton(), parts)
    assert all(check.ok for check in good.values()), [
        check for check in good.values() if not check.ok
    ]
    moved = checks(port(rest(), pmo=model([2, 3, 1, 2])), skeleton(), parts)
    assert moved["every vertex keeps the donor's joints"].detail == "1 differ"
    short = checks(port(rest()), skeleton(), [*parts, parts[0]])
    assert not short["vertex count kept"].ok


def sized(joint, *raw):
    """A clip whose `joint` takes these raw sizes, 4 frames apart."""
    clip = rest()
    clip.tracks[joint].channels.append(
        Channel(0x1, [Keyframe(value, 4 * index) for index, value in enumerate(raw)])
    )
    return clip


def test_swell():
    name = "clips do not blow a joint up"
    assert checks(port(rest()))[name].detail == "no size channels"
    small = port(rest(), sized(1, 16, 320))
    assert verify.swell(small) == verify.Swell(20.0, 1, 4, 1) and checks(small)[name].ok
    angle = quantize("rot", 1.0)
    broken = checks(port(rest(), sized(1, angle)))[name]
    assert not broken.ok and broken.detail == "163.0 times (slot 1 frame 0, joint 1)"
    both = sized(1, 16 * 10)
    both.tracks[4].channels.append(Channel(0x1, [Keyframe(16 * 5, 0)]))
    both.tracks[2].channels.append(Channel(0x1, [Keyframe(16 * 5, 0)]))
    assert verify.swell(port(both)).size == 250.0


def test_swell_only_where_vertices_ride():
    assert verify.swell(port(sized(0, 16, 1600), pmo=model([0, 0, 0, 0]))).size == 100.0
    assert verify.swell(port(sized(4, 1600), pmo=model([2, 3, 1, 2]))).size == 1.0


def test_commands(tmp_path, capsys):
    torn, flat = tmp_path / "torn.bin", tmp_path / "flat.bin"
    torn.write_bytes(pac(rest(), lifted(3, 400.0)))
    raised = lifted(0, 0.0)
    root = raised.tracks[0].channels[-1]
    root.keyframes[:] = [
        keyframe._replace(value=quantize("loc", 30.0)) for keyframe in root.keyframes
    ]
    flat.write_bytes(pac(rest(), raised))
    assert main(["verify", str(torn)]) == 1
    assert main(["stretch", str(torn), "--fork"]) == 0
    tear = math.hypot(100, 400 * AT_6) - 100
    assert (
        f"worst tear {tear:.0f} units (slot 1 frame 6, group 0, joints 2-3)"
        in capsys.readouterr().out
    )
    assert main(["stretch", str(torn)]) == main(["stretch", str(torn), "--slot", "1"]) == 0
    assert main(["floor", str(torn), str(flat)]) == 0
    assert "flat.bin stands +30.0 units against torn.bin" in capsys.readouterr().out


def test_host(data):
    ported = verify.Port(data.mhfu.read(monster_pac(TIGREX)))
    assert all(check.ok for check in verify.audit(ported, host=ported))
    assert verify.tear(ported) is None


def test_walk_check():
    bones = skeleton()
    bones.bones[0] = Bone(parent=-1, child=1, position=LOCAL[0], stream=0)
    there = lifted(0, 0.0)
    there.tracks[1].channels.append(Channel(LOC_Z, [Keyframe(0, 0), Keyframe(1600, FRAMES)]))
    once = port(there, rest(), skel=bones)
    there.loop = True
    stands = rest()
    stands.loop = True
    ported = port(there, stands, skel=bones)
    found = [verify.walk_check(ported, entry) for entry in (0, 1, 2)]
    assert [(check.ok, check.detail) for check in found] == [
        (True, "entry 0 goes 100 forward in 8 frames"),
        (False, "entry 1 goes 0 forward in 8 frames"),
        (False, "entry 2 is empty"),
    ]
    assert (
        verify.walk_check(once, 0).detail == "entry 0 goes 100 forward in 8 frames and plays once"
    )
    assert not verify.walk_check(once, 0).ok


def test_tip_check(data, tmp_path, capsys):
    host = verify.Port(data.mhfu.read(monster_pac(TIGREX)))
    assert verify.tip_check(host, host).detail == "chain 45 46 47, carriers 43 43 44"
    one = verify.Port(data.mhfu.read(monster_pac(TIGREX)))
    del one.model.meshes[1:]
    lone = verify.tip_check(one, host)
    assert lone.detail.startswith("one mesh record") and not lone.ok
    adopted = verify.Port(data.mhfu.read(monster_pac(TIGREX)))
    adopted.skeleton.bones[45].parent = 1
    uncut = verify.tip_check(adopted, host)
    assert uncut.detail == "no tail tip: never cut" and uncut.ok
    swapped = verify.Port(data.mhfu.read(monster_pac(TIGREX)))
    swapped.model.meshes[1].groups[0] = swapped.model.meshes[0].groups[0]
    assert "ride joints off the tip" in verify.tip_check(swapped, host).detail
    assert verify.tip_check(port(rest()), port(rest())).ok
    bare = tmp_path / "bare.bin"
    bare.write_bytes(pac(rest()))
    assert main(["verify", str(bare)]) == 0
    assert main(["verify", str(bare), "--host", str(TIGREX), "--data", str(data.mhfu.root)]) == 1
    said = capsys.readouterr().out
    assert "PASS  the host's dropped tail" in said and "2 failed" in said
    assert all(f"FAIL  the host gets there, walking by entry {entry}" in said for entry in (3, 10))


@pytest.mark.parametrize("name", sorted(path.stem for path in PORTS.glob("*.toml")))
def test_ports(data, tmp_path, name):
    """Every port, as built, passes verify against its donor."""
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    pac = tmp_path / "port.bin"
    pac.write_bytes(build.build(port_manifest, data).pac)
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["verify", str(pac), "--manifest", str(PORTS / f"{name}.toml"), *games]) == 0


def written(tmp_path, name, *clips):
    path = tmp_path / name
    path.write_bytes(pac(*clips))
    return str(path)


def printed(capsys, *argv: str) -> tuple[int, list[str]]:
    code = main(list(argv))
    return code, capsys.readouterr().out.splitlines()


def test_verify_listing(tmp_path, capsys):
    torn = written(tmp_path, "torn.bin", rest(), lifted(3, 400.0))
    code, lines = printed(capsys, "verify", torn)
    assert code == 1 and len(lines) == 20 and lines[-1] == "18 checks, 1 failed"
    assert lines[0].rstrip() == "PASS  every parent precedes its child"
    assert lines[-4] == (
        "FAIL  clips do not tear the mesh across the body fork"
        "          252 units (slot 1 frame 6, group 0, joints 2-3)"
    )
    code, lines = printed(capsys, "verify", written(tmp_path, "ok.bin", rest()))
    assert code == 0 and lines[-1] == "18 checks, 0 failed"


WORST = [
    "6 clip samples, worst 268 units",
    "  +    268  slot   1 frame   6  group   0  joints 1-3",
]
STRETCH = {
    "worst": ([], 7, [*WORST, "  +    133  slot   1 frame   4  group   0  joints 1-3"]),
    "top 1": (["--top", "1"], 2, WORST),
    "slot": (
        ["--slot", "1"],
        3,
        [
            "slot 1 frame 4: 1 triangles grow",
            "grown >50: 1, >150: 0",
            "  +    133    3.5x  group   0  joints 1-3",
        ],
    ),
    "slot frame top 0": (
        ["--slot", "1", "--frame", "3", "--top", "0"],
        2,
        ["slot 1 frame 3: 1 triangles grow", "grown >50: 1, >150: 0"],
    ),
    "slot none grows": (
        ["--slot", "0"],
        2,
        ["slot 0 frame 4: 0 triangles grow", "grown >50: 0, >150: 0"],
    ),
    "fork": (
        ["--fork"],
        2,
        ["worst tear 252 units (slot 1 frame 6, group 0, joints 2-3)", "gate: 120 units"],
    ),
}


@pytest.mark.parametrize("case", STRETCH)
def test_stretch(tmp_path, capsys, case):
    args, count, want = STRETCH[case]
    torn = written(tmp_path, "torn.bin", rest(), lifted(3, 400.0))
    code, lines = printed(capsys, "stretch", torn, *args)
    assert code == 0 and len(lines) == count and lines[: len(want)] == want


def test_stretch_edges(tmp_path, capsys):
    assert printed(capsys, "stretch", written(tmp_path, "none.bin"))[1] == ["no clips"]
    torn = written(tmp_path, "torn.bin", rest(), lifted(3, 400.0))
    assert main(["stretch", torn, "--slot", "5"]) == 1
    assert capsys.readouterr().err == "mhfu-port stretch: slot 5 is empty in this port\n"


def test_floor_listing(tmp_path, capsys):
    plain = written(tmp_path, "plain.bin", rest(), rest())
    raised = lifted(0, 0.0)
    root = raised.tracks[0].channels[-1]
    root.keyframes[:] = [
        keyframe._replace(value=quantize("loc", 30.0)) for keyframe in root.keyframes
    ]
    assert printed(capsys, "floor", plain, written(tmp_path, "raised.bin", rest(), raised))[1] == [
        "              floor  vertex  joint",
        "plain.bin       0.0       3  4",
        "raised.bin     30.0       3  4",
        "",
        "raised.bin stands +30.0 units against plain.bin",
    ]
    assert printed(capsys, "floor", plain)[1] == [
        "             floor  vertex  joint",
        "plain.bin      0.0       3  4",
    ]
    assert main(["floor"]) == 1
    assert capsys.readouterr().err == "mhfu-port floor: give PACs to measure, or --host\n"


def rows(found):
    return [(check.name, bool(check.ok), check.detail) for check in found]


def test_audit_details():
    assert rows(verify.audit(port(rest()))) == [
        ("every parent precedes its child", True, ""),
        ("the skeleton lists its roots", True, ""),
        ("the animated joints' streams form contiguous runs", True, ""),
        ("each stream past the first is one subtree", True, ""),
        ("each animation stream carries its part's joints", True, ""),
        ("every clip has tracks", True, ""),
        ("no scale channels", True, ""),
        ("no channel twice in a track", True, ""),
        ("keyframes at frame 0 or later", True, ""),
        ("keyframes in frame order", True, ""),
        ("no channel without keyframes", True, ""),
        ("every skinned joint exists", True, ""),
        ("no group without vertices", True, ""),
        ("animation partition vs FK walk (report)", True, "partition 5, walk 5"),
        ("location channels vs the body fork (report)", True, "fork 1, location on 0"),
        (
            "little geometry on a joint the animation does not reach",
            True,
            "0 of 4 vertices ride none",
        ),
        (
            "clips do not tear the mesh across the body fork",
            True,
            "0 units (slot 0 frame 2, group 0, joints 2-3)",
        ),
        ("clips do not blow a joint up", True, "no size channels"),
    ]


def test_audit_unreached():
    short = Skeleton(skeleton().bones, [0, 3])
    assert rows(verify.audit(port(rest(), skel=short)))[13:] == [
        (
            "animation partition vs FK walk (report)",
            True,
            "partition 3, walk 5: joints 3..4 get no bone section",
        ),
        ("location channels vs the body fork (report)", True, "fork 1, location on 0"),
        (
            "little geometry on a joint the animation does not reach",
            False,
            "2 of 4 vertices ride 3 4",
        ),
        (
            "clips do not tear the mesh across the body fork",
            True,
            "0 units (slot 0 frame 2, group 0, joints 2-3)",
        ),
        ("clips do not blow a joint up", True, "no size channels"),
    ]


def test_audit_against_donor():
    parts = [Part(VERTICES, [], [], [], TRIANGLES, [[(joint, 1.0)] for joint in JOINT], 0)]
    tail = [
        ("every donor bone survives in the port's rig", True, "pad 0, re-parented none"),
        ("vertex count kept", True, "4, donor 4"),
        ("every vertex keeps the donor's joints", True, "0 differ"),
        ("weights within one u8 step", True, "worst 0.000000"),
    ]
    assert rows(verify.audit(port(rest()), skeleton(), parts))[18:] == tail
    moved = rows(verify.audit(port(rest(), pmo=model([2, 3, 1, 2])), skeleton(), parts))[18:]
    assert moved == [
        *tail[:2],
        ("every vertex keeps the donor's joints", False, "1 differ"),
        tail[3],
    ]
    assert rows(verify.audit(port(rest()), skeleton(), [*parts, parts[0]]))[18:] == [
        tail[0],
        ("vertex count kept", False, "4, donor 8"),
    ]
    donor = skeleton()
    donor.bones.append(Bone(parent=4, position=(0.0, 1.0, 0.0)))
    assert rows(verify.audit(port(rest()), donor))[18:] == [
        ("every donor bone survives in the port's rig", False, "missing 5")
    ]
