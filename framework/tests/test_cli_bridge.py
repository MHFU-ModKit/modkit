# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""cli_bridge.lua in lupa, against a fake `mhfu` table backed by a dict of memory."""

from pathlib import Path

import pytest
from lupa.lua54 import LuaRuntime
from mhfu import addresses

SCRIPT = Path(__file__).parents[1] / "lua" / "tools" / "cli_bridge.lua"
MAGIC = 0x4D484252
FORCE, FREEZE, CLEAR, MOVE = 1, 2, 3, 4
MOVE_BLOCK = 0x09F00000  # noaddr
FREEZE_BITS = 0x10100
OTHER_BITS = 0x7
GATE = addresses.ENTITY.FREEZE_GATE
BR, CB = addresses.CLI_BRIDGE_BLOCK, addresses.CLI_BRIDGE


class Game:
    """The script loaded, with monsters at registry slots 1 and 2."""

    def __init__(self, port_lib: str | None = None) -> None:
        self.mem: dict[int, int] = {}
        self.slots = {1: addresses.RAM.start + 0x100000, 2: addresses.RAM.start + 0x110000}
        self.seq = 0
        self.lua = LuaRuntime()
        lua_globals = self.lua.globals()
        self.handlers: list[object] = []
        self.moves: list[tuple[int, int]] = []
        self.stops = 0
        self.wrapped = True
        lua_globals.mhfu = self.lua.table_from(
            {
                "addr": self.lua.execute(addresses.render_lua(addresses.table())),
                "read_u32": lambda offset: self.mem.get(offset, 0),
                "read_u8": lambda offset: self.mem.get(offset, 0) & 0xFF,
                "write_u32": self.mem.__setitem__,
                "entity_at": lambda slot: self.slots.get(slot, 0),
                "on_bigmonster_action": lambda handler, _pri: self.handlers.append(handler),
                "log": lambda _msg: None,
                "move_play": self._move_play,
                "move_stop": self._move_stop,
                "move_block": lambda: MOVE_BLOCK,
            }
        )
        if port_lib is not None:
            self.lua.execute(f"package.loaded.mhfu_port = {port_lib}")
        self.lua.execute(SCRIPT.read_text())

    def _move_play(self, ent: int, spec: int) -> bool:
        self.moves.append((ent, spec))
        return self.wrapped

    def _move_stop(self) -> bool:
        self.stops += 1
        return True

    def gate(self, slot: int) -> int:
        return self.mem.get(self.slots[slot] + GATE, 0)

    def send(self, cmd: int, slot: int = 1, arg: int = 0, arg2: int = 0) -> None:
        """Write one command and run a tick; the script acks it."""
        self.seq += 1
        words = {CB.MAGIC: MAGIC, CB.SEQ: self.seq, CB.CMD: cmd, CB.SLOT: slot, CB.ARG: arg}
        words[CB.ARG2] = arg2
        self.mem.update({BR + offset: value for offset, value in words.items()})
        self.tick()
        assert self.mem[BR + CB.ACK] == self.seq

    def tick(self) -> None:
        self.lua.globals().mhfu_tick()

    def action(self, engine_choice: int, slot: int = 1) -> int:
        """The executor hook's answer for the monster in `slot`; the engine's without one."""
        if not self.handlers:
            return engine_choice
        ctx = self.lua.table_from({"action_id": engine_choice, "entity": self.slots[slot]})
        return int(self.handlers[-1](ctx))


@pytest.fixture
def game() -> Game:
    return Game()


def test_clear_releases_the_action(game):
    game.send(FORCE, arg=0x2B)
    assert (game.mem[BR + CB.STATUS], game.action(5)) == (0x2B, 0x2B)
    assert game.action(5, slot=2) == 5
    game.send(CLEAR)
    game.tick()
    assert (game.mem[BR + CB.STATUS], game.action(5)) == (0, 5)


PORT_LIB = """{ ports = { zin = { name = "zin", ent = %d, log = {},
  latch = function(self, a1, uses) self.log[#self.log + 1] = a1 .. "x" .. uses end,
  release = function(self) self.log[#self.log + 1] = "release" end,
  move = function(self, name, opts)
    self.log[#self.log + 1] = "move " .. name .. (opts.force and " forced" or "")
    if opts.build ~= 0 and opts.build ~= 7 then return false, "stale" end
    return name == "stamp"
  end } } }"""


def test_a_ported_monster_is_forced_through_its_port():
    game = Game(PORT_LIB % Game().slots[1])
    game.send(FORCE, arg=101)
    game.send(FORCE, arg=102)
    game.send(CLEAR)
    log = game.lua.eval("package.loaded.mhfu_port.ports.zin.log")
    assert list(log.values()) == ["101x1073741823", "release", "102x1073741823", "release"]
    assert not game.handlers  # the port's hook stays the only one
    game.send(FORCE, slot=2, arg=7)
    assert game.action(5, slot=2) == 7


def test_freeze_off_unfreezes(game):
    game.mem[game.slots[1] + GATE] = OTHER_BITS
    game.send(FREEZE, arg=1)
    assert game.gate(1) == OTHER_BITS | FREEZE_BITS
    game.send(FREEZE, arg=0)
    game.tick()
    assert game.gate(1) == OTHER_BITS


def test_clear_unfreezes(game):
    game.send(FREEZE, arg=1)
    game.send(CLEAR)
    assert game.gate(1) == 0


def test_clear_after_a_force_drops_the_engines_halt(game):
    game.send(FORCE, arg=0x2B)
    game.mem[game.slots[1] + GATE] = FREEZE_BITS  # the engine's own, while forced
    game.send(CLEAR)
    game.tick()
    assert game.gate(1) == 0


def test_freezing_another_slot_frees_the_first(game):
    game.send(FREEZE, slot=1, arg=1)
    game.send(FREEZE, slot=2, arg=1)
    assert (game.gate(1), game.gate(2)) == (0, FREEZE_BITS)
    game.send(CLEAR, slot=2)
    assert (game.gate(1), game.gate(2)) == (0, 0)


def test_move_plays_the_block_spec_on_the_slot(game):
    assert game.mem[BR + CB.MOVE_STATE] == MOVE_BLOCK
    game.send(MOVE, slot=2)
    assert game.moves == [(game.slots[2], BR + CB.MOVE)]
    game.send(CLEAR)
    assert game.stops == 1


def test_own_move_by_name_through_the_port():
    game = Game(PORT_LIB % Game().slots[1])

    def own(name: str, slot: int = 1, arg: int = 1, build: int = 0) -> int:
        raw = name.encode().ljust(CB.NAME.count or 0, b"\0")
        game.mem.update({BR + CB.NAME + index: byte for index, byte in enumerate(raw)})
        game.send(MOVE, slot=slot, arg=arg, arg2=build)
        return game.mem[BR + CB.RESULT]

    assert (own("stamp"), own("nope"), own("stamp", slot=2), own("stamp", arg=3)) == (1, 0, 0, 1)
    assert (own("stamp", build=7), own("stamp", build=8)) == (1, 2)
    log = game.lua.eval("package.loaded.mhfu_port.ports.zin.log")
    assert list(log.values())[:3] == ["move stamp", "move nope", "move stamp forced"]
    assert game.moves == []


def test_a_reload_applies_nothing_twice(game):
    game.send(MOVE, slot=2)
    game.lua.execute(SCRIPT.read_text())
    game.tick()
    assert game.moves == [(game.slots[2], BR + CB.MOVE)]
