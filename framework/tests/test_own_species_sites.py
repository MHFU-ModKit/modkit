# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The second species number's loads and tables: the verdicts and the committed list."""

from pathlib import Path

import pytest
from mhfu import addresses, own_species
from mhfu.mips import Code
from mhfu.own_species import Event, Found, Load, classify
from modkit_testing import scripts

SITES = Path(__file__).parents[1] / "src/core/own_species_sites.inc"
LOAD = Load("em75", 0x100)


def decides(*lanes):
    return Event("test", "em75", 0x104, lanes)


def verdict(*events):
    found = Found()
    classify(LOAD, events, found)
    return found


def test_a_test_that_parts_own_from_family_is_patched():
    found = verdict(decides(0, 1, 0, 0, 0))
    assert found.loads == [LOAD] and not found.faults


def test_a_test_that_answers_alike_is_left():
    assert not verdict(decides(1, 1, 0, 0, 0)).loads


@pytest.mark.parametrize("use", ["table", "store", "virtual", "unknown"])
def test_a_patched_load_feeding_more_than_tests_is_a_fault(use):
    found = verdict(decides(0, 1, 0, 0, 0), Event(use, "em75", 0x108))
    assert any(use in one for one in found.faults)


@pytest.mark.parametrize("lanes", [(0, 1, 1, 0, 0), (0, 1, 0, 1, 0), (0, 1, 0, 0, 1)])
def test_an_unwritten_byte_must_read_like_player_and_comrade(lanes):
    assert verdict(decides(*lanes)).faults


def test_an_unsettled_use_of_an_unpatched_load_is_pinned():
    assert verdict(Event("unknown", "em75", 0x108)).undecided


def test_every_call_taken_as_mapped_has_its_stub_row():
    framework = SITES.parents[2]
    rows = scripts.load(framework / "tools/hooks.py").load(framework / "hooks.toml")
    mapped = {int(getattr(addresses, row.site)) for row in rows if row.name.startswith("own_size_")}
    assert mapped == own_species.MAPPED_CALLS


def test_every_call_taken_as_answered_by_owner_has_its_row():
    framework = SITES.parents[2]
    rows = scripts.load(framework / "tools/hooks.py").load(framework / "hooks.toml")
    calls = {int(getattr(addresses, row.site)) for row in rows if row.name == "own_effect"}
    assert calls == own_species.OWNER_CALLS


def test_an_unanswered_lookup_of_the_family_is_a_fault():
    class Lookups:
        def __init__(self, sites):
            self.sites = sites

        def family_lookups(self):
            return {("game_sub", 0x100)}

        def callers(self, name, address):
            return self.sites

    answered = {("em75", one) for one in own_species.OWNER_CALLS}
    assert not own_species._lookup_faults(Lookups(answered))
    assert "no stub" in own_species._lookup_faults(Lookups(answered | {("em75", 0x200)}))[0]
    assert "no call" in own_species._lookup_faults(Lookups(set()))[0]
    assert "no longer" in own_species._lookup_faults(Lookups({("em75", 0x200)}))[-1]


def test_faults_stop_the_render():
    with pytest.raises(ValueError, match="more than"):
        own_species.render(Found(faults=["em75 feeds more than tests"]))


@pytest.mark.timeout(300)
def test_no_other_code_forms_the_attack_tables(game):
    wanted = {int(addresses.EM75_VOLUME_SETS), int(addresses.EM75_ATTACK_HANDLE)}
    found = {
        (name, pair.value, pair.lui_address)
        for name, module in game.code().items()
        for pair in Code(module, module.text).pairs
        if pair.value in wanted
    }
    sets = int(addresses.EM75_VOLUME_SETS)
    assert found == {
        ("em75", sets, 0x09D4B510),  # noaddr
        ("em75", sets, 0x09D4B958),  # noaddr
        ("em75", sets, 0x09D4B9C0),  # noaddr
        ("em75", int(addresses.EM75_ATTACK_HANDLE), 0x09D4B4F8),  # noaddr
    }


@pytest.mark.timeout(300)
def test_the_committed_list_is_what_the_game_gives(game):
    found = own_species.analyse(game)
    assert own_species.render(found) == SITES.read_text(encoding="utf-8")
    rows = [(one.address, one.address + one.stride * 90, one) for one in found.tables]
    for table in found.tables:
        start = table.address + own_species.OWN * table.stride
        for low, high, other in rows:
            assert other == table or not (start < high and low < start + table.stride)
