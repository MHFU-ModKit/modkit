# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import pytest
from mhfu import addresses
from mhfu.files import em_label
from mhfu.memory import Image
from mhfu.structs import Entity, FrameworkStatus, Game

MONSTER = addresses.RAM.start + 0x90_0000  # a heap address inside the `ram` fixture


def test_entity(ram):
    entity = Entity(ram, MONSTER)
    entity.health, entity.position, entity.species = 900, (1.0, 2.0, 3.0), 0x4B
    rotation = [0.0] * 12
    rotation[8], rotation[10] = 1.0, 1.0  # forward (1, 0, 1)
    entity.rotation = tuple(rotation)
    assert (entity.health, entity.position, entity.species) == (900, (1.0, 2.0, 3.0), 0x4B)
    assert math.degrees(entity.facing) == pytest.approx(45)


def test_framework_status(ram):
    status = FrameworkStatus(ram, MONSTER)
    status.canary = addresses.FW_CANARY
    assert not status.current  # another layout
    status.layout = addresses.FW_LAYOUT
    event = addresses.FW_EVENT.number("map_section_entered") - 1
    thread = addresses.FW_THREAD.number("lua_exec") - 1
    ram.write_u32(MONSTER + addresses.FW_STATUS.EVENTS + 4 * event, 3)
    ram.write_u32(MONSTER + addresses.FW_STATUS.BEATS + 4 * thread, 7)
    ram.write_u32(MONSTER + addresses.FW_STATUS.SLAB_USED, 4096)
    assert status.current and status.slab_used == 4096
    assert status.events["map_section_entered"] == sum(status.events.values()) == 3
    assert status.beats["lua_exec"] == sum(status.beats.values()) == 7


def test_slot_actions(ram):
    entity = Entity(ram, MONSTER)
    entity.anim_input = (0x413, 0x4DB, 0x5A3)
    assert entity.slot_actions is None  # not a known executor species
    entity.vtable = addresses.TIGREX_VTABLE
    assert (entity.name, entity.action, entity.slot_actions) == ("Tigrex", 0x2B, (0x2B, 0x2B, 0x2B))


def test_resize(ram):
    entity = Entity(ram, MONSTER)
    entity.resize(1.5)
    assert (entity.size_scale, entity.render_scale, entity.size_radius) == (
        1.5,
        (1.5, 1.5, 1.5),
        1.5,
    )


def test_player(ram):
    game = Game(ram)
    assert not game.player.loaded
    game.player.vtable = addresses.PLAYER_ENTITY_VTABLE
    assert game.player.loaded
    assert game.player.base == addresses.PLAYER_ENTITY


def test_monsters_skip_gaps_and_slot_0(ram):
    registry = [0] * 21
    registry[0] = addresses.ACTION_EXECUTOR  # slot 0 holds a stale code address
    registry[2], registry[7] = MONSTER, MONSTER + 0x2000
    Game(ram).registry = tuple(registry)
    assert {slot: entity.base for slot, entity in Game(ram).monsters().items()} == {
        2: MONSTER,
        7: MONSTER + 0x2000,
    }


def test_text(ram):
    game = Game(ram)
    assert game.text() == ""
    ram.write(MONSTER, "Hallo Jäger\nZeile\0rest".encode())
    game.dialog_text = MONSTER
    assert game.text() == "Hallo Jäger\nZeile"


def test_quest_card(ram):
    card = Game(ram).quest_card
    ram.write(card.base + addresses.QUEST_CARD.NAME, b"Hunt a Velocidrome\0")
    ram.write(card.base + addresses.QUEST_CARD.MONSTERS, b"Velocidrome\nVelociprey\0")
    assert card.name == "Hunt a Velocidrome"
    assert card.monsters == ["Velocidrome", "Velociprey"]
    assert card.client == ""


def test_card_fields_stop_at_the_next():
    card = Game(Image(b"x" * 0x600, addresses.QUEST_CARD_TEXT)).quest_card
    assert (
        len(card.objective) == addresses.QUEST_CARD.FAIL_CONDITION - addresses.QUEST_CARD.OBJECTIVE
    )


def test_quest(ram):
    quest = Game(ram).quest
    quest.timer = 36000
    first, second = quest.targets
    second.em_id, second.count = 0x4B, 2
    assert quest.timer == 36000
    assert (second.em_id, second.count) == (0x4B, 2)
    assert first.base + addresses.QUEST_TARGET.size == second.base
    first.em_id = 0x14D  # an empty group does not count
    assert quest.target_species == {0x4B}


def test_quest_records(ram):
    data = MONSTER
    ram.write_u32(data + addresses.QUEST_DATA.LIST_A, 0x100)
    for index, record in enumerate([0x200, 0x240]):
        node = data + 0x100 + index * addresses.QUEST_LIST_NODE.size
        ram.write_u32(node + addresses.QUEST_LIST_NODE.HEADER, 0x300)
        ram.write_u32(node + addresses.QUEST_LIST_NODE.RECORD, record)
        ram.write_u16(data + record + addresses.QUEST_RECORD.EM_ID, 0x46 + index)
    quest = Game(ram).quest
    quest.records = data
    assert [monster_record.em_id for monster_record in quest.data.monsters()] == [0x46, 0x47]


def test_species(ram):
    tigrex = Game(ram).species(0x4B)
    assert tigrex.base == addresses.SPECIES_TABLE + 0x4B * addresses.SPECIES.stride
    tigrex.sight_radius = 5000.0
    assert ram.f32(tigrex.base + addresses.SPECIES.SIGHT_RADIUS) == 5000.0


def test_npc_menu(ram):
    menu = Game(ram).npc_menu
    ram.write_u8(addresses.NPC_MENU_STATE + addresses.NPC_MENU.ROW_COUNT, 3)
    assert (menu.cursor, menu.row_count) == (0, 3)


def test_species_label_pads_to_the_overlay_stem():
    assert (em_label(7), em_label(75)) == ("em07", "em75")
