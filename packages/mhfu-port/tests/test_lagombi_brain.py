# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lagombi's MHP3rd script and moves in ports/lagombi.toml. Needs both games' files."""

from types import SimpleNamespace

import pytest
from mhfu import addresses, checkout
from mhfu_ai_script.source import render_nodes
from mhfu_port import behaviour, manifest, moves
from mhfu_port.brain import own
from mhfu_port.brain.report import splice_report
from mhfu_port.data import Data

PORT = checkout.ports() / "lagombi.toml"


@pytest.fixture(scope="module")
def lagombi(data: Data) -> SimpleNamespace:
    prepared, derived = own.expand(manifest.load(PORT), data)
    port_manifest = prepared.manifest
    report = splice_report(port_manifest, data, derived)
    text = [
        line.text
        for body in report.spliced.edits.routines.values()
        for line in render_nodes(body or [])
    ]
    return SimpleNamespace(manifest=port_manifest, report=report, text=text)


def test_it_is_built_whole(lagombi):
    report = lagombi.report
    assert report.built.ok and not [one for one in report.findings if one.level == "error"]
    assert len(moves.slots(lagombi.manifest)) <= int(addresses.OWN_MOVES)


def test_its_posture_is_kept_and_asked(lagombi):
    stance = {line.split()[1] for line in lagombi.text if line.strip().startswith("if_var")}
    kept = {line.strip() for line in lagombi.text if "set_var" in line}
    assert len(stance) >= 1
    assert {f"set_var {number} {rest}" for number in stance for rest in (0, 1)} >= kept and kept


def test_its_moves_go_by_how_it_stands(lagombi):
    """(7,153) goes down on all fours first only where it stands upright."""
    posture, port_moves = lagombi.manifest.brain.posture, lagombi.manifest.moves
    (instead,) = posture.instead["p3_7_153"]
    clips = [port_moves[name].clip for name in ("p3_7_153", "p3_7_153_2", instead)]
    assert posture.answers == [1, 0] and clips[0] != clips[1] == clips[2]


def test_its_spin_goes_all_the_way_round(lagombi):
    """(7,153): the curve is held mod a turn and comes back to where it began."""
    curve = lagombi.manifest.moves["p3_7_153_2"].code_turn
    assert max(curve) > 0x7000 and min(curve) < -0x7000 and abs(curve[-1]) < 0x100


def test_its_walk_ends_as_it_is_there(lagombi):
    """500 short of the target for a monster of his size, 1.1."""
    nears = {name: move.near for name, move in lagombi.manifest.moves.items()}
    walks = {name for name, near in nears.items() if near and near.covers and near.distance == 455}
    assert walks == {"p3_2_21", "p3_2_33", "p3_2_41"}


def test_its_snowballs_are_found(data):
    """(7,73) throws with the other hand, (7,79) to the left."""
    walk = own.donor_walk(manifest.load(PORT), data)
    found = {}
    for sub in (70, 73, 79, 155):
        (found[sub],) = walk.plan(walk.moveset.pairs[7, sub]).steps[0].launches
    assert {(one.frame, one.offset, one.pitch) for one in found.values()} == {
        (120.0, (0.0, 20.0, 0.0), 0)
    }
    assert [(one.key, one.bone, one.yaw) for one in found.values()] == [
        ("5,49", 12, 0),
        ("5,49", 7, 0),
        ("5,49", 7, 0x800),
        ("5,63", 12, 0),
    ]


def test_it_flinches_with_its_own_clip(lagombi):
    port_manifest = lagombi.manifest
    assert port_manifest.clips[port_manifest.moves["flinch"].clip].source == 101
    assert ("flinch", "flinch") in {
        (rule.event, rule.play) for rule in behaviour.compile(port_manifest)
    }
