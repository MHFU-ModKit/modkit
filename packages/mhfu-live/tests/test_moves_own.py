# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`moves.play_own`: a port's own move asked for by name through the bridge."""

from types import SimpleNamespace

import pytest
from mhfu import addresses
from mhfu.memory import Image
from mhfu_live import framework, moves
from mhfu_live.shell_anim import MAGIC, Opcode

MON = addresses.RAM.start + 0x90_0000  # inside the fake's memory
BR, CB = addresses.CLI_BRIDGE_BLOCK, addresses.CLI_BRIDGE


class Bridge:
    """cli_bridge.lua's side: CMD 4 with ARG 1 answers RESULT 1 for the names in `own`, and 2
    (stale) to the first `stale` asks for a build."""

    def __init__(self, fake, own: set[str], acks: bool = True, stale: int = 0) -> None:
        self.fake, self.own, self.acks, self.stale = fake, own, acks, stale
        self.asked: list[tuple[int, str, bool]] = []
        fake.memory.extend(bytes(BR + 0x100 - fake.base - len(fake.memory)))
        fake.poke("I", addresses.ENTITY_REGISTRY + 4, MON)
        fake.poke("I", MON + addresses.ENTITY.VTABLE, addresses.TIGREX_VTABLE)
        fake.on_read.append(self.tick)

    def tick(self, address: int) -> None:
        fake = self.fake
        if address != BR + CB.ACK or not self.acks:
            return
        magic, seq, cmd, slot, arg, build = fake.peek("6I", BR)
        if magic == MAGIC and fake.peek("I", BR + CB.ACK) != (seq,):
            name = bytes(fake.peek(f"{CB.NAME.count}s", BR + CB.NAME)[0]).split(b"\0")[0].decode()
            if cmd == Opcode.MOVE and arg & moves.OWN:
                self.asked.append((slot, name, bool(arg & moves.FORCE)))
                stale = build != 0 and self.stale > 0
                self.stale -= stale
                fake.poke("I", BR + CB.RESULT, moves.STALE if stale else int(name in self.own))
            fake.poke("I", BR + CB.ACK, seq)


def test_play_own(live_session, fake):
    game = Bridge(fake, {"stamp"})
    assert moves.play_own(live_session, "stamp")
    assert not moves.play_own(live_session, "howl", force=True)
    assert game.asked == [(1, "stamp", False), (1, "howl", True)]


def test_no_monster_or_bad_name(live_session, fake):
    game = Bridge(fake, {"stamp"})
    assert not moves.play_own(live_session, "stamp", slot=2)
    assert not moves.play_own(live_session, "x" * (CB.NAME.count or 0))
    assert game.asked == []


def test_no_ack(live_session, fake):
    Bridge(fake, {"stamp"}, acks=False)
    with pytest.raises(TimeoutError):
        moves.play_own(live_session, "stamp")


def test_a_build_waits_for_the_module(live_session, fake):
    game = Bridge(fake, {"stamp"}, stale=2)
    assert moves.play_own(live_session, "stamp", build=7)
    assert len(game.asked) == 3
    game.stale = 99
    with pytest.raises(moves.Stale):
        moves.play_own(live_session, "stamp", build=7, wait=0.3)


def framework_memory(*cells: tuple[int, int]) -> Image:
    """The window above the PRX image, zeroed, with a u32 `value` at each (address, value)."""
    image = Image(bytes(framework.WINDOW), int(addresses.FRAMEWORK_PRX))
    for address, value in cells:
        image.write_u32(address, value)
    return image


def test_the_own_registry_is_found_by_its_magic() -> None:
    block = int(addresses.FRAMEWORK_PRX) + 0x4_0000
    mem = framework_memory((block + addresses.EM_MOVES.MAGIC, addresses.EM_MOVES_CANARY))
    found = moves.own_registry(mem)
    assert found is not None and found.base == block and found.magic == addresses.EM_MOVES_CANARY
    assert moves.own_registry(framework_memory()) is None


def test_a_magic_that_is_no_registry_is_refused() -> None:
    """The word in a table of constants, with a TAG_SLOT no slot or NO_OWN_MOVE can be."""
    block = int(addresses.FRAMEWORK_PRX) + 0x100
    mem = framework_memory(
        (block + addresses.EM_MOVES.MAGIC, addresses.EM_MOVES_CANARY),
        (block + addresses.EM_MOVES.TAG_SLOT, 0x1234),
    )
    assert moves.own_registry(mem) is None


def test_the_move_player_is_published_once_the_bridge_has_written_its_pointer() -> None:
    image = Image(bytes(0x1000), int(addresses.CLI_BRIDGE_BLOCK))
    session = SimpleNamespace(mem=image)
    assert moves.published(session) is None
    image.write_u32(int(addresses.CLI_BRIDGE_BLOCK) + addresses.CLI_BRIDGE.MOVE_STATE, 0x1234)
    state = moves.published(session)
    assert state is not None and state.base == 0x1234
