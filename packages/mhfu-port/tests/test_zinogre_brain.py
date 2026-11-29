# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Zinogre's MHP3rd script spliced into em75 by ports/zinogre.toml's `[brain]`, and the tables
and moves module that go with it. Needs both games' files."""

import copy
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu import addresses, steering
from mhfu_ai_script import brainfile, build, draw, edit, ir
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.budget import LIMIT
from mhfu_port import behaviour, fk, manifest, moves, sequence
from mhfu_port import build as builds
from mhfu_port.brain import charge, fatigue, own, p3, p3ops, splice
from mhfu_port.build import build as build_port
from mhfu_port.cli import main
from mhfu_port.cli.splice import routines
from mhfu_port.data import Data
from mhfu_port.lua_modules import write
from mhfu_port.model import ANIMATION, SKELETON
from mhp_formats import fu
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

PORT = Path(__file__).parents[3] / "ports" / "zinogre.toml"
OWN = addresses.OWN_MOVE_MAIN
KEPT = {f"b{index}" for index in [*range(1, 7), *range(12, 22), 36]}
"""The hand-built rules that stay: the lunge's skids, the notice, the combat flag, the part breaks
and the roar signal."""


@pytest.fixture(scope="module")
def zinogre(data: Data) -> SimpleNamespace:
    """The donor, the host row, the manifest with its derived moves and the helpers' tables."""
    port_manifest, derived = own.expand(manifest.load(PORT), data)
    assert port_manifest.brain is not None
    charge_table, said = charge.table(port_manifest, data)
    return SimpleNamespace(
        donor=p3.lift(data.p3rd, port_manifest.brain.donor, port_manifest.brain.slot),
        host=build.lift_row(data.mhfu, 75, 75),
        overlay=data.mhfu.species_overlay(75),
        survey=script_vars.survey(build.lift_row(data.mhfu, 75, 75), data.mhfu.species_overlay(75)),
        manifest=port_manifest,
        derived=derived,
        slots=moves.slots(port_manifest),
        charge=charge_table,
        said=said,
    )


def splice_of(z: SimpleNamespace, port_brain: manifest.Brain):
    named = z.charge.named if z.charge is not None else ()
    picks, combos = moves.picks(z.manifest), moves.combo_ids(z.manifest)
    splice_result = splice.splice(
        z.donor, z.host, port_brain, z.survey, z.slots, z.overlay, named, picks, combos
    )
    return splice_result, build.Built.from_lift(z.host, splice_result.edits)


def codes(found: Sequence[object]) -> Counter[str]:
    return Counter(f"{finding.level} {finding.code}" for finding in found)  # type: ignore[attr-defined]


def test_the_manifest_carries_its_brain(zinogre):
    port_manifest = zinogre.manifest
    port_brain = port_manifest.brain
    assert (
        port_brain.donor,
        port_brain.splice,
        port_brain.entry,
        port_brain.fatigue,
        port_brain.charge,
    ) == (40, "base_3", "base_3", True, True)
    assert port_brain.when == {"if_target_set": True, "if_target_state": True}
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    assert (
        len(port_brain.pairs) == 107
        and len(port_brain.derived()) == len(own.pairs(port_brain)) == 91
    )


def test_a_donor_pair_plays_the_authored_move_where_it_is_the_donors(zinogre):
    port_brain = zinogre.manifest.brain
    assert port_brain.targets((1, 16)) == ["charge_up"] and port_brain.targets((1, 15)) == [
        "p3_1_15"
    ]
    assert port_brain.targets((1, 2)) == ["break_howl"]
    assert [port_brain.targets(pair) for pair in [(2, 3), (2, 4)]] == [["dash_stop"], ["dash"]]
    assert [port_brain.targets((7, 29)), port_brain.targets((7, 30))] == [
        ["p3_7_29", "dash"],
        ["p3_7_30", "dash"],
    ]
    assert zinogre.manifest.moves["dash"].after is None


def test_a_wrapper_turns_and_plays_the_move_of_the_pair_it_leads_to(zinogre):
    port_brain = zinogre.manifest.brain
    assert port_brain.targets((7, 23)) == ["p3_7_23", "p3_7_0"] and port_brain.targets((7, 0)) == [
        "p3_7_0"
    ]
    assert port_brain.targets((7, 110)) == ["p3_7_110", "p3_7_109"] and port_brain.targets(
        (7, 109)
    ) == ["p3_7_109"]
    twins = [port_brain.targets((2, 11)), port_brain.targets((7, 5))]
    assert twins == [["p3_2_10"], ["p3_7_4"]]
    assert set(port_brain.derived().values()) >= {
        (7, 0),
        (7, 109),
        (2, 10),
        (7, 4),
        (1, 4),
        (7, 13),
    }
    assert (
        port_brain.shared() <= set(port_brain.derived().values()) and (7, 0) in port_brain.shared()
    )
    assert (7, 13) in port_brain.shared() and port_brain.targets((7, 38)) == ["p3_7_38", "p3_7_13"]


WALKS = {
    (2, 12): "p3_2_12",
    (2, 13): "p3_2_12",
    (2, 14): "p3_2_12",
    (2, 16): "p3_2_16",
    (2, 17): "p3_2_17",
    (2, 21): "p3_2_21",
    (2, 23): "p3_2_23",
    (2, 24): "p3_2_23",
    (2, 25): "p3_2_23",
}
"""The donor pairs that walk, with the move each plays (the host's (1, 0) parked live: D1)."""


def test_the_walks_play_own_moves_not_the_host_pair_1_0(zinogre):
    port_brain = zinogre.manifest.brain
    assert not [
        key for key in port_brain.pairs if (1, 0) in port_brain.targets(manifest.pair_of(key))
    ]
    assert {pair: port_brain.targets(pair) for pair in WALKS} == {
        pair: [name] for pair, name in WALKS.items()
    }


def chain_of(port_manifest: manifest.Manifest, name: str) -> list[tuple[object, ...]]:
    """What a derived move plays, step by step: clip, attacks, steer, length, start, stop."""
    out = []
    move: manifest.Move | None = port_manifest.moves[name]
    while move is not None:
        clip = port_manifest.clips[move.clip].source if move.clip else move.anim
        attacks = tuple((attack.id, attack.frame, attack.end) for attack in move.attacks)
        out.append((clip, attacks, move.steer, move.length, move.start, move.stop))
        move = port_manifest.moves[move.after] if move.after else None
    return out


LATE_ENDING_STEPS = {"p3_7_17_3": 42, "p3_7_17_5": 24}
"""The steps that ended on a frame past their attack, live D2: `length` in AI frames stopped
them at cursor 54 of the 56 the attack needs. (7, 19)'s are the same moves."""


def test_the_d2_steps_start_where_the_donor_did_and_stop_past_their_attack(zinogre):
    for name, start in LATE_ENDING_STEPS.items():
        move = zinogre.manifest.moves[name]
        (attack,) = move.attacks
        assert (move.start, move.length) == (start, None), name
        assert attack.frame <= attack.end <= move.stop and move.stop > attack.frame, name


def test_every_derived_window_lies_inside_its_move_s_frames(zinogre, module_text):
    _, built = module_text
    made = {
        name: move
        for name, move in zinogre.manifest.moves.items()
        if name.startswith("p3_") and move.played
    }
    assert sum(bool(move.start) for move in made.values()) == 26
    assert sum(bool(move.stop) for move in made.values()) == 44
    assert sum(move.length is not None for move in made.values()) == 2
    for name, move in made.items():
        frames = built.layout.frames[moves.entry(zinogre.manifest, name, built.layout)]
        assert move.start < frames and move.stop <= frames, name
        assert not (move.stop and move.length is not None), name
        for attack in move.attacks:
            assert move.start <= attack.frame < attack.end <= (move.stop or frames), name


def air_clips(port_manifest: manifest.Manifest) -> dict[int, manifest.Clip]:
    """The lifted copies of jumps, by the donor clip they copy."""
    return {
        clip.source: clip
        for clip in port_manifest.clips.values()
        if clip.lift is not None and clip.source is not None
    }


def test_the_jumps_are_lifted_copies_in_entries_nothing_else_holds(zinogre, data):
    port_manifest = zinogre.manifest
    air = air_clips(port_manifest)
    assert {source: max(air_clip.lift) for source, air_clip in air.items()} == pytest.approx(
        {225: 644, 209: 300}, rel=0.01
    )
    lay = builds.layout(
        port_manifest, builds.donor(port_manifest, data), builds.host(port_manifest, data)
    )
    assert not lay.unplaced
    for source, air_clip in air.items():
        assert lay.entries[air_clip.slot] == source and lay.cuts[air_clip.slot] == air_clip.cut
        assert lay.lifts[air_clip.slot] == tuple(air_clip.lift) and air_clip.slot not in lay.partial
        assert lay.ids[source] != air_clip.slot, "the whole clip keeps its own entry"
    assert sum(move.played for move in port_manifest.moves.values()) <= manifest.OWN_MOVES


def test_the_air_roll_flies_and_lunges_as_the_donor_does(zinogre):
    port_manifest = zinogre.manifest
    roll = port_manifest.moves["p3_7_22_2"]
    assert (port_manifest.clips[roll.clip].source, roll.length, roll.start) == (225, None, 0)
    assert (roll.stop, roll.steer.walls) == (39, False), "the fall past rest is the landing's"
    assert roll.travel[-1] == pytest.approx((120, 852), rel=0.01)
    assert roll.lunge == steering.Lunge((0, 32), 400.0, 1800.0, -700.0, 1800.0)
    assert [port_manifest.moves[name].clip for name in sequence.chain(port_manifest, "p3_7_22")][
        1
    ] == roll.clip


def test_the_stamp_waits_16_or_39_frames_and_hops_for_18(zinogre):
    port_manifest = zinogre.manifest
    short, long = port_manifest.moves["p3_7_21"], port_manifest.moves[manifest.own_name((7, 86))]
    assert (short.start, short.stop, long.start, long.stop) == (
        46,
        78,
        0,
        78,
    )  # 16 and 39 AI frames
    hop = port_manifest.moves[short.after]
    assert (port_manifest.clips[hop.clip].source, hop.length, hop.stop) == (209, None, 36)
    assert not hop.steer.walls
    assert hop.travel[-1] == pytest.approx((83, 1401), rel=0.01, abs=1)


def test_a_step_no_test_ended_stops_where_the_walks_cursor_was(zinogre):
    """Clip 25 has 118 frames; the donor leaves it at 60. 30 AI frames stopped it at 54 live,
    the blend having held the cursor."""
    port_manifest = zinogre.manifest
    back = port_manifest.moves["p3_7_33"]
    assert (port_manifest.clips[back.clip].source, back.start, back.stop, back.length) == (
        25,
        0,
        60,
        None,
    )


def test_only_a_loop_is_cut_by_length(zinogre, data):
    donor_info = builds.donor(zinogre.manifest, data)
    cut = [
        name
        for name, move in zinogre.manifest.moves.items()
        if name.startswith("p3_") and move.length is not None
    ]
    assert cut and all(
        donor_info.clips[zinogre.manifest.clips[zinogre.manifest.moves[name].clip].source].loop
        for name in cut
    )


def test_every_hunter_turn_has_the_donors_rate(zinogre):
    hunters = {
        name: move.steer.rate
        for name, move in zinogre.manifest.moves.items()
        if name.startswith("p3_") and move.steer.turn == "hunter"
    }
    assert hunters and None not in hunters.values()
    assert [hunters[name] for name in ("p3_7_12", "p3_7_86", "p3_7_89", "p3_7_150")] == [
        546,
        728,
        1365,
        1001,
    ]


def test_the_sidesteps_travel_across_their_window_and_turn_half_way(zinogre):
    port_manifest = zinogre.manifest
    left, right = port_manifest.moves["p3_2_16"], port_manifest.moves["p3_2_17"]
    assert left.travel[-1] == (-257.0, -525.0) and right.travel[-1] == (192.0, -525.0)
    assert left.steer == manifest.Steer(turn="fixed", angle=-180.0, walls=False, window=(40, 160))
    assert right.steer.angle == 180.0 and left.length is None


def test_the_built_clips_carry_the_jumps_height_on_joint_0(zinogre, module_text):
    _, built = module_text
    pac = Pac.from_bytes(built.pac)
    anim = fu.Anim.from_bytes(pac.entries[ANIMATION])
    skeleton = Skeleton.from_bytes(pac.entries[SKELETON])
    for source, peak in {225: 644, 209: 300}.items():
        air_clip = air_clips(zinogre.manifest)[source]
        clip = fk.rig_clip(anim, air_clip.slot, skeleton)
        assert clip is not None
        (height,) = [channel for channel in clip.tracks[0].channels if channel.bit == 0x80]
        assert max(keyframe.value for keyframe in height.keyframes) / 16 == pytest.approx(
            peak, rel=0.01
        )


HANDS = {
    "p3_7_4": [212, 213, 209, 210],
    "p3_7_12": [203, 200, 257, 253],
    "p3_7_13": [204, 253, 258, 200],
    "p3_7_14": [32, 34, 221, 222, 223],
    "p3_7_16": [30, 34, 221, 222, 223],
    "p3_7_33": [25, 27, 225, 226],
    "p3_7_65": [237],
    "p3_7_67": [227, 230, 27, 225, 226],
    "p3_7_68": [202, 253, 258, 200, 257, 253],
    "p3_7_69": [201, 200, 257, 253, 258, 200],
    "p3_7_99": [231, 235, 212, 213, 209, 210],
    "p3_7_100": [213, 209, 210, 212, 213, 209, 210],
}
"""The donor clips each head whose handler hands over plays, in order, across the pairs."""


def test_the_chains_play_the_donor_s_clips_across_its_hand_overs(zinogre):
    port_manifest = zinogre.manifest
    for head, clips in HANDS.items():
        steps = sequence.chain(port_manifest, head)
        assert [
            port_manifest.clips[port_manifest.moves[name].clip].id for name in steps
        ] == clips, head
    assert not [name for name in ("p3_7_237", "p3_7_5") if name in port_manifest.moves], (
        "twins are the kept move"
    )


def test_every_hand_over_is_followed_but_to_the_pair_with_no_clip(zinogre):
    (finding,) = [finding for finding in zinogre.derived if finding.code == "P3_OWN_NEXT"]
    assert (
        finding.where == "p3_7_65" and "pair 8,0, which the port does not play" in finding.message
    )
    assert zinogre.manifest.moves["p3_7_65"].after is None


def test_equal_tails_are_one_move(zinogre):
    port_manifest = zinogre.manifest
    assert sequence.chain(port_manifest, "p3_7_14")[-3:] == ["p3_7_0", "p3_7_0_2", "p3_7_0_3"]
    assert (
        port_manifest.moves["p3_7_16"].after == "p3_7_14_2" == port_manifest.moves["p3_7_14"].after
    )
    assert (
        port_manifest.moves["p3_7_19"].after == "p3_7_17_2" == port_manifest.moves["p3_7_17"].after
    )
    assert "p3_7_19_3" not in port_manifest.moves
    assert {"p3_1_6", "p3_1_15", "p3_1_17"} <= set(port_manifest.moves), "named moves stay apart"
    assert all(
        finding.where in port_manifest.moves
        for finding in zinogre.derived
        if finding.where and finding.where.startswith("p3_")
    )


LEADS = {
    "7,219": "p3_7_70",
    "7,220": "p3_7_71",
    "7,222": "p3_7_81",
    "7,223": "p3_7_82",
    "7,229": "p3_7_118",
    "7,230": "p3_7_119",
}
"""The pairs the turn wrappers (7, 72), (7, 73), (7, 83), (7, 84), (7, 120), (7, 121) lead to, with
the move each plays."""


def test_the_pairs_that_share_a_move_derive_the_same_one(zinogre, data):
    """A pair that names its twin's move would derive that very move itself, and the wrappers play
    the moves of twins of the pairs they lead to."""
    port_brain = zinogre.manifest.brain
    twins = {
        key: value
        for key, value in port_brain.pairs.items()
        if isinstance(value, str) and value in port_brain.derived()
    }
    assert len(twins) == 11
    twins |= LEADS
    apart = manifest.load(PORT)
    apart.brain.pairs |= {key: manifest.OWN for key in twins}
    again, _ = own.expand(apart, data)
    for key, first in twins.items():
        name = manifest.own_name(manifest.pair_of(key))
        if again.moves[first].picker:  # a pair a chain hands over to is one move: no picker
            assert not again.moves[name].picker, key
            continue
        assert chain_of(again, name) == chain_of(again, first), key


def test_the_wrappers_play_the_moves_of_the_twins_they_lead_to(zinogre):
    port_brain = zinogre.manifest.brain
    wrappers = {72: 70, 73: 71, 83: 81, 84: 82, 120: 118, 121: 119}
    assert {wrapper: port_brain.targets((7, wrapper)) for wrapper in wrappers} == {
        wrapper: [manifest.own_name((7, wrapper)), manifest.own_name((7, twin))]
        for wrapper, twin in wrappers.items()
    }
    assert all(port_brain.pairs[f"7,{twin}"] == manifest.OWN for twin in wrappers.values())


def test_what_fought_the_brain_is_gone(zinogre):
    port_manifest = zinogre.manifest
    assert not [name for name, move in port_manifest.moves.items() if move.claim is not None]
    assert set(port_manifest.behaviour.blocks) == KEPT
    assert not {"flinches", "in_combat"} - set(
        behaviour.vars(port_manifest)
    ) or "flinches" not in behaviour.vars(port_manifest)
    plays = {played for blk in port_manifest.behaviour.blocks.values() for played in blk.play}
    assert plays == {
        "lunge_stop",
        "notice_howl",
        "flinch_head",
        "topple_left",
        "topple_right",
        "break_howl",
    }
    assert port_manifest.moves["topple_left_3"].after == "stamp" and "stamp" in port_manifest.moves


def test_zinogre_splices_into_em75(zinogre):
    splice_result, built = splice_of(zinogre, zinogre.manifest.brain)
    assert not [finding for finding in splice_result.findings if finding.level == "error"], (
        splice_result.findings
    )
    assert built.ok, built.findings
    assert built.budget.worst is not None and built.budget.worst.count <= min(LIMIT, 150)
    grown = len(built.image.data) - (built.lift.end - built.lift.base)
    assert 8000 < grown < 17000 and 50 <= len(splice_result.routines) <= 65
    got = codes(splice_result.findings)
    assert got["info P3_SPLIT"] == 10 and got["warning P3_FOLDED"] == 3
    assert got["info P3_HISTORY"] == 1 and got["warning P3_APPROX"] == 1
    assert not got["warning P3_PAIR_UNUSED"] and not got["warning P3_WHEN_IGNORED"]
    assert {key for key in got if key.startswith(("error", "warning"))} == {
        "warning P3_FOLDED",
        "warning P3_APPROX",
    }
    folded = " ".join(
        finding.message for finding in splice_result.findings if finding.code == "P3_FOLDED"
    )
    assert "switch_global_540 taken as answer 2" in folded
    assert "switch_query 2 taken as answer 0" in folded and "switch_query 0" not in folded


def inner_of(arm: ir.Arm) -> ir.Block | None:
    """The random an arm opens with."""
    first = arm.body[0] if arm.body else None
    return first if isinstance(first, ir.Block) and first.opcode.name == "random" else None


def reached(outer: ir.Block) -> int:
    """How many leaf arms of a split random some draw of the 32 takes."""
    hit = set()
    for roll in range(draw.DRAW):
        taken = draw.take(draw.weights(outer) or [], roll)
        inner = inner_of(outer.arms[taken])
        hit.add((taken, None if inner is None else draw.take(draw.weights(inner) or [], roll)))
    return len(hit)


def test_zinogre_splits_reach_every_donor_arm(zinogre):
    splice_result, built = splice_of(zinogre, zinogre.manifest.brain)
    nodes = [
        node
        for insert in splice_result.edits.inserts.values()
        for node in edit.everything(insert.nodes)
    ]
    nodes += [
        node
        for routine in splice_result.edits.routines.values()
        for node in edit.everything(routine)
    ]
    outers = [
        node
        for node in nodes
        if isinstance(node, ir.Block)
        and node.opcode.name == "random"
        and any(map(inner_of, node.arms))
    ]
    live = sorted(
        int(finding.message.split()[2])
        for finding in splice_result.findings
        if finding.code == "P3_SPLIT"
    )
    assert len(live) == len(outers) == 10
    assert sorted(reached(outer) for outer in outers) == live
    got = codes(built.findings)
    assert built.ok and got["warning CORRELATED_DRAW"] == 15 and not got["warning ARM_UNREACHABLE"]


def queries(built: build.Built) -> Counter[int]:
    return Counter(
        node.args["arg"]
        for routine in built.program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Block) and node.opcode.name == "switch_query"
    )


def test_zinogre_keeps_the_charge_queries(zinogre):
    _, built = splice_of(zinogre, zinogre.manifest.brain)
    got = queries(built)
    assert set(got) == {0, 6} and got[0] > 100 and got[6] > 70


def test_zinogre_reads_tired_from_gauge_a(zinogre):
    _, built = splice_of(zinogre, zinogre.manifest.brain)
    tests = [
        node
        for routine in built.program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Block)
    ]
    assert any(node.opcode.name == "if_gauge_a_low" for node in tests)
    assert not any(node.opcode.name in ("if_tired", "if_stamina_low") for node in tests)


def test_zinogre_walks_enter_their_own_moves(zinogre):
    splice_result, _ = splice_of(zinogre, zinogre.manifest.brain)
    for pair, name in WALKS.items():
        assert splice_result.uses[pair, name] > 0 and not [
            target
            for (used_pair, target) in splice_result.uses
            if used_pair == pair and target != name
        ]
    nodes = [
        node
        for insert in splice_result.edits.inserts.values()
        for node in edit.everything(insert.nodes)
    ]
    nodes += [
        node
        for routine in splice_result.edits.routines.values()
        for node in edit.everything(routine)
    ]
    pairs = {
        (node.args["main"], node.args["sub"])
        for node in nodes
        if isinstance(node, ir.Insn) and node.opcode.name == "enter"
    }
    assert (1, 0) not in pairs and set(WALKS.values()) <= set(splice_result.slots)


def test_zinogre_enters_its_own_moves(zinogre):
    splice_result, built = splice_of(zinogre, zinogre.manifest.brain)
    own_enters = {
        node.args["sub"]
        for routine in built.program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Insn) and node.opcode.name == "enter" and node.args["main"] == OWN
    }
    ids = set(moves.combo_ids(zinogre.manifest).values())
    assert own_enters & ids, "the wrappers enter combos"
    assert own_enters - ids <= {
        zinogre.slots[target] for _, target in splice_result.uses if isinstance(target, str)
    }
    assert {target for _, target in splice_result.uses if isinstance(target, str)} <= set(
        zinogre.slots
    )
    assert {"p3_7_0", "p3_7_12", "p3_1_19", "charge_up", "dash", "break_howl"} <= set(
        splice_result.slots
    )


def test_zinogre_without_the_charge_helper_is_never_charged(zinogre):
    plain = copy.deepcopy(zinogre.manifest.brain)
    plain.charge = False
    splice_result, built = splice_of(zinogre, plain)
    assert built.ok and not queries(built)
    assert not [finding for finding in splice_result.findings if finding.level == "error"]
    folded = Counter(
        finding.message.split(" taken")[0]
        for finding in splice_result.findings
        if finding.code == "P3_FOLDED"
    )
    assert folded == {
        "if_target_set": 1,
        "switch_query 0": 4,
        "switch_query 2": 1,
        "switch_query 6": 2,
    }
    assert len(splice_result.routines) < 40  # the charged picker and what only it calls are gone


def expanded(brain_: p3.Brain, nodes: Sequence[p3.Node]) -> list[tuple[int, int]]:
    """The pairs a routine enters, with each call replaced by its routine's."""
    out: list[tuple[int, int]] = []
    for node in p3.walk(nodes):
        if isinstance(node, p3.Insn) and node.opcode.name == "enter":
            out.append((node.args["main"], node.args["sub"]))
        elif isinstance(node, p3.Insn) and node.opcode.name == "call":
            name = brain_.entry(p3ops.CALL, node.args["routine"])
            assert name is not None
            out += expanded(brain_, brain_.routines[name].body)
    return out


def enters_of(z: SimpleNamespace, targets: Sequence[manifest.Target]) -> list[tuple[int, int]]:
    """The enters a pair's targets come to: a host pair as it is, an own move by its slot, a
    picker one a variant, or one of the combo of the variant and the own move that follows it."""
    ids = moves.combo_ids(z.manifest)
    out: list[tuple[int, int]] = []
    index = 0
    while index < len(targets):
        target = targets[index]
        if isinstance(target, tuple):
            out.append(target)
        elif z.manifest.moves[target].picker:
            variants = [variant for _, _, variant in z.manifest.moves[target].pick]
            then = targets[index + 1] if index + 1 < len(targets) else None
            if isinstance(then, str) and all((variant, then) in ids for variant in variants):
                out += [(OWN, ids[variant, then]) for variant in variants]
                index += 1
            else:
                out += [(OWN, z.slots[variant]) for variant in variants]
        else:
            out.append((OWN, z.slots[target]))
        index += 1
    return out


def test_zinogre_turns_then_moves(zinogre):
    port_brain = zinogre.manifest.brain
    splice_result, _ = splice_of(zinogre, port_brain)
    turned = [
        manifest.pair_of(key)
        for key in port_brain.pairs
        if len(port_brain.targets(manifest.pair_of(key))) == 2
    ]
    assert len(turned) == 38
    shared = {variant for _, _, variant in zinogre.manifest.moves["p3_7_23"].pick}
    assert len(shared) == 4 and shared <= set(zinogre.slots)
    for pair in turned:
        picker, move = port_brain.targets(pair)
        assert picker == manifest.own_name(pair) and zinogre.manifest.moves[picker].picker
        assert {variant for _, _, variant in zinogre.manifest.moves[picker].pick} == shared
        assert splice_result.uses[pair, move] > 0 and splice_result.uses[pair, move] % 4 == 0
        assert {splice_result.uses[pair, variant] for variant in shared} == {
            splice_result.uses[pair, move] // 4
        }
    for label, name in splice_result.routines.items():
        got = Counter(
            (node.args["main"], node.args["sub"])
            for node in ir.walk(splice_result.edits.routines[label])
            if isinstance(node, ir.Insn) and node.opcode.name == "enter"
        )
        want: Counter[tuple[int, int]] = Counter()
        for pair in expanded(zinogre.donor, zinogre.donor.routines[name].body):
            for sub in enters_of(zinogre, port_brain.targets(pair)):
                want[sub] += 1
        assert got == want, label


def test_the_turns_in_place_aim_along_the_curves_of_90_and_180_degrees(zinogre):
    port_manifest = zinogre.manifest
    names = [f"p3_2_26_a{index}" for index in range(4)]
    assert [port_manifest.moves["p3_2_26"].pick[index][2] for index in range(4)] == names
    assert [port_manifest.clips[port_manifest.moves[name].clip].source for name in names] == [
        9,
        38,
        37,
        8,
    ]
    assert [port_manifest.moves[name].steer.turn for name in names] == ["aim"] * 4
    assert [port_manifest.moves[name].code_turn[-1] for name in names] == [
        0x4000,
        0x7FFF,
        -0x7FFF,
        -0x4000,
    ]
    assert [(low, high) for low, high, _ in port_manifest.moves["p3_2_26"].pick] == [
        (0, 63),
        (64, 127),
        (128, 191),
        (192, 255),
    ]
    sides = [port_manifest.moves[name] for name in ("p3_1_1_a0", "p3_1_1_a1")]
    assert [port_manifest.clips[move.clip].source for move in sides] == [11, 39]
    assert [(move.steer.turn, round(move.steer.angle or 0)) for move in sides] == [
        ("fixed", 20),
        ("fixed", -20),
    ]
    sidestep = [port_manifest.moves[name] for name in ("p3_2_5", "p3_2_6")]
    assert [move.steer.angle for move in sidestep] == [-90.0, 90.0]
    assert all(move.steer.window == (30, 100) and move.travel for move in sidestep)


def test_the_wrappers_share_four_variants_that_stop_where_the_donor_hands_over(zinogre):
    port_manifest = zinogre.manifest
    arcs = [(low, high) for low, high, _ in port_manifest.moves["p3_7_23"].pick]
    assert arcs == [(0, 85), (86, 127), (128, 170), (171, 255)]
    first = [variant for _, _, variant in port_manifest.moves["p3_7_23"].pick]
    assert first == [f"p3_7_23_a{index}" for index in range(4)]
    assert all(
        port_manifest.moves[name].pick == port_manifest.moves["p3_7_23"].pick
        for name in ("p3_7_24", "p3_7_120")
    )
    assert [port_manifest.clips[port_manifest.moves[variant].clip].source for variant in first] == [
        9,
        38,
        37,
        8,
    ]
    assert [
        (port_manifest.moves[variant].stop, port_manifest.moves[variant].aim_out)
        for variant in first
    ] == [
        (52, 6),
        (62, 10),
        (62, 10),
        (52, 6),
    ]
    assert all(
        port_manifest.moves[variant].steer.turn == "clip"
        and port_manifest.moves[variant].after is None
        for variant in first
    )
    assert not [name for name in port_manifest.moves if name.startswith("p3_7_24_a")], (
        "twins are the kept variants"
    )


def test_the_spliced_wrapper_branches_on_the_arc_and_enters_a_combo_of_each_variant(zinogre):
    port_manifest = zinogre.manifest
    _, built = splice_of(zinogre, port_manifest.brain)
    text = "\n".join(routines(built))
    ids = [moves.combo_id(port_manifest, f"p3_7_23_a{index}", "p3_7_0") for index in range(4)]
    assert (
        all(combo_id is not None and combo_id >= moves.SLOTS for combo_id in ids)
        and len(set(ids)) == 4
    )
    for low, high in [(0, 85), (86, 127), (128, 170)]:
        assert f"if_target_in_arc {low} {high}" in text, (low, high)
    for combo_id in ids:
        assert f"enter {OWN} {combo_id} 0" in text, combo_id
    assert "enter 1 2 0" not in text, "the host's turn is no longer entered"


def test_the_module_the_check_and_the_ids_agree_on_the_variants_and_combos(zinogre, module_text):
    text, built = module_text
    port_manifest = zinogre.manifest
    assert not moves.problems(port_manifest, built.layout, moves.records(Data.find().mhfu, 75))
    slotted = moves.slots(port_manifest)
    assert len(slotted) == 137 and "p3_7_23" not in slotted and "p3_7_23_a0" in slotted
    assert "    p3_7_23 = " not in text and "    p3_7_23_a0 = " in text
    combos = [line for line in text.splitlines() if line.startswith("  combos = ")]
    (line,) = combos
    ids = line.count("{ ") - 1
    assert ids == len(moves.combos(port_manifest)) == 88 <= moves.COMBOS
    assert moves.combo_ids(port_manifest) == {
        combo: moves.combo_id(port_manifest, *combo) for combo in moves.combos(port_manifest)
    }
    first = moves.combos(port_manifest)[0]
    assert f'{{ {moves.SLOTS}, "{first[0]}", "{first[1]}" }}' in line
    held = moves.pools(port_manifest, built.layout)
    assert len(held.keys) <= moves.POOL and len(held.samples) <= moves.SAMPLE_POOL
    assert len(held.turns) <= moves.TURN_POOL and len(held.lunges) <= moves.LUNGES


def test_zinogre_brain_file_round_trip(zinogre, data, tmp_path):
    splice_result, built = splice_of(zinogre, zinogre.manifest.brain)
    brain_file = brainfile.new(75)
    brain_file.put(splice_result.edits)
    path = brainfile.save(brain_file, tmp_path / "em75.toml")
    again = build.compile(brainfile.load(path), data.mhfu, 75, lift=zinogre.host)
    assert again.id == built.id


def test_the_charge_table(zinogre):
    charge_table = zinogre.charge
    assert charge_table is not None
    assert charge_table.ups == {
        "p3_1_6": (10, 15, 15, 20),
        "p3_1_15": (25, 35, 40, 55),
        "charge_up": (40, 55, 65, 100),
        "p3_1_17": (55, 75, 100, 100),
        "p3_1_3": (50, 50, 50, 50),
        "p3_1_20": (50, 50, 50, 50),
    }
    assert charge_table.transform == "p3_1_4" and (
        charge_table.chip_gauge,
        charge_table.chip_durability,
    ) == (5, 5)
    assert (charge_table.cooldown_up, charge_table.cooldown_out) == (420, 900)
    assert charge_table.discharge == ((4, 16), (4, 29), (4, 30), (4, 31))
    assert zinogre.said == [], "every charge-up pair has its own move"


def test_the_fatigue_table(zinogre, data):
    fat, found = fatigue.table(zinogre.manifest, data)
    assert fat is not None and not [finding for finding in found if finding.level == "error"]
    assert fat.pairs[4, 16] == 200 and {"p3_7_12", "p3_7_94", "p3_7_85"} <= set(fat.own)


@pytest.fixture(scope="module")
def module_text(zinogre, data, tmp_path_factory):
    where = tmp_path_factory.mktemp("zinogre")
    port_manifest = zinogre.manifest  # built as the CLI does: after its own moves are derived
    built = build_port(port_manifest, data)
    write(port_manifest, built, where, data)
    return (where / moves.module_name(port_manifest)).read_text(), built


def test_the_moves_module_carries_fatigue_and_charge(module_text):
    text, _ = module_text
    lines = {line.split(" = ")[0].strip(): line for line in text.splitlines()}
    assert "fatigue" in lines and "calm = true" in lines["fatigue"]
    assert lines["charge"].strip() == (
        "charge = { ups = { charge_up = { 40, 55, 65, 100 }, p3_1_15 = { 25, 35, 40, 55 }, "
        "p3_1_17 = { 55, 75, 100, 100 }, p3_1_20 = { 50, 50, 50, 50 }, "
        "p3_1_3 = { 50, 50, 50, 50 }, p3_1_6 = { 10, 15, 15, 20 } }, "
        'transform = "p3_1_4", chip_gauge = 5, chip_durability = 5, cooldown_up = 420, '
        "cooldown_out = 900, discharge = { { 4, 16 }, { 4, 29 }, { 4, 30 }, { 4, 31 } } },"
    )


def test_the_own_moves_fit_the_framework(zinogre, module_text):
    """The slots and the pools the registry holds: sharing equal runs is what fits the port."""
    _, built = module_text
    names = [name for name, move in zinogre.manifest.moves.items() if move.played]
    held = moves.pools(zinogre.manifest, built.layout)
    assert len(names) == 137 and len(moves.combos(zinogre.manifest)) == 88
    assert (len(held.keys), len(held.samples), len(held.turns), len(held.lunges)) == (
        4711,
        1447,
        322,
        10,
    )
    assert not moves.problems(zinogre.manifest, built.layout, moves.records(Data.find().mhfu, 75))


def test_the_cli_splices_the_port(data, capsys):
    args = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["splice", str(PORT), *args]) == 0
    out = capsys.readouterr().out
    assert "routines added" in out and "worst run" in out
    assert "  charge: charge_up 40/55/65/100, p3_1_15 25/35/40/55, " in out
    assert "  pair 2,12 -> own p3_2_12 (slot " in out and "  pair 2,25 -> own p3_2_23 (slot " in out
    assert (
        "  pair 7,23 -> own p3_7_23_a0 (slot " in out and "  pair 7,23 -> own p3_7_0 (slot " in out
    )
    assert (
        "  pair 1,1 -> own p3_1_1_a0 (slot " in out
        and "  pair 2,26 -> own p3_2_26_a3 (slot " in out
    )
