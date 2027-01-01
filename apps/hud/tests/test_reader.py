# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The reader over a fake PPSSPP: what a quest's memory turns into, in a few batched reads."""

from mhfu import addresses
from mhfu.testing import hit_block
from mhfu_hud.calibration import Calibration
from mhfu_hud.monster_db import identify, species_name
from mhfu_hud.reader import QUEST_MAP, MemoryReader
from mhfu_hud.state import Context
from ppsspp_debug import Client


def reads(fake) -> int:
    return sum(1 for message in fake.received if message["event"] == "memory.read")


def test_snapshot(fake, tmp_path):
    sections = Calibration(tmp_path / "cal.json").section_map(QUEST_MAP)
    reader = MemoryReader(port=fake.port, sections=sections)
    reader._client = Client.connect("127.0.0.1", fake.port, timeout=2.0)
    try:
        reader.poll()
        first = reads(fake)
        snapshot = reader.poll()
        per_poll = reads(fake) - first
    finally:
        reader._client.close()
    assert snapshot.context is Context.QUEST
    assert (snapshot.area_index, snapshot.tracked_section, snapshot.tracked_section_source) == (
        99,
        1,
        "area_index",
    )
    assert snapshot.quest_timer_frames == 30 * 60 * 35
    player = snapshot.player
    assert (player.loaded, player.health, player.hp_recov, player.hp_max, player.stamina) == (
        True,
        100,
        120,
        150,
        150,
    )
    assert (player.sharpness, player.sharpness_max, player.sharpness_tier) == (80, 150, 1)
    assert (player.bag[0].item_id, player.bag[0].count) == (0x40, 1)
    tigrex, popo = snapshot.monsters
    assert (tigrex.slot, tigrex.name, tigrex.big, tigrex.health) == (1, "Tigrex", True, 2400)
    assert tigrex.actions == (0x2B,) * 3 and tigrex.state == (8, 3)
    assert tigrex.render_scale is not None and abs(tigrex.render_scale - 1.1) < 1e-6
    assert (popo.slot, popo.name, popo.big, popo.actions) == (2, "Popo", False, None)
    assert popo.herd and not tigrex.herd  # herd fields are small monsters'
    assert addresses.ENTITY.HERD_RALLY in [cell.field for cell in popo.cells]
    assert addresses.ENTITY.HERD_RALLY not in [cell.field for cell in tigrex.cells]
    sight = dict((cell.field, cell.value) for cell in snapshot.species_rows[0x4B].cells)
    assert sight[addresses.SPECIES.SIGHT_RADIUS] == 2700.0
    assert per_poll == 6 + len(snapshot.monsters)  # the fixed regions, then one per monster
    assert not fake.writes


def test_an_unchecked_species_goes_by_its_overlay_stem():
    assert (species_name(7), identify(0, 7)) == ("em07", ("em07", None))


def test_a_claimed_numbers_monster_is_shown(fake, tmp_path):
    copy = fake.tigrex + 0x1000
    fake.poke("I", copy - 4, addresses.TIGREX_VTABLE)
    fake.poke("I", fake.tigrex + addresses.ENTITY.VTABLE, copy)
    sections = Calibration(tmp_path / "cal.json").section_map(QUEST_MAP)
    reader = MemoryReader(port=fake.port, sections=sections)
    reader._client = Client.connect("127.0.0.1", fake.port, timeout=2.0)
    try:
        monsters = reader.poll().monsters
    finally:
        reader._client.close()
    assert [(shown.slot, shown.vtable) for shown in monsters][0] == (1, addresses.TIGREX_VTABLE)


def test_a_port_is_shown_by_its_blocks_name(fake, tmp_path):
    fake.poke("B", fake.tigrex + addresses.ENTITY.SPECIES, int(addresses.OWN_SPECIES))
    for address, data in hit_block("zinogre", fake.tigrex + 0x10000):
        fake.memory[address - fake.base : address - fake.base + len(data)] = data
    sections = Calibration(tmp_path / "cal.json").section_map(QUEST_MAP)
    reader = MemoryReader(port=fake.port, sections=sections)
    reader._client = Client.connect("127.0.0.1", fake.port, timeout=2.0)
    try:
        shown = reader.poll().monsters[0]
    finally:
        reader._client.close()
    assert (shown.name, shown.icon_slug) == ("zinogre", "tigrex")


def test_a_port_without_a_block_is_not_species_72():
    assert identify(addresses.TIGREX_VTABLE, int(addresses.OWN_SPECIES)) == (
        "port (Tigrex)",
        "tigrex",
    )
