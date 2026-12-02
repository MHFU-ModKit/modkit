# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable

import pytest
from mhfu import addresses
from mhfu.structs import Game, Screen
from mhfu_sim.world import World

TICKS = "ticks = 0\nfunction mhfu_tick() ticks = ticks + 1 end"


def ticks(world: World) -> int:
    return int(world.lua.globals().ticks)


def roam(world: World) -> None:
    """The hunter roams the village with nothing on screen."""
    game = Game(world.memory)
    game.player.vtable = addresses.PLAYER_ENTITY_VTABLE
    game.scene = addresses.SCENE_VILLAGE


def test_the_tick_runs_at_2_hz(world: World, load: Callable[..., bool]) -> None:
    assert load(TICKS)
    world.advance(2.0)
    assert ticks(world) == 4
    world.advance(0.45)
    assert ticks(world) == 4
    world.advance(0.05)
    assert ticks(world) == 5


@pytest.mark.parametrize(("screen", "runs"), [(Screen.TITLE, 0), (Screen.CUTSCENE, 0), (22, 2)])
def test_the_tick_waits_for_ms0(
    world: World, load: Callable[..., bool], screen: int, runs: int
) -> None:
    assert load(TICKS)
    world.screen = screen
    world.advance(1.0)
    assert ticks(world) == runs


def test_the_tick_runs_after_three_passes_of_roam(world: World, load: Callable[..., bool]) -> None:
    assert load(TICKS)
    world.screen = Screen.BOOT
    world.advance(0.3)
    roam(world)
    world.advance(0.2)  # the fifth pass: two passes of roam
    assert ticks(world) == 0
    world.advance(0.5)
    assert ticks(world) == 1
    Game(world.memory).scene = addresses.SCENE_DIALOG
    world.advance(0.5)
    assert ticks(world) == 1


def test_a_tick_set_after_the_load_never_runs(world: World, load: Callable[..., bool]) -> None:
    assert load("mhfu.on_ai_overlay_loaded(function() function mhfu_tick() mhfu.log('t') end end)")
    world.fire("on_ai_overlay_loaded")
    world.advance(1.0)
    assert world.log == []


def test_a_failing_tick_is_logged(world: World, load: Callable[..., bool]) -> None:
    assert load('function mhfu_tick() error("boom") end')
    world.advance(0.5)
    world.lua.execute("mhfu_tick = nil")
    world.advance(0.5)
    world.lua.execute("mhfu_tick = function() error({}) end")
    world.advance(0.5)
    assert world.log == [
        "[lua_host] mhfu_tick error: test_mod.lua:1: boom",
        "[lua_host] mhfu_tick error: attempt to call a nil value",
        "[lua_host] mhfu_tick error: (null)",
    ]
    with pytest.raises(ValueError, match="forward"):
        world.advance(-1)
