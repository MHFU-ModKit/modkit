# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""cli_bridge.lua on the simulator."""

from pathlib import Path

import pytest
from mhfu import addresses
from mhfu.structs import Screen
from mhfu_sim.world import World

SCRIPT = Path(__file__).parents[1] / "lua" / "tools" / "cli_bridge.lua"
MAGIC = 0x4D484252
FORCE, FREEZE, CLEAR, MOVE = 1, 2, 3, 4
MOVE_BLOCK = 0x09F00000  # noaddr
FREEZE_BITS = 0x10100
OTHER_BITS = 0x7
GATE = addresses.ENTITY.FREEZE_GATE
BR, CB = addresses.CLI_BRIDGE_BLOCK, addresses.CLI_BRIDGE


class Game:
    """The script loaded into a world with monsters at registry slots 1 and 2."""

    def __init__(self, world: World, port_lib: str | None = None) -> None:
        self.world = world
        self.monsters = {1: world.spawn("Tigrex"), 2: world.spawn("Giadrome")}
        self.seq = 0
        self.moves: list[tuple[int, int]] = []
        self.stops = 0
        self.wrapped = True
        world.stub("move_play", self._move_play)
        world.stub("move_stop", self._move_stop)
        world.stub("move_block", lambda: MOVE_BLOCK)
        if port_lib is not None:
            world.lua.execute(f"package.loaded.mhfu_port = {port_lib % self.monsters[1].base}")
        self.load()

    def load(self) -> None:
        assert self.world.load(SCRIPT), self.world.log

    def _move_play(self, ent: int, spec: int) -> bool:
        self.moves.append((ent, spec))
        return self.wrapped

    def _move_stop(self) -> bool:
        self.stops += 1
        return True

    def slot_base(self, slot: int) -> int:
        return self.monsters[slot].base

    def gate(self, slot: int) -> int:
        return self.world.memory.u32(self.slot_base(slot) + GATE)

    def set_gate(self, slot: int, bits: int) -> None:
        self.world.memory.write_u32(self.slot_base(slot) + GATE, bits)

    def word(self, offset: int) -> int:
        return self.world.memory.u32(BR + offset)

    def send(self, cmd: int, slot: int = 1, arg: int = 0, arg2: int = 0) -> None:
        """Write one command and run a tick; the script acks it."""
        self.seq += 1
        words = {CB.MAGIC: MAGIC, CB.SEQ: self.seq, CB.CMD: cmd, CB.SLOT: slot, CB.ARG: arg}
        words[CB.ARG2] = arg2
        for offset, value in words.items():
            self.world.memory.write_u32(BR + offset, value)
        self.tick()
        assert self.word(CB.ACK) == self.seq

    def tick(self) -> None:
        self.world.advance(0.5)

    def action(self, engine_choice: int, slot: int = 1) -> int:
        """The executor hook's answer for the monster in `slot`; the engine's without one."""
        answer = self.world.fire(
            "on_bigmonster_action", entity=self.monsters[slot], action_id=engine_choice
        )
        return engine_choice if answer is None else int(answer)


@pytest.fixture
def bridge_world() -> World:
    """A world in an area with the extra-RAM window, where the command block lives."""
    bridge = World(extra_ram=True)
    bridge.screen = Screen.IN_AREA
    return bridge


@pytest.fixture
def game(bridge_world: World) -> Game:
    return Game(bridge_world)


def test_clear_releases_the_action(game):
    game.send(FORCE, arg=0x2B)
    assert (game.word(CB.STATUS), game.action(5)) == (0x2B, 0x2B)
    assert game.action(5, slot=2) == 5
    game.send(CLEAR)
    game.tick()
    assert (game.word(CB.STATUS), game.action(5)) == (0, 5)


PORT_LIB = """{ ports = { zin = { name = "zin", ent = %d, log = {},
  latch = function(self, a1, uses) self.log[#self.log + 1] = a1 .. "x" .. uses end,
  release = function(self) self.log[#self.log + 1] = "release" end,
  move = function(self, name, opts)
    self.log[#self.log + 1] = "move " .. name .. (opts.force and " forced" or "")
    if opts.build ~= 0 and opts.build ~= 7 then return false, "stale" end
    return name == "stamp"
  end } } }"""


def test_a_ported_monster_is_forced_through_its_port(bridge_world: World) -> None:
    game = Game(bridge_world, PORT_LIB)
    game.send(FORCE, arg=101)
    game.send(FORCE, arg=102)
    game.send(CLEAR)
    log = game.world.lua.eval("package.loaded.mhfu_port.ports.zin.log")
    assert list(log.values()) == ["101x1073741823", "release", "102x1073741823", "release"]
    assert not game.world.calls("on_bigmonster_action")  # the port's hook stays the only one
    game.send(FORCE, slot=2, arg=7)
    assert game.action(5, slot=2) == 7


def test_freeze_off_unfreezes(game):
    game.set_gate(1, OTHER_BITS)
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
    game.set_gate(1, FREEZE_BITS)  # the engine's own, while forced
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
    assert game.word(CB.MOVE_STATE) == MOVE_BLOCK
    game.send(MOVE, slot=2)
    assert game.moves == [(game.slot_base(2), BR + CB.MOVE)]
    game.send(CLEAR)
    assert game.stops == 1


def test_own_move_by_name_through_the_port(bridge_world: World) -> None:
    game = Game(bridge_world, PORT_LIB)

    def own(name: str, slot: int = 1, arg: int = 1, build: int = 0) -> int:
        raw = name.encode().ljust(CB.NAME.count or 0, b"\0")
        for index, byte in enumerate(raw):
            game.world.memory.write_u8(BR + CB.NAME + index, byte)
        game.send(MOVE, slot=slot, arg=arg, arg2=build)
        return game.word(CB.RESULT)

    assert (own("stamp"), own("nope"), own("stamp", slot=2), own("stamp", arg=3)) == (1, 0, 0, 1)
    assert (own("stamp", build=7), own("stamp", build=8)) == (1, 2)
    log = game.world.lua.eval("package.loaded.mhfu_port.ports.zin.log")
    assert list(log.values())[:3] == ["move stamp", "move nope", "move stamp forced"]
    assert game.moves == []


def test_a_reload_applies_nothing_twice(game):
    game.send(MOVE, slot=2)
    game.load()
    game.tick()
    assert game.moves == [(game.slot_base(2), BR + CB.MOVE)]


def test_an_error_of_the_wrapped_tick_reaches_the_host(bridge_world: World) -> None:
    bridge_world.lua.execute('function mhfu_tick() error("broken mod", 0) end')
    game = Game(bridge_world, PORT_LIB)
    game.send(FORCE, slot=2, arg=7)  # the bridge still answers
    assert game.action(5, slot=2) == 7
    assert bridge_world.log[-1] == "[lua_host] mhfu_tick error: broken mod"
