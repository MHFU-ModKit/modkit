# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections import Counter

from mhfu import addresses, checkout
from mhfu_ai_script import build, ir
from mhfu_ai_script import vars as script_vars
from mhfu_port import layout, manifest, motion, moves, p3files, slots
from mhfu_port.brain import own, p3, splice

PORT = checkout.ports() / "brute_tigrex.toml"


def test_loads():
    port_manifest = manifest.load(PORT)
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    assert port_manifest.brain is not None
    assert (port_manifest.brain.donor, port_manifest.brain.splice, port_manifest.brain.entry) == (
        23,
        "base_3",
        "base_12",
    )


OWN = [(1, 15), (2, 19), (2, 20), (2, 23), (7, 13), (7, 14), (7, 15)]


def test_moves_with_no_host_pair_are_derived():
    port_manifest = manifest.load(PORT)
    assert port_manifest.brain is not None and port_manifest.brain.fatigue
    assert [pair for pair in own.pairs(port_manifest.brain)] == OWN


def spliced(data):
    prepared, derived = own.expand(manifest.load(PORT), data)
    port_manifest = prepared.manifest
    assert port_manifest.brain is not None
    host = build.lift_row(
        data.mhfu, port_manifest.port.host_species, port_manifest.port.host_species
    )
    survey = script_vars.survey(host, data.mhfu.species_overlay(port_manifest.port.host_species))
    donor = p3.lift(data.p3rd, port_manifest.brain.donor, port_manifest.brain.slot)
    splice_result = splice.splice(
        donor,
        host,
        port_manifest.brain,
        survey,
        moves.slots(port_manifest),
        None,
        (),
        moves.picks(port_manifest),
        moves.combo_ids(port_manifest),
    )
    return port_manifest, derived, host, splice_result


def test_pins_land(data):
    port_manifest = manifest.load(PORT)
    donor = motion.moveset(data.p3rd.read(p3files.files(port_manifest.source).anim))
    host = slots.anim_of(data.mhfu.read(port_manifest.port.host_frame))
    got = layout.for_manifest(port_manifest, donor, host)
    pinned = [clip for clip in port_manifest.clips.values() if clip.slot is not None]
    assert pinned and got.unplaced == ()
    assert all(got.entries[clip.slot] == clip.id for clip in pinned if clip.slot is not None)
    assert set(got.entries.values()) == set(donor)
    assert not got.partial & got.placed


def test_brain_splices_into_its_host(data):
    port_manifest, derived, host, splice_result = spliced(data)
    found = [*derived, *splice_result.findings]
    assert not [
        finding for finding in found if finding.level == "error" or finding.code == "P3_PAIR_UNUSED"
    ]
    assert build.Built.from_lift(host, splice_result.edits).ok
    heads = {own.own_name(pair) for pair in OWN}
    pickers = {name for name, move in port_manifest.moves.items() if move.picker}
    assert pickers == {"p3_2_19", "p3_7_14"}, "the handlers that play other clips by the bearing"
    variants = {variant for name in pickers for _, _, variant in port_manifest.moves[name].pick}
    assert (heads - pickers) | variants <= set(splice_result.slots)
    assert {name for _, name in splice_result.uses if isinstance(name, str)} == (
        heads - pickers
    ) | variants


def test_brain_has_no_split_and_one_draw_after_a_draw(data):
    _, _, host, splice_result = spliced(data)
    found = Counter(
        finding.code
        for finding in [
            *splice_result.findings,
            *build.Built.from_lift(host, splice_result.edits).findings,
        ]
    )
    assert not found["P3_SPLIT"] and not found["ARM_UNREACHABLE"]
    assert found["CORRELATED_DRAW"] == 1


def test_brain_enters_own_moves_and_reads_tired_from_gauge_a(data):
    _, _, host, splice_result = spliced(data)
    program = build.Built.from_lift(host, splice_result.edits).program
    insns = [
        node
        for routine in program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Insn)
    ]
    own_enters = {
        node.args["sub"]
        for node in insns
        if node.opcode.name == "enter" and node.args["main"] == addresses.OWN_MOVE_MAIN
    }
    assert own_enters == set(splice_result.slots.values())
    tests = [
        node
        for routine in program.routines()
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Block)
    ]
    assert any(node.opcode.name == "if_gauge_a_low" for node in tests)


def test_brain_keeps_its_call_history_in_the_first_free_variable(data):
    port_manifest, _, _, splice_result = spliced(data)
    assert port_manifest.brain is not None and port_manifest.brain.history is None
    (note,) = [finding for finding in splice_result.findings if finding.code == "P3_HISTORY"]
    assert note.level == "info" and "script variable 2" in note.message
