# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A hit census of one big monster in the running game: per (main, sub) pair, how often the
monster entered it, the attack nodes it spawned there, the hits on the hunter and the damage,
with the monster's distance to the hunter at each spawn.

    t = target(monster.vtable, Extracted.find())      # the breakpoints for this species
    c = run(s, monster, t, seconds=60, keep=Keeper(s, monster, summon))
    print(report(c))

Five log-only breakpoints in one trace, so the game keeps running:
- SET_AI_STATE, the one writer of the pair: entries and dwell;
- the species' attack spawner `(unused, entity, id)`: spawns, the metric of a move that attacks;
- ATTACK_TABLE_SETTER `(node, entity, id, table)`, called for every node of every species,
  also the ones another spawner builds (a shock wave, a projectile): which node a hit came from;
- APPLY_HP_DELTA `(entity, delta)` on the hunter: hits, a negative delta;
- ACTION_EXECUTOR `(entity, action)`: clip starts, the line still showing the clip it ends.
Each line also logs the monster's pair, its part-0 input and clip, and both positions. Never arm
another debugger connection meanwhile: PPSSPP logs to the newest one only.

A zero is not a result until its breakpoint is known to fire, so a census counts the lines each
breakpoint logged (`fired`) and `Census.warnings` names every one that logged nothing.
"""

from __future__ import annotations

import math
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from mhfu import addresses, hitbox
from mhfu.em import attacks
from mhfu.em.abi import Engine
from mhfu.entries import ACTION_INPUT_BASE
from mhfu.files import Extracted, em_label
from mhfu.mips import float_of, signed
from mhfu.structs import BigMonster
from ppsspp_debug import Hit

from mhfu_live import observe
from mhfu_live.session import Session

__all__ = [
    "BRING",
    "CLIP",
    "Event",
    "FORMAT",
    "HP",
    "Keeper",
    "NODE",
    "NoSpawner",
    "Place",
    "Playing",
    "REACH",
    "SPAWN",
    "STATE",
    "Target",
    "WRAP",
    "census",
    "parse",
    "report",
    "run",
    "target",
]

Pair = tuple[int, int]
STATE, SPAWN, NODE, HP, CLIP = "state", "spawn", "node", "hp", "clip"
KINDS = (STATE, SPAWN, NODE, HP, CLIP)
FORMAT = 3
"""The version of `Census.to_json`: a reader of its events asks for this one."""
REACH = 800.0
"""Units from the monster to the hunter within which a spawn counts as in reach; a charge reaches
645."""
NODE_WINDOW = 3.0
"""Seconds after an attack node is built in which a hit on the hunter is credited to its pair."""
TRIP = 15
"""A drop under this with no node of the monster's before it is the hunter walked into it."""
BRING = 450.0
"""Units from the hunter a `Keeper`'s summon puts the monster."""
LOOK = 1.0
"""Emulated seconds between the keeper's looks."""
CHECK = 0.25
"""Wall seconds between looks at the clock while the log is busy; an idle log looks every DRAIN."""
WALL_FACTOR, WALL_SLACK = 4.0, 60.0
"""A window ends after this many wall seconds per emulated one, plus the slack: a game stuck on
a menu logs nothing and its clock does not move."""
WRAP, DRAIN = observe.WRAP, observe.DRAIN
FIELDS = 19
"""Words of a log line (`log_format`)."""


class NoSpawner(LookupError):
    """The species' attack spawner cannot be found, so its spawns cannot be counted."""


@dataclass(frozen=True)
class Target:
    """What a census arms for one species of monster."""

    spawner: int
    """The species' attack spawner."""
    species: int | None = None
    """The overlay's species (em number), None where only the address list was read."""
    tags: Mapping[int, str] = field(default_factory=dict)
    """Attack table handle -> a node id's suffix: none for the overlay's own moveset, `@tN` for
    its other tables, anything else shows as `@` and the handle."""

    @property
    def kinds(self) -> dict[int, str]:
        """Breakpoint address -> the kind of line it logs."""
        return {
            int(addresses.SET_AI_STATE): STATE,
            self.spawner: SPAWN,
            int(addresses.ATTACK_TABLE_SETTER): NODE,
            int(addresses.APPLY_HP_DELTA): HP,
            int(addresses.ACTION_EXECUTOR): CLIP,
        }

    def tag(self, handle: int) -> str:
        return self.tags.get(handle, f"@{handle:08X}")


def target(vtable: int, game: Extracted | None = None) -> Target:
    """The breakpoints for the monster class at `vtable`. em75's spawner is an address of the
    list; any other species' is the one its overlay calls like a moveset (`mhfu attacks`), which
    needs the extracted game. Raises `NoSpawner` for a species with no attack spawner."""
    if game is None:
        if vtable != int(addresses.TIGREX_VTABLE):
            raise NoSpawner(
                f"the monster's class {vtable:#x} is not em75's, whose spawner is known "
                "offline: the others' are read from the game, which is not extracted here "
                "(pass --data or set MHFU_DATA)"
            )
        return Target(int(addresses.TIGREX_ATTACK_SPAWN), 75)
    engine = Engine.load(game)
    species = next(
        (
            species_id
            for species_id, owner in engine.owners.items()
            if owner.vtable.address == vtable
        ),
        None,
    )
    if species is None:
        raise NoSpawner(f"no species overlay owns the entity class at {vtable:#x}")
    spawner = attacks.spawner(engine.codes[species])
    if spawner is None:
        raise NoSpawner(f"{em_label(species)} has no attack spawner: it spawns no attack nodes")
    return Target(spawner.function, species, table_tags(game, species))


def table_tags(game: Extracted, species: int) -> dict[int, str]:
    """The overlay's attack tables by handle: its moveset's (the primary one) ``, the rest `@tN`."""
    tables = hitbox.tables(game.species_overlay(species))
    primary = hitbox.primary_table(tables)
    return {
        table.handle: "" if table is primary else f"@t{index}" for index, table in enumerate(tables)
    }


# --- the log ---


def log_format(entity: int) -> str:
    """What each breakpoint logs: `observe.log_format`'s clock, $ra, pair and a0..a3, then the
    monster's part-0 input, its `Place` and part 0's `Playing`."""

    def word(address: int, size: int) -> str:
        return f"{{[{address:#x},{size}]}}"

    monster = entity + int(addresses.ENTITY.POSITION)
    hunter = int(addresses.PLAYER_ENTITY) + int(addresses.ENTITY.POSITION)
    clip = entity + int(addresses.ENTITY.CLIP_BLOCKS)
    here = [
        word(entity + int(addresses.ENTITY.ANIM_INPUT), 2),
        word(monster, 4),
        word(monster + 8, 4),
        word(entity + int(addresses.ENTITY.YAW), 2),
        word(hunter, 4),
        word(hunter + 8, 4),
        word(entity + int(addresses.ENTITY.SIZE_SCALE), 4),
        word(clip + int(addresses.CLIP_BLOCK.NODE), 4),
        word(clip + int(addresses.CLIP_BLOCK.PHASE), 4),
        word(clip + int(addresses.CLIP_BLOCK.END), 4),
        word(entity + int(addresses.ENTITY.ANIM_MODE), 2),
        word(entity + int(addresses.ENTITY.ANIM_SPEED), 2),
    ]
    return " ".join([observe.log_format(entity), *here])


class Place(NamedTuple):
    """Where the monster and the hunter stood."""

    x: float
    z: float
    yaw: int
    """The monster's `ENTITY.YAW`, 0x10000 = one turn."""
    hunter_x: float
    hunter_z: float
    size: float = 1.0
    """The monster's `ENTITY.SIZE_SCALE`: a clip carries it that many times its own way."""


class Playing(NamedTuple):
    """The clip part 0 plays, as a line shows it."""

    node: int
    phase: float
    """The clip frame its cursor stands at."""
    end: float
    """Its last clip frame."""
    start: int
    """The clip frame it was started at."""
    blend: int
    """AI frames it was blended in over; 0: cut."""


@dataclass(frozen=True)
class Event:
    """One line of the log."""

    kind: str
    time: float
    """Emulated seconds since the window began."""
    pair: Pair
    """The monster's pair when it logged: for a pair change, the one it left."""
    entry: int | None
    """The executor entry its part 0 played; None below ACTION_INPUT_BASE."""
    dist: float
    """From the monster to the hunter in x and z."""
    entered: Pair | None = None
    """STATE: the pair entered."""
    id: int | None = None
    """SPAWN, NODE: the attack id."""
    table: int | None = None
    """NODE: the attack table's handle."""
    delta: int | None = None
    """HP: the signed change of the hunter's HP."""
    clip: Playing | None = None
    """What part 0 played when the line was logged; CLIP: the clip that ends here."""
    place: Place | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "k": self.kind,
            "t": round(self.time, 3),
            "pair": list(self.pair),
            "entry": self.entry,
            "dist": round(self.dist, 1),
        }
        if self.entered is not None:
            out["to"] = list(self.entered)
        for name in ("id", "table", "delta"):
            if (value := getattr(self, name)) is not None:
                out[name] = value
        if self.clip is not None:
            node, phase, end, start, blend = self.clip
            out["clip"] = [node, round(phase, 2), round(end, 2), start, blend]
        if self.place is not None:
            *where, size = self.place
            out["at"] = [*(round(value, 1) for value in where), round(size, 3)]
        return out


def parse(hit: Hit, start: int, entity: int, kinds: Mapping[int, str]) -> Event | None:
    """A hit logged in `log_format`; None for any line that is not about the monster or the
    hunter (the monster's own HP changes, say) or not in the format."""
    try:
        words = [int(word, 16) for word in (hit.message or "").split()]
    except ValueError:
        return None
    kind = kinds.get(hit.pc or hit.address)
    if kind is None or len(words) != FIELDS:
        return None
    usec, _ra, pair, a0, a1, a2, a3, anim = words[:8]
    playing_node, phase, end, start_frame, blend = words[14:]
    x, z, hunter_x, hunter_z, size = map(float_of, (*words[8:10], *words[11:14]))
    place = Place(x, z, words[10], hunter_x, hunter_z, size)
    common: dict[str, Any] = {
        "time": ((usec - start) % WRAP) / 1e6,
        "pair": (pair & 0xFF, pair >> 8),
        "entry": anim - ACTION_INPUT_BASE if anim >= ACTION_INPUT_BASE else None,
        "dist": math.hypot(x - hunter_x, z - hunter_z),
        "place": place,
        "clip": Playing(playing_node, float_of(phase), float_of(end), start_frame, blend),
    }
    if kind == STATE and a0 == entity:
        return Event(kind, entered=(a1 & 0xFF, a2 & 0xFF), **common)
    if kind == SPAWN and a1 == entity:
        return Event(kind, id=a2, **common)
    if kind == NODE and a1 == entity:
        return Event(kind, id=a2, table=a3, **common)
    if kind == HP and a0 == int(addresses.PLAYER_ENTITY):
        return Event(kind, delta=signed(a1), **common)
    if kind == CLIP and a0 == entity:
        return Event(kind, **common)
    return None


# --- the accounting ---


@dataclass
class PairRow:
    entries: int = 0
    dwell_seconds: float = 0.0
    spawns: int = 0
    spawn_in_reach: int = 0
    spawn_ids: Counter[int] = field(default_factory=Counter)
    nodes: int = 0
    node_in_reach: int = 0
    node_ids: Counter[str] = field(default_factory=Counter)
    """Attack ids with their table's tag: `6`, `2@t1`."""
    hits: int = 0
    hits_in_reach: int = 0
    damage: int = 0
    deltas: list[int] = field(default_factory=list)
    durations: list[float] = field(default_factory=list)
    """Seconds each entry of the pair lasted: until the next pair change, the last until the
    window's end. The pair the window found the monster in has no entry, so no duration."""

    @property
    def ids(self) -> Counter[str]:
        """What the pair spawned: its nodes' ids, else its spawner's."""
        return self.node_ids or Counter({str(key): value for key, value in self.spawn_ids.items()})

    def to_json(self) -> dict[str, Any]:
        return {
            "entries": self.entries,
            "dwell_s": round(self.dwell_seconds, 1),
            "spawns": self.spawns,
            "spawn_in_reach": self.spawn_in_reach,
            "spawn_ids": {str(key): value for key, value in sorted(self.spawn_ids.items())},
            "nodes": self.nodes,
            "node_in_reach": self.node_in_reach,
            "node_ids": dict(sorted(self.node_ids.items())),
            "hits": self.hits,
            "hits_in_reach": self.hits_in_reach,
            "damage": self.damage,
            "hit_deltas": sorted(self.deltas),
            "durations_s": [round(seconds, 3) for seconds in self.durations],
        }


@dataclass
class Census:
    seconds: float
    reach: float
    pairs: dict[Pair, PairRow] = field(default_factory=dict)
    fired: Counter[str] = field(default_factory=Counter)
    """Lines each breakpoint logged, whatever they said."""
    trips: Counter[Pair] = field(default_factory=Counter)
    """Hits under TRIP not credited to a node: the hunter was walked into."""
    loose: list[Event] = field(default_factory=list)
    """Hits credited to the current pair for want of a node of the monster's before them."""
    ended: str = "time"
    """`time`, or why a window ended early: `dead`, `left` (the hunter left the area), `slow`."""
    skipped: int = 0
    """Lines not about the monster or the hunter, or not in the format."""
    dropped: int = 0
    """Lines lost because the log was read too slowly."""
    events: list[Event] = field(default_factory=list)

    def total(self, name: str) -> int:
        return sum(getattr(pair_row, name) for pair_row in self.pairs.values())

    @property
    def warnings(self) -> list[str]:
        """Each breakpoint that logged nothing, with what else says whether it is dead."""
        said = {
            STATE: "no pair change",
            SPAWN: "no attack spawned",
            NODE: "no attack node built",
            HP: "no HP change of the hunter",
            CLIP: "no clip started",
        }
        out = []
        for kind in KINDS:
            if not self.fired[kind]:
                out.append(
                    f"the {kind} breakpoint logged nothing: {said[kind]} in {self.seconds:.0f} s, "
                    "or it did not take"
                )
        if self.fired[NODE] and not self.fired[SPAWN]:
            out.append(
                "nodes were built but the spawner logged nothing: another spawner's, or dead"
            )
        if self.fired[SPAWN] and not self.fired[NODE]:
            out.append(
                "the spawner logged but no node was built: all out of section, or the setter's"
            )
        reach = self.total("spawn_in_reach")
        if reach and not self.fired[HP]:
            out.append(f"{reach} spawn(s) in reach and not one HP change: misses, or HP is dead")
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "seconds": round(self.seconds, 1),
            "reach": self.reach,
            "ended": self.ended,
            "fired": {kind: self.fired[kind] for kind in KINDS},
            "skipped": self.skipped,
            "dropped": self.dropped,
            "warnings": self.warnings,
            "pairs": {
                f"{pair[0]},{pair[1]}": pair_row.to_json()
                for pair, pair_row in sorted(self.pairs.items())
            },
            "trips": {f"{pair[0]},{pair[1]}": count for pair, count in sorted(self.trips.items())},
            "loose_hits": [event.to_json() for event in self.loose],
            "events": [event.to_json() for event in self.events],
        }


def census(
    events: Sequence[Event],
    seconds: float,
    reach: float = REACH,
    tag: Callable[[int], str] = lambda handle: f"@{handle:08X}",
) -> Census:
    """The accounting of a window of `seconds`. A pair's dwell runs from one change to the next
    (the first from the window's start); a hit is credited to the pair that built the monster's
    last node within NODE_WINDOW, else to the pair it was in."""
    out = Census(seconds, reach, events=list(events))
    out.fired.update(logged_event.kind for logged_event in events)

    def row(pair: Pair) -> PairRow:
        return out.pairs.setdefault(pair, PairRow())

    held: Pair | None = None
    since, entered = 0.0, False
    node: Event | None = None
    for event in events:
        if event.kind == STATE and event.entered is not None:
            held = event.pair if held is None else held
            row(held).dwell_seconds += event.time - since
            if entered:
                row(held).durations.append(event.time - since)
            held, since, entered = event.entered, event.time, True
            row(event.entered).entries += 1
        elif event.kind == SPAWN and event.id is not None:
            pair_row = row(event.pair)
            pair_row.spawns += 1
            pair_row.spawn_ids[event.id] += 1
            pair_row.spawn_in_reach += event.dist <= reach
        elif event.kind == NODE and event.id is not None and event.table is not None:
            pair_row = row(event.pair)
            pair_row.nodes += 1
            pair_row.node_ids[f"{event.id}{tag(event.table)}"] += 1
            pair_row.node_in_reach += event.dist <= reach
            node = event
        elif event.kind == HP and event.delta is not None and event.delta < 0:
            owner = event.pair
            if node is not None and event.time - node.time <= NODE_WINDOW:
                owner = node.pair
            elif -event.delta < TRIP:
                out.trips[owner] += 1
            else:
                out.loose.append(event)
            pair_row = row(owner)
            pair_row.hits += 1
            pair_row.hits_in_reach += event.dist <= reach
            pair_row.damage -= event.delta
            pair_row.deltas.append(event.delta)
    if held is not None:
        row(held).dwell_seconds += seconds - since
        if entered:
            row(held).durations.append(seconds - since)
    return out


# --- the window ---


def run(
    session: Session,
    monster: BigMonster,
    aim: Target,
    seconds: float,
    *,
    reach: float = REACH,
    keep: Callable[[], str] | None = None,
) -> Census:
    """Trace `monster` for `seconds` of emulated time, then `census` it. `keep` is called every
    LOOK emulated seconds and returns `ok` or the reason to end the window early."""
    client, entity = session.client, monster.base
    kinds = aim.kinds
    condition = f"a0 == {entity:#x} || a1 == {entity:#x} || a0 == {int(addresses.PLAYER_ENTITY):#x}"
    start = client.evaluate("usec")

    def now() -> float:
        return ((client.evaluate("usec") - start) % WRAP) / 1e6

    events: list[Event] = []
    skipped = 0
    ended, used, next_look = "time", 0.0, LOOK
    wall = checked = time.monotonic()
    with client.trace(kinds, condition=condition, log_format=log_format(entity)) as stream:
        missing = set(kinds) - {registered.address for registered in client.breakpoints()}
        if missing:
            where = ", ".join(f"{x:#x}" for x in sorted(missing))
            raise RuntimeError(f"breakpoints not armed: {where}")
        while True:
            try:
                hit: Hit | None = stream.next(DRAIN)
            except TimeoutError:
                hit = None
            if hit is not None:
                event = parse(hit, start, entity, kinds)
                if event is None:
                    skipped += 1
                else:
                    events.append(event)
                if time.monotonic() - checked < CHECK:
                    continue
            checked = time.monotonic()
            used = now()
            if used >= seconds:
                break
            if keep is not None and used >= next_look:
                next_look = used + LOOK
                if (why := keep()) != "ok":
                    ended = why
                    break
            if time.monotonic() - wall > WALL_FACTOR * seconds + WALL_SLACK:
                ended = "slow"
                break
        dropped = stream.dropped
    used = min(now(), seconds)
    result = census(
        [logged_event for logged_event in events if logged_event.time <= used], used, reach, aim.tag
    )
    result.ended, result.skipped, result.dropped = ended, skipped, dropped
    return result


class Keeper:
    """What the window does to the game, once per look and never per tick: ends it when the
    hunter is dead (HP 0 on three looks) or left the area, and with `engage` brings the monster
    to the hunter by `summon` when it is out of the section, over FAR units away in combat, or
    has been out of combat for IDLE looks."""

    FAR = 1100.0
    IDLE = 20

    def __init__(
        self,
        session: Session,
        monster: BigMonster,
        summon: Callable[[], object],
        *,
        engage: bool = False,
    ) -> None:
        self.session, self.monster, self.summon, self.engage = session, monster, summon, engage
        self.area = session.game.area_index
        self.summons = 0
        self._dead = 0
        self._idle = 0

    def __call__(self) -> str:
        session, monster = self.session, self.monster
        if session.game.area_index != self.area:
            return "left"
        self._dead = self._dead + 1 if session.game.player.health == 0 else 0
        if self._dead >= 3:
            return "dead"
        if not self.engage:
            return "ok"
        combat = session.mem.u8(monster.base + int(addresses.ENTITY.COMBAT_MODE))
        self._idle = 0 if combat else self._idle + 1
        player_x, _, player_z = session.game.player.position
        monster_x, _, monster_z = monster.position
        far = math.hypot(player_x - monster_x, player_z - monster_z) > self.FAR
        if monster.section != self.area or (combat and far) or self._idle >= self.IDLE:
            self.summon()
            self.summons += 1
            self._idle = 0
        return "ok"


# --- the report ---


def report(summary: Census) -> str:
    """One line per pair: entries, dwell, spawns, hits and damage, each with how many were in
    reach, then the ids; the totals, and every breakpoint that logged nothing."""
    head = (
        f"{'pair':8}{'entries':>8}{'dwell':>8}{'spawns':>8}{'in reach':>9}"
        f"{'hits':>6}{'in reach':>9}{'damage':>8}  ids"
    )
    lines = [head]
    for pair, pair_row in sorted(summary.pairs.items()):
        ids = " ".join(f"{spawn_id}x{count}" for spawn_id, count in sorted(pair_row.ids.items()))
        lines.append(
            f"({pair[0]},{pair[1]})".ljust(8)
            + f"{pair_row.entries:8d}{pair_row.dwell_seconds:7.1f}s"
            + f"{pair_row.spawns:8d}{pair_row.spawn_in_reach:9d}"
            + f"{pair_row.hits:6d}{pair_row.hits_in_reach:9d}{pair_row.damage:8d}  {ids or '-'}"
        )
    dists = [event.dist for event in summary.events if event.kind == SPAWN]
    near = f", median spawn distance {statistics.median(dists):.0f}" if dists else ""
    lines.append(
        f"{summary.seconds:.0f} s ({summary.ended}), reach {summary.reach:g}: "
        f"{summary.total('entries')} entries, "
        f"{summary.total('spawns')} spawns ({summary.total('spawn_in_reach')} in reach{near}), "
        f"{summary.total('hits')} hits for {summary.total('damage')}, "
        f"{sum(summary.trips.values())} trip(s)"
    )
    fired = ", ".join(f"{kind} {summary.fired[kind]}" for kind in KINDS)
    lines.append(f"lines: {fired}; {summary.skipped} skipped, {summary.dropped} dropped")
    lines += [f"! {warning}" for warning in summary.warnings]
    return "\n".join(lines)
