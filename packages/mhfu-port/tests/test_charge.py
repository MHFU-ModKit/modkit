# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace

import pytest
from mhfu import checkout
from mhfu_ai_script.check import finding_at
from mhfu_port import manifest, moves, p3charge, p3files
from mhfu_port.brain import charge, fatigue, own
from mhfu_port.brain.report import summary
from mhfu_port.brain.splice import Spliced
from mhfu_port.p3charge import Chip
from mhfu_port.testing import (
    CHARGE_TIMING,
    ZINOGRE_UPS,
    DeriveSpy,
    FakeData,
    assert_zinogre_charge_timing,
    brain_text,
    manifest_head,
    table_text,
)

PORTS = checkout.ports()

DONOR = p3charge.Donor(
    ups={(1, 6): (10, 15, 15, 20), (1, 15): (25, 35, 40, 55), (1, 16): (40, 55, 65, 100)},
    transform=(1, 4),
    gauge=Chip(5, 10),
    durability=Chip(4, 12),
    cooldown_up=420,
    cooldown_out=900,
)
HOSTS = {(4, 0): "flinch", (4, 5): "fall", (4, 30): "knockout", (4, 16): "knockout"}


def donor_with(ups: dict[tuple[int, int], p3charge.Gains]) -> p3charge.Donor:
    return p3charge.Donor(**{**vars(DONOR), "ups": ups})


def brain(**pairs: manifest.Plays) -> manifest.Brain:
    return manifest.Brain(40, "base_3", "base_3", pairs=pairs, charge=True)


def derive(port_brain: manifest.Brain, hosts=None, moves=None, donor: p3charge.Donor = DONOR):
    charge_table, found = charge.derive(donor, HOSTS if hosts is None else hosts, port_brain, moves)
    return charge_table, [(finding.level, finding.code) for finding in found]


ALL = {"1,6": "own", "1,15": "own", "1,16": "own", "1,4": "own"}


def test_each_charge_up_gives_its_gain_on_its_move():
    charge_table, found = derive(brain(**ALL))
    assert charge_table is not None and not found
    assert charge_table.ups == {
        "p3_1_6": (10, 15, 15, 20),
        "p3_1_15": (25, 35, 40, 55),
        "p3_1_16": (40, 55, 65, 100),
    }
    assert charge_table.transform == "p3_1_4"


def test_the_donor_steps_cooldowns_and_knockouts():
    charge_table, _ = derive(brain(**ALL))
    assert charge_table is not None
    assert (charge_table.chip_gauge, charge_table.chip_durability) == (5, 4)
    assert (charge_table.cooldown_up, charge_table.cooldown_out) == (420, 900)
    assert charge_table.discharge == ((4, 16), (4, 30))


def test_a_move_the_manifest_names_is_used_by_its_name():
    port_brain = brain(
        **{"1,15": "charge_up", "1,16": "charge_up", "1,6": "own", "1,4": [[1, 2], "roar"]}
    )
    charge_table, found = derive(port_brain)
    assert charge_table is not None and charge_table.transform == "roar"
    assert charge_table.ups["charge_up"] == (40, 55, 65, 100) and charge_table.ups["p3_1_6"] == (
        10,
        15,
        15,
        20,
    )
    assert found == [("info", "P3_CHARGE_SHARED")]


def test_two_pairs_on_one_move_take_the_larger_gain_in_each_band():
    donor = p3charge.Donor(
        **{**vars(DONOR), "ups": {(1, 15): (25, 60, 40, 55), (1, 16): (40, 55, 65, 50)}}
    )
    charge_table, found = charge.derive(
        donor, {}, brain(**{"1,15": "up", "1,16": "up", "1,4": "own"})
    )
    assert charge_table is not None and charge_table.ups == {"up": (40, 60, 65, 55)}
    assert found[0].code == "P3_CHARGE_SHARED"
    assert (
        found[0].message
        == "up takes 1,15 (25, 60, 40, 55), 1,16 (40, 55, 65, 50): the larger, (40, 60, 65, 55)"
    )


def test_pairs_with_equal_gains_share_without_a_word():
    donor = p3charge.Donor(**{**vars(DONOR), "ups": {(1, 15): (5, 5, 5, 5), (1, 16): (5, 5, 5, 5)}})
    charge_table, found = charge.derive(
        donor, {}, brain(**{"1,15": "up", "1,16": "up", "1,4": "own"})
    )
    assert (
        charge_table is not None
        and charge_table.ups == {"up": (5, 5, 5, 5)}
        and not [finding for finding in found if finding.code == "P3_CHARGE_SHARED"]
    )


def test_a_charge_up_the_map_lacks_is_a_warning():
    charge_table, found = derive(brain(**{"1,15": "own", "1,4": "own"}))
    assert charge_table is not None and set(charge_table.ups) == {"p3_1_15"}
    assert found == [("warning", "P3_CHARGE_UNMAPPED")] * 2


def test_a_charge_up_on_a_host_pair_is_a_warning():
    charge_table, found = charge.derive(DONOR, HOSTS, brain(**{**ALL, "1,16": (1, 2)}))
    assert charge_table is not None and "p3_1_16" not in charge_table.ups
    assert [(finding.level, finding.code) for finding in found] == [
        ("warning", "P3_CHARGE_UNMAPPED")
    ]
    assert found[0].message == "charge-up 1,16 plays host pair 1,2, not an own move"


def test_a_transform_the_map_lacks_is_an_error():
    charge_table, found = derive(
        brain(**{key: value for key, value in ALL.items() if key != "1,4"})
    )
    assert charge_table is None and found == [("error", "P3_CHARGE_UNMAPPED")]
    charge_table, found = derive(brain(**{**ALL, "1,4": (1, 4)}))
    assert charge_table is None and found == [("error", "P3_CHARGE_UNMAPPED")]


def test_a_name_that_is_no_own_move():
    own = {"p3_1_6": True, "p3_1_15": True, "p3_1_16": False, "p3_1_4": True}
    charge_table, found = derive(brain(**ALL), moves=own)
    assert charge_table is not None and set(charge_table.ups) == {"p3_1_6", "p3_1_15"}
    assert found == [("warning", "P3_CHARGE_MOVE")]
    charge_table, found = derive(brain(**ALL), moves={**own, "p3_1_16": True, "p3_1_4": False})
    assert charge_table is None and found == [("error", "P3_CHARGE_MOVE")]
    assert derive(brain(**ALL), moves={name: True for name in own})[1] == []


def test_the_pools():
    donor = p3charge.Donor(
        **{**vars(DONOR), "ups": {(1, index): (1, 1, 1, 1) for index in range(charge.UPS + 1)}}
    )
    charge_table, found = charge.derive(
        donor, {}, brain(**{f"1,{index}": "own" for index in [4, *range(charge.UPS + 1)]})
    )
    assert charge_table is None and [finding.code for finding in found] == ["P3_CHARGE_UPS"]
    hosts = {(4, index): "knockout" for index in range(charge.PAIRS + 1)}
    charge_table, found = derive(brain(**ALL), hosts)
    assert charge_table is None and found == [("error", "P3_CHARGE_PAIRS")]
    assert derive(brain(**ALL), dict(list(hosts.items())[: charge.PAIRS]))[0] is not None


def test_a_host_without_reactions_discharges_nothing():
    charge_table, found = derive(brain(**ALL), {})
    assert charge_table is not None and charge_table.discharge == () and not found


def test_the_pairs_it_names():
    charge_table, _ = derive(brain(**ALL))
    assert charge_table is not None and charge_table.named == {(1, 4), (1, 6), (1, 15), (1, 16)}
    charge_table, _ = derive(brain(**{"1,15": "own", "1,4": "own"}))
    assert charge_table is not None and charge_table.named == {(1, 4), (1, 6), (1, 15), (1, 16)}


def test_the_module_table():
    charge_table, _ = derive(brain(**ALL))
    assert charge_table is not None
    assert charge_table.module() == {
        "ups": {
            "p3_1_15": [25, 35, 40, 55],
            "p3_1_16": [40, 55, 65, 100],
            "p3_1_6": [10, 15, 15, 20],
        },
        "transform": "p3_1_4",
        **CHARGE_TIMING,
    }
    assert moves.lua_value(charge_table.module()).startswith(
        "{ ups = { p3_1_15 = { 25, 35, 40, 55 }, "
    )


def test_the_splice_summary_names_the_table():
    charge_table, _ = derive(brain(**ALL))
    spliced = Spliced(None, [], {}, {}, {})  # type: ignore[arg-type]
    lines = summary(spliced, SimpleNamespace(image=None), [], None, charge_table).splitlines()  # type: ignore[arg-type]
    assert lines[-2] == (
        "  charge: p3_1_15 25/35/40/55, p3_1_16 40/55/65/100, p3_1_6 10/15/15/20; "
        "transform p3_1_4; chips 5 gauge, 4 durability; cooldowns 420 and 900; "
        "2 discharge pairs"
    )


def test_the_classes_are_fatigues():
    assert charge.KNOCKOUT == fatigue.CLASSES[-1] == "knockout"


# ---- the table of a manifest

TEXT = (
    manifest_head(schema=2)
    + table_text("clips.charge", source=18)
    + brain_text(40, "base_3", {"1,15": "own"})
)


def test_a_port_without_the_flag_has_no_table():
    port_manifest = manifest.loads(TEXT)
    assert charge.table(port_manifest, None) == (None, [])  # type: ignore[arg-type]  # nothing read
    assert charge.expanded(port_manifest, None) is None  # type: ignore[arg-type]


FLAGGED = TEXT.replace('entry = "base_3"', 'entry = "base_3"\ncharge = true')


def flagged(monkeypatch, **replaced):
    """The flagged manifest and its fake games; the module's names replaced by each keyword."""
    for name, value in replaced.items():
        monkeypatch.setattr(charge if name == "derive" else p3charge, name, value)
    return manifest.loads(FLAGGED), FakeData()


def test_table_wiring(monkeypatch):
    spy = DeriveSpy()
    port_manifest, data = flagged(
        monkeypatch,
        read=lambda game, anim, species, slot: ("donor", game.name, anim, species, slot),
        derive=spy,
    )
    monkeypatch.setattr(
        fatigue, "host_reactions", lambda game, species: {(game.name, species): "x"}
    )
    port_manifest.moves["slam"] = manifest.Move(main=1, sub=2)
    port_manifest.moves["own"] = manifest.Move(clip="charge")
    charging, found = charge.table(port_manifest, data)
    assert (charging, found) == ("table", [DeriveSpy.MORE])
    [(donor, hosts, port_brain, played)] = spy.calls
    assert donor == ("donor", "p3rd", ("p3rd", p3files.files(port_manifest.source).anim), 40, 0)
    assert hosts == {("mhfu", 75): "x"}
    assert port_brain is port_manifest.brain
    assert played == {name: move.played for name, move in port_manifest.moves.items()}
    assert played == {"slam": False, "own": True}


@pytest.mark.parametrize(
    ("second", "zones", "grid"), [(True, 2, 1), (True, 0, 0), (True, 1, 0), (False, 2, 0)]
)
def test_the_charge_picks_the_donors_second_grid(monkeypatch, second, zones, grid):
    donor = p3charge.Donor(**{**vars(DONOR), "second_grid": second})
    made, _ = charge.derive(donor, HOSTS, brain(**ALL))
    port_manifest, data = flagged(monkeypatch, read=lambda *_: donor, derive=lambda *_: (made, []))
    monkeypatch.setattr(fatigue, "host_reactions", lambda *_: HOSTS)
    port_manifest.hitzones = [manifest.HitzoneState(str(state), []) for state in range(zones)]
    charging, _ = charge.table(port_manifest, data)
    assert charging is not None and charging.grid == grid
    assert ("grid" in charging.module()) == bool(grid)


def test_no_reactions_warns(monkeypatch):
    port_manifest, data = flagged(monkeypatch, read=lambda *_: DONOR, derive=lambda *_: (None, []))
    monkeypatch.setattr(fatigue, "host_reactions", lambda *_: {})
    assert charge.table(port_manifest, data) == (
        None,
        [
            finding_at(
                "warning",
                "P3_CHARGE_REACTIONS",
                "no reaction table is known for host species 75: a knockout does not discharge",
                None,
                "charge",
            )
        ],
    )


def test_missing_donor_errors(monkeypatch):
    def refuse(*_):
        raise ValueError("no such species")

    port_manifest, data = flagged(monkeypatch, read=refuse)
    assert charge.table(port_manifest, data) == (
        None,
        [finding_at("error", "P3_CHARGE_DONOR", "no such species", None, "charge")],
    )


def test_the_flag_round_trips():
    port_manifest = manifest.loads(
        TEXT.replace('entry = "base_3"', 'entry = "base_3"\ncharge = true')
    )
    assert port_manifest.brain is not None and port_manifest.brain.charge
    assert manifest.loads(manifest.dumps(port_manifest)).brain == port_manifest.brain
    assert "charge =" not in manifest.dumps(manifest.loads(TEXT))


def test_a_species_without_a_charge_state(data):
    port_manifest = manifest.loads(TEXT)
    port_manifest.brain = manifest.Brain(23, "base_3", "base_12", charge=True)
    port_manifest.source = manifest.Source(model=5248)
    charge_table, found = charge.table(port_manifest, data)
    assert charge_table is None and [(finding.level, finding.code) for finding in found] == [
        ("error", "P3_CHARGE_DONOR")
    ]
    with pytest.raises(manifest.ManifestError, match="P3_CHARGE_DONOR"):
        charge.expanded(port_manifest, data)


def zinogre(**pairs: manifest.Plays) -> manifest.Manifest:
    """The Zinogre port with a `[brain] charge` of these pairs."""
    port_manifest = manifest.load(PORTS / "zinogre.toml")
    port_manifest.brain = manifest.Brain(40, "base_3", "base_3", pairs=pairs, charge=True)
    return port_manifest


def test_zinogres_table(data):
    pairs = {"1,15": "p3_1_16", "1,16": "own", "1,6": "own", "1,17": "own", "1,4": "own"}
    port_manifest, derived = own.expand(zinogre(**pairs), data)
    assert not [finding for finding in derived if finding.level == "error"]
    charge_table, found = charge.table(port_manifest, data)
    assert charge_table is not None
    assert [(finding.level, finding.code) for finding in found] == [
        ("warning", "P3_CHARGE_UNMAPPED"),
        ("warning", "P3_CHARGE_UNMAPPED"),
        ("info", "P3_CHARGE_SHARED"),
    ]
    assert charge_table.ups == ZINOGRE_UPS
    assert_zinogre_charge_timing(charge_table)
    assert charge_table.grid == 0  # the port has no grids of the donor's yet
    assert "p3_1_16 takes 1,15 (25, 35, 40, 55), 1,16 (40, 55, 65, 100)" in found[2].message
    assert {pair for pair in charge_table.named} >= {(1, 3), (1, 20), (1, 4)}


def test_zinogres_table_needs_the_moves_derived(data):
    charge_table, found = charge.table(zinogre(**{"1,15": "break_howl", "1,4": "own"}), data)
    assert charge_table is None and ("error", "P3_CHARGE_MOVE") in [
        (finding.level, finding.code) for finding in found
    ]
