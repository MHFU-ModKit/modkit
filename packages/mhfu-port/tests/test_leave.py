# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from functools import lru_cache

import pytest
from mhfu import checkout
from mhfu.places import Stop, Way
from mhfu_ai_script import edit, ir, source
from mhfu_ai_script.editset import EditSet, apply
from mhfu_ai_script.testing import numbered
from mhfu_port import hosts, manifest
from mhfu_port.brain import leave, own
from mhfu_port.brain.report import splice_report
from mhfu_port.ways_out import Ways

FLIGHT = hosts.Flight(main=2, leaves=(2, 8), roams=(0, 2), afoot={(2, 16): (1, 2)})


def way(area, target):
    return Way(area, target, (Stop((0.0, 0.0, 0.0), 600.0),), (0.0, 0.0, 0.0), 0)


WAYS = Ways((way(94, 96), way(96, 94), way(96, 97), way(97, 96)))


def host(*body, route=(96, 97)):
    """A host with `body` as its routine and a route of areas."""
    items = [
        ir.Header("h0", ["base_l", "call_l", "walk_l", *[None] * 6, "ret_l", *[None] * 5], (0,)),
        ir.Table("base_l", ["base_0"]),
        ir.Table("call_l", ["call_0"]),
        ir.Table("walk_l", ["stages_0"]),
        ir.Table("ret_l", ["call_0"]),
        ir.Data("stages_0", struct.pack(f"<{len(route)}H", *route), {"stages_0": 0}),
        ir.Routine("base_0", [*body, edit.insn("end", 0)]),
        ir.Routine("call_0", [edit.insn("end", 1)]),
    ]
    return numbered(ir.Program(75, 0, items, 0, "ab" * 20))


def enter(main, sub):
    return edit.insn("enter", main, sub, 0)


def afoot(program):
    """The edits that take the flights out of `program`, and its `base_0` with them."""
    edits = EditSet.from_lift(program)
    leave.on_foot(program, edits, FLIGHT, WAYS, [enter(16, 3), edit.insn("end", 5)])
    got = apply(program, edits)
    assert not [one for one in got.findings if one.level == "error"], got.findings
    (base,) = (routine for routine in got.program.routines() if routine.name == "base_0")
    return edits, got.program, [line.text for line in source.render_nodes(base.body)]


def test_a_flight_to_an_area_it_names_is_a_walk_there():
    edits, program, base = afoot(host(edit.insn("set_target", 3, 0, 97), enter(2, 8)))
    assert base == ["set_lock 0", "call_ret 1", "end base"]
    way_there = [line.text for line in source.render_nodes(edits.routines["leave_for_97"])]
    assert way_there == [
        "switch_section",
        "case 0x005E",
        "  call_spot 0x0060 10",
        "switch_section",
        "case 0x0060",
        "  call_spot 0x0061 10",
        "default",
        "  enter 0 1 0",
        "end return_ret",
    ], "the farthest first, so that one call goes all the way"
    going = [line.text for line in source.render_nodes(edits.routines[leave.WALK_OUT])]
    assert going == ["set_lock 2", "enter 16 3 0", "end route2"], "over any floor"
    assert not leave.still_flies(program, FLIGHT)


def test_a_flight_the_game_sends_it_on_picks_an_area():
    _, _, base = afoot(host(edit.insn("set_target", 10, 0, 0), enter(2, 8), enter(2, 1)))
    assert base[2] == "call_deep 0 2" and len(base) == 4, "what else is in the air is gone"


def test_what_has_a_way_to_do_it_on_the_ground_does():
    _, _, base = afoot(host(enter(2, 16), enter(0, 1)))
    assert base[1:3] == ["enter 1 2 0", "enter 0 1 0"]


def test_what_it_does_in_the_air_stays():
    """`if_mode2`: in the air, where a monster that walks never is."""
    test = edit.if_("if_mode2", then=[enter(2, 1)], else_=[enter(2, 16)])
    _, program, base = afoot(host(test))
    assert base[1:5] == ["if_mode2", "  enter 2 1 0", "else", "  enter 1 2 0"]
    assert not leave.still_flies(program, FLIGHT)


def test_going_to_rest_ends_a_fight_nobody_is_at():
    """The game holds a monster that fights and has no hunter in its area."""
    here = edit.if_("if_hunter_here", then=[edit.insn("end", 2)])
    fights = edit.if_("if_combat_mode", 1, then=[here])
    other = edit.if_("if_combat_mode", 1, then=[edit.if_("if_hunter_here", then=[enter(0, 1)])])
    _, _, base = afoot(host(fights, enter(0, 13), other))
    assert base[3:6] == ["    end return2", "  set_combat 0", "enter 0 13 0"]
    assert sum("set_combat" in line for line in base) == 1, "not where it goes on with a hunter"


def test_an_area_no_way_leads_to_is_any_other():
    edits, _, _ = afoot(host(edit.insn("set_target", 3, 0, 200), enter(2, 8)))
    there = [line.text for line in source.render_nodes(edits.routines["leave_for_200"])]
    assert there[0] == "switch_section" and there.count("switch_section") == 1
    assert there[1::2][:3] == ["case 0x005E", "case 0x0060", "case 0x0061"]


def test_still_flies():
    (finding,) = leave.still_flies(host(enter(0, 1), enter(2, 0)), FLIGHT)
    assert (finding.level, finding.code, finding.where) == ("error", "P3_FLIES", "base_0")


@lru_cache
def expanded(name, data):
    return own.expand(manifest.load(checkout.ports() / f"{name}.toml"), data)


@pytest.mark.parametrize("name", ["lagombi", "volvidon", "arzuros"])
def test_a_port_whose_original_walks_never_flies(name, data):
    prepared, derived = expanded(name, data)
    port_manifest = prepared.manifest
    report = splice_report(port_manifest, data, derived)
    assert report.built.ok and port_manifest.brain.leaving.pairs
    flight = hosts.HOSTS[75].flight
    assert not leave.still_flies(report.built.program, flight)
    assert leave.still_flies(report.built.lift, flight), "its host does"
    assert prepared.brought.movement is not None


def test_a_port_whose_original_flies_keeps_its_hosts_ways(data):
    prepared, _ = expanded("brute_tigrex", data)
    assert prepared.manifest.brain.leaving is None
    assert prepared.brought is None or prepared.brought.movement is None


def test_a_build_that_still_flies_is_refused(data, monkeypatch):
    prepared, derived = expanded("arzuros", data)
    monkeypatch.setattr(leave, "on_foot", lambda *_: None)
    report = splice_report(prepared.manifest, data, derived)
    codes = {finding.code for finding in report.findings if finding.level == "error"}
    assert "P3_FLIES" in codes
