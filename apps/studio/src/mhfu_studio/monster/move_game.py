# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port to the game: what `mhfu-port inject` writes of it but the model onto the memory stick, and
Play move in game, the running port asked for one of its own moves by name."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import inject
from mhfu_port import layout, lua_modules, moves
from mhfu_port.brain.report import place_port
from mhfu_port.data import Data

from mhfu_studio.monster import runtime
from mhfu_studio.monster.port_build import Made

if TYPE_CHECKING:
    from mhfu_live.session import Session


def other_model(made: Made, mods: Path) -> str | None:
    """Why these modules do not fit the model on the stick, which `inject` puts there."""
    port = made.prepared.manifest.port
    there = inject.beside(mods, inject.INJECT_SUBDIR) / port.pac
    if there.is_file() and there.read_bytes() == made.model.pac:
        return None
    what = "another build of" if there.is_file() else "no"
    return f"the memory stick has {what} {port.name}'s model: save, then mhfu-port inject it once"


def deploy(made: Made, games: Data, mods: Path) -> tuple[list[Path], int]:
    """A port's script and modules onto the memory stick where they changed, and `mhfu_port.lua`
    kept in step: what was written, and the build of the moves module now there, the one the port
    must run. The game re-runs a changed module."""
    full, name = made.prepared.manifest, made.prepared.manifest.port.name
    container = None if made.brain is None else made.brain.container
    texts = lua_modules.texts(made.prepared, made.model, games, container=container)
    folder = inject.port_brain_beside(mods, name).parent
    out = place_port(
        None if made.brain is None else (made.brain, folder), full, texts, mods / layout.LIB
    )
    lib = runtime.sync_library(mods, runtime.library())
    runtime.refresh_mod(full, mods)
    return (out if lib is None else [*out, lib]), moves.build_of(texts[moves.module_name(full)])


def play_own(session: Session, name: str, force: bool = False, build: int = 0) -> bool:
    """`mhfu_live.moves.play_own`: False when no port rides the big monster or it has no own
    move `name`; `force` plays it at once even before combat; `build` waits for that moves
    module. The seam the tests fake."""
    from mhfu_live import moves as live

    return live.play_own(session, name, force=force, build=build)


class Running:
    """Whether a PPSSPP is there to ask (`$MHFU_LANE`'s, else one on this machine), from a
    process scan made at most every `ttl` seconds."""

    def __init__(self, ttl: float = 2.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl, self.clock = ttl, clock
        self._seen: tuple[float | None, bool] = (None, False)

    def __call__(self) -> bool:
        last_time, seen = self._seen
        now = self.clock()
        if last_time is None or now - last_time >= self.ttl:
            from ppsspp_debug import emulators

            lane = inject.lane()
            seen = bool(lane.processes() if lane is not None else emulators())
            self._seen = (now, seen)
        return seen
