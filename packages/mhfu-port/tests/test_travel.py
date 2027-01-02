# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu import checkout, monster_frames
from mhfu_port import build, fk, manifest, motion, p3monster, travel
from mhfu_port.cli import main
from mhfu_port.cli import travel as travel_cli
from mhfu_port.model import ANIMATION, SKELETON
from mhfu_port.rig import tip_of
from mhfu_port.testing import skeleton as rig
from mhp_formats import fu
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

PORTS = checkout.ports()
LOC = (0x040, 0x080, 0x100)
ROT = (0x008, 0x010, 0x020)
UNIT = 16
"""Raw location units in one world unit."""
QUARTER = 4096
"""Raw rotation units in a quarter turn."""


def loc(axis: int, *keys: tuple[int, float], ease: int = 0) -> Channel:
    return Channel(
        LOC[axis], [Keyframe(round(value * UNIT), frame, ease, -ease) for frame, value in keys]
    )


def rot(axis: int, *keys: tuple[int, float]) -> Channel:
    """`keys` in degrees."""
    return Channel(
        ROT[axis], [Keyframe(round(value / 90 * QUARTER), frame) for frame, value in keys]
    )


def test_a_location_is_told_at_every_whole_frame():
    clip = Clip([Track(), Track([loc(1, (0, 0.0), (4, 40.0)), loc(2, (0, 0.0), (4, 0.0))])])
    assert motion.places(clip, 1, 1) == (0.0, 6.25, 20.0, 33.75, 40.0)
    for track, axis in ((1, 0), (1, 2), (0, 1), (9, 1)):  # no channel, no way, no track
        assert motion.places(clip, track, axis) == ()


def dash(base: list[Channel], top: list[Channel], turn: float = 0.0) -> Clip:
    """A donor's clip: travel on joint 0 (`base`), the hip on the root (`top`), and a body
    that turns `turn` degrees."""
    body = Track([rot(1, (0, 0), (40, turn))]) if turn else Track([rot(0, (0, 5), (40, 5))])
    return Clip([Track(base), Track(top), body, Track()])


HIP = loc(1, (0, 200), (40, 220))


def pack(*clips: Clip) -> fu.Anim:
    return fu.Anim([list(clips), []])


def pac(tmp_path, anim: fu.Anim):
    path = tmp_path / "port.bin"
    entries = [b""] * 4
    entries[SKELETON], entries[ANIMATION] = rig().to_bytes(), anim.to_bytes()
    path.write_bytes(Pac(entries).to_bytes())
    return path


def test_pace():
    there = [Track([loc(2, (0, 0), (40, 300))]), Track([loc(2, (0, 20), (40, 120)), HIP])]
    assert travel.pace(Clip(there, loop=True)) == pytest.approx(10.0)
    assert travel.pace(Clip(there)) == 0.0, "plays once"
    assert travel.pace(Clip([Track(), Track([HIP])], loop=True)) == 0.0
    assert travel.pace(Clip(loop=True)) == 0.0


def test_root():
    assert travel.root(rig()) == 1


def test_travel_on_joint0_is_drawn():
    (travel_info,) = travel.measure(pack(dash([loc(2, (0, 0), (40, 1000))], [HIP], 20.0)), rig())
    assert (travel_info.entry, travel_info.frames, travel_info.carried, travel_info.drawn) == (
        0,
        40,
        (0.0, 0.0),
        (0.0, 1000.0),
    )
    assert travel_info.turn == pytest.approx(20 / 360 * travel.TURN, abs=3)  # raw keys round
    assert travel_info.seconds() == pytest.approx(40 / 2 / 30)


def test_carry_moves_travel_to_root_and_height_to_joint0():
    clip = dash([loc(2, (0, 0), (40, 1000)), loc(1, (0, 165), (40, 165))], [HIP, loc(0, (0, -30))])
    after = travel.carry(pack(clip), rig())
    (travel_info,) = travel.measure(after, rig())
    assert travel_info.carried == (0.0, 1000.0) and travel_info.drawn == (0.0, 0.0)
    first_clip = after.streams[0][0]
    assert first_clip is not None
    _, positions = fk.Curves(first_clip, fk.Rig.from_skeleton(rig())).pose(np.array([0.0, 40.0]))
    assert positions[:, 0].tolist() == [[-30.0, 365.0, 0.0], [-30.0, 385.0, 0.0]]


def test_a_clip_that_moves_joint0_alone_is_carried_too():
    """The travel ends on the root and the height on joint 0, as with a height on the hip."""
    clip = dash([loc(0, (0, 540), (40, 930)), HIP, loc(2, (0, 0), (40, 360))], [])
    hipped = travel.hipped({3: clip, 4: clip}, 0, 1)
    assert hipped[3] is hipped[4]
    after = travel.carry(pack(hipped[3]), rig())
    (travel_info,) = travel.measure(after, rig())
    assert (travel_info.carried, travel_info.drawn) == ((390.0, 360.0), (0.0, 0.0))
    frames = np.array([0.0, 20.0, 40.0])
    moved = after.streams[0][0]
    assert moved is not None
    source = engine_pose(clip, frames)
    source[..., [0, 2]] -= source[:, :1, [0, 2]]
    assert np.allclose(engine_pose(moved, frames), source, atol=0.1)


@pytest.mark.parametrize("base", [[], [loc(2, (0, 0), (40, 9))], [loc(1, (0, 0), (40, 0))]])
def test_hipped_leaves_a_clip_with_no_height_on_joint0(base):
    clip = dash(base, [loc(2, (0, 0), (40, 300))])
    assert travel.hipped({1: clip}, 0, 1)[1] is clip
    held = dash([loc(1, (0, 5), (40, 9))], [HIP])
    assert travel.hipped({1: held}, 0, 1)[1] is held


def test_carry_takes_the_turn_out():
    clip = dash([loc(2, (0, 0), (40, 600)), loc(0, (0, 20), (13, -25), (40, 10))], [HIP], 60.0)
    built_rig = rig()
    after = travel.carry(pack(clip), built_rig)
    (travel_info,) = travel.measure(after, built_rig)
    assert abs(travel_info.turn) <= 2  # the clip no longer turns the body
    (turn,) = travel.turns(after, built_rig).values()
    assert turn.data == turn.keys[-1] == pytest.approx(60 / 360 * travel.TURN, abs=3)
    assert travel_info.carried == pytest.approx(
        (-10.0, 600.0), abs=0.2
    )  # the source's, as YAW turns


def test_carry_takes_a_facing_off_the_start_out_too():
    """A body that starts facing aside starts and ends the carried clip facing YAW."""
    built_rig = rig()
    clip = Clip([Track(), Track([HIP]), Track([rot(1, (0, -120), (40, 10))]), Track()])
    after = travel.carry(pack(clip), built_rig)
    (turn,) = travel.turns(after, built_rig).values()
    assert turn.keys[0] == pytest.approx(-120 / 360 * travel.TURN, abs=3)
    assert turn.total == pytest.approx(130 / 360 * travel.TURN, abs=3)
    first_clip = after.streams[0][0]
    assert first_clip is not None
    facing = travel.body_turn(
        fk.Rig.from_skeleton(built_rig), first_clip, built_rig, np.arange(41.0)
    )
    assert np.abs(facing).max() < math.radians(0.5)


def test_raised_adds_the_lift_to_the_height_joint_0_has_frame_by_frame():
    clip = dash([loc(1, (0, 165), (40, 165))], [HIP])
    lift = [2.0 * frame for frame in range(41)]
    after = travel.raised(pack(clip), rig(), {0: lift})
    first_clip = after.streams[0][0]
    assert first_clip is not None
    frames = np.array([0.0, 10.0, 25.0, 40.0])
    _, positions = fk.Curves(first_clip, fk.Rig.from_skeleton(rig())).pose(frames)
    assert positions[:, 0, 1] == pytest.approx([165, 185, 215, 245], abs=0.1)


def test_raised_gives_a_joint_without_height_one():
    clip = dash([loc(2, (0, 0), (40, 100))], [HIP])
    after = travel.raised(pack(clip), rig(), {0: [0.0, 5.0, 0.0] + [0.0] * 38})
    first_clip = after.streams[0][0]
    assert first_clip is not None
    _, positions = fk.Curves(first_clip, fk.Rig.from_skeleton(rig())).pose(
        np.array([0.0, 1.0, 40.0])
    )
    assert (
        positions[:, 0, 1] == pytest.approx([0.0, 5.0, 0.0], abs=0.1)
        and positions[-1, 0, 2] == 100.0
    )


def test_raised_leaves_the_other_entries_and_what_they_share_alone():
    clip = dash([loc(1, (0, 165), (40, 165))], [HIP])
    other = pack(clip, clip)
    after = travel.raised(other, rig(), {1: [0.0] * 40 + [9.0]})
    assert after.streams[0][0] is clip and after.streams[0][1] is not clip


@pytest.mark.parametrize(("entry", "values", "why"), [(5, 41, "no clip"), (0, 3, "3 lift values")])
def test_raised_refuses_what_it_cannot_place(entry, values, why):
    clip = dash([loc(1, (0, 165), (40, 165))], [HIP])
    with pytest.raises(ValueError, match=why):
        travel.raised(pack(clip), rig(), {entry: [0.0] * values})


def engine_pose(clip: Clip, frames: np.ndarray, skeleton: Skeleton | None = None) -> np.ndarray:
    """World joint positions as the engine draws them: no root translation, the tail tip on."""
    skeleton = skeleton or rig()
    fk_rig = fk.Rig.from_skeleton(skeleton)
    rot_, loc_ = fk.Curves(clip, fk_rig).pose(frames)
    loc_[:, travel.root(skeleton)] = 0.0
    tip = tip_of(skeleton)
    out: np.ndarray = fk.attach(fk_rig.world(rot_, loc_), tip.pairs if tip else ())[..., :3, 3]
    return out


def turned_by(pose: np.ndarray, turn: travel.Turn | None, frames: np.ndarray) -> np.ndarray:
    """`pose` as YAW turned by `turn` draws it."""
    angle = turn.yaw(frames) / travel.TURN * math.tau if turn else np.zeros(len(frames))
    cosine, sine = np.cos(angle)[:, None], np.sin(angle)[:, None]
    x, y, z = pose[..., 0], pose[..., 1], pose[..., 2]
    out: np.ndarray = np.stack([x * cosine + z * sine, y, -x * sine + z * cosine], axis=-1)
    return out


def test_carry_keeps_pose():
    """Source == carried turned by the curve, within 0.2 units at the keys and 1 between."""
    base = [loc(0, (0, 5), (40, 9)), loc(1, (0, 165), (40, 165)), loc(2, (3, 0), (37, 800), ease=4)]
    top = [loc(0, (0, -20), (9, 10), (20, -30), (40, 0)), loc(1, (0, 226), (9, 210), (40, 200))]
    clip = dash(base, top, -75.0)
    built_rig = rig()
    source = travel.carry(pack(clip), built_rig)  # the travel half alone: the turn below
    swapped = fu.Anim([[travel._carried(clip, 0, 1)], []])
    (turn,) = travel.turns(source, built_rig).values()
    for frames, tol in ((travel._grid(40), 0.2), (np.arange(0, 40.25, 0.5), 1.0)):
        want = engine_pose(swapped.streams[0][0], frames)
        got = turned_by(engine_pose(source.streams[0][0], frames), turn, frames)
        assert np.abs(got - want).max() < tol


@pytest.mark.parametrize(("name", "between"), [("zinogre", 10.0), ("brute_tigrex", 0.2)])
def test_port_carries_its_turns_exactly(data, monkeypatch, name, between):
    """Every clip: the source pose == the carried one turned by its curve, within 0.2 units on
    the keys (the engine's cursor at speed 2), `between` off them (a tumble's sudden twist);
    the travel within 0.2 on the keys; a clip that does not turn is left as it was."""
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    donor_info, host_info = (
        p3monster.read(port_manifest.source, data),
        build.host(port_manifest, data),
    )
    rec = p3monster.record_map(donor_info, port_manifest.build)
    built_rig = p3monster.rigged(port_manifest.build, donor_info, host_info, rec)
    with monkeypatch.context() as patch:
        patch.setattr(travel, "carry", lambda anim, _: anim)
        raw = p3monster.animation(
            donor_info,
            host_info,
            built_rig,
            rec,
            donor_info.layout(port_manifest, host_info),
            port_manifest.build.ground_lift,
        )
    skeleton = built_rig.skeleton
    root = travel.root(skeleton)
    part = skeleton.bones[root].stream
    joints = fk.part_joints([bone.stream for bone in skeleton.bones])[part]
    streams = range(2 * part, 2 * part + 2)
    swapped = travel._each(
        raw, streams, lambda clip: travel._carried(clip, joints.index(0), joints.index(root))
    )
    carried = travel.carry(raw, skeleton)
    turns = travel.turns(carried, skeleton)
    frig = fk.Rig.from_skeleton(skeleton)
    for entry in motion.filled(raw):
        swapped_pose, carried_pose = (
            fk.rig_clip(swapped, entry, skeleton),
            fk.rig_clip(carried, entry, skeleton),
        )
        assert swapped_pose is not None and carried_pose is not None
        frame_count = motion.frames(swapped_pose)
        if entry not in turns:
            stream_index, slot = fk.entry_slot(part, entry)
            assert carried.streams[stream_index][slot] == swapped.streams[stream_index][slot]
            continue
        for frames, tol in (
            (travel._grid(frame_count), 0.2),
            (np.arange(0, frame_count + 0.25, 0.5), between),
        ):
            want = engine_pose(swapped_pose, frames, skeleton)
            got = turned_by(engine_pose(carried_pose, frames, skeleton), turns[entry], frames)
            assert np.abs(got - want).max() < tol, (entry, tol)
        grid = travel._grid(frame_count)
        angle = turns[entry].yaw(grid)[1:] / travel.TURN * math.tau
        src = fk.Curves(swapped_pose, frig).pose(grid)[1][:, root][:, [0, 2]]
        step = np.diff(fk.Curves(carried_pose, frig).pose(grid)[1][:, root][:, [0, 2]], axis=0)
        moved = np.cumsum(
            np.stack(
                [
                    step[:, 0] * np.cos(angle) + step[:, 1] * np.sin(angle),
                    -step[:, 0] * np.sin(angle) + step[:, 1] * np.cos(angle),
                ],
                1,
            ),
            0,
        )
        assert np.abs(moved - (src[1:] - src[0])).max() < 0.2, entry


def test_a_twist_through_a_flip_is_interpolated_between_the_frames_that_hold_one():
    facing = np.radians([0.0, 10, 20, 30, 170, -170, 160, 50, 60])  # the middle is noise
    length = np.array([1.0, 1, 1, 0.9, 0.2, 0.1, 0.2, 0.9, 1])  # per child, of (w, y)
    scalar, y = length * np.cos(facing / 2), length * np.sin(facing / 2)
    got = np.degrees(travel._twist(scalar, y, 1))
    assert got == pytest.approx([0, 10, 20, 30, 35, 40, 45, 50, 60], abs=0.01)
    kids = np.degrees(travel._twist(2 * scalar, 2 * y, 2))  # the length is of each child
    assert kids == pytest.approx(got)


def test_a_twist_is_held_beyond_the_first_and_last_frame_that_holds_one():
    facing = np.radians([-120.0, 130, 20, 30, 40, 90, -150])
    length = np.array([0.1, 0.2, 1, 1, 1, 0.3, 0.1])
    scalar, y = length * np.cos(facing / 2), length * np.sin(facing / 2)
    got = np.degrees(travel._twist(scalar, y, 1))
    assert got == pytest.approx([20, 20, 20, 30, 40, 40, 40], abs=0.01)


def test_a_clip_with_no_frame_that_holds_a_twist_keeps_its_raw_one():
    facing = np.radians([-120.0, 130, 100])
    scalar, y = 0.1 * np.cos(facing / 2), 0.1 * np.sin(facing / 2)
    raw = np.unwrap(travel._wrap(2 * np.arctan2(y, scalar)))
    assert travel._twist(scalar, y, 1) == pytest.approx(raw)


def test_a_body_rolled_up_all_clip_faces_where_its_sides_do():
    facing = np.radians([10.0, 12, 8, 175, 190])
    level = np.stack([np.cos(facing), 0.1 * np.ones(5), -np.sin(facing)], axis=-1)
    twist = np.radians([-20.0, 90, -170, 60, 0])
    rolled = np.degrees(travel._rolled(level, twist))
    assert rolled == pytest.approx([10, 12, 8, 175, 190], abs=0.5)
    turned = np.degrees(travel._rolled(-level, twist))  # on its back: the sides swapped
    assert turned == pytest.approx(rolled)
    tipped = level.copy()
    tipped[2] = (0.3, 0.9, 0.3)
    assert travel._rolled(tipped, twist) is twist


def test_a_rolling_body_turns_by_its_sides():
    """Three quarters of a turn about x, all of it past vertical: no turn about y in it."""
    roll = [rot(0, (0, 100.0), (4, 170.0), (8, 260.0))]
    clip = dash([], [], 0.0)
    clip = Clip([clip.tracks[0], clip.tracks[1], Track(roll), *clip.tracks[3:]], None)
    got = travel.body_turn(fk.Rig.from_skeleton(rig()), clip, rig(), np.arange(9.0))
    assert np.abs(got).max() < 0.02


def test_the_zinogres_somersault_keeps_its_facing_through_the_flip(data):
    """Clip 225 rolls upside down for good from frame 32: its body's twist reads -69 degrees,
    then +171, which landed the monster facing backwards. Now it turns 16 degrees a key at most
    and ends within 30 of where it began."""
    port_manifest = manifest.load(PORTS / "zinogre.toml")
    donor_info, host_info = (
        p3monster.read(port_manifest.source, data),
        build.host(port_manifest, data),
    )
    rec = p3monster.record_map(donor_info, port_manifest.build)
    built_rig = p3monster.rigged(port_manifest.build, donor_info, host_info, rec)
    placed = donor_info.layout(port_manifest, host_info)
    anim = p3monster.animation(
        donor_info, host_info, built_rig, rec, placed, port_manifest.build.ground_lift
    )
    roll = next(
        port_clip
        for port_clip in port_manifest.clips.values()
        if port_clip.source == 225 and port_clip.lift is None
    )
    entry = placed.entry(roll)
    assert entry is not None
    keys = np.array(travel.turns(anim, built_rig.skeleton)[entry].keys) / travel.TURN * 360
    assert np.abs(np.diff(keys)).max() < 16.0
    assert keys.max() - keys.min() < 60.0 and abs(keys[-1] - keys[0]) < 30.0


def test_carry_is_idempotent():
    anim = pack(dash([loc(2, (0, 0), (40, 1000))], [HIP, loc(0, (0, -30), (40, 5))], 45.0))
    once = travel.carry(anim, rig())
    assert travel.carry(once, rig()).to_bytes() == once.to_bytes()


def test_carry_keeps_a_rooted_still_clip():
    clip = dash([], [loc(2, (0, 0), (40, 1000))])  # a native's: travel on the root, no turn
    assert travel.carry(pack(clip), rig()).streams[0][0] is clip


def test_carry_refuses_turning_joint0():
    turning = Track([rot(1, (0, 0), (100, 1))])
    with pytest.raises(ValueError, match="rotates"):
        travel.carry(pack(Clip([turning, Track([HIP]), Track(), Track()])), rig())


def test_carry_keeps_shared_clips_shared():
    clip = dash([loc(2, (0, 0), (40, 100))], [HIP], 30.0)
    after = travel.carry(pack(clip, clip), rig())
    assert after.streams[0][0] is after.streams[0][1]


def test_a_turn_that_never_turns_is_none():
    still = travel.carry(pack(dash([], [HIP], 0.0)), rig())
    assert travel.turns(still, rig()) == {}


def test_authored_turn():
    built_rig = rig()
    still = travel.carry(pack(dash([], [loc(2, (0, 0), (40, 300))])), built_rig)
    assert travel.turns(still, built_rig) == {}
    (eased,) = travel.turns(still, built_rig, {0: -90.0}).values()
    quarter = travel.TURN // 4
    assert (eased.data, eased.keys[0], eased.keys[-1], eased.keys[10]) == (
        0,
        0,
        -quarter,
        -quarter // 2,
    )
    turned = travel.carry(pack(dash([], [HIP], 40.0)), built_rig)
    (more,) = travel.turns(turned, built_rig, {0: 90.0}).values()
    assert more.data == pytest.approx(40 / 360 * travel.TURN, abs=3) and more.keys[-1] == quarter
    assert eased.yaw(travel._grid(40)).tolist() == list(eased.keys)
    assert eased.lua()[:8] == f"0000{eased.keys[1] & 0xFFFF:04x}" and len(eased.lua()) == 4 * 21


def test_cli(tmp_path, capsys):
    path = pac(tmp_path, pack(dash([loc(2, (0, 0), (40, 1000))], [HIP])))
    assert main(["travel", str(path), "--scale", "0.5"]) == 0
    out = capsys.readouterr().out
    assert "    0" in out and "500" in out and "joint 0" in out
    assert main(["travel", str(path), "--carry"]) == 0
    assert "joint 0" not in capsys.readouterr().out


def test_against_a_game_trace(tmp_path, capsys):
    anim = pack(dash([], [loc(2, (0, 0), (40, 1000))]))
    path = pac(tmp_path, anim)
    root_z = travel.path(anim, rig(), 0, [frame - 2 for frame in range(2, 22, 2)])[:, 1]
    frames = [
        monster_frames.Frame(index / 30, 1, 4, 0.0, 0.0, 0.5 * z, 0, 0, 0, frame, 2.0, 0, 0.5)
        for index, (frame, z) in enumerate(zip(range(2, 22, 2), root_z, strict=True))
    ]
    csv = tmp_path / "game.csv"
    monster_frames.write_frames(frames, csv)
    assert main(["travel", str(path), "--against", str(csv)]) == 0
    assert " 1.000 " in capsys.readouterr().out


TRAVEL_HEAD = [
    "entry clip                               frames loop      x      z   dist drawn x drawn z"
    "  body  data given   yaw     s"
]
LOST = (
    "1 entries keep travel on joint 0, which the engine draws and drops: "
    "rebuild with the travel carried (--carry previews it)"
)


def travel_output(tmp_path, capsys, *args: str) -> list[str]:
    anim = pack(
        dash([loc(2, (0, 0), (40, 1000))], [HIP]),
        dash([loc(2, (0, 0), (40, 10))], [HIP]),
        dash([], [HIP], turn=90.0),
    )
    assert main(["travel", str(pac(tmp_path, anim)), *args]) == 0
    return capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("args", "rows"),
    [
        (
            ["--scale", "0.5"],
            [
                "    0                                        40 no        0      0      0"
                "       0     500     0     0     -     0  0.67",
                "    2                                        40 no        0      0      0"
                "       0       0    90     0     -     0  0.67",
                LOST,
            ],
        ),
        (
            ["--all"],
            [
                "    0                                        40 no        0      0      0"
                "       0    1000     0     0     -     0  0.67",
                "    1                                        40 no        0      0      0"
                "       0      10     0     0     -     0  0.67",
                "    2                                        40 no        0      0      0"
                "       0       0    90     0     -     0  0.67",
                LOST,
            ],
        ),
        (
            ["--carry"],
            [
                "    0                                        40 no        0   1000   1000"
                "       0       0     0     0     -     0  0.67",
                "    2                                        40 no        0      0      0"
                "       0       0     0    90     -    90  0.67",
            ],
        ),
        (
            ["1", "--speed", "2"],
            [
                "    1                                        40 no        0      0      0"
                "       0      10     0     0     -     0  0.67",
            ],
        ),
    ],
)
def test_moving_entries_table(tmp_path, capsys, args, rows):
    lines = travel_output(tmp_path, capsys, *args)
    scale = args[1] if args[:1] == ["--scale"] else "1"
    assert lines[0] == (
        f"root joint 1; units x{scale}, z forward; seconds at 2; degrees: the body's turn left in "
        "the clip, the turn carried out of it, the manifest's, what YAW turns"
    )
    assert lines[1:2] == TRAVEL_HEAD and lines[2:] == rows


def test_unknown_clip_refused(tmp_path, capsys):
    anim = pack(dash([], [HIP]))
    assert main(["travel", str(pac(tmp_path, anim)), "walk"]) == 1
    assert capsys.readouterr().err == "mhfu-port travel: no clip named walk\n"


def test_trace_legs_to_wall(tmp_path, capsys):
    anim = pack(dash([], [loc(2, (0, 0), (40, 1000))]), dash([], [HIP]))
    root_z = travel.path(anim, rig(), 0, [clip - 2 for clip in range(2, 22, 2)])[:, 1]

    def frame(index, entry, clip, z=0.0, walls=0, stuck=0):
        return monster_frames.Frame(
            index / 30, 1, 4, 0.0, 0.0, z, 0, walls, stuck, clip, 2.0, entry, 0.5
        )

    frames = [frame(0, 0, 2.0)]  # one frame is no leg
    frames += [frame(1, 9, 2.0), frame(2, 9, 4.0)]  # an entry the port does not fill
    frames += [frame(3 + step, 1, 2.0 + 2 * step) for step in range(3)]  # standing
    frames += [
        frame(6 + step, 0, clip, 0.5 * z, walls=0x10 * (step == 7), stuck=int(step == 7))
        for step, (clip, z) in enumerate(zip(range(2, 22, 2), root_z, strict=True))
    ]
    frames += [frame(30, 0, 2.0), frame(31, 0, 4.0, walls=0x8)]  # a wall at once
    csv = tmp_path / "game.csv"
    monster_frames.write_frames(frames, csv)
    assert main(["travel", str(pac(tmp_path, anim)), "--against", str(csv)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "entry clip                                 from     to   game expect ratio  wall",
        "    1                                       2.0    6.0      0      0     -  -",
        "    0                                       2.0   14.0    108    108 1.000  "
        "0x00000010 class 2 at 16",
    ]


def moved_row(distance=0.0, drawn=(0.0, 0.0), turn=0.0):
    return SimpleNamespace(distance=distance, drawn=drawn, turn=turn)


@pytest.mark.parametrize(
    ("row", "total", "moves"),
    [
        (moved_row(), None, False),
        (moved_row(distance=49.9), None, False),
        (moved_row(distance=50.0), None, True),
        (moved_row(drawn=(-50.0, 0.0)), None, True),
        (moved_row(drawn=(0.0, 50.0)), None, True),
        (moved_row(drawn=(49.0, 49.0)), None, False),
        (moved_row(turn=travel.TURN * 19.9 / 360), None, False),
        (moved_row(turn=-travel.TURN * 20.0 / 360), None, True),
        (moved_row(), SimpleNamespace(total=travel.TURN * 19.9 / 360), False),
        (moved_row(), SimpleNamespace(total=-travel.TURN * 20.0 / 360), True),
    ],
)
def test_entry_moves(row, total, moves):
    assert travel_cli._moves(row, total) is moves
