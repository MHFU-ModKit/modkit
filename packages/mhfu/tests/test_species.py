# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses, species
from mhfu.structs import Entity
from mhfu.testing import hit_block

BLOCK = addresses.RAM.start + 0x90_0000
MONSTER = BLOCK + 0x1_0000
OWN, FAMILY = int(addresses.OWN_SPECIES), int(addresses.OWN_SPECIES_FAMILY)


def put(mem, writes):
    for address, data in writes:
        mem.write(address, data)


def test_family():
    assert (species.family(OWN), species.family(FAMILY), species.family(1)) == (FAMILY, FAMILY, 1)


@pytest.mark.parametrize(
    "number, vtable, shown",
    [
        (OWN, addresses.TIGREX_VTABLE, "port (Tigrex)"),
        (FAMILY, addresses.TIGREX_VTABLE, "Tigrex"),
        (0x46, 0, "Popo"),
        (7, 0, "em07"),
    ],
)
def test_the_name_without_a_block(number, vtable, shown):
    assert species.name(number, vtable) == shown


@pytest.mark.parametrize("number", [OWN, 1], ids=["own_number", "linked_host"])
def test_a_block_names_its_port(ram, number):
    put(ram, hit_block("zinogre", BLOCK, number, attacks=3, sets=2))
    block = species.read_block(ram, number)
    assert block is not None and (block.base, block.port, block.attacks, block.sets) == (
        BLOCK,
        "zinogre",
        3,
        2,
    )
    entity = Entity(ram, MONSTER)
    entity.species = number
    assert entity.name == "zinogre"


def test_a_row_that_leads_past_the_block_has_none(ram):
    put(ram, hit_block("zinogre", BLOCK, OWN, hurtboxes=0x800))
    assert species.read_block(ram, OWN) is None
    assert species.read_block(ram, FAMILY) is None  # no pointer


def test_no_monster_of_the_disc_is_called_after_the_claimed_number():
    assert OWN not in species.SPECIES_IDS
    assert [number for number, name in species.SPECIES_IDS.items() if name == "Popo"] == [0x46]


def test_species_by_name_or_number():
    assert (
        species.species_id("Giadrome")
        == species.species_id("77")
        == species.species_id("0x4D")
        == 77
    )
    assert species.species_id("yian kut-ku") == 6 and species.species_id("Popo") == 0x46
    with pytest.raises(ValueError, match="Giadrome"):
        species.species_id("Giadrom")
    for word in ("0", "256"):
        with pytest.raises(ValueError, match="1..255"):
            species.species_id(word)
    assert species.species_label(77) == "Giadrome" and species.species_label(200) == "200"
