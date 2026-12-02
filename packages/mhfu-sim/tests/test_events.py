# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable

import pytest
from mhfu import addresses
from mhfu_sim.world import SimError, World

SEEN = """
seen = {}
mhfu.on_bigmonster_slot_picked(function(ctx, current)
  seen = { ctx.entity, ctx.type, ctx.slot, ctx.count, current }
  return 2
end)
mhfu.on_bigmonster_flinch(function(event) seen = event end)
"""


def test_a_second_registration_replaces_the_first(world: World, load: Callable[..., bool]) -> None:
    assert load("mhfu.on_bigmonster_action(function() return 1 end)")
    assert load("mhfu.on_bigmonster_action(function() return 2 end)", "other.lua")
    assert world.fire("on_bigmonster_action", action_id=5) == 2


def test_ctx_is_built_from_the_declared_class(world: World, load: Callable[..., bool]) -> None:
    assert load(SEEN)
    tigrex = world.spawn("Tigrex")
    picked = world.fire("on_bigmonster_slot_picked", entity=tigrex, type=75, slot=1, current=3)
    assert picked == 2
    assert list(world.lua.globals().seen.values()) == [tigrex.base, 75, 1, 0, 3]


def test_a_monster_event_names_its_kind(world: World, load: Callable[..., bool]) -> None:
    assert load(SEEN)
    world.fire("on_bigmonster_flinch", entity=1, data=6)
    event = dict(world.lua.globals().seen.items())
    assert event == {
        "entity": 1, "kind": "flinch", "frame": 0, "usec": 0, "delay": 0,
        "main": 0, "sub": 0, "data": 6,
    }  # fmt: skip
    world.fire("on_bigmonster_flinch", part=2)
    assert world.lua.globals().seen.part == 2


def test_each_monster_kind_is_the_addresses(world: World, load: Callable[..., bool]) -> None:
    kinds = addresses.MONSTER_EVENT_KIND.names
    register = "mhfu.on_bigmonster_{}(function(event) last = event.kind end)"
    assert load("\n".join(register.format(kind) for kind in kinds))
    for kind in kinds:
        world.fire(f"on_bigmonster_{kind}")
        assert world.lua.globals().last == kind


def test_fire_rejects(world: World) -> None:
    with pytest.raises(SimError, match="not an event"):
        world.fire("read_u8")
    with pytest.raises(SimError, match="passes no slot"):
        world.fire("on_bigmonster_action", slot=1)
    assert world.fire("on_bigmonster_action", action_id=1) is None  # no handler


def test_a_failing_handler_is_logged(world: World, load: Callable[..., bool]) -> None:
    assert load(
        'mhfu.on_bigmonster_action(function() error("boom") end)\n'
        "mhfu.on_bigmonster_spawn(function() error({}) end)"
    )
    assert world.fire("on_bigmonster_action") is None
    world.fire("on_bigmonster_spawn")
    assert world.log == [
        "[lua_host] action err: test_mod.lua:1: boom",
        "[lua_host] spawn err: (not a string)",
    ]


def test_a_handler_must_be_a_function(world: World, load: Callable[..., bool]) -> None:
    assert not load("mhfu.on_bigmonster_action(5)")
    line = world.log[0]
    assert line.startswith("[lua_host] run FAILED test_mod.lua: bad argument")
    assert line.endswith("to 'on_bigmonster_action' (function expected, got number)")


def test_the_world_lists_its_events(world: World) -> None:
    assert "on_bigmonster_action" in world.events
    assert list(world.events) == sorted(world.events)
