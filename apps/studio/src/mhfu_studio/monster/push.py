# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Push a port's hit tables into the running game through the debugger: `hit_tables.plan`'s block,
written over the one the port's runtime holds and read back by `mhfu.writes.apply`. Nothing goes
on the stick.

The block is found through the species row that leads to its hurtboxes (the port's number, or the
host it stands in for) and refused unless a block of that size and layout lies there, so the game's
own tables are never written. A record
lever applies from the next attack a move spawns (`ATTACK_TABLE_SETTER` copies the record then);
volume sets and grids are read where they lie (an attack node keeps a pointer to its set).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from mhfu import addresses
from mhfu.structs import Game
from mhfu.writes import Pushed, Refused, apply
from mhfu_port import hit_tables
from mhfu_port.hit_tables import Block, Brought, Host
from mhfu_port.manifest import Manifest

ATTACH_TIMEOUT = 5.0
"""Seconds to wait for the debugger before a push gives up."""
STALE = (
    "the game holds no block of this port's size and layout ({why}): boot with its mod running and"
    " its build current, then be in the quest"
)
"""The refusal when a guard fails; `mhfu.writes.apply` fills in `why`."""


@contextmanager
def attach() -> Iterator[tuple[Game, str]]:
    """The game in `$MHFU_LANE`'s lane, else the PPSSPP on this machine; never starts one."""
    from mhfu_live.rig import running
    from mhfu_live.session import Launcher, Session

    launcher = Launcher.from_env()
    where = f"lane {launcher.lane}" if launcher.lane is not None else "this machine"
    if not running(launcher):
        hint = "" if launcher.lane is not None else " (set MHFU_LANE for a lane's)"
        raise Refused(f"no game attached: no PPSSPP with its debugger runs on {where}{hint}")
    try:
        session = Session.launch(launcher, stop_on_exit=False, timeout=ATTACH_TIMEOUT)
    except (ConnectionError, TimeoutError, OSError) as error:
        raise Refused(f"no game attached on {where}: {error}") from None
    with session:
        yield session.game, f"{where}'s game"


def block_at(game: Game, block: Block) -> int:
    """Where the block lies if the game holds it, from the hurtbox pointer of the row that leads
    to it; `Refused` where that is no place for one."""
    row = addresses.SPECIES_TABLE + block.number * addresses.SPECIES.stride
    at = game.mem.u32(row + addresses.SPECIES.HURTBOX_SET) - block.tables["hurtboxes"]
    if at < addresses.RAM.start:
        raise Refused(STALE.format(why=f"no row leads to one for species 0x{block.number:02X}"))
    return at


def to_game(
    manifest: Manifest, host: Host | None, source: str = "", brought: Brought | None = None
) -> Pushed:
    """`manifest`'s block into the running game; `Refused` (or `ManifestError`) says why not."""
    block = hit_tables.plan(manifest, host, source, brought)
    with attach() as (game, where):
        writes = hit_tables.push_plan(block, block_at(game, block))
        return apply(game.mem, writes, where, STALE)
