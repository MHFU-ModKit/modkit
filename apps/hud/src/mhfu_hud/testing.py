# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A fake PPSSPP with a quest in its memory, for the HUD's tests and its offline task.

`python -m mhfu_hud.testing serve` serves it on a free port (printed) until stdin closes, and
`check` reads a staged size back from it: `hud --agent DIR --port P` then runs with no game.
Every byte is written here; no game data.
"""

from __future__ import annotations

import argparse
import struct
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mhfu import addresses
from mhfu.memory import Live
from mhfu.structs import Entity, Screen
from ppsspp_debug import Client
from ppsspp_debug.testing import FakePPSSPP, ThreadedFake
from ui_driver.client import Client as DriverClient
from ui_driver.transport import Session

from mhfu_hud.agent import Driven
from mhfu_hud.app import HUDApp

BASE = addresses.RAM.start + 0x80_0000  # user memory, as the mhfu live tests use
SIZE = 0x180_0000
MON = BASE + 0x90_0000
TIGREX, POPO = 0x4B, 0x46
E = addresses.ENTITY
LIMIT = 30.0
"""Seconds before a driven loop is ended."""


class Quest(FakePPSSPP):
    """A fake PPSSPP in a quest: the player in snowy area 99, a Tigrex in slot 1, a Popo herd of
    one in slot 2."""

    def __init__(self) -> None:
        super().__init__(base=BASE, size=SIZE)
        self.tigrex, self.popo = MON, MON + 0x2000
        poke = self.poke
        poke("B", addresses.SCREEN_STATE, Screen.IN_AREA)
        poke("H", addresses.AREA_INDEX, 99)
        poke("H", addresses.PLAYER_STAMINA, 150)
        player = addresses.PLAYER_ENTITY
        poke("I", player + E.VTABLE, addresses.PLAYER_QUEST_VTABLE)
        poke("3f", player + E.POSITION, 18490.0, 0.0, 12600.0)
        rot = [0.0] * 12
        rot[8] = rot[10] = 1.0
        poke("12f", player + E.ROTATION, *rot)
        poke("HH", player + E.HP_CAP, 120, 150)
        poke("H", player + E.HP, 100)
        poke("I", addresses.PLAYER_BAG, 0x00010040)
        poke("H", addresses.SHARPNESS, 80)
        poke("H", addresses.SHARPNESS_MAX, 150)
        poke("B", addresses.SHARPNESS_TIER, 1)
        poke("I", addresses.QUEST_SINGLETON + addresses.QUEST.TIMER, 30 * 60 * 35)
        target = addresses.QUEST_SINGLETON + addresses.QUEST.TARGETS
        poke("I", target + addresses.QUEST_TARGET.EM_ID, TIGREX)
        poke("H", target + addresses.QUEST_TARGET.COUNT, 1)
        rows = [
            (self.tigrex, addresses.TIGREX_VTABLE, TIGREX, 2400, (0x413, 0x4DB, 0x5A3)),
            (self.popo, addresses.POPO_VTABLE, POPO, 102, (1011, 1111, 0)),
        ]
        for slot, (base, vtable, species, health, inputs) in enumerate(rows, start=1):
            poke("I", addresses.ENTITY_REGISTRY + 4 * slot, base)
            poke("I", base + E.VTABLE, vtable)
            poke("B", base + E.SPECIES, species)
            poke("H", base + E.HP, health)
            poke("H", base + E.MAX_HP, health)
            poke("3f", base + E.POSITION, 18000.0 + slot * 300, 0.0, 12000.0)
            poke("3f", base + E.RENDER_SCALE, 1.1, 1.1, 1.1)
            poke("3H", base + E.ANIM_INPUT, *inputs)
            poke("BB", base + E.MAIN_STATE, 8, 3)
            poke("I", base + E.HERD_MEMBERS, MON + 0x4000)
        sight = (
            addresses.SPECIES_TABLE
            + TIGREX * addresses.SPECIES.step
            + addresses.SPECIES.SIGHT_RADIUS
        )
        poke("f", sight, 2700.0)

    def poke(self, fmt: str, address: int, *values: object) -> None:
        struct.pack_into("<" + fmt, self.memory, address - self.base, *values)

    def peek(self, fmt: str, address: int) -> tuple[Any, ...]:
        return struct.unpack_from("<" + fmt, self.memory, address - self.base)

    @property
    def writes(self) -> list[dict[str, Any]]:
        return [message for message in self.received if message["event"].startswith("memory.write")]


def tigrex_size(port: int) -> float:
    """The Tigrex's drawn size in the fake on `port`, read through its debugger."""
    client = Client.connect("127.0.0.1", port, timeout=5.0)
    try:
        return Entity(Live(client), MON).render_scale[0]
    finally:
        client.close()


def drive(
    app: HUDApp, script: Callable[[DriverClient], Any], root: Path, limit: float = LIMIT
) -> Any:
    """`script(client)` against `app`, whose loop runs here until the script ends."""
    session = Session(root / "session")
    session.root.mkdir()
    driven = Driven(app, session)
    done: dict[str, Any] = {}

    def run_script() -> None:
        try:
            done["result"] = script(DriverClient(driven.handle))
        except BaseException as error:  # re-raised on the caller's thread
            done["error"] = error
        finally:
            app.running = False

    thread = threading.Thread(target=run_script, name="driver-script")
    watchdog = threading.Timer(limit, lambda: setattr(app, "running", False))
    watchdog.start()
    app.running = True
    thread.start()
    try:
        driven.run()
    finally:
        watchdog.cancel()
        thread.join(5.0)
    if "error" in done:
        raise done["error"]
    assert "result" in done, "the loop was ended by the time limit"
    return done["result"]


def main(argv: Sequence[str] | None = None) -> int:
    """`serve`: the fake until stdin closes; `check`: the Tigrex's size against `--size`."""
    parser = argparse.ArgumentParser(prog="python -m mhfu_hud.testing", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="serve the quest fake on a free port; prints the port")
    check = commands.add_parser("check", help="exit 0 when the Tigrex has the staged size")
    check.add_argument("--port", type=int, required=True)
    check.add_argument("--size", type=float, required=True)
    args = parser.parse_args(argv)
    if args.command == "check":
        got = tigrex_size(args.port)
        print(f"Tigrex size {got:.3f}")
        return 0 if abs(got - args.size) < 1e-3 else 1
    with ThreadedFake(Quest()) as served:
        print(served.fake.port, flush=True)
        sys.stdin.read()
    return 0


if __name__ == "__main__":
    sys.exit(main())
