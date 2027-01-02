# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's manifest, `ports/<name>.toml`: the donor's files, the host, the build settings and
the port's own clips, moves, behaviour graph, volumes, attacks and effects.

A key left out takes its default, and `dumps` leaves out every value equal to its default. The
files carry no comments: an editor changes the dataclasses and writes the whole file with
`save`, which refuses a manifest that would not load back.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
import tomllib
import typing
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, Generic, Literal, NamedTuple, TypeVar

import tomli_w
from mhfu import addresses, files, hitzone, steering
from mhfu.codec import Codec, key_of, keyed
from mhfu.hitbox import Element, Status
from mhfu.species import species_label
from mhfu_ai_script import combat_edit, situations
from mhfu_ai_script import vars as script_vars

from . import behaviour, donors
from .behaviour import Behaviour, Block, validate

__all__ = [
    "Attack",
    "Blow",
    "AttackWindow",
    "BYTE",
    "Brain",
    "Build",
    "Claim",
    "Clip",
    "DERIVED_TURNS",
    "Deviation",
    "EVENTS",
    "Effect",
    "EffectMesh",
    "Flame",
    "Hitbox",
    "HitzoneState",
    "Impact",
    "Look",
    "ProjectileKind",
    "Hurtbox",
    "MOVE_ATTACKS",
    "Manifest",
    "ManifestError",
    "Measure",
    "Move",
    "NODE_CAPSULE",
    "NODE_SPHERE",
    "OWN",
    "OWN_MOVES",
    "PART_EVENTS",
    "Pair",
    "Part",
    "Plays",
    "Projectile",
    "Splash",
    "ROWS",
    "SEAM_RULES",
    "SHAPES",
    "Shot",
    "Source",
    "Steer",
    "Swing",
    "TRAIL_HOLDS",
    "TURNS",
    "Target",
    "Trail",
    "Turn",
    "UNLIMITED_DIST",
    "check",
    "discover",
    "dumps",
    "launches",
    "load",
    "loads",
    "own_name",
    "own_pair",
    "pair_of",
    "save",
    "span_problems",
]

SCHEMA = 2

Shape = Literal["sphere", "capsule"]
SHAPES: tuple[Shape, ...] = typing.get_args(Shape)
Turn = Literal["clip", "still", "hunter", "away", "fixed", "aim"]
Look = Literal["still", "tumbling"]
"""How an own projectile kind is drawn on its way."""
Hits = Literal["hit", "weak", "wind", "gale", "tremor", "quake"]
Impact = Literal["none", "snow"]
"""What an own projectile kind does where it ends."""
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

MOVE_ATTACKS: int = addresses.MOVE.ATTACKS.count or 0
"""Attacks the move player holds per move."""
OWN_MOVES: int = addresses.EM_MOVES.MOVES.count or 0
"""Own moves the framework holds per port."""
MOST_BLEND = 0x3F
"""AI frames a move can blend in: twice that is the signed byte the executor takes."""
HANDS = 2 * (addresses.EM_OWN.HAND.count or 0)
"""Steps of the angle to the target a move's `hand` tells apart, up to half a turn."""
SPLASHES: int = addresses.OWN_PROJECTILE.SPLASHES.count or 0
SWINGS: int = addresses.OWN_PROJECTILE.SWINGS.count or 0
PATTERNS: int = addresses.OWN_PROJECTILE.PATTERNS.count or 0
TRAIL_HOLDS: int = addresses.PROJECTILE_NODE.TRAIL.count or 0
"""How many places of its trail a projectile remembers."""
WHITE = "FFFFFF"
"""The tint that changes nothing."""
SHARED_MESHES = 153
"""The meshes of the effect model every quest of the game has."""
"""What an own projectile kind holds of each."""
FRAMES = range(0x8000)
"""An own projectile kind's frames: the game counts a projectile's in 15 bits."""
MAX_FRAME = 0xFFFF
"""The clip frame a move's `start` or `stop` can name: the executor stores it in 16 bits."""
LIFT_RANGE = 2048
"""World units a clip's lift stays under: a joint's location is a 16-bit count of sixteenths."""
ROWS = range(hitzone.MAX_ROW + 1)
BYTE = range(0x100)
UNCOUNTED = (None, "stench", "fatigue")
"""The statuses of a blow that one hit gives whole, whatever its amount."""
JOINER, NODE_CAPSULE, NODE_SPHERE = hitzone.MARKER_BONES
"""Volume bones that are coordinate spaces, not joints; see `mhfu.hitbox`."""


NAME_MOST = (addresses.HIT_BLOCK.NAME.count or 0) - 1
"""The longest port name: HIT_BLOCK.NAME holds it, and `mhfu.reserve` takes `hit_` and it."""


@dataclass
class Port:
    """The port and the MHFU monster it rides."""

    name: str
    host_species: int
    """The species whose code runs the port and whose model PAC frames the build. On a Tigrex the
    port has a species number of its own, else it stands in for this one."""
    pac: str
    """File name of the built model PAC."""

    @property
    def host_frame(self) -> int:
        """Extracted file id of the host's model PAC."""
        return files.monster_pac(self.host_species)


@dataclass
class Source:
    """The donor: its game and files."""

    model: int
    """Model, skeleton and textures: an MHP3rd file, or a Frontier monster's `emNNN` number."""
    game: str = donors.DEFAULT
    """One of `donors.GAMES`."""
    geo_override: int | None = field(default=None, metadata=keyed("geo"))
    anim_override: int | None = field(default=None, metadata=keyed("anim"))


@dataclass
class Build:
    """How the port is built."""

    ground_lift: float = 0.0
    """Raises the donor onto MHFU's floor, in engine units; measure it, never guess."""
    animated: int | None = None
    """Overrides the animated joint count derived from the moveset."""
    bone_offset: int | None = None
    """The first bone an animation record drives, for a rig whose bone names do not tell
    (`mhfu_port.records`)."""
    skip_bones: list[int] | None = None
    """And the bones the records step over."""
    drop_joints: list[int] | None = None
    glow: list[int] | None = None
    """A Frontier model's meshes drawn additively."""
    glow_enraged: bool = False
    """Those are drawn only while it is enraged."""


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
    copy: bool = False
    """A cut beside its source, which keeps the entry it has without this clip."""

    @property
    def beside(self) -> bool:
        """Whether the clip leaves its source where it is: a copy, lifted or not."""
        return self.copy or self.lift is not None

    @property
    def cut(self) -> tuple[int, int] | None:
        """`(start, frames)` of the source the entry holds; None: all of it."""
        if self.start is None or self.frames is None:
            return None
        return self.start, self.frames

    @property
    def id(self) -> int:
        """The donor's clip id."""
        if self.source is not None:
            return self.source
        if self.slot is None:
            raise ManifestError("a clip needs a source or a slot")
        return self.slot


@dataclass
class Claim:
    """The host enter-actions a move takes over: any main in `mains`, every sub or only `sub`."""

    mains: list[int] = field(metadata=keyed("main"))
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
class Strike:
    """One strike of a `Projectile.strikes`."""

    frame: int
    """The clip frame it starts at."""
    distance: float
    """How far from the monster's own place."""
    angle: float = 0.0
    """Which way, in degrees to its left: to the world, or with `ProjectileKind.turns` to the
    projectile's yaw."""


@dataclass
class Projectile:
    """A projectile of the game's `kind` that leaves `bone` when the clip reaches `frame`; degrees,
    `pitch` down, `yaw` to the move's heading, without the clip's own turn."""

    frame: int
    bone: int
    kind: int | str = 0
    """The game's, or one of `Manifest.projectile_kinds` by name."""
    variant: int = 0
    pitch: int = 0
    yaw: int = 0
    label: str = ""
    mesh: str | None = None
    """What flies, one of `Manifest.effect_meshes`, the same for every projectile of the kind.
    None: the mesh the kind draws in the game, or the own kind's."""
    swing: float = 0.0
    """How many units out to the left an own kind's goes in the first half of its `swing_frames`,
    and back in the second."""
    strikes: list[Strike] = field(default_factory=list)
    """An own kind's with a `fuse`: where it strikes instead, one after the other as long as the
    clip plays, all as the one projectile."""


@dataclass
class Splash:
    """A mesh that grows and fades where an own projectile kind ends."""

    mesh: str
    """One of `Manifest.effect_meshes`."""
    frames: int = 10
    start: float = 0.0
    end: float = 1.0
    """Its size, times the mesh's own, at first and at last."""


@dataclass
class Trail:
    """What an own projectile kind leaves behind as it flies: one mesh, time after time."""

    mesh: str | int = 0
    """One of `Manifest.effect_meshes`, or a number of the game's own effect model, file 6093."""
    every: int = 5
    """Frames from one to the next."""
    life: int = 10
    """How long each shows; it fades over the second half. 0: no trail."""
    start: float = 1.0
    end: float = 1.0
    """Its size, times the mesh's own, at first and at last."""
    tint: str = "FFFFFF"
    """The colour its texture is multiplied by, RRGGBB."""
    opacity: float = 1.0
    glow: bool = False
    """Drawn additively, as fire: black adds nothing."""
    rides: bool = False
    """It stays on the projectile, not where it was left."""
    faces: bool = True
    """The camera; else it points the way the projectile was sent."""


@dataclass
class Blow:
    """What a hit does to a hunter beside its damage."""

    element: Element | None = None
    """Whose resistance takes from the damage."""
    status: Status | None = None
    amount: int = 0
    """How much of `status` a hit adds; stench and fatigue come at once."""
    stun: int = 10
    """What it adds to the hunter's count, which stuns from 50."""
    guard: int = 50
    """Its weight on a guard: from 15 a medium recoil, from 40 a heavy one."""
    angle: int | None = None
    """Where it pushes the hunter, in degrees to the left of the monster's facing; None: away from
    the hit."""
    pierces: bool = False
    """Only Guard Inc. holds it."""


@dataclass
class ProjectileKind:
    """A kind of the port's own beside the game's, which stay as they are (`projectiles`)."""

    speed: float
    """Units a frame along the pitch it leaves at."""
    gravity: float = 0.0
    """What each frame adds to its speed upward."""
    radius: float = 100.0
    power: int = 30
    hits: Hits = "hit"
    """`weak` staggers, `hit` throws the hunter over; the others hold it in place and take no
    `power`: `wind` or the longer `gale`, `tremor` or the longer `quake`."""
    lasts: int = 99
    """How many frames it can hit."""
    offset: list[float] | None = None
    """Where it starts, on the axes of the bone it leaves."""
    mesh: str | None = None
    """What flies, one of `Manifest.effect_meshes`; None: what the look draws in the game."""
    look: Look = "still"
    impact: Impact = "none"
    label: str = ""
    splashes: list[Splash] = field(default_factory=list, metadata=keyed("splash"))
    """Shown beside the impact."""
    life: int = 0
    """The frames after which it is gone, faded out; 0: it flies until it hits."""
    height: float = 0.0
    """Where it starts over the monster's own place, times its size, in place of the bone's."""
    hover: float = 0.0
    """How high over the floor it stays; 0: it lands."""
    swing_frames: int = 0
    """How long a `Projectile.swing` takes; then it goes straight on."""
    fuse: int = 0
    """A strike: how long it stands on the floor, its mesh the warning, until the splashes show;
    0: it flies. Only one without `power` goes without a mesh."""
    waits: int = 0
    """How long after that a strike hits, for `lasts` frames."""
    turns: bool = False
    """The angles of its `Projectile.strikes` go with the yaw it is launched at."""
    trail: Trail | None = None
    blow: Blow = field(default_factory=Blow)


@dataclass
class Shot:
    """What a donor's projectile is in the port, as in `Projectile`."""

    kind: int | None = None
    """The game's; None: an own kind that flies and hits as the donor's does."""
    variant: int = 0
    bone: int | None = None
    """The port's bone it leaves; None: the donor's own."""
    pitch: int = 0
    yaw: int = 0
    """Added to the donor's own."""
    mesh: str | None = None
    label: str = ""
    look: Look = "still"
    impact: Impact = "none"
    splashes: list[Splash] = field(default_factory=list, metadata=keyed("splash"))
    """As in `ProjectileKind`, for an own kind."""
    trail: Trail | None = None
    """As there; None: what the donor's effect leaves behind."""


@dataclass
class Flame:
    """The fire at a breather's mouth, `bone`, on clip frame `frame`: `kind` 1 a flame that hangs
    there, 2 the flash of a shot."""

    frame: int
    bone: int
    kind: int = 2
    label: str = ""


@dataclass
class Swing:
    """One turn an own move makes."""

    turn: Turn = "clip"
    """`clip` follows the clip's turn, `hunter` and `away` turn toward or away from the target
    (what the monster aims at: its AI target, the player without one) at `rate`, `fixed` turns
    `angle` degrees over `frames` AI frames or across `window` by cursor, `still` not at all.
    `aim` turns the angle to the target (the AI target's, as for `hunter`) as its clip
    starts: across `window`, or without one along the move's `code_turn` scaled to it."""
    rate: int | None = None
    """YAW units an AI frame at clip speed 1 for `hunter` and `away`, times the speed / 2 in play;
    None: the host charge's."""
    angle: float | None = None
    """For an `aim` across a window the most it turns, the short way (None: any angle); over 180
    it always turns to the side of its sign."""
    frames: int | None = None
    window: tuple[int, int] | None = None
    """Clip frames `[from, to)` `hunter` and `away` turn in, `fixed` and `aim` turn across; None:
    the whole move."""
    hold: steering.Hold = "turns"
    """What `hunter` and `away` do while the clip stands at its start blending in: as the window
    says, `stands` no turn, `only` turn then and at no other time."""

    @property
    def path(self) -> str:
        """How an `aim` gets to the target, in words."""
        if self.window is None:
            return "along its code turn"
        most = 180.0 if self.angle is None else self.angle
        way = f"at most {abs(most):g} degrees"
        if abs(most) > 180:
            way = f"always to the {'left' if most > 0 else 'right'}"
        return f"in frames {self.window[0]}-{self.window[1]}, {way}"


@dataclass
class Steer(Swing):
    """How an own move turns, and whether a wall ends it."""

    walls: bool = True
    dir: float = 0.0
    """Degrees of the travel against the facing, which walls count as ahead (180: backwards)."""
    extras: list[Swing] = field(default_factory=list, metadata=keyed("extra"))
    """More turns, made after this one in each AI frame."""
    settles: int = 0
    """While the clip stands at its start blending in, the move turns out the angle the move
    before it left, as that one's `hand` says, if its n is at least this; `travel` and `code_turn`
    begin after it. 0: it does not; 16, more than any n: they do, and the angle stays."""
    slides: list[tuple[int, float, float]] | None = None
    """With `settles`: (the least size of that angle in YAW units, x, z), by the angle: what each AI
    frame of it moves the monster by at clip speed 1 and size 1, along the world's axes."""

    @property
    def swings(self) -> list[Swing]:
        """Every turn it makes, its own first."""
        return [self, *self.extras]


Way = TypeVar("Way")


class Ways(NamedTuple, Generic[Way]):
    """What a pick by the target's side, and by whether it is ahead, picks from."""

    left: Way
    right: Way
    ahead: Way | None = None
    within: int = 0
    """How far to either side `ahead` goes, in 1/256 of a turn."""

    @property
    def names(self) -> tuple[Way, ...]:
        return tuple(dict.fromkeys(way for way in self[:3] if way is not None))


def ways_of(pick: Iterable[tuple[int, int, Way]]) -> Ways[Way] | None:
    """The ways a pick of buckets (first, last, what) goes; None for one by any other arcs."""
    arcs = list(pick)
    at = [
        next((way for low, high, way in arcs if low <= bucket <= high), None)
        for bucket in range(256)
    ]
    if any(way is None for way in at):
        return None
    ahead = at[0]
    within = next((off for off in range(128) if {at[off], at[255 - off]} != {ahead}), 0)
    left, right = at[127], at[128]
    by_side = [left] * (128 - within) + [right] * (128 - within)
    if at[within : 256 - within] != by_side or {*at[:within], *at[256 - within :]} - {ahead}:
        return None
    assert left is not None and right is not None
    return Ways(left, right, ahead, within) if within else Ways(left, right)


class Band(NamedTuple, Generic[Way]):
    """What a pick comes to from `off` on, in 1/256 of a turn from straight ahead to either side."""

    off: int
    left: Way
    right: Way


def bands_of(pick: Iterable[tuple[int, int, Way]]) -> list[Band[Way]]:
    """A pick of every bucket (first, last, what) by how far to the side, the nearest first."""
    at = [
        way for low, high, way in sorted(pick, key=lambda arc: arc[0]) for _ in range(low, high + 1)
    ]
    bands: list[Band[Way]] = []
    for off in range(128):
        band = Band(off, at[off], at[-off])
        if not bands or bands[-1][1:] != band[1:]:
            bands.append(band)
    return bands


def sided(left: str, right: str) -> str:
    """The name of the pick of `left` with the target to the left, else `right`."""
    return f"{left}_or_{right}"


@dataclass
class Move:
    """A host behaviour pair `(main, sub)` and the clip painted while it runs, or, without a
    pair, an own move the framework's move player plays.

    On a pair, the pair owns the hitbox, damage and effects; `clip` (a name in `clips`) or
    `anim` (a raw a1) only the animation; `claim` substitutes it for the host brain's own picks.

    An own move plays its clip on every body part, riding `carrier` (None: the host's hub),
    spawns `attacks`, `projectiles` and `flames` at its clip frames and turns as `steer` says; the
    host's attacks for the clip's entry are muted unless `host_attacks`. It plays from clip frame
    `start` to `stop` (or the clip's end), both clip frames, so they hold at any blend and cursor
    rate.
    """

    main: int | None = None
    sub: int | None = None
    clip: str | None = None
    anim: int | None = None
    latch: int = 1
    """Executor dispatches per entry of the pair that show the clip."""
    allow_unentered: bool = False
    """Bind the pair even though the census never saw the engine enter it."""
    after: str | None = None
    """The move that follows an own move in place when it ends; may be a picker of the two halves,
    left (0 to 127) and right. A picker's follows each of its variants."""
    claim: Claim | None = None
    attacks: list[AttackWindow] = field(default_factory=list, metadata=keyed("attack"))
    steer: Steer = field(default_factory=Steer)
    length: int | None = None
    """AI frames from the clip's dispatch, the blend's among them; None: until the clip ends."""
    start: int = 0
    """Clip frame the clip starts at; 0: its first. An attack before it never spawns."""
    stop: int = 0
    """Clip frame the move ends at, when the cursor reaches it; 0: where `length` or the clip's
    end says."""
    travel: list[tuple[float, float]] | None = None
    """An own move's travel by code: cumulative `(x, z)` every 2 frames of the move's clock (the
    clip frames since `start`, and 2 for each AI frame the clip stands there blending in), in the
    frame `along` says (x its +x, its left; z forward).
    Each AI frame it moves by the curve's change, scaled by its size; walls and the floor apply as
    to root motion."""
    lunge: steering.Lunge | None = None
    code_turn: list[int] | None = None
    """An own move's code turn, the donor's entity-yaw curve: cumulative YAW units (a signed 16
    bits each) every 2 frames of the move's clock, as `travel`. Each AI frame the entity's own yaw
    moves by the curve's change, the clip's facing riding on top; `steer.turn = "aim"` without a
    window scales it to the angle to the target."""
    pick: list[tuple[int, int, str]] | None = None
    """A picker: no clip, no slot and no play of its own, at most an `after`. Where the target
    stands to the left of the move's facing, `(lo, hi, name)` in 256ths of a turn (0 to 127 the
    left half, as `if_target_in_arc`), the AI script enters the own move `name`, a variant. The
    arcs cover 0 to 255 once; a variant is an own move that is no picker."""
    carrier: tuple[int, int] | None = None
    host_attacks: bool = False
    label: str = ""
    blend: int | None = None
    """AI frames the clip stands at `start` blending in, negative where no clip moves the monster
    then; 0: a cut, None: as the host's own play of the entry, or as the `hand` of the move before
    it says."""
    speeds: list[tuple[int, int]] | None = None
    """The clip's speed: from a clip frame on, percent of what the engine gives it."""
    along: steering.Along = "start"
    """The frame `travel` is in: the monster's own as its clip starts, its own as it turns
    (`facing`; `faced`: as it stood before an AI frame's turns, which come after the travel), or
    with z along the bearing to the target then (`target`); `target_z` keeps only the world z of
    that and of the `lunge`."""
    hand: str | None = None
    """How long the move that follows this one blends in, by the angle to the target when this one
    ends: a hex digit n for each of `HANDS` equal steps of its size up to half a turn. n is a blend
    of 2n clip frames, and a follower that `settles` turns 1/n of the angle in each AI frame."""
    lead: tuple[float, float] | None = None
    """What an own move's clip moves the monster by in the 2 clip frames before `start`, `(x, z)` as
    `travel`: while the clip blends in the monster moves by that, by the pose's weight, as MHP3rd's
    do; with a `blend` below 0 whole in its last AI frame. None: MHFU's root motion."""
    near: steering.Near | None = None
    """An own move that ends early with the target near."""
    stands: int | None = None
    """How an own move, and what follows it, leaves the monster standing: the place of the answer in
    `Posture.answers`. None: as it stood."""
    projectiles: list[Projectile] = field(default_factory=list, metadata=keyed("projectile"))
    flames: list[Flame] = field(default_factory=list, metadata=keyed("flame"))

    @property
    def ways(self) -> Ways[str] | None:
        """How a picker goes by the side, and by what is ahead; None for any other move."""
        return None if self.pick is None else ways_of(self.pick)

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
    far: list[float] | None = field(default=None, metadata=keyed("to"))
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
    source: list[int] = field(default_factory=list)
    """The donor's parts it stands for (`brain.hurt`)."""


@dataclass
class HitzoneState:
    """One damage grid: rows of `hitzone.COLUMNS` percentages. The grid is species data the
    port inherits from its host."""

    name: str = field(metadata=keyed("state"))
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
    far: list[float] | None = field(default=None, metadata=keyed("to"))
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
_TINT = re.compile("[0-9A-Fa-f]{6}")
_OWN_NAME = re.compile(r"p3_(\d+)_(\d+)(?:_|$)")


@dataclass
class Posture:
    """How the donor stands, which its script asks with `switch_query`: a port has no such state, so
    the splice notes `Move.stands` before each own move."""

    query: int
    """The `switch_query` arg that asks."""
    answers: list[int]
    """What it answers for each way to stand; the first is how a new monster does."""
    instead: dict[str, list[str]] = field(default_factory=dict)
    """The own moves that play another way out of another stance: what plays for each of the
    `answers` after the first."""


@dataclass
class Leaving:
    """How the donor leaves an area on foot, on a host that flies out of one."""

    entry: str
    """The donor routine that goes to the next stop of a way out."""
    low_hp: int
    """The HP percent its `if_hp_low` asks for."""
    pairs: list[Pair]
    """The donor pairs that routine enters; a donor that flies out itself has none."""
    turns: list[str] = field(default_factory=list)
    """The picks between two moves by the side of the stop (`sided`), which a combo without a first
    move makes."""


@dataclass
class Brain:
    """The donor's AI script spliced into the host's, translated from both games' files at each
    build (`mhfu_port.brain.splice`): the host keeps its own routines but `splice`, whose body
    becomes the donor's `entry` and what it calls."""

    donor: int
    """The MHP3rd monster id, or the Frontier `emNNN` number, whose script it is."""
    splice: str = ""
    """The host routine whose body is replaced, on every map type that has its own; empty: its
    routine for combat (`brain.defaults`)."""
    entry: str = ""
    """The donor routine pasted there; empty: the one its script calls in combat."""
    slot: int = 0
    """The donor's overlay slot (m0, m1, ...)."""
    history: int | None = None
    """The script variable that keeps the last call, for `switch_prev_call`. None: the host's
    first free variable (`mhfu_ai_script.vars`)."""
    pairs: dict[str, Plays] = field(default_factory=dict)
    """What each donor pair, keyed `"main,sub"`, plays: a host pair, the name of an own move in
    `[moves]`, or `OWN`, or the name `OWN` gives another pair (`derived`); or a list of those, each
    entered in turn (`["own", "p3_7_0"]`: the pair's own move, here a picker of turns by the
    target's bearing, then the move). A pair `entry` reaches that is not here plays `OWN`
    (`brain.defaults`). The splice enters an own move as `enter OWN_MOVE_MAIN k 0`,
    `k` its `moves.slots` slot; a picker as `if_target_in_arc` over its variants, with an own move
    after it in the list as one combo per variant (`moves.combos`); a host pair as `enter main sub
    0`."""
    when: dict[str, bool] = field(default_factory=dict)
    """The arm a donor test with no host counterpart takes, by its MHP3rd opcode name."""
    attacks: dict[str, int] = field(default_factory=dict)
    """The host attack record an own move derived from the donor plays for a donor record, keyed
    by the donor's record id; it overrides the match by volumes. The port may define the host
    record with `[[attack]]` and `[[hitbox]]`; one that hurts and has no entry here is a record of
    the port's own (`brain.records`)."""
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
    posture: Posture | None = None
    """How the donor stands, where its script asks: the build fills it in (`brain.own`)."""
    flinch: bool = False
    """The donor flinches with a clip of its own in place of the host's (4,x)."""
    queries: dict[str, int] = field(default_factory=dict)
    """The answer taken for a `switch_query`, by its arg; for one that is not here, the donor's own
    in a plain fight (`brain.defaults`)."""
    projectiles: dict[str, Shot] = field(default_factory=dict)
    """What an own move derived from the donor fires for an object the donor launches, keyed
    `"class,kind"` by the donor's bytes for it (`p3hits.Launch`); one that is not here is left out,
    and the build says so."""

    combo: dict[str, list[str]] = field(default_factory=dict)
    """Combos for `cells`, by name. A step is a host pair `"main,sub"`, an own move's name or a
    plain line of script."""
    cells: dict[str, dict[str, int | str]] = field(default_factory=dict)
    """What is set in the combat tables (`mhfu_ai_script.combat_edit`), by the donor's addresses of
    a column's choice and of its branches (`brain.cells`)."""
    table: dict[str, dict[str, str]] = field(default_factory=dict)
    """Combat tables of their own for a situation (`mhfu_ai_script.situations`), by name; `cells`
    call what is in one `NAME/` and the donor's address."""
    leaving: Leaving | None = None
    """How the donor leaves an area, where the port does not go as the host does: the build fills it
    in (`brain.defaults`)."""

    def variants(self, name: str) -> list[str]:
        """The own move `name` and what plays instead of it as the donor stands otherwise."""
        return [name, *(self.posture.instead.get(name, []) if self.posture else [])]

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


def own_pair(name: str) -> Pair | None:
    """The donor pair `own_name` names, or whose arm or later step the own move is: (7, 13) for
    `p3_7_13_2` too. None for a move the manifest names itself."""
    match = _OWN_NAME.match(name)
    return None if match is None else (int(match[1]), int(match[2]))


Measure = Literal[
    "missing_clip",
    "extra_clip",
    "pose",
    "path",
    "height",
    "turn",
    "time",
    "missing_hit",
    "extra_hit",
    "hit_time",
    "hit_reach",
    "missing_launch",
    "extra_launch",
    "launch_time",
    "launch_path",
    "launch_reach",
]
"""What `mhfu_port.bench` compares a pair by; bench.toml says what each is and its limits."""


@dataclass
class Deviation:
    """A donor pair the port plays wrong by the bench's limits, and stays that way."""

    pair: Pair
    measures: list[Measure]
    """What is wrong about it; the bench still fails on any other measure."""
    reason: str


@dataclass
class EffectMesh:
    """Mesh `source` of the donor's effect model in the port's, `size` times as big: in place of
    the host's mesh `slot`, None behind them."""

    source: int
    slot: int | None = None
    size: float = 1.0
    glow: bool = False
    """Drawn additively, as fire: black adds nothing."""
    label: str = ""
    tint: str | None = None
    """The colour its texture is multiplied by, RRGGBB; None: the donor's where
    `[brain.projectiles]` has it fly, else white."""
    shift: list[float] = field(default_factory=lambda: [0.0, 0.0])
    """What is added to its texture coordinates: a donor's effect moves them as it plays."""


@dataclass
class Manifest:
    """One port. Clips, moves and parts are keyed by name."""

    port: Port
    source: Source
    build: Build = field(default_factory=Build)
    clips: dict[str, Clip] = field(default_factory=dict)
    moves: dict[str, Move] = field(default_factory=dict)
    parts: dict[str, Part] = field(default_factory=dict)
    hurtboxes: list[Hurtbox] = field(default_factory=list, metadata=keyed("hurtbox"))
    hitzones: list[HitzoneState] = field(default_factory=list, metadata=keyed("hitzone"))
    hitboxes: list[Hitbox] = field(default_factory=list, metadata=keyed("hitbox"))
    attacks: list[Attack] = field(default_factory=list, metadata=keyed("attack"))
    effects: list[Effect] = field(default_factory=list, metadata=keyed("effect"))
    behaviour: Behaviour = field(default_factory=Behaviour)
    brain: Brain | None = None
    path: Path | None = field(default=None, compare=False, repr=False, metadata={"stored": False})
    """Where it was loaded from; not part of its identity."""
    deviations: list[Deviation] = field(default_factory=list, metadata=keyed("deviation"))
    effect_meshes: dict[str, EffectMesh] = field(default_factory=dict)
    projectile_kinds: dict[str, ProjectileKind] = field(default_factory=dict)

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


_PARAMS = "params"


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


def _flatten(value: object) -> object:
    """A block's params sit flat beside its own keys: gather them under `params`."""
    if not isinstance(value, dict):
        return value
    own = {key_of(item) for item in dataclasses.fields(Block) if item.name != _PARAMS}
    return {
        **{key: item for key, item in value.items() if key in own},
        _PARAMS: {key: item for key, item in value.items() if key not in own},
    }


def _unflatten(table: dict[str, Any]) -> dict[str, Any]:
    """A block's `params` back beside its own keys, where `params` stood."""
    flat: dict[str, Any] = {}
    for key, item in table.items():
        if key == _PARAMS:
            flat |= item
        else:
            flat[key] = item
    return flat


_CODEC = Codec(read={Claim: _claim_shorthand, Block: _flatten}, write={Block: _unflatten})


def _vec3(vector: list[float] | None, where: str) -> None:
    _need(vector is None or len(vector) == 3, where, "needs x, y, z")


def launches(move: Move) -> list[tuple[str, int, Projectile | Flame]]:
    """An own move's projectiles and flames, each with its manifest key and index."""
    return [
        *(("projectile", index, launch) for index, launch in enumerate(move.projectiles)),
        *(("flame", index, launch) for index, launch in enumerate(move.flames)),
    ]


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
    if frames is not None and move.stop > frames + (most := addresses.MOVE_HOLDS):
        out.append(("", f"stop {move.stop} is over {most} past the clip's {frames} frames"))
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
    out += [
        (f".{key}[{index}]", f"frame {launch.frame} is outside start to stop")
        for key, index, launch in launches(move)
        if launch.frame < move.start or (move.stop and launch.frame > move.stop)
    ]
    if (near := move.near) is not None:
        ends, holds = move.stop or frames or MAX_FRAME, steering.NEAR_FRAMES
        if near.covers:
            if len(near.frames) > 1 or abs(near.distance) >= 0x8000:
                text = "one that covers a distance has one frame at most, and under 32768"
                out.append((".near", text))
        elif not 1 <= len(near.frames) <= holds:
            out.append((".near", f"{len(near.frames)} frames, a move holds 1 to {holds}"))
        if not all(move.start < frame <= ends for frame in near.frames):
            out.append((".near", f"frames {near.frames} are not all in ({move.start}, {ends}]"))
        if not (near.covers or 0 < near.distance <= MAX_FRAME and 0 <= near.lets_pass <= 0xF):
            out.append((".near", f"distance is 1 to {MAX_FRAME}, lets_pass 0 to 15"))
    return out


def swings(port_manifest: Manifest, kind: str) -> list[float]:
    """Every swing the moves' projectiles of an own kind have, but for none."""
    fired = [shot for move in port_manifest.moves.values() for shot in move.projectiles]
    return sorted({shot.swing for shot in fired if shot.kind == kind and shot.swing})


def patterns(port_manifest: Manifest, kind: str) -> list[list[Strike]]:
    """Every `Projectile.strikes` of an own kind, an equal one once."""
    out: list[list[Strike]] = []
    for move in port_manifest.moves.values():
        for shot in move.projectiles:
            if shot.kind == kind and shot.strikes and shot.strikes not in out:
                out.append(shot.strikes)
    return out


def _projectile(projectile: Projectile | Shot, where: str) -> None:
    if isinstance(projectile.kind, int):
        _need(0 <= projectile.kind <= 0xFF, where, "kind is 0..255")
    else:
        _need(projectile.variant == 0, where, "variant is one of the game's kinds'")
    _need(0 <= projectile.variant < addresses.MOVE_FLAME, where, "variant is 0..254")
    _need(abs(projectile.pitch) <= 90, where, "pitch is -90..90 degrees")
    strikes = projectile.strikes if isinstance(projectile, Projectile) else []
    _need(
        [strike.frame for strike in strikes] == sorted(strike.frame for strike in strikes)
        and all(0 <= strike.frame < MAX_FRAME for strike in strikes),
        where,
        "its strikes' frames rise",
    )
    _need(all(0 <= strike.distance <= 0xFFFF for strike in strikes), where, "distance is 0 or more")
    _need(abs(projectile.yaw) < 180, where, "yaw is -179..179 degrees")


def _own_move(move: Move, where: str) -> None:
    _need(move.claim is None, where, "an own move has no claim")
    _need(
        len(move.attacks) + len(launches(move)) <= MOVE_ATTACKS,
        where,
        f"the move player holds {MOVE_ATTACKS} attacks, projectiles and flames together",
    )
    for key, index, launch in launches(move):
        at = f"{where}.{key}[{index}]"
        _need(launch.frame >= 0 and 0 < launch.bone <= 0xFF, at, "frame 0 on, bone 1..255")
        if isinstance(launch, Flame):
            _need(launch.kind in (1, 2), at, "kind is 1 or 2")
            continue
        _projectile(launch, at)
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
    _need(0 <= move.steer.settles <= 0x10, f"{where}.steer", "settles is 0 to 16")
    slides = move.steer.slides or []
    _need(not slides or move.steer.settles > 0, f"{where}.steer", "slides go with settles")
    _need(
        all(0 < slide[0] <= 0x8000 for slide in slides)
        and all(one[0] < two[0] for one, two in pairwise(slides)),
        f"{where}.steer",
        "slides are (angle of 1 to 32768 YAW units, x, z) by angle",
    )
    for index, swing in enumerate(move.steer.swings):
        _swing(swing, move, f"{where}.steer" + (f".extra[{index - 1}]" if index else ""))
        _need(
            not index or swing.turn in MAKES,
            f"{where}.steer.extra[{index - 1}]",
            "turn is hunter, away, fixed or aim",
        )
    _need(
        move.code_turn is None or all(-0x8000 <= value < 0x8000 for value in move.code_turn),
        where,
        "code_turn values are signed 16 bits",
    )
    _need(
        move.blend is None or abs(move.blend) <= MOST_BLEND,
        where,
        f"blend is -{MOST_BLEND} to {MOST_BLEND} AI frames",
    )
    _need(move.lead is None or bool(move.blend), where, "lead goes with a blend")
    speeds = move.speeds or []
    _need(
        all(0 <= frame <= MAX_FRAME and 1 <= percent <= 0xFFFF for frame, percent in speeds)
        and all(one[0] < two[0] for one, two in pairwise(speeds)),
        where,
        "speeds are (clip frame, percent above 0) by frame",
    )
    _need(
        move.hand is None or re.fullmatch(f"[0-9a-f]{{{HANDS}}}", move.hand) is not None,
        where,
        f"hand is {HANDS} hex digits",
    )


MAKES: tuple[Turn, ...] = ("hunter", "away", "fixed", "aim")
"""The turns beside the clip's own."""


def _swing(swing: Swing, move: Move, where: str) -> None:
    fixed = swing.turn == "fixed"
    aims = swing.turn == "aim" and swing.window is not None
    _need(
        swing.angle is not None if fixed else aims or swing.angle is None,
        where,
        "angle goes with turn = fixed, or aim across a window",
    )
    _need(fixed or swing.frames is None, where, "frames goes with turn = fixed")
    _need(
        not fixed or (swing.frames is None) != (swing.window is None),
        where,
        "turn = fixed takes frames or window",
    )
    _need(swing.frames is None or 1 <= swing.frames <= 0x7FFF, where, "frames is 1..32767")
    _need(
        swing.angle is None or abs(swing.angle) < 360 or (aims and abs(swing.angle) == 360),
        where,
        "angle is under one turn",
    )
    _need(swing.rate is None or 1 <= swing.rate <= 0xFFFF, where, "rate is 1..65535")
    _need(
        swing.turn != "aim" or aims or bool(move.code_turn),
        where,
        "turn = aim needs a code_turn or a window",
    )
    _need(
        swing.hold == "turns" or swing.turn in ("hunter", "away"),
        where,
        "hold goes with turn = hunter or away",
    )
    if swing.window is not None:
        _need(swing.turn in MAKES, where, "window goes with turn = hunter, away, fixed or aim")
        _need(0 <= swing.window[0] < swing.window[1], where, "window is 0 <= from < to")


def _picker(port_manifest: Manifest, move: Move, where: str) -> None:
    """A picker's arcs cover 0 to 255 once and name own moves that are no pickers; it has nothing
    else a move has."""
    assert move.pick is not None
    bare = Move()
    others = (
        schema_field.name
        for schema_field in dataclasses.fields(Move)
        if schema_field.name not in ("pick", "label", "after")
    )
    _need(
        all(getattr(move, field_name) == getattr(bare, field_name) for field_name in others),
        where,
        "a picker has only pick and after",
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
    if brain.posture is not None:
        answers = brain.posture.answers
        _need(
            len(answers) > 1 and len(set(answers)) == len(answers),
            "brain.posture",
            "needs two answers or more, each once",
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
    try:
        combat_edit.combo_lines(brain.combo)
        combat_edit.columns(brain.cells)
        situations.read(brain.table)
    except ValueError as error:
        raise ManifestError(f"brain.{error}") from None
    for key, record in brain.attacks.items():
        _need(key.isdecimal(), f"brain.attacks.{key}", "is a donor record id")
        _need(record >= 0, f"brain.attacks.{key}", "a host record id is 0 or more")
    for key, shot in brain.projectiles.items():
        where = f"brain.projectiles.{key}"
        _need(_PAIR.fullmatch(key) is not None, where, "is class,kind")
        _projectile(shot, where)
        _need(
            shot.kind is None
            or (shot.look, shot.impact, shot.splashes, shot.trail) == ("still", "none", [], None),
            where,
            "look, impact, splash and trail are an own kind's: leave out kind",
        )
        _need(shot.bone is None or 0 < shot.bone <= 0xFF, where, "bone is 1..255")


def _deviations(port_manifest: Manifest) -> None:
    seen: set[Pair] = set()
    for index, deviation in enumerate(port_manifest.deviations):
        where = f"deviation[{index}]"
        _need(deviation.pair not in seen, where, f"{deviation.pair} has one already")
        _need(bool(deviation.measures), where, "needs a measure")
        _need(bool(deviation.reason.strip()), where, "needs a reason")
        seen.add(deviation.pair)


def _blow(blow: Blow, where: str) -> None:
    counts = (blow.amount, blow.stun, blow.guard)
    _need(all(count in BYTE for count in counts), where, "amount, stun and guard are 0..255")
    _need(blow.amount < 0x80 or blow.status != "deadly_poison", where, "amount is 0..127 of it")
    _need(blow.amount > 0 or blow.status in UNCOUNTED, where, "the status needs an amount")
    _need(blow.angle is None or -0x80 <= blow.angle < 0x80, where, "angle is -128..127 degrees")


def _projectile_kind(kind: ProjectileKind, where: str) -> None:
    _need(kind.speed > 0 or kind.fuse > 0, where, "speed is over 0")
    _need(0 <= kind.fuse <= 0xFF and kind.waits in FRAMES, where, "fuse is 0..255, waits 0 on")
    _need(kind.fuse > 0 or not kind.waits, where, "waits needs a fuse")
    if kind.fuse:
        _need(kind.mesh is not None or not kind.power, where, "a strike needs a mesh, its warning")
        flies = kind.offset or kind.life or kind.height or kind.hover or kind.swing_frames
        _need(not flies, where, "offset, life, height, hover and swing_frames are not a strike's")
    _need(kind.radius > 0, where, "radius is over 0")
    _need(0 <= kind.power <= 0xFF, where, "power is 0..255")
    _need(kind.hits in ("hit", "weak") or not kind.power, where, f"{kind.hits} has no power")
    _need(0 < kind.lasts <= 0xFF, where, "lasts is 1..255 frames")
    _need(kind.offset is None or len(kind.offset) == 3, where, "offset is x, y, z")
    _need(
        kind.life in FRAMES and kind.swing_frames in FRAMES, where, "life and swing_frames are 0 on"
    )
    _need(kind.height >= 0 and kind.hover >= 0, where, "height and hover are 0 or more")
    _blow(kind.blow, f"{where}.blow")


def _splashes(splashes: list[Splash], port_manifest: Manifest, where: str) -> None:
    _need(len(splashes) <= SPLASHES, where, f"the framework shows {SPLASHES} splashes")
    for index, splash in enumerate(splashes):
        at = f"{where}.splash[{index}]"
        _need(splash.mesh in port_manifest.effect_meshes, at, f"no effect_meshes.{splash.mesh}")
        _need(0 < splash.frames <= 0xFF, at, "frames is 1..255")
        _need(0 <= min(splash.start, splash.end), at, "start and end are 0 or more")


def _trail(trail: Trail | None, port_manifest: Manifest, where: str) -> None:
    if trail is None or not trail.life:
        return
    at, known = f"{where}.trail", port_manifest.effect_meshes
    if isinstance(trail.mesh, str):
        _need(trail.mesh in known, at, f"no effect_meshes.{trail.mesh}")
    else:
        _need(0 <= trail.mesh < SHARED_MESHES, at, f"mesh is 0..{SHARED_MESHES - 1} of the game's")
    _need(0 < trail.every <= 0xFF and 0 < trail.life <= 0xFF, at, "every and life are 1..255")
    most = TRAIL_HOLDS * trail.every
    _need(trail.life <= most, at, f"life is {most} at most, {TRAIL_HOLDS} at a time")
    _need(0 <= min(trail.start, trail.end), at, "start and end are 0 or more")
    _need(max(trail.start, trail.end) < 0x100, at, "start and end are under 256")
    _need(_TINT.fullmatch(trail.tint) is not None, at, "tint is RRGGBB")
    _need(0 < trail.opacity <= 1, at, "opacity is over 0, 1 at most")


def _effect_meshes(port_manifest: Manifest) -> None:
    held: dict[int, str] = {}
    for name, effect in port_manifest.effect_meshes.items():
        where = f"effect_meshes.{name}"
        _need(effect.source >= 0, where, "source is 0 or more")
        _need(effect.size > 0, where, "size is over 0")
        _need(
            effect.tint is None or _TINT.fullmatch(effect.tint) is not None, where, "tint is RRGGBB"
        )
        _need(len(effect.shift) == 2, where, "shift is u, v")
        if effect.slot is not None:
            _need(effect.slot in BYTE, where, f"slot is 0..{BYTE[-1]}")
            _need(
                effect.slot not in held,
                where,
                f"slot {effect.slot} is effect_meshes.{held.get(effect.slot)}",
            )
            held[effect.slot] = name
    drawn: dict[str, Look] = {}
    for name, kind in port_manifest.projectile_kinds.items():
        where = f"projectile_kinds.{name}"
        _projectile_kind(kind, where)
        _splashes(kind.splashes, port_manifest, where)
        _trail(kind.trail, port_manifest, where)
        gone = kind.trail is None or not kind.trail.life
        _need(gone or not kind.fuse, where, "a strike has no trail")
        ways = len(swings(port_manifest, name))
        _need(not ways or kind.swing_frames > 0, where, "its projectiles' swing needs swing_frames")
        _need(ways <= SWINGS, where, f"its projectiles have {ways} swings, a kind {SWINGS}")
        ways = len(patterns(port_manifest, name))
        _need(not ways or kind.fuse > 0, where, "its projectiles' strikes need a fuse")
        _need(ways <= PATTERNS, where, f"its projectiles have {ways} patterns, a kind {PATTERNS}")
        if kind.mesh is None:
            continue
        _need(kind.mesh in port_manifest.effect_meshes, where, f"no effect_meshes.{kind.mesh}")
        _need(
            drawn.setdefault(kind.mesh, kind.look) == kind.look,
            where,
            f"effect_meshes.{kind.mesh} is drawn {drawn[kind.mesh]} by another kind",
        )
    flies: dict[int, str | None] = {}
    fired: list[tuple[str, Projectile | Shot]] = [
        (f"moves.{name}.projectile[{index}]", projectile)
        for name, move in port_manifest.moves.items()
        for index, projectile in enumerate(move.projectiles)
    ]
    if port_manifest.brain is not None:
        shots = port_manifest.brain.projectiles
        for key, shot in shots.items():
            _splashes(shot.splashes, port_manifest, f"brain.projectiles.{key}")
            _trail(shot.trail, port_manifest, f"brain.projectiles.{key}")
        fired += [(f"brain.projectiles.{key}", shot) for key, shot in shots.items()]
    for where, projectile in fired:
        worn = projectile.mesh
        _need(
            worn is None or worn in port_manifest.effect_meshes,
            where,
            f"no effect_meshes.{worn}",
        )
        if isinstance(projectile.kind, str):
            _need(
                projectile.kind in port_manifest.projectile_kinds,
                where,
                f"no projectile_kinds.{projectile.kind}",
            )
            _need(worn is None, where, "the mesh of an own kind is said there")
        if not isinstance(projectile.kind, int):
            continue
        own = isinstance(projectile, Projectile) and (projectile.swing or projectile.strikes)
        _need(not own, where, "swing and strikes are an own kind's")
        _need(
            flies.setdefault(projectile.kind, worn) == worn,
            where,
            f"kind {projectile.kind} has mesh {flies[projectile.kind]!r} in another projectile:"
            " it is one for the kind",
        )


def _validate(port_manifest: Manifest) -> None:
    """The rules the types cannot say: bounds and cross-references."""
    _need(
        len(port_manifest.port.name.encode()) <= NAME_MOST,
        "port.name",
        f"over {NAME_MOST} bytes: the port's memory is reserved under it",
    )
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
        _need(not clip.copy or clip.start is not None, where, "copy goes with start: it is a cut")
        if clip.beside:
            continue  # it does not place the source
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
        follower = None if move.after is None else port_manifest.moves[move.after]
        _need(
            follower is None or not follower.picker or follower.ways is not None,
            where,
            f"after {move.after!r} picks among more than left, right and ahead",
        )
        _need(
            follower is None or not follower.picker or follower.after is None,
            where,
            f"after {move.after!r} is a picker with an after of its own",
        )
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
                "blend",
                "speeds",
                "along",
                "hand",
                "lead",
                "near",
                "carrier",
                "host_attacks",
            )
            _need(
                all(
                    getattr(move, field_name) == getattr(plain, field_name) for field_name in fields
                ),
                where,
                "attack, steer, length, start, stop, travel, lunge, code_turn, blend, speeds, "
                "along, hand, lead, near, carrier and host_attacks are for an own move",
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
    _effect_meshes(port_manifest)
    if port_manifest.brain is not None:
        _brain(port_manifest.brain)
    donors.game(port_manifest.source.game).check(port_manifest)
    glow, enraged = port_manifest.build.glow, port_manifest.build.glow_enraged
    _need(bool(glow) or not enraged, "build.glow_enraged", "needs glow")
    if port_manifest.brain is not None:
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
        _need(all(0 <= donor <= 0xFF for donor in part.source), f"parts.{name}", "source is 0..255")
    fed = Counter(donor for part in port_manifest.parts.values() for donor in part.source)
    twice = [str(donor) for donor, count in fed.items() if count > 1]
    _need(not twice, "parts", f"donor part {', '.join(twice)} is a source twice")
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
    _deviations(port_manifest)
    own = sum(move.played for move in port_manifest.moves.values())
    _need(own <= OWN_MOVES, "moves", f"{own} own moves, the framework holds {OWN_MOVES}")
    validate(port_manifest)


def _chosen_at_install(raw: dict[str, Any]) -> None:
    """Refuses the old `[port] replace` with the command that says the same."""
    port = raw.get("port")
    if not isinstance(port, dict) or "replace" not in port:
        return
    old = port["replace"] if isinstance(port["replace"], list) else [port["replace"]]
    flags = "".join(
        f" --replace {shlex.quote(species_label(number))}"
        for number in old
        if isinstance(number, int)
    )
    how = f": pass{flags} when you install it" if flags else ""
    raise ManifestError(f"port.replace is chosen at the install now{how}; delete the key")


def _ends_by_itself(raw: dict[str, Any]) -> None:
    """Refuses the keys that ended a pair move from a script."""
    moves = raw.get("moves")
    for name, move in moves.items() if isinstance(moves, dict) else ():
        if not isinstance(move, dict):
            continue
        pair_only = ("after",) if "main" in move else ()
        for key in ("hold_max", "min_gap", *pair_only):
            _need(
                key not in move,
                f"moves.{name}.{key}",
                "is gone, delete it: the game ends a pair; for a follow-up of your own use a "
                "move without main and sub, whose after works",
            )


def loads(text: str, path: str | Path | None = None) -> Manifest:
    """Parse and validate a manifest; `path` only labels errors and `Manifest.path`."""
    try:
        raw = tomllib.loads(text)
        schema = raw.pop("schema", SCHEMA)
        _need(
            schema != 1 and "rule" not in raw,
            "schema",
            "1, a [[rule]] list, is no longer read: load and save the file with mhfu-port 0.2.0 "
            f"(tag mhfu-port-v0.2.0), which writes schema {SCHEMA}",
        )
        _need(schema == SCHEMA, "schema", f"{schema!r} is not {SCHEMA}")
        _chosen_at_install(raw)
        _ends_by_itself(raw)
        problems: list[str] = []
        port_manifest = _CODEC.decode(Manifest, raw, "", problems)
        if port_manifest is None or problems:
            raise ManifestError("; ".join(problems))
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


def dumps(port_manifest: Manifest) -> str:
    """The manifest as TOML, defaults left out."""
    return tomli_w.dumps({"schema": SCHEMA, **_CODEC.encode(port_manifest)})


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
