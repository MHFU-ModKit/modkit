# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""From a brain file to a container: one build path, findings, and what an error blocks."""

import struct

import mhfu_ai_script as script
import pytest
from mhfu import addresses
from mhfu.em.intel import SpeciesIntel
from mhfu.files import EM_SPECIES
from mhfu_ai_script import asm, brainfile, build, edit, ir, lift, parse, stick
from mhfu_ai_script.build import Built
from mhfu_ai_script.check import node_of
from mhfu_ai_script.container import Head
from mhfu_ai_script.editset import Anchor, EditSet, Insert, set_args

ROW = 0x2A
N = int(addresses.AI_OVERLAY) + 0x1000  # the synthetic native region


def u32s(*words):
    return struct.pack(f"<{len(words)}I", *words)


NATIVE = (
    bytes.fromhex("0500010005000200ff00")  # r0: two enters and an end
    + bytes(6)
    + u32s(N, 0)  # base_l: r0 and an empty slot
    + u32s(N + 0x10, N + 0x10)  # h0 and h1
)


def program():
    def read(address):
        return NATIVE[address - N] if 0 <= address - N < len(NATIVE) else script.SENTINEL

    body, end = lift.routine(read, N, ROW)
    items = [
        ir.Routine("r0", body, NATIVE[end - N : 0x10], N),
        ir.Table("base_l", ["r0", None], N + 0x10),
        ir.Header("h0", ["base_l"], tuple(range(5)), N + 0x18),
        ir.Header("h1", ["base_l"], tuple(range(5, script.VARIANTS)), N + 0x1C),
    ]
    return ir.Program(ROW, N, items, N + len(NATIVE))


def after_first(ir_program, *nodes, key="u1"):
    """An edit set that puts `nodes` after r0's first instruction."""
    edit_set = EditSet.from_lift(ir_program)
    edit_set.inserts[key] = Insert(
        Anchor("after", ir_program.routines()[0].body[0].id), list(nodes)
    )
    return edit_set


def codes(built, level=None):
    return [finding.code for finding in built.findings if level in (None, finding.level)]


# ---- a synthetic row


def test_no_edits_build_the_native_container():
    ir_program = program()
    built = Built.from_lift(ir_program, EditSet.from_lift(ir_program))
    assert built.ok and built.findings == [] and built.program is ir_program
    assert built.container == stick.build(ir_program, asm.assemble(ir_program))
    assert built.image is not None and built.image.data == asm.assemble(ir_program).data
    assert built.id == Head.parse(built.container).id


def test_an_edit_builds_a_container_with_its_own_id():
    ir_program = program()
    built = Built.from_lift(ir_program, after_first(ir_program, edit.insn("enter", 3, 0, 0)))
    assert built.ok and codes(built) == []
    assert built.applied.touched == ("r0",)
    assert [node.id for node in built.program.nodes()][1] == "u1.0"
    assert built.container is not None and built.id == Head.parse(built.container).id
    assert built.container != Built.from_lift(ir_program, EditSet.from_lift(ir_program)).container
    assert built.lift is ir_program and len(built.edits.inserts) == 1


def test_the_same_edits_build_the_same_bytes():
    ir_program = program()
    one = Built.from_lift(ir_program, after_first(ir_program, parse.nodes("enter 3 0 0\n")[0]))
    two = Built.from_lift(ir_program, after_first(ir_program, edit.insn("enter", 3, 0, 0)))
    assert one.container == two.container and one.id == two.id
    other = Built.from_lift(ir_program, after_first(ir_program, edit.insn("enter", 3, 1, 0)))
    assert other.id != one.id


def test_an_error_leaves_no_container():
    ir_program = program()
    built = Built.from_lift(ir_program, after_first(ir_program, edit.insn("enter", 3, 0, 1)))
    assert not built.ok and codes(built, "error") == ["GATE_NONZERO"]
    assert built.container is None and built.id is None
    assert built.image is not None  # laid out, so a viewer can still follow it


def test_a_build_that_is_not_the_lifts_is_refused():
    ir_program = program()
    edit_set = after_first(ir_program, edit.insn("enter", 3, 0, 0))
    edit_set.build = "ab" * 20
    built = Built.from_lift(ir_program, edit_set)
    assert codes(built, "error") == ["DOC_BUILD"] and built.container is None
    assert built.program is ir_program
    other = EditSet(7, "")
    other.names["r0"] = "Top"
    assert codes(Built.from_lift(ir_program, other), "error") == ["DOC_BUILD"]


def test_a_label_nothing_names_stops_at_apply_and_assemble():
    ir_program = program()
    built = Built.from_lift(
        ir_program, after_first(ir_program, edit.insn("call", ir.Sym("nowhere")))
    )
    assert codes(built, "error") == ["DOC_ANCHOR", "ASSEMBLE"]
    assert built.image is None and built.container is None and built.id is None


def test_a_row_the_checks_find_nothing_in_has_no_check_cost():
    ir_program = program()
    edit_set = EditSet.from_lift(ir_program)
    edit_set.names["r0"] = "Top"  # a name changes no bytes
    built = Built.from_lift(ir_program, edit_set)
    assert built.program is ir_program and built.findings == []


def test_the_budget_is_made_when_asked_for():
    ir_program = program()
    built = Built.from_lift(ir_program, after_first(ir_program, edit.insn("enter", 3, 0, 0)))
    assert "budget" not in vars(built)
    worst = built.budget.worst
    assert worst is not None and 0 < worst.count < script.budget.LIMIT
    assert built.budget is built.budget


# ---- pairs from species intel


def intel(*pairs, static=True, census=False):
    """A species document with pairs `(main, sub, entered)`; entered None is unmeasured."""
    return SpeciesIntel(
        {
            "host_species": 75,
            "static": {"present": static},
            "census": {"present": census},
            "pairs": [
                {
                    "main": main,
                    "sub": sub,
                    "measured": None if entered is None else {"entered": entered},
                }
                for main, sub, entered in pairs
            ],
        }
    )


def pair_findings(species_intel, *pairs):
    ir_program = program()
    built = Built.from_lift(
        ir_program,
        after_first(ir_program, *(edit.insn("enter", main, sub, 0) for main, sub in pairs)),
        species_intel,
    )
    assert built.ok
    return [(finding.code, finding.level, finding.message) for finding in built.findings]


def test_a_pair_the_census_never_saw_warns():
    got = pair_findings(intel((3, 1, 0), census=True), (3, 1))
    assert [(code, level) for code, level, _ in got] == [("PAIR_UNKNOWN", "warning")]
    assert "enter (3, 1)" in got[0][2] and "never enter" in got[0][2]


def test_a_pair_nothing_names_warns():
    got = pair_findings(intel((3, 1, 5)), (3, 9))
    assert [code for code, _, _ in got] == ["PAIR_UNKNOWN"] and "neither the overlay" in got[0][2]


def test_a_known_or_unmeasured_pair_says_nothing():
    assert pair_findings(intel((3, 1, 5), (3, 2, None)), (3, 1), (3, 2)) == []


def test_without_intel_pairs_say_nothing():
    assert pair_findings(None, (3, 9)) == []
    assert pair_findings(intel((3, 1, 0), static=False), (3, 1), (3, 9)) == []


def test_only_new_and_edited_enters_are_looked_at():
    ir_program = program()
    species_intel = intel((0, 1, 0), (0, 2, 0), static=True)
    quiet = Built.from_lift(
        ir_program, after_first(ir_program, edit.insn("enter", 3, 1, 0)), intel((3, 1, 5))
    )
    assert codes(quiet) == []  # r0's own enters are the game's, whatever the intel says
    edit_set = EditSet.from_lift(ir_program)
    first = ir_program.routines()[0].body[0].id
    set_args(edit_set, ir_program, first, sub=3)
    built = Built.from_lift(ir_program, edit_set, species_intel)
    assert [(finding.code, node_of(finding)) for finding in built.findings] == [
        ("PAIR_UNKNOWN", first)
    ]


# ---- compile


def test_compile_refuses_a_lift_of_another_row():
    ir_program = program()
    with pytest.raises(ValueError, match="the lift is row 42's, not row 7's"):
        build.compile(brainfile.new(75), None, 7, lift=ir_program)


def test_compile_refuses_another_species_intel():
    with pytest.raises(ValueError, match="the intel is em75's, the file em01's"):
        build.compile(brainfile.new(1), None, 1, lift=program(), intel=intel())


def test_compile_needs_the_game_or_a_lift():
    with pytest.raises(ValueError, match="name the game, or give the row's lift"):
        build.compile(brainfile.new(75), None, 75)


def test_compile_takes_the_files_edits_by_row():
    ir_program = program()
    edit_set = after_first(ir_program, edit.insn("enter", 3, 0, 0))
    brain_file = brainfile.new(75)
    brain_file.put(edit_set)
    built = build.compile(brain_file, None, ROW, lift=ir_program)
    assert (
        built.edits is edit_set
        and built.ok
        and built.id != Built.from_lift(ir_program, EditSet.from_lift(ir_program)).id
    )
    assert build.compile(brainfile.new(75), None, ROW, lift=ir_program).edits.is_empty()


# ---- the game


@pytest.fixture(scope="module")
def lifts(game):
    """A function: the lifts of an overlay's rows, lifted once."""
    cache = {}

    def lifted_row(species):
        if species not in cache:
            cache[species] = script.lift.lift_all(script.Scripts(game, species))
        return cache[species]

    return lifted_row


@pytest.mark.parametrize("species", EM_SPECIES)
def test_an_empty_file_builds_the_games_own_bytes(game, lifts, species):
    brain_file = brainfile.new(species)
    region = script.Scripts(game, species).ovl
    for row, lifted in lifts(species).items():
        built = build.compile(brain_file, game, row, lift=lifted)
        want = stick.build(lifted, asm.assemble(lifted))
        assert built.ok and built.findings == [], row
        assert built.image.data == region.read(lifted.base, lifted.end - lifted.base), row
        assert built.container == want and built.id == Head.parse(want).id, row


def test_the_rows_of_all_overlays_are_42(lifts):
    assert sum(len(lifts(species)) for species in EM_SPECIES) == 42


def first_enter(lifted):
    return next(
        node
        for node in ir.walk(lifted.routines()[0].body)
        if isinstance(node, ir.Insn) and node.opcode.name == "enter"
    )


def edited_75(lifted):
    """em75's Tigrex: its first enter changed, two weights swapped, an if_enraged put in."""
    edit_set = EditSet.from_lift(lifted)
    body = lifted.routines()[0].body
    set_args(edit_set, lifted, first_enter(lifted).id, sub=2)
    pick = next(
        node
        for node in ir.walk(body)
        if isinstance(node, ir.Block) and node.opcode.name == "random"
    )
    set_args(edit_set, lifted, pick.arms[0].id, weight=pick.arms[3].args["weight"])
    set_args(edit_set, lifted, pick.arms[3].id, weight=pick.arms[0].args["weight"])
    gate = next(
        node for node in body if isinstance(node, ir.Block) and node.opcode.name == "if_counter"
    )
    edit_set.inserts["u1"] = Insert(
        Anchor("before", gate.id), parse.nodes("if_enraged\n  enter 3 0 0\n")
    )
    return edit_set


def test_an_edited_tigrex_builds_and_checks_clean(game, lifts):
    lifted = lifts(75)[75]
    brain_file = brainfile.new(75)
    brain_file.put(edited_75(lifted))
    built = build.compile(brain_file, game, 75, lift=lifted)
    assert built.ok and codes(built, "error") == [] and codes(built, "warning") == []
    assert built.id is not None and built.id != build.compile(brainfile.new(75), game, 75).id
    assert {"u1.0", "u1.1"} <= {node.id for node in built.program.nodes()}
    assert built.applied.touched == (lifted.routines()[0].name,)
    worst = built.budget.worst
    assert worst is not None and worst.count <= script.budget.LIMIT


def test_weights_that_break_the_total_leave_no_container(game, lifts):
    lifted = lifts(75)[75]
    edit_set = EditSet.from_lift(lifted)
    pick = next(
        node
        for node in ir.walk(lifted.routines()[0].body)
        if isinstance(node, ir.Block) and node.opcode.name == "random"
    )
    set_args(edit_set, lifted, pick.arms[0].id, weight=pick.arms[0].args["weight"] + 1)
    brain_file = brainfile.new(75)
    brain_file.put(edit_set)
    built = build.compile(brain_file, game, 75, lift=lifted)
    assert codes(built, "error") == ["RANDOM_WEIGHTS"]
    assert built.container is None and built.id is None and not built.ok


def test_a_stale_build_is_refused(game, lifts):
    lifted = lifts(75)[75]
    edit_set = edited_75(lifted)
    edit_set.build = "00" * 20
    brain_file = brainfile.new(75)
    brain_file.put(edit_set)
    built = build.compile(brain_file, game, 75, lift=lifted)
    assert codes(built, "error") == ["DOC_BUILD"] and built.container is None


def test_edits_reach_the_rows_that_share_a_region(game, lifts):
    lf76, lf88 = lifts(75)[76], lifts(75)[88]
    edit_set = EditSet.from_lift(lf76)
    edit_set.also = [88]
    first = first_enter(lf76)
    set_args(edit_set, lf76, first.id, sub=first.args["sub"] + 1)
    brain_file = brainfile.new(75)
    brain_file.put(edit_set)
    one = build.compile(brain_file, game, 76, lift=lf76)
    two = build.compile(brain_file, game, 88, lift=lf88)
    assert one.ok and two.ok and (one.row, two.row) == (76, 88)
    assert one.id == two.id != build.compile(brainfile.new(75), game, 76).id
    assert Head.parse(two.container).row == 88
    assert build.compile(brain_file, game, 81).edits.is_empty()


def test_compile_lifts_when_it_is_not_given_one(game, lifts):
    lifted = lifts(75)[75]
    brain_file = brainfile.new(75)
    brain_file.put(edited_75(lifted))
    assert (
        build.compile(brain_file, game, 75).container
        == build.compile(brain_file, game, 75, lift=lifted).container
    )
