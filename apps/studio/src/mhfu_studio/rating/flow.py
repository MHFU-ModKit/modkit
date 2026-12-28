# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a recorded fight flows: every clip part 0 played, from its start to the next one's.

    port, host = fighters(manifest, games, pac)       # what their clips are read with
    fight = port.fight(census)                        # its clips, in order
    join_jump(fight), cut_short(fight), hit_window(fight), silent_attack(fight)

The census logs a clip start as it happens (`mhfu_live.hits`), so a clip is known by the frame it
was left at, not by the last sample before.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from mhfu.entries import PART_STREAMS
from mhfu_live import hits
from mhfu_live.hits import Place
from mhfu_port import build, moves, verify
from mhfu_port.continuity import Poses
from mhfu_port.data import Data
from mhfu_port.fk import entry_of
from mhfu_port.layout import Layout
from mhfu_port.manifest import Manifest
from mhfu_port.model import ANIMATION
from mhp_formats.anim import EMPTY, slot_offsets
from mhp_formats.pac import Pac

__all__ = [
    "ClipPlay",
    "Fight",
    "Join",
    "Monster",
    "OwnPlay",
    "Spawn",
    "clip_plays",
    "cut_short",
    "entries_at",
    "fighters",
    "hit_window",
    "join_jump",
    "joins",
    "own_plays",
    "silent_attack",
    "worst_joins",
]

SHOWN = 0.05
"""Seconds a clip must stand to count: between one AI frame (1/30 s) and two. A hub's clip stands
for one on the way to the next move, still blending in: it is passed through, not played."""
NEAR = 4.0
"""Clip frames an event may lie off the frame it is meant for: an enraged cursor steps 2.8, and a
move's frames are whole."""


NOWHERE = Place(0.0, 0.0, 0, 0.0, 0.0)


class Spawn(NamedTuple):
    """An attack node the monster built."""

    id: int
    frame: float
    """The clip frame its clip stood at."""


@dataclass
class ClipPlay:
    """One clip as part 0 played it."""

    entry: int | None
    """The executor entry whose clip it is; None for a clip of no slot of the PAC."""
    start: float
    """The clip frame it was started at."""
    end: float
    """Its last clip frame."""
    blend: int
    """AI frames it was blended in over; 0: cut."""
    began: float
    """Emulated seconds into the window."""
    ended: float = 0.0
    left: float = 0.0
    """The clip frame it stood at when the next clip started."""
    spawns: list[Spawn] = field(default_factory=list)
    place: Place = NOWHERE
    """Where the monster and the hunter stood when it started."""
    leaves: Place = NOWHERE
    """The same when the next clip started."""

    @property
    def seconds(self) -> float:
        return self.ended - self.began


class Join(NamedTuple):
    """The step from one clip to the next."""

    left: ClipPlay
    taken: ClipPlay
    degrees: float
    """Mean angle between the joints of the pose left and the pose taken up."""

    @property
    def rate(self) -> float:
        """Degrees an AI frame the joints turn on the way: the whole jump at once for a cut."""
        return self.degrees / (self.taken.blend + 1)


class OwnPlay(NamedTuple):
    """How an own move plays the clip of its entry, as the donor's handler does."""

    move: str
    start: float
    stop: float | None
    """The first clip frame it may leave the clip at; None: its end, not known. A loop is left
    anywhere: `start`."""
    attacks: tuple[Spawn, ...]


def own_plays(manifest: Manifest, placed: Layout) -> dict[int, list[OwnPlay]]:
    """Executor entry -> the own moves of `manifest`, already expanded, that play its clip."""
    out: dict[int, list[OwnPlay]] = {}
    for name, move in manifest.moves.items():
        if not move.own or move.clip is None:
            continue
        entry = placed.entry(manifest.clips[move.clip])
        if entry is None:
            continue
        # the build's length of the clip: in the game a playing own move raises CLIP_BLOCK.END
        end = move.start if move.length is not None else move.stop or placed.frames.get(entry)
        stops = [*([end] if end is not None else []), *(move.near.frames if move.near else ())]
        stop = float(min(stops)) if stops else None
        attacks = tuple(Spawn(window.id, float(window.frame)) for window in move.attacks)
        out.setdefault(entry, []).append(OwnPlay(name, float(move.start), stop, attacks))
    return out


@dataclass(frozen=True)
class Monster:
    """What a run's clips are read with."""

    pac: bytes
    poses: Poses
    """Its clips by executor entry."""
    own: Mapping[int, Sequence[OwnPlay]] = field(default_factory=dict)
    """`own_plays`; empty for the native host."""
    chained: frozenset[tuple[int | None, int | None]] = frozenset()
    """`chains`: the clip changes the donor makes itself."""
    placed: Layout | None = None
    """Which donor clip each entry holds; None for the native host."""

    @classmethod
    def read(
        cls,
        pac: bytes,
        own: Mapping[int, Sequence[OwnPlay]] | None = None,
        chained: Iterable[tuple[int | None, int | None]] = (),
        placed: Layout | None = None,
    ) -> Monster:
        port = verify.Port(pac)
        clips = {slot: clip for slot in port.slots() if (clip := port.clip(slot)) is not None}
        return cls(pac, Poses(clips, port.skeleton), own or {}, frozenset(chained), placed)

    def fight(self, census: Mapping[str, Any]) -> Fight:
        """The fight a run's `census` recorded. ValueError when its clips are not this PAC's."""
        events = census["events"]
        nodes = Counter(event["clip"][0] for event in events if event["clip"][0])
        plays = clip_plays(events, entries_at(nodes, self.pac))
        return Fight(plays, self, float(census["seconds"]))


class Fight(NamedTuple):
    """The clips of one run."""

    plays: list[ClipPlay]
    monster: Monster
    seconds: float


def fighters(manifest: Manifest, games: Data, pac: bytes) -> tuple[Monster, Monster]:
    """The port `pac` of `manifest`, already expanded, and its native host."""
    placed = build.layout(manifest, build.donor(manifest, games), build.host(manifest, games))
    host = games.mhfu.read(manifest.port.host_frame)
    port = Monster.read(pac, own_plays(manifest, placed), chains(manifest, placed), placed)
    return port, Monster.read(host)


def chains(manifest: Manifest, placed: Layout) -> set[tuple[int | None, int | None]]:
    """The entries of each own move's clip and of the one it hands over to: a donor move's steps."""
    entry = {name: placed.entry(clip) for name, clip in manifest.clips.items()}
    return {
        (entry.get(move.clip or ""), entry.get(manifest.moves[then].clip or ""))
        for move in manifest.moves.values()
        if move.own and move.after
        for then in moves.follows(manifest, move.after)
    }


Own = Mapping[int, Sequence[OwnPlay]]


def _playing(play: ClipPlay, own: Own) -> Sequence[OwnPlay]:
    """The own moves that play the clip of `play`."""
    return [] if play.entry is None else own.get(play.entry, [])


def _starting(play: ClipPlay, own: Own) -> list[OwnPlay]:
    """The own moves that start the clip of `play` where it was started."""
    return [move for move in _playing(play, own) if abs(move.start - play.start) < 1]


def _ported(fight: Fight) -> list[Join]:
    """The joins of a fight that are the port's making: a step inside a donor move cuts as the
    donor's does."""
    return [
        join
        for join in joins(fight.plays, fight.monster.poses)
        if (join.left.entry, join.taken.entry) not in fight.monster.chained
    ]


def join_jump(fight: Fight) -> float | None:
    """Degrees an AI frame the joints turn on the way into a move (`Join.rate`), the mean."""
    found = _ported(fight)
    return statistics.fmean(join.rate for join in found) if found else None


def worst_joins(fights: Iterable[Fight], count: int = 3) -> list[str]:
    """The `count` pairs of entries that turn the joints most in all, in words."""
    pairs: dict[tuple[int | None, int | None], list[Join]] = {}
    for fight in fights:
        for join in _ported(fight):
            pairs.setdefault((join.left.entry, join.taken.entry), []).append(join)
    worst = sorted(pairs.items(), key=lambda item: -sum(join.rate for join in item[1]))
    return [
        f"{left} -> {taken} ({len(found)} x {statistics.median(join.degrees for join in found):.0f}"
        f" deg over {statistics.median_low(join.taken.blend for join in found)} frames)"
        for (left, taken), found in worst[:count]
    ]


def cut_short(fight: Fight) -> float | None:
    """Own moves' clips left before any move of that clip leaves it, percent."""
    cut = []
    for play in fight.plays:
        if moves := _starting(play, fight.monster.own):
            stop = min(play.end if move.stop is None else move.stop for move in moves)
            cut.append(play.left < stop - NEAR)
    return 100.0 * sum(cut) / len(cut) if cut else None


def hit_window(fight: Fight) -> float | None:
    """Attacks on time, percent: over the attack frames the played clips passed, plus the nodes
    built at no such frame, how many had their node within `NEAR` frames."""
    on_time = total = 0
    for play in fight.plays:
        moves = _starting(play, fight.monster.own)
        if not moves:
            continue
        due = min((_due(play, move) for move in moves), key=lambda pair: pair[1] - pair[0])
        on_time, total = on_time + due[0], total + due[1]
    return 100.0 * on_time / total if total else None


def _due(play: ClipPlay, move: OwnPlay) -> tuple[int, int]:
    """Of the attacks `move` makes by the frame `play` was left at and the nodes built besides:
    those on time, and all."""
    left = list(play.spawns)
    found = passed = 0
    for attack in move.attacks:
        near = [
            spawn
            for spawn in left
            if spawn.id == attack.id and abs(spawn.frame - attack.frame) <= NEAR
        ]
        if near:
            left.remove(near[0])
        found += bool(near)
        passed += bool(near) or attack.frame <= play.left - NEAR
    return found, passed + len(left)


def silent_attack(fight: Fight) -> float | None:
    """Fight time in a clip that every own move of it attacks with, past its first attack, and
    that built no node: percent. None without own moves."""
    if not fight.monster.own or not fight.seconds:
        return None
    silent = 0.0
    for play in fight.plays:
        moves = _playing(play, fight.monster.own)
        if not moves or play.spawns or not all(move.attacks for move in moves):
            continue
        first = min(attack.frame for move in moves for attack in move.attacks)
        if play.start <= first < play.left - NEAR:
            silent += play.seconds
    return 100.0 * silent / fight.seconds


def entries_at(nodes: Counter[int], pac: bytes) -> dict[int, int]:
    """Clip node address -> executor entry, for a run that played the PAC's clips at `nodes`
    (address -> times seen).

    A run does not record where its PAC lay: it is the address that puts the most clip nodes on
    slots of the pack. ValueError when that is not one address, or not most of the nodes."""
    if not nodes:
        return {}
    entries: dict[int, int] = {}
    tables = slot_offsets(Pac.from_bytes(pac).entries[ANIMATION])
    for stream, table in enumerate(tables[:PART_STREAMS]):
        for slot, offset in enumerate(table):
            if offset != EMPTY:
                entries.setdefault(offset, entry_of(stream, slot))
    places = Counter(node - offset for node in nodes for offset in entries).most_common(2)
    (pack, found), *others = places or [(0, 0)]
    if 2 * found <= len(nodes) or any(count == found for _, count in others):
        raise ValueError("the runs' clips are not this PAC's")
    return {pack + offset: entry for offset, entry in entries.items()}


def clip_plays(events: Iterable[Mapping[str, Any]], entries: Mapping[int, int]) -> list[ClipPlay]:
    """Every clip a census's `events` show from start to end, in order. A clip start's own line
    still shows the clip it ends, so the line after it names the new one."""
    out: list[ClipPlay] = []
    playing: ClipPlay | None = None
    began: float | None = None
    place = NOWHERE
    for event in events:
        node, phase, end, start, blend = event["clip"]
        if began is not None:
            entry = entries.get(node)
            playing = ClipPlay(entry, float(start), float(end), int(blend), began, place=place)
            began = None
        if event["k"] == hits.SPAWN and playing is not None:
            playing.spawns.append(Spawn(int(event["id"]), float(phase)))
        if event["k"] == hits.CLIP:
            began, place = float(event["t"]), Place(*event["at"])
            if playing is not None:
                playing.left, playing.ended, playing.leaves = float(phase), began, place
                out.append(playing)
                playing = None
    return [play for play in out if play.seconds >= SHOWN]


def joins(plays: Sequence[ClipPlay], poses: Poses) -> list[Join]:
    """The step into every clip but the first, both of them clips of the PAC."""
    out = []
    for left, taken in zip(plays, plays[1:], strict=False):
        if left.entry in poses.curves and taken.entry in poses.curves:
            assert left.entry is not None and taken.entry is not None
            degrees = poses.apart((left.entry, left.left), (taken.entry, taken.start))
            out.append(Join(left, taken, degrees))
    return out
