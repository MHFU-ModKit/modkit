# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Play move in game: the port's clips and moves modules onto the memory stick as `mhfu-port
inject` writes them, then the running port asked for one of its own moves by name."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import inject
from mhfu_port import build, donors, hit_tables, layout, lua_modules, moves
from mhfu_port.build import Built
from mhfu_port.data import Data
from mhfu_port.donors import Prepared
from mhfu_port.manifest import Manifest

from mhfu_studio.monster import runtime

if TYPE_CHECKING:
    from mhfu_live.session import Session


def make(manifest: Manifest, games: Data) -> tuple[Prepared, Built]:
    """`manifest` with what its donor gives it, the lifted copies of its jumps being clips of the
    build, and that build."""
    prepared = donors.of_port(manifest).prepared(manifest, games)
    return prepared, build.build(prepared.manifest, games)


def deploy(prepared: Prepared, built: Built, games: Data, mods: Path) -> tuple[list[Path], int]:
    """What `make` made, its modules written into `mods/lib` where they changed, and
    `mhfu_port.lua` kept in step: what was written, and the build of the moves module now on the
    stick, the one the port must run. The game re-runs a changed module."""
    full = prepared.manifest
    container = hit_tables.shipped(mods, full.port.name)  # as `inject` left it
    out = lua_modules.write(prepared, built, mods / layout.LIB, games, container=container)
    lib = runtime.sync_library(mods, runtime.library())
    runtime.refresh_mod(full, mods)
    text = (mods / layout.LIB / moves.module_name(full)).read_text(encoding="utf-8")
    return (out if lib is None else [*out, lib]), moves.build_of(text)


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
