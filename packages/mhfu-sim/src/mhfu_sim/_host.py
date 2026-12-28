# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the simulator models of the C host: the framework log, the screen gates, and the bindings
that read and write game memory, each after the C function its pointer comment names."""

import struct
from collections.abc import Callable
from typing import Any

from mhfu import addresses
from mhfu.memory import Memory
from mhfu.structs import DRAW_GATE, Entity, Game, Screen

from mhfu_sim import hostconfig

CONFIG = hostconfig.current()
LOG_LINE = CONFIG.log.line  # src/core/log.cpp mhfu_log: vsnprintf into char[line + 1]
HELD_CAP = CONFIG.log.held  # src/core/log.cpp EARLY_CAP
HELD = "--- held until ms0 was safe ---"
SLOTS = addresses.ENTITY_REGISTRY.count or 0
LISTED = CONFIG.bindings.entities_listed  # mods/lua_host/bind_entity.cpp lb_entities_of_type
RESERVED_MOST, RESERVED_BYTES = 4, 0x4000  # mods/lua_host/bind_memory.cpp
RESERVED = addresses.USER_RAM_END - RESERVED_MOST * RESERVED_BYTES
F32_MAX = struct.unpack("<f", b"\xff\xff\x7f\x7f")[0]
WORD = 0xFFFFFFFF

Model = Callable[..., Any]
MODELS: dict[str, Model] = {}
"""Binding name -> its model, called with the host and the call's arguments."""


class Host:
    """The host's state a model reads: game memory, the framework log and its held lines."""

    def __init__(self, memory: Memory) -> None:
        self.memory = memory
        self.log: list[str] = []
        self.held: list[str] = []
        self.held_size = 0
        self.dropped = 0
        self.reserved: dict[str, int] = {}
        """The size of each block `reserve` gave, in the order asked for."""

    def ms0_io_safe(self) -> bool:
        """src/core/memory.cpp mhfu_world_ms0_io_safe: in an area or the village."""
        return self.memory.u8(addresses.SCREEN_STATE) in (Screen.IN_AREA, Screen.VILLAGE)

    def village_roam(self) -> bool:
        """src/core/memory.cpp mhfu_world_village_roam: the hunter roams, nothing on screen."""
        game = Game(self.memory)
        return (
            game.player.vtable == addresses.PLAYER_ENTITY_VTABLE
            and game.scene in addresses.FREE_ROAM_SCENES
        )

    def write_log(self, message: str) -> None:
        """src/core/log.cpp mhfu_log: one line, cut at a NUL and at the line cap, held while ms0 is
        not safe."""
        data = message.split("\0", 1)[0].encode()[:LOG_LINE]
        if not data:
            return
        line = data.decode(errors="ignore")
        if not self.ms0_io_safe():
            if self.held_size + len(data) + 1 >= HELD_CAP:
                self.dropped += 1
            else:
                self.held.append(line)
                self.held_size += len(data) + 1
            return
        self.flush_held()
        self.log.append(line)

    def flush_held(self) -> None:
        """src/core/log.cpp flush_early: the held lines under a header, and how many were lost."""
        if not self.held:
            return
        self.log += [HELD, *self.held]
        if self.dropped:
            self.log.append(f"--- {self.dropped} more held line(s) did not fit ---")
        self.held, self.held_size, self.dropped = [], 0, 0


def _binds(model: Model) -> Model:
    MODELS[model.__name__] = model
    return model


def _f32(value: float) -> float:
    """A Lua number cast to float, as the PSP's FPU rounds it: past the range is infinite."""
    if abs(value) > F32_MAX:
        return value * float("inf")
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


def _truthy(value: object) -> bool:
    """lua_toboolean."""
    return value is not None and value is not False


def _entity(host: Host, ent: int) -> Entity | None:
    """src/core/entity.cpp in_ram: an entity the getters read, else None."""
    ent &= WORD
    return Entity(host.memory, ent) if addresses.MAIN_RAM <= ent < addresses.EXTRA_RAM_END else None


@_binds
def log(host: Host, message: str) -> None:  # mods/lua_host/bind_memory.cpp lb_log
    host.write_log(message)


@_binds
def read_u8(host: Host, address: int) -> int:  # bind_memory.cpp lb_read_u8
    return host.memory.u8(address & WORD)


@_binds
def read_u16(host: Host, address: int) -> int:  # bind_memory.cpp lb_read_u16
    return host.memory.u16(address & WORD)


@_binds
def read_u32(host: Host, address: int) -> int:  # bind_memory.cpp lb_read_u32
    return host.memory.u32(address & WORD)


@_binds
def read_f32(host: Host, address: int) -> float:  # bind_memory.cpp lb_read_f32
    return host.memory.f32(address & WORD)


@_binds
def reserve(host: Host, name: str, size: int) -> int | None:  # bind_memory.cpp lb_reserve
    if not 0 < len(name.encode()) < 24 or not 0 < size <= RESERVED_BYTES:
        raise ValueError("reserve takes 1 to 23 characters and at most 0x4000 bytes")
    if name not in host.reserved and len(host.reserved) == RESERVED_MOST:
        return None
    if host.reserved.setdefault(name, size + 3 & ~3) < size:
        return None
    return int(RESERVED) + RESERVED_BYTES * list(host.reserved).index(name)


@_binds
def write_u8(host: Host, address: int, value: int) -> None:  # bind_memory.cpp lb_write_u8
    host.memory.write_u8(address & WORD, value & 0xFF)


@_binds
def write_u16(host: Host, address: int, value: int) -> None:  # bind_memory.cpp lb_write_u16
    host.memory.write_u16(address & WORD, value & 0xFFFF)


@_binds
def write_u32(host: Host, address: int, value: int) -> None:  # bind_memory.cpp lb_write_u32
    host.memory.write_u32(address & WORD, value & WORD)


@_binds
def write_f32(host: Host, address: int, value: float) -> None:  # bind_memory.cpp lb_write_f32
    host.memory.write_f32(address & WORD, _f32(value))


@_binds
def mem_valid(host: Host, address: int) -> bool:  # src/core/memory.cpp mhfu_mem_valid
    del host
    return bool(addresses.MAIN_RAM <= address & WORD < addresses.USER_RAM_END)


@_binds
def get_screen_state(host: Host) -> int:  # src/core/memory.cpp mhfu_world_screen_state
    return host.memory.u8(addresses.SCREEN_STATE)


@_binds
def get_area_index(host: Host) -> int:  # src/core/memory.cpp mhfu_world_area_index
    return host.memory.u16(addresses.AREA_INDEX)


@_binds
def get_quest_timer(host: Host) -> int:  # src/core/memory.cpp mhfu_world_quest_timer
    return host.memory.u32(addresses.QUEST_SINGLETON + addresses.QUEST.TIMER)


@_binds
def get_player_hp(host: Host) -> int:  # src/core/memory.cpp mhfu_world_player_hp
    return host.memory.u16(addresses.PLAYER_ENTITY + addresses.ENTITY.HP)


@_binds
def player_pos(host: Host) -> tuple[float, float, float]:  # src/core/world.cpp
    return host.memory.vec3(addresses.CAM_VIEW_EYE)


@_binds
def paint_map(host: Host) -> None:  # src/core/world.cpp mhfu_world_paint_map
    host.memory.write_u8(addresses.MAP_PAINT, 0xFF)


@_binds
def entity_at(host: Host, slot: int) -> int:  # src/core/entity.cpp mhfu_entity_at
    if not 0 <= slot < SLOTS:
        return 0
    return host.memory.u32(addresses.ENTITY_REGISTRY + slot * 4)


@_binds
def entity_alive(host: Host, ent: int) -> bool:  # src/core/entity.cpp mhfu_entity_is_alive
    ent &= WORD
    return bool(ent) and any(entity_at(host, slot) == ent for slot in range(1, SLOTS))


@_binds
def entity_type(host: Host, ent: int) -> int:  # src/core/entity.cpp mhfu_entity_monster_type
    view = _entity(host, ent)
    return view.species if view else 0


@_binds
def entities_of_type(host: Host, species: int) -> list[int]:  # src/core/entity.cpp
    found = [entity_at(host, slot) for slot in range(1, SLOTS)]
    return [ent for ent in found if ent and entity_type(host, ent) == species & 0xFF][:LISTED]


@_binds
def entity_hp(host: Host, ent: int) -> int:  # src/core/entity.cpp mhfu_entity_hp
    view = _entity(host, ent)
    return view.health if view else 0


@_binds
def entity_size(host: Host, ent: int) -> float:  # src/core/entity.cpp mhfu_entity_size
    view = _entity(host, ent)
    return view.size_scale if view else 0.0


@_binds
def entity_set_size(host: Host, ent: int, size: float) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        view.resize(_f32(size))


@_binds
def entity_pos(host: Host, ent: int) -> tuple[float, float, float]:  # src/core/entity.cpp
    view = _entity(host, ent)
    return view.position if view else (0.0, 0.0, 0.0)


@_binds
def entity_set_pos(host: Host, ent: int, x: float, y: float, z: float) -> None:  # entity.cpp
    if view := _entity(host, ent):
        view.position = view.translation = (_f32(x), _f32(y), _f32(z))


@_binds
def entity_yaw(host: Host, ent: int) -> int:  # src/core/entity.cpp mhfu_entity_yaw
    view = _entity(host, ent)
    return view.yaw if view else 0


@_binds
def entity_set_yaw(host: Host, ent: int, yaw: int) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        view.yaw = yaw & 0xFFFF


@_binds
def entity_ai_state(host: Host, ent: int) -> int:  # src/core/entity.cpp mhfu_entity_ai_state
    view = _entity(host, ent)
    return host.memory.u8(view.base + addresses.ENTITY.ANIM_SPEED) if view else 0


@_binds
def entity_set_ai_state(host: Host, ent: int, state: int) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        host.memory.write_u8(view.base + addresses.ENTITY.ANIM_SPEED, state & 0xFF)


@_binds
def entity_engaged(host: Host, ent: int) -> bool:  # src/core/entity.cpp mhfu_entity_engaged
    view = _entity(host, ent)
    return view is not None and view.engage >= CONFIG.entity.engaged_threshold


@_binds
def entity_set_engaged(host: Host, ent: int, engaged: object) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        view.engage = CONFIG.entity.engaged_value if _truthy(engaged) else 0.0


@_binds
def entity_section(host: Host, ent: int) -> int:  # src/core/entity.cpp mhfu_entity_section
    view = _entity(host, ent)
    return view.section if view else 0


@_binds
def entity_set_section(host: Host, ent: int, section: int) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        view.section = section & 0xFFFF


@_binds
def entity_make_visible(host: Host, ent: int, section: int) -> None:  # src/core/entity.cpp
    if view := _entity(host, ent):
        view.section = section & 0xFFFF
        flags = view.base + addresses.ENTITY.FLAGS
        host.memory.write_u32(flags, host.memory.u32(flags) | DRAW_GATE)


@_binds
def entity_force_aggro(host: Host, ent: int, x: float, y: float, z: float) -> None:  # entity.cpp
    if view := _entity(host, ent):
        target = (_f32(x), _f32(y), _f32(z))
        pursuit = [_f32(aim - at) for aim, at in zip(target, view.position, strict=True)]
        host.memory.write(view.base + addresses.ENTITY.PURSUIT, struct.pack("<3f", *pursuit))
        view.engage = CONFIG.entity.engaged_value
        host.memory.write_u8(view.base + addresses.ENTITY.ANIM_SPEED, CONFIG.entity.aggro_ai_state)
        acquired = CONFIG.entity.aggro_target_acquired
        host.memory.write_u8(view.base + addresses.ENTITY.TARGET_ACQUIRED, acquired)
