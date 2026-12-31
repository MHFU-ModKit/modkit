# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The game's live structs as typed views: `Game` for the fixed addresses, `Entity` for monsters,
the player's combat entity and village NPCs, and the quest, its card and the NPC option menu; the
framework's blocks (`FrameworkStatus`, the move player's `MoveState`, the own-move registry
`EmMoves`)."""

from __future__ import annotations

import difflib
import math
import struct
from collections.abc import Callable, Iterable
from enum import IntEnum
from typing import TypeVar

from . import addresses
from .addresses import Struct
from .entries import input_action
from .files import em_label, monster_pac
from .memory import Image, Memory, Unmapped
from .resources import resident_files
from .views import View, f32, f32s, ptr, ptrs, s8, s16, u8, u8s, u16, u16s, u32, u32s, vec3

__all__ = [
    "AreaChange",
    "BigMonster",
    "ClipBlock",
    "DRAW_GATE",
    "EmMoves",
    "Entity",
    "FrameworkStatus",
    "Game",
    "Hunter",
    "MoveState",
    "NO_OWN_MOVE",
    "Player",
    "Quest",
    "QuestTarget",
    "SKIP_DRAW",
    "SPECIES_IDS",
    "SPECIES_NAMES",
    "Screen",
    "Species",
    "TARGET_GROUPS",
    "pac_end",
    "port_monsters",
    "vtable_class",
]

assert addresses.QUEST.TARGETS.count  # an array
TARGET_GROUPS = addresses.QUEST.TARGETS.count  # the engine's cap
EM_ID_SPECIES = 0xFF
"""QUEST_TARGET.EM_ID holds the species in its low byte."""

EXECUTOR_VTABLES = frozenset({addresses.TIGREX_VTABLE})
"""Species known to animate through ACTION_EXECUTOR, so their ANIM_INPUT decodes to action ids;
the small-monster-shaped AI keeps its own ids there."""


def vtable_class(read_u32: Callable[[int], int], word: int) -> int:
    """The vtable `word`, an ENTITY.VTABLE, stands for: a claimed number's monsters hold a copy
    in the framework's memory, with the address it was made from in the word before. `read_u32`
    is asked only for a word outside the band."""
    if addresses.VTABLE_BAND <= word < addresses.VTABLE_BAND_END or not word:
        return word
    try:
        source = read_u32(word - 4)
    except Unmapped:
        return word
    return source if addresses.VTABLE_BAND <= source < addresses.VTABLE_BAND_END else word


def _named(suffix: str) -> dict[int, str]:
    table = addresses.table().addresses
    return {
        int(value): name.removesuffix(suffix)
        for name, value in table.items()
        if name.endswith(suffix)
    }


SPECIES_NAMES = {value: name.replace("_", " ").title() for value, name in _named("_VTABLE").items()}
"""Entity vtable -> name; the vtable tells a species apart better than ENTITY.SPECIES."""

SPECIES_IDS = {
    0x01: "Rathian",
    0x05: "Bullfango",
    0x06: "Yian Kut-Ku",
    0x08: "Cephadrome",
    0x0B: "Rathalos",
    0x0E: "Diablos",
    0x0F: "Khezu",
    0x11: "Gravios",
    0x13: "Vespoid",
    0x14: "Gypceros",
    0x15: "Plesioth",
    0x16: "Basarios",
    0x1A: "Monoblos",
    0x1B: "Velocidrome",
    0x1C: "Gendrome",
    0x1F: "Iodrome",
    0x21: "Kirin",
    0x23: "Giaprey",
    0x25: "Pink Rathian",
    0x26: "Blue Yian Kut-Ku",
    0x27: "Purple Gypceros",
    0x28: "Yian Garuga",
    0x29: "Silver Rathalos",
    0x2A: "Gold Rathian",
    0x2B: "Black Diablos",
    0x2D: "Red Khezu",
    0x2E: "Green Plesioth",
    0x2F: "Black Gravios",
    0x30: "Daimyo Hermitaur",
    0x31: "Azure Rathalos",
    0x33: "Blangonga",
    0x34: "Congalala",
    0x35: "Rajang",
    0x3D: "Blango",
    0x43: "Shogun Ceanataur",
    0x45: "Anteka",
    0x46: "Popo",
    0x48: "Popo",
    0x4B: "Tigrex",
    0x4C: "Akantor",
    0x4D: "Giadrome",
    0x51: "Nargacuga",
}
"""ENTITY.SPECIES (the em id) -> name, for the ids checked in the game."""


def species_label(number: int) -> str:
    """`SPECIES_IDS`'s name, else the number."""
    return SPECIES_IDS.get(number, str(number))


def _folded(name: str) -> str:
    return "".join(filter(str.isalnum, name.lower()))


def species_id(word: str) -> int:
    """A species by number or by its `SPECIES_IDS` name (the lowest of a shared one), spaces and
    dashes left out; ValueError lists the close names."""
    try:
        number = int(word, 0)
    except ValueError:
        ids = {_folded(name): number for number, name in reversed(SPECIES_IDS.items())}
        if _folded(word) in ids:
            return ids[_folded(word)]
        close = difflib.get_close_matches(_folded(word), ids, n=5, cutoff=0.5)
        near = ", ".join(SPECIES_IDS[ids[name]] for name in close) or "no name is close"
        raise ValueError(f"unknown monster {word!r}: {near} (or give its number)") from None
    if not 0 < number <= 0xFF:
        raise ValueError(f"unknown monster {word!r}: a number is 1..255")
    return number


class Screen(IntEnum):
    """SCREEN_STATE values (addresses.toml `SCREEN_*`); the village reads BOOT too (or CONTRACT),
    so tell them apart by SCENE_OBJECT."""

    BOOT = addresses.SCREEN_BOOT
    MENU = addresses.SCREEN_MENU
    INTRO = addresses.SCREEN_INTRO
    TITLE = addresses.SCREEN_TITLE
    CART = addresses.SCREEN_CART
    CUTSCENE = addresses.SCREEN_CUTSCENE
    IN_AREA = addresses.SCREEN_IN_AREA
    VILLAGE = addresses.SCREEN_VILLAGE
    CONTRACT = addresses.SCREEN_CONTRACT


NO_SIGHT = (1.0, 1.0)
"""Species.sight_radii that lets no hunter be seen; 0.0 would lift the limit instead."""


class Species(View):
    """A SPECIES_TABLE row, shared by every entity of that species on the map."""

    struct = addresses.SPECIES
    sight_radius = f32(addresses.SPECIES.SIGHT_RADIUS)
    sight_radius_1 = f32(addresses.SPECIES.SIGHT_RADIUS_1)
    hurtbox_set = ptr(addresses.SPECIES.HURTBOX_SET)
    hitzone_states = ptr(addresses.SPECIES.HITZONE_STATES)
    range_sets = f32s(addresses.SPECIES.RANGE_SETS)

    @property
    def sight_radii(self) -> tuple[float, float]:
        """The sight radius of sight records 0 and 1."""
        return self.sight_radius, self.sight_radius_1

    @sight_radii.setter
    def sight_radii(self, radii: tuple[float, float]) -> None:
        self.sight_radius, self.sight_radius_1 = radii

    @property
    def limits(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """The distance limits of range sets 0 and 1."""
        sets = self.range_sets
        return sets[0:4], sets[8:12]

    @classmethod
    def for_species(cls, mem: Memory, species: int) -> Species:
        """The species-table row of `species`."""
        return cls(mem, addresses.SPECIES_TABLE + species * addresses.SPECIES.stride)


class Entity(View):
    """A monster, the player's combat entity or a village NPC."""

    struct = addresses.ENTITY

    vtable_word = ptr(addresses.ENTITY.VTABLE)
    """The word at ENTITY.VTABLE; `vtable` is what to compare."""
    rotation = f32s(addresses.ENTITY.ROTATION)
    size_scale = f32(addresses.ENTITY.SIZE_SCALE)
    translation = vec3(addresses.ENTITY.TRANSLATION)
    id = u8(addresses.ENTITY.ID)
    species = u8(addresses.ENTITY.SPECIES)
    yaw = u16(addresses.ENTITY.YAW)
    position = vec3(addresses.ENTITY.POSITION)
    section = u16(addresses.ENTITY.SECTION)
    health = u16(addresses.ENTITY.HP)
    talkable = u8(addresses.ENTITY.TALKABLE)
    anim_input = u16s(addresses.ENTITY.ANIM_INPUT)
    anim_mode = u16s(addresses.ENTITY.ANIM_MODE)
    hp_cap = u16(addresses.ENTITY.HP_CAP)
    max_hp = u16(addresses.ENTITY.MAX_HP)
    engage = f32(addresses.ENTITY.ENGAGE)
    translation_fourth = f32(addresses.ENTITY.TRANSLATION_W)
    clip = ptr(addresses.ENTITY.CLIP)
    action_table = ptr(addresses.ENTITY.ACTION_TABLE)
    render_scale = vec3(addresses.ENTITY.RENDER_SCALE)
    size_radius = f32(addresses.ENTITY.SIZE_RADIUS)
    main_state = u8(addresses.ENTITY.MAIN_STATE)
    sub_state = u8(addresses.ENTITY.SUB_STATE)
    anim_speed = u16s(addresses.ENTITY.ANIM_SPEED)
    hitzone_state = s8(addresses.ENTITY.HITZONE_STATE)
    freeze_gate = u32(addresses.ENTITY.FREEZE_GATE)
    action_list = ptr(addresses.ENTITY.ACTION_LIST)

    @property
    def vtable(self) -> int:
        """Its class's vtable (vtable_class)."""
        return vtable_class(self.mem.u32, self.vtable_word)

    @vtable.setter
    def vtable(self, value: int) -> None:
        self.vtable_word = value

    @property
    def ground_point(self) -> tuple[float, float]:
        """The ground position, from TRANSLATION."""
        x, _, z = self.translation
        return x, z

    @property
    def facing(self) -> float:
        """Radians in the game's atan2(dx, dz) convention, from the forward row of ROTATION."""
        rotation = self.rotation
        return math.atan2(rotation[8], rotation[10])

    @property
    def name(self) -> str:
        return SPECIES_NAMES.get(self.vtable, em_label(self.species))

    @property
    def action(self) -> int:
        """The executor action id the body is animating."""
        return input_action(self.anim_input[0], 0)

    @property
    def slot_actions(self) -> tuple[int, ...] | None:
        """The action id per body slot; None for a species outside EXECUTOR_VTABLES."""
        if self.vtable not in EXECUTOR_VTABLES:
            return None
        return tuple(
            input_action(input_value, slot) for slot, input_value in enumerate(self.anim_input)
        )

    def resize(self, scale: float) -> None:
        """Set the drawn size; SIZE_SCALE alone is re-derived every frame."""
        self.size_scale, self.render_scale, self.size_radius = scale, (scale,) * 3, scale


class Player(Entity):
    """The player's combat entity at PLAYER_ENTITY, in the village and in quests."""

    @property
    def loaded(self) -> bool:
        """False during loads and on menus, where the entity is not the player's."""
        return self.vtable in (addresses.PLAYER_ENTITY_VTABLE, addresses.PLAYER_QUEST_VTABLE)


class QuestTarget(View):
    struct = addresses.QUEST_TARGET

    record = ptr(addresses.QUEST_TARGET.RECORD)
    em_id = u32(addresses.QUEST_TARGET.EM_ID)
    count = u16(addresses.QUEST_TARGET.COUNT)


class QuestRecord(View):
    struct = addresses.QUEST_RECORD

    em_id = u16(addresses.QUEST_RECORD.EM_ID)
    spawn_x = f32(addresses.QUEST_RECORD.SPAWN_X)
    spawn_z = f32(addresses.QUEST_RECORD.SPAWN_Z)


class QuestListNode(View):
    struct = addresses.QUEST_LIST_NODE

    header = u32(addresses.QUEST_LIST_NODE.HEADER)
    record = u32(addresses.QUEST_LIST_NODE.RECORD)


class QuestData(View):
    """The parsed quest data QUEST.RECORDS points at."""

    struct = addresses.QUEST_DATA

    list_a = u32(addresses.QUEST_DATA.LIST_A)

    def monsters(self, limit: int = 64) -> list[QuestRecord]:
        """The big-monster records, wave by wave."""
        first, stride = self.base + self.list_a, addresses.QUEST_LIST_NODE.step
        out: list[QuestRecord] = []
        for index in range(limit):
            node = QuestListNode(self.mem, first + index * stride)
            if node.header == 0:
                break
            record = QuestRecord(self.mem, self.base + node.record)
            while node.record and record.em_id != 0xFFFF and len(out) < limit:
                out.append(record)
                record = QuestRecord(self.mem, record.base + addresses.QUEST_RECORD.step)
        return out


class Quest(View):
    """The quest singleton; TIMER counts down only during a quest."""

    struct = addresses.QUEST

    timer = u32(addresses.QUEST.TIMER)
    records = ptr(addresses.QUEST.RECORDS)
    objective_count = u8(addresses.QUEST.OBJECTIVE_COUNT)

    @property
    def targets(self) -> list[QuestTarget]:
        first, stride = self.base + addresses.QUEST.TARGETS, addresses.QUEST_TARGET.step
        return [QuestTarget(self.mem, first + group * stride) for group in range(TARGET_GROUPS)]

    @property
    def target_species(self) -> frozenset[int]:
        """Species of the big-monster target groups that hold a monster."""
        return frozenset(target.em_id & EM_ID_SPECIES for target in self.targets if target.count)

    @property
    def data(self) -> QuestData:
        return QuestData(self.mem, self.records)


def _text_limits(struct: Struct, last: int) -> dict[str, int]:
    """Each text field's room: up to the next field, `last` bytes for the final one."""
    fields = sorted(struct.fields.values())
    ends = [*fields[1:], None]
    return {
        struct_field.name: end - struct_field if end else last
        for struct_field, end in zip(fields, ends, strict=True)
    }


_CARD = _text_limits(addresses.QUEST_CARD, 64)


class QuestCard(View):
    """The quest card being browsed, as text; rewritten on every page step."""

    struct = addresses.QUEST_CARD

    def _text(self, name: str) -> str:
        return self.mem.cstr(self.base + addresses.QUEST_CARD.fields[name], _CARD[name]).strip()

    @property
    def name(self) -> str:
        return self._text("NAME")

    @property
    def objective(self) -> str:
        return self._text("OBJECTIVE")

    @property
    def fail_condition(self) -> str:
        return self._text("FAIL_CONDITION")

    @property
    def reward(self) -> str:
        return self._text("REWARD")

    @property
    def description(self) -> str:
        return self._text("DESCRIPTION")

    @property
    def monsters(self) -> list[str]:
        return [monster for monster in self._text("MONSTERS").split("\n") if monster]

    @property
    def client(self) -> str:
        return self._text("CLIENT")


class NpcMenu(View):
    """The option menu every NPC shares; it is not cleared when a menu closes."""

    struct = addresses.NPC_MENU

    player = ptr(addresses.NPC_MENU.PLAYER)
    partner = ptr(addresses.NPC_MENU.PARTNER)
    cursor = u8(addresses.NPC_MENU.CURSOR)
    row_count = u8(addresses.NPC_MENU.ROW_COUNT)


class FrameworkStatus(View):
    """The framework's status block, FW_STATUS: found by its canary, it moves with the build."""

    struct = addresses.FW_STATUS

    canary = u32(addresses.FW_STATUS.CANARY)
    layout = u32(addresses.FW_STATUS.LAYOUT)
    ticks = u32(addresses.FW_STATUS.TICKS)
    tick_skips = u32(addresses.FW_STATUS.TICK_SKIPS)
    tick_errors = u32(addresses.FW_STATUS.TICK_ERRORS)
    reloads = u32(addresses.FW_STATUS.RELOADS)
    reload_fails = u32(addresses.FW_STATUS.RELOAD_FAILS)
    hooks_ok = u32(addresses.FW_STATUS.HOOKS_OK)
    hooks_failed = u32(addresses.FW_STATUS.HOOKS_FAILED)
    slab_used = u32(addresses.FW_STATUS.SLAB_USED)
    beat_counts = u32s(addresses.FW_STATUS.BEATS)
    event_counts = u32s(addresses.FW_STATUS.EVENTS)

    @property
    def current(self) -> bool:
        """The canary is there and a build of this layout wrote the block."""
        return (self.canary, self.layout) == (addresses.FW_CANARY, addresses.FW_LAYOUT)

    @property
    def beats(self) -> dict[str, int]:
        """Passes per thread, keyed by FW_THREAD name."""
        return dict(zip(addresses.FW_THREAD.names, self.beat_counts, strict=True))

    @property
    def events(self) -> dict[str, int]:
        """Fires per event, keyed by FW_EVENT name."""
        return dict(zip(addresses.FW_EVENT.names, self.event_counts, strict=True))


class MoveState(View):
    """The move player's block (struct MOVE_STATE), published by cli_bridge.lua."""

    struct = addresses.MOVE_STATE
    magic = u32(addresses.MOVE_STATE.MAGIC)
    started = u32(addresses.MOVE_STATE.STARTED)
    pending = u32(addresses.MOVE_STATE.PENDING)
    state = u8(addresses.MOVE_STATE.STATE)
    end = u8(addresses.MOVE_STATE.END)
    entity = ptr(addresses.MOVE_STATE.ENTITY)
    frames = u32(addresses.MOVE_STATE.FRAMES)
    skipped = u32(addresses.MOVE_STATE.SKIPPED)
    end_pair = u16(addresses.MOVE_STATE.END_PAIR)
    end_frame = u32(addresses.MOVE_STATE.END_FRAME)
    node = ptrs(addresses.MOVE_STATE.NODE)
    clip_end = f32s(addresses.MOVE_STATE.CLIP_END)
    peak = f32s(addresses.MOVE_STATE.PEAK)
    spawn_frame = u32s(addresses.MOVE_STATE.SPAWN_FRAME)
    spawn_cursor = f32s(addresses.MOVE_STATE.SPAWN_CURSOR)
    spawn_node = ptrs(addresses.MOVE_STATE.SPAWN_NODE)
    ended_frame = u32s(addresses.MOVE_STATE.ENDED_FRAME)
    ended_state = u8s(addresses.MOVE_STATE.ENDED_STATE)
    end_totals = u32s(addresses.MOVE_STATE.END_COUNTS)

    @property
    def end_counts(self) -> dict[str, int]:
        """Moves ended since boot, keyed by MOVE_END name; zero throughout on a PRX that does not
        count them."""
        return dict(zip(addresses.MOVE_END.names, self.end_totals, strict=True))


NO_OWN_MOVE = 0xFF
"""EM_MOVES.TAG_SLOT while the move player's move is not an own move's."""


class EmMoves(View):
    """em_vhook's own-move registry (struct EM_MOVES): which own move the move player runs."""

    struct = addresses.EM_MOVES
    magic = u32(addresses.EM_MOVES.MAGIC)
    tag_slot = u32(addresses.EM_MOVES.TAG_SLOT)
    tag_started = u32(addresses.EM_MOVES.TAG_STARTED)
    plays = u32(addresses.EM_MOVES.PLAYS)
    chained = u32(addresses.EM_MOVES.CHAINED)


_Monster = TypeVar("_Monster", bound=Entity)


def port_monsters(monsters: Iterable[_Monster], family: int) -> list[_Monster]:
    """Those a port on `family` goes by: the claimed number's where one is in, else `family`'s."""
    listed = list(monsters)
    own = []
    if family == addresses.OWN_SPECIES_FAMILY:
        own = [one for one in listed if one.species == addresses.OWN_SPECIES]
    return own or [one for one in listed if one.species == family]


class Game(View):
    """Fixed addresses: screens, areas, menu cursors, dialogue, player stats, the registry."""

    scene = ptr(addresses.SCENE_OBJECT)
    screen_state = u8(addresses.SCREEN_STATE)
    map_subsection = u8(addresses.MAP_SUBSECTION)
    area_index = u16(addresses.AREA_INDEX)
    box_menu_highlight = u16(addresses.BOX_MENU_HIGHLIGHT)
    language_cursor = u8(addresses.LANGUAGE_CURSOR)
    quest_index = u16(addresses.QUEST_INDEX)
    quest_rank_cursor = u16(addresses.QUEST_RANK_CURSOR)
    travel_cursor = u8(addresses.TRAVEL_CURSOR)
    dialog_text = ptr(addresses.DIALOG_TEXT)
    stamina = u16(addresses.PLAYER_STAMINA)
    weapon_drawn = u8(addresses.WEAPON_DRAWN)
    map_paint = u8(addresses.MAP_PAINT)
    carve_count = u8(addresses.CARVE_COUNT)
    quest_timer_mirror = u32(addresses.QUEST_TIMER_MIRROR)
    registry = ptrs(addresses.ENTITY_REGISTRY)

    @property
    def player(self) -> Player:
        return Player(self.mem, addresses.PLAYER_ENTITY)

    @property
    def quest(self) -> Quest:
        return Quest(self.mem, addresses.QUEST_SINGLETON)

    @property
    def quest_card(self) -> QuestCard:
        return QuestCard(self.mem, addresses.QUEST_CARD_TEXT)

    @property
    def npc_menu(self) -> NpcMenu:
        return NpcMenu(self.mem, addresses.NPC_MENU_STATE)

    def species(self, species: int) -> Species:
        return Species.for_species(self.mem, species)

    def text(self, limit: int = 512) -> str:
        """The dialogue line on screen, whole even while it types out.

        The pointer is not cleared when a box closes, so this is the last line shown until
        another opens.
        """
        line = self.dialog_text
        return self.mem.cstr(line, limit) if line in addresses.RAM else ""

    def monsters(self) -> dict[int, Entity]:
        """Every entity in registry slots 1..20; the registry is sparse, so nulls are skipped."""
        slots = enumerate(self.registry)
        return {
            slot: Entity(self.mem, pointer)
            for slot, pointer in slots
            if slot and pointer in addresses.RAM
        }


# --- rig ---

SKIP_DRAW = 0x4
"""ENTITY.RENDER_FLAGS bit VISIBILITY_GATE sets on a big monster it does not draw."""
DRAW_GATE = 0x8000
"""ENTITY.FLAGS bit a big monster needs, besides ENTITY.SECTION == AREA_INDEX, to be drawn."""


class BigMonster(Entity):
    """A big monster: the two words VISIBILITY_GATE reads and writes, its AI script's wait, its
    posed joints, its clip player and the tail-cut state."""

    render_flags = u32(addresses.ENTITY.RENDER_FLAGS)
    flags = u32(addresses.ENTITY.FLAGS)
    script_wait = s16(addresses.ENTITY.SCRIPT_WAIT)
    joints = ptr(addresses.ENTITY.JOINTS)
    joint_count = u16(addresses.ENTITY.JOINT_COUNT)
    slot_roots = ptrs(addresses.ENTITY.SLOT_ROOTS)
    ground_y = f32(addresses.ENTITY.GROUND_Y)
    sever_count = s8(addresses.ENTITY.SEVER_COUNT)
    mesh_mask = u8s(addresses.ENTITY.MESH_MASK)

    @property
    def drawn(self) -> bool:
        """VISIBILITY_GATE draws it: it is in the player's section and has DRAW_GATE."""
        return not self.render_flags & SKIP_DRAW

    def joint(self, bone: int) -> tuple[float, float, float]:
        """Where the engine posed `bone`, in world space."""
        return Joint(self.mem, self.joints + bone * addresses.JOINT.size).position

    @property
    def posed_joints(self) -> int:
        """The joints whose world position the engine poses: those before the tail tip's chain,
        whose root is SLOT_ROOTS[0]. ATTACH writes the chain's POSE only, so its POSITION stays
        at the entity's origin plus the bind."""
        assert addresses.JOINT.size
        count, root = self.joint_count, self.slot_roots[0]
        chain = (root - self.joints) // addresses.JOINT.size if root > self.joints else count
        return min(count, chain)

    @property
    def clearance(self) -> float | None:
        """The lowest posed joint's height over GROUND_Y (`posed_joints`), one read of the joint
        array; None while GROUND_Y is NO_FLOOR_Y, the monster over no floor."""
        count, joints, ground = self.posed_joints, self.joints, self.ground_y
        if ground == addresses.NO_FLOOR_Y:
            return None
        assert addresses.JOINT.size
        raw = self.mem.read(joints, self.joint_count * addresses.JOINT.size)
        height = addresses.JOINT.POSITION + 4  # y of the world position
        lowest = min(
            struct.unpack_from("<f", raw, bone * addresses.JOINT.size + height)[0]
            for bone in range(count)
        )
        return float(lowest - ground)

    @property
    def clip_player(self) -> tuple[int, float, float, float]:
        """Part 0's clip player as (node, phase, end, speed), read in one request."""
        assert addresses.CLIP_BLOCK.size
        at = self.base + addresses.ENTITY.CLIP_BLOCKS
        block = ClipBlock(Image(self.mem.read(at, addresses.CLIP_BLOCK.size), at), at)
        return block.node, block.phase, block.end, block.speed

    @property
    def pac(self) -> tuple[int, int]:
        """Where the model PAC of its species lies, as (address, end by the PAC's own header);
        (0, 0) while it is not resident."""
        slot = resident_files(self.mem).get(monster_pac(self.species))
        if slot is None:
            return 0, 0
        address = slot.data
        return address, address + pac_end(self.mem.read(address, 4 + 8 * PAC_ENTRIES))

    @property
    def severed(self) -> bool:
        """The tail is cut (SEVERED bit 0, which em75's tail-cut reaction sets)."""
        return bool(self.mem.u8(self.base + addresses.ENTITY.SEVERED) & 1)

    @property
    def _cut_counter_at(self) -> int:
        assert addresses.FLINCH_PART.size
        part = addresses.ENTITY.FLINCH_PARTS.count - 1  # the last row counts the cut
        row = int(addresses.ENTITY.FLINCH_PARTS) + part * addresses.FLINCH_PART.size
        return int(self.base + row + int(addresses.FLINCH_PART.COUNTER))

    @property
    def cut_counter(self) -> int:
        """Cut damage left before the tail cuts (FLINCH_PARTS' last row); written to 1, the next
        hit on the severable part cuts."""
        return self.mem.s16(self._cut_counter_at)

    @cut_counter.setter
    def cut_counter(self, value: int) -> None:
        self.mem.write(self._cut_counter_at, struct.pack("<h", value))


PAC_ENTRIES = 64
"""More entries than a model PAC has."""


def pac_end(head: bytes) -> int:
    """The first byte past the last entry of the PAC that starts with `head`."""
    count = min(struct.unpack_from("<I", head)[0], (len(head) - 4) // 8)
    rows = (struct.unpack_from("<II", head, 4 + 8 * index) for index in range(count))
    return int(max((off + size for off, size in rows if size), default=4 + 8 * count))


class Joint(View):
    struct = addresses.JOINT

    position = vec3(addresses.JOINT.POSITION)


# --- clips ---


class ClipBlock(View):
    """One body part's clip player, at ENTITY.CLIP_BLOCKS + part * CLIP_BLOCK.SIZE."""

    struct = addresses.CLIP_BLOCK
    phase = f32(addresses.CLIP_BLOCK.PHASE)
    speed = f32(addresses.CLIP_BLOCK.SPEED)
    loop_start = f32(addresses.CLIP_BLOCK.LOOP_START)
    end = f32(addresses.CLIP_BLOCK.END)
    node = ptr(addresses.CLIP_BLOCK.NODE)
    flags = u16(addresses.CLIP_BLOCK.FLAGS)

    @classmethod
    def at_part(cls, mem: Memory, entity: int, part: int) -> ClipBlock:
        """The clip block of `part` of the monster at `entity`."""
        assert addresses.CLIP_BLOCK.size
        return cls(mem, entity + addresses.ENTITY.CLIP_BLOCKS + part * addresses.CLIP_BLOCK.size)


# --- areas ---


class AreaChange(View):
    """The area-change half of MONSTER_MANAGER_SINGLETON: a pending exit and where it lands."""

    struct = addresses.MONSTER_MANAGER

    landing = vec3(addresses.MONSTER_MANAGER.LANDING)
    landing_yaw = u16(addresses.MONSTER_MANAGER.LANDING_YAW)
    exit = ptr(addresses.MONSTER_MANAGER.EXIT)
    requests = u32(addresses.MONSTER_MANAGER.REQUESTS)


class Hunter(View):
    """PLAYER_ENTITY's own fields."""

    struct = addresses.HUNTER

    exiting = u8(addresses.HUNTER.EXITING)
