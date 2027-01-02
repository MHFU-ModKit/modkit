# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
import dataclasses
import math
import struct
from collections.abc import Sequence
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from mhfu import addresses, checkout, steering
from mhfu.hitzone import HitVolume
from mhfu.memory import Image
from mhfu_port import hit_tables, manifest, moves, p3files, p3hits, p3motion, sequence
from mhfu_port.behaviour import Block, MoveNode
from mhfu_port.brain import own, records
from mhfu_port.donors import Prepared
from mhfu_port.effects import Effects
from mhfu_port.manifest import (
    AttackWindow,
    Blow,
    Effect,
    EffectMesh,
    Projectile,
    ProjectileKind,
    Shot,
    Splash,
    Steer,
    Strike,
    Swing,
    Trail,
)
from mhfu_port.mesh import Part
from mhfu_port.p3hits import Hit, Length, Note, Plan, Step, Turn
from mhfu_port.p3projectiles import Flight
from mhfu_port.testing import brain_text, effect_package, manifest_head, table_text

PORTS = checkout.ports()
Pair = tuple[int, int]
TEXT = (
    manifest_head(model=5248, schema=2)
    + table_text("clips.charge", source=61)
    + brain_text(23, "base_12", {"7,13": "own"})
)
LENGTHS = {
    61: Length(382.0),
    59: Length(144.0, True),
    60: Length(252.0),
    62: Length(100.0),
    63: Length(100.0),
}
HOSTS = {21: 7, 28: 8, 19: 15, 20: 7}


def sphere(offset: float, radius: float) -> own.Prim:
    return (offset, 0.0, 0.0), (offset, 0.0, 0.0), radius


def test_overlap():
    ball = (sphere(0, 100),)
    assert own.overlap(ball, ball) == pytest.approx(1.0)
    assert own.overlap(ball, (sphere(500, 100),)) == 0.0
    assert own.overlap(ball, (sphere(0, 200),)) == pytest.approx(0.125, abs=0.01)
    assert own.overlap((), ball) == 0.0


class Fake:
    """A walk that plans what it is given, and a matcher with fixed answers."""

    def __init__(
        self,
        plan: Plan | Sequence[Plan],
        hosts=HOSTS,
        active=10,
        arms: dict[Pair, tuple[p3hits.Arm, ...]] | None = None,
        hand: Sequence[int] = (),
        parts: dict[Pair, list[tuple[int, int, int]]] | None = None,
    ) -> None:
        plans = [plan] if isinstance(plan, Plan) else list(plan)
        self.armed, self.parts = arms or {}, parts or {}
        self.lengths, self.step = LENGTHS, p3hits.STEP_FRAMES
        self.plans = {plan.pair: plan for plan in plans}
        self.moveset = SimpleNamespace(pairs={pair: pair for pair in self.plans})
        self.hosts, self.active = hosts, active
        self.hits = SimpleNamespace(records=[])
        self.table = None  # no record can go behind it
        self.rig = SimpleNamespace(joint_of={})
        self.effects, self.package = None, b""
        self.bind = np.zeros((0, 3))
        self.handed = tuple(hand)

    def plan(self, pair: Pair, bearing: int | None = None, carried: int = 0) -> Plan:
        return dataclasses.replace(self.plans[pair], carried=carried)

    def hand(self, plan: Plan) -> tuple[int, ...]:
        return self.handed if plan.carries else ()

    def dispatched(self, pair: Pair) -> Pair:
        """The donor's own pair for one of its hand-overs, 200 and up."""
        return (pair[0], pair[1] % 200)

    def arms(self, pair: Pair, base: Plan) -> tuple[p3hits.Arm, ...]:
        return self.armed.get(pair) or (p3hits.Arm(((0, 255),), base),)

    def parting(self, pair: Pair, arms: object) -> list[tuple[int, int, int]] | None:
        return self.parts.get(pair)

    def match(self, record: int) -> own.Match:
        host = self.hosts.get(record)
        return own.Match(record, host, 1.0 if host is not None else 0.1, False, 4)

    def attack(self, host: int) -> object:
        return SimpleNamespace(active=self.active, power=50)


def derive(plan: Plan, spare: Sequence[int] = (), **kwargs):
    port_manifest = manifest.loads(TEXT)
    found: list = []
    fake = Fake(plan, **kwargs)
    derivation = own.Derivation(
        port_manifest, fake, lambda: fake, found.append, spare=lambda: list(spare)
    )  # type: ignore[arg-type]
    derivation.run(own.Entry(plan.pair))
    derivation.finish()
    return port_manifest, found


def step(clip: int, hits=(), turns=(), ended="clip", ticks=10, start=0.0, stop=None) -> Step:
    reached = start + ticks * p3hits.STEP_FRAMES
    return Step(clip, 4, start, ended, ticks, tuple(hits), tuple(turns), stop, reached=reached)


def plan(*steps: Step, **kwargs) -> Plan:
    return Plan((7, 13), steps, ((0, 0),), True, **kwargs)


def codes(found) -> list[str]:
    return [finding.code for finding in found]


def test_a_step_is_a_move():
    hits = [Hit(1, 21, 16, 135.0, 165.0), Hit(0, 28, 8, 138.4, 148.0)]
    own_plan = plan(step(61, hits, [Turn(546, (10.0, 40.0))], ticks=191))
    port_manifest, found = derive(own_plan)
    move = port_manifest.moves["p3_7_13"]
    assert move.own and move.clip == "charge" and move.length is None and move.after is None
    assert move.attacks == [
        AttackWindow(7, 135, 165, label="donor 21"),
        AttackWindow(8, 138, 148, label="donor 28"),
    ]
    assert move.steer == Steer(turn="hunter", rate=546, walls=False, window=(10, 40))
    assert "p3_61" not in port_manifest.clips and codes(found) == ["P3_OWN_ACTIVE", "P3_OWN_GROUP"]
    manifest.check(port_manifest)


@pytest.mark.parametrize(("rate", "said"), [(None, "not known"), (0x10000, "out of range")])
def test_a_turn_rate_the_walk_lacks_is_the_hosts_and_said(rate, said):
    port_manifest, found = derive(plan(step(61, turns=[Turn(rate, (10.0, 40.0))])))
    assert port_manifest.moves["p3_7_13"].steer.rate is None
    (finding,) = [finding for finding in found if finding.code == "P3_OWN_MOTION"]
    assert finding.level == "info" and said in finding.message and "the host's" in finding.message


def test_a_chain_hands_on_and_a_loop_is_cut():
    carried = Hit(0, 19, 3, 0.0, 14.0, carried=True)
    own_plan = plan(
        step(59, [Hit(0, 19, 3, 85.0, None)], ticks=72),
        step(60, [carried, Hit(1, 20, 16, 94.0, 124.0)], ticks=126),
    )
    port_manifest, found = derive(own_plan)
    first, second = port_manifest.moves["p3_7_13"], port_manifest.moves["p3_7_13_2"]
    assert (first.clip, first.length, first.after) == ("p3_59", 72, "p3_7_13_2")
    assert first.attacks == [AttackWindow(15, 85, 145, label="donor 19")]  # past 144: loops on
    assert (second.clip, second.length, second.after) == ("p3_60", None, None)
    assert [(attack.id, attack.frame, attack.end) for attack in second.attacks] == [
        (15, 0, 14),
        (7, 94, 124),
    ]
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_13_2"]
    assert "P3_OWN_SPLIT" in codes(found)
    assert set(port_manifest.clips) == {"charge", "p3_59", "p3_60"}


def spans(port_manifest: manifest.Manifest, name: str = "p3_7_13") -> tuple[int, int, int | None]:
    move = port_manifest.moves[name]
    return move.start, move.stop, move.length


def test_the_frame_a_test_ended_a_step_at_is_its_stop():
    hits = [Hit(1, 21, 16, 56.0, 200.0), Hit(0, 28, 8, 10.0, 20.0)]
    port_manifest, _ = derive(plan(step(61, hits, ended="cursor", ticks=31, start=24.0, stop=86.0)))
    assert spans(port_manifest) == (24, 86, None)
    # clamped to [start, stop]; the one over before the start is dropped
    assert [
        (attack.id, attack.frame, attack.end) for attack in port_manifest.moves["p3_7_13"].attacks
    ] == [(7, 56, 86)]
    manifest.check(port_manifest)


def test_a_loop_stops_where_the_donor_left_it():
    own_plan = plan(step(59, [Hit(0, 19, 3, 68.0, None)], ended="cursor", ticks=57, stop=114.0))
    port_manifest, _ = derive(own_plan)
    assert (
        spans(port_manifest) == (0, 114, None)
        and port_manifest.moves["p3_7_13"].attacks[0].end == 114
    )


@pytest.mark.parametrize("charge", [True, False])
def test_a_charge_ups_repeats_are_counted_where_the_port_charges(monkeypatch, charge):
    monkeypatch.setattr(own.p3charge, "walk_of", lambda *_: "counting")
    monkeypatch.setattr(own.Walk, "from_monster", lambda *_: "plain")
    own._walk.cache_clear()
    port_manifest = SimpleNamespace(
        brain=SimpleNamespace(donor=40, slot=0, charge=charge), source=manifest.Source(1)
    )
    assert own.donor_walk(port_manifest, Mock()) == ("counting" if charge else "plain")
    own._walk.cache_clear()


def test_a_start_is_carried_and_the_clip_plays_on_to_its_end():
    port_manifest, found = derive(plan(step(61, ended="clip", ticks=100, start=18.0)))
    assert spans(port_manifest) == (18, 0, None) and "P3_OWN_START" not in codes(found)


@pytest.mark.parametrize(
    ("ended", "stop"), [("cursor", None), ("pair", None), ("cursor", 500.0), ("cursor", 24.0)]
)
def test_a_step_with_no_frame_to_stop_on_stops_where_the_walks_cursor_was(ended, stop):
    """No frame, or one outside the clip or not after the start: 55 AI frames from 24."""
    port_manifest, _ = derive(plan(step(61, ended=ended, ticks=55, start=24.0, stop=stop)))
    assert spans(port_manifest) == (24, 134, None)


def test_a_cursor_past_the_clip_stops_at_its_end():
    port_manifest, _ = derive(plan(step(62, ended="pair", ticks=80, start=24.0)))
    assert spans(port_manifest) == (24, 100, None)


def test_a_loop_is_cut_by_length_not_by_a_cursor_it_wraps():
    port_manifest, _ = derive(plan(step(59, ended="pair", ticks=55, start=24.0)))
    assert spans(port_manifest) == (24, 0, 55)


def test_an_attack_with_no_host_record_is_left_out():
    own_plan = plan(step(61, [Hit(0, 26, 3, 85.0, 95.0), Hit(1, 21, 0, 85.0, 90.0)]))
    port_manifest, found = derive(own_plan)
    assert [attack.id for attack in port_manifest.moves["p3_7_13"].attacks] == [7]
    (finding,) = [finding for finding in found if finding.code == "P3_OWN_ATTACK"]
    assert finding.level == "warning" and "26" in finding.message and finding.where == "p3_7_13"
    assert "none of its own (the host has no attack table)" in finding.message


def test_the_move_player_holds_four_attacks():
    hits = [Hit(index % 2, 21, 0, 10.0 * index, 10.0 * index + 5) for index in range(6)]
    port_manifest, found = derive(plan(step(61, hits)))
    assert len(port_manifest.moves["p3_7_13"].attacks) == 4 and "P3_OWN_ATTACK" in codes(found)


def moving(start: float = 0.0, ticks: int = 22, clip: int = 61, **motion) -> Step:
    return dataclasses.replace(step(clip, ended="cursor", ticks=ticks, start=start), **motion)


JUMP = tuple(float(frame) for frame in range(45))


def test_a_jump_plays_a_lifted_copy_of_its_clip_in_a_free_entry():
    hits = [Hit(0, 21, 0, 10.0, 30.0)]
    port_manifest, found = derive(
        plan(dataclasses.replace(moving(lift=JUMP), hits=tuple(hits))), spare=[90, 91]
    )
    move = port_manifest.moves["p3_7_13"]
    assert (move.clip, move.start, move.stop, move.length) == ("p3_61_air", 0, 44, None)
    assert port_manifest.clips["p3_61_air"] == manifest.Clip(
        slot=90, source=61, start=0, frames=44, lift=list(JUMP)
    )
    assert port_manifest.clips["charge"].lift is None, "the whole clip stays as it was"
    assert [(attack.id, attack.frame, attack.end) for attack in move.attacks] == [(7, 10, 30)]
    (finding,) = [finding for finding in found if finding.code == "P3_OWN_AIR"]
    assert finding.level == "info" and "+44" in finding.message and "entry 90" in finding.message
    manifest.check(port_manifest)


def test_a_jump_stops_at_its_last_frame_at_rest_or_above_so_the_landing_takes_the_fall():
    sunk = (*JUMP[:40], -5.0, -9.0, -9.0, -9.0, -9.0)
    port_manifest, _ = derive(plan(moving(lift=sunk)), spare=[90])
    move = port_manifest.moves["p3_7_13"]
    assert (move.clip, move.start, move.stop, move.length) == ("p3_61_air", 0, 39, None)
    cut = moving(start=100.0, lift=sunk)
    port_manifest, _ = derive(plan(cut), spare=[90])
    assert (port_manifest.moves["p3_7_13"].start, port_manifest.moves["p3_7_13"].stop) == (
        0,
        39,
    )  # counted from the copy
    manifest.check(port_manifest)


def test_a_jump_ends_by_no_wall_and_a_run_does():
    port_manifest, _ = derive(plan(moving(clip=59, lift=JUMP)), spare=[90])
    move = port_manifest.moves["p3_7_13"]
    assert (move.clip, move.steer.walls, move.length) == ("p3_59_air", False, None)
    port_manifest, _ = derive(plan(moving(clip=59, ticks=40)))
    assert (port_manifest.moves["p3_7_13"].steer.walls, port_manifest.moves["p3_7_13"].length) == (
        True,
        40,
    )


def test_a_jump_goes_on_round_its_clips_loop():
    port_manifest, _ = derive(plan(moving(clip=59, start=120.0, lift=JUMP)), spare=[90])
    move = port_manifest.moves["p3_7_13"]
    assert (move.clip, move.start, move.stop, move.length) == ("p3_59_air", 0, 44, None)
    air = port_manifest.clips["p3_59_air"]
    assert (air.start, air.frames) == (120, 44)


def test_a_copy_counts_its_frames_from_where_the_step_starts():
    hits = (Hit(0, 21, 0, 110.0, 130.0),)
    got = moving(
        start=100.0,
        lift=JUMP,
        hits=hits,
        lunge=steering.LungePath((104.0, 132.0), 400.0, 1800.0, -700.0, 1800.0, at=106.0),
        spreads=(p3motion.Spread(-0x4000, (110.0, 120.0)),),
        stop=None,
    )
    port_manifest, _ = derive(plan(got), spare=[90])
    move = port_manifest.moves["p3_7_13"]
    assert (port_manifest.clips["p3_61_air"].start, move.start) == (100, 0)
    assert [(attack.frame, attack.end) for attack in move.attacks] == [(10, 30)]
    assert move.lunge == steering.Lunge((4, 32), 400.0, 1800.0, -700.0, 1800.0, at=6)
    assert move.steer == Steer(turn="fixed", angle=-90.0, walls=False, window=(10, 20))
    manifest.check(port_manifest)


def test_steps_with_the_same_height_share_one_copy():
    own_plan = plan(moving(lift=JUMP))
    other = dataclasses.replace(own_plan, pair=(7, 14))
    port_manifest = manifest.loads(TEXT)
    fake = Fake([own_plan, other])
    found: list = []
    derivation = own.Derivation(
        port_manifest, fake, lambda: fake, found.append, spare=lambda: [90, 91, 92]
    )  # type: ignore[arg-type]
    derivation.run(own.Entry((7, 13)))
    derivation.run(own.Entry((7, 14)))
    assert [name for name, clip in port_manifest.clips.items() if clip.lift is not None] == [
        "p3_61_air"
    ]
    assert port_manifest.moves["p3_7_13"].clip == port_manifest.moves["p3_7_14"].clip == "p3_61_air"


def test_a_jump_with_no_free_entry_is_an_error_and_plays_the_clip_plain():
    port_manifest, found = derive(plan(moving(lift=JUMP)), spare=[])
    assert port_manifest.moves["p3_7_13"].clip == "charge" and not any(
        clip.lift for clip in port_manifest.clips.values()
    )
    (finding,) = [finding for finding in found if finding.code == "P3_OWN_AIR"]
    assert finding.level == "error" and "no free executor entry" in finding.message


def long_step(rise: float = 10.0) -> Step:
    """191 AI frames that go straight and turn, `rise` a frame past what one move holds."""
    ways = [(0.0, min(tick, 131) * 10.0 + max(tick - 131, 0) * rise) for tick in range(192)]
    turning = tuple(0x100 * min(tick, 131) for tick in range(192))
    hits = (Hit(0, 21, 0, 100.0, 130.0), Hit(0, 21, 0, 250.0, 280.0))
    return moving(ticks=191, travel=tuple(ways), code=turning, hits=hits)


def test_a_step_longer_than_a_move_holds_is_two():
    whole = long_step()
    port_manifest, _ = derive(plan(whole))
    first, rest = port_manifest.moves["p3_7_13"], port_manifest.moves["p3_7_13_2"]
    assert (first.after, first.stop, rest.start, rest.blend) == ("p3_7_13_2", 250, 250, 0)
    assert [[attack.frame for attack in move.attacks] for move in (first, rest)] == [[100], [250]]
    assert first.travel and rest.travel and first.code_turn and rest.code_turn
    assert first.code_turn[-1] + rest.code_turn[-1] == whole.code[-1]
    turned = first.code_turn[-1] * math.tau / 0x10000  # the way it faces as the second starts
    for (x, z), was in zip(rest.travel, whole.travel[125:], strict=True):
        there = (
            x * math.cos(turned) + z * math.sin(turned),
            z * math.cos(turned) - x * math.sin(turned),
        )
        assert (there[0], first.travel[-1][1] + there[1]) == pytest.approx(was, abs=0.01)


def test_a_step_that_only_stands_past_that_is_one():
    port_manifest, _ = derive(plan(long_step(rise=0.01)))
    assert [name for name in port_manifest.moves if name.startswith("p3_7_13")] == ["p3_7_13"]


def test_a_jump_that_outruns_its_clip_keeps_no_height():
    port_manifest, found = derive(plan(moving(start=60.0, clip=62, lift=JUMP)), spare=[90])
    assert port_manifest.moves["p3_7_13"].clip == "p3_62"
    (finding,) = [finding for finding in found if finding.code == "P3_OWN_AIR"]
    assert finding.level == "info" and "height is left out" in finding.message


def test_travel_and_a_lunge_are_the_steps_and_a_held_tail_is_left_off():
    travel = ((0.0, 0.0), (1.0, 2.0), (3.0, 4.0), (3.0, 4.0), (3.0, 4.0))
    lunge = steering.LungePath((0.0, 32.0), 400.0, 1800.0, -700.0, 1800.0)
    port_manifest, _ = derive(plan(moving(travel=travel, lunge=lunge)))
    move = port_manifest.moves["p3_7_13"]
    assert move.travel == [(0.0, 0.0), (1.0, 2.0), (3.0, 4.0)]
    assert move.lunge == steering.Lunge((0, 32), 400.0, 1800.0, -700.0, 1800.0)
    manifest.check(port_manifest)
    port_manifest, _ = derive(plan(moving()))
    assert (
        port_manifest.moves["p3_7_13"].travel is None
        and port_manifest.moves["p3_7_13"].lunge is None
    )


def test_travel_past_the_clips_end_is_cut_there():
    long = tuple((float(index), 0.0) for index in range(60))  # clip 62 is 100 frames: 52 samples
    port_manifest, found = derive(plan(moving(clip=62, travel=long)))
    assert len(port_manifest.moves["p3_7_13"].travel) == 52
    assert any(
        finding.code == "P3_OWN_MOTION" and "outruns" in finding.message for finding in found
    )


def test_a_window_is_cut_to_the_frames_the_move_plays_and_its_total_by_the_share_left():
    lunge = steering.LungePath((0.0, 30.0), 400.0, 1800.0, -800.0, 1000.0)
    spread = p3motion.Spread(0x4000, (0.0, 60.0))
    port_manifest, found = derive(
        plan(moving(start=6.0, ticks=100, lunge=lunge, spreads=(spread,)))
    )
    move = port_manifest.moves["p3_7_13"]
    assert move.lunge == steering.Lunge(
        (6, 30), 400.0, 1800.0, -640.0, 800.0
    )  # 24 frames of the 30
    assert (move.steer.window, move.steer.angle) == ((6, 60), 81.0)  # 54 of 60 frames of 90 degrees
    assert sum("is cut to the frames it plays" in finding.message for finding in found) == 2
    manifest.check(port_manifest)


def test_a_window_the_move_never_plays_is_left_out():
    past = steering.LungePath((150.0, 160.0), 400.0, 1800.0, -800.0, 1000.0)
    port_manifest, found = derive(
        plan(moving(clip=62, lunge=past, spreads=(p3motion.Spread(100, (150.0, 160.0)),)))
    )
    move = port_manifest.moves["p3_7_13"]
    assert move.lunge is None and move.steer.turn == "clip"
    assert sum("falls outside the frames it plays" in finding.message for finding in found) == 2


def test_a_fixed_turn_goes_with_a_turn_toward_the_hunter():
    spread = p3motion.Spread(0x2666, (60.0, 98.0))
    port_manifest, found = derive(
        plan(moving(ticks=60, spreads=(spread,), turns=(Turn(546, (10.0, 40.0)),)))
    )
    steer = port_manifest.moves["p3_7_13"].steer
    assert (steer.turn, steer.window, round(steer.angle or 0)) == ("fixed", (60, 98), 54)
    assert steer.extras == [Swing("hunter", 546, window=(10, 40))] and not motion_findings(found)
    manifest.check(port_manifest)
    whole = p3motion.Spread(0x10000, (0.0, 10.0))  # a whole turn is no turn the player can make
    port_manifest, found = derive(plan(moving(ticks=60, spreads=(whole,))))
    assert port_manifest.moves["p3_7_13"].steer.turn == "clip" and any(
        "left out" in finding.message for finding in found
    )


def fresh(**kwargs):
    """A derivation over a fake walk, and the findings it will say as (level, code, message)."""
    found: list = []
    fake = Fake(plan(step(61)), **kwargs)
    derivation = own.Derivation(
        manifest.loads(TEXT), fake, lambda: fake, found.append, spare=lambda: []
    )  # type: ignore[arg-type]
    return derivation, lambda: [(item.level, item.code, item.message) for item in found]


def steered(step_: Step, walls: bool = True, off: int = 0):
    """`Derivation._steer` of one step: the steer and the findings."""
    derivation, said = fresh()
    return derivation._steer(step_, walls, off), said()


def turning(*turns: Turn, aim: bool = False) -> Step:
    return dataclasses.replace(step(61, turns=turns), aim=aim)


def test_aim_and_still_steer():
    assert steered(turning(aim=True), walls=False) == (Steer(turn="aim", walls=False), [])
    assert steered(turning(), walls=False) == (Steer(walls=False), [])


def aiming(window: tuple[float, float], total: int = 0x5555) -> Step:
    return dataclasses.replace(step(61), spreads=(p3motion.Spread(total, window, aims=True),))


def test_a_spread_that_aims_keeps_its_window():
    steer, found = steered(aiming((10.0, 22.0)), walls=False)
    assert steer == Steer(turn="aim", angle=120.0, walls=False, window=(10, 22)) and not found
    late = move_of(dataclasses.replace(aiming((0.0, 20.0), -0x10000), start=18.0))
    assert (late.start, late.steer.window, late.steer.angle) == (18, (0, 20), -360.0)
    cut, found = steered(aiming((0.0, 20.0)), off=18)  # a lifted copy counts from its cut
    assert cut.turn == "clip" and "left out" in found[-1][2]


def test_every_turn_of_a_clip_is_one_of_the_moves():
    first, second = Turn(100, (0.0, 5.0)), Turn(200, (10.0, 40.0), away=True, hold="stands")
    steer, found = steered(turning(first, second), walls=False)
    then = Swing("away", 200, window=(10, 40), hold="stands")
    assert steer == Steer(turn="hunter", rate=100, walls=False, window=(0, 5), extras=[then])
    aimed, _ = steered(dataclasses.replace(turning(second, aim=True), settles=4), walls=False)
    assert aimed == Steer(turn="aim", walls=False, extras=[then], settles=4) and not found
    while_it_blends = Turn(300, (0.0, 5.0), hold="only")
    assert steered(turning(while_it_blends))[0].window is None


def test_a_move_holds_so_many_turns():
    turns = [Turn(rate, (0.0, 5.0)) for rate in range(1, steering.MOST_EXTRAS + 3)]
    steer, found = steered(turning(*turns))
    assert len(steer.swings) == 1 + steering.MOST_EXTRAS
    assert [(level, code) for level, code, _ in found] == [("warning", "P3_OWN_MOTION")]


@pytest.mark.parametrize(
    ("rate", "kept", "said"),
    [
        (1, 1, None),
        (own.MAX_RATE, own.MAX_RATE, None),
        (0, None, "turn rate 0 is out of range: the host's"),
        (own.MAX_RATE + 1, None, f"turn rate {own.MAX_RATE + 1} is out of range: the host's"),
        (None, None, "its turn rate is not known: the host's"),
    ],
)
def test_turn_rate_range(rate, kept, said):
    steer, found = steered(turning(Turn(rate, (10.0, 40.0))))
    assert steer.rate == kept
    assert found == ([] if said is None else [("info", "P3_OWN_MOTION", said)])


@pytest.mark.parametrize(
    ("window", "off", "want"),
    [
        ((10.0, 40.0), 0, (10, 40)),
        ((10.4, 40.4), 4, (6, 36)),
        ((10.0, 40.0), 12, (0, 28)),
        ((10.0, 10.0), 0, (10, 11)),
        ((10.0, 12.0), 12, (0, 1)),
    ],
)
def test_turn_window_offset(window, off, want):
    assert steered(turning(Turn(100, window)), off=off)[0].window == want


@pytest.mark.parametrize(
    ("window", "off", "played", "want", "said"),
    [
        ((10.0, 40.0), 0, (0, 100), (10, 40, 1.0), None),
        ((10.0, 40.0), 4, (0, 100), (6, 36, 1.0), None),
        (
            (10.0, 40.0),
            0,
            (20, 100),
            (20, 40, 2 / 3),
            "a lunge is cut to the frames it plays (67%)",
        ),
        ((10.0, 40.0), 0, (0, 25), (10, 25, 0.5), "a lunge is cut to the frames it plays (50%)"),
        ((10.0, 40.0), 0, (40, 100), None, "a lunge falls outside the frames it plays: left out"),
        ((10.0, 40.0), 0, (0, 10), None, "a lunge falls outside the frames it plays: left out"),
        (
            (10.0, 40.0),
            0,
            (39, 100),
            (39, 40, 1 / 30),
            "a lunge is cut to the frames it plays (3%)",
        ),
        ((10.0, 10.0), 0, (0, 100), None, "a lunge falls outside the frames it plays: left out"),
        ((10.0, 9.0), 0, (0, 100), None, "a lunge falls outside the frames it plays: left out"),
    ],
)
def test_window_cut_to_played(window, off, played, want, said):
    derivation, found = fresh()
    got = derivation._inside("a lunge", window, off, played)
    assert got == pytest.approx(want) if want else got is None
    assert found() == ([] if said is None else [("info", "P3_OWN_MOTION", said)])


def move_of(step_: Step):
    port_manifest, _ = derive(plan(step_))
    return port_manifest.moves["p3_7_13"]


def test_loop_length_and_stop():
    looped = move_of(step(59, ticks=72, ended="pair"))
    assert (looped.length, looped.start, looped.stop, looped.label) == (72, 0, 0, "MHP3rd 7,13")
    assert move_of(step(59, ticks=0, ended="pair")).length == 1
    assert move_of(step(59, ticks=72, ended="cursor", stop=60.0)).length is None
    cut = move_of(step(61, ended="cursor", ticks=20, start=10.4, stop=60.0))
    assert (cut.length, cut.start, cut.stop) == (None, 10, 60)
    assert move_of(step(61, ticks=72)).length is None


def test_a_step_that_waits_stops_past_its_clip():
    """At most what a move can hold its last pose for."""
    end = LENGTHS[61].frames
    waits = [dataclasses.replace(step(61, ended="pair"), waits=count) for count in (7, 90)]
    assert [move_of(one).stop for one in waits] == [end + 15, end + addresses.MOVE_HOLDS]


def test_a_run_a_near_target_ends_has_no_length():
    """Where the way it went ends it too; the loop goes on until then."""
    near = steering.Near((114, 126), 800, once=True, past=True)
    run = step(59, ticks=72, ended="pair")
    for one, length in ((near, None), (dataclasses.replace(near, past=False), 72)):
        move = move_of(dataclasses.replace(run, near=one))
        assert (move.near, move.length) == (one, length)


def test_a_clip_that_blends_in_is_led_by_its_own_step():
    assert move_of(step(61)).lead is None
    led = move_of(dataclasses.replace(step(61), held=3))
    assert (led.blend, led.lead) == (3, LENGTHS[61].lead(0.0))


def test_aim_needs_a_code_turn():
    aiming = dataclasses.replace(step(61), aim=True)
    assert move_of(aiming).steer.turn == "clip" and move_of(aiming).code_turn is None
    coded = move_of(dataclasses.replace(aiming, code=(0, 100, 200)))
    assert (coded.steer.turn, coded.code_turn) == ("aim", [0, 100, 200])
    assert move_of(dataclasses.replace(step(61), code=(0, 100, 200))).code_turn == [0, 100, 200]


def motion_findings(found) -> list[tuple[str, str]]:
    return [(item.level, item.message) for item in found if item.code == "P3_OWN_MOTION"]


def test_every_fixed_turn_is_kept():
    short, long = p3motion.Spread(0x2666, (60.0, 70.0)), p3motion.Spread(0x4000, (60.0, 98.0))
    port_manifest, found = derive(plan(moving(ticks=60, spreads=(short, long))))
    swings = port_manifest.moves["p3_7_13"].steer.swings
    assert [(swing.turn, swing.window, swing.angle) for swing in swings] == [
        ("fixed", (60, 70), pytest.approx(54, abs=0.1)),
        ("fixed", (60, 98), 90.0),
    ]
    assert not motion_findings(found)


@pytest.mark.parametrize(
    ("total", "kept"),
    [(0xFFFF, True), (-0xFFFF, True), (0x10000, False), (-0x10000, False), (0x20000, False)],
)
def test_whole_fixed_turn_left_out(total, kept):
    spreads = (p3motion.Spread(total, (0.0, 10.0)),)
    port_manifest, found = derive(plan(moving(ticks=60, spreads=spreads)))
    steer = port_manifest.moves["p3_7_13"].steer
    assert (steer.turn == "fixed") is kept
    left_out = [] if kept else [("info", f"a turn of {total} units is left out")]
    assert motion_findings(found) == left_out


def attacked(hits, start=0, until=200, off=0, active=10):
    """`Derivation._attacks` over `hits`: the windows and the findings."""
    derivation, said = fresh(active=active)
    windows = derivation._attacks(step(61, hits), start, until, off)
    return windows, said()


def test_attack_order_and_offset():
    hits = [Hit(1, 28, 0, 90.4, 95.0), Hit(0, 21, 0, 40.0, 45.0)]
    windows, found = attacked(hits, start=0, until=100, off=30)
    assert windows == [AttackWindow(7, 10, 15, "donor 21"), AttackWindow(8, 60, 65, "donor 28")]
    assert found == []


def test_attack_cut_to_played():
    windows, _ = attacked([Hit(0, 21, 0, 10.0, 80.0)], start=20, until=50)
    assert windows == [AttackWindow(7, 20, 50, "donor 21")]
    assert attacked([Hit(0, 21, 0, 10.0, None)], start=20, until=50)[0][0].end == 50
    assert attacked([Hit(0, 21, 0, 50.0, 60.0)], start=20, until=50)[0] == []
    assert attacked([Hit(0, 21, 0, 40.0, 40.0)])[0] == []
    assert len(attacked([Hit(0, 21, 0, 40.0, 41.0)])[0]) == 1


def _active(frames, active):
    note = f"record 21 is active {frames} frames, host record 7 {active}"
    return [Hit(0, 21, 0, 40.0, 40.0 + frames)], active, [("info", "P3_OWN_ACTIVE", note)]


def _group(flags, records):
    hits = [Hit(0, 21, flags[0], 10.0, 15.0), Hit(1, 28, flags[1], 20.0, 25.0)]
    group = ("info", "P3_OWN_GROUP", f"records {records} land one hit between them in the donor")
    return hits, 10, [group] if records else []


OPENS, JOINS = p3hits.FLAG_OPENS, p3hits.FLAG_JOINS
ATTACK_FINDINGS = {
    "carried": (
        [Hit(0, 21, 0, 0.0, 5.0, carried=True)],
        10,
        [("info", "P3_OWN_SPLIT", "record 21 spans clips: split per clip")],
    ),
    "active 10 of 10": (*_active(10, 10)[:2], []),
    "active 11 of 10": _active(11, 10),
    "active 50 of 0": (*_active(50, 0)[:2], []),
    "active 1 of 1": (*_active(1, 1)[:2], []),
    "active 2 of 1": _active(2, 1),
    "opens and joins": _group((OPENS, JOINS), "21, 28"),
    "two opens": _group((OPENS, OPENS), None),
    "only a join": _group((JOINS, 0), None),
    "one opens and joins": _group((OPENS | JOINS, 0), "21, 21"),
    "no group": _group((0, 0), None),
}


@pytest.mark.parametrize("case", ATTACK_FINDINGS)
def test_attack_findings(case):
    hits, active, want = ATTACK_FINDINGS[case]
    assert attacked(hits, active=active)[1] == want


def test_attack_limit():
    hits = [Hit(slot, 21, 0, 10.0 * slot, 10.0 * slot + 5) for slot in range(5)]
    assert len(attacked(hits[:4])[0]) == 4 and attacked(hits[:4])[1] == []
    windows, found = attacked(hits)
    assert [window.frame for window in windows] == [0, 10, 20, 30]
    assert found == [
        (
            "warning",
            "P3_OWN_ATTACK",
            "5 attacks on one clip, the move player holds 4: the last 1 are left out",
        )
    ]


BALL = p3hits.Launch(5, 49, 90.4, 12, (0.0, 20.0, 0.0), -0x1000, 0x2000)
ORB = p3hits.Launch(40, 2, 88.0)
LEFT_OUT = "the donor's projectile {} {}"


def launched(*launches, shots=None, played=(0, 200), off=0, room=4):
    """`Derivation._projectiles` over `launches`: what it fires and the findings."""
    derivation, said = fresh()
    derivation.manifest.brain.projectiles = shots or {}
    derivation.matcher().rig.joint_of[12] = 13
    launching = dataclasses.replace(step(61), launches=launches)
    return derivation._projectiles(launching, off, played, room), said()


def test_a_launch_is_what_the_port_says():
    shots = {"5,49": Shot(15, variant=1, pitch=2, yaw=-5, mesh="ball")}
    (fired,), found = launched(BALL, shots=shots, off=30)
    assert found == [] and fired == Projectile(
        62, 13, 15, 1, -20, 40, "MHP3rd projectile 5,49", "ball"
    )


@pytest.mark.parametrize(("speeds", "frame"), [((), 92), (((0.0, 0.5),), 91), (((91.0, 3.0),), 92)])
def test_a_launch_waits_an_ai_frame(speeds, frame):
    derivation, _ = fresh()
    derivation.manifest.brain.projectiles = {"5,49": Shot(15)}
    derivation.matcher().rig.joint_of[12] = 13
    launching = dataclasses.replace(step(61), launches=(BALL,), speeds=speeds)
    (fired,) = derivation._projectiles(launching, 0, (0, 200), 4)
    assert fired.frame == frame


SPHERE = p3hits.Volume(1001, 0, "sphere", 0, 130.0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))


def flight(power: int = 40, kind: int = 2, **held: int) -> Flight:
    record = p3hits.Record(49, 0, 99, power, kind, 0, 31, **held)
    return Flight(90.0, 20.0, -2.0, record, (SPHERE,))


def flown(flight: Flight, **kinds):
    """`launched` for a donor whose 5,49 flies so: what it fires, its kind and the findings."""
    derivation, said = fresh()
    derivation.manifest.brain.projectiles = {"5,49": Shot(mesh="ball", impact="snow")}
    derivation.manifest.projectile_kinds = kinds
    derivation.matcher().rig.joint_of[12] = 13
    derivation.flights = lambda: {"5,49": flight}
    launching = dataclasses.replace(step(61), launches=(BALL, BALL))
    fired = derivation._projectiles(launching, 0, (0, 200), 4)
    return fired, derivation.manifest.projectile_kinds, said()


def test_a_launch_flies_as_the_donors():
    (fired, again), kinds, found = flown(flight())
    assert found == [] and fired == again
    assert (fired.kind, fired.pitch, fired.mesh) == ("p3_5_49", -35, None)
    (kind,) = kinds.values()
    assert (kind.speed, kind.gravity, kind.radius) == (92.195, -2.0, 130.0)
    assert (kind.hits, kind.lasts, kind.offset) == ("hit", 99, [0.0, 20.0, 0.0])
    assert (kind.mesh, kind.look, kind.impact) == ("ball", "still", "snow")
    assert kind.power > 0


def struck(*launches, power=80, kind=2, mesh="bolt"):
    """`flown` for a donor whose 40,15 strikes 20 frames on and hits 5 later."""
    derivation, said = fresh()
    derivation.manifest.brain.projectiles = {"40,15": Shot(mesh=mesh)}
    record = p3hits.Record(5, 50, 10, power, kind, 0, 31)
    derivation.flights = lambda: {"40,15": Flight(0.0, 0.0, 0.0, record, (SPHERE,), fuse=20)}
    launching = dataclasses.replace(step(61), launches=launches)
    fired = derivation._projectiles(launching, 0, (0, 100), 4)
    return fired, derivation.manifest.projectile_kinds, said()


STRIKE = p3hits.Launch(40, 15, 66.0, yaw=0x4000, distance=1300.0)


def test_strikes_of_a_step_are_one_projectile():
    left = dataclasses.replace(STRIKE, frame=60.0, yaw=0xC000)
    past = dataclasses.replace(STRIKE, frame=120.0)
    (fired,), kinds, found = struck(STRIKE, left, past)
    assert found == [] and fired.frame < 60 and fired.bone == 1
    assert fired.strikes == [Strike(60, 1300.0, -90.0), Strike(66, 1300.0, 90.0)]
    (kind,) = kinds.values()
    assert (kind.fuse, kind.waits, kind.lasts, kind.hits) == (20, 5, 5, "hit")


def test_a_strike_with_no_place_is_said():
    fired, _, ((*_, text),) = struck(dataclasses.replace(STRIKE, distance=None))
    assert fired == [] and "cannot tell where" in text


def test_only_a_strike_without_power_needs_no_mesh():
    fired, _, ((*_, text),) = struck(STRIKE, mesh=None)
    assert fired == [] and "has no mesh" in text
    (fired,), kinds, found = struck(STRIKE, mesh=None, power=0, kind=19)
    assert found == [] and fired.strikes
    assert (kinds["p3_40_15"].hits, kinds["p3_40_15"].power) == ("quake", 0)


def test_orbs_that_swing_apart_are_one_kind():
    derivation, _ = fresh()
    keys = [dataclasses.replace(ORB, kind=kind, yaw=yaw) for kind, yaw in ((2, 0), (7, 0x4000))]
    circling = dataclasses.replace(
        flight(), height=350.0, hover=120.0, life=56, swing_frames=30, swing=-600.0, yaw=0x2000
    )
    flights = {
        "40,2": circling,
        "40,7": dataclasses.replace(circling, swing=600.0, yaw=0x6000),
        "40,3": dataclasses.replace(circling, life=40),
    }
    derivation.flights = lambda: flights
    splash = Splash("ring", frames=8)
    derivation.manifest.brain.projectiles = {
        key: Shot(mesh="orb", splashes=[splash]) for key in flights
    }
    launching = dataclasses.replace(step(61), launches=(*keys, dataclasses.replace(ORB, kind=3)))
    fired = derivation._projectiles(launching, 0, (0, 200), 4)
    assert [(shot.kind, shot.swing, shot.yaw, shot.bone) for shot in fired] == [
        ("p3_40_2", -600.0, 45, 1),
        ("p3_40_2", 600.0, -135, 1),
        ("p3_40_3", -600.0, 45, 1),
    ]
    kind = derivation.manifest.projectile_kinds["p3_40_2"]
    assert (kind.life, kind.height, kind.hover, kind.swing_frames) == (56, 350.0, 120.0, 30)
    assert kind.splashes == [splash]


@pytest.mark.parametrize(
    ("donor", "power", "hits"), [(flight(kind=1), 1, "weak"), (flight(power=0, kind=5), 0, "wind")]
)
def test_how_a_launch_hits(donor, power, hits):
    _, kinds, _ = flown(donor)
    assert kinds["p3_5_49"].hits == hits and (kinds["p3_5_49"].power >= 1) == bool(power)


def left_behind(shot: Shot, meshes: dict[str, EffectMesh] | None = None, **package: int):
    """The trail, the effect meshes and the findings of a donor whose effect 0 has the part."""
    derivation, said = fresh()
    derivation.matcher().package = effect_package(**package)
    derivation.manifest.effect_meshes = meshes or {}
    donor = dataclasses.replace(flight(), effects=(0,))
    name = derivation._own_kind(BALL, shot, donor)
    return (
        derivation.manifest.projectile_kinds[name].trail,
        derivation.manifest.effect_meshes,
        said(),
    )


TRAIL = Trail(
    "p3_effect_3", 6, 12, start=2.0, end=3.0, tint="0A141E", opacity=0.78, glow=True, faces=True
)


def test_a_trail_is_the_donors():
    trail, meshes, found = left_behind(Shot())
    assert trail == TRAIL and meshes["p3_effect_3"].source == 3 and found == []
    held = {"big": EffectMesh(3, size=2.0), "flakes": EffectMesh(3, slot=2, glow=True)}
    trail, meshes, _ = left_behind(Shot(), dict(held))
    assert trail == dataclasses.replace(TRAIL, mesh="flakes") and meshes == held
    trail, _, _ = left_behind(Shot(), every=1)
    assert trail is not None and trail.life == 8


def test_a_shared_sprite_is_the_games_haze_and_said():
    trail, meshes, ((level, _, text),) = left_behind(Shot(), model=0)
    assert trail is not None and trail.mesh == own.HAZE and meshes == {}
    assert trail.end == round(3 * own.HAZE_SIZE, 3)
    assert trail.opacity == round(200 / 255 * own.HAZE_OPACITY, 2)
    assert level == "info" and "shared sprite 3" in text


@pytest.mark.parametrize("mine", [Trail(life=0), Trail(74)])
def test_a_trail_of_the_file_wins(mine):
    assert left_behind(Shot(trail=mine)) == (mine, {}, [])


def coloured(shots: dict[str, Shot], color: tuple[int, int, int], **meshes: EffectMesh):
    """The effect meshes after a donor's launches 40,2 and 40,3 of effects 0 and 1 (no such)."""
    derivation, said = fresh()
    track = struct.pack("<I4Bi", 0, *color, 0xFF, -1)
    derivation.matcher().package = effect_package(life=2000, colors=track)
    derivation.manifest.effect_meshes = meshes
    derivation.manifest.brain.projectiles = shots
    flights = {"40,2": dataclasses.replace(flight(), effects=(0,)), "40,3": flight()}
    derivation.flights = lambda: flights
    launches = (ORB, dataclasses.replace(ORB, kind=3))
    derivation._projectiles(dataclasses.replace(step(61), launches=launches), 0, (0, 200), 4)
    return derivation, said()


@pytest.mark.parametrize("kind", [None, 12])
def test_what_flies_takes_the_donors_colour(kind):
    shots = {"40,2": Shot(kind, bone=4, mesh="orb"), "40,3": Shot(bone=4, mesh="other")}
    given = {"orb": EffectMesh(3, glow=True), "other": EffectMesh(3), "ring": EffectMesh(3)}
    derivation, _ = coloured(shots, (10, 140, 255), **given)
    held = derivation.manifest.effect_meshes
    assert held["orb"] == EffectMesh(3, glow=True, tint="0A8CFF")
    assert held["other"].tint is held["ring"].tint is None


def test_a_tint_of_the_file_wins():
    shots = {"40,2": Shot(bone=4, mesh="orb")}
    derivation, _ = coloured(shots, (10, 140, 255), orb=EffectMesh(3, tint="FFFFFF"))
    assert derivation.manifest.effect_meshes["orb"].tint == "FFFFFF"


def test_a_mesh_keeps_its_first_colour_and_that_is_said():
    derivation, _ = coloured({"40,2": Shot(bone=4, mesh="orb")}, (10, 140, 255), orb=EffectMesh(3))
    derivation._tint(ORB, "orb")
    red = struct.pack("<I4Bi", 0, 255, 0, 0, 0xFF, -1)
    derivation.matcher().package = effect_package(life=2000, colors=red)
    found: list = []
    derivation.say = found.append
    derivation._tint(ORB, "orb")
    assert derivation.manifest.effect_meshes["orb"].tint == "0A8CFF"
    assert [item.message for item in found] == [
        "the donor's projectile 40,2 shows 'orb' in FF0000: stays 0A8CFF"
    ]


def test_a_trail_takes_no_mesh_that_flies():
    derivation, _ = fresh()
    derivation.manifest.brain.projectiles = {"40,2": Shot(mesh="orb")}
    derivation.manifest.effect_meshes = {"orb": EffectMesh(3), "spare": EffectMesh(5)}
    assert [derivation._effect_mesh(source) for source in (3, 5)] == ["p3_effect_3", "spare"]


def test_a_launch_does_to_a_hunter_what_the_donors_does():
    _, kinds, ((level, code, text),) = flown(flight(element=0x80, status=4, amount=3, stun=15))
    assert kinds["p3_5_49"].blow == Blow("ice", "paralysis", 3, 15, 0, 0)
    assert (level, code) == ("info", "P3_OWN_LAUNCH") and text.endswith("its ice leaves no blight")


@pytest.mark.parametrize(
    ("source", "size", "seen"), [(0, 1.0, False), (0, 30.0, True), (1, 1.0, True), (7, 1.0, True)]
)
def test_a_mesh_far_smaller_than_its_hit_is_said(source, size, seen):
    def ball(width: float) -> Part:
        return Part([(-width / 2, 0.0, 0.0), (width / 2, 1.0, 0.0)], [], [], [], [], [], 0)

    derivation, said = fresh()
    derivation.matcher().effects = Effects({0: [ball(6.0)], 1: [ball(200.0)]}, [])
    derivation.manifest.effect_meshes = {"ball": EffectMesh(source, size=size)}
    derivation._own_kind(BALL, Shot(mesh="ball"), flight())
    assert [text[-14:] for *_, text in said()] == ([] if seen else ["is only 6 wide"])


def test_a_kind_of_the_file_is_kept():
    mine = ProjectileKind(50.0)
    (fired, _), kinds, _ = flown(flight(), p3_5_49=mine)
    assert fired.kind == "p3_5_49" and kinds == {"p3_5_49": mine}


def test_a_launch_the_walk_cannot_place_takes_the_ports_bone():
    (fired,), found = launched(ORB, shots={"40,2": Shot(12, bone=4)})
    assert found == [] and (fired.bone, fired.pitch, fired.yaw) == (4, 0, 0)


@pytest.mark.parametrize(
    ("launch", "shots", "why"),
    [
        (BALL, {}, "is not in [brain.projectiles]: left out"),
        (ORB, {"40,2": Shot(12)}, "leaves no bone of the port"),
        (ORB, {"40,2": Shot(bone=4)}, "flies is not read"),
        (dataclasses.replace(BALL, bone=99), {"5,49": Shot(12)}, "leaves no bone of the port"),
    ],
)
def test_a_launch_left_out_is_said(launch, shots, why):
    fired, ((level, code, text),) = launched(launch, shots=shots)
    assert fired == [] and (level, code) == ("warning", "P3_OWN_LAUNCH")
    assert LEFT_OUT.format(launch.key, why) in text


@pytest.mark.parametrize(("played", "frame"), [((95, 200), 95), ((0, 60), 60), ((0, 200), 92)])
def test_a_launch_is_in_the_frames_the_move_plays(played, frame):
    (fired,), _ = launched(BALL, shots={"5,49": Shot(15)}, played=played)
    assert fired.frame == frame


def test_attacks_and_launches_share_the_moves_room():
    shots = {"5,49": Shot(15)}
    fired, ((level, code, _),) = launched(BALL, BALL, BALL, shots=shots, room=2)
    assert len(fired) == 2 and (level, code) == ("warning", "P3_OWN_LAUNCH")


def test_a_split_step_launches_once():
    parted = dataclasses.replace(long_step(), launches=(BALL, ORB))
    steps = own._parts(parted, LENGTHS[parted.clip])
    assert len(steps) == 2 and [one for part in steps for one in part.launches].count(BALL) == 1


def test_a_window_past_the_hosts_active_frames():
    _, found = derive(plan(step(61, [Hit(0, 21, 0, 100.0, 140.0)])), active=10)
    assert "P3_OWN_ACTIVE" in codes(found)
    _, found = derive(plan(step(61, [Hit(0, 21, 0, 100.0, 105.0)])), active=10)
    assert "P3_OWN_ACTIVE" not in codes(found)


def test_notes_become_findings():
    notes = (
        Note("motion", "by code"),
        Note("branch", "the branch at 0x1 is taken"),
        Note("unresolved", "a clip is computed"),
    )
    _, found = derive(Plan((7, 13), (step(61),), ((2, 5),), False, notes, ((59, 60),)))
    assert codes(found) == [
        "P3_OWN_MOTION",
        "P3_OWN_BRANCH",
        "P3_OWN_PARTIAL",
        "P3_OWN_BRANCH",
        "P3_OWN_PARTIAL",
    ]
    _, found = derive(Plan((7, 13), (step(61),), ((2, 5),), True))
    assert codes(found) == ["P3_OWN_NEXT"]


def test_note_findings():
    notes = tuple(
        Note(code, f"text {code}") for code in ("branch", "record", "limit", "motion", "unresolved")
    )
    plan = Plan((7, 13), (step(61),), ((2, 5),), False, notes, ((59, 60), (), (61,)))
    _, found = derive(plan)
    assert [(item.level, item.code, item.message) for item in found] == [
        ("info", "P3_OWN_BRANCH", "text branch"),
        ("info", "P3_OWN_BRANCH", "text record"),
        ("info", "P3_OWN_BRANCH", "text limit"),
        ("info", "P3_OWN_MOTION", "text motion"),
        ("warning", "P3_OWN_PARTIAL", "text unresolved"),
        ("info", "P3_OWN_BRANCH", "other paths through its branches play clips 59 60; none; 61"),
        ("warning", "P3_OWN_PARTIAL", "the walk gave up before the handler ended"),
    ]


def test_a_pair_with_no_clips_is_an_error():
    port_manifest, found = derive(Plan((7, 13), (), (), False))
    assert "p3_7_13" not in port_manifest.moves and found[-1].level == "error"
    assert found[-1].code == "P3_OWN_NOCLIPS"


def test_pairs():
    port_manifest = manifest.loads(TEXT)
    assert port_manifest.brain is not None and own.pairs(port_manifest.brain) == [(7, 13)]


def test_pairs_sees_own_in_a_list():
    port_manifest = manifest.loads(TEXT + '"7,14" = [[1, 2], "own"]\n"7,15" = [[1, 2], [1, 3]]\n')
    assert port_manifest.brain is not None and own.pairs(port_manifest.brain) == [(7, 13), (7, 14)]


# --- hand-overs ---


def hand(pair: Pair, *steps: Step, to: Pair = (0, 0), complete: bool = True) -> Plan:
    return Plan(pair, steps, (to,), complete)


def chained(plans: Sequence[Plan], pairs: str = "", heads=((7, 13),), tables: str = "", **kwargs):
    """The heads derived from a fake walk over `plans`; `pairs` and `tables` are added to TEXT."""
    port_manifest = manifest.loads(TEXT + pairs + tables)
    found: list = []
    fake = Fake(plans, **kwargs)
    derivation = own.Derivation(port_manifest, fake, lambda: fake, found.append, heads)  # type: ignore[arg-type]
    for head in heads:
        derivation.run(own.Entry(head))
    derivation.finish()
    return port_manifest, found, derivation


UP, DOWN = 0, 1


def stood(plans: dict[int, Sequence[Plan]], heads=((7, 13),)):
    """The heads derived for a donor that stands two ways, from the plans of each."""
    port_manifest = manifest.loads(TEXT)
    walks = [(value, Fake(plans[value])) for value in (UP, DOWN)]
    fake = walks[0][1]
    derivation = own.Derivation(
        port_manifest, fake, lambda: fake, lambda _: None, heads, walks=walks
    )  # type: ignore[arg-type]
    instead = derivation.stances()
    for entry in derivation.entries:
        derivation.run(entry)
    return port_manifest.moves, instead


def left(plan: Plan, stands: int) -> Plan:
    return dataclasses.replace(plan, stands=stands)


def test_a_pair_that_plays_another_way_in_another_stance_has_a_move_for_each():
    get_up = hand((7, 13), step(62), step(61))
    got, instead = stood({UP: [left(plan(step(61)), UP)], DOWN: [left(get_up, UP)]})
    assert instead == {"p3_7_13": ["p3_7_13_s1"]}
    assert [got[name].clip for name in ("p3_7_13", "p3_7_13_s1", "p3_7_13_s1_2")] == [
        "charge",
        "p3_62",
        "charge",
    ]
    assert got["p3_7_13"].stands == got["p3_7_13_s1"].stands == 0


@pytest.mark.parametrize(("ends", "noted"), [((UP, DOWN), None), ((DOWN, DOWN), 1), ((UP, UP), 0)])
def test_one_move_for_both_notes_where_it_leaves_them(ends, noted):
    got, instead = stood(
        {start: [left(plan(step(61)), end)] for start, end in zip((UP, DOWN), ends, strict=True)}
    )
    assert not instead and "p3_7_13_s1" not in got and got["p3_7_13"].stands == noted


def test_what_follows_goes_on_in_the_stance_it_is_left_in():
    lies = left(hand((7, 13), step(61), to=(7, 14)), DOWN)
    after = {UP: hand((7, 14), step(59)), DOWN: hand((7, 14), step(62))}
    got, _ = stood({start: [lies, left(after[start], UP)] for start in (UP, DOWN)})
    assert got["p3_7_13"].after == "p3_7_14_s1" and got["p3_7_14_s1"].clip == "p3_62"
    assert "p3_7_14" not in got and got["p3_7_13"].stands == 0


def next_findings(found) -> list:
    return [finding for finding in found if finding.code == "P3_OWN_NEXT"]


def test_a_handler_hands_over_to_its_pairs_move():
    port_manifest, found, _ = chained(
        [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    )
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_14"]
    assert (
        port_manifest.moves["p3_7_14"].clip == "p3_59"
        and port_manifest.moves["p3_7_14"].after is None
    )
    assert not next_findings(found)
    manifest.check(port_manifest)


def test_a_hand_over_goes_on_through_a_third_pair():
    plans = [
        hand((7, 13), step(61), to=(7, 14)),
        hand((7, 14), step(62), step(63), to=(7, 15)),
        hand((7, 15), step(59)),
    ]
    port_manifest, found, _ = chained(plans)
    chain = sequence.chain(port_manifest, "p3_7_13")
    assert chain == ["p3_7_13", "p3_7_14", "p3_7_14_2", "p3_7_15"]
    assert [port_manifest.moves[name].clip for name in chain] == [
        "charge",
        "p3_62",
        "p3_63",
        "p3_59",
    ]
    assert not next_findings(found)


def test_a_follow_up_the_manifest_names_is_that_move():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 20), step(62))]
    port_manifest, found, derivation = chained(
        plans, '"7,14" = "p3_7_20"\n"7,20" = "own"\n', [(7, 13), (7, 20)]
    )
    assert (
        sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_20"]
        and "p3_7_14" not in port_manifest.moves
    )
    assert derivation.made == ["p3_7_13", "p3_7_20"] and not next_findings(found)
    port_manifest, _, _ = chained(
        plans[:1], '"7,14" = "dash"\n', tables='[moves.dash]\nclip = "charge"\n'
    )
    assert port_manifest.moves["p3_7_13"].after == "dash" and "p3_7_14" not in port_manifest.moves


def test_a_follow_up_that_is_mapped_to_own_or_authored_is_derived_or_used():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59), to=(7, 15))]
    plans += [hand((7, 15), step(62))]
    port_manifest, _, _ = chained(plans, '"7,14" = "own"\n')
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_14", "p3_7_15"]
    port_manifest, found, _ = chained(
        plans, '"7,14" = "own"\n', tables="[moves.p3_7_14]\nclip = 'charge'\n"
    )
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_14"], (
        "the authored move is used"
    )
    assert "p3_7_15" not in port_manifest.moves and not next_findings(found)


@pytest.mark.parametrize(
    ("value", "what"), [("[1, 2]", "host pair 1,2"), ('[[1, 2], "own"]', "several moves")]
)
def test_a_hand_over_the_manifest_plays_as_a_host_pair_is_not_followed(value, what):
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    port_manifest, found, _ = chained(plans, f'"7,14" = {value}\n')
    assert port_manifest.moves["p3_7_13"].after is None and "p3_7_14" not in port_manifest.moves
    (finding,) = next_findings(found)
    assert (
        finding.level == "info"
        and finding.where == "p3_7_13"
        and what in finding.message
        and "7,14" in finding.message
    )


@pytest.mark.parametrize(
    ("follow", "why"),
    [
        (hand((7, 14), step(59), complete=False), "the walk gave up before its handler ended"),
        (hand((7, 14)), "its handler plays no clip"),
        (hand((7, 14), step(999)), "it plays clip 999, which the donor lacks"),
        (None, "the donor has no such pair"),
    ],
)
def test_a_follow_up_the_port_cannot_play_is_not_followed(follow, why):
    port_manifest, found, _ = chained(
        [hand((7, 13), step(61), to=(7, 14)), *([follow] if follow else [])]
    )
    assert port_manifest.moves["p3_7_13"].after is None and "p3_7_14" not in port_manifest.moves
    (finding,) = next_findings(found)
    assert (
        f"pair 7,14, which the port does not play: {why}" in finding.message
        and finding.where == "p3_7_13"
    )
    assert not [finding for finding in found if finding.level == "error"], (
        "the follow-up is not an error"
    )


def test_a_follow_up_with_a_move_that_is_no_own_move_is_not_followed():
    plans = [hand((7, 13), step(61), to=(7, 14))]
    tables = "[moves.p3_7_14]\nmain = 1\nsub = 2\nclip = 'charge'\n"
    port_manifest, found, _ = chained(plans, '"7,14" = "own"\n', tables=tables)
    assert port_manifest.moves["p3_7_13"].after is None
    assert "moves.p3_7_14 is no own move" in next_findings(found)[0].message


def test_a_handler_that_ends_in_several_pairs_is_not_followed():
    own_plan = Plan((7, 13), (step(61),), ((7, 14), (7, 15)), True)
    port_manifest, found, _ = chained([own_plan])
    assert port_manifest.moves["p3_7_13"].after is None
    assert "one of pairs 7,14, 7,15" in next_findings(found)[0].message


def test_a_ring_is_cut_where_it_closes():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59), to=(7, 13))]
    port_manifest, found, _ = chained(plans)
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_14"]
    assert port_manifest.moves["p3_7_14"].after is None
    (finding,) = next_findings(found)
    assert (
        finding.where == "p3_7_14"
        and "pair 7,13: following it would close a ring" in finding.message
    )
    port_manifest, found, _ = chained([hand((7, 13), step(61), to=(7, 13))])
    assert (
        port_manifest.moves["p3_7_13"].after is None
        and "close a ring" in next_findings(found)[0].message
    )
    manifest.check(port_manifest)


def test_a_ring_through_three_pairs_is_cut_at_the_last_link():
    plans = [
        hand((7, 13), step(61), to=(7, 14)),
        hand((7, 14), step(59), to=(7, 15)),
        hand((7, 15), step(62), to=(7, 14)),
    ]
    port_manifest, found, _ = chained(plans)
    assert sequence.chain(port_manifest, "p3_7_13") == ["p3_7_13", "p3_7_14", "p3_7_15"]
    assert (
        port_manifest.moves["p3_7_15"].after is None
        and "close a ring" in next_findings(found)[0].message
    )


def test_each_pair_is_derived_once():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    for heads in ([(7, 13), (7, 14)], [(7, 14), (7, 13)]):
        port_manifest, _, derivation = chained(plans, '"7,14" = "own"\n', heads)
        assert sorted(derivation.made) == ["p3_7_13", "p3_7_14"]
        assert port_manifest.moves["p3_7_13"].after == "p3_7_14"


# --- arms and what a hand-over carries ---


def arm(low: int, high: int, *steps: Step, pair: Pair = (7, 13), to: Pair = (0, 0)) -> p3hits.Arm:
    return p3hits.Arm(((low, high),), hand(pair, *steps, to=to))


def two_arms(*first: Step, pair: Pair = (7, 13), then: Sequence[Step] = (), **kwargs) -> dict:
    """Arms of `pair`, left and right: the first's steps, then the others'."""
    left = arm(0, 127, *first, pair=pair, to=kwargs.get("left", (0, 0)))
    right = arm(128, 255, *(then or first), pair=pair, to=kwargs.get("right", (0, 0)))
    return {pair: (left, right)}


def test_a_pair_with_arms_is_a_picker_over_a_chain_per_arm():
    arms = two_arms(step(61), step(62), then=[step(63)])
    port_manifest, found, derivation = chained([hand((7, 13), step(61))], arms=arms)
    pick = port_manifest.moves["p3_7_13"]
    assert pick.picker and pick.pick == [(0, 127, "p3_7_13_a0"), (128, 255, "p3_7_13_a1")]
    assert sequence.chain(port_manifest, "p3_7_13_a0") == ["p3_7_13_a0", "p3_7_13_a0_2"]
    assert (
        port_manifest.moves["p3_7_13_a1"].clip == "p3_63"
        and not port_manifest.moves["p3_7_13_a1"].after
    )
    assert derivation.made == ["p3_7_13_a0", "p3_7_13_a0_2", "p3_7_13_a1", "p3_7_13"]
    manifest.check(port_manifest)


def test_a_pair_that_picks_what_follows_as_it_ends_hands_over_to_a_picker():
    plans = [hand((7, 13), step(61)), hand((7, 14), step(59)), hand((7, 15), step(62))]
    arms = two_arms(step(61), left=(7, 14), right=(7, 15))
    heads = [(7, 13), (7, 14), (7, 15)]
    parts = {(7, 13): [(0, 127, 0), (128, 255, 1)]}
    port_manifest, _, _ = chained(
        plans, '"7,14" = "own"\n"7,15" = "own"\n', heads, arms=arms, parts=parts
    )
    assert port_manifest.moves["p3_7_13"].after == "p3_7_13_next"
    picker = port_manifest.moves["p3_7_13_next"]
    assert picker.pick == [(0, 127, "p3_7_14"), (128, 255, "p3_7_15")]
    manifest.check(port_manifest)


def test_an_arm_that_turns_by_the_bearing_is_an_aim_move_and_one_that_does_not_is_not():
    aimed = dataclasses.replace(step(61), code=(0, 10, 30, 60), aim=True)
    fixed = dataclasses.replace(step(62), code=(0, -0x7000, -0xC000))  # it wraps
    arms = {(7, 13): (arm(0, 127, aimed), arm(128, 255, fixed))}
    port_manifest, _, _ = chained([hand((7, 13), step(61))], arms=arms)
    left, right = port_manifest.moves["p3_7_13_a0"], port_manifest.moves["p3_7_13_a1"]
    assert left.steer == Steer(turn="aim", walls=False) and left.code_turn == [0, 10, 30, 60]
    assert right.steer == Steer(walls=False) and right.code_turn == [0, -0x7000, 0x4000]
    manifest.check(port_manifest)


def test_a_variant_a_list_follows_ends_where_the_donor_hands_over():
    last = step(61, ended="pair", ticks=26)
    arms = two_arms(last, pair=(7, 14), then=[step(62)], left=(7, 20))
    plans = [hand((7, 14), last, to=(7, 20)), hand((7, 20), step(59))]
    port_manifest, found, _ = chained(
        plans, '"7,14" = ["own", "stamp"]\n', [(7, 14)], "[moves.stamp]\nanim = 9\n", arms=arms
    )
    first = port_manifest.moves["p3_7_14_a0"]
    assert first.after is None and first.stop == 52  # not a wall or a count of frames
    assert "p3_7_20" not in port_manifest.moves and not next_findings(found)
    assert moves.combos(port_manifest) == [("p3_7_14_a0", "stamp"), ("p3_7_14_a1", "stamp")]
    manifest.check(port_manifest)


def test_the_variants_of_a_picker_nothing_lists_hand_over_as_a_chain_does():
    arms = two_arms(step(61), pair=(7, 13), then=[step(62)], left=(7, 14), right=(7, 15))
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59)), hand((7, 15), step(60))]
    port_manifest, found, _ = chained(plans, arms=arms)
    assert (
        port_manifest.moves["p3_7_13_a0"].after == "p3_7_14"
        and port_manifest.moves["p3_7_13_a1"].after == "p3_7_15"
    )
    assert (
        port_manifest.moves["p3_7_14"].clip == "p3_59"
        and port_manifest.moves["p3_7_15"].clip == "p3_60"
    )
    assert port_manifest.moves["p3_7_13"].after is None and not next_findings(found)


def carrying(pair: Pair, *steps: Step, to: Pair, carries: int) -> Plan:
    return dataclasses.replace(hand(pair, *steps, to=to), carries=carries)


def test_variants_that_go_on_alike_are_followed_once():
    """What follows is the picker's own `after`, the one brain step plays a combo of each."""
    left = carrying((7, 13), step(61), to=(7, 214), carries=0x93)
    right = carrying((7, 13), step(62), to=(7, 214), carries=0xD7)
    arms = {(7, 13): (p3hits.Arm(((0, 127),), left), p3hits.Arm(((128, 255),), right))}
    port_manifest, found, _ = chained([left, hand((7, 14), step(59))], arms=arms)
    turn = port_manifest.moves["p3_7_13"]
    assert turn.picker and turn.after == "p3_7_14_c1" and not next_findings(found)
    assert all(port_manifest.moves[name].after is None for _, _, name in turn.pick)
    manifest.check(port_manifest)


@pytest.mark.parametrize(
    ("carries", "name"), [(0, "p3_7_14"), (0x93, "p3_7_14_c1"), (0xA5, "p3_7_14_c2")]
)
def test_a_follow_up_is_named_by_the_kind_of_hand_over(carries, name):
    """The angle left and the side are the turn's; the pair itself may still be the brain's."""
    plans = [
        carrying((7, 13), step(61), to=(7, 214), carries=carries),
        hand((7, 14), step(59)),
    ]
    heads = [(7, 13), (7, 14)]
    port_manifest, _, derivation = chained(plans, '"7,14" = "own"\n', heads)
    assert port_manifest.moves["p3_7_13"].after == name
    assert set(derivation.made) == {"p3_7_13", "p3_7_14", name}


class ByClip(Fake):
    """Pair 7,14 goes by the clip it comes out of: 61 and 62 blend in alike, 59 and unknown not."""

    def plan(self, pair: Pair, bearing: int | None = None, carried: int = 0) -> Plan:
        plan = super().plan(pair, bearing, carried)
        if pair != (7, 14):
            return plan
        held = {61: 7, 62: 7}.get(p3hits.clip_before(carried), 3)
        steps = (dataclasses.replace(plan.steps[0], held=held),)
        return dataclasses.replace(plan, steps=steps, follows=True)


def test_followers_out_of_clips_that_come_to_the_same_are_one_move():
    heads = {(7, 13): 61, (7, 15): 62, (7, 16): 59}
    plans = [
        carrying(pair, step(clip), to=(7, 14), carries=p3hits.came_from(0xA5, clip))
        for pair, clip in heads.items()
    ]
    port_manifest = manifest.loads(TEXT)
    fake = ByClip([*plans, hand((7, 14), step(60))])
    derivation = own.Derivation(port_manifest, fake, lambda: fake, lambda _: None, [*heads])  # type: ignore[arg-type]
    for head in heads:
        derivation.run(own.Entry(head))
    moves = port_manifest.moves
    after = [moves[own.own_name(head)].after for head in heads]
    assert after == ["p3_7_14_c2_61", "p3_7_14_c2_61", "p3_7_14_c2"]
    assert [moves[name].blend for name in after if name] == [7, 7, 3]


def test_a_clip_that_blends_in_without_moving_the_monster_has_a_negative_blend():
    still = dataclasses.replace(step(61), held=7, still=True)
    assert move_of(still).blend == -7


def test_a_pair_a_chain_hands_over_to_may_go_by_the_side():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    port_manifest, found, _ = chained(plans, arms=two_arms(step(59), pair=(7, 14)))
    assert port_manifest.moves["p3_7_13"].after == "p3_7_14"
    assert port_manifest.moves["p3_7_14"].ways == ("p3_7_14_a0", "p3_7_14_a1", None, 0)
    assert not next_findings(found)
    manifest.check(port_manifest)


def test_a_pair_a_chain_hands_over_to_may_go_by_what_is_ahead():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    ahead = p3hits.Arm(((0, 47), (208, 255)), hand((7, 14), step(59)))
    sides = [arm(low, high, step(clip), pair=(7, 14)) for low, high, clip in SIDES]
    port_manifest, found, _ = chained(plans, arms={(7, 14): (ahead, *sides)})
    names = ("p3_7_14_a1", "p3_7_14_a2", "p3_7_14_a0")
    assert port_manifest.moves["p3_7_14"].ways == (*names, 48) and not next_findings(found)
    manifest.check(port_manifest)


SIDES = ((48, 127, 60), (128, 207, 61))


def test_a_pair_that_picks_among_more_is_not_followed():
    plans = [hand((7, 13), step(61), to=(7, 14)), hand((7, 14), step(59))]
    arcs = ((0, 63), (64, 127), (128, 255))
    arms = {(7, 14): tuple(arm(low, high, step(59), pair=(7, 14)) for low, high in arcs)}
    port_manifest, found, _ = chained(plans, arms=arms)
    assert port_manifest.moves["p3_7_13"].after is None and "p3_7_14" not in port_manifest.moves
    assert "picks among 3 plans" in next_findings(found)[0].message


def test_the_last_step_says_how_long_the_next_blends():
    """One n per 16th of the angle left; the steps before the last hand over within the pair."""
    blends = (3, 3, 3, 3, 3, 6, 6, 7, 9, 9, 10, 9, 9, 9, 9, 9)
    turn = carrying((7, 13), step(61), step(62), to=(7, 14), carries=0x93)
    port_manifest = manifest.loads(TEXT)
    fake = Fake([turn, hand((7, 14), step(59))], hand=blends)
    own.Derivation(port_manifest, fake, lambda: fake, lambda _: None).run(own.Entry((7, 13)))  # type: ignore[arg-type]
    said = {name: move.hand for name, move in port_manifest.moves.items()}
    assert said == {"p3_7_13": None, "p3_7_13_2": "3333366799a99999", "p3_7_14_c1": None}
    manifest.check(port_manifest)


def test_blend_speeds_and_the_frame_of_travel_are_the_steps():
    own_step = dataclasses.replace(
        step(61, start=10.0),
        held=3,
        speeds=((10.0, 0.9), (59.9, 0.804)),
        travel=((0.0, 0.0), (0.0, 5.0)),
        along="target",
        settles=4,
        slides=((16385, 6.0, -14.0),),
    )
    move = move_of(own_step)
    assert (move.blend, move.along, move.steer.settles) == (3, "target", 4)
    assert move.steer.slides == [(16385, 6.0, -14.0)] and move_of(step(61)).steer.slides is None
    assert move.speeds == [(10, 90), (59, 80)]
    still = move_of(step(61))
    assert (still.blend, still.speeds, still.along) == (0, None, "start")


# --- sharing ---


def own_moves(extra: str = "", **after: str | None) -> manifest.Manifest:
    """Own moves on the same clip, by name with the move each hands to."""
    body = "".join(
        f'[moves.{name}]\nclip = "charge"\n' + (f'after = "{successor}"\n' if successor else "")
        for name, successor in after.items()
    )
    return manifest.loads(TEXT + body + extra)


def test_equal_tails_make_equal_predecessors_one_move():
    port_manifest = own_moves(a1="b1", b1=None, a2="b2", b2=None)
    dropped = own.share(port_manifest, ["a1", "b1", "a2", "b2"])
    assert dropped == {"a2": "a1", "b2": "b1"} and set(port_manifest.moves) == {"a1", "b1"}
    assert port_manifest.moves["a1"].after == "b1"
    manifest.check(port_manifest)


def test_moves_that_differ_in_any_field_but_the_label_stay_apart():
    port_manifest = own_moves(a="c", b="c", c=None, d="c", e="c2", c2=None)
    port_manifest.moves["a"].label, port_manifest.moves["b"].label = "MHP3rd 7,1", "MHP3rd 7,2"
    port_manifest.moves["d"].start = 5
    port_manifest.moves["c2"].length = 3
    dropped = own.share(port_manifest, ["a", "b", "c", "d", "e", "c2"])
    assert dropped == {"b": "a"} and set(port_manifest.moves) == {"a", "c", "d", "e", "c2"}
    assert port_manifest.moves["a"].label == "MHP3rd 7,1", "the first derived is kept"


def test_a_chain_of_equal_steps_merges_to_a_fixed_point():
    names = {
        f"{prefix}{index}": (f"{prefix}{index + 1}" if index < 4 else None)
        for prefix in "xy"
        for index in range(1, 5)
    }
    port_manifest = own_moves(**names)
    dropped = own.share(port_manifest, list(names))
    assert (
        dropped == {f"y{index}": f"x{index}" for index in range(1, 5)}
        and len(port_manifest.moves) == 4
    )


def test_an_anchored_move_is_the_one_kept():
    port_manifest = own_moves(a1="b1", b1=None, a2="b2", b2=None, x="a2")
    assert own.share(port_manifest, ["a1", "b1", "a2", "b2"]) == {"a1": "a2", "b2": "b1"}
    assert port_manifest.moves["x"].after == "a2" and set(port_manifest.moves) == {"a2", "b1", "x"}
    assert port_manifest.moves["a2"].after == "b1", "its `after` follows the tail's merge"


def test_two_anchored_moves_stay_apart():
    port_manifest = own_moves(a1="b", a2="b", b=None, x="a1", y="a2", a3="b")
    assert own.share(port_manifest, ["a1", "a2", "b", "a3"]) == {"a3": "a1"}
    assert set(port_manifest.moves) == {"a1", "a2", "b", "x", "y"}


def pickers(*picks: str, **after: str | None) -> manifest.Manifest:
    """Own moves as `own_moves`, and a picker `p` over the arcs `0-127 a0` and `128-255 b0`."""
    port_manifest = own_moves(**after)
    assert port_manifest.brain is not None
    for name in picks:
        port_manifest.moves[name] = manifest.Move(
            pick=[(0, 127, f"a{name}"), (128, 255, f"b{name}")]
        )
        port_manifest.brain.pairs[f"7,{ord(name)}"] = name
    return port_manifest


def test_pickers_share_the_variants_they_have_alike_and_keep_their_own_names():
    port_manifest = pickers("p", "q", ap=None, bp=None, aq=None, bq=None)
    port_manifest.moves["bp"].start = port_manifest.moves["bq"].start = 5
    dropped = own.share(port_manifest, ["ap", "bp", "aq", "bq", "p", "q"])
    assert dropped == {"aq": "ap", "bq": "bp"} and set(port_manifest.moves) == {
        "ap",
        "bp",
        "p",
        "q",
    }
    assert (
        port_manifest.moves["q"].pick
        == port_manifest.moves["p"].pick
        == [(0, 127, "ap"), (128, 255, "bp")]
    )
    manifest.check(port_manifest)


def test_a_picker_whose_variants_came_to_one_is_that_move():
    port_manifest = pickers("p", ap=None, bp=None)
    dropped = own.share(port_manifest, ["ap", "bp", "p"])
    assert (
        set(port_manifest.moves) == {"p"}
        and not port_manifest.moves["p"].picker
        and port_manifest.moves["p"].clip == "charge"
    )
    assert dropped == {"ap": "p", "bp": "p"}
    manifest.check(port_manifest)


@pytest.mark.parametrize("how", ["pairs", "play", "node", "effect", "after"])
def test_what_names_a_move_from_outside_anchors_it(how):
    port_manifest = own_moves(a="c", b="c", c=None, outside="b")
    assert port_manifest.brain is not None
    if how == "pairs":
        port_manifest.brain.pairs["7,14"] = "b"
    elif how == "play":
        port_manifest.behaviour.blocks["k"] = Block("any_time", (0.0, 0.0), play=["b"])
    elif how == "node":
        port_manifest.behaviour.moves["b"] = MoveNode((0.0, 0.0))
    elif how == "effect":
        port_manifest.effects.append(Effect("b", 1, 2, 3))
    if how != "after":
        port_manifest.moves["outside"].after = None
    assert own.anchored(port_manifest, ["a", "b", "c"]) == {"b"}
    assert own.share(port_manifest, ["a", "b", "c"]) == {"a": "b"}


def test_a_ring_of_equal_moves_terminates():
    port_manifest = own_moves(a="b", b="a")
    assert own.share(port_manifest, ["a", "b"]) == {} and set(port_manifest.moves) == {"a", "b"}
    port_manifest = own_moves(a="b", b="c", c="a", d="e", e="f", f="d")
    assert own.share(port_manifest, list("abcdef")) == {} and len(port_manifest.moves) == 6


# --- with the games ---


def brute() -> manifest.Manifest:
    port_manifest = manifest.load(PORTS / "brute_tigrex.toml")
    assert port_manifest.brain is not None
    for key in ("7,13", "7,14", "7,15", "1,15", "2,19", "2,20", "2,23"):
        port_manifest.brain.pairs[key] = manifest.OWN
    return port_manifest


@pytest.fixture(scope="module")
def expanded(data):
    return own.expand(brute(), data)


@pytest.fixture(scope="module")
def derived(expanded):
    return expanded[0].manifest, expanded[1]


def test_a_brain_needs_its_donor_alone(derived, data):
    port_manifest = brute()
    port_manifest.brain = manifest.Brain(23, fatigue=True)
    own_move = port_manifest.moves["p3_7_13"] = manifest.Move(clip=next(iter(port_manifest.clips)))
    port_manifest.deviations = [
        manifest.Deviation(pair, ["turn"], "why") for pair in ((7, 13), (9, 9))
    ]
    prepared, found = own.expand(port_manifest, data)
    out = prepared.manifest
    assert out.brain is not None and derived[0].brain is not None
    assert (out.brain.splice, out.brain.entry) == ("base_3", derived[0].brain.entry)
    mapped = set(map(manifest.pair_of, derived[0].brain.pairs))
    assert {(7, 13), (1, 1)} <= set(own.pairs(out.brain)) <= mapped
    assert out.moves["p3_7_13"] == own_move, "the port's own move wins"
    errors = [finding for finding in found if finding.level == "error"]
    assert [finding.code for finding in errors] == ["P3_DEVIATION"] and "(9, 9)" in str(errors[0])


def windows(port_manifest: manifest.Manifest, name: str) -> list[tuple[int, int, int | None]]:
    return [(attack.id, attack.frame, attack.end) for attack in port_manifest.moves[name].attacks]


def test_brute_derives_its_seven_pairs(derived):
    port_manifest, found = derived
    assert not [finding for finding in found if finding.level == "error"]
    manifest.check(port_manifest)
    assert set(own.pairs(port_manifest.brain)) == {
        *[(1, 15), (2, 19), (2, 20), (2, 23), (7, 13), (7, 14), (7, 15)]
    }
    rush = ["p3_7_14_a0", "p3_7_14_a0_2"]
    assert sequence.chain(port_manifest, "p3_7_14_a0") == rush
    for turned in ("p3_7_14_a1", "p3_7_14_a2"):  # turns to the target, then rushes on
        assert sequence.chain(port_manifest, turned) == [turned, f"{turned}_2", rush[1]]
    assert not [finding for finding in found if finding.code == "P3_OWN_NEXT"], (
        "every handler ends at rest"
    )


def test_brute_picks_by_the_bearing_where_its_handlers_do(derived):
    """(2,19) by side, at least a quarter round; (7,14) by how far round the target is."""
    port_manifest, _ = derived
    picks = port_manifest.moves["p3_2_19"].pick
    assert [arc[:2] for arc in picks] == [(0, 63), (64, 127), (128, 191), (192, 255)]
    turns = [port_manifest.moves[name] for _, _, name in picks]
    assert [port_manifest.clips[move.clip].source for move in turns] == [32, 32, 31, 31]
    assert [move.steer.turn for move in turns] == ["clip", "aim", "aim", "clip"]
    assert (turns[0].code_turn[-1], turns[3].code_turn[-1]) == (16068, -16068)
    assert port_manifest.moves["p3_7_14"].pick == [
        (0, 63, "p3_7_14_a0"),
        (64, 127, "p3_7_14_a1"),
        (128, 191, "p3_7_14_a2"),
        (192, 255, "p3_7_14_a0"),
    ]
    assert [name for name, move in port_manifest.moves.items() if move.picker] == [
        "p3_2_19",
        "p3_7_14",
    ]


def test_brute_windows_lie_inside_their_spans(derived, data):
    port_manifest, _ = derived
    made = {name: move for name, move in port_manifest.moves.items() if name.startswith("p3_")}
    assert {
        name: (move.start, move.stop, move.length)
        for name, move in made.items()
        if move.start or move.stop
    } == {
        "p3_2_19_a0_3": (6, 0, None),
        "p3_2_19_a2_3": (6, 0, None),
        "p3_7_14_a1_2": (112, 0, 34),
        "p3_7_14_a2_2": (76, 0, 35),
    }
    assert {name: move.length for name, move in made.items() if move.length is not None} == {
        "p3_2_19_a0_2": 80,
        "p3_2_19_a2_2": 80,
        "p3_7_14_a0": 76,
        "p3_7_14_a1_2": 34,
        "p3_7_14_a2_2": 35,
    }
    for name, move in made.items():
        for attack in move.attacks:
            assert move.start <= attack.frame < attack.end <= (move.stop or 10_000), name


def test_brute_records_match_by_volume(data):
    port_manifest = brute()
    hits = p3hits.Walk.from_monster(
        data.p3rd, 23, data.p3rd.read(p3files.files(port_manifest.source).anim)
    ).hits
    matcher = own.Matcher(port_manifest, data, hits)
    got = {record: matcher.match(record) for record in (21, 28, 20, 27, 22, 19, 26)}
    assert {record: x.host for record, x in got.items()} == {
        21: 7,
        28: 8,
        20: 7,
        27: 8,
        22: 4,
        19: 15,
        26: None,
    }
    assert got[26].best == 25 and got[26].overlap == pytest.approx(0.12, abs=0.02)
    assert got[21].overlap == pytest.approx(0.49, abs=0.03) and not got[21].given


HOST_RECORDS = 107


def own_record(prepared: Prepared, record: int) -> int:
    """The attack id of donor `record`, one the port brings."""
    return HOST_RECORDS + prepared.brought.labels.index(records.record_label(record))


def test_every_attack_hits_with_the_donors_volumes(expanded, data):
    prepared, _ = expanded
    shares = own.volume_shares(prepared, data)
    assert len(shares) == 15 and min(share.overlap for share in shares) == pytest.approx(1.0)
    hosts = copy.deepcopy(prepared)
    for move in hosts.manifest.moves.values():
        for attack in move.attacks:
            attack.id = 7
    most = max(share.overlap for share in own.volume_shares(hosts, data))
    assert most == pytest.approx(0.53, abs=0.005), "the host's record 7, the closest to donor 20"


def test_brute_charge(expanded):
    port, _ = expanded
    port_manifest = port.manifest
    charge = port_manifest.moves["p3_7_13"]
    assert charge.clip == "charge" and windows(port_manifest, "p3_7_13") == [
        (own_record(port, 21), 135, 165),
        (own_record(port, 28), 138, 148),
    ]
    assert charge.steer == Steer(
        turn="hunter", rate=546, walls=False, window=(8, 40), hold="stands"
    )


def test_brute_rush_and_leap(expanded):
    port, found = expanded
    port_manifest = port.manifest
    claw, feet, slam, shock, stamp = (own_record(port, record) for record in (19, 26, 20, 27, 22))
    assert [port_manifest.moves[name].clip for name in ("p3_7_14_a0", "p3_7_14_a0_2")] == [
        "p3_59",
        "p3_60",
    ]
    assert windows(port_manifest, "p3_7_14_a0") == [(claw, 85, 145), (feet, 85, 145)]
    assert windows(port_manifest, "p3_7_14_a0_2") == [
        (claw, 0, 14),
        (feet, 0, 14),
        (slam, 94, 124),
        (shock, 96, 106),
    ]
    assert (
        port_manifest.moves["p3_7_14_a0"].steer.rate == 364
        and port_manifest.moves["p3_7_14_a0"].length == 76
    )
    assert (
        port_manifest.moves["p3_7_14_a0"].steer.walls
        and not port_manifest.moves["p3_7_14_a0_2"].steer.walls
    )
    assert windows(port_manifest, "p3_7_15") == [(stamp, 75, 100)]
    assert port_manifest.moves["p3_7_15"].steer == Steer(
        turn="hunter", rate=273, walls=False, window=(0, 20), hold="stands"
    )
    assert not [finding for finding in found if finding.code == "P3_OWN_ATTACK"]


def test_brute_hind_feet_get_a_record_of_their_own(expanded):
    prepared, found = expanded
    brought, attack = prepared.brought, own_record(prepared, 26)
    assert not prepared.manifest.attacks and not prepared.manifest.hitboxes
    record, fields = brought.records[attack - HOST_RECORDS], addresses.ATTACK_RECORD
    number = record[fields.VOLUME_SET]
    feet = [HitVolume(Image(raw, 0)) for raw in brought.sets[number - hit_tables.SETS]]
    assert sorted((box.bone, box.radius, box.capsule) for box in feet) == [
        (24, 130.0, False),
        (29, 130.0, False),
    ], "the donor's two volumes, on the port's joints"
    # power 25 scaled by the median of 1.0, 0.8, 0.67 and 0.42, the matched records' ratios; its
    # node is held from frame 76 to the clip's end
    levers = (fields.POWER, fields.KIND, fields.ACTIVE)
    assert [record[offset] for offset in levers] == [18, 2, 70]
    notes = [finding.message for finding in found if finding.code == "P3_OWN_RECORD"]
    assert len(notes) == len(brought.records) == 7, "every record that hurts"
    assert any(
        f"donor record 26 plays its own volumes (host 25: 0.12): attack {attack} on set "
        f"{number} (2 volume(s) on joint(s) 24, 29), power 18" in note
        for note in notes
    )


def test_brute_pairs_without_attacks(derived):
    port_manifest, _ = derived
    chains = {
        name: sequence.chain(port_manifest, name)
        for name in ("p3_1_15", "p3_2_20", "p3_2_23", "p3_2_19_a0", "p3_2_19_a2")
    }
    assert not any(port_manifest.moves[step].attacks for steps in chains.values() for step in steps)
    clips = [
        [port_manifest.clips[port_manifest.moves[step].clip].source for step in chains[name]]
        for name in ("p3_2_19_a0", "p3_2_19_a2")
    ]
    assert clips == [[32, 107, 108], [31, 110, 111]]


def test_a_port_derived_again_walks_nothing(data):
    first = own.expand(brute(), data)
    with patch.object(p3hits.Walk, "_run", side_effect=AssertionError("walked again")):
        assert own.expand(brute(), data) == first


def test_an_attacks_override_beats_the_match(data):
    port_manifest = brute()
    assert port_manifest.brain is not None
    port_manifest.brain.attacks["26"] = 25
    prepared, found = own.expand(port_manifest, data)
    out = prepared.manifest
    assert [attack.id for attack in out.moves["p3_7_14_a0"].attacks] == [
        own_record(prepared, 19),
        25,
    ]
    codes = {finding.code for finding in found if "record 26 " in finding.message}
    assert not codes & {"P3_OWN_ATTACK", "P3_OWN_RECORD"}
    assert prepared.brought is not None and "donor 26" not in prepared.brought.labels


def test_slots_follow_the_expanded_manifest(derived):
    port_manifest, _ = derived
    slots = moves.slots(port_manifest)
    assert len(slots) == len([name for name, move in port_manifest.moves.items() if move.played])
    assert slots["p3_7_13"] == sorted(slots).index("p3_7_13")


def zinogre(pairs: list[tuple[int, int]]) -> manifest.Manifest:
    """The Zinogre port with a `[brain]` of its own, every pair `own`."""
    port_manifest = manifest.load(PORTS / "zinogre.toml")
    port_manifest.brain = manifest.Brain(
        40, "base_3", "base_12", pairs={f"{main},{sub}": "own" for main, sub in pairs}
    )
    port_manifest.deviations.clear()
    return port_manifest


def test_zinogre_derives_without_an_error(data):
    clips = data.p3rd.read(p3files.files(manifest.Source(5339)).anim)
    walk = p3hits.Walk.from_monster(data.p3rd, 40, clips)
    keys = [key for key, pair_plan in walk.moveset.pairs.items() if pair_plan.attacks][:8]
    prepared, found = own.expand(zinogre(keys), data)
    port_manifest = prepared.manifest
    assert not [finding for finding in found if finding.level == "error"]
    manifest.check(port_manifest)
    made = [move for name, move in port_manifest.moves.items() if name.startswith("p3_")]
    assert len(made) >= len(keys) and sum(len(move.attacks) for move in made) >= len(keys)


HURTING = [(7, 2), (7, 3), (7, 8), (7, 9), (7, 15), (7, 40), (7, 162), (7, 163)]
"""Zinogre's pairs that play `RECORDS`."""
RECORDS = [4, 7, 17, 18, 22, 23, 35, 36, 37]
"""Donor records no Tigrex record matches, or a third of one at most."""


def test_zinogre_records_are_the_ports(data):
    prepared, found = own.expand(zinogre(HURTING), data)
    port_manifest, brought = prepared.manifest, prepared.brought
    assert not [
        finding for finding in found if finding.level == "error" or finding.code == "P3_OWN_ATTACK"
    ]
    assert brought is not None
    assert sorted(records.labelled_record(label) or 0 for label in brought.labels) == RECORDS
    assert len([finding for finding in found if finding.code == "P3_OWN_RECORD"]) == len(RECORDS)
    assert [attack.id for attack in port_manifest.attacks] == [6, 31], "its own [[attack]] levers"
    played = {attack.id for move in port_manifest.moves.values() for attack in move.attacks}
    assert {*range(HOST_RECORDS, HOST_RECORDS + len(RECORDS))} <= played
    kinds = [record[addresses.ATTACK_RECORD.KIND] for record in brought.records]
    assert sorted(kinds) == [1] + [2] * 8, "record 18 is the one weak hit"
    manifest.check(port_manifest)


def test_a_pair_the_donor_lacks_stops_the_build(data):
    port_manifest = brute()
    assert port_manifest.brain is not None
    port_manifest.brain.pairs["9,99"] = manifest.OWN
    prepared, found = own.expand(port_manifest, data)
    out = prepared.manifest
    assert [finding.code for finding in found if finding.level == "error"] == ["P3_OWN_NOCLIPS"]
    with pytest.raises(manifest.ManifestError, match="P3_OWN_NOCLIPS"):
        own.expanded(port_manifest, data)
    assert "p3_9_99" not in out.moves


def test_how_far_past_its_target_a_sequence_ends():
    """What plays once a move has gone the way to it, cut and all; not the way itself."""
    near = steering.Near((), -100, covers=True)
    port_manifest = manifest.loads(TEXT)
    port_manifest.clips = {
        "run": manifest.Clip(source=1),
        "stop": manifest.Clip(source=2, start=10, frames=30),
    }
    port_manifest.moves = {
        "start": manifest.Move(clip="stop", after="run"),
        "run": manifest.Move(clip="run", near=near, after="stop"),
        "stop": manifest.Move(clip="stop", start=5, stop=25, after="end"),
        "end": manifest.Move(clip="stop"),
    }
    ahead = tuple(float(frame * 10) for frame in range(41))
    lengths = {clip: Length(40.0, ways=((), ahead)) for clip in (1, 2)}
    walk = SimpleNamespace(lengths=lengths)
    assert own._past(port_manifest, "start", walk) == -100 + 200 + 300
    assert own._past(port_manifest, "end", walk) == 0
