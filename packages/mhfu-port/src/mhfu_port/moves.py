# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's moves and rules as the game runs them: `<port>_moves.lua`, written with the clips
module from the same build. `mhfu_port.lua`'s `P.define` reads it when a mod gives no `moves`
or `rules`. A rule carries its `conds` and `effects` as `{ op, arg, value }` with the board
indices resolved, its `signal` index and, for a path that plays nothing, `no_play`; `vars` and
`signals` name those indices for `port:var` and `port:fire`. `sever_below` (the tail-cut gate's HP
percent) and `natural_rage = false` appear only when the manifest sets them.

A pair move goes as the runtime paints it on its host pair. An own move goes as the move player
takes it (`mhfu.move_play`): its `slot` in the framework's registry (`slots`), its clip's executor
entry and its turn keys (the clip's facing, in every turn mode), both from the build's layout; the
attack windows, the carrier (`hub` when it names none), the steer and `after`, and `start` and
`stop`, the clip frames it plays from and to, when it sets them (`length` counts AI frames
instead), its `blend` and `hand`. An `after` that is a picker by the side and ahead goes as `after`,
its left variant, `after_right`, `after_ahead` and `ahead`, how far that is.
The steer carries the move's turns (`extras` those after the first), the clip's `speeds`, its own
`travel` (`mhfu.steering.hex_of`), `lunge` and `code_turn` (`mhfu.steering.turns_hex`) when the
manifest has them. `tip` is the tail tip's `{ joint, carrier }` pairs
(`rig.Tip`), which `mhfu.em_tip` takes.

`fatigue` is the stamina table `mhfu.em_fatigue` takes (`brain.fatigue`), given when the manifest's
`[brain] fatigue` is set; `mhfu_port.lua` arms it with the port, an own move keyed by name.
`charge` is the same for the charge helper (`mhfu.em_charge`, `brain.charge`, `[brain] charge`):
the charge-up moves' gains and the transform move, by name.

`slots` is the one numbering of own moves: this module writes it, `mhfu_port.lua` registers by it
and the brain splice's `enter OWN_MOVE_MAIN k 0` names it. `combos` is the same for two own moves
that play as one: each (first, then) a `[brain.pairs]` list names, and each variant of a picker with
the picker's `after`. Combo k (`combo_id`) is written as `combos = { { k, "first", "then" } }`, with
a second `then` for the target to the right where the first is a picker's left half;
`mhfu_port.lua` registers it (`mhfu.em_combo`) and the splice enters it as
`enter OWN_COMBO_MAIN k 0`. A picker (`Move.pick`) has no slot and is not in the module: the splice
picks its variants by the target's bearing (`picks`, `combo_ids`). The manifest it is given has the
own moves `[brain.pairs]` derive from the donor (`brain.own.expand`), which `donors.Donor.derived`
adds.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, TypeVar

from mhfu import addresses, hitbox, inject, steering
from mhfu.em import attacks
from mhfu.files import Extracted
from mhfu.mips import Code

from . import behaviour, projectiles
from .behaviour import Rule
from .layout import Layout, action
from .manifest import (
    MOST_BLEND,
    OWN_MOVES,
    Manifest,
    ManifestError,
    Move,
    Projectile,
    Swing,
    launches,
    pair_of,
    span_problems,
)
from .problem import Problem, Refused
from .rig import Tip

__all__ = [
    "BUILD",
    "COMBOS",
    "EXTRA_POOL",
    "LUNGES",
    "POOL",
    "PROJECTILE_MESHES",
    "Pools",
    "SAMPLES",
    "SAMPLE_POOL",
    "SLOTS",
    "TURNS",
    "TURN_POOL",
    "build_of",
    "carrier",
    "check",
    "combo_id",
    "combo_ids",
    "combos",
    "curve",
    "entry",
    "follows",
    "hub",
    "keys_of",
    "lua",
    "lua_key",
    "lua_value",
    "module_name",
    "pair_move",
    "picks",
    "stands",
    "pools",
    "problems",
    "records",
    "sever_below",
    "slots",
    "spawner",
]

Pair = tuple[int, int]
T = TypeVar("T")
FLOAT_MAX = 3.4e38

HUBS: dict[int, Pair] = {1: (0, 17), 75: (0, 2)}
"""Host species -> the pair an own move rides when it names no carrier: the alert hub, which takes
one clip and hands back to the brain once it ends (em01's and em75's are the same code)."""
PROJECTILE_MESHES = {
    **dict.fromkeys((0, 11, 12, 15, 30, 34), 3),
    **dict.fromkeys((2, 3, 13, 25, 26, 27), 7),
}
"""Projectile kinds a port can fire -> the meshes the PAC's effect model needs, for the projectile,
its trail and its burst: the game hangs on a missing one. The other kinds are untested or, as 5 and
28, stop the game. 0, 11 and 12 are fireballs, 15, 30 and 34 the chunks Blangonga throws."""
_OWN_LOOK = frozenset({0, 11, 12})
"""Kinds whose meshes, 0 and 1, the code names instead of `PROJECTILE_KIND_MESH`."""
KEYS: int = addresses.STEER_SPEC.KEYS.count or 0
"""Turn keys the move player holds for one move."""
POOL: int = addresses.EM_MOVES.KEYS.count or 0
"""Turn keys the framework holds for all of a port's own moves."""
SLOTS: int = OWN_MOVES
"""Own moves the framework's registry holds."""
COMBOS: int = addresses.EM_MOVES.COMBOS.count or 0
"""Combos the framework holds."""
SAMPLES: int = steering.MOST
"""Travel samples the move player holds for one move."""
SAMPLE_POOL: int = addresses.EM_MOVES.SAMPLES.count or 0
"""Travel samples the framework holds for all of a port's own moves."""
LUNGES: int = addresses.EM_MOVES.LUNGES.count or 0
"""Lunges the framework holds for a port's own moves."""
TURNS: int = steering.MOST_TURNS
"""Code-turn values the move player holds for one move."""
TURN_POOL: int = addresses.EM_MOVES.TURNS.count or 0
"""Code-turn values the framework holds for all of a port's own moves."""
EXTRA_POOL: int = addresses.EM_MOVES.EXTRAS.count or 0
"""Turns beside each move's first the framework holds for all of a port's own moves."""
NEVER = -1
"""The cut gate's value that refuses every cut (`mhfu.em_sever_gate`)."""
COMBO_HUB: Pair = HUBS[75]
"""The carrier a combo's first move rides: the enter stub enters it, em75's alert hub."""


def _place(pool: list[T], run: Sequence[T]) -> int:
    """Where `pool` holds `run` whole (the first such place), else where `run` was appended; an
    empty run is at 0."""
    run_length = len(run)
    if not run_length:
        return 0
    position = -1
    while True:
        try:
            position = pool.index(run[0], position + 1)
        except ValueError:
            break
        if pool[position : position + run_length] == list(run):
            return position
    run_start = len(pool)
    pool.extend(run)
    return run_start


@dataclass
class Pools:
    """What the framework's registry holds of a port's own moves when `mhfu_em_move` fills it
    slot by slot (em_vhook.cpp `find_run` is this rule): a move's turn keys, travel samples, lunge
    record, code turn and extra turns go where the pool already holds that run, anywhere in it,
    else at its end. The capacity check counts these, so a module it passes fits."""

    keys: list[int] = field(default_factory=list)
    samples: list[tuple[int, int]] = field(default_factory=list)
    lunges: list[bytes] = field(default_factory=list)
    turns: list[int] = field(default_factory=list)
    extras: list[Swing] = field(default_factory=list)

    def add(
        self,
        keys: Sequence[int],
        samples: Sequence[tuple[int, int]],
        lunge: bytes | None = None,
        turns: Sequence[int] = (),
        extras: Sequence[Swing] = (),
    ) -> tuple[int, int, int | None, int, int]:
        """Register one move's runs; where each starts: keys, samples, the lunge's index (None for
        no lunge), code turn, extra turns."""
        offsets = (_place(self.keys, keys), _place(self.samples, samples))
        lunge_at = None if lunge is None else _place(self.lunges, [lunge])
        return *offsets, lunge_at, _place(self.turns, turns), _place(self.extras, extras)


def slots(port_manifest: Manifest) -> dict[str, int]:
    """Each own move's registry slot: sorted by name, numbered from 0, at most `SLOTS` (`problems`
    names the rest)."""
    own = sorted(name for name, move in port_manifest.moves.items() if move.played)
    return {name: slot for slot, name in enumerate(own[:SLOTS])}


def stands(port_manifest: Manifest) -> dict[str, int]:
    """How each own move that says so leaves the monster standing (`Move.stands`)."""
    return {
        name: move.stands for name, move in port_manifest.moves.items() if move.stands is not None
    }


def picks(port_manifest: Manifest) -> dict[str, Move]:
    """The pickers: the splice compiles each to its arcs, and its `after` to a combo of each
    variant."""
    return {name: move for name, move in port_manifest.moves.items() if move.picker}


def follows(port_manifest: Manifest, after: str) -> tuple[str, ...]:
    """The moves that play as `after`: itself, or what a picker by the side and ahead picks from."""
    move = port_manifest.moves.get(after)
    return (after,) if move is None or move.ways is None else move.ways.names


def _then(port_manifest: Manifest, after: str) -> tuple[str | int, ...]:
    """`after` as the runtime takes it: the move, the one to the right, the one ahead and how far
    that is, as many of them as it takes."""
    move = port_manifest.moves.get(after)
    if move is None or (ways := move.ways) is None:
        return (after,)
    sides = (ways.left, ways.right)
    return sides if ways.ahead is None else (*sides, ways.ahead, ways.within)


def combos(port_manifest: Manifest) -> list[tuple[str, str]]:
    """The (first, then) own-move pairs a manifest's combos are: every `[brain.pairs]` value that is
    a list `[x, y]` of an own move and one that follows it, or a picker with an `after`, y then. Of
    a picker x each variant is the first of one; y may be a picker of the two halves. Each pair
    once, in sorted order. The framework holds `COMBOS` (`problems` names the rest); a pair's place
    here is its number."""
    if port_manifest.brain is None:
        return []
    own, found, pickers = slots(port_manifest), set[tuple[str, str]](), picks(port_manifest)
    for key in port_manifest.brain.pairs:
        names = port_manifest.brain.targets(pair_of(key))
        first, then = [*names, None, None][:2]
        picker = pickers.get(first) if isinstance(first, str) else None
        if then is None and picker is not None:
            then = picker.after
        if len(names) > 2 or not isinstance(first, str) or not isinstance(then, str):
            continue
        variants = {first} if picker is None else {name for _, _, name in picker.pick or ()}
        if own.keys() >= {*follows(port_manifest, then)}:
            found |= {(one, then) for one in variants if one in own}
    return sorted(found)


def combo_ids(port_manifest: Manifest) -> dict[tuple[str, str], int]:
    """Every combo with its number, its place in `combos`: what the splice enters
    (`enter OWN_COMBO_MAIN k 0`); the framework's table holds no more than `COMBOS`."""
    return {pair: index for index, pair in enumerate(combos(port_manifest)[:COMBOS])}


def combo_id(port_manifest: Manifest, first: str, then: str) -> int | None:
    """The number of the combo (first, then); None for a pair that is none or past the
    framework's table."""
    return combo_ids(port_manifest).get((first, then))


def hub(species: int) -> Pair | None:
    """The carrier an own move on `species` rides by default; None where none is known."""
    return HUBS.get(species)


def module_name(port_manifest: Manifest) -> str:
    """The Lua module `P.define` requires for the port's moves and rules."""
    return inject.port_module(port_manifest.port.name, "moves")


BUILD = re.compile(r"^  build = 0x([0-9A-F]{8}),$", re.M)


def build_of(text: str) -> int:
    """The module's `build`: 31 bits of its CRC-32 without that line, never 0 (the bridge's
    "any"); 0 for a text without one."""
    found = BUILD.search(text)
    return int(found.group(1), 16) if found else 0


def sever_below(port_manifest: Manifest, tip: Tip | None) -> int | None:
    """The HP percent the tail-cut gate holds, from the one part that sets it; `NEVER` without a
    `tip`: the engine would draw the end the model does not have."""
    if tip is None:
        cut = [name for name, part in port_manifest.parts.items() if part.severable]
        if cut:
            raise ValueError(f"parts.{cut[0]} is severable, and the rig has no tail tip to drop")
        return NEVER
    return next(
        (part.sever_below for part in port_manifest.parts.values() if part.sever_below is not None),
        None,
    )


def carrier(port_manifest: Manifest, name: str) -> Pair:
    move = port_manifest.moves[name]
    pair = move.carrier if move.carrier is not None else hub(port_manifest.port.host_species)
    if pair is None:
        species = port_manifest.port.host_species
        text = f"no carrier, and none is known for host species {species}: give one"
        raise Refused(Problem("CARRIER_UNKNOWN", ("moves", name), text))
    return pair


def entry(port_manifest: Manifest, name: str, layout: Layout) -> int:
    """An own move's executor entry: its clip's in `layout`, else its `anim`."""
    move = port_manifest.moves[name]
    if move.clip is None:
        assert move.anim is not None
        return move.anim
    clip_entry = layout.entry(port_manifest.clips[move.clip])
    if clip_entry is None:
        text = f"clip {move.clip!r} has no executor entry in this build"
        raise Refused(Problem("CLIP_NO_ENTRY", ("moves", name), text))
    return clip_entry


def curve(port_manifest: Manifest, name: str, layout: Layout) -> str | None:
    """The turn keys YAW follows, for a clip that turns: the clip's facing, which `carry` took
    out of its pose, whatever the move's own turn is."""
    turn = layout.turns.get(entry(port_manifest, name, layout))
    return None if turn is None else turn.lua()


def records(game: Extracted, species: int) -> frozenset[int]:
    """The attack ids `species` has a record for: its overlay's moveset table, blanks left out."""
    table = hitbox.primary_table(attacks.tables(game, species))
    off = hitbox.id_offset(species, species) or 0
    return frozenset(
        record.index - off for record in ([] if table is None else table.attacks) if any(record.raw)
    )


def spawner(game: Extracted, species: int) -> int | None:
    """The attack spawner an own move on `species` names: None for em75's, the framework's own."""
    ovl = game.species_overlay(species)
    found = attacks.spawner(Code(ovl, ovl.text))
    if found is None or found.function == addresses.TIGREX_ATTACK_SPAWN:
        return None
    return found.function


def keys_of(text: str | None) -> list[int]:
    """The turn keys of a clips module's hex `text` (`curve`)."""
    text = text or ""
    return [int(text[start : start + 4], 16) for start in range(0, len(text), 4)]


def pools(port_manifest: Manifest, layout: Layout) -> Pools:
    """The registry's pools once the own moves are registered in slot order, as `mhfu_port.lua`
    does; a move `problems` refuses adds nothing."""
    out = Pools()
    for name, move in ((name, port_manifest.moves[name]) for name in slots(port_manifest)):
        try:
            entry(port_manifest, name, layout)
            keys = keys_of(curve(port_manifest, name, layout))
            samples = steering.samples(move.travel or ())
            turns = steering.turn_values(move.code_turn or ())
            record = None if move.lunge is None else move.lunge.pack()
        except (ManifestError, ValueError, OverflowError, struct.error):
            continue
        out.add(keys, samples, record, turns, move.steer.extras)
    return out


def _steps(where: str) -> tuple[str | int, ...]:
    """`manifest.span_problems`' place under a move (`.attack[0]`) as path steps."""
    found = re.findall(r"\w+", where)
    return tuple(int(step) if step.isdigit() else step for step in found)


def motion_problems(move: Move, frames: int | None) -> list[tuple[tuple[str, ...], str]]:
    """What the move player cannot carry of an own move's travel, turns, speeds, blend and lunge, as
    (path under the move, text): travel samples or code-turn values past its capacity, its reach
    or the clip's `frames`; more turns or speeds than it holds; an aim with neither code turn nor
    window; a lunge or fixed window outside `[start, stop]` (the clip's end for no stop) or with a
    distance that is not a length."""
    out: list[tuple[tuple[str, ...], str]] = []
    end = move.stop or frames
    stands = 0 if move.steer.settles else abs(move.blend or 0)
    if stands > MOST_BLEND:
        out.append((("blend",), f"{move.blend} is not -{MOST_BLEND} to {MOST_BLEND} AI frames"))
    for where, what, held, most in (
        (("steer",), "extra turns", len(move.steer.extras), steering.MOST_EXTRAS),
        (("speeds",), "clip speeds", len(move.speeds or ()), steering.MOST_SPEEDS),
        (("steer", "slides"), "slides", len(move.steer.slides or ()), steering.MOST_SLIDES),
    ):
        if held > most:
            out.append((where, f"{held} {what}, a move holds {most}"))
    for key, path in (("travel", move.travel or ()), ("lead", [move.lead or (0.0, 0.0)])):
        try:
            steering.samples(path)
        except ValueError as err:
            out.append(((key,), str(err)))
    last = move.start + steering.STEP * (len(move.travel or ()) - 1 - stands)
    if frames is not None and move.travel and last > frames + steering.STEP:
        out.append(
            (
                ("travel",),
                f"its {len(move.travel)} samples reach frame {last}, past the clip's {frames}",
            )
        )
    try:
        steering.turn_values(move.code_turn or ())
    except ValueError as err:
        out.append((("code_turn",), str(err)))
    last = move.start + steering.STEP * (len(move.code_turn or ()) - 1 - stands)
    if frames is not None and move.code_turn and last > frames + steering.STEP:
        out.append(
            (
                ("code_turn",),
                f"its {len(move.code_turn)} values reach frame {last}, past the clip's {frames}",
            )
        )
    if (lunge := move.lunge) is not None:
        low, high = lunge.window
        if not 0 <= low < high <= 0xFFFF:
            out.append((("lunge",), f"window {lunge.window} is not 0 <= lo < hi"))
        elif low < move.start or (end is not None and high > end):
            out.append((("lunge",), f"window {lunge.window} is outside [{move.start}, {end}]"))
        values = (lunge.near, lunge.span, lunge.base, lunge.range)
        if (
            not all(abs(value) <= FLOAT_MAX for value in values)
            or lunge.near < 0
            or lunge.span <= 0
        ):
            out.append((("lunge",), "near is 0 or more, span above 0, all of them finite"))
    for swing in move.steer.swings:
        if swing.turn == "aim" and not move.code_turn and swing.window is None:
            out.append((("steer",), "turn = aim needs a code_turn or a window"))
        if swing.turn == "fixed" and swing.window is not None:
            low, high = swing.window
            if low < move.start or (end is not None and high > end):
                text = f"fixed window {swing.window} is outside [{move.start}, {end}]"
                out.append((("steer",), text))
    return out


def problems(
    port_manifest: Manifest,
    layout: Layout,
    known: Collection[int] | None = None,
    effect_meshes: int | None = None,
) -> list[Problem]:
    """Every own move or rule the module cannot carry: more own moves than slots, a clip with no
    entry, a start or stop past its clip or an attack outside them (`manifest.span_problems`), an
    attack past its clip or with no record in `known` (the host's, when given), a projectile that
    draws more than the `effect_meshes` of the PAC's effect model (when given), more turn keys,
    travel samples, code-turn values, extra turns or lunges than the framework holds (`Pools`: a
    run it holds twice is held once), travel or a code turn past the clip, an aim with neither code
    turn nor window, a lunge or fixed turn window outside `[start, stop]`, no carrier; more combos
    than the framework holds, a combo whose first move does not ride the hub; rules on the flinch
    whose moves ride different carriers."""
    out: list[Problem] = []

    def refuse(code: str, path: tuple[str | int, ...], text: str) -> None:
        out.append(Problem(code, path, text))

    if (slot_count := sum(move.played for move in port_manifest.moves.values())) > SLOTS:
        text = f"{slot_count} own moves, the framework holds {SLOTS}"
        refuse("OWN_MOVES_OVER", ("moves",), text)
    for name, move in port_manifest.moves.items():
        if not move.played:
            continue
        where = ("moves", name)
        try:
            clip_entry = entry(port_manifest, name, layout)
            carrier(port_manifest, name)
        except Refused as err:
            out.append(err.problem)
            continue
        frames = layout.frames.get(clip_entry)
        if clip_entry >= layout.capacity:
            text = f"entry {clip_entry} is past the host's {layout.capacity}"
            refuse("ENTRY_PAST_HOST", where, text)
        for under, text in span_problems(move, frames):
            refuse("MOVE_SPAN", (*where, *_steps(under)), text)
        for steps, text in motion_problems(move, frames):
            refuse("MOVE_MOTION", (*where, *steps), text)
        for attack_index, attack in enumerate(move.attacks):
            at = (*where, "attack", attack_index)
            if known is not None and attack.id not in known:
                species = port_manifest.port.host_species
                text = f"host species {species} has no attack record {attack.id}"
                refuse("MOVE_ATTACK_UNKNOWN", at, text)
            if frames is not None and attack.frame >= frames:
                text = f"frame {attack.frame} is past the clip's {frames}"
                refuse("MOVE_ATTACK_PAST_CLIP", at, text)
        for index, projectile in enumerate(move.projectiles):
            if isinstance(projectile.kind, str):
                continue
            at = (*where, "projectile", index)
            if (needed := PROJECTILE_MESHES.get(projectile.kind)) is None:
                text = (
                    f"kind {projectile.kind} is not one a port can fire, use one of "
                    f"{sorted(PROJECTILE_MESHES)}"
                )
                refuse("PROJECTILE_KIND_UNTESTED", at, text)
            elif effect_meshes is not None and needed > effect_meshes:
                text = (
                    f"kind {projectile.kind} draws {needed} meshes of the PAC's effect model, "
                    f"which has {effect_meshes}"
                )
                refuse("PROJECTILE_MESHES_MISSING", at, text)
            if projectile.mesh is not None and projectile.kind in _OWN_LOOK:
                text = (
                    f"kind {projectile.kind} always draws meshes 0 and 1; give "
                    f"effect_meshes.{projectile.mesh} that slot and leave out the mesh"
                )
                refuse("PROJECTILE_OWN_LOOK", at, text)
        for key, index, launch in launches(move):
            if frames is not None and launch.frame >= frames:
                text = f"frame {launch.frame} is past the clip's {frames}"
                refuse("LAUNCH_PAST_CLIP", (*where, key, index), text)
        keys = len(keys_of(curve(port_manifest, name, layout)))
        if keys > KEYS:
            text = f"the clip's turn has {keys} keys, a move holds {KEYS}"
            refuse("TURN_KEYS_OVER", where, text)
    if (own := projectiles.places(port_manifest)) > projectiles.PLACES:
        text = f"they take {own} places with their patterns, of {projectiles.PLACES}"
        refuse("PROJECTILE_PLACES_OVER", ("projectile_kinds",), text)
    if own and effect_meshes is not None and effect_meshes < projectiles.MESHES:
        text = (
            f"they draw {projectiles.MESHES} meshes of the PAC's effect model, "
            f"which has {effect_meshes}"
        )
        refuse("PROJECTILE_MESHES_MISSING", ("projectile_kinds",), text)
    held = pools(port_manifest, layout)
    for used, most, what in (
        (held.keys, POOL, "turns need {} keys"),
        (held.samples, SAMPLE_POOL, "travel needs {} samples"),
        (held.turns, TURN_POOL, "code turns need {} values"),
        (held.extras, EXTRA_POOL, "extra turns need {} places"),
    ):
        if len(used) > most:
            text = f"the own moves' {what.format(len(used))}, the framework holds {most}"
            refuse("POOL_OVER", ("moves",), text)
    if len(held.lunges) > LUNGES:
        text = f"{len(held.lunges)} lunges, the framework holds {LUNGES}"
        refuse("POOL_OVER", ("moves",), text)
    pairs = combos(port_manifest)
    if len(pairs) > COMBOS:
        text = f"{len(pairs)} combos, the framework holds {COMBOS}"
        refuse("COMBOS_OVER", ("moves",), text)
    for first, then in pairs:
        try:
            ride = carrier(port_manifest, first)
        except ManifestError:
            continue  # its move's own problem, above
        if ride != COMBO_HUB:
            text = (
                f"the first of combo ({first}, {then}) rides {ride}, a combo's first rides the "
                f"hub {COMBO_HUB}"
            )
            refuse("COMBO_CARRIER", ("moves", first), text)
    flinch = set()
    try:
        rules = behaviour.compile(port_manifest)
    except ManifestError as err:
        rules = []
        refuse("BEHAVIOUR_REFUSED", (), str(err))
    for rule in rules:
        if rule.event == "flinch" and rule.play in port_manifest.moves:
            try:
                flinch.add(carrier(port_manifest, rule.play))
            except ManifestError:
                pass  # its move's own problem, above
    if len(flinch) > 1:
        text = (
            f"the moves of the rules on the flinch ride {len(flinch)} carriers; the reaction "
            "replacement enters one"
        )
        refuse("FLINCH_CARRIERS", ("rule",), text)
    return out


def check(
    port_manifest: Manifest,
    layout: Layout,
    known: Collection[int] | None = None,
    effect_meshes: int | None = None,
) -> None:
    """Raise `ManifestError` with the first of `problems`."""
    if found := problems(port_manifest, layout, known, effect_meshes):
        raise Refused(found[0])


def pair_move(move: Move) -> dict[str, Any]:
    """A pair move as `mhfu_port.lua` reads it, defaults left out."""
    out: dict[str, Any] = {"main": move.main, "sub": move.sub}
    if move.clip is not None:
        out["clip"] = move.clip
    if move.anim is not None:
        out["anim"] = move.anim
    if move.latch != 1:
        out["latch"] = move.latch
    if move.min_gap != 2:
        out["min_gap"] = move.min_gap
    if move.after is not None:
        out["after"] = move.after
    if move.hold_max is not None:
        out["hold_max"] = move.hold_max
    if move.claim is not None:
        claim: dict[str, Any] = {"main": move.claim.mains}
        if move.claim.sub is not None:
            claim["sub"] = move.claim.sub
        out["claim"] = claim
    return out


def _swing(swing: Swing) -> dict[str, Any]:
    """A turn as `mhfu.MoveTurn`; empty for one that is the clip's or none."""
    if swing.turn in ("clip", "still"):
        return {}
    out: dict[str, Any] = {"turn": swing.turn}
    if swing.angle is not None:
        out["total"] = swing.angle
    if swing.rate is not None:
        out["rate"] = swing.rate
    if swing.window is not None:
        out["window"] = list(swing.window)
    if swing.frames is not None:
        out["frames"] = swing.frames
    if swing.hold != "turns":
        out["hold"] = swing.hold
    return out


def _steer(port_manifest: Manifest, name: str, layout: Layout) -> dict[str, Any]:
    move = port_manifest.moves[name]
    steer = move.steer
    out: dict[str, Any] = {"walls": steer.walls}
    if steer.dir:
        out["dir"] = steer.dir
    out |= _swing(steer)
    if steer.extras:
        out["extras"] = [_swing(swing) for swing in steer.extras]
    if steer.settles:
        out["settles"] = steer.settles
    if steer.slides:
        steps = steering.samples([(x, z) for _, x, z in steer.slides])
        out["slides"] = [
            [size, *step] for (size, _, _), step in zip(steer.slides, steps, strict=True)
        ]
    if move.speeds:
        out["speeds"] = [list(speed) for speed in move.speeds]
    if (keys := curve(port_manifest, name, layout)) is not None:
        out["curve"] = keys
    if move.along != "start":
        out["along"] = move.along
    if move.travel:
        out["travel"] = steering.hex_of(move.travel)
    if move.code_turn:
        out["code_turn"] = steering.turns_hex(move.code_turn)
    if (lunge := move.lunge) is not None:
        out["lunge"] = {
            "window": list(lunge.window),
            "near": lunge.near,
            "span": lunge.span,
            "base": lunge.base,
            "range": lunge.range,
        }
        if lunge.sight != "start":
            out["lunge"]["sight"] = lunge.sight
        if lunge.at:
            out["lunge"]["at"] = lunge.at
    return out


def _own_move(
    port_manifest: Manifest,
    name: str,
    layout: Layout,
    slot: int,
    shared: dict[str, int],
    spawns: int | None,
) -> dict[str, Any]:
    move = port_manifest.moves[name]
    out: dict[str, Any] = {}
    if move.attacks:
        out["attacks"] = [
            [attack.frame, attack.id, *([attack.end] if attack.end is not None else [])]
            for attack in move.attacks
        ]
        if spawns is not None:
            out["spawner"] = spawns
    if move.projectiles:
        own = projectiles.numbers(port_manifest)
        out["projectiles"] = [
            [
                shot.frame,
                _kind(shot, own),
                shot.bone,
                projectiles.variant(port_manifest, shot),
                shot.pitch,
                shot.yaw,
            ]
            for shot in move.projectiles
        ]
    if move.flames:
        out["flames"] = [[flame.frame, flame.kind, flame.bone] for flame in move.flames]
    out["carrier"] = list(carrier(port_manifest, name))
    if move.length is not None:
        out["length"] = move.length
    if move.start:
        out["start"] = move.start
    if move.stop:
        out["stop"] = move.stop
    if move.blend is not None:
        out["blend"] = move.blend
    if move.lead is not None:
        out["lead"] = steering.hex_of([move.lead])
    if move.hand is not None:
        out["hand"] = move.hand
    if (near := move.near) is not None:
        said = asdict(near).items()
        out["near"] = {key: value for key, value in said if value}
    if move.host_attacks:
        out["host_attacks"] = True
    out["steer"] = _steer(port_manifest, name, layout)
    after = () if move.after is None else _then(port_manifest, move.after)
    return {
        "entry": action(port_manifest.port.host_species, entry(port_manifest, name, layout)),
        "slot": slot,
        **dict(zip(("after", "after_right", "after_ahead", "ahead"), after, strict=False)),
        "body": packed(out, shared),
    }


def _rule(rule: Rule) -> dict[str, Any]:
    out: dict[str, Any] = {"no_play": True} if rule.play is None else {"play": rule.play}
    if rule.event is not None:
        out["on"] = rule.event
    if rule.part is not None:
        out["part"] = rule.part
    if rule.signal is not None:
        out["signal"] = rule.signal
    if rule.from_move is not None:
        out["from"] = rule.from_move
    if rule.from_main:
        out["from_main"] = rule.from_main
    if rule.min_frames:
        out["min_frames"] = rule.min_frames
    if rule.dist != Rule("").dist:
        out["dist"] = list(rule.dist)
    for flag in ("receding", "closing"):
        if getattr(rule, flag):
            out[flag] = True
    for key in ("mode", "cooldown"):
        if getattr(rule, key):
            out[key] = getattr(rule, key)
    if rule.count is not None:
        out["count"] = rule.count
    if rule.force:
        out["force"] = True
    for key in ("conds", "effects"):
        if ops := getattr(rule, key):
            out[key] = [list(operation) for operation in ops]
    if rule.label:
        out["label"] = rule.label
    return out


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_KEYWORDS = frozenset(
    "and break do else elseif end false for function goto if in local nil not or repeat "
    "return then true until while".split()
)


def lua_key(key: str) -> str:
    """`key` as a Lua table key."""
    return key if _IDENT.fullmatch(key) and key not in _KEYWORDS else f"[{_str(key)}]"


def _str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def lua_value(value: object) -> str:
    """`value` as a Lua expression, on one line."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return _str(value)
    if isinstance(value, Mapping):
        return (
            "{ "
            + ", ".join(f"{lua_key(key)} = {lua_value(item)}" for key, item in value.items())
            + " }"
        )
    if isinstance(value, list | tuple):
        return "{ " + ", ".join(map(lua_value, value)) + " }"
    raise TypeError(f"no Lua for {value!r}")


def packed(value: object, shared: dict[str, int]) -> str:
    """`value` as the text `mhfu_port.lua` unpacks: a Lua literal without spaces or quotes, a
    string that is no plain word as `@n`, its place in the module's `shared`, where it is added."""
    if isinstance(value, Mapping):
        return "{" + ",".join(f"{key}={packed(item, shared)}" for key, item in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "{" + ",".join(packed(item, shared) for item in value) + "}"
    if isinstance(value, str):
        plain = value.isalpha() and value not in _KEYWORDS
        return value if plain else f"@{shared.setdefault(value, len(shared) + 1)}"
    return lua_value(value)


def _kind(shot: Projectile, own: Mapping[str, int]) -> int:
    return shot.kind if isinstance(shot.kind, int) else own[shot.kind]


def _projectile_meshes(
    port_manifest: Manifest, effect_slots: Mapping[str, int]
) -> list[tuple[int, int]]:
    """(kind, mesh) of every projectile with a mesh of its own."""
    return sorted(
        {
            (projectile.kind, effect_slots[projectile.mesh])
            for move in port_manifest.moves.values()
            for projectile in move.projectiles
            if projectile.mesh is not None and isinstance(projectile.kind, int)
        }
    )


def lua(
    port_manifest: Manifest,
    layout: Layout,
    known: Collection[int] | None = None,
    tip: Tip | None = None,
    fatigue: Mapping[str, Any] | None = None,
    charge: Mapping[str, Any] | None = None,
    look: Mapping[str, Any] | None = None,
    spawns: int | None = None,
    enraged: Mapping[str, Any] | None = None,
    effect_meshes: int | None = None,
    effect_slots: Mapping[str, int] | None = None,
    own_projectiles: Mapping[str, Any] | None = None,
) -> str:
    """The module; `check`s first, `effect_meshes` as `problems` takes it. `spawns` is the host's
    attack spawner (`spawner`), `enraged` what rage changes (`mhfu_port.lua`'s `enraged`),
    `effect_slots` where the manifest's effect meshes went (`effects.Placed`), `own_projectiles`
    the port's own kinds (`projectiles.module`)."""
    check(port_manifest, layout, known, effect_meshes)
    src = (
        f"ports/{port_manifest.path.name}"
        if port_manifest.path is not None
        else f"the {port_manifest.port.name} manifest"
    )
    out = [
        f"-- {module_name(port_manifest)}, GENERATED by mhfu-port from {src}: its moves and rules "
        "as",
        "-- mhfu_port's P.define reads them; an own move (entry, no main) has the rest of what",
        "-- mhfu.em_move takes packed in `body`, @n the n-th of `shared`: as tables a big port's",
        "-- moves do not fit the Lua heap. From the clips module's build. Do not edit: rebuild.",
        "return {",
        "  moves = {",
    ]
    slot_of = slots(port_manifest)
    shared: dict[str, int] = {}
    for name, move in port_manifest.moves.items():
        if move.picker:
            continue
        fields = (
            _own_move(port_manifest, name, layout, slot_of[name], shared, spawns)
            if move.own
            else pair_move(move)
        )
        out.append(f"    {lua_key(name)} = {lua_value(fields)},")
    out += ["  },"]
    if shared:
        out.append(f"  shared = {lua_value(list(shared))},")
    if numbered := combo_ids(port_manifest):
        listed = [
            [number, first, *_then(port_manifest, then)]
            for (first, then), number in numbered.items()
        ]
        out.append(f"  combos = {lua_value(listed)},")
    out += ["  rules = {"]
    out += [f"    {lua_value(_rule(rule))}," for rule in behaviour.compile(port_manifest)]
    out += ["  },"]
    for section, names in (
        ("vars", behaviour.vars(port_manifest)),
        ("signals", behaviour.signals(port_manifest)),
    ):
        if names:
            out.append(f"  {section} = {lua_value(names)},")
    if (pct := sever_below(port_manifest, tip)) is not None:
        out.append(f"  sever_below = {pct},")
    if not port_manifest.behaviour.natural_rage:
        out.append("  natural_rage = false,")
    if tip is not None:
        out.append(f"  tip = {lua_value(tip.pairs)},")
    if fatigue is not None:
        out.append(f"  fatigue = {lua_value(fatigue)},")
    if charge is not None:
        out.append(f"  charge = {lua_value(charge)},")
    if look is not None:
        out.append(f"  look = {lua_value(look)},")
    if enraged is not None:
        out.append(f"  enraged = {lua_value(enraged)},")
    if flies := _projectile_meshes(port_manifest, effect_slots or {}):
        out.append(f"  projectile_meshes = {lua_value(flies)},")
    if own_projectiles is not None:
        out.append(f"  own_projectiles = {lua_value(own_projectiles)},")
    out += ["}", ""]
    text = "\n".join(out)
    build = zlib.crc32(text.encode("utf-8")) & 0x7FFF_FFFF or 1
    return text.replace("return {\n", f"return {{\n  build = 0x{build:08X},\n", 1)
