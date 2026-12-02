# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import pytest
from mhfu import addresses
from mhfu.memory import Unmapped
from mhfu.structs import DRAW_GATE, Game
from mhfu_sim.world import World


def test_spawn_fills_the_registry(world: World) -> None:
    Game(world.memory).area_index = 98
    tigrex = world.spawn("Tigrex", (1.0, 2.0, 3.0), health=500)
    popo = world.spawn(0x46)
    assert world.lua.eval("mhfu.entity_at(1), mhfu.entity_at(2), mhfu.entity_at(21)") == (
        tigrex.base,
        popo.base,
        0,
    )
    assert (tigrex.vtable, tigrex.species, tigrex.health, tigrex.max_hp) == (
        addresses.TIGREX_VTABLE,
        0x4B,
        500,
        500,
    )
    assert (tigrex.position, tigrex.translation, tigrex.section) == ((1.0, 2.0, 3.0),) * 2 + (98,)
    assert popo.base + 0x1000 < tigrex.base
    assert world.lua.eval("mhfu.entity_type(mhfu.entity_at(2)), mhfu.entity_hp(1)") == (0x46, 0)


def test_spawn_refuses(world: World) -> None:
    with pytest.raises(ValueError, match="no species named"):
        world.spawn("Zinogre")
    for _ in range(20):
        world.spawn("Popo")
    with pytest.raises(ValueError, match="registry is full"):
        world.spawn("Popo")


def test_entity_list_and_liveness(world: World) -> None:
    first, second = world.spawn("Tigrex"), world.spawn("Tigrex")
    world.spawn("Popo")
    assert list(world.lua.eval("mhfu.entities_of_type(mhfu.MON_TIGREX)").values()) == [
        first.base,
        second.base,
    ]
    assert list(world.lua.eval("mhfu.entities_of_type(0x14B)").values()) == [
        first.base,
        second.base,
    ]
    assert world.lua.eval(f"mhfu.entity_alive({first.base}), mhfu.entity_alive(0)") == (True, False)


def test_entity_setters_write_what_the_host_writes(world: World) -> None:
    tigrex = world.spawn("Tigrex", (10.0, 0.0, 10.0))
    world.lua.execute(
        f"local ent = {tigrex.base}\n"
        "mhfu.entity_set_size(ent, 0.5); mhfu.entity_set_pos(ent, 1, 2, 3)\n"
        "mhfu.entity_set_yaw(ent, 0x18000); mhfu.entity_set_ai_state(ent, 0x105)\n"
        "mhfu.entity_set_section(ent, 7); mhfu.entity_set_engaged(ent, 0)\n"
    )
    assert (tigrex.size_scale, tigrex.render_scale, tigrex.size_radius) == (0.5, (0.5,) * 3, 0.5)
    assert tigrex.position == tigrex.translation == (1.0, 2.0, 3.0)
    assert (tigrex.yaw, tigrex.section, tigrex.engage) == (0x8000, 7, 1.0)
    reads = "mhfu.entity_size(ent), mhfu.entity_yaw(ent), mhfu.entity_ai_state(ent)"
    assert world.lua.eval(f"(function(ent) return {reads} end)({tigrex.base})") == (0.5, 0x8000, 5)
    assert world.lua.eval(f"mhfu.entity_pos({tigrex.base})") == (1.0, 2.0, 3.0)
    world.lua.execute(f"mhfu.entity_set_engaged({tigrex.base}, false)")
    assert world.lua.eval(f"mhfu.entity_engaged({tigrex.base})") is False


def test_force_aggro_and_make_visible(world: World) -> None:
    tigrex = world.spawn("Tigrex", (10.0, 0.0, 10.0))
    world.lua.execute(f"mhfu.entity_force_aggro({tigrex.base}, 13, 4, 6)")
    world.lua.execute(f"mhfu.entity_make_visible({tigrex.base}, 99)")
    pursuit = world.memory.vec3(tigrex.base + addresses.ENTITY.PURSUIT)
    assert pursuit == (3.0, 4.0, -4.0)
    assert world.memory.u8(tigrex.base + addresses.ENTITY.ANIM_SPEED) == 2
    assert world.memory.u8(tigrex.base + addresses.ENTITY.TARGET_ACQUIRED) == 1
    assert world.lua.eval(f"mhfu.entity_engaged({tigrex.base}), mhfu.entity_section({tigrex.base})")
    assert world.memory.u32(tigrex.base + addresses.ENTITY.FLAGS) & DRAW_GATE


def test_an_entity_outside_ram_reads_zero(world: World) -> None:
    reads = "mhfu.entity_type(4), mhfu.entity_hp(4), mhfu.entity_size(4), mhfu.entity_yaw(4)"
    assert world.lua.eval(reads) == (0, 0, 0.0, 0)
    assert world.lua.eval("mhfu.entity_pos(4)") == (0.0, 0.0, 0.0)
    assert world.lua.eval("mhfu.entity_section(4), mhfu.entity_ai_state(4)") == (0, 0)
    world.lua.execute("mhfu.entity_set_size(4, 2); mhfu.entity_force_aggro(4, 1, 1, 1)")


def test_world_state_is_memory(world: World) -> None:
    game = Game(world.memory)
    game.area_index = 98
    game.player.health = 120
    world.memory.write_u32(addresses.QUEST_SINGLETON + addresses.QUEST.TIMER, 3000)
    world.memory.write(addresses.CAM_VIEW_EYE, bytes(4) * 2 + b"\x00\x00\x80\x3f")
    reads = "mhfu.get_screen_state(), mhfu.get_area_index(), mhfu.get_quest_timer()"
    assert world.lua.eval(reads) == (17, 98, 3000)
    assert world.lua.eval("mhfu.get_player_hp()") == 120
    assert world.lua.eval("mhfu.player_pos()") == (0.0, 0.0, 1.0)
    world.lua.execute("mhfu.paint_map()")
    assert game.map_paint == 0xFF


def test_floats_round_as_f32(world: World) -> None:
    cell = addresses.MAIN_RAM + 0x80_0000
    world.lua.execute(f"mhfu.write_f32({cell}, 0.1); mhfu.write_f32({cell + 4}, -1e300)")
    assert world.lua.eval(f"mhfu.read_f32({cell})") == pytest.approx(0.1, abs=1e-8)
    assert world.lua.eval(f"mhfu.read_f32({cell})") != 0.1
    assert world.lua.eval(f"mhfu.read_f32({cell + 4})") == -math.inf


def test_the_extra_ram_window_is_mapped_on_request() -> None:
    block = addresses.CLI_BRIDGE_BLOCK
    World(extra_ram=True).memory.write_u32(block, 7)
    with pytest.raises(Unmapped):
        World().memory.write_u32(block, 7)
