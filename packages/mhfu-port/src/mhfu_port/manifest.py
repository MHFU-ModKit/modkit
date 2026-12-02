# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's manifest, `ports/<name>.toml`: the donor's files, the host, the build settings and
the port's own clips, moves, behaviour graph, volumes, attacks and effects.

A key left out takes its default, and `dumps` leaves out every value equal to its default. The
files carry no comments: an editor changes the dataclasses and writes the whole file with
`save`, which refuses a manifest that would not load back. A schema 1 file, whose behaviour is a
`[[rule]]` list, loads as the graph `behaviour.migrate` makes of it.
"""

from __future__ import annotations

import dataclasses
import functools
import re
import tomllib
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar

import tomli_w
from mhfu import addresses, files, hitzone, inject, steering
from mhfu_ai_script import vars as script_vars

from . import behaviour
from .behaviour import Behaviour, Rule, migrate, validate
from .records import ANIM, GEO

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

__all__ = [
    "Attack",
    "AttackWindow",
    "BYTE",
    "Brain",
    "Build",
    "Claim",
    "Clip",
    "DERIVED_TURNS",
    "EVENTS",
    "Effect",
    "Hitbox",
    "HitzoneState",
    "Hurtbox",
    "MOVE_ATTACKS",
    "Manifest",
    "ManifestError",
    "Move",
    "NODE_CAPSULE",
    "NODE_SPHERE",
    "OWN",
    "OWN_MOVES",
    "PART_EVENTS",
    "Pair",
    "Part",
    "Plays",
    "ROWS",
    "SEAM_RULES",
    "SHAPES",
    "Skin",
    "Source",
    "Steer",
    "TURNS",
    "Target",
    "Turn",
    "UNLIMITED_DIST",
    "check",
    "discover",
    "dumps",
    "load",
    "loads",
    "own_name",
    "pair_of",
    "save",
    "span_problems",
]

SCHEMA = 2
LEGACY_SCHEMA = 1
"""Read as well: its behaviour is a `[[rule]]` list."""

Skin = Literal["auto", "transfer", "source"]
SKINS: tuple[Skin, ...] = typing.get_args(Skin)
Shape = Literal["sphere", "capsule"]
SHAPES: tuple[Shape, ...] = typing.get_args(Shape)
Turn = Literal["clip", "still", "hunter", "away", "fixed", "aim"]
DERIVED_TURNS: tuple[Turn, ...] = ("aim",)
"""Turn modes only a derivation makes: they need a `code_turn`, so an editor does not offer them."""
TURNS: tuple[Turn, ...] = tuple(turn for turn in typing.get_args(Turn) if turn not in DERIVED_TURNS)
"""The turn modes a person picks."""

# shared with the behaviour graph, which sits under this module and defines them
ManifestError = behaviour.ManifestError
Event = behaviour.Event
EVENTS = behaviour.EVENTS
PART_EVENTS = behaviour.PART_EVENTS
MAIN_STATES = behaviour.MAIN_STATES
PARTS = behaviour.PARTS
SEAM_RULES = behaviour.SEAM_RULES
UNLIMITED_DIST = behaviour.UNLIMITED_DIST
_need = behaviour.need
_toml = behaviour.toml

MOVE_ATTACKS: int = addresses.MOVE.ATTACKS.count or 0
"""Attacks the move player holds per move."""
OWN_MOVES: int = addresses.EM_MOVES.MOVES.count or 0
"""Own moves the framework holds per port."""
MAX_FRAME = 0xFFFF
"""The clip frame a move's `start` or `stop` can name: the executor stores it in 16 bits."""
LIFT_RANGE = 2048
"""World units a clip's lift stays under: a joint's location is a 16-bit count of sixteenths."""
ROWS = range(hitzone.MAX_ROW + 1)
BYTE = range(0x100)
JOINER, NODE_CAPSULE, NODE_SPHERE = hitzone.MARKER_BONES
"""Volume bones that are coordinate spaces, not joints; see `mhfu.hitbox`."""


@dataclass
class Port:
    """The port and the MHFU monster it rides."""

    name: str
    host_species: int
    """The species whose overlay runs the port and whose model PAC it replaces."""
    pac: str
    """File name of the built model PAC."""
    replace: list[int] = field(default_factory=list)
    """Quest monster ids swapped for `host_species` when a quest builds its targets."""

    @property
    def host_frame(self) -> int:
        """Extracted file id of the host's model PAC."""
        return files.monster_pac(self.host_species)

    @property
    def fid(self) -> int:
        """The file id the engine asks for when it loads `host_frame`."""
        return files.engine_id(self.host_frame)

    @property
    def orig(self) -> str:
        """Name of the pristine `host_frame` in the inject directory."""
        return inject.orig_filename(self.host_frame)


@dataclass
class Source:
    """The donor: its game, species and files."""

    model: int
    """Model, skeleton and textures."""
    game: str = "mhp3rd"
    em_id: int | None = None
    """Donor species, for a donor the builder's tables do not know; picks the anim
    record-to-bone map. Negative builds unmapped."""
    geo_override: int | None = field(default=None, metadata=_toml("geo"))
    anim_override: int | None = field(default=None, metadata=_toml("anim"))

    @property
    def geo(self) -> int:
        """The geometry file: `model + GEO` unless overridden."""
        return self.model + GEO if self.geo_override is None else self.geo_override

    @property
    def anim(self) -> int:
        """The moveset file: `model + ANIM` unless overridden."""
        return self.model + ANIM if self.anim_override is None else self.anim_override


@dataclass
class Build:
    """How the port is built."""

    source_skeleton: bool = False
    """Ship the donor's own rig instead of retargeting onto the host's."""
    skin: Skin = "auto"
    ground_lift: float = 0.0
    """Raises the donor onto MHFU's floor, in engine units; measure it, never guess."""
    animated: int | None = None
    """Overrides the animated joint count derived from the moveset."""
    bone_offset: int | None = None
    """Overrides the donor species' measured anim record-to-bone offset."""
    skip_bones: list[int] | None = None
    """Overrides the donor species' skipped bones."""
    drop_joints: list[int] | None = None
    blend_count: int = field(default=3, metadata=_toml("nb"))
    """Joints a guessed skin blends per vertex."""


@dataclass
class Clip:
    """One clip of the port's vocabulary, the donor's MHP3rd clip `source` (`stream * 100 +
    slot`). Without `slot` it is a name only and `layout` packs the clip; with one it is pinned
    in that executor entry, the a1 that plays it (`source` None: the clip numbered like it).

    `frames` and `loop` fingerprint the clip in a build; `labelled_build` names the build the
    label was written against. With `start`, the entry holds only source frames `start` to
    `start + frames`, so one source can fill several entries.
    """

    slot: int | None = None
    source: int | None = field(default=None, kw_only=True)
    start: int | None = field(default=None, kw_only=True)
    frames: int | None = None
    loop: bool | None = None
    impact_frame: int | None = None
    turn: float | None = None
    """Degrees YAW turns while the clip plays, positive the way YAW grows: toward the
    monster's +x, its left. None: the turn its own body makes (`mhfu_port.travel`)."""
    label: str = ""
    labelled_build: str | None = None
    lift: list[float] | None = None
    """Height over rest, one value per clip frame of the entry, added to joint 0's translation y
    in the built entry (the engine puts the monster's Y back on the floor every frame): a derived
    one-shot copy of its source, in an entry of its own."""

    @property
    def cut(self) -> tuple[int, int] | None:
        """`(start, frames)` of the source the entry holds; None: all of it."""
        if self.start is None or self.frames is None:
            return None
        return self.start, self.frames

    @property
    def id(self) -> int:
        """The MHP3rd clip id."""
        if self.source is not None:
            return self.source
        if self.slot is None:
            raise ManifestError("a clip needs a source or a slot")
        return self.slot


@dataclass
class Claim:
    """The host enter-actions a move takes over: any main in `mains`, every sub or only `sub`."""

    mains: list[int] = field(metadata=_toml("main"))
    sub: int | None = None

    def __post_init__(self) -> None:
        self.mains = sorted(set(self.mains))

    @property
    def mask(self) -> int:
        return sum(1 << main for main in self.mains)


@dataclass
class AttackWindow:
    """Attack record `id`, spawned when the clip reaches `frame` and ended at `end` (None: it
    lives as its record says)."""

    id: int
    frame: int
    end: int | None = None
    label: str = ""


@dataclass
class Steer:
    """How an own move turns, and whether a wall ends it."""

    turn: Turn = "clip"
    """`clip` follows the clip's turn, `hunter` and `away` turn toward or away from the target
    (what the monster aims at: its AI target, the player without one) at `rate`, `fixed` turns
    `angle` degrees over `frames` AI frames or across `window` by cursor, `still` not at all.
    `aim` scales the move's `code_turn` to turn exactly the angle to the target (the AI target's, as
    for `hunter`) at its first playing frame, and needs one."""
    rate: int | None = None
    """YAW units an AI frame at clip speed 1 for `hunter` and `away`, times the speed / 2 in play;
    None: the host charge's."""
    angle: float | None = None
    frames: int | None = None
    walls: bool = True
    dir: float = 0.0
    """Degrees of the travel against the facing, which walls count as ahead (180: backwards)."""
    window: tuple[int, int] | None = None
    """Clip frames `[from, to)` `hunter` and `away` turn in, `fixed` turns across; None: the
    whole move."""


@dataclass
class Move:
    """A host behaviour pair `(main, sub)` and the clip painted while it runs, or, without a
    pair, an own move the framework's move player plays.

    On a pair, the pair owns the hitbox, damage and effects; `clip` (a name in `clips`) or
    `anim` (a raw a1) only the animation. `after` is the move handed to when this one ends or
    has stood `hold_max` ticks; `claim` substitutes it for the host brain's own picks.

    An own move plays its clip on every body part, riding `carrier` (None: the host's hub),
    spawns `attacks` at its clip frames and turns as `steer` says; the host's attacks for the
    clip's entry are muted unless `host_attacks`. It plays from clip frame `start` to `stop` (or
    the clip's end), both clip frames, so they hold at any blend and cursor rate.
    """

    main: int | None = None
    sub: int | None = None
    clip: str | None = None
    anim: int | None = None
    latch: int = 1
    """Executor dispatches one forced move covers."""
    min_gap: int = 2
    """Ticks before the same move may be issued again."""
    allow_unentered: bool = False
    """Bind the pair even though the census never saw the engine enter it."""
    after: str | None = None
    hold_max: int | None = None
    claim: Claim | None = None
    attacks: list[AttackWindow] = field(default_factory=list, metadata=_toml("attack"))
    steer: Steer = field(default_factory=Steer)
    length: int | None = None
    """AI frames from the clip's dispatch, the blend's among them; None: until the clip ends."""
    start: int = 0
    """Clip frame the clip starts at; 0: its first. An attack before it never spawns."""
    stop: int = 0
    """Clip frame the move ends at, when the cursor reaches it; 0: where `length` or the clip's
    end says."""
    travel: list[tuple[float, float]] | None = None
    """An own move's travel by code: cumulative `(x, z)` every 2 clip frames from `start`, in the
    monster's frame at its first playing frame (x its +x, its left; z forward). Each AI frame it
    moves by the curve's change since the last cursor, turned by YAW then and scaled by its size;
    walls and the floor apply as to root motion."""
    lunge: steering.Lunge | None = None
    code_turn: list[int] | None = None
    """An own move's code turn, the donor's entity-yaw curve: cumulative YAW units (a signed 16
    bits each) every 2 clip frames from `start`. Each AI frame the entity's own yaw moves by the
    curve's change since the last cursor, as `travel` moves it, the clip's facing riding on top;
    `steer.turn = "aim"` scales it to the angle to the target."""
    aim_out: int = 0
    """AI frames: when this move hands over to its `after` in place, the angle still to turn to the
    target at the switch is spread over the successor's first `aim_out` AI frames; 0: none."""
    pick: list[tuple[int, int, str]] | None = None
    """A picker: no clip, no slot and no play of its own. Where the target stands to the left of the
    move's facing, `(lo, hi, name)` in 256ths of a turn (0 to 127 the left half, as
    `if_target_in_arc`), the AI script enters the own move `name`, a variant. The arcs cover 0 to
    255 once; a variant is an own move that is no picker."""
    carrier: tuple[int, int] | None = None
    host_attacks: bool = False
    label: str = ""

    @property
    def own(self) -> bool:
        """Played by the move player, not on a host pair."""
        return self.main is None

    @property
    def picker(self) -> bool:
        """Picks among own moves by the target's bearing: no play of its own."""
        return self.pick is not None

    @property
    def played(self) -> bool:
        """An own move with a clip: it has a registry slot."""
        return self.main is None and self.pick is None

    @property
    def pair(self) -> tuple[int, int] | None:
        """The host pair; None for an own move."""
        return None if self.main is None or self.sub is None else (self.main, self.sub)


@dataclass
class Hurtbox:
    """A volume where the port is hit, on the rig the port ships.

    `part` is the damage accumulator it feeds, `hitzone_row` the grid row the hit is scaled by;
    `offset` and `far` (a capsule's far end, key `to`) are bone-relative. `flags` ships verbatim.
    """

    bone: int
    radius: float
    part: int | None = None
    hitzone_row: int | None = None
    shape: Shape = "sphere"
    offset: list[float] | None = None
    far: list[float] | None = field(default=None, metadata=_toml("to"))
    flags: int = 0
    label: str = ""

    @property
    def is_capsule(self) -> bool:
        return self.shape == "capsule"

    @property
    def is_marker(self) -> bool:
        return self.bone in hitzone.MARKER_BONES


@dataclass
class Part:
    """A name for one damage accumulator."""

    index: int
    hitzone_row: int | None = None
    """Advisory: the row is per volume and a part may use several."""
    severable: bool = False
    label: str = ""
    sever_below: int | None = None
    """An HP percent, 1..100: the tail cuts only below it; None: whenever it can."""


@dataclass
class HitzoneState:
    """One damage grid: rows of `hitzone.COLUMNS` percentages. The grid is species data the
    port inherits from its host."""

    name: str = field(metadata=_toml("state"))
    rows: list[list[int]] = field(default_factory=list)
    label: str = ""

    def value(self, row: int, column: str) -> int:
        return self.rows[row][hitzone.COLUMNS.index(column)]


@dataclass
class Hitbox:
    """An attack volume on the port's rig, in the host overlay's volume set `set`."""

    bone: int
    radius: float
    set: int
    shape: Shape = "sphere"
    offset: list[float] | None = None
    far: list[float] | None = field(default=None, metadata=_toml("to"))
    flags: int = 0
    label: str = ""

    @property
    def is_capsule(self) -> bool:
        return self.shape == "capsule"

    @property
    def is_marker(self) -> bool:
        return self.bone in hitzone.MARKER_BONES

    @property
    def is_node_space(self) -> bool:
        """At the attack node's own position rather than on a joint."""
        return self.bone in (NODE_CAPSULE, NODE_SPHERE)


@dataclass
class Attack:
    """The levers set on attack record `id`; None keeps the host's byte."""

    id: int
    power: int | None = None
    element: int | None = None
    volume: int | None = None
    """The volume set the record's node walks."""
    kind: int | None = None
    """The record's kind byte: 1 weak, 2 hit, 29 a node that hurts nobody (em75's)."""
    active: int | None = None
    """The frames its node stays active."""
    label: str = ""

    @property
    def is_empty(self) -> bool:
        levers = (self.power, self.element, self.volume, self.kind, self.active)
        return all(value is None for value in levers)


@dataclass
class Effect:
    """MHFU effect `id` spawned at `bone` on `frame` of `move`."""

    move: str
    frame: int
    id: int
    bone: int
    label: str = ""


Pair = tuple[int, int]
Target = Pair | str
"""What a donor pair plays: a host pair, or an own move's name (`OWN` for the derived one)."""
Plays = Target | list[Target]
"""A `[brain.pairs]` value: one target, or several played in order."""
_PAIR = re.compile(r"(\d+),(\d+)")


@dataclass
class Brain:
    """The donor's AI script spliced into the host's, translated from both games' files at each
    build (`mhfu_port.brain.splice`): the host keeps its own routines but `splice`, whose body
    becomes the donor's `entry` and what it calls."""

    donor: int
    """The MHP3rd monster id whose script it is."""
    splice: str
    """The host routine whose body is replaced."""
    entry: str
    """The donor routine pasted there."""
    slot: int = 0
    """The donor's overlay slot (m0, m1, ...)."""
    history: int | None = None
    """The script variable that keeps the last call, for `switch_prev_call`. None: the host's
    first free variable (`mhfu_ai_script.vars`)."""
    pairs: dict[str, Plays] = field(default_factory=dict)
    """What each donor pair, keyed `"main,sub"`, plays: a host pair, the name of an own move in
    `[moves]`, or `OWN`, or the name `OWN` gives another pair (`derived`); or a list of those, each
    entered in turn (`["own", "p3_7_0"]`: the pair's own move, here a picker of turns by the
    target's bearing, then the move). The splice enters an own move as `enter OWN_MOVE_MAIN k 0`,
    `k` its `moves.slots` slot; a picker as `if_target_in_arc` over its variants, with an own move
    after it in the list as one combo per variant (`moves.combos`); a host pair as `enter main sub
    0`."""
    when: dict[str, bool] = field(default_factory=dict)
    """The arm a donor test with no host counterpart takes, by its MHP3rd opcode name."""
    attacks: dict[str, int] = field(default_factory=dict)
    """The host attack record an own move derived from the donor plays for a donor record, keyed
    by the donor's record id; it overrides the match by volumes. The port may define the host
    record with `[[attack]]` and `[[hitbox]]`; a donor record with neither a match nor an entry here
    gets a spare host record (`brain.spare`)."""
    fatigue: bool = False
    """The donor's stamina runs in the game (`mhfu.em_fatigue`): the build derives the helper's
    table from the donor into the moves module (`brain.fatigue`), and the splice turns the
    donor's `if_tired` (and `if_stamina_low` 0) into the host's `if_gauge_a_low` instead of
    asking `[brain.when]`. The host must leave gauge A alone (`P3_FATIGUE_HOST`)."""
    charge: bool = False
    """The donor's charged state runs in the game (the framework's charge helper): the splice keeps
    the donor's `switch_query` on the two args the helper answers (`CHARGE_QUERY_CHARGED`,
    `CHARGE_QUERY_COOLDOWN`), and the build writes the donor's charge table into the moves module
    (`brain.charge`); without it every `switch_query` is taken as answer 0 (never charged)."""

    def targets(self, pair: Pair) -> list[Target]:
        """What the donor's `pair` plays, in order: host pairs and own moves' names (`OWN`
        resolved to `own_name(pair)`); empty when the map has nothing."""
        target = self.pairs.get(f"{pair[0]},{pair[1]}")
        return [own_name(pair) if target == OWN else target for target in targets_of(target)]

    def target(self, pair: Pair) -> Target | None:
        """What the donor's `pair` comes to: its one target, or the last of a list (the move the
        turn before it leads to); None when the map has nothing."""
        found = self.targets(pair)
        return found[-1] if found else None

    def host_pair(self, pair: Pair) -> Pair | None:
        """The host pair the donor's `pair` enters; None when the map has none or an own move."""
        target = self.target(pair)
        return target if isinstance(target, tuple) else None

    def users(self, move: str) -> list[str]:
        """The `[brain.pairs]` keys that play the own move `move`."""
        return [key for key in self.pairs if move in self.targets(pair_of(key))]

    def rename_move(self, old: str, new: str) -> None:
        """Every `[brain.pairs]` item that plays the own move `old` plays `new`."""
        for key, plays in self.pairs.items():
            if old in targets_of(plays):
                renamed = [new if target == old else target for target in targets_of(plays)]
                self.pairs[key] = renamed if isinstance(plays, list) else renamed[0]

    def derived(self) -> dict[str, Pair]:
        """The own moves `OWN` stands for, by name, each with the donor pair it comes from (a picker
        or the head of a chain). Another pair plays one by naming it: `"7,23" = ["own", "p3_7_0"]`
        turns by its own picker, then plays pair (7, 0)'s move."""
        pairs = {pair_of(key): plays for key, plays in self.pairs.items()}
        return {
            own_name(pair_key): pair_key
            for pair_key, plays in pairs.items()
            if OWN in targets_of(plays)
        }

    def shared(self) -> set[Pair]:
        """The pairs mapped to `OWN` whose move another pair plays, so the script need not enter
        them."""
        names = self.derived()
        return {
            names[target]
            for key in self.pairs
            for target in self.targets(pair_of(key))
            if isinstance(target, str) and target in names and names[target] != pair_of(key)
        }


def pair_of(key: str) -> Pair:
    """The donor pair a `[brain.pairs]` key names."""
    main, _, sub = key.partition(",")
    return int(main), int(sub)


def targets_of(plays: Plays | None) -> list[Target]:
    """The targets of a `[brain.pairs]` value, as written."""
    if plays is None:
        return []
    return list(plays) if isinstance(plays, list) else [plays]


OWN = "own"
"""A `[brain.pairs]` value: the build derives the donor pair's own move from both games' files,
named `own_name(pair)`; an own move of that name in `[moves]` is used instead."""


def own_name(pair: Pair) -> str:
    """The own move `OWN` stands for: `p3_7_13` for donor pair (7, 13)."""
    return f"p3_{pair[0]}_{pair[1]}"


@dataclass
class Manifest:
    """One port. Clips, moves and parts are keyed by name."""

    port: Port
    source: Source
    build: Build = field(default_factory=Build)
    clips: dict[str, Clip] = field(default_factory=dict)
    moves: dict[str, Move] = field(default_factory=dict)
    parts: dict[str, Part] = field(default_factory=dict)
    hurtboxes: list[Hurtbox] = field(default_factory=list, metadata=_toml("hurtbox"))
    hitzones: list[HitzoneState] = field(default_factory=list, metadata=_toml("hitzone"))
    hitboxes: list[Hitbox] = field(default_factory=list, metadata=_toml("hitbox"))
    attacks: list[Attack] = field(default_factory=list, metadata=_toml("attack"))
    effects: list[Effect] = field(default_factory=list, metadata=_toml("effect"))
    behaviour: Behaviour = field(default_factory=Behaviour)
    brain: Brain | None = None
    path: Path | None = field(default=None, compare=False, repr=False, metadata=_toml(""))
    """Where it was loaded from; not part of its identity."""

    def rename_clip(self, old: str, new: str) -> None:
        """Rename a clip in place, and every move that plays it."""
        if old not in self.clips:
            raise ManifestError(f"no clip {old!r}")
        if new in self.clips:
            raise ManifestError(f"clip {new!r} already exists")
        self.clips = {new if name == old else name: clip for name, clip in self.clips.items()}
        for move in self.moves.values():
            if move.clip == old:
                move.clip = new


# reading


T = TypeVar("T", bound="DataclassInstance")


def _key(schema_field: dataclasses.Field[Any]) -> str:
    """The field's TOML key; empty for a field that is not stored."""
    key: str = schema_field.metadata.get("toml", schema_field.name)
    return key


@functools.cache
def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _fail(where: str, want: str, value: object) -> ManifestError:
    return ManifestError(f"{where}: expected {want}, got {value!r}")


def _claim_shorthand(value: object) -> object:
    """`claim = 1` and `main = 1` spell a single main."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = {"main": value}
    if (
        isinstance(value, dict)
        and isinstance(value.get("main"), int)
        and not isinstance(value["main"], bool)
    ):
        value = {**value, "main": [value["main"]]}
    return value


def _value(hint: Any, value: object, where: str) -> Any:
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (typing.Union, types.UnionType):
        opts = [option for option in args if option is not type(None)]
        if len(opts) > 1 and str in opts:
            opts = (
                [str]
                if isinstance(value, str)
                else [option for option in opts if option is not str]
            )
        for option in opts[:-1]:  # the first type that reads it, a tuple before a list
            try:
                return _value(option, value, where)
            except ManifestError:
                pass
        return _value(opts[-1], value, where)
    if hint is Claim:
        value = _claim_shorthand(value)
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _read(hint, value, where)
    if origin is Literal:
        if value not in args:
            raise _fail(where, "one of " + ", ".join(map(repr, args)), value)
        return value
    if origin is list:
        if not isinstance(value, list):
            raise _fail(where, "a list", value)
        return [_value(args[0], item, f"{where}[{index}]") for index, item in enumerate(value)]
    if origin is tuple:
        if not isinstance(value, list) or len(value) != len(args):
            raise _fail(where, f"{len(args)} values", value)
        pairs = enumerate(zip(args, value, strict=True))
        return tuple(_value(option, item, f"{where}[{index}]") for index, (option, item) in pairs)
    if origin is dict:
        if not isinstance(value, dict):
            raise _fail(where, "a table", value)
        return {key: _value(args[1], item, f"{where}.{key}") for key, item in value.items()}
    if hint is float and isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if hint is int and isinstance(value, bool):
        raise _fail(where, "an integer", value)
    if not isinstance(value, hint):
        raise _fail(where, {int: "an integer", float: "a number"}.get(hint, hint.__name__), value)
    return value


def _is_flat(schema_field: dataclasses.Field[Any]) -> bool:
    """Whether the dict field's keys sit flat beside the other fields' (`Block.params`)."""
    return bool(schema_field.metadata.get("flat"))


def _flat(cls: type) -> dataclasses.Field[Any] | None:
    return next(
        (schema_field for schema_field in dataclasses.fields(cls) if _is_flat(schema_field)), None
    )


def _read(cls: type[T], raw: object, where: str) -> T:
    if not isinstance(raw, dict):
        raise _fail(where, "a table", raw)
    flat = _flat(cls)
    known = {
        _key(schema_field): schema_field
        for schema_field in dataclasses.fields(cls)
        if _key(schema_field) and schema_field is not flat
    }
    unknown = sorted(set(raw) - set(known))
    if unknown and flat is None:
        raise ManifestError(f"{where}: unknown key(s) {', '.join(unknown)}")
    kwargs = {}
    if flat is not None:
        kwargs[flat.name] = {key: value for key, value in raw.items() if key not in known}
    hints = _hints(cls)
    for key, schema_field in known.items():
        sub = f"{where}.{key}" if where else key
        if key in raw:
            kwargs[schema_field.name] = _value(hints[schema_field.name], raw[key], sub)
        elif (
            schema_field.default is dataclasses.MISSING
            and schema_field.default_factory is dataclasses.MISSING
        ):
            raise ManifestError(f"{sub}: missing")
    return cls(**kwargs)


def _vec3(vector: list[float] | None, where: str) -> None:
    _need(vector is None or len(vector) == 3, where, "needs x, y, z")


def span_problems(move: Move, frames: int | None = None) -> list[tuple[str, str]]:
    """What is wrong with an own move's `start`, `stop` and attack windows, as (where under the
    move, text); with the clip's `frames`, also what lies past it."""
    if not 0 <= move.start <= MAX_FRAME or not 0 <= move.stop <= MAX_FRAME:
        return [("", f"start and stop are clip frames, 0 to {MAX_FRAME}")]
    out: list[tuple[str, str]] = []
    if move.stop and move.stop <= move.start:
        out.append(("", f"stop {move.stop} is not after start {move.start}"))
    if frames is not None and move.start >= frames:
        out.append(("", f"start {move.start} is past the clip's {frames} frames"))
    if frames is not None and move.stop > frames:
        out.append(("", f"stop {move.stop} is past the clip's {frames} frames"))
    for attack_index, attack in enumerate(move.attacks):
        if attack.frame < move.start:
            out.append(
                (f".attack[{attack_index}]", f"frame {attack.frame} is before start {move.start}")
            )
        elif move.stop and (attack.end or attack.frame) > move.stop:
            out.append(
                (
                    f".attack[{attack_index}]",
                    f"it lasts to {attack.end or attack.frame}, past stop {move.stop}",
                )
            )
    return out


def _own_move(move: Move, where: str) -> None:
    _need(
        move.claim is None and move.hold_max is None, where, "an own move has no claim or hold_max"
    )
    _need(len(move.attacks) <= MOVE_ATTACKS, where, f"the move player holds {MOVE_ATTACKS} attacks")
    for attack_index, attack in enumerate(move.attacks):
        _need(
            attack.id >= 0 and attack.frame >= 0,
            f"{where}.attack[{attack_index}]",
            "id and frame are 0 or more",
        )
        _need(
            attack.end is None or attack.end > attack.frame,
            f"{where}.attack[{attack_index}]",
            "end is after frame",
        )
    _need(move.length is None or move.length >= 1, where, "length is at least 1 AI frame")
    for sub, text in span_problems(move):
        _need(False, where + sub, text)
    _need(
        move.carrier is None or move.carrier[0] in MAIN_STATES,
        where,
        "carrier main is a main state",
    )
    steer = move.steer
    fixed = steer.turn == "fixed"
    _need(fixed == (steer.angle is not None), f"{where}.steer", "angle goes with turn = fixed")
    _need(fixed or steer.frames is None, f"{where}.steer", "frames goes with turn = fixed")
    _need(
        not fixed or (steer.frames is None) != (steer.window is None),
        f"{where}.steer",
        "turn = fixed takes frames or window",
    )
    _need(
        steer.frames is None or 1 <= steer.frames <= 0x7FFF, f"{where}.steer", "frames is 1..32767"
    )
    _need(
        steer.angle is None or abs(steer.angle) < 360, f"{where}.steer", "angle is under one turn"
    )
    _need(steer.rate is None or 1 <= steer.rate <= 0xFFFF, f"{where}.steer", "rate is 1..65535")
    _need(
        steer.turn != "aim" or bool(move.code_turn),
        f"{where}.steer",
        "turn = aim needs a code_turn",
    )
    _need(
        move.code_turn is None or all(-0x8000 <= value < 0x8000 for value in move.code_turn),
        where,
        "code_turn values are signed 16 bits",
    )
    _need(0 <= move.aim_out <= 0xFF, where, "aim_out is 0 to 255 AI frames")
    if steer.window is not None:
        _need(
            steer.turn in ("hunter", "away", "fixed"),
            f"{where}.steer",
            "window goes with turn = hunter, away or fixed",
        )
        _need(0 <= steer.window[0] < steer.window[1], f"{where}.steer", "window is 0 <= from < to")


def _picker(port_manifest: Manifest, move: Move, where: str) -> None:
    """A picker's arcs cover 0 to 255 once and name own moves that are no pickers; it has nothing
    else a move has."""
    assert move.pick is not None
    bare = Move()
    others = (
        schema_field.name
        for schema_field in dataclasses.fields(Move)
        if schema_field.name not in ("pick", "label")
    )
    _need(
        all(getattr(move, field_name) == getattr(bare, field_name) for field_name in others),
        where,
        "a picker has only pick",
    )
    _need(bool(move.pick), f"{where}.pick", "needs an arc")
    expected = 0
    for low, high, name in sorted(move.pick):
        _need(0 <= low <= high < 256, f"{where}.pick", f"arc {low}-{high} is not within 0 to 255")
        _need(low == expected, f"{where}.pick", f"the arcs leave a gap or overlap at {low}")
        expected = high + 1
        target = port_manifest.moves.get(name)
        _need(target is not None and target.played, f"{where}.pick", f"{name!r} is no own move")
    _need(expected == 256, f"{where}.pick", f"the arcs end at {expected - 1}, not 255")


def _brain(brain: Brain) -> None:
    _need(brain.donor > 0 and brain.slot >= 0, "brain", "donor is a monster id and slot 0 or more")
    _need(
        brain.history in (None, *script_vars.BYTE), "brain.history", "is a script variable, 1 to 4"
    )
    for key, plays in brain.pairs.items():
        match = _PAIR.fullmatch(key)
        where = f"brain.pairs.{key}"
        _need(
            match is not None and all(int(group) in BYTE for group in match.groups()),
            where,
            "is main,sub",
        )
        _need(not isinstance(plays, list) or bool(plays), where, "a list needs a target")
        for target in targets_of(plays):
            if isinstance(target, tuple):
                main, sub = target
                _need(
                    main in MAIN_STATES and sub in BYTE,
                    where,
                    "a host pair is a main state and a sub",
                )
    for key, record in brain.attacks.items():
        _need(key.isdecimal(), f"brain.attacks.{key}", "is a donor record id")
        _need(record >= 0, f"brain.attacks.{key}", "a host record id is 0 or more")


def _validate(port_manifest: Manifest) -> None:
    """The rules the types cannot say: bounds and cross-references."""
    slots: dict[int, str] = {}
    sources: dict[int, str] = {}
    for name, clip in port_manifest.clips.items():
        where = f"clips.{name}"
        _need(clip.slot is not None or clip.source is not None, where, "needs a source or a slot")
        if clip.slot is not None:
            _need(
                clip.slot not in slots, where, f"slot {clip.slot} is clips.{slots.get(clip.slot)}"
            )
            slots[clip.slot] = name
        cid = clip.id
        _need(cid >= 0, where, "source is 0 or more")
        if clip.start is not None:
            _need(
                clip.slot is not None and clip.frames is not None,
                where,
                "start needs slot and frames",
            )
            _need(clip.start >= 0, where, "start is 0 or more")
            _need(clip.frames is not None and clip.frames >= 1, where, "frames is at least 1")
        if clip.lift is not None:
            _need(clip.start is not None, where, "lift goes with start: it is a copy of a cut")
            frame_count = None if clip.frames is None else clip.frames + 1
            _need(
                len(clip.lift) == frame_count,
                where,
                "lift has one value per clip frame, 0 to frames",
            )
            _need(
                all(abs(value) < LIFT_RANGE for value in clip.lift),
                where,
                f"lift is within {LIFT_RANGE} units",
            )
            continue  # a copy beside its source: it does not place the source
        held = sources.get(cid)
        cuts = (
            held is not None
            and clip.start is not None
            and port_manifest.clips[held].start is not None
        )
        _need(held is None or cuts, where, f"clip {cid} is placed by clips.{held} too")
        sources[cid] = name
    claimed: dict[tuple[int, int | None], str] = {}
    for name, move in port_manifest.moves.items():
        where = f"moves.{name}"
        _need(
            move.picker or move.clip is not None or move.anim is not None,
            where,
            "needs clip or anim",
        )
        _need(
            move.clip is None or move.clip in port_manifest.clips,
            where,
            f"clip {move.clip!r} is not in clips",
        )
        _need(
            move.after is None or move.after in port_manifest.moves,
            where,
            f"after {move.after!r} is not in moves",
        )
        _need(move.after != name, where, "after names the move itself")
        _need(move.hold_max is None or move.hold_max >= 1, where, "hold_max is at least 1 tick")
        _need(
            (move.main is None) == (move.sub is None), where, "needs both main and sub, or neither"
        )
        if move.picker:
            _need(move.main is None and move.sub is None, where, "a picker is an own move")
        elif move.own:
            _own_move(move, where)
        else:
            plain = Move(move.main, move.sub)
            fields = (
                "attacks",
                "steer",
                "length",
                "start",
                "stop",
                "travel",
                "lunge",
                "code_turn",
                "aim_out",
                "carrier",
                "host_attacks",
            )
            _need(
                all(
                    getattr(move, field_name) == getattr(plain, field_name) for field_name in fields
                ),
                where,
                "attack, steer, length, start, stop, travel, lunge, code_turn, aim_out, carrier "
                "and host_attacks are for an own move",
            )
        if move.claim is not None:
            _need(bool(move.claim.mains), where, "claim needs a main")
            for main in move.claim.mains:
                _need(main in MAIN_STATES, where, f"claim main {main} is not a main state")
                key = (main, move.claim.sub)
                _need(
                    key not in claimed,
                    where,
                    f"claims main {main} as moves.{claimed.get(key)} does",
                )
                claimed[key] = name
    if port_manifest.brain is not None:
        _brain(port_manifest.brain)
        derived = port_manifest.brain.derived()
        for donor, plays in port_manifest.brain.pairs.items():
            for move_target in targets_of(plays):
                if (
                    isinstance(move_target, str)
                    and move_target != OWN
                    and move_target not in derived
                ):
                    target = port_manifest.moves.get(move_target)
                    _need(
                        target is not None and target.own,
                        f"brain.pairs.{donor}",
                        f"{move_target!r} is no own move",
                    )
    for name, part in port_manifest.parts.items():
        _need(part.index in PARTS, f"parts.{name}", f"index {part.index} is not a part")
        _need(part.hitzone_row in (None, *ROWS), f"parts.{name}", "hitzone_row is not a row")
        if part.sever_below is not None:
            _need(part.severable, f"parts.{name}", "sever_below goes with severable")
            _need(
                1 <= part.sever_below <= 100,
                f"parts.{name}",
                "sever_below is an HP percent, 1..100",
            )
    gated = [name for name, part in port_manifest.parts.items() if part.sever_below is not None]
    _need(len(gated) <= 1, "parts", f"{', '.join(gated)} all set sever_below; the gate holds one")
    for index, hurtbox in enumerate(port_manifest.hurtboxes):
        where = f"hurtbox[{index}]"
        _need(hurtbox.part in (None, *PARTS), where, f"part {hurtbox.part} is not a part")
        _need(
            hurtbox.hitzone_row in (None, *ROWS),
            where,
            f"hitzone_row {hurtbox.hitzone_row} is not a row",
        )
        _vec3(hurtbox.offset, where + ".offset")
        _vec3(hurtbox.far, where + ".to")
    for index, zone in enumerate(port_manifest.hitzones):
        where = f"hitzone[{index}]"
        _need(len(zone.rows) == len(ROWS), where, f"needs {len(ROWS)} rows")
        for row_index, row in enumerate(zone.rows):
            _need(
                len(row) == hitzone.GRID_COLS,
                f"{where}.rows[{row_index}]",
                ", ".join(hitzone.COLUMNS),
            )
            _need(
                all(value in BYTE for value in row),
                f"{where}.rows[{row_index}]",
                "a percentage is 0..255",
            )
    for index, hitbox in enumerate(port_manifest.hitboxes):
        _need(hitbox.set >= 0, f"hitbox[{index}]", "set is 0 or more")
        _vec3(hitbox.offset, f"hitbox[{index}].offset")
        _vec3(hitbox.far, f"hitbox[{index}].to")
    ids: set[int] = set()
    for index, attack in enumerate(port_manifest.attacks):
        where = f"attack[{index}]"
        _need(attack.id >= 0, where, "id is 0 or more")
        _need(attack.id not in ids, where, f"record {attack.id} is declared twice")
        ids.add(attack.id)
        for lever in (attack.power, attack.element, attack.volume, attack.kind, attack.active):
            _need(lever in (None, *BYTE), where, f"{lever} is not a byte")
    for index, error in enumerate(port_manifest.effects):
        _need(
            error.move in port_manifest.moves,
            f"effect[{index}]",
            f"move {error.move!r} is not in moves",
        )
    for name, move in port_manifest.moves.items():
        if move.picker:  # after the loop above: a variant may come later
            _picker(port_manifest, move, f"moves.{name}")
    own = sum(move.played for move in port_manifest.moves.values())
    _need(own <= OWN_MOVES, "moves", f"{own} own moves, the framework holds {OWN_MOVES}")
    validate(port_manifest)


def loads(text: str, path: str | Path | None = None) -> Manifest:
    """Parse and validate a manifest; `path` only labels errors and `Manifest.path`."""
    try:
        raw = tomllib.loads(text)
        schema = raw.pop("schema", LEGACY_SCHEMA if "rule" in raw else SCHEMA)
        old = schema == LEGACY_SCHEMA
        _need(old or schema == SCHEMA, "schema", f"{schema!r} is not {LEGACY_SCHEMA} or {SCHEMA}")
        legacy = raw.pop("rule", []) if old else []
        _need(not old or "behaviour" not in raw, "behaviour", f"is for schema {SCHEMA}")
        port_manifest = _read(Manifest, raw, "")
        if old:
            rules = _value(list[Rule], legacy, "rule")
            port_manifest.behaviour = migrate(
                [typing.cast(dict[str, Any], _plain(rule)) for rule in rules]
            )
        _validate(port_manifest)
    except tomllib.TOMLDecodeError as error:
        raise ManifestError(f"{path or '<string>'}: {error}") from error
    except ManifestError as error:
        raise ManifestError(f"{path}: {error}" if path else str(error)) from None
    port_manifest.path = Path(path) if path else None
    return port_manifest


def load(path: str | Path) -> Manifest:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ManifestError(f"{path}: not UTF-8 text") from None
    return loads(text, path)


# writing


def _is_default(schema_field: dataclasses.Field[Any], value: object) -> bool:
    if schema_field.default is not dataclasses.MISSING:
        return bool(value == schema_field.default)
    if schema_field.default_factory is not dataclasses.MISSING:
        return bool(value == schema_field.default_factory())
    return False


def _plain(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out: dict[str, Any] = {}
        for schema_field in dataclasses.fields(value):
            item = getattr(value, schema_field.name)
            if _is_flat(schema_field):
                out |= typing.cast(dict[str, Any], _plain(item))
            elif _key(schema_field) and not _is_default(schema_field, item):
                out[_key(schema_field)] = _plain(item)
        return out
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


def dumps(port_manifest: Manifest) -> str:
    """The manifest as TOML, defaults left out."""
    body = typing.cast(dict[str, Any], _plain(port_manifest))
    return tomli_w.dumps({"schema": SCHEMA, **body})


def check(port_manifest: Manifest) -> None:
    """Raise `ManifestError` unless `port_manifest` would load back as it is."""
    try:
        back = loads(dumps(port_manifest))
    except TypeError as error:
        raise ManifestError(str(error)) from error
    _need(back == port_manifest, "manifest", "does not survive a round trip; check its types")


def save(port_manifest: Manifest, path: str | Path | None = None) -> Path:
    """Write `port_manifest` to `path`, by default where it was loaded from, after `check`."""
    target = Path(path) if path is not None else port_manifest.path
    if target is None:
        raise ManifestError("the manifest has no path to save to")
    check(port_manifest)
    target.write_text(dumps(port_manifest), encoding="utf-8")
    return target


def discover(root: str | Path) -> list[Manifest]:
    """Every `*.toml` in `root`, by file name."""
    return [load(path) for path in sorted(Path(root).glob("*.toml"))]
