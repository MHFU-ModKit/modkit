# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The own moves a manifest's `[brain.pairs] "7,13" = "own"` stands for, derived at each build
from both games' files: the clips the donor's handler plays, from the clip frame it starts them
at to the one it ends them at, the attacks it spawns with their frames, matched to the host
species' attack records, how it turns, and the motion it makes by code (`Move.travel`,
`Move.lunge`, a fixed turn, and a jump's height as a lifted copy of the clip in a free entry).

    port, findings = own.expand(manifest, data)    # its manifest has `p3_7_13` and its clips

`expand` is the one place derived moves enter a port. Every reader of a port's moves takes its
result: the moves module (`mhfu-port build`, `inject`, the studio's deploy) and `mhfu-port splice`
(the slots the script's `enter 16 k 0` names). A move of the same name in `[moves]` is used
instead; nothing derived is stored.

A pair with several clips is a chain, `p3_7_14`, `p3_7_14_2`, ..., each step handing to the next
through `after`; a step carries the donor's attacks that are active on its clip. The last step
hands to the pair the handler hands over to (`P3_OWN_NEXT`: where it cannot), unless the pair's
`[brain.pairs]` list names what follows; equal tails are one move (`share`). A pair entered by such
a hand-over plays another plan than one the script enters, `p3_7_0_c1` (`Entry`): it takes over the
pose and the angle the turn before it left.

A handler that plays other plans by the target's bearing (`Walk.arms`) is a picker, `p3_2_26`,
over one chain per arm, `p3_2_26_a0`, ... (its variants). A picker whose variants are one clip each
and hand over alike has the `after` itself, so that pairs which turn alike share the variants. A
pair that is handed over to can pick between left and right alone.

A donor record that hurts is a record of the port's own with the donor's volumes (`brain.records`),
brought beside the manifest. `[brain.attacks]` names a host record instead. One that hurts nobody
plays as the host record that reaches as far on the port's rig (`WHOLE`), where there is one, with
that record's life; the matches also give the scale of the own records' power.

An object the donor launches (a snowball) is a projectile of the game where `[brain.projectiles]`
says which, and is left out, with a warning, where it does not (`P3_OWN_LAUNCH`).
"""

from __future__ import annotations

import dataclasses
import functools
import math
import statistics
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from functools import lru_cache
from typing import NamedTuple, TypeVar

import numpy as np
from mhfu import addresses, hitbox, hitzone
from mhfu.em import attacks
from mhfu.files import Extracted
from mhfu.findings import Finding, Level
from mhfu.memory import Image
from mhfu.steering import MOST_EXTRAS, MOST_SPEEDS, Lunge
from mhfu_ai_script.check import finding_at
from mhp_formats import fu

from .. import (
    build,
    effects,
    fk,
    hosts,
    layout,
    moves,
    p3charge,
    p3effects,
    p3hits,
    p3monster,
    p3motion,
    p3projectiles,
    p3species,
    sequence,
)
from ..behaviour import Block
from ..data import Data
from ..donors import Prepared
from ..hit_tables import Brought, attack_volume
from ..manifest import (
    MOST_BLEND,
    MOVE_ATTACKS,
    OWN_MOVES,
    TRAIL_HOLDS,
    AttackWindow,
    Brain,
    Clip,
    EffectMesh,
    Leaving,
    Manifest,
    Move,
    Projectile,
    ProjectileKind,
    Shot,
    Steer,
    Strike,
    Swing,
    Trail,
    bands_of,
    own_name,
    pair_of,
    sided,
    ways_of,
)
from ..p3files import files
from ..p3hits import Arm, Launch, Length, Plan, Step, Turn, Walk
from ..p3motion import Spread
from ..p3moveset import RESTS
from ..p3projectiles import Flight
from ..travel import KEY_STEP
from ..volumes import Point, Prim, distance, rows
from . import defaults, hurt, leave
from ._report import hand_over
from .records import (
    HOST_NO_DAMAGE,
    NO_DAMAGE,
    POWER_SCALE,
    Own,
    Records,
    blow,
    family,
    labelled_record,
    lost,
    record_label,
)

__all__ = [
    "Derivation",
    "Entry",
    "Match",
    "Matcher",
    "Prim",
    "Report",
    "Share",
    "anchored",
    "donor_walk",
    "expand",
    "expanded",
    "overlap",
    "pairs",
    "share",
    "volume_shares",
]

Pair = tuple[int, int]

FLINCH: Pair = (10, 19)
"""The donors' pair for a flinch, whichever part was struck."""
FLOOR = 0.25
"""The overlap below which a donor record has no host record. The matches that hold overlap at
0.30 or more, measured (27 on 8 is 0.297); the best that does not is 0.12."""
WHOLE = 0.95
"""The overlap from which a donor record that hurts nobody plays as the host's own."""
AHEAD = 4
"""AI frames before its first strike that a pattern is launched: it is there in the second."""
ANY_BONE = 1
"""What a projectile leaves that starts at a height over the monster's place."""
HAZE = 77
"""The smoke of the game's own effect model, for the sprites of MHP3rd's: its file is not known."""
HAZE_SIZE, HAZE_OPACITY = 0.026, 0.66
"""What makes HAZE as wide (10 units) and as bright as such a sprite, measured on a film of
Volvidon's spit."""
SAMPLES = 100_000
"""Points the overlap of two volume sets is sampled at."""
MAX_RATE = 0xFFFF

Report = Callable[[Finding], None]


class Match(NamedTuple):
    """The host record a donor attack record plays as."""

    record: int
    """The donor's record."""
    host: int | None
    """None: no host record overlaps it enough."""
    overlap: float
    """How much of the two volume sets' union they share; 1.0 where the manifest chose."""
    given: bool = False
    """The manifest's `[brain.attacks]` chose it."""
    best: int | None = None
    """The host record that came closest."""


class Share(NamedTuple):
    """How much of a donor record's volumes one attack window of a move hits with."""

    move: str
    record: int
    host: int
    """The attack record the window spawns."""
    overlap: float
    """0 to 1, `overlap` of the two volume sets in the bind pose."""


class Matcher:
    """Donor attack records against the host's, on the rig the port ships."""

    def __init__(self, port_manifest: Manifest, data: Data, hits: p3hits.Hits) -> None:
        assert port_manifest.brain is not None
        self.hits, self.brain = hits, port_manifest.brain
        self.manifest = port_manifest
        species = port_manifest.port.host_species
        self.table = hitbox.primary_table(attacks.tables(data.mhfu, species))
        donor, frame = p3monster.read(port_manifest.source, data), build.host(port_manifest, data)
        self.effects = donor.effects
        self.package = donor.effect_package
        rec = p3monster.record_map(donor, port_manifest.build)
        self.rig = p3monster.rigged(port_manifest.build, donor, frame, rec)
        self.bind = fk.Rig.from_skeleton(self.rig.skeleton).bind_joints
        self._host = {
            record: prims
            for record in self._own_ids(species)
            if (prims := self._host_prims(record))
        }
        self._memo: dict[int, Match] = {}

    def _own_ids(self, species: int) -> range:
        """The host's own records: from 1 to where another species' records start in a table
        that serves several (`hitbox.ID_OFFSETS`), else to the table's end."""
        count = 0 if self.table is None else len(self.table.attacks)
        return hitbox.own_ids(species, count)[1:]

    def attack(self, host: int) -> hitbox.Attack | None:
        """The host's record `host`."""
        table = self.table
        return table.attacks[host] if table is not None and 0 <= host < len(table.attacks) else None

    def match(self, record: int) -> Match:
        if record not in self._memo:
            self._memo[record] = self._match(record)
        return self._memo[record]

    def _match(self, record: int) -> Match:
        if (given := self.brain.attacks.get(str(record))) is not None:
            return Match(record, given, 1.0, True, given)
        donor = self.hits.records[record] if 0 <= record < len(self.hits.records) else None
        prims = self._donor_prims(record)
        if donor is None or not prims:
            return Match(record, None, 0.0)
        rows = []
        for host, theirs in self._host.items():
            attack = self.attack(host)
            assert attack is not None
            same_kind = (donor.kind == NO_DAMAGE) == (attack.kind == HOST_NO_DAMAGE)
            family = same_kind and (donor.power == 0) == (attack.power == 0)
            rows.append(
                (
                    not family,
                    -round(overlap(prims, theirs), 2),
                    abs(attack.power - donor.power),
                    host,
                )
            )
        if not rows:
            return Match(record, None, 0.0)
        rows.sort()
        host = rows[0][3]
        best = overlap(prims, self._host[host])
        return Match(record, host if best >= FLOOR else None, best, False, host)

    def _donor_prims(self, record: int) -> tuple[Prim, ...]:
        out = []
        for volume in self.hits.volumes(record):
            if volume.bone in hitzone.MARKER_BONES or volume.radius <= 0:
                continue
            joint = self.rig.joint_of.get(volume.bone)
            if joint is None:
                continue
            start = self._at(joint, volume.offset)
            end = start
            if volume.shape == "capsule":
                end = self._at(joint, volume.far)
            elif (
                volume.shape == "capsule2"
                and (second_joint := self.rig.joint_of.get(volume.bone2)) is not None
            ):
                end = self._at(second_joint, volume.far)
            out.append((start, end, volume.radius))
        return tuple(out)

    def _host_prims(self, host: int) -> tuple[Prim, ...]:
        found = None if self.table is None else self.table.volume_for(host)
        return self._prims([] if found is None else found.volumes)

    def share(self, record: int, attack: int, brought: Brought | None = None) -> float:
        """The overlap of donor `record` with what record `attack` hits with in this port: the set
        of a `brought` one, the manifest's own volumes where it points the record at a set of them,
        else the host's."""
        levers = self.manifest.attacks
        volume = next((lever.volume for lever in levers if lever.id == attack), None)
        held = [attack_volume(box) for box in self.manifest.hitboxes if box.set == volume]
        if brought is not None and self.table is not None and attack >= len(self.table.attacks):
            raw = brought.records[attack - len(self.table.attacks)]
            number = raw[addresses.ATTACK_RECORD.VOLUME_SET]
            held = [*brought.sets[number - len(self.table.volumes)]]
        own = self._prims(hitzone.HitVolume(Image(one, 0)) for one in held)
        return overlap(self._donor_prims(record), own or self._host_prims(attack))

    def _prims(self, volumes: Iterable[hitzone.HitVolume]) -> tuple[Prim, ...]:
        """The volumes in bind pose, but for markers, empty ones and any off the rig."""
        out = []
        for volume in volumes:
            joint = volume.bone
            if joint in hitzone.MARKER_BONES or volume.radius <= 0 or joint >= len(self.bind):
                continue
            start = self._at(joint, volume.offset)
            end = self._at(joint, volume.far) if volume.capsule else start
            out.append((start, end, volume.radius))
        return tuple(out)

    def _at(self, joint: int, offset: Sequence[float]) -> Point:
        x, y, z = (self.bind[joint] + np.asarray(offset)).tolist()
        return x, y, z


@lru_cache(maxsize=1024)
def overlap(left: tuple[Prim, ...], right: tuple[Prim, ...]) -> float:
    """How much of the union of two sets of spheres and capsules both hold, by sampling their
    bounding box with a fixed seed. Records share their volume sets, so the same two come often."""
    if not left or not right:
        return 0.0
    both = [*left, *right]
    box_low = np.min([np.minimum(start, end) - radius for start, end, radius in both], axis=0)
    box_high = np.max([np.maximum(start, end) + radius for start, end, radius in both], axis=0)
    points = box_low + np.random.default_rng(0).random((SAMPLES, 3)) * (box_high - box_low)
    left_inside, right_inside = (distance(points, rows(prims)) <= 0 for prims in (left, right))
    union = int((left_inside | right_inside).sum())
    return float((left_inside & right_inside).sum() / union) if union else 0.0


# --- the moves ---


class Entry(NamedTuple):
    """A donor pair as something enters it: the script, or the pair before it."""

    pair: Pair
    carried: int = 0
    """What the pair before it hands over (`p3hits.any_carry`); 0: nothing, or the script's."""
    stance: int = 0
    """How the monster stands then, the place of the answer in `Posture.answers`; 0 too where that
    changes nothing."""

    @property
    def name(self) -> str:
        """Its own move, or the first."""
        kind = f"_c{p3hits.carry_kind(self.carried)}" if self.carried else ""
        clip = p3hits.clip_before(self.carried)
        name = own_name(self.pair) + kind + (f"_{clip}" if clip else "")
        return name + (f"_s{self.stance}" if self.stance else "")


class Hand(NamedTuple):
    """Where a complete handler hands over to, outside the rest pairs."""

    name: str | None = None
    """The own move that pair plays; None: not followed."""
    make: Entry | None = None
    """What `name` is derived from; None for a move the manifest authors."""
    text: str = ""
    """The finding when it is not followed."""


def _course(arms: Sequence[Arm]) -> list[tuple[object, ...]]:
    """What `arms` come to, whatever they were entered with; how one that ends at rest leaves the
    monster standing is left out."""
    return [
        (
            arm.arcs,
            arm.plan.steps,
            arm.plan.leaves,
            arm.plan.carries,
            None if RESTS.issuperset(arm.plan.leaves) else arm.plan.stands,
        )
        for arm in arms
    ]


class Derivation:
    """One pair's plans turned into moves and findings."""

    def __init__(
        self,
        port_manifest: Manifest,
        walk: Walk,
        matcher: Callable[[], Matcher],
        say: Report,
        pairs: Sequence[Pair] = (),
        spare: Callable[[], list[int]] = list,
        walks: Sequence[tuple[int, Walk]] = (),
        flights: Callable[[], Mapping[str, Flight]] = dict,
    ) -> None:
        self.manifest, self.walk, self.matcher, self.say, self.spare = (
            port_manifest,
            walks[0][1] if walks else walk,
            matcher,
            say,
            spare,
        )
        self.flights = flights
        self.walks = walks
        """For a donor whose script asks how it stands, the byte that says so and the walk of a
        monster that does, for each of `Posture.answers`."""
        self.entries = [Entry(pair) for pair in pairs]
        """What is being derived; the pairs they hand over to are derived too, and with them
        feed the own records' power scale, which reads all their matches."""
        self.entry = Entry((0, 0))
        self.item = ""
        """The move findings are about."""
        self.made: list[str] = []
        """The moves derived, in order."""
        self._authored = frozenset(port_manifest.moves)
        self._done: set[Entry] = set()
        self._walked: dict[Entry, tuple[Arm, ...]] = {}
        self._parted: dict[Entry, list[tuple[int, int, Hand]]] = {}
        self._into: set[Entry] | None = None
        self._followers: dict[Entry, list[Entry]] = {}
        """The followers that go by the clip they come out of, by the one out of whichever."""
        self._records: Records | None = None
        self._tints: dict[str, str] = {}
        """What `_tint` gave each effect mesh."""
        self._near: dict[int, tuple[str, str]] = {}
        """Donor record the port brings -> the host's closest, and the move that first plays it."""

    def find(self, level: Level, code: str, text: str) -> None:
        self.say(finding_at(level, code, text, None, self.item))

    def _arms(self, entry: Entry) -> tuple[Arm, ...]:
        """The plans of `entry` by the target's bearing; none where the donor has no such pair."""
        if entry not in self._walked:
            walk = self._walk(entry)
            donor = walk.moveset.pairs.get(entry.pair)
            arms = () if donor is None else walk.arms(donor, walk.plan(donor, None, entry.carried))
            self._walked[entry] = tuple(
                arm._replace(plan=_fitted(arm.plan, self.walk.lengths)) for arm in arms
            )
        return self._walked[entry]

    def _walk(self, entry: Entry) -> Walk:
        return self.walks[entry.stance][1] if entry.stance else self.walk

    def stances(self) -> dict[str, list[str]]:
        """`Posture.instead` of what the script enters; what plays instead goes to `entries`."""
        out = {}
        for entry in list(self.entries):
            others = [self._standing(entry, stance) for stance in range(1, len(self.walks))]
            if any(other != entry for other in others):
                out[entry.name] = [other.name for other in others]
                self.entries += [other for other in others if other != entry]
        return out

    def _standing(self, entry: Entry, stance: int) -> Entry:
        """`entry` by a monster that stands so; itself where that comes to the same."""
        other = entry._replace(stance=stance)
        if other == entry:
            return entry
        same = _course(self._arms(other)) == _course(self._arms(entry))
        return entry if same else other

    def _place(self, stands: int | None) -> int | None:
        """The place of the byte `Plan.stands` in `Posture.answers`."""
        return next((place for place, (value, _) in enumerate(self.walks) if value == stands), None)

    def _ends(self, plan: Plan, seen: frozenset[Entry] = frozenset()) -> set[int]:
        """How `plan` and what follows it can leave the monster standing."""
        place, hand = self._place(plan.stands), self._hand(plan)
        if place is None:
            return set()
        if hand is None or hand.make is None or hand.make in seen:
            return {place}
        arms = self._arms(hand.make._replace(stance=place))
        return set().union(*(self._ends(arm.plan, seen | {hand.make}) for arm in arms))

    def _stands(self, entry: Entry, arms: Iterable[int]) -> int | None:
        """`Move.stands` of `entry` where it plays one of its `arms`."""
        stances = range(len(self.walks))
        shared = [stance for stance in stances if self._standing(entry, stance) == entry]
        ends = {
            stance: set().union(
                *(self._ends(self._arms(entry._replace(stance=stance))[arm].plan) for arm in arms)
            )
            for stance in shared
        }
        if len(ends) > 1 and all(places == {stance} for stance, places in ends.items()):
            return None
        places = sorted(set().union(*ends.values()))
        if len(places) > 1:
            text = f"it leaves the monster standing in {len(places)} ways: the first is noted"
            self.find("info", "P3_POSTURE", text)
        return places[0] if places else None

    def run(self, entry: Entry) -> None:
        """Derive `entry`'s moves, and those of the pairs its handler hands over to; once each."""
        if entry in self._done:
            return
        self._done.add(entry)
        self.entry, self.item = entry, entry.name
        arms = self._arms(entry)
        if not arms:
            self.find("error", "P3_OWN_NOCLIPS", "the donor has no such pair")
        elif ways := self._parting(entry):
            last = self._chain(entry.name, arms[0].plan, range(len(arms)))
            if last and not self._listed(entry):
                self._part(entry, ways, last)
        elif len(arms) > 1:
            self._pick(entry, arms)
        elif (last := self._chain(entry.name, arms[0].plan)) and not self._listed(entry):
            self._follow(entry, arms[0].plan, last)

    def _listed(self, entry: Entry) -> bool:
        """Whether a `[brain.pairs]` list names what follows `entry`."""
        brain = self.manifest.brain
        return brain is not None and not entry.carried and len(brain.targets(entry.pair)) > 1

    def _label(self) -> str:
        return f"MHP3rd {self.entry.pair[0]},{self.entry.pair[1]}"

    def _chain(self, head: str, plan: Plan, arms: Iterable[int] = (0,)) -> str | None:
        """The moves of the steps of `plan`, which these `arms` of the entry play: `head`, `head_2`,
        ...; the name of the last where it was made, else None."""
        self._notes(plan)
        if not plan.steps:
            self.find("error", "P3_OWN_NOCLIPS", "its handler plays no clip")
            return None
        names = [head, *(f"{head}_{step_number}" for step_number in range(2, len(plan.steps) + 1))]
        hand = "".join(f"{blend:x}" for blend in self._walk(self.entry).hand(plan)) or None
        stands = self._stands(self.entry, arms)
        made = []
        for step_number, step in enumerate(plan.steps):
            if names[step_number] in self.manifest.moves:
                continue
            self.item = names[step_number]
            after = names[step_number + 1] if step_number + 1 < len(names) else None
            move = self._move(step, names[step_number] if step.rings else after)
            move.hand = hand if after is None else None
            move.stands = stands
            self.manifest.moves[names[step_number]] = move
            made.append(names[step_number])
        self.made += made
        if plan.steps[-1].rings:
            if self._hand(plan) is not None:
                self.find("info", "P3_OWN_NEXT", f"{self._lead(plan)}: its last clip starts over")
            return None
        return names[-1] if names[-1] in made else None

    def _pick(self, entry: Entry, arms: Sequence[Arm]) -> None:
        """A picker over a variant per arm, and what follows them."""
        head = entry.name
        picks, lasts = [], []
        for index, arm in enumerate(arms):
            name = f"{head}_a{index}"
            self.entry, self.item = entry, name
            if (last := self._chain(name, arm.plan, (index,))) is not None:
                lasts.append((arm.plan, last))
            picks += [(low, high, name) for low, high in arm.arcs]
        self.entry, self.item = entry, head
        self.manifest.moves[head] = Move(pick=sorted(picks), label=self._label())
        self.made.append(head)
        if self._listed(entry):
            return
        alike = len({self._hand(plan) for plan, _ in lasts}) == 1 and all(
            len(plan.steps) == 1 for plan, _ in lasts
        )
        if alike and len(lasts) == len(arms) and entry not in self._handed():
            lasts = [(lasts[0][0], head)]
        for plan, last in lasts:
            self._follow(entry, plan, last)

    def _parting(self, entry: Entry) -> list[tuple[int, int, Hand]]:
        """What `entry` hands over to by where the target stands by then, where its arms play one
        plan and what follows can be told so; else empty."""
        arms = self._arms(entry)
        if len(arms) < 2 or entry in self._parted:
            return self._parted.get(entry, [])
        self._parted[entry] = []  # what leads back here finds none
        arcs = self._walk(entry).parting(self.walk.moveset.pairs[entry.pair], arms)
        hands = [self._hand(arm.plan) for arm in arms] if arcs else []
        ways = [(low, high, hands[index]) for low, high, index in arcs or ()]
        if ways and ways_of(ways) is not None:
            told = [(low, high, hand) for low, high, hand in ways if hand and self._single(hand)]
            self._parted[entry] = told if len(told) == len(ways) else []
        return self._parted[entry]

    def _single(self, hand: Hand) -> bool:
        """Whether `hand` goes on into one move, not a picker of some."""
        if hand.make is None:
            return hand.name is not None
        return len(self._arms(hand.make)) == 1 or bool(self._parting(hand.make))

    def _part(self, entry: Entry, ways: Sequence[tuple[int, int, Hand]], last: str) -> None:
        """Hand `last` over to the way the target stands at its end."""
        picks = [(low, high, hand.name) for low, high, hand in ways if hand.name is not None]
        if any(last in sequence.reach(self.manifest, name) for _, _, name in picks):
            self.entry, self.item = entry, entry.name
            self.find("info", "P3_OWN_NEXT", "one way it hands over would close a ring")
            return
        picker = f"{last}_next"
        self.manifest.moves[picker] = Move(pick=picks, label=self._label())
        self.manifest.moves[last].after = picker
        self.made.append(picker)
        for hand in dict.fromkeys(hand for _, _, hand in ways):
            if hand.make is not None:
                self.run(hand.make)

    def _follow(self, entry: Entry, plan: Plan, last: str) -> None:
        """Hand `last` over to the move of the pair the handler ends into. Linked before that
        pair is derived, so a pair that leads back sees the ring and is the one cut."""
        hand = self._hand(plan)
        if hand is None:
            return
        name, text = hand.name, hand.text
        if name is not None:
            target = self.manifest.moves.get(name)
            if target is not None and not target.own:
                text = f"{self._lead(plan)}: moves.{name} is no own move"
            elif last in sequence.reach(self.manifest, name):
                text = f"{self._lead(plan)}: following it would close a ring"
        if name is None or text:
            self.entry, self.item = entry, entry.name
            self.find("info", "P3_OWN_NEXT", text)
            return
        self.manifest.moves[last].after = name
        if hand.make is not None:
            self.run(hand.make)

    @staticmethod
    def _lead(plan: Plan) -> str:
        over = [f"{main},{sub}" for main, sub in plan.leaves if (main, sub) not in RESTS]
        return f"it hands over to pair{'s' if len(over) > 1 else ''} {', '.join(over)}"

    def _hand(self, plan: Plan) -> Hand | None:
        """What a complete plan hands over to; None when it ends at rest or did not end."""
        over = [pair for pair in plan.leaves if pair not in RESTS]
        if not plan.complete or not over:
            return None
        if len(plan.leaves) > 1:
            ends = ", ".join(f"{main},{sub}" for main, sub in plan.leaves)
            return Hand(text=f"it hands over to one of pairs {ends}, as the run goes: not followed")
        lead = self._lead(plan)
        target = self.walk.dispatched(over[0])
        brain = self.manifest.brain
        plays = [] if brain is None else brain.targets(target)
        if plays and not (len(plays) == 1 and isinstance(plays[0], str)):
            what = f"host pair {plays[0][0]},{plays[0][1]}" if len(plays) == 1 else "several moves"
            return Hand(text=f"{lead}, which [brain.pairs] plays as {what}: not followed")
        name = plays[0] if plays else own_name(target)
        assert isinstance(name, str)
        if name in self._authored:
            return Hand(name)
        make = brain.derived().get(name) if brain is not None else None
        make = make or (target if name == own_name(target) else None)
        if make is None:
            return Hand(text=f"{lead}, which the port does not play: no pair derives {name}")
        entry = self._entered(make, p3hits.any_carry(plan.carries), self._place(plan.stands) or 0)
        if why := self._unplayable(entry):
            return Hand(text=f"{lead}, which the port does not play: {why}")
        return Hand(entry.name, entry)

    def _entered(self, make: Pair, carried: int, stance: int) -> Entry:
        """`make` entered with `carried` by a monster that stands so: out of whichever clip, or the
        first of its kind that comes to the same where it goes by the clip."""
        entry = self._standing(Entry(make, p3hits.came_from(carried, 0)), stance)
        if not any(arm.plan.follows for arm in self._arms(entry)):
            return entry
        kind, own = self._followers.setdefault(entry, [entry]), entry._replace(carried=carried)
        alike = (other for other in kind if _course(self._arms(other)) == _course(self._arms(own)))
        found = next(alike, own)
        if found not in kind:
            kind.append(found)
        return found

    def _unplayable(self, entry: Entry) -> str:
        """Why `entry` yields no moves a hand-over can go on into; empty when it does."""
        arms = self._arms(entry)
        if not arms:
            return "the donor has no such pair"
        picks = [(*arc, index) for index, arm in enumerate(arms) for arc in arm.arcs]
        if len(arms) > 1 and ways_of(picks) is None and not self._parting(entry):
            text = "by the target's bearing, not left, right and ahead"
            return f"it picks among {len(arms)} plans {text}"
        for plan in (arm.plan for arm in arms):
            if not plan.steps:
                return "its handler plays no clip"
            if lacking := [step.clip for step in plan.steps if step.clip not in self.walk.lengths]:
                return f"it plays clip {lacking[0]}, which the donor lacks"
            if not plan.complete:
                why = next((note.text for note in plan.notes if note.code == "unresolved"), "")
                gave_up = "the walk gave up before its handler ended"
                return gave_up + (f" ({why})" if why else "")
        return ""

    def _links(self, start: Sequence[Entry]) -> tuple[list[Entry], set[Entry]]:
        """`start` and what is derived to follow them, in order; and what some chain hands over
        to."""
        out = list(dict.fromkeys(start))
        into: set[Entry] = set()
        todo = list(out)
        while todo:
            for arm in self._arms(todo.pop(0)):
                hand = self._hand(arm.plan)
                if hand is not None and hand.make is not None:
                    into.add(hand.make)
                    if hand.make not in out:
                        out.append(hand.make)
                        todo.append(hand.make)
        return out, into

    def _handed(self) -> set[Entry]:
        """What a chain hands over to: its picker stands behind an `after`."""
        if self._into is None:
            self._into = self._links(self.entries)[1]
        return self._into

    def finish(self) -> Brought | None:
        """The attack records the moves bring, once every pair has had its say: only then are their
        active frames known. One `P3_OWN_RECORD` for each."""
        for record, (near, item) in self._near.items():
            got = self._own_records().take(record)
            if isinstance(got, Own):
                attack = got.attack
                joints = ", ".join(map(str, sorted(set(got.joints))))
                self.item = item
                self.find(
                    "info",
                    "P3_OWN_RECORD",
                    f"donor record {record} plays its own volumes{near}: attack {got.id} on set "
                    f"{got.set} ({len(got.joints)} volume(s) on joint(s) {joints}), power "
                    f"{attack.power}, {got.family}, active {attack.active} frames"
                    + "".join(f"; {loss}" for loss in lost(self.matcher().hits.records[record])),
                )
        return None if self._records is None else self._records.brought()

    def _notes(self, plan: Plan) -> None:
        codes: dict[str, tuple[Level, str]] = {
            "branch": ("info", "P3_OWN_BRANCH"),
            "record": ("info", "P3_OWN_BRANCH"),
            "limit": ("info", "P3_OWN_BRANCH"),
            "motion": ("info", "P3_OWN_MOTION"),
            "look": ("info", "P3_OWN_LOOK"),
            "launch": ("info", "P3_OWN_LAUNCH"),
            "unresolved": ("warning", "P3_OWN_PARTIAL"),
        }
        for note in plan.notes:
            level, code = codes[note.code]
            self.find(level, code, note.text)
        if plan.alternatives:
            paths = "; ".join(
                " ".join(map(str, alternative)) or "none" for alternative in plan.alternatives
            )
            self.find(
                "info", "P3_OWN_BRANCH", f"other paths through its branches play clips {paths}"
            )
        if not plan.complete and plan.steps:
            self.find("warning", "P3_OWN_PARTIAL", "the walk gave up before the handler ended")

    def flinch(self) -> None:
        """The move and the rule that play the donor's own flinch, whichever part was struck."""
        clip = self.walk.moveset.pairs[FLINCH].clips[0]
        self.manifest.moves["flinch"] = Move(clip=self._clip(clip), steer=Steer(walls=False))
        self.manifest.behaviour.blocks["flinch"] = Block("on_flinch", (0.0, 0.0), play=["flinch"])

    def _clip(self, cid: int) -> str:
        held = layout.holder(self.manifest, cid)
        if held is not None:
            return held
        name = f"p3_{cid}"
        while name in self.manifest.clips:
            name += "_"
        self.manifest.clips[name] = Clip(source=cid)
        return name

    def _move(self, step: Step, after: str | None) -> Move:
        """The step as a move, from the clip frame the donor started it at to the one it ended
        at (`_stop`); `length`, in AI frames, only for a step on a looping clip."""
        length = self.walk.lengths[step.clip]
        frames, start = round(length.frames), round(step.start)
        air = self._air(step, start, frames)
        # a lifted copy is the source cut at `start`: the move counts its frames from there
        off, size = (start, len(step.lift) - 1) if air else (0, frames)
        looping = length.loop and not air
        stop = self._stop(step, looping, start, frames, off if air else None)
        past = step.near is not None and (step.near.past or step.near.covers)
        played = (start - off, stop - off if stop else size)  # the clip frames it plays
        blend = min(step.held, MOST_BLEND)
        # what the clock of its travel and code turn counts, the AI frame past the clip's end too
        clock = (0 if step.settles else blend) + (size - played[0]) // KEY_STEP + 2
        code = self._code(step, clock)
        if step.aim and code is None:
            step = dataclasses.replace(step, aim=False)
        attacks = self._attacks(step, start, stop or frames + looping, off)
        return Move(
            clip=air or self._clip(step.clip),
            attacks=attacks,
            projectiles=self._projectiles(
                step, off, (played[0], min(played[1], size) - 1), MOVE_ATTACKS - len(attacks)
            ),
            steer=self._steer(step, length.loop and not step.lift, off, played),
            length=max(1, step.ticks) if looping and not (stop or past) else None,
            start=start - off,
            stop=stop - off if stop else 0,
            travel=self._travel(step, clock),
            lunge=self._lunge(step, off, played),
            code_turn=code,
            after=after,
            label=self._label(),
            blend=-blend if step.still else blend,
            speeds=self._speeds(step, off),
            along=step.along if step.travel else "start",
            lead=length.lead(step.start, step.speed) if blend else None,
            near=step.near,
        )

    def _code(self, step: Step, room: int) -> list[int] | None:
        """The step's code turn up to the clip's end, if a move holds it."""
        code = _tailless(step.code[:room])
        if len(code) > moves.TURNS:
            text = f"its code turn has {len(code)} values, a move holds {moves.TURNS}"
            self.find("info", "P3_OWN_MOTION", f"{text}: left out")
            return None
        return [p3motion.signed16(value) for value in code] if any(code) else None

    def _speeds(self, step: Step, off: int) -> list[tuple[int, int]] | None:
        """The step's clip speeds, their frames counted from clip frame `off`."""
        if len(step.speeds) > MOST_SPEEDS:
            text = f"its clip changes speed {len(step.speeds)} times, a move holds {MOST_SPEEDS}"
            self.find("info", "P3_OWN_MOTION", f"{text}: the last are left out")
        return [
            (max(0, p3motion.reached(frame) - off), max(1, round(factor * 100)))
            for frame, factor in step.speeds[:MOST_SPEEDS]
        ] or None

    def _stop(self, step: Step, loop: bool, start: int, frames: int, lifted: int | None) -> int:
        """The clip frame a step ends at, 0 for its clip's end: where the handler's test of the
        cursor was crossed, else where the walk's cursor stood when it handed over (the engine
        holds the cursor through a blend, so AI frames would end it early). A lifted copy
        (`lifted`: its first clip frame) also ends where its height last is at rest or above, so
        the landing clip takes the fall. A loop has none: it ends by `length`. Past the clip's end
        where the handler waits there."""
        if step.near is not None and step.near.covers and step.stop is None:
            return 0
        if step.waits:
            return frames + min(KEY_STEP * step.waits + 1, int(addresses.MOVE_HOLDS))
        stop = round(step.stop) if step.stop is not None else 0
        if not start < stop <= frames:
            stop = 0
        if not stop and not loop and step.ended != "clip":
            stop = min(p3motion.reached(step.reached), frames)
        if lifted is not None and lifted + len(step.lift) - 1 > frames:  # round the clip's loop
            stop = lifted + len(step.lift) - 1
        if lifted is not None:
            last = max(
                (frame for frame, height in enumerate(step.lift) if height >= 0),
                default=len(step.lift) - 1,
            )
            if last < len(step.lift) - 1:
                stop = min(stop or frames, lifted + last)
        return stop if start < stop else 0

    def _air(self, step: Step, start: int, frames: int) -> str | None:
        """The name of the one-shot copy of the step's clip cut to the frames it plays, which
        carries its height over rest (`Clip.lift`) in an entry of its own; None where it has no
        height, or the copy cannot be made."""
        if not step.lift:
            return None
        last_frame = len(step.lift) - 1
        if start + last_frame > frames and not self.walk.lengths[step.clip].loop:
            self.find(
                "info",
                "P3_OWN_AIR",
                f"clip {step.clip} is {frames} frames and the step plays {last_frame} from "
                f"{start}: its "
                "height is left out",
            )
            return None
        lift = list(step.lift)
        for name, clip in self.manifest.clips.items():
            if (clip.source, clip.start, clip.frames, clip.lift) == (
                step.clip,
                start,
                last_frame,
                lift,
            ):
                return name
        taken = {clip.slot for clip in self.manifest.clips.values() if clip.lift is not None}
        free = [entry for entry in self.spare() if entry not in taken]
        if not free:
            self.find(
                "error",
                "P3_OWN_AIR",
                f"no free executor entry for the lifted copy of clip {step.clip}",
            )
            return None
        name = f"p3_{step.clip}_air"
        while name in self.manifest.clips:
            name += "_"
        self.manifest.clips[name] = Clip(
            slot=free[0], source=step.clip, start=start, frames=last_frame, lift=lift
        )
        peak = max(lift, key=abs)
        self.find(
            "info",
            "P3_OWN_AIR",
            f"clip {step.clip} frames {start} to {start + last_frame} carry a height of "
            f"{peak:+.0f} over "
            f"rest, as clips.{name} in entry {free[0]}",
        )
        return name

    def _travel(self, step: Step, room: int) -> list[tuple[float, float]] | None:
        """The step's travel by code, `room` samples of it at most and a held tail left off."""
        found = _tailless(step.travel)
        room = min(room, moves.SAMPLES)
        if len(found) > room:
            text = f"its travel outruns its clip or what a move holds: kept to {room} samples"
            self.find("info", "P3_OWN_MOTION", text)
            found = _tailless(found[:room])
        return found or None

    def _inside(
        self, what: str, window: tuple[float, float], off: int, played: tuple[int, int]
    ) -> tuple[int, int, float] | None:
        """`window` counted from clip frame `off`, cut to the frames `played`, and the share of
        it that is left; None, said, where none is."""
        low, high = round(window[0]) - off, round(window[1]) - off
        start, end = max(low, played[0]), min(high, played[1])
        if high <= low or end <= start:
            self.find(
                "info", "P3_OWN_MOTION", f"{what} falls outside the frames it plays: left out"
            )
            return None
        if (start, end) != (low, high):
            share = (end - start) / (high - low)
            self.find(
                "info", "P3_OWN_MOTION", f"{what} is cut to the frames it plays ({share:.0%})"
            )
        return start, end, (end - start) / (high - low)

    def _lunge(self, step: Step, off: int, played: tuple[int, int]) -> Lunge | None:
        """The step's lunge, its window counted from the move's first clip frame and cut to the
        frames the move plays, its length by the share of it that is left."""
        got = step.lunge
        inside = None if got is None else self._inside("a lunge", got.window, off, played)
        if got is None or inside is None:
            return None
        low, high, share = inside
        base, grows = got.base * share, got.range * share
        at = max(0, p3motion.reached(got.at) - off) if got.at else 0
        return Lunge((low, high), got.near, got.span, base, grows, got.sight, at)

    def _attacks(self, step: Step, start: int, until: int, off: int = 0) -> list[AttackWindow]:
        """The step's attack windows inside `[start, until]`, counted from clip frame `off`. An
        `until` past the clip's last frame is a loop's: what the handler does not end goes on to the
        move's end."""
        out: list[AttackWindow] = []
        for hit in sorted(step.hits, key=lambda hit: (hit.frame, hit.slot)):
            frame = max(start, round(hit.frame))
            end = round(until if hit.end is None else min(hit.end, until))
            if end <= frame:
                continue
            if hit.carried:
                self.find(
                    "info", "P3_OWN_SPLIT", f"record {hit.record} spans clips: split per clip"
                )
            lasts = end - frame
            if end > self.walk.lengths[step.clip].frames:
                lasts = max(lasts, start + KEY_STEP * step.ticks - frame)
            node = self._node(hit.record, lasts, self.walk.lengths[step.clip].stands(frame, end))
            if node is None:
                continue
            host, life = node
            if life is not None and lasts > life > 0:
                self.find(
                    "info",
                    "P3_OWN_ACTIVE",
                    f"record {hit.record} is active {lasts} frames, host record {host} {life}",
                )
            label = record_label(hit.record)
            out.append(AttackWindow(host, frame - off, end - off, label=label))
        opens = [hit for hit in step.hits if hit.flags & p3hits.FLAG_OPENS]
        joins = [hit for hit in step.hits if hit.flags & p3hits.FLAG_JOINS]
        if opens and joins:
            both = ", ".join(str(hit.record) for hit in (*opens, *joins))
            self.find(
                "info", "P3_OWN_GROUP", f"records {both} land one hit between them in the donor"
            )
        if len(out) > MOVE_ATTACKS:
            self.find(
                "warning",
                "P3_OWN_ATTACK",
                f"{len(out)} attacks on one clip, the move player holds {MOVE_ATTACKS}: "
                f"the last {len(out) - MOVE_ATTACKS} are left out",
            )
            out = out[:MOVE_ATTACKS]
        return out

    def _projectiles(
        self, step: Step, off: int, played: tuple[int, int], room: int
    ) -> list[Projectile]:
        """What the step launches, `room` of them at most, counted from clip frame `off` and kept
        in the first and last frame `played`. Each an AI frame late: MHP3rd takes the place from
        the frame's own pose, MHFU from the one before."""
        shots = {} if self.manifest.brain is None else self.manifest.brain.projectiles
        out: list[Projectile] = []
        strikes: dict[str, list[Launch]] = {}
        for launch in step.launches:
            what = f"the donor's projectile {launch.key}"
            if (shot := shots.get(launch.key)) is None:
                text = f"{what} is not in [brain.projectiles]: left out"
                self.find("warning", "P3_OWN_LAUNCH", text)
                continue
            self._tint(launch, shot.mesh)
            flight = self.flights().get(launch.key) if shot.kind is None else None
            if flight is not None and flight.fuse:
                if shot.mesh is None and flight.record.power:
                    self.find("warning", "P3_OWN_LAUNCH", f"{what} has no mesh: left out")
                else:
                    strikes.setdefault(launch.key, []).append(launch)
                continue
            bone = shot.bone
            if bone is None and launch.bone is not None:
                bone = self.matcher().rig.joint_of.get(launch.bone)
            if bone is None and flight is not None and flight.height:
                bone = ANY_BONE
            if not bone:
                text = f"{what} leaves no bone of the port: left out, [brain.projectiles] can name"
                self.find("warning", "P3_OWN_LAUNCH", f"{text} one")
                continue
            pitch, yaw = (
                (angle or 0) * 360 / p3motion.TURN for angle in (launch.pitch, launch.yaw)
            )
            kind: int | str | None = shot.kind
            if kind is None:
                if flight is None:
                    text = f"how {what} flies is not read: left out, [brain.projectiles] can name"
                    self.find("warning", "P3_OWN_LAUNCH", f"{text} one of the game's kinds")
                    continue
                kind = self._own_kind(launch, shot, flight)
                pitch -= flight.leaves()
                yaw += flight.yaw * 360 / p3motion.TURN
            frame = round(launch.frame + KEY_STEP * step.speed_at(launch.frame)) - off
            out.append(
                Projectile(
                    frame=min(max(played[0], frame), played[1]),
                    bone=bone,
                    kind=kind,
                    variant=shot.variant,
                    pitch=round(pitch) + shot.pitch,
                    yaw=max(-179, (round(yaw) + shot.yaw + 180) % 360 - 180),
                    label=f"MHP3rd projectile {launch.key}",
                    mesh=shot.mesh if shot.kind is not None else None,
                    swing=0.0 if flight is None else flight.swing,
                )
            )
        for key, launches in strikes.items():
            if pattern := self._pattern(launches, shots[key], step, off, played):
                out.append(pattern)
        if len(out) > room:
            text = f"{len(out)} projectiles on one clip, the move player has room for {room}"
            self.find("warning", "P3_OWN_LAUNCH", f"{text}: the last are left out")
        return out[:room]

    def _pattern(
        self, launches: Sequence[Launch], shot: Shot, step: Step, off: int, played: tuple[int, int]
    ) -> Projectile | None:
        """The step's strikes of one kind as the one projectile that makes them."""
        first, strikes = launches[0], []
        for launch in launches:
            frame = round(launch.frame) - off
            if launch.yaw is None or launch.distance is None:
                text = f"the walk cannot tell where the donor's projectile {launch.key} strikes"
                self.find("warning", "P3_OWN_LAUNCH", f"{text}: left out")
            elif played[0] <= frame <= played[1]:
                angle = round((launch.yaw * 360 / p3motion.TURN + 180) % 360 - 180, 2)
                strikes.append(Strike(frame, round(launch.distance, 2), angle))
        if not strikes:
            return None
        strikes.sort(key=lambda strike: strike.frame)
        ahead = strikes[0].frame - round(AHEAD * KEY_STEP * step.speed_at(first.frame))
        return Projectile(
            frame=max(played[0], ahead),
            bone=shot.bone or ANY_BONE,
            kind=self._own_kind(first, shot, self.flights()[first.key]),
            label=f"MHP3rd projectile {first.key}",
            strikes=strikes,
        )

    def _own_kind(self, launch: Launch, shot: Shot, flight: Flight) -> str:
        """The name of the own kind that flies and hits as the donor's `launch` does, but for its
        yaw and swing; one of that name in the port's file is kept."""
        name = f"p3_{launch.object_class}_{launch.kind}"
        kinds = self.manifest.projectile_kinds
        if name in kinds:
            return name
        dealt = flight.record.power
        power = max(1, round(dealt * self._scale())) if dealt else 0
        for loss in lost(flight.record):
            self.find("info", "P3_OWN_LAUNCH", f"the donor's projectile {launch.key}: {loss}")
        radius = max(volume.radius for volume in flight.volumes)
        self._visible(launch, shot.mesh, radius)
        half = p3projectiles.HALVES
        kind = ProjectileKind(
            speed=round(math.hypot(flight.ahead, flight.rise), 3),
            gravity=round(flight.gravity, 3),
            radius=radius,
            power=min(power, 0xFF),
            hits=p3projectiles.HURTS.get(flight.record.kind, "hit" if power else "weak"),
            blow=blow(flight.record),
            lasts=flight.record.length // (half if flight.fuse else 1),
            offset=None if launch.offset is None else list(launch.offset),
            mesh=shot.mesh,
            look=shot.look,
            impact=shot.impact,
            splashes=shot.splashes,
            life=flight.life,
            height=flight.height,
            hover=flight.hover,
            swing_frames=flight.swing_frames,
            fuse=flight.fuse,
            waits=max(0, flight.record.start // half - flight.fuse) if flight.fuse else 0,
            trail=shot.trail or self._trail(launch, flight),
        )
        for other, held in kinds.items():
            if dataclasses.replace(held, label="") == kind:
                return other
        kinds[name] = dataclasses.replace(kind, label=f"MHP3rd projectile {launch.key}")
        return name

    def _trail(self, launch: Launch, flight: Flight) -> Trail | None:
        """What the donor's effect leaves behind, a mesh of its own as an effect mesh more."""
        left = None if flight.fuse else p3effects.trail(self.matcher().package, flight.effects)
        if left is None:
            return None
        mesh: str | int = HAZE
        factor, strength = HAZE_SIZE, HAZE_OPACITY
        if left.model == p3effects.OWN:
            mesh, factor, strength = self._effect_mesh(left.mesh), 1.0, 1.0
        else:
            text = (
                f"the donor's projectile {launch.key} leaves the shared sprite {left.mesh} behind"
            )
            self.find("info", "P3_OWN_LAUNCH", f"{text}: shown as the game's haze")
        return Trail(
            mesh=mesh,
            every=left.every,
            life=min(left.life, TRAIL_HOLDS * left.every, 0xFF),
            start=round(left.start * factor, 3),
            end=round(left.end * factor, 3),
            tint=bytes(left.color).hex().upper(),
            opacity=max(0.01, round(strength * left.alpha / 0xFF, 2)),
            glow=left.glows,
            rides=left.rides,
            faces=left.faces,
        )

    def _tint(self, launch: Launch, name: str | None) -> None:
        """Give the mesh that flies the donor's colour, unless the port's file has one."""
        held, flight = self.manifest.effect_meshes, self.flights().get(launch.key)
        effect = held.get(name or "")
        if name is None or effect is None or flight is None:
            return
        if effect.tint is not None and name not in self._tints:
            return
        shown = p3effects.colour(self.matcher().package, flight.effects, effect.source)
        if shown is None:
            return
        color = bytes(shown).hex().upper()
        if self._tints.setdefault(name, color) != color:
            text = f"the donor's projectile {launch.key} shows {name!r} in {color}"
            self.find("info", "P3_OWN_LAUNCH", f"{text}: stays {self._tints[name]}")
        held[name] = dataclasses.replace(effect, tint=self._tints[name])

    def _effect_mesh(self, source: int) -> str:
        """The name of the donor's mesh `source` as it is; one the port's file has serves, but for
        one that flies: that takes a colour."""
        held, brain = self.manifest.effect_meshes, self.manifest.brain
        flying = set() if brain is None else {shot.mesh for shot in brain.projectiles.values()}
        for name, effect in held.items():
            if name not in flying and dataclasses.replace(
                effect, slot=None, glow=False, label=""
            ) == EffectMesh(source):
                return name
        name = f"p3_effect_{source}"
        held[name] = EffectMesh(source, label="left behind by a projectile")
        return name

    def _visible(self, launch: Launch, name: str | None, radius: float) -> None:
        """Warn of a mesh far smaller than what it hits: a donor's model holds markers too."""
        effect = self.manifest.effect_meshes.get(name or "")
        donated = self.matcher().effects
        if effect is None or donated is None or effect.source not in donated.meshes:
            return
        width = effects.widest(donated.meshes[effect.source]) * effect.size
        if width < radius / 2:
            text = f"the donor's projectile {launch.key} hits within {radius:g} but its mesh"
            self.find("warning", "P3_OWN_LAUNCH", f"{text} {name!r} is only {width:.0f} wide")

    def _node(
        self, record: int, frames: int, stands: Sequence[float]
    ) -> tuple[int, int | None] | None:
        """The host record a donor record plays as for `frames` frames, the port's joint 0 being
        at `stands` meanwhile, and its life; None, with the warning, when there is none."""
        matcher = self.matcher()
        match, records = matcher.match(record), matcher.hits.records
        hurts = 0 <= record < len(records) and family(records[record]) != "roar"
        if match.host is None or (not match.given and (hurts or match.overlap < WHOLE)):
            like = None if hurts or match.host is None else matcher.attack(match.host)
            got = self._own_records().take(record, frames, like, stands)
            if isinstance(got, Own):
                near = "" if match.best is None else f" (host {match.best}: {match.overlap:.2f})"
                self._near.setdefault(record, (near, self.item))
                return got.id, got.attack.active
            fallback = "left out" if match.host is None else f"on host record {match.host}"
            self.find(
                "warning",
                "P3_OWN_ATTACK",
                f"donor record {record} gets none of its own ({got}), closest host record "
                f"{match.best}, overlap {match.overlap:.2f}: {fallback}",
            )
            if match.host is None:
                return None
        active = matcher.attack(match.host)
        return match.host, None if active is None else active.active

    def _own_records(self) -> Records:
        if self._records is None:
            matcher = self.matcher()
            self._records = Records(
                matcher.hits,
                matcher.table,
                matcher.rig.joint_of,
                matcher.bind,
                self._scale(),
            )
        return self._records

    def _scale(self) -> float:
        """Host power over donor power for an own record: the median over the records of this
        port's pairs that matched (the ones `[brain.attacks]` chose left out)."""
        matcher = self.matcher()
        arms = (arm for entry in self._links(self.entries)[0] for arm in self._arms(entry))
        used = {hit.record for arm in arms for step in arm.plan.steps for hit in step.hits}
        ratios = []
        for record in sorted(used):
            got = matcher.match(record)
            host = None if got.host is None or got.given else matcher.attack(got.host)
            donor = (
                self.walk.hits.records[record]
                if 0 <= record < len(self.walk.hits.records)
                else None
            )
            if host is not None and donor is not None and host.power and donor.power:
                ratios.append(host.power / donor.power)
        return statistics.median(ratios) if ratios else POWER_SCALE

    def _steer(
        self, step: Step, walls: bool, off: int = 0, played: tuple[int, int] = (0, 0xFFFF)
    ) -> Steer:
        """The donor's turns, their windows counted from clip frame `off`. A wall ends only a step
        on a looping clip that is no jump, a run (the donor ends no move at a wall: a one-shot
        stop, blow or leap plays out where it stands)."""
        swings = [Swing("aim")] if step.aim else []
        swings += [swing for spread in step.spreads if (swing := self._spread(spread, off, played))]
        swings += [self._turn(turn, off) for turn in step.turns]
        if len(swings) > 1 + MOST_EXTRAS:
            text = f"{len(swings)} turns on one clip, a move holds {1 + MOST_EXTRAS}"
            self.find("warning", "P3_OWN_MOTION", f"{text}: the last are left out")
        first, *extras = swings[: 1 + MOST_EXTRAS] or [Swing()]
        return Steer(
            **vars(first),
            walls=walls,
            extras=extras,
            settles=step.settles,
            slides=list(step.slides) or None,
        )

    def _turn(self, turn: Turn, off: int) -> Swing:
        """A turn toward or away from the target."""
        rate = turn.rate
        if rate is None:
            self.find("info", "P3_OWN_MOTION", "its turn rate is not known: the host's")
        elif not 1 <= rate <= MAX_RATE:
            self.find("info", "P3_OWN_MOTION", f"turn rate {rate} is out of range: the host's")
            rate = None
        start = max(p3motion.reached(turn.window[0]) - off, 0)
        window = (start, max(start + 1, p3motion.reached(turn.window[1]) - off))
        return Swing(
            "away" if turn.away else "hunter",
            rate,
            window=None if turn.hold == "only" else window,
            hold=turn.hold,
        )

    def _spread(self, spread: Spread, off: int, played: tuple[int, int]) -> Swing | None:
        """A turn of a fixed total, or an aim, across a window; None, said, where it is left
        out."""
        if spread.aims and spread.window[0] >= off:
            # not cut: the player turns the share of it that the frames it plays hold
            window = (round(spread.window[0]) - off, round(spread.window[1]) - off)
            return Swing("aim", angle=round(spread.degrees, 1), window=window)
        inside = self._inside("a fixed turn", spread.window, off, played)
        total = spread.total
        if inside is None or spread.aims or total is None or abs(total) >= p3motion.TURN:
            if inside is not None:
                self.find("info", "P3_OWN_MOTION", f"a turn of {total} units is left out")
            return None
        low, high, share = inside
        return Swing("fixed", angle=spread.degrees * share, window=(low, high))


STANDS = 1.0
"""World units: a step with less travel left past what one move holds has come to a stand."""


def _fitted(plan: Plan, lengths: Mapping[int, Length]) -> Plan:
    """`plan` with each step whose travel or code turn no one move holds as two on its clip."""
    steps = [part for step in plan.steps for part in _parts(step, lengths.get(step.clip))]
    return plan if len(steps) == len(plan.steps) else dataclasses.replace(plan, steps=tuple(steps))


def _parts(step: Step, length: Length | None) -> tuple[Step, ...]:
    """`step`, or the two that go on into each other where a move cannot hold it: as late as the
    first can last, at a clip frame no hit or turn of it spans."""
    held = step.travel[moves.SAMPLES - 1 :]
    long = len(_tailless(step.code)) > moves.TURNS
    long = long or any(math.dist(held[0], later) > STANDS for later in held)
    whole = step.lift or step.aim or step.lunge or step.near or step.rings or step.speeds
    if length is None or not long or whole or step.along == "target":
        return (step,)
    spans = [(hit.frame, hit.end or length.frames) for hit in step.hits]
    spans += [turn.window for turn in step.turns] + [spread.window for spread in step.spreads]
    for tick in range(min(moves.SAMPLES, moves.TURNS) - 1, step.held, -1):
        at = step.start + KEY_STEP * (tick - step.held)
        if at < length.frames and not any(low < at < high for low, high in spans):
            return _cut_at(step, tick, at)
    return (step,)


def _cut_at(step: Step, tick: int, at: float) -> tuple[Step, Step]:
    """`step` up to its AI frame `tick`, at clip frame `at`, and the rest of it, whose travel is in
    the monster's own frame as it stands then."""
    code = step.code[tick:] or step.code[-1:] or (0,)
    turned = (step.code[: tick + 1] or (0,))[-1] if step.along == "start" else 0
    angle = turned * math.tau / p3motion.TURN
    sine, cosine = math.sin(angle), math.cos(angle)
    travel = step.travel[tick:] or step.travel[-1:]
    gone = [(x - travel[0][0], z - travel[0][1]) for x, z in travel]
    first = dataclasses.replace(
        step,
        ended="cursor",
        ticks=tick,
        hits=tuple(hit for hit in step.hits if hit.frame < at),
        launches=tuple(launch for launch in step.launches if launch.frame < at),
        turns=tuple(turn for turn in step.turns if turn.window[0] < at),
        spreads=tuple(spread for spread in step.spreads if spread.window[0] < at),
        stop=at,
        reached=at,
        travel=step.travel[: tick + 1],
        code=step.code[: tick + 1],
        waits=0,
    )
    rest = dataclasses.replace(
        step,
        blend=None,
        start=at,
        ticks=step.ticks - tick,
        hits=tuple(hit for hit in step.hits if hit.frame >= at),
        launches=tuple(launch for launch in step.launches if launch.frame >= at),
        turns=tuple(turn for turn in step.turns if turn.window[0] >= at),
        spreads=tuple(spread for spread in step.spreads if spread.window[0] >= at),
        travel=tuple((x * cosine - z * sine, x * sine + z * cosine) for x, z in gone),
        code=tuple(value - code[0] for value in code) if any(code) else (),
        held=0,
        settles=0,
        slides=(),
        still=False,
    )
    return first, rest


Value = TypeVar("Value")


def _tailless(values: Sequence[Value]) -> list[Value]:
    """`values` without a held tail: what follows the last is as it."""
    out = list(values)
    while len(out) > 2 and out[-1] == out[-2]:
        out.pop()
    return out


def pairs(brain_spec: Brain) -> list[Pair]:
    """The donor pairs whose own move the build derives, in order."""
    return sorted(brain_spec.derived().values())


def anchored(port_manifest: Manifest, derived: Collection[str]) -> set[str]:
    """The derived moves something outside the derived set names: `[brain.pairs]`, the behaviour
    graph, an effect, or the `after` of a move that is not derived."""
    named: set[str] = set()
    if port_manifest.brain is not None:
        for key in port_manifest.brain.pairs:
            named.update(
                target
                for target in port_manifest.brain.targets(pair_of(key))
                if isinstance(target, str)
            )
    for blk in port_manifest.behaviour.blocks.values():
        named.update(blk.play)
    named.update(port_manifest.behaviour.moves)
    named.update(effect.move for effect in port_manifest.effects)
    named.update(
        move.after
        for name, move in port_manifest.moves.items()
        if move.after and name not in derived
    )
    return named & set(derived)


def _picks(move: Move, now: Callable[[str], str]) -> list[tuple[int, int, str]] | None:
    """A picker's arcs with each variant named as `now` has it, neighbours on one variant joined."""
    if move.pick is None:
        return None
    out: list[tuple[int, int, str]] = []
    for low, high, name in sorted(move.pick):
        if out and out[-1][2] == now(name) and out[-1][1] + 1 == low:
            out[-1] = (out[-1][0], high, out[-1][2])
        else:
            out.append((low, high, now(name)))
    return out


def share(port_manifest: Manifest, derived: Iterable[str]) -> dict[str, str]:
    """Merge the derived moves equal in every field but `label` (their `after` compared as this
    pass renames it) until none are: equal tails make their predecessors equal. The one kept is an
    anchored move, else the first derived; two anchored moves stay apart. Every `after` that
    named a dropped move names the kept one. Returns each dropped move's kept one."""
    names = list(dict.fromkeys(derived))
    keep = anchored(port_manifest, names)
    gone: dict[str, str] = {}

    def now(name: str) -> str:
        while name in gone:
            name = gone[name]
        return name

    while True:
        groups: list[tuple[Move, list[str]]] = []
        for name in (name for name in names if name not in gone):
            move = port_manifest.moves[name]
            after = "itself" if move.after == name else move.after and now(move.after)
            key = dataclasses.replace(move, label="", after=after, pick=_picks(move, now))
            for first, same in groups:
                if first == key:
                    same.append(name)
                    break
            else:
                groups.append((key, [name]))
        merged = False
        for _, same in groups:
            kept = next((name for name in same if name in keep), same[0])
            for name in same:
                if name != kept and name not in keep:
                    gone[name] = kept
                    merged = True
        if not merged:
            break
    for name in names:
        # a picker whose variants all came to one is that move
        pick = None if name in gone else port_manifest.moves[name].pick
        only = {now(target) for _, _, target in pick or ()}
        if len(only) == 1 and (target := next(iter(only))) not in keep:
            others = (
                other
                for other_name, other in port_manifest.moves.items()
                if other_name != name and other.pick
            )
            if not any(
                now(target_name) == target
                for other in others
                for _, _, target_name in other.pick or ()
            ):
                picker, only_move = port_manifest.moves[name], port_manifest.moves[target]
                port_manifest.moves[name] = dataclasses.replace(
                    only_move, label=picker.label, after=picker.after or only_move.after
                )
                gone[target] = name
    for move in port_manifest.moves.values():
        if move.after in gone:
            move.after = now(move.after)
        move.pick = _picks(move, now)
    for name in gone:
        del port_manifest.moves[name]
    return {name: now(name) for name in gone}


@lru_cache(maxsize=1)
def _walk(p3rd: Extracted, monster: int, anim: bytes, slot: int, charge: bool) -> Walk:
    """The donor's walk, which nothing in a port changes: a port derived again, edited or not, has
    its pairs planned already."""
    return (p3charge.walk_of if charge else Walk.from_monster)(p3rd, monster, anim, slot)


def donor_walk(port_manifest: Manifest, data: Data) -> Walk:
    """The donor's moves as a port with a `[brain]` reads them; one walk for every caller."""
    brain, anim = port_manifest.brain, files(port_manifest.source).anim
    assert brain is not None
    return _walk(data.p3rd, brain.donor, data.p3rd.read(anim), brain.slot, brain.charge)


def expand(port_manifest: Manifest, data: Data) -> tuple[Prepared, list[Finding]]:
    """`port_manifest` with the own moves its `[brain.pairs]` derive, the clips they play and the
    attack records they bring; `port_manifest` itself without a `[brain]`. A move already in
    `port_manifest.moves` under a derived name is kept."""
    if port_manifest.brain is None:
        return Prepared(port_manifest), []
    walk = donor_walk(port_manifest, data).again()
    out = defaults.filled(port_manifest, walk.moveset, data)
    brain = out.brain
    assert brain is not None
    found: list[Finding] = [
        finding_at("error", "P3_DEVIATION", f"{one.pair} is no pair the port plays")
        for one in out.deviations
        if not brain.targets(one.pair)
    ]
    wanted = [pair for pair in pairs(brain) if own_name(pair) not in out.moves]
    cache: list[Matcher] = []

    def matcher() -> Matcher:
        if not cache:
            cache.append(Matcher(out, data, walk.hits))
        return cache[0]

    hosted: list[fu.Anim] = []

    def spare() -> list[int]:
        if not hosted:
            hosted.append(build.host(port_manifest, data).anim)
        return layout.spare(out.clips, walk.lengths, hosted[0], port_manifest.port.host_species)

    posture = brain.posture
    stance = walk.moveset.stance(posture.query) if posture else None
    values = stance.values.values() if stance else ()
    walks = [(value, walk.standing(stance, value)) for value in values if stance]
    flights = functools.cache(lambda: p3projectiles.read(data.p3rd))
    derive = Derivation(out, walk, matcher, found.append, wanted, spare, walks, flights)
    instead = derive.stances()
    for entry in derive.entries:
        derive.run(entry)
    if brain.flinch:
        derive.flinch()
    brought = derive.finish()
    dropped = share(out, derive.made)
    if posture is not None:
        posture.instead = {
            name: [dropped.get(other, other) for other in others]
            for name, others in instead.items()
        }
    found[:] = dict.fromkeys(
        finding_at(
            finding.level,
            finding.code,
            finding.message,
            None,
            dropped.get(finding.where, finding.where) or None,
        )
        for finding in found
    )
    wall = p3species.wall(data.p3rd, brain.donor, brain.slot)
    brought = dataclasses.replace(brought or Brought(), wall=wall)
    if brain.leaving is not None and (ways := leave.ways(out, data)) is not None:
        names = _sides(out, brain.leaving)
        past = max((_past(out, name, walk) for name in names), default=0.0)
        brought = dataclasses.replace(brought, movement=ways.block(max(0.0, past)))
    species = port_manifest.port.host_species
    if (
        any(move.played and move.carrier is None for move in out.moves.values())
        and species not in hosts.HOSTS
    ):
        text = f"no carrier is known: {hosts.missing(species)}"
        found.append(finding_at("error", "P3_OWN_CARRIER", text))
    if (name := sum(move.played for move in out.moves.values())) > OWN_MOVES:
        found.append(
            finding_at(
                "error", "P3_OWN_SLOTS", f"{name} own moves, the framework holds {OWN_MOVES}"
            )
        )
    return Prepared(out, brought), found


def _sides(out: Manifest, leaving: Leaving) -> list[str]:
    """Make the picks between two moves by the side of the stop that the way out of an area asks
    for; the names of every move of that way."""
    brain = out.brain
    assert brain is not None
    targets = [target for pair in leaving.pairs for target in brain.targets(pair)]
    names = sorted(
        {name for one in targets if isinstance(one, str) for name in brain.variants(one)}
    )
    for name in names:
        move = out.moves.get(name)
        for _, left, right in bands_of(move.pick) if move and move.pick else ():
            if left != right:
                out.moves[sided(left, right)] = Move(pick=[(0, 127, left), (128, 255, right)])
                leaving.turns.append(sided(left, right))
    leaving.turns = sorted(set(leaving.turns))
    return names


def _past(out: Manifest, name: str, walk: Walk) -> float:
    """How far past its target the sequence of `name` comes to a stand: what it plays on after the
    last move that goes the way to it."""
    past: float | None = None
    for move in (out.moves[one] for one in sequence.chain(out, name)):
        if move.near is not None and move.near.covers:
            past = float(move.near.distance)
        elif past is not None and move.clip is not None:
            clip = out.clips[move.clip]
            length, cut = walk.lengths[clip.id], clip.start or 0
            _, ahead = length.way(cut + move.start, cut + move.stop if move.stop else length.frames)
            past += ahead
    return past or 0.0


def volume_shares(prepared: Prepared, data: Data) -> list[Share]:
    """A `Share` for every damaging window the own moves of a port, already expanded, took from the
    donor; none without a `[brain]`."""
    port_manifest = prepared.manifest
    windows = [
        (name, window.id, record)
        for name, move in port_manifest.moves.items()
        for window in move.attacks
        if (record := labelled_record(window.label)) is not None
    ]
    if port_manifest.brain is None or not windows:
        return []
    walk = donor_walk(port_manifest, data)
    matcher = Matcher(port_manifest, data, walk.hits)
    return [
        Share(name, record, host, matcher.share(record, host, prepared.brought))
        for name, host, record in windows
        if family(walk.hits.records[record]) != "roar"
    ]


def expanded(port_manifest: Manifest, data: Data, report: Report | None = None) -> Prepared:
    """`expand` and `hurt.expand`, each finding handed to `report`; `ManifestError` for the first
    error."""
    prepared, found = expand(port_manifest, data)
    out, more = hurt.expand(prepared.manifest, data)
    hand_over([*found, *more], report)
    return dataclasses.replace(prepared, manifest=out)
