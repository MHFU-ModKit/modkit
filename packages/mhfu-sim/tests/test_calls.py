# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable
from typing import Any

import pytest
from mhfu import addresses
from mhfu_sim.world import SimCrash, SimError, World

RAM = addresses.MAIN_RAM + 0x80_0000
"""An address in user RAM."""


def answers(world: World, call: str) -> list[Any]:
    """What `call` returns, every value, as Lua's math.type and type name it."""
    values = world.lua.eval(f"table.pack({call})")
    return [
        world.lua.eval("function(v) return math.type(v) or type(v) end")(values[index])
        for index in range(1, values.n + 1)
    ]


@pytest.mark.parametrize(
    ("call", "kinds"),
    [
        ("mhfu.entity_clone(1)", ["integer"]),
        ("mhfu.quest_has(1, 75)", ["boolean"]),
        ("mhfu.npc_play(0, 1, 2, 3)", []),
        ("mhfu.buttons()", ["integer"] * 3),
        ('mhfu.load_relocated_overlay("x")', ["nil", "integer", "nil"]),
        ("mhfu.em_rule(0)", ["boolean"]),
        ("mhfu.em_status()", ["table"]),
        ("mhfu.monster_state(1)", ["nil"]),
        ('mhfu.npc_add("x")', ["nil", "nil"]),
    ],
)
def test_an_unmodelled_function_answers_its_types_zero(
    world: World, call: str, kinds: list[str]
) -> None:
    assert answers(world, call) == kinds


@pytest.mark.parametrize(
    ("type_text", "zero"),
    [
        ("number", 0.0),
        ("string", ""),
        ('"still"|"point"', ""),
        ("mhfu.EmCondOp", {}),
        ("mhfu.MonsterEventKind", ""),
        ("fun()", None),
        ("integer|nil", None),
    ],
)
def test_zeros(world: World, type_text: str, zero: Any) -> None:
    assert world._zero(type_text) == zero


def test_calls_are_recorded(world: World, load: Callable[..., bool]) -> None:
    assert load('mhfu.em_rule(3, { conds = { { "chance", 0, 50 } } }); mhfu.em_rule(4, nil)')
    assert world.calls("em_rule") == [(3, {"conds": [["chance", 0, 50]]}), (4, None)]
    assert world.calls("read_u8") == []
    with pytest.raises(SimError, match="not declared"):
        world.calls("nope")


def test_a_stub_answers_first(world: World) -> None:
    world.stub("quest_has", lambda quest, species: quest == 7)
    world.stub("read_u8", lambda address: (1, 2))
    assert world.lua.eval("mhfu.quest_has(7, 75), mhfu.quest_has(8, 75)") == (True, False)
    assert world.lua.eval("mhfu.read_u8(0)") == (1, 2)
    with pytest.raises(SimError, match="not declared"):
        world.stub("nope", print)


@pytest.mark.parametrize(
    ("code", "error"),
    [
        (f"mhfu.read_u8({RAM}, 1)", "takes 1 argument"),
        (f"mhfu.write_u8({RAM})", "needs v"),
        ("mhfu.write_u8(nil, 1)", "needs addr"),
        (f"mhfu.write_u32({RAM}, 0x100000000)", "does not fit in 32 bits"),
        ("mhfu.read_u8(-0x80000001)", "does not fit in 32 bits"),
        ("mhfu.read_u8(2^40)", "does not fit in 32 bits"),
        ("mhfu.em_rule(0, { count = 1 << 40 })", "does not fit in 32 bits"),
    ],
)
def test_a_call_the_host_takes_wrongly_stops_the_sim(
    load: Callable[..., bool], code: str, error: str
) -> None:
    with pytest.raises(SimError, match=error):
        load(f"pcall(function() {code} end)")


def test_a_trailing_nil_and_a_left_out_optional_are_fine(world: World) -> None:
    assert world.lua.eval(f"mhfu.read_u8({RAM}, nil, nil)") == 0
    assert world.lua.eval("mhfu.em_var(0)") == 0


@pytest.mark.parametrize(
    ("code", "name", "why"),
    [
        ('mhfu.read_u8("x")', "read_u8", "number expected, got string"),
        ("mhfu.read_u8(1.5)", "read_u8", "number has no integer representation"),
        ("mhfu.read_f32({})", "read_f32", "number expected, got table"),
        ("mhfu.log(true)", "log", "string expected, got boolean"),
        ("mhfu.on_ai_overlay_loaded(mhfu)", "on_ai_overlay_loaded", "function expected, got table"),
    ],
)
def test_a_bad_argument_is_a_lua_error(world: World, code: str, name: str, why: str) -> None:
    position = 1
    ok, message = world.lua.eval(f"pcall(function() {code} end)")
    assert (ok, message) == (False, f"bad argument #{position} to '{name}' ({why})")


def test_numbers_convert_as_luaL_check_does(world: World) -> None:
    world.lua.execute(f'mhfu.write_u8("{hex(RAM)}", 2.0); mhfu.log(1.5)')
    assert world.memory.u8(RAM) == 2
    assert world.log == ["1.5"]


def test_integers_come_back_as_32_bit(world: World) -> None:
    world.memory.write_u32(RAM, 0x80000000)
    assert world.lua.eval(f"mhfu.read_u32({RAM})") == -(2**31)
    world.lua.execute(f"mhfu.write_u32({RAM + 4}, -1); mhfu.write_u16({RAM + 8}, 0x12345)")
    assert world.memory.u32(RAM + 4) == 0xFFFFFFFF
    assert world.lua.eval(f"mhfu.read_u16({RAM + 8})") == 0x2345


@pytest.mark.parametrize(
    "code",
    [
        "mhfu.read_u32(0)",
        f"mhfu.write_u8({addresses.USER_RAM_END}, 1)",
        f"mhfu.read_f32({addresses.EXTRA_RAM_END - 4})",
    ],
)
def test_unmapped_memory_crashes(world: World, load: Callable[..., bool], code: str) -> None:
    with pytest.raises(SimCrash):
        load(f"pcall(function() {code} end)")
    assert world.lua.eval(f"mhfu.mem_valid({addresses.USER_RAM_END}), mhfu.mem_valid({RAM})") == (
        False,
        True,
    )


def test_a_stub_gets_the_arguments_passed(world: World, load: Callable[..., bool]) -> None:
    seen: list[tuple[Any, ...]] = []
    world.stub("move_play", lambda *args: seen.append(args))
    assert load("mhfu.move_play(1, 2)")
    assert seen == [(1, 2)]


def test_a_stub_that_raises_fails_the_test(world: World, load: Callable[..., bool]) -> None:
    def broken(_address: int) -> int:
        raise ZeroDivisionError("stub")

    world.stub("read_u8", broken)
    with pytest.raises(ZeroDivisionError):
        load("pcall(mhfu.read_u8, 0)")


def test_a_reserved_block_is_kept(world: World) -> None:
    world.lua.execute('base = mhfu.reserve("a", 6); mhfu.write_u32(base + 4, 7)')
    assert world.lua.eval('mhfu.reserve("a", 8) == base and mhfu.read_u32(base + 4)') == 7
    assert world.lua.eval('mhfu.reserve("a", 9)') is None, "it does not grow"
    assert world.lua.eval('mhfu.reserve("b", 0x4000) % 64') == 0
    assert (
        world.lua.eval('mhfu.reserve("c", 1) and mhfu.reserve("d", 1) and mhfu.reserve("e", 1)')
        is None
    )
