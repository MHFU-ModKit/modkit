# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The clips of a recorded fight, start by start, and the measures made of them."""

import math
from typing import Any

import pytest
from mhfu import steering
from mhfu_live import hits
from mhfu_live.hits import Place
from mhfu_port import manifest
from mhfu_port.continuity import Poses
from mhfu_port.layout import Layout
from mhfu_port.manifest import AttackWindow, Clip, Move
from mhfu_port.testing import manifest_head, skeleton
from mhfu_studio.rating import flow
from mhfu_studio.rating.flow import ClipPlay, OwnPlay, Spawn
from mhp_formats import anim

IDLE, BITE, LEAP = 0x1000, 0x2000, 0x3000
ENTRIES = {IDLE: 51, BITE: 6, LEAP: 0}
THERE = Place(0.0, 0.0, 0, 9.0, 0.0)


def event(kind: str, seconds: float, node: int, frame: float, *, blend=0, start=0, **more: Any):
    clip = [node, frame, 90.0, start, blend]
    where = {"dist": 9.0, "at": [*THERE]}
    return {"k": kind, "t": seconds, "pair": [0, 2], "entry": 1, "clip": clip, **where, **more}


def play(entry: int | None, left: float, *spawns: Spawn, start=0.0, seconds=1.0, end=90.0):
    return ClipPlay(entry, start, end, 0, 0.0, seconds, left, list(spawns))


def test_a_clip_runs_from_its_start_to_the_next_one():
    plays = flow.clip_plays(
        [
            event(hits.CLIP, 1.0, 0, 0.0),
            event(hits.STATE, 1.1, IDLE, 2.0, blend=3),
            event(hits.CLIP, 2.0, IDLE, 40.0, blend=3),
            event(hits.SPAWN, 2.5, BITE, 21.0, start=8, id=7),
            event(hits.CLIP, 3.0, BITE, 88.0, start=8),
            event(hits.HP, 3.1, LEAP, 1.0),
        ],
        ENTRIES,
    )
    assert plays == [
        ClipPlay(51, 0.0, 90.0, 3, 1.0, 2.0, 40.0, [], THERE, THERE),
        ClipPlay(6, 8.0, 90.0, 0, 2.0, 3.0, 88.0, [Spawn(7, 21.0)], THERE, THERE),
    ]


def test_two_starts_in_one_frame_are_one_clip():
    lines = [
        event(hits.CLIP, 1.0, 0, 0.0),
        event(hits.CLIP, 1.0001, IDLE, 0.0),
        event(hits.STATE, 1.2, BITE, 6.0),
        event(hits.CLIP, 2.0, BITE, 60.0),
    ]
    assert [item.entry for item in flow.clip_plays(lines, ENTRIES)] == [6]


def test_a_hub_clip_that_stands_one_frame_is_passed_through():
    lines = [
        event(hits.CLIP, 1.0, 0, 0.0),
        event(hits.CLIP, 2.0, BITE, 60.0),
        event(hits.CLIP, 2.034, IDLE, 0.0),
        event(hits.CLIP, 3.0, LEAP, 60.0),
    ]
    assert [item.entry for item in flow.clip_plays(lines, ENTRIES)] == [6, 0]


def test_a_clip_of_another_pack_has_no_entry():
    lines = [event(hits.CLIP, 1.0, 0, 0.0), event(hits.CLIP, 2.0, 0x9000, 5.0)]
    assert [item.entry for item in flow.clip_plays(lines, ENTRIES)] == [None]


def limb(degrees: int) -> anim.Clip:
    key = anim.Keyframe(anim.quantize("rot", math.radians(degrees)), 0)
    return anim.Clip([anim.Track(), anim.Track(), anim.Track([anim.Channel(0x008, [key])])])


def test_a_jump_is_spread_over_the_blend():
    poses = Poses({51: limb(0), 6: limb(40)}, skeleton())
    blended = ClipPlay(6, 0.0, 90.0, 3, 1.0, 2.0, 90.0)
    (into, back) = flow.joins([play(51, 90.0), blended, play(51, 90.0)], poses)
    assert into.degrees == pytest.approx(40.0, abs=0.2) and into.rate == pytest.approx(10, abs=0.1)
    assert back.rate == back.degrees, "a cut takes the whole jump at once"
    assert flow.joins([play(51, 90.0), play(None, 9.0), play(6, 9.0)], poses) == []


def test_the_worst_joins_are_the_ones_that_add_up():
    monster = flow.Monster(b"", Poses({51: limb(0), 6: limb(40), 0: limb(50)}, skeleton()))
    plays = [play(51, 90.0), play(6, 90.0), play(51, 90.0), play(0, 90.0), play(6, 90.0)]
    found = flow.worst_joins([flow.Fight(plays, monster, 100.0)] * 2, count=1)
    assert found == ["51 -> 0 (2 x 50 deg over 0 frames)"]


def test_a_step_inside_a_donor_move_is_no_jump():
    poses = Poses({51: limb(0), 6: limb(40)}, skeleton())
    plays = [play(51, 90.0), play(6, 90.0), play(51, 90.0)]
    bare, chained = (
        flow.Monster(b"", poses, chained=pairs) for pairs in (frozenset(), frozenset({(51, 6)}))
    )
    cut = flow.join_jump(flow.Fight(plays, bare, 9.0))
    assert flow.join_jump(flow.Fight(plays, chained, 9.0)) == pytest.approx(cut)
    assert flow.join_jump(flow.Fight(plays[:2], chained, 9.0)) is None
    assert flow.worst_joins([flow.Fight(plays[:2], chained, 9.0)]) == []


BITES = OwnPlay("bite", 0.0, 60.0, (Spawn(7, 20.0),))
OWN = {6: [BITES]}


def fight(plays: list[ClipPlay], own=OWN) -> flow.Fight:
    return flow.Fight(plays, flow.Monster(b"", Poses({}, skeleton()), own), 100.0)


def test_own_plays_come_from_the_manifest():
    moves = {
        "bite": Move(clip="bite", attacks=[AttackWindow(7, 20, 30)], stop=60),
        "run": Move(clip="run", length=40, start=4),
        "host": Move(1, 2, clip="run"),
    }
    clips = {"bite": Clip(source=106), "run": Clip(source=100)}
    port_manifest = manifest.loads(manifest_head())
    port_manifest.clips, port_manifest.moves = clips, moves
    found = flow.own_plays(port_manifest, Layout({6: 106, 0: 100}))
    assert found == {6: [BITES], 0: [OwnPlay("run", 4.0, 4.0, ())]}


@pytest.mark.parametrize(
    ("stop", "near", "leaves"),
    [(0, None, 80.0), (95, None, 95.0), (0, steering.Near((40, 60), 1000), 40.0)],
)
def test_an_own_move_leaves_at_its_first_way_out(stop, near, leaves):
    port_manifest = manifest.loads(manifest_head())
    port_manifest.clips = {"bite": Clip(source=106)}
    port_manifest.moves = {"bite": Move(clip="bite", stop=stop, near=near)}
    ((bite,),) = flow.own_plays(port_manifest, Layout({6: 106}, frames={6: 80})).values()
    assert bite.stop == leaves


def test_the_chains_are_the_steps_a_move_hands_over_to():
    port_manifest = manifest.loads(manifest_head())
    port_manifest.clips = {"bite": Clip(source=106), "run": Clip(source=100)}
    port_manifest.moves = {"run": Move(clip="run", after="bite"), "bite": Move(clip="bite")}
    assert flow.chains(port_manifest, Layout({6: 106, 0: 100})) == {(0, 6)}
    port_manifest.moves |= {
        "run": Move(clip="run", after="side"),
        "side": Move(pick=[(0, 127, "bite"), (128, 255, "run")]),
    }
    assert flow.chains(port_manifest, Layout({6: 106, 0: 100})) == {(0, 6), (0, 0)}


@pytest.mark.parametrize("left, value", [(60.0, 0.0), (57.0, 0.0), (40.0, 100.0)])
def test_a_clip_is_cut_short_before_the_frame_its_move_leaves_it(left, value):
    assert flow.cut_short(fight([play(6, left), play(51, 3.0)])) == value


def test_nothing_is_cut_short_without_own_moves():
    assert flow.cut_short(fight([play(6, 3.0)], {})) is None


@pytest.mark.parametrize(
    "spawns, left, value",
    [
        ([Spawn(7, 22.0)], 60.0, 100.0),
        ([Spawn(7, 31.0)], 60.0, 0.0),
        ([Spawn(8, 20.0)], 60.0, 0.0),
        ([], 60.0, 0.0),
        ([], 12.0, None),
        ([Spawn(7, 20.0), Spawn(5, 50.0)], 60.0, 50.0),
    ],
    ids=["on-time", "late", "another-record", "missing", "left-before-it", "one-too-many"],
)
def test_an_attack_is_on_time_at_the_frame_of_its_move(spawns, left, value):
    assert flow.hit_window(fight([play(6, left, *spawns)])) == value


def test_a_silent_attack_is_the_time_in_an_attack_clip_that_built_nothing():
    plays = [
        play(6, 60.0, seconds=2.0),
        play(6, 60.0, Spawn(7, 20.0), seconds=2.0),
        play(6, 10.0, seconds=2.0),
        play(51, 60.0, seconds=2.0),
    ]
    assert flow.silent_attack(fight(plays)) == 2.0
    may_be_quiet = {6: [BITES, OwnPlay("feint", 0.0, None, ())]}
    assert flow.silent_attack(fight(plays, may_be_quiet)) == 0.0
    assert flow.silent_attack(fight(plays, {})) is None
