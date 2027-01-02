# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The host rows: each value against the game's files, and what a species without one is told."""

import pytest
from mhfu import addresses, checkout
from mhfu.em.moveset import Moveset
from mhfu.files import GAME_TASK, monster_pac
from mhfu_ai_script import build as script_build
from mhfu_port import hosts, manifest, moves, verify
from mhfu_port.brain import charge, defaults, fatigue, own
from mhfu_port.cli import main
from mhfu_port.data import Data
from mhfu_port.manifest import ManifestError
from mhfu_port.problem import Refused
from mhfu_port.testing import manifest_head, table_text

UNROWED = 14
"""A species with a model, a script and no row."""
PORTS = checkout.ports()


def load(name):
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    assert port_manifest.brain is not None
    return port_manifest


def test_a_species_without_a_row_is_refused():
    assert UNROWED not in hosts.HOSTS
    with pytest.raises(ManifestError, match="species 14 has no row in mhfu_port.hosts"):
        hosts.row(UNROWED)


def test_a_move_without_a_carrier_is_refused():
    text = manifest_head(species=UNROWED) + table_text("moves.lunge", main=1, sub=4, anim=5)
    with pytest.raises(Refused) as refused:
        moves.carrier(manifest.loads(text), "lunge")
    assert refused.value.problem.code == "CARRIER_UNKNOWN"
    assert hosts.missing(UNROWED) in refused.value.problem.text


def test_a_derived_brain_is_refused(data):
    port_manifest = load("brute_tigrex")
    port_manifest.port.host_species = UNROWED
    _, found = own.expand(port_manifest, data)
    assert [
        finding.level
        for finding in found
        if finding.code == "P3_OWN_CARRIER" and hosts.missing(UNROWED) in finding.message
    ] == ["error"]


@pytest.mark.parametrize(
    ("table", "code"),
    [(fatigue.table, "P3_FATIGUE_REACTIONS"), (charge.table, "P3_CHARGE_REACTIONS")],
)
def test_the_reaction_warnings_say_it(data, table, code):
    port_manifest = load("zinogre")
    for species, why in (
        (UNROWED, hosts.missing(UNROWED)),
        (1, "no reaction table is known for host species 1"),
    ):
        port_manifest.port.host_species = species
        _, found = table(port_manifest, data)
        assert [
            (finding.level, why in finding.message) for finding in found if finding.code == code
        ] == [("warning", True)]


def test_an_unrowed_host_with_all_said_still_builds(data, tmp_path):
    """A modder's way to try a new host: an own move's carrier and a splice given, no fatigue."""
    brute = load("brute_tigrex")
    port_manifest = manifest.loads(
        manifest_head(species=UNROWED, model=brute.source.model)
        + table_text("clips.stamp", source=1)
        + table_text("moves.stamp", clip="stamp", carrier=[0, 2])
        + table_text("brain", donor=brute.brain.donor, splice="base_3")
        + table_text("brain.when", if_tired=False)
    )
    moveset = own.donor_walk(port_manifest, data).moveset
    brain = defaults.filled(port_manifest, moveset, data).brain
    port_manifest.brain.pairs = dict.fromkeys(brain.pairs, (0, 1))
    path = tmp_path / "port.toml"
    path.write_text(manifest.dumps(port_manifest))
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["inject", str(path), "--dir", str(tmp_path / "out"), *games]) == 0


@pytest.mark.parametrize("species", sorted(hosts.HOSTS))
def test_the_entries_are_the_action_rows(data: Data, species):
    row = hosts.HOSTS[species]
    game, step = data.mhfu, addresses.ACTION_ROW.step
    at = game.overlay(GAME_TASK).u32(addresses.ACTION_LISTS + 4 * species)
    overlay = game.species_overlay(species)
    named = [overlay.read(at + step * action, step)[0] for action in range(row.entries + 1)]
    others = {action: entry for action, entry in enumerate(named[:-1]) if entry != action}
    assert others == row.plays
    assert named[-1] != row.entries


@pytest.mark.parametrize("species", sorted(hosts.HOSTS))
def test_the_hub_and_combat_are_the_species_own(data: Data, species):
    row, game = hosts.HOSTS[species], data.mhfu
    moveset = Moveset(game.species_overlay(species))
    assert len(moveset.animations(moveset.pairs[row.hub]).ids) == 1
    assert row.walk in moveset.animations(moveset.pairs[1, 0]).ids
    ground = [pair for pair in moveset.pairs if pair[0] == 1]
    assert any(row.limp in moveset.animations(moveset.pairs[pair]).ids for pair in ground)
    own = verify.Port(game.read(monster_pac(species)))
    assert all(verify.walk_check(own, entry).ok for entry in (row.walk, row.limp))
    if row.combat is not None:
        program = script_build.lift_row(game, species, species)
        assert row.combat in {routine.name for routine in program.routines()}
    if row.reactions is not None:
        reactions = fatigue.host_reactions(game, species)
        assert reactions and set(reactions) <= set(moveset.pairs)
