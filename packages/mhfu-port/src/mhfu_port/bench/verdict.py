# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The whole bench: every donor pair the brain picks, on both sides, and what differs."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from mhfu import addresses
from mhp_formats.pac import Pac
from ppsspp_debug.snapshot import Snapshot

from .. import build, donors, lua_modules, moves, p3monster, sequence, verify
from ..brain import own
from ..data import Data
from ..manifest import Deviation, Manifest, Measure, Pair, pair_of
from ..model import ANIMATION
from .compare import Gap, compare
from .original import Original
from .port import Port
from .rules import Level, Rules, Situation
from .side import Job, Side

__all__ = ["Bench", "Verdict", "jobs", "judge"]

ARCS = 256
"""A turn, in a picker's arcs."""


@dataclass(frozen=True)
class Verdict:
    """How the port plays one donor pair."""

    pair: Pair
    gaps: dict[Situation, tuple[Gap, ...]]
    levels: dict[Measure, Level]
    """Each measure's worst over the situations."""
    named: frozenset[Measure] = frozenset()
    """What the manifest's `[[deviation]]` gives a reason for."""

    @property
    def level(self) -> Level:
        """The worst measure's."""
        return max(self.levels.values(), default=Level.SAME)

    @property
    def wrong(self) -> frozenset[Measure]:
        """The measures at fault."""
        return frozenset(name for name, level in self.levels.items() if level is Level.WRONG)

    @property
    def failed(self) -> bool:
        """Something is at fault that the manifest does not name."""
        return bool(self.wrong - self.named)

    @property
    def outdated(self) -> frozenset[Measure]:
        """What the manifest names and is not at fault any more."""
        return self.named - self.wrong

    def worst(self, measure: Measure) -> tuple[Gap, Situation]:
        """The situation `measure` is largest in."""
        found = [
            (gap, situation)
            for situation, gaps in self.gaps.items()
            for gap in gaps
            if gap.measure == measure
        ]
        return max(found, key=lambda one: one[0].value)


def judge(
    pair: Pair,
    gaps: dict[Situation, tuple[Gap, ...]],
    rules: Rules,
    deviations: Iterable[Deviation] = (),
) -> Verdict:
    """What `gaps` come to by the limits."""
    levels: dict[Measure, Level] = {}
    for gap in (gap for found in gaps.values() for gap in found):
        level = rules.level(gap.measure, gap.value)
        levels[gap.measure] = max(level, levels.get(gap.measure, Level.SAME))
    named = frozenset(name for one in deviations if one.pair == pair for name in one.measures)
    return Verdict(pair, gaps, levels, named)


def jobs(expanded: Manifest, pair: Pair, situations: Iterable[Situation]) -> list[Job]:
    """What the port plays for `pair` in each situation; ValueError where that is no own move."""
    brain = expanded.brain
    targets = brain.targets(pair) if brain else []
    names = [target for target in targets if isinstance(target, str)]
    if not names or len(names) != len(targets):
        raise ValueError("a host pair")
    assert brain is not None
    slots, combos, picks = moves.slots(expanded), moves.combo_ids(expanded), moves.picks(expanded)
    out = []
    for situation in situations:
        turn = round(situation.bearing / 360 * ARCS) % ARCS
        first, *rest = names
        if not rest:
            variants = brain.variants(first)
            first = variants[min(situation.stance, len(variants) - 1)]
            if first in picks and (after := picks[first].after) is not None:
                rest = [after]
        if first in picks:
            arcs = picks[first].pick or ()
            first = next(variant for low, high, variant in arcs if low <= turn <= high)
        number = combos.get((first, rest[0])) if rest else slots.get(first)
        if number is None:
            raise ValueError(f"no slot for {' + '.join([first, *rest])}")
        main = addresses.OWN_COMBO_MAIN if rest else addresses.OWN_MOVE_MAIN
        played = set[str]().union(*(sequence.reach(expanded, name) for name in (first, *rest)))
        out.append(
            Job(
                pair=pair,
                situation=situation,
                enter=(int(main), number),
                slots=frozenset(slots[name] for name in played if name in slots),
            )
        )
    return out


@dataclass
class Bench:
    """A port and its donor, each in a snapshot of its own game."""

    donor: Side
    port: Side
    expanded: Manifest
    """The manifest with the moves the build derives."""
    rules: Rules
    skipped: dict[Pair, str] = field(default_factory=dict)
    """The pairs `run` could not play, and why."""

    @classmethod
    def open(
        cls,
        port_manifest: Manifest,
        games: Data,
        original: Snapshot,
        port: Snapshot,
        rules: Rules,
    ) -> Bench:
        """From the manifest and one snapshot of each game."""
        if port_manifest.brain is None:
            raise ValueError(f"{port_manifest.port.name} has no [brain]")
        prepared = donors.of_port(port_manifest).prepared(port_manifest, games)
        expanded = prepared.manifest
        built = build.build(expanded, games)
        skeleton = p3monster.read(port_manifest.source, games).skeleton
        rig = verify.Port(built.pac).skeleton
        images = verify.correspondence(skeleton, rig).tree
        # joint 0 carries the model on one side only
        bones = sorted(set(images) - {0})
        assert expanded.brain is not None
        posture = expanded.brain.posture
        moveset = own.donor_walk(port_manifest, games).moveset
        donor_side = Original(
            original,
            port_manifest.brain.donor,
            bones,
            len(skeleton.bones),
            moveset.stance(posture.query) if posture else None,
        )
        port_side = Port(
            port,
            port_manifest.port.host_species,
            [images[bone] for bone in bones],
            len(rig.bones),
            built.layout,
            donor_side.size,
        )
        text = lua_modules.texts(prepared, built, games)[moves.module_name(expanded)]
        port_side.check(moves.build_of(text), Pac.from_bytes(built.pac).entries[ANIMATION])
        return cls(donor_side, port_side, expanded, rules)

    def pairs(self) -> list[Pair]:
        """The donor's pairs `rules.mains` cover."""
        assert self.expanded.brain is not None
        found = sorted(pair_of(key) for key in self.expanded.brain.pairs)
        return [pair for pair in found if pair[0] in self.rules.mains]

    def run(self, pairs: Iterable[Pair], workers: int = 1) -> Iterator[Verdict]:
        """Each pair's verdict, in order; one that cannot be played goes to `skipped`."""
        planned = {}
        for pair in pairs:
            try:
                planned[pair] = jobs(self.expanded, pair, self._situations(pair))
            except ValueError as error:
                self.skipped[pair] = str(error)
        with ThreadPoolExecutor(workers) as pool:
            yield from pool.map(self._judged, planned.values())

    def _situations(self, pair: Pair) -> list[Situation]:
        """The rules', in each stance the port has a move of its own for."""
        assert self.expanded.brain is not None
        (name, *_) = self.expanded.brain.targets(pair) or [""]
        stances = len(self.expanded.brain.variants(name)) if isinstance(name, str) else 1
        found = self.rules.situations
        return [replace(one, stance=stance) for stance in range(stances) for one in found]

    def _judged(self, planned: list[Job]) -> Verdict:
        ours, theirs = (one.tracks(planned, self.rules.frames) for one in (self.donor, self.port))
        gaps = {
            job.situation: compare(donor_track, port_track, self.rules.limits)
            for job, donor_track, port_track in zip(planned, ours, theirs, strict=True)
        }
        for situation, found in gaps.items():
            if any(self.rules.level(gap.measure, gap.value) is Level.WRONG for gap in found):
                gaps[situation] = self._closest(planned[0].pair, situation)
        return judge(planned[0].pair, gaps, self.rules, self.expanded.deviations)

    def _closest(self, pair: Pair, situation: Situation) -> tuple[Gap, ...]:
        """The least of what the two differ in from `Rules.around` it, its own first."""
        planned = jobs(self.expanded, pair, self.rules.around(situation))
        ours, theirs = (one.tracks(planned, self.rules.frames) for one in (self.donor, self.port))
        found = [
            compare(donor_track, port_track, self.rules.limits)
            for donor_track in ours
            for port_track in theirs
        ]
        return min(
            found, key=lambda gaps: sum(self.rules.level(gap.measure, gap.value) for gap in gaps)
        )
