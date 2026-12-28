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
instead), and `aim_out`.
The steer carries the move's own `travel` (`mhfu.steering.hex_of`), `lunge` and `code_turn`
(`mhfu.steering.turns_hex`, with `turn = "aim"` where the manifest says so) when the manifest has
them, and a fixed turn's `window`. `tip` is the tail tip's `{ joint, carrier }` pairs
(`rig.Tip`), which `mhfu.em_tip` takes.

`fatigue` is the stamina table `mhfu.em_fatigue` takes (`brain.fatigue`), given when the manifest's
`[brain] fatigue` is set; `mhfu_port.lua` arms it with the port, an own move keyed by name.
`charge` is the same for the charge helper (`mhfu.em_charge`, `brain.charge`, `[brain] charge`):
the charge-up moves' gains and the transform move, by name.

`slots` is the one numbering of own moves: this module writes it, `mhfu_port.lua` registers by it
and the brain splice's `enter OWN_MOVE_MAIN k 0` names it. `combos` is the same for the enter ids
past the slots: each (first, then) pair of own moves a `[brain.pairs]` list names is one id
(`combo_id`), written as `combos = { { id, "first", "then" } }`, which `mhfu_port.lua` registers
(`mhfu.em_combo`) and the splice enters as `enter OWN_MOVE_MAIN id 0`. A picker (`Move.pick`) has
no slot and is not in the module: the splice picks its variants by the target's bearing, and a list
that names a picker and an own move is one combo per variant (`picks`, `combo_ids`: what the splice
takes). The manifest it is given has the own moves `[brain.pairs]` derive from the donor
(`brain.own.expand`), which `lua_modules.write` adds.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from mhfu import addresses, hitbox, inject, steering
from mhfu.em import attacks
from mhfu.files import Extracted
from mhfu.mips import Code

from . import behaviour
from .behaviour import Rule
from .layout import Layout, action
from .manifest import OWN_MOVES, Manifest, ManifestError, Move, pair_of, span_problems
from .rig import Tip

__all__ = [
    "BUILD",
    "COMBOS",
    "IDS",
    "LUNGES",
    "POOL",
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
    "hub",
    "keys_of",
    "lua",
    "lua_key",
    "lua_value",
    "module_name",
    "pair_move",
    "picks",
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
KEYS: int = addresses.STEER_SPEC.KEYS.count or 0
"""Turn keys the move player holds for one move."""
POOL: int = addresses.EM_MOVES.KEYS.count or 0
"""Turn keys the framework holds for all of a port's own moves."""
SLOTS: int = OWN_MOVES
"""Own moves the framework's registry holds."""
IDS: int = addresses.EM_MOVES.COMBOS.count or 0
"""Enter ids, a byte's: the slots, then the combos."""
COMBOS: int = IDS - SLOTS
"""Combos the framework holds: the enter ids past the slots."""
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
    record and code turn go where the pool already holds that run, anywhere in it, else at its
    end. The capacity check counts these, so a module it passes fits."""

    keys: list[int] = field(default_factory=list)
    samples: list[tuple[int, int]] = field(default_factory=list)
    lunges: list[bytes] = field(default_factory=list)
    turns: list[int] = field(default_factory=list)

    def add(
        self,
        keys: Sequence[int],
        samples: Sequence[tuple[int, int]],
        lunge: bytes | None = None,
        turns: Sequence[int] = (),
    ) -> tuple[int, int, int | None, int]:
        """Register one move's runs; where each starts: keys, samples, the lunge's index (None for
        no lunge), code turn."""
        offsets = (_place(self.keys, keys), _place(self.samples, samples))
        lunge_at = None if lunge is None else _place(self.lunges, [lunge])
        return *offsets, lunge_at, _place(self.turns, turns)


def slots(port_manifest: Manifest) -> dict[str, int]:
    """Each own move's registry slot: sorted by name, numbered from 0, at most `SLOTS` (`problems`
    names the rest)."""
    own = sorted(name for name, move in port_manifest.moves.items() if move.played)
    return {name: slot for slot, name in enumerate(own[:SLOTS])}


def picks(port_manifest: Manifest) -> dict[str, list[tuple[int, int, str]]]:
    """Each picker's arcs, `(lo, hi, variant)` in order: what the splice compiles a pick to."""
    return {
        name: sorted(move.pick)
        for name, move in port_manifest.moves.items()
        if move.pick is not None
    }


def combos(port_manifest: Manifest) -> list[tuple[str, str]]:
    """The (first, then) own-move pairs a manifest's combos are: every `[brain.pairs]` list value
    `[x, y]` whose y is an own move with a slot and whose x is one too, or a picker, whose variants
    are each the first of one (the list names a turn that picks by bearing, then the move). Each
    pair once, in sorted order. The framework holds `COMBOS` (`problems` names the rest); a pair's
    place here is its enter id."""
    if port_manifest.brain is None:
        return []
    own, found = slots(port_manifest), set[tuple[str, str]]()
    for key in port_manifest.brain.pairs:
        names = port_manifest.brain.targets(pair_of(key))
        if len(names) != 2 or not isinstance(names[0], str) or not isinstance(names[1], str):
            continue
        first, then = names
        pick = port_manifest.moves[first].pick if first in port_manifest.moves else None
        for one in {target_name for _, _, target_name in pick} if pick is not None else [first]:
            if one in own and then in own:
                found.add((one, then))
    return sorted(found)


def combo_ids(port_manifest: Manifest) -> dict[tuple[str, str], int]:
    """Every combo with its enter id: `SLOTS` plus its place in `combos`, what the splice enters
    (`enter OWN_MOVE_MAIN id 0`); the framework's table holds no more than `COMBOS`."""
    return {pair: SLOTS + index for index, pair in enumerate(combos(port_manifest)[:COMBOS])}


def combo_id(port_manifest: Manifest, first: str, then: str) -> int | None:
    """The enter id of the combo (first, then); None for a pair that is none or past the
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


def sever_below(port_manifest: Manifest) -> int | None:
    """The HP percent the tail-cut gate holds, from the one part that sets it."""
    return next(
        (part.sever_below for part in port_manifest.parts.values() if part.sever_below is not None),
        None,
    )


def carrier(port_manifest: Manifest, name: str) -> Pair:
    move = port_manifest.moves[name]
    pair = move.carrier if move.carrier is not None else hub(port_manifest.port.host_species)
    if pair is None:
        raise ManifestError(
            f"moves.{name}: no carrier, and none is known for host species "
            f"{port_manifest.port.host_species}: give one"
        )
    return pair


def entry(port_manifest: Manifest, name: str, layout: Layout) -> int:
    """An own move's executor entry: its clip's in `layout`, else its `anim`."""
    move = port_manifest.moves[name]
    if move.clip is None:
        assert move.anim is not None
        return move.anim
    clip_entry = layout.entry(port_manifest.clips[move.clip])
    if clip_entry is None:
        raise ManifestError(f"moves.{name}: clip {move.clip!r} has no executor entry in this build")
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
        out.add(keys, samples, record, turns)
    return out


def motion_problems(move: Move, frames: int | None) -> list[tuple[str, str]]:
    """What the move player cannot carry of an own move's travel, code turn, lunge, aim and fixed
    turn window, as (where under the move, text): travel samples or code-turn values past its
    capacity, its reach or the clip's `frames`; an aim with neither code turn nor window or an
    `aim_out` that is not a byte; a lunge or fixed window outside `[start, stop]` (the clip's end
    for no stop) or with a distance that is not a length."""
    out: list[tuple[str, str]] = []
    end = move.stop or frames
    try:
        steering.samples(move.travel or ())
    except ValueError as err:
        out.append((".travel", str(err)))
    last = move.start + steering.STEP * (len(move.travel or ()) - 1)
    if frames is not None and move.travel and last > frames:
        out.append(
            (
                ".travel",
                f"its {len(move.travel)} samples reach frame {last}, past the clip's {frames}",
            )
        )
    try:
        steering.turn_values(move.code_turn or ())
    except ValueError as err:
        out.append((".code_turn", str(err)))
    last = move.start + steering.STEP * (len(move.code_turn or ()) - 1)
    if frames is not None and move.code_turn and last > frames:
        out.append(
            (
                ".code_turn",
                f"its {len(move.code_turn)} values reach frame {last}, past the clip's {frames}",
            )
        )
    if move.steer.turn == "aim" and not move.code_turn and move.steer.window is None:
        out.append((".steer", "turn = aim needs a code_turn or a window"))
    if not 0 <= move.aim_out <= 0xFF:
        out.append((".aim_out", f"{move.aim_out} is not 0 to 255 AI frames"))
    if (lunge := move.lunge) is not None:
        low, high = lunge.window
        if not 0 <= low < high <= 0xFFFF:
            out.append((".lunge", f"window {lunge.window} is not 0 <= lo < hi"))
        elif low < move.start or (end is not None and high > end):
            out.append((".lunge", f"window {lunge.window} is outside [{move.start}, {end}]"))
        values = (lunge.near, lunge.span, lunge.base, lunge.range)
        if (
            not all(abs(value) <= FLOAT_MAX for value in values)
            or lunge.near < 0
            or lunge.span <= 0
        ):
            out.append((".lunge", "near is 0 or more, span above 0, all of them finite"))
    steer = move.steer
    if steer.turn == "fixed" and steer.window is not None:
        low, high = steer.window
        if low < move.start or (end is not None and high > end):
            out.append((".steer", f"fixed window {steer.window} is outside [{move.start}, {end}]"))
    return out


def problems(
    port_manifest: Manifest, layout: Layout, known: Collection[int] | None = None
) -> list[str]:
    """Every own move or rule the module cannot carry: more own moves than slots, a clip with no
    entry, a start or stop past its clip or an attack outside them (`manifest.span_problems`), an
    attack past its clip or with no record in `known` (the host's, when given), more turn keys,
    travel samples, code-turn values or lunges than the framework holds (`Pools`: a run it holds
    twice is held once), travel or a code turn past the clip, an aim with neither code turn nor
    window, a lunge or fixed turn window outside `[start, stop]`, no carrier; more combos than the
    framework holds, a combo whose first move does not ride the hub; rules on the flinch whose
    moves ride different carriers."""
    out: list[str] = []
    if (slot_count := sum(move.played for move in port_manifest.moves.values())) > SLOTS:
        out.append(f"moves: {slot_count} own moves, the framework holds {SLOTS}")
    for name, move in port_manifest.moves.items():
        if not move.played:
            continue
        where = f"moves.{name}"
        try:
            clip_entry = entry(port_manifest, name, layout)
            carrier(port_manifest, name)
        except ManifestError as err:
            out.append(str(err))
            continue
        frames = layout.frames.get(clip_entry)
        out += [f"{where}{sub}: {text}" for sub, text in span_problems(move, frames)]
        out += [f"{where}{sub}: {text}" for sub, text in motion_problems(move, frames)]
        for attack_index, attack in enumerate(move.attacks):
            if known is not None and attack.id not in known:
                out.append(
                    f"{where}.attack[{attack_index}]: host species "
                    f"{port_manifest.port.host_species} has no "
                    f"attack record {attack.id}"
                )
            if frames is not None and attack.frame >= frames:
                out.append(
                    f"{where}.attack[{attack_index}]: frame {attack.frame} is past the clip's "
                    f"{frames}"
                )
        keys = len(keys_of(curve(port_manifest, name, layout)))
        if keys > KEYS:
            out.append(f"{where}: the clip's turn has {keys} keys, a move holds {KEYS}")
    held = pools(port_manifest, layout)
    if len(held.keys) > POOL:
        out.append(
            f"moves: the own moves' turns need {len(held.keys)} keys, the framework holds {POOL}"
        )
    if len(held.samples) > SAMPLE_POOL:
        out.append(
            f"moves: the own moves' travel needs {len(held.samples)} samples, the framework "
            f"holds {SAMPLE_POOL}"
        )
    if len(held.turns) > TURN_POOL:
        out.append(
            f"moves: the own moves' code turns need {len(held.turns)} values, the framework "
            f"holds {TURN_POOL}"
        )
    if len(held.lunges) > LUNGES:
        out.append(f"moves: {len(held.lunges)} lunges, the framework holds {LUNGES}")
    pairs = combos(port_manifest)
    if len(pairs) > COMBOS:
        out.append(f"moves: {len(pairs)} combos, the framework holds {COMBOS}")
    for first, then in pairs:
        try:
            ride = carrier(port_manifest, first)
        except ManifestError:
            continue  # its move's own problem, above
        if ride != COMBO_HUB:
            out.append(
                f"moves.{first}: the first of combo ({first}, {then}) rides {ride}, a combo's "
                f"first rides the hub {COMBO_HUB}"
            )
    flinch = set()
    try:
        rules = behaviour.compile(port_manifest)
    except ManifestError as err:
        rules = []
        out.append(str(err))
    for rule in rules:
        if rule.event == "flinch" and rule.play in port_manifest.moves:
            try:
                flinch.add(carrier(port_manifest, rule.play))
            except ManifestError:
                pass  # its move's own problem, above
    if len(flinch) > 1:
        out.append(
            f"rule: the moves of the rules on the flinch ride {len(flinch)} carriers; the "
            "reaction replacement enters one"
        )
    return out


def check(port_manifest: Manifest, layout: Layout, known: Collection[int] | None = None) -> None:
    """Raise `ManifestError` with the first of `problems`."""
    found = problems(port_manifest, layout, known)
    if found:
        raise ManifestError(found[0])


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


def _steer(port_manifest: Manifest, name: str, layout: Layout) -> dict[str, Any]:
    steer = port_manifest.moves[name].steer
    out: dict[str, Any] = {"walls": steer.walls}
    if steer.dir:
        out["dir"] = steer.dir
    if steer.turn in ("hunter", "away"):
        out["turn"] = steer.turn
        if steer.rate is not None:
            out["rate"] = steer.rate
        if steer.window is not None:
            out["window"] = list(steer.window)
    elif steer.turn == "fixed":
        out |= {"turn": "fixed", "total": steer.angle}
        out |= (
            {"window": list(steer.window)} if steer.window is not None else {"frames": steer.frames}
        )
    elif steer.turn == "aim":
        out["turn"] = "aim"
        if steer.window is not None:
            out["window"] = list(steer.window)
        if steer.angle is not None:
            out["total"] = steer.angle
    if (keys := curve(port_manifest, name, layout)) is not None:
        out["curve"] = keys
    move = port_manifest.moves[name]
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
    return out


def _own_move(port_manifest: Manifest, name: str, layout: Layout, slot: int) -> dict[str, Any]:
    move = port_manifest.moves[name]
    played_by = action(port_manifest.port.host_species, entry(port_manifest, name, layout))
    out: dict[str, Any] = {"entry": played_by, "slot": slot}
    if move.clip is not None:
        out["clip"] = move.clip
    if move.attacks:
        out["attacks"] = [
            [attack.frame, attack.id, *([attack.end] if attack.end is not None else [])]
            for attack in move.attacks
        ]
    out["carrier"] = list(carrier(port_manifest, name))
    if move.length is not None:
        out["length"] = move.length
    if move.start:
        out["start"] = move.start
    if move.stop:
        out["stop"] = move.stop
    if move.aim_out:
        out["aim_out"] = move.aim_out
    if move.host_attacks:
        out["host_attacks"] = True
    out["steer"] = _steer(port_manifest, name, layout)
    if move.after is not None:
        out["after"] = move.after
    return out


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


def lua(
    port_manifest: Manifest,
    layout: Layout,
    known: Collection[int] | None = None,
    tip: Tip | None = None,
    fatigue: Mapping[str, Any] | None = None,
    charge: Mapping[str, Any] | None = None,
    spawns: int | None = None,
) -> str:
    """The module; `check`s first. `spawns` is the host's attack spawner (`spawner`)."""
    check(port_manifest, layout, known)
    src = (
        f"ports/{port_manifest.path.name}"
        if port_manifest.path is not None
        else f"the {port_manifest.port.name} manifest"
    )
    out = [
        f"-- {module_name(port_manifest)}, GENERATED by mhfu-port from {src}: its moves and rules "
        "as",
        "-- mhfu_port's P.define reads them; an own move (entry, no main) as mhfu.move_play takes",
        "-- it, from the same build as the clips module. Do not edit: rebuild.",
        "return {",
        "  moves = {",
    ]
    slot_of = slots(port_manifest)
    for name, move in port_manifest.moves.items():
        if move.picker:
            continue
        body = (
            _own_move(port_manifest, name, layout, slot_of[name]) if move.own else pair_move(move)
        )
        if "attacks" in body and spawns is not None:
            body["spawner"] = spawns
        out.append(f"    {lua_key(name)} = {lua_value(body)},")
    out += ["  },"]
    if pairs := combos(port_manifest)[:COMBOS]:
        listed = [[SLOTS + slot, first, then] for slot, (first, then) in enumerate(pairs)]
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
    if (pct := sever_below(port_manifest)) is not None:
        out.append(f"  sever_below = {pct},")
    if not port_manifest.behaviour.natural_rage:
        out.append("  natural_rage = false,")
    if tip is not None:
        out.append(f"  tip = {lua_value(tip.pairs)},")
    if fatigue is not None:
        out.append(f"  fatigue = {lua_value(fatigue)},")
    if charge is not None:
        out.append(f"  charge = {lua_value(charge)},")
    out += ["}", ""]
    text = "\n".join(out)
    build = zlib.crc32(text.encode("utf-8")) & 0x7FFF_FFFF or 1
    return text.replace("return {\n", f"return {{\n  build = 0x{build:08X},\n", 1)
