# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Actions rows: what plays in this port while the game runs each of the base monster's
actions, what it hits with and whether the timing fits; and the moves as a mod declares them.

The game asks for the base monster's anim N and plays whatever sits in the port's slot N, by
position, not meaning, unless a move paints its own clip on the action. No toolkit here: the
Actions panel shows the rows.
"""

from __future__ import annotations

from dataclasses import dataclass

from mhfu.em.intel import AttackIntel, PairIntel, SpeciesIntel
from mhfu_port import layout
from mhfu_port.manifest import Manifest
from mhfu_port.moves import lua_key, lua_value, pair_move

from mhfu_studio.monster import clips
from mhfu_studio.monster.align import Timing, timing

Pair = tuple[int, int]
#: row groups, in the order they are listed
MOVE, ATTACK, ENTERED = "move", "attack", "entered"
NONE = "–"


@dataclass(frozen=True)
class Plays:
    """The anim on screen while the game is in an action."""

    slot: int | None
    """None: the action names no anim, so the last one keeps playing (or it is picked live)."""
    name: str = ""
    """The manifest's name for the slot's clip."""
    kind: str | None = None
    frames: int | None = None
    impact: int | None = None
    move: str | None = None
    """The move that paints it: bound on the action, or claiming it."""
    claimed: bool = False
    computed: bool = False
    why: str = ""
    also: tuple[int, ...] = ()
    """The action's other anims, as the intel lists them; the game's order is not known."""

    @property
    def playable(self) -> bool:
        return self.slot is not None and self.kind != clips.MISSING

    def text(self, cell: bool = False) -> str:
        """`lunge_forward · own clip`, `anim 17 · idle copy`; a `cell` leaves the expected
        kind, an own clip, to its swatch."""
        if self.slot is None:
            return "picked while it runs" if self.computed else "keeps the last clip"
        what = (self.name or f"anim {self.slot}") + (f" (via {self.move})" if self.claimed else "")
        if self.kind in (None, clips.UNKNOWN) or (cell and self.kind == clips.CARRIED):
            return what
        return f"{what} · {clips.KIND_WORDS[self.kind][0]}"


@dataclass(frozen=True)
class ActionRow:
    main: int
    sub: int
    group: str
    plays: Plays
    move: str | None = None
    label: str = ""
    alike: tuple[Pair, ...] = ()
    """Actions with the same code, anim and hand-offs, listed as this one."""
    attacks: tuple[int, ...] = ()
    """The attack ids its code spawns."""
    hit_groups: tuple[int, ...] = ()
    timing: Timing = Timing(NONE)

    @property
    def pair(self) -> Pair:
        return self.main, self.sub

    @property
    def key(self) -> tuple[int, int, str | None]:
        return self.main, self.sub, self.move

    def cells(self) -> list[str]:
        """Action, Plays now, Hits, Timing."""
        name = f"({self.main},{self.sub})" + (f" +{len(self.alike)}" if self.alike else "")
        return [
            f"{self.move} {name}" if self.move else name,
            self.plays.text(cell=True),
            self.hits(),
            self.timing.text,
        ]

    def hits(self) -> str:
        if self.hit_groups:
            word = "group" if len(self.hit_groups) == 1 else "groups"
            return f"{word} {', '.join(map(str, self.hit_groups))}"
        return "yes" if self.attacks else NONE

    def tip(self) -> str:
        what = {
            MOVE: f"Your move {self.move}" + (f": {self.label}" if self.label else ""),
            ATTACK: "An attack of the base monster",
            ENTERED: "The game goes into this action by itself",
        }[self.group]
        lines = [what, f"Plays {self.plays.text()}. {self.plays.why}".strip()]
        if self.hit_groups:
            lines.append(f"Hits with hit group {', '.join(map(str, self.hit_groups))}")
        elif self.attacks:
            lines.append("Hits, with a hit group the studio cannot match")
        if self.timing.detail:
            lines.append(self.timing.detail)
        if self.alike:
            more = " …" if len(self.alike) > 8 else ""
            near = " ".join(f"({main},{sub})" for main, sub in self.alike[:8])
            lines.append(f"Same code and anim as {near}{more}")
        return "\n".join(lines)


def bound_move(manifest: Manifest | None, main: int, sub: int) -> str | None:
    """The first move bound on the action."""
    if manifest is None:
        return None
    return next(
        (
            name
            for name, move_def in manifest.moves.items()
            if (move_def.main, move_def.sub) == (main, sub)
        ),
        None,
    )


def claimer(manifest: Manifest | None, main: int, sub: int) -> str | None:
    """The move whose `claim` takes the action over when the base monster's brain picks it."""
    for name, move_def in ({} if manifest is None else manifest.moves).items():
        claim = move_def.claim
        if claim is not None and main in claim.mains and claim.sub in (None, sub):
            return name
    return None


def plays_now(
    manifest: Manifest | None,
    pair_intel: PairIntel | None,
    main: int,
    sub: int,
    move: str | None,
    cov: clips.Coverage,
) -> Plays:
    """`move`'s clip (else the move bound on the action, else one claiming it); without one,
    the port's slot for the first of the base monster's anims the build has."""
    move = (
        move if manifest is not None and move in manifest.moves else bound_move(manifest, main, sub)
    )
    claimed = False
    if move is None:
        move = claimer(manifest, main, sub)
        claimed = move is not None
    if manifest is not None and move is not None:
        move_def = manifest.moves[move]
        slot = (
            clips.anim_of(manifest.clips[move_def.clip], cov.sources())
            if move_def.clip
            else move_def.anim
        )
        return _plays(manifest, slot, cov, move, claimed)
    a1 = () if pair_intel is None else pair_intel.a1
    if manifest is not None:
        a1 = tuple(layout.action(manifest.port.host_species, action) for action in a1)
    if not a1:
        return Plays(None, computed=pair_intel is not None and pair_intel.a1_computed)
    slot = next((candidate for candidate in a1 if candidate in cov.slots), a1[0])
    return _plays(
        manifest, slot, cov, also=tuple(candidate for candidate in a1 if candidate != slot)
    )


def _plays(
    manifest: Manifest | None,
    slot: int | None,
    cov: clips.Coverage,
    move: str | None = None,
    claimed: bool = False,
    also: tuple[int, ...] = (),
) -> Plays:
    if slot is None:
        return Plays(None, move=move, claimed=claimed)
    slot_coverage = cov.slots.get(slot)
    found = None if manifest is None else clips.entry(manifest, slot, cov.sources())
    if slot_coverage is None:
        kind = clips.MISSING if cov.slots else None
        why = f"Anim {slot} is not in this build." if cov.slots else ""
    else:
        kind, why = slot_coverage.kind, slot_coverage.why()
    return Plays(
        slot,
        found[0] if found else "",
        kind,
        None if slot_coverage is None else slot_coverage.frames,
        None if found is None else found[1].impact_frame,
        move,
        claimed,
        why=why,
        also=also,
    )


def entered(pair_intel: PairIntel, hubs: set[Pair]) -> bool:
    """Seen entered by the census; unmeasured, another action hands to it or the brain picks it."""
    if pair_intel.entered is not None:
        return pair_intel.entered > 0
    return bool(pair_intel.prev) or (pair_intel.main, pair_intel.sub) in hubs


def row(
    manifest: Manifest | None,
    pair_intel: PairIntel | None,
    main: int,
    sub: int,
    group: str,
    cov: clips.Coverage,
    attacks: AttackIntel | None = None,
    species: int | None = None,
    move: str | None = None,
    alike: tuple[Pair, ...] = (),
) -> ActionRow:
    plays = plays_now(manifest, pair_intel, main, sub, move, cov)
    ids = () if pair_intel is None else pair_intel.attack_ids
    sets = tuple(attacks.sets_for(ids, species)) if attacks is not None and ids else ()
    move_def = None if manifest is None or move is None else manifest.moves.get(move)
    gates = [] if pair_intel is None else pair_intel.tested_frames
    return ActionRow(
        main,
        sub,
        group,
        plays,
        move,
        "" if move_def is None else move_def.label,
        alike,
        ids,
        sets,
        timing(gates, plays.impact, plays.frames),
    )


def rows(
    manifest: Manifest,
    intel: SpeciesIntel | None,
    cov: clips.Coverage,
    attacks: AttackIntel | None = None,
    species: int | None = None,
) -> list[ActionRow]:
    """Your moves, then the actions that attack, then the rest the game enters; actions alike
    (same code, anim, hits and hand-offs) as one row, and none the census saw never entered."""

    def pair_of(main: int, sub: int) -> PairIntel | None:
        return None if intel is None else intel.pair(main, sub)

    out = [
        row(manifest, pair_of(*pair), *pair, MOVE, cov, attacks, species, name)
        for name, move_def in manifest.moves.items()
        if (pair := move_def.pair) is not None
    ]
    if intel is None:
        return out
    bound = {move_def.pair for move_def in manifest.moves.values()}
    hubs = set(intel.hubs)
    groups: dict[object, list[PairIntel]] = {}
    for pair_intel in sorted(intel, key=lambda pair_intel: (pair_intel.main, pair_intel.sub)):
        if (pair_intel.main, pair_intel.sub) in bound or pair_intel.never_entered:
            continue
        group = ATTACK if pair_intel.attack_ids else ENTERED if entered(pair_intel, hubs) else None
        if group is None:
            continue
        signature = (
            group,
            pair_intel.handler,
            tuple(pair_intel.successors),
            pair_intel.attack_ids,
            pair_intel.a1,
        )
        groups.setdefault(
            signature
            if pair_intel.handler is not None
            else (pair_intel.main, pair_intel.sub, group),
            [],
        ).append(pair_intel)
    for group in (ATTACK, ENTERED):
        for group_pairs in groups.values():
            pair_intel = group_pairs[0]
            if (ATTACK if pair_intel.attack_ids else ENTERED) == group:
                alike = tuple((other.main, other.sub) for other in group_pairs[1:])
                out.append(
                    row(
                        manifest,
                        pair_intel,
                        pair_intel.main,
                        pair_intel.sub,
                        group,
                        cov,
                        attacks,
                        species,
                        None,
                        alike,
                    )
                )
    return out


# the moves as a mod's Lua declares them


def lua_moves(manifest: Manifest) -> str:
    """The `moves` field of a mod's `port.define{...}` with the pair moves; empty without one. Its
    clips come from the layout module `mhfu-port inject` writes with the PAC, not from a copy
    here; own moves come from the module mhfu-port generates for them."""
    pairs = {
        name: move_def for name, move_def in manifest.moves.items() if move_def.pair is not None
    }
    if not pairs:
        return ""
    source = manifest.path.name if manifest.path is not None else manifest.port.name
    return "\n".join(
        [
            f"-- from {source}, for your mod's port.define{{ ... }}; the clips are in "
            f"{layout.module_name(manifest)}",
            "moves = {",
            *(
                f"  {lua_key(name)} = {lua_value(pair_move(move_def))},"
                for name, move_def in pairs.items()
            ),
            "},",
        ]
    )
