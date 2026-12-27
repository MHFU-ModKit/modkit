# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's fights beside recorded ones of the original: which moves, in what order, where they
carry it and how fast they follow.

    originals = recorded(folder, donor_poses(manifest, games))    # one hit census a fight
    found = likeness("move_mix", [shown(fight) for fight in fights], originals)

No two fights of one monster are alike, so a port is held against how far the original's own
fights lie apart: 1 is as far as its oddest fight lies from its others.

A recording is a hit census (`mhfu_live.hits`) whose clip nodes are MHP3rd clip ids. It is game
data: it is passed by folder and belongs in no repository.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from mhfu_live import hits
from mhfu_live.hits import Place
from mhfu_port.continuity import Poses
from mhfu_port.layout import Layout

from mhfu_studio.rating.flow import ClipPlay, Fight, Monster, clip_plays

__all__ = [
    "FEWEST",
    "MEASURES",
    "Gap",
    "Likeness",
    "Shown",
    "Step",
    "likeness",
    "recorded",
    "shown",
]

FEWEST = 3
"""Fights of the original it takes to say how far they lie apart."""
KNOWN = 3
"""Plays of a clip the original's fights must hold for its way to be compared."""
BANDS = {"near": 500.0, "mid": 1000.0, "far": math.inf}
"""How far the hunter stands when a move is picked: name -> below."""
TURN = 0x10000
STILL = 50.0
"""Units a clip may carry the monster and still be standing."""
WORST = 3


class Step(NamedTuple):
    """One donor clip of a fight."""

    clip: int
    seconds: float
    band: str
    ahead: float
    aside: float
    """Units it carried the monster over the monster's size, off where its body faced at first."""
    turn: float
    """Degrees the body faced away from its start when it ended, -180 to 180."""
    attacks: int


class Shown(NamedTuple):
    """The donor clips of one fight, in order."""

    steps: list[Step]
    seconds: float


class Gap(NamedTuple):
    """How far fights lie apart: a number per part, and what makes the most of it, in words."""

    parts: tuple[float, ...]
    worst: list[str]


class Likeness(NamedTuple):
    """A measure of a port's fights in units of the original's own spread."""

    values: list[float]
    """One a fight: its largest part."""
    detail: str


def shown(fight: Fight) -> Shown:
    """The clips of `fight` as donor clips: by its monster's layout, or donor ids already. A clip
    no donor clip was put in is left out."""
    placed = fight.monster.placed
    ids = None if placed is None else placed.entries
    steps = []
    for span in _spans(fight.plays, placed):
        entry = span[0].entry
        clip = entry if ids is None or entry is None else ids.get(entry)
        if clip is not None:
            steps.append(_step(clip, span, fight.monster.poses))
    return Shown(steps, fight.seconds)


def _spans(plays: Iterable[ClipPlay], placed: Layout | None) -> Iterator[list[ClipPlay]]:
    """The plays one by one, but the pieces a layout cut one clip into together where they
    follow each other."""
    span: list[ClipPlay] = []
    for play in plays:
        if span and not _continues(span[-1], play, placed):
            yield span
            span = []
        span.append(play)
    if span:
        yield span


def _continues(left: ClipPlay, taken: ClipPlay, placed: Layout | None) -> bool:
    if placed is None or left.entry not in placed.cuts or taken.entry not in placed.cuts:
        return False
    assert left.entry is not None and taken.entry is not None
    start, frames = placed.cuts[left.entry]
    same = placed.entries[left.entry] == placed.entries[taken.entry]
    return same and placed.cuts[taken.entry][0] == start + frames


def _facing(place: Place, entry: int | None, frame: float, poses: Poses) -> float:
    """Radians the body faces: YAW, which a port turns, and the clip's own turn, which MHP3rd
    leaves in the clip."""
    held = poses.heading(entry, frame) if entry is not None and entry in poses.curves else 0.0
    return math.tau * place.yaw / TURN + held


def _step(clip: int, span: Sequence[ClipPlay], poses: Poses) -> Step:
    first, last = span[0], span[-1]
    start, stop = first.place, last.leaves
    angle = _facing(start, first.entry, first.start, poses)
    turned = _facing(stop, last.entry, last.left, poses) - angle
    east, north = (stop.x - start.x) / start.size, (stop.z - start.z) / start.size
    away = math.hypot(start.hunter_x - start.x, start.hunter_z - start.z)
    return Step(
        clip,
        last.ended - first.began,
        next(name for name, below in BANDS.items() if away < below),
        east * math.sin(angle) + north * math.cos(angle),
        east * math.cos(angle) - north * math.sin(angle),
        math.degrees((turned + math.pi) % math.tau - math.pi),
        sum(len(play.spawns) for play in span),
    )


def recorded(folder: Path, poses: Poses) -> list[Shown]:
    """The original's fights under `folder`, one hit census a file, played with the clips of
    `poses`. ValueError for none, or one of another format."""
    monster = Monster(b"", poses)
    out = []
    for path in sorted(folder.glob("*.json")):
        census = json.loads(path.read_text("utf-8"))
        if census.get("format") != hits.FORMAT:
            raise ValueError(f"{path}: not a hit census of format {hits.FORMAT}")
        ids = {event["clip"][0]: event["clip"][0] for event in census["events"]}
        plays = clip_plays(census["events"], ids)
        out.append(shown(Fight(plays, monster, float(census["seconds"]))))
    if not out:
        raise ValueError(f"{folder}: no recorded fight")
    return out


# the measures: how far fights lie from others, and what makes it


def _apart(
    ones: Sequence[Shown], others: Sequence[Shown], keys: Callable[[Shown], Iterable[str]]
) -> Gap:
    """The percent of the steps that would have to change for both to hold each key as often."""
    left, right = (_shares(fights, keys) for fights in (ones, others))
    off = {key: left[key] - right[key] for key in left.keys() | right.keys()}
    worst = sorted(off, key=lambda key: (-abs(off[key]), key))[:WORST]
    return Gap(
        (50.0 * sum(map(abs, off.values())),),
        [f"{key} {100 * left[key]:.0f} % for {100 * right[key]:.0f} %" for key in worst],
    )


def _shares(
    fights: Sequence[Shown], keys: Callable[[Shown], Iterable[str]]
) -> defaultdict[str, float]:
    counts = Counter(key for fight in fights for key in keys(fight))
    total = sum(counts.values())
    return defaultdict(float, {key: count / total for key, count in counts.items()})


def _mix(ones: Sequence[Shown], others: Sequence[Shown]) -> Gap:
    return _apart(
        ones, others, lambda fight: (f"clip {step.clip} {step.band}" for step in fight.steps)
    )


def _order(ones: Sequence[Shown], others: Sequence[Shown]) -> Gap:
    return _apart(
        ones,
        others,
        lambda fight: (f"{left.clip} -> {taken.clip}" for left, taken in pairwise(fight.steps)),
    )


def _path(ones: Sequence[Shown], others: Sequence[Shown]) -> Gap:
    """Units and degrees a step lies from the nearest play of its clip in `others`, the mean."""
    known: dict[int, list[Step]] = {}
    for fight in others:
        for step in fight.steps:
            known.setdefault(step.clip, []).append(step)
    found = [
        (
            step.clip,
            min(math.hypot(step.ahead - two.ahead, step.aside - two.aside) for two in plays),
            min(abs((step.turn - two.turn + 180) % 360 - 180) for two in plays),
        )
        for fight in ones
        for step in fight.steps
        if len(plays := known.get(step.clip, [])) >= KNOWN
    ]
    if not found:
        return Gap((0.0, 0.0), [])
    ways: dict[int, list[float]] = {}
    for clip, way, _turn in found:
        ways.setdefault(clip, []).append(way)
    worst = sorted(ways, key=lambda clip: (-sum(ways[clip]), clip))[:WORST]
    return Gap(
        (
            statistics.fmean(way for _, way, _ in found),
            statistics.fmean(turn for *_, turn in found),
        ),
        [f"clip {clip} {statistics.fmean(ways[clip]):.0f} units off" for clip in worst],
    )


def _pace(ones: Sequence[Shown], others: Sequence[Shown]) -> Gap:
    left, right = _paces(ones), _paces(others)
    return Gap(
        tuple(abs(one - two) for one, two in zip(left, right, strict=True)),
        [
            f"{name} {one:.1f} for {two:.1f}"
            for name, one, two in zip(PACES, left, right, strict=True)
        ],
    )


PACES = ("moves", "attacks", "seconds still")
"""What a minute of a fight holds, for `pace`."""


def _paces(fights: Sequence[Shown]) -> tuple[float, ...]:
    steps = [step for fight in fights for step in fight.steps]
    still = sum(
        step.seconds
        for step in steps
        if not step.attacks and math.hypot(step.ahead, step.aside) < STILL
    )
    minutes = sum(fight.seconds for fight in fights) / 60
    counts = (len(steps), sum(step.attacks > 0 for step in steps), still)
    return tuple(count / minutes for count in counts)


MEASURES: dict[str, Callable[[Sequence[Shown], Sequence[Shown]], Gap]] = {
    "move_mix": _mix,
    "move_order": _order,
    "move_path": _path,
    "pace": _pace,
}
"""Metric -> how far some fights lie from others."""
UNITS = {
    "move_mix": ("% apart",),
    "move_order": ("% apart",),
    "move_path": ("units", "degrees"),
    "pace": tuple(f"{name} a minute" for name in PACES),
}


def likeness(name: str, fights: Sequence[Shown], originals: Sequence[Shown]) -> Likeness:
    """How far each of `fights` lies from the original's, by the measure `name`, over how far the
    oddest of `originals` lies from its others."""
    measure = MEASURES[name]
    own = [
        measure([one], [*originals[:index], *originals[index + 1 :]]).parts
        for index, one in enumerate(originals)
    ]
    spread = [max(parts) for parts in zip(*own, strict=True)]
    gaps = [measure([fight], originals).parts for fight in fights]
    values = [
        max(part / max(most, 1e-6) for part, most in zip(parts, spread, strict=True))
        for parts in gaps
    ]
    middle = [statistics.median(parts) for parts in zip(*gaps, strict=True)]
    text = ", ".join(
        f"{value:.3g} {unit} (the original {most:.3g})"
        for value, unit, most in zip(middle, UNITS[name], spread, strict=True)
    )
    worst = "; ".join(measure(fights, originals).worst)
    return Likeness(values, f"{text}; {worst}" if worst else text)
