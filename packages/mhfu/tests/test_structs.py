# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
import struct
from types import SimpleNamespace

import pytest
from mhfu import addresses, files
from mhfu.files import em_label
from mhfu.memory import Image
from mhfu.structs import (
    NO_OWN_MOVE,
    BigMonster,
    EmMoves,
    Entity,
    FrameworkStatus,
    Game,
    MoveState,
    port_monsters,
    species_id,
    species_label,
)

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


def test_a_copied_vtable_stands_for_its_source(ram):
    """A claimed number's copy lies outside the band, its source in the word before."""
    copy = MONSTER + 0x1000
    entity = Entity(ram, MONSTER)
    ram.write_u32(copy - 4, addresses.TIGREX_VTABLE)
    entity.vtable = copy
    assert (entity.vtable, entity.vtable_word, entity.name) == (
        addresses.TIGREX_VTABLE,
        copy,
        "Tigrex",
    )
    ram.write_u32(copy - 4, 0x1234)
    assert entity.vtable == copy
    entity.vtable = 4  # no word before it
    assert entity.vtable == 4


@pytest.mark.parametrize(
    "species, family, found",
    [
        ([0x4B, 0x48], 0x4B, [0x48]),
        ([0x4B, 0x46], 0x4B, [0x4B]),
        ([0x48, 0x48, 0x4B], 0x4B, [0x48, 0x48]),
        ([0x48, 0x46], 0x46, [0x46]),
        ([0x46], 0x4B, []),
    ],
    ids=["own_before_family", "family_alone", "both_own", "another_family", "none"],
)
def test_a_port_goes_by_its_own_number_else_its_familys(species, family, found):
    monsters = [SimpleNamespace(species=number) for number in species]
    assert [one.species for one in port_monsters(monsters, family)] == found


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
    step = addresses.QUEST_RECORD.step
    for index, (first, species) in enumerate([(0x200, (0x46, 0x47)), (0x300, (0x48,))]):
        node = data + 0x100 + index * addresses.QUEST_LIST_NODE.size
        ram.write_u32(node + addresses.QUEST_LIST_NODE.HEADER, 0x400)
        ram.write_u32(node + addresses.QUEST_LIST_NODE.RECORD, first)
        for place, em_id in enumerate((*species, 0xFFFF)):
            ram.write_u16(data + first + place * step + addresses.QUEST_RECORD.EM_ID, em_id)
    quest = Game(ram).quest
    quest.records = data
    assert [monster_record.em_id for monster_record in quest.data.monsters()] == [0x46, 0x47, 0x48]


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


JOINTS = addresses.RAM.start + 0x91_0000


def pose_joints(ram, heights, ground):
    """A monster at MONSTER whose joints stand at `heights` over a floor at `ground`."""
    monster = BigMonster(ram, MONSTER)
    monster.joints, monster.joint_count, monster.ground_y = JOINTS, len(heights), ground
    for bone, height in enumerate(heights):
        at = JOINTS + bone * addresses.JOINT.size + addresses.JOINT.POSITION
        ram.write(at, struct.pack("<3f", 10.0 * bone, height, 0.0))
    return monster


def test_clearance_is_the_lowest_joint_over_the_ground(ram):
    monster = pose_joints(ram, [140.0, 95.5, 12.25, 60.0], ground=-5.0)
    assert monster.clearance == pytest.approx(17.25)
    assert pose_joints(ram, [-30.0, 20.0], ground=0.0).clearance == pytest.approx(-30.0)


def test_clearance_is_none_over_no_floor(ram):
    monster = pose_joints(ram, [1000.0, 1010.0], ground=float(addresses.NO_FLOOR_Y))
    assert monster.clearance is None
    monster.ground_y = addresses.NO_FLOOR_Y + 0.5
    assert monster.clearance == pytest.approx(-0.5 + 1000.0 - 1000.0)


def test_the_tail_tips_chain_is_not_a_posed_joint(ram):
    """ATTACH writes the chain's POSE only: its world position stays at the entity's origin."""
    monster = pose_joints(ram, [140.0, 95.5, 40.0, 3.0, 2.0], ground=0.0)
    assert monster.posed_joints == 5 and monster.clearance == pytest.approx(2.0)
    monster.slot_roots = (JOINTS + 3 * addresses.JOINT.size, 0)  # the chain starts at joint 3
    assert monster.posed_joints == 3 and monster.clearance == pytest.approx(40.0)
    monster.slot_roots = (JOINTS - addresses.JOINT.size, 0)  # a root that is no joint of it
    assert monster.posed_joints == 5


def test_clearance_reads_the_joint_array_in_one_request(ram, monkeypatch):
    monster = pose_joints(ram, [1.0] * 60, ground=0.0)
    sizes, read = [], ram.read
    monkeypatch.setattr(ram, "read", lambda at, size: sizes.append(size) or read(at, size))
    assert monster.clearance == 1.0
    assert [size for size in sizes if size > 8] == [60 * addresses.JOINT.size]


def test_clip_is_part_zeros_player(ram):
    monster = BigMonster(ram, MONSTER)
    block = MONSTER + addresses.ENTITY.CLIP_BLOCKS
    node = addresses.INJECT_XRAM + 0x1234
    ram.write_u32(block + addresses.CLIP_BLOCK.NODE, node)
    ram.write(block + addresses.CLIP_BLOCK.PHASE, struct.pack("<f", 12.5))
    ram.write(block + addresses.CLIP_BLOCK.END, struct.pack("<f", 90.0))
    ram.write(block + addresses.CLIP_BLOCK.SPEED, struct.pack("<f", 2.0))
    assert monster.clip_player == (node, 12.5, 90.0, 2.0)


def test_sever_state_and_the_cut_counter(ram):
    monster = BigMonster(ram, MONSTER)
    assert (monster.severed, monster.sever_count, monster.mesh_mask) == (False, 0, (0,) * 16)
    ram.write(MONSTER + addresses.ENTITY.SEVERED, bytes([1]))
    ram.write(MONSTER + addresses.ENTITY.SEVER_COUNT, struct.pack("<b", 1))
    ram.write(MONSTER + addresses.ENTITY.MESH_MASK, bytes([1, 0, 1]))
    assert (monster.severed, monster.sever_count, monster.mesh_mask[:3]) == (True, 1, (1, 0, 1))
    row = addresses.ENTITY.FLINCH_PARTS + 8 * addresses.FLINCH_PART.size
    monster.cut_counter = 340
    assert struct.unpack("<h", ram.read(MONSTER + row + addresses.FLINCH_PART.COUNTER, 2)) == (340,)
    monster.cut_counter = -3
    assert monster.cut_counter == -3
    assert monster.base + row - 8 + addresses.FLINCH_PART.COUNTER != monster._cut_counter_at


def test_move_state_counts_ends_by_name(ram):
    state = MoveState(ram, MONSTER)
    assert set(state.end_counts) == set(addresses.MOVE_END.names)
    assert not any(state.end_counts.values())
    ram.write(
        MONSTER + addresses.MOVE_STATE.END_COUNTS,
        struct.pack(f"<{len(addresses.MOVE_END.names)}I", *range(1, 11)),
    )
    assert state.end_counts["clip"] == 1 and state.end_counts["reaction"] == 10


def test_own_moves_tag_the_move_the_player_runs(ram):
    own = EmMoves(ram, MONSTER)
    own.tag_slot, own.plays, own.chained = NO_OWN_MOVE, 5, 2
    assert (own.tag_slot, own.plays, own.chained) == (0xFF, 5, 2)


def test_a_monsters_pac_is_found_by_its_species(ram):
    entity = BigMonster(ram, MONSTER)
    entity.species = 0x4B
    table, buffer = MONSTER + 0x2000, MONSTER + 0x3000
    ram.write_u32(addresses.RESOURCE_TABLE, table)
    free = struct.pack("<HHII", 0, 0xFFFF, 0, 0)
    ram.write(table, free * addresses.RESOURCE_SLOTS)
    assert entity.pac == (0, 0)
    loaded = struct.pack("<HHII", 2, files.engine_id(files.monster_pac(0x4B)), buffer, 0)
    ram.write(table + 9 * addresses.RESOURCE_SLOT.step, loaded)
    ram.write(buffer, struct.pack("<7I", 3, 0x20, 0x100, 0, 0, 0x120, 0x30))
    assert entity.pac == (buffer, buffer + 0x150)


def test_every_species_field_lies_in_the_species_own_row() -> None:
    row = addresses.SPECIES
    assert all(0 <= int(field) < row.stride for field in row.fields.values())


def test_species_by_name_or_number():
    assert species_id("Giadrome") == species_id("77") == species_id("0x4D") == 77
    assert species_id("yian kut-ku") == 6 and species_id("Popo") == 0x46
    with pytest.raises(ValueError, match="Giadrome"):
        species_id("Giadrom")
    for word in ("0", "256"):
        with pytest.raises(ValueError, match="1..255"):
            species_id(word)
    assert species_label(77) == "Giadrome" and species_label(200) == "200"
