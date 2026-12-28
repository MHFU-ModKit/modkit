# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which attack each handler of a big-monster overlay spawns. The attack itself is data
(`mhfu.hitbox`); the id a handler asks for is the literal it passes to its species' attack
spawner, one of game_task's per-species node constructors (ATTACK_SPAWNERS).

Only the spawner-to-table joins of em75 (TIGREX_ATTACK_SPAWN) and em01 are traced in the running
game; XX
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from rabbitizer import InstrId

from .. import addresses, hitbox
from ..files import GAME_TASK, Extracted
from ..hitbox import AttackTable
from ..memory import Memory
from ..mips import Code, Gpr
from .effects import literal

__all__ = [
    "SPAWNERS",
    "Site",
    "Spawner",
    "by_handler",
    "extras",
    "family",
    "fit",
    "spawner",
    "tables",
]

SPAWNERS = range(addresses.ATTACK_SPAWNERS, addresses.ATTACK_SPAWNERS_END)
ID = Gpr.a2
"""The register every spawner takes the attack id in."""
MIN_IDS = 3
"""A moveset's spawner is called with at least this many distinct literals; the constructors
several overlays share are not."""


@dataclass(frozen=True)
class Site:
    site: int
    id: int | None
    """The literal attack id, None where the code computes it."""
    function: int
    """The function holding the call."""


@dataclass
class Spawner:
    function: int
    sites: list[Site] = field(default_factory=list)

    @property
    def ids(self) -> list[int]:
        """The distinct literal ids."""
        return sorted({site.id for site in self.sites if site.id is not None})

    @property
    def literal(self) -> int:
        """Sites passing a literal id."""
        return sum(site.id is not None for site in self.sites)

    @property
    def moveset(self) -> bool:
        return len(self.ids) >= MIN_IDS


def family(code: Code) -> dict[int, Spawner]:
    """Every ATTACK_SPAWNERS function the overlay calls, with its call sites."""
    out: dict[int, Spawner] = {}
    for call in code.calls:
        if call.target is not None and call.target in SPAWNERS:
            spawn_info = out.setdefault(call.target, Spawner(call.target))
            spawn_info.sites.append(
                Site(call.site, literal(code, call.site, ID), code.function(call.site).start)
            )
    return dict(sorted(out.items()))


def spawner(code: Code) -> Spawner | None:
    """The species' own spawner: of those called like a moveset, the one with the most
    literal sites."""
    return max(
        (candidate for candidate in family(code).values() if candidate.moveset),
        key=lambda candidate: (candidate.literal, -candidate.function),
        default=None,
    )


def extras(code: Code, main: Spawner | None) -> list[Spawner]:
    """The other spawners the overlay calls (em75's projectiles); not joined to a table."""
    return [
        extra
        for function_start, extra in family(code).items()
        if main is None or function_start != main.function
    ]


def by_handler(code: Code) -> dict[int, list[int]]:
    """Function -> the literal attack ids it passes to the species' spawner."""
    spawn_info = spawner(code)
    out: dict[int, set[int]] = defaultdict(set)
    for site in [] if spawn_info is None else spawn_info.sites:
        if site.id is not None:
            out[site.function].add(site.id)
    return {function_start: sorted(ids) for function_start, ids in sorted(out.items())}


def tables(game: Extracted, species: int) -> list[AttackTable]:
    """The attack tables of an overlay's species: those its overlay passes to the setter, else
    the one game_task's own node class passes for it (em01, em33)."""
    ovl = game.species_overlay(species)
    code = Code(ovl, ovl.text)
    if found := hitbox.tables(ovl, code):
        return found
    main = spawner(code)
    if main is None:
        return []
    task = game.overlay(GAME_TASK)
    task_code = Code(task, task.text)
    calls = _setter_calls(task_code, game.eboot(), main.function)
    return hitbox.tables(task, task_code, calls)


def _setter_calls(code: Code, eboot: Memory, function: int) -> list[int]:
    """The setter calls in the INIT of the node classes the spawner at `function` builds."""
    body = code.function(function)
    built = [call.target for call in code.calls if call.site in body]
    vtables = {
        code.constant(ins.vram, ins.rt)
        for target in built
        if target is not None and target in code.text
        for ins in code.span(code.function(target))
        if ins.uniqueId == InstrId.cpu_sw and ins.getProcessedImmediate() == 0
    }
    inits = [
        code.function(eboot.u32(vtable + addresses.ATTACK_NODE_VTABLE.INIT))
        for vtable in vtables
        if vtable
    ]
    return [site for site in hitbox.setter_calls(code) if any(site in init for init in inits)]


def fit(spawn_info: Spawner | None, table: AttackTable | None) -> str:
    """How far the spawner's ids join the table: `measured` (em75, traced in the running game),
    `consistent`, `ids_exceed_table`, `no_spawner` or `no_table`."""
    if spawn_info is None:
        return "no_spawner"
    if table is None:
        return "no_table"
    if spawn_info.function == addresses.TIGREX_ATTACK_SPAWN:
        return "measured"
    return (
        "consistent"
        if spawn_info.ids and spawn_info.ids[-1] < len(table.attacks)
        else "ids_exceed_table"
    )
