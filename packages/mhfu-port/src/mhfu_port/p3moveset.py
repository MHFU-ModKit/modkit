# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""An MHP3rd big monster's move table, read from its em overlay.

    ms = Moveset(Overlay.from_path(".../file_05246.bin"))   # em058m0
    ms.pairs[1, 4]      # Pair: the handler, the clip ids it plays, the pairs it enters
    ms.translator       # (main, sub) -> the pairs the species' vt+0x88 can rewrite it to

The action tick (vt+0x84) switches on MAIN, a dispatcher per main on SUB, and a handler plays
clips through the executor and the record, walk, turn and reaction helpers. A clip id is
`stream * 100 + slot`, the `source` of a port manifest's clip.
"""

from __future__ import annotations

import struct
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Literal, NamedTuple

from mhfu.em.moveset import Cell, Site, Walker, known, loads
from mhfu.memory import Unmapped
from mhfu.mips import (
    CALL_CLOBBERS,
    EQUALITY_BRANCHES,
    IMMEDIATE_OPS,
    REGISTER_OPS,
    SHIFT_OPS,
    SIGN_BRANCHES,
    WORD_MASK,
    ZERO_BRANCHES,
    Code,
    Gpr,
    Register,
    Switch,
    move_source,
    signed,
)
from mhfu.overlay import Overlay
from rabbitizer import InstrId, Instruction

__all__ = [
    "ACT_SET",
    "ATTACK",
    "ATTACK0",
    "Attack",
    "END",
    "ENTER",
    "EXECUTOR",
    "MAIN",
    "Moveset",
    "PLAYERS",
    "Pair",
    "Pairs",
    "REACTIONS",
    "RECORDS",
    "SPECIES",
    "SUB",
    "Stance",
]

SPECIES = 0x62
"""ENTITY.species: the monster's id, which an overlay several monsters share goes by."""
MAIN = 0x18C
"""ENTITY.main: the action's main state; ACT_SET alone writes it."""
SUB = 0x18D
"""ENTITY.sub: the action's sub state."""
VT_TICK = 0x84
"""The species vtable slot of the action tick: a switch on MAIN."""
VT_TRANSLATE = 0x88
"""The slot of the translator, `f(entity, u8 *main, u8 *sub)`; ACT_SET repeats it until stable."""
VT_QUERY = 0x9C
"""The slot of what the AI script's `switch_query` asks, `f(entity, arg)`."""
PLAIN = (0x09C9C290,)  # noaddr: (entity) 1 where bit 0x80 of the ground's flags is set
"""The engine's tests a `switch_query` goes by that hold 0 in a plain fight."""
VT_SLOTS = range(0, 0x130, 4)
"""The vtable slots whose calls a dispatch walk records."""

EXECUTOR = 0x09CAC684  # noaddr: play_clip(entity, id, a2, a3), a tail call into CLIP_CORE
CLIP_CORE = 0x09CAB32C  # noaddr: the clip start every player ends in
PLAYERS = (
    EXECUTOR,
    0x09CAC554,  # noaddr: play_clip(entity, id, a2, a3) behind a check of the entity
    0x09CAC5E4,  # noaddr: the same, taking t0
    CLIP_CORE,
)
"""Calls that start the clip `a1`."""


class Records(NamedTuple):
    """A helper that plays clip descriptors from a record its argument points at."""

    arg: int
    """Which of ARGS holds the record."""
    offsets: tuple[int, ...]
    """Where in the record a descriptor, `{u16 clip, u16, u32, u32, u32}`, starts."""


RECORDS = {
    0x09CABAE4: Records(0, (0x10,)),  # noaddr: (entity, rec) plays one clip
    0x09CAB55C: Records(1, (0x00, 0x10, 0x20)),  # noaddr: walk (entity, flag, rec)
    0x09CAC330: Records(0, (0x10, 0x20, 0x30, 0x40)),  # noaddr: turn (entity, rec, ...)
    0x09CABFC4: Records(0, (0x10, 0x20, 0x30, 0x40)),  # noaddr: turn, a variant
    0x09CABB84: Records(0, (0x10, 0x20, 0x30, 0x40)),  # noaddr: turn, the part both share
}
DESCRIPTOR = struct.Struct("<HHIII")
"""A clip descriptor: the executor id first."""
REACTIONS = (
    0x09C7E378,  # noaddr: (entity, step list, flag, sub) plays a reaction
    0x09C7E384,  # noaddr: the same, a variant
)
STEP = 8
"""A reaction step list's row: `{u8 op, ..., u32 arg}`."""
STEPS = 64
"""Rows read from a step list before giving up on its end."""
STEP_PLAY = frozenset([0, 1, 2])
"""Ops whose arg points at a descriptor to play."""
STEP_END = frozenset([0xFE, 0xFF])
"""Ops that end a step list."""

ACT_SET = 0x09CA9FD4  # noaddr: act_set(entity, main, sub, mode): enter a pair, yields
ENTER = (
    ACT_SET,
    0x09CAA6B8,  # noaddr: act_set wrappers, mode 0
    0x09CAAB18,  # noaddr: mode 1
    0x09CAAB98,  # noaddr: mode 1
    0x09CAAC24,  # noaddr: mode 1
    0x09CAA798,  # noaddr: mode 2
    0x09CAA664,  # noaddr: mode 3
    0x09CAA718,  # noaddr: mode 5
    0x09CAAC84,  # noaddr: mode 5
    0x09CAAD94,  # noaddr: mode 0
    0x09CAAD18,  # noaddr: mode 5
)
"""Calls `f(entity, main, sub)` that enter a pair."""
END = {
    0x09CAA818: ((0, 9),),  # noaddr: the move is over, back to a rest pair
    0x09CAA87C: ((0, 8),),  # noaddr
    0x09CAA8E0: ((0, 7),),  # noaddr
    0x09CAA928: ((0, 6),),  # noaddr
    0x09CAA970: ((0, 4), (0, 5)),  # noaddr
    0x09CAAA04: ((0, 3),),  # noaddr
    0x09CAAA58: ((0, 0), (0, 1)),  # noaddr
}
"""Move-end helpers, each entering the pairs it can leave the monster in."""
RESTS = frozenset(pair for pairs in END.values() for pair in pairs)
"""The pairs a move that is over ends in."""
ATTACK = 0x09C97F04  # noaddr: (entity, slot, record, flags) spawns an attack from a 28-byte row
ATTACK0 = 0x09C9811C  # noaddr: the same with flags 0

PLAY, RECORD, REACT, ENTERS, ENDS, ATTACKS = "play", "record", "react", "enter", "end", "attack"
ATTACKS0 = "attack0"
WATCH = {
    **dict.fromkeys(PLAYERS, PLAY),
    **dict.fromkeys(RECORDS, RECORD),
    **dict.fromkeys(REACTIONS, REACT),
    **dict.fromkeys(ENTER, ENTERS),
    **dict.fromkeys(END, ENDS),
    ATTACK: ATTACKS,
    ATTACK0: ATTACKS0,
}
"""What a pair walk records, by call target."""
ARGS = (Gpr.a1, Gpr.a2, Gpr.a3, Gpr.t0)
"""The registers a walk reads at a call."""

CASE_SETUP = 8
"""Instructions from a case label to the call it makes."""
VARIANTS, PHASES = 2, 3
"""A handler's constant id table: a row of PHASES ids per variant."""
SUBS = 256
"""Sub values tried for each main."""
MAX_PATHS, MAX_STEPS = 64, 400
"""Bounds on one translator evaluation."""

Pairs = tuple[int, int]
"""(main, sub): what act_set takes."""
Kind = Literal["move", "reaction"]


class Attack(NamedTuple):
    """An attack object a handler spawns; None where the argument is not a literal."""

    slot: int | None
    record: int | None
    """The row of the species' attack table (28 bytes each)."""
    flags: int | None


class Stance(NamedTuple):
    """The entity byte that says how a species stands, as its script asks (`Moveset.stance`)."""

    cell: Cell
    values: dict[int, int]
    """The byte for each answer, a new monster's 0 first."""


@dataclass(frozen=True)
class Pair:
    """A (main, sub) and what entering it does."""

    main: int
    sub: int
    handler: int | None
    """The function that runs it; the dispatcher's case label where the case runs inline."""
    clips: tuple[int, ...]
    """Executor ids it can play, from literals, descriptor records and reaction step lists.

    Id 0 is the empty descriptor and is left out."""
    computed: bool
    """Some play takes an id this walk cannot resolve."""
    kind: Kind
    """`reaction` where a step list plays the clips."""
    attacks: tuple[Attack, ...]
    """The attack objects it can spawn."""
    next: tuple[Pairs, ...]
    """The pairs it enters with literal arguments, its end helpers' rest pairs included."""
    sites: frozenset[int] = field(default_factory=frozenset)
    """The play calls it reaches."""
    entry: tuple[int | None, ...] = ()
    """The literal a1 to t0 of the call into the handler; a variant rides there."""


class _Route(NamedTuple):
    """How the tick reaches one (main, sub): the dispatchers it passes through."""

    chain: tuple[int, ...]
    """The dispatch functions below the tick, outermost first."""
    entry: tuple[int | None, ...]
    """The literal a1 to t0 of the call into the last of them; a variant rides there."""
    shape: tuple[frozenset[tuple[str, int | None]], ...]
    """The calls made at each level, as (kind, callee)."""
    quiet: bool
    """The last level makes no call."""


@dataclass
class _Found:
    """What one pair's walk reached."""

    clips: set[int] = field(default_factory=set)
    reactions: set[int] = field(default_factory=set)
    computed: bool = False
    next: set[Pairs] = field(default_factory=set)
    attacks: dict[Attack, None] = field(default_factory=dict)
    sites: set[int] = field(default_factory=set)


class Moveset:
    """The move table of one MHP3rd em overlay."""

    def __init__(self, ovl: Overlay, species: int | None = None) -> None:
        """`species` is the monster's id: without it, the moves of all that share the overlay."""
        self.ovl = ovl
        self.facts: dict[Cell, int] = {} if species is None else {(SPECIES, 1): species}
        """The entity's cells a walk knows, whatever the pair."""
        self.code = Code(ovl, ovl.text)

    # --- the tick and the species vtable ---

    @cached_property
    def _calls(self) -> dict[int, int]:
        """The callee of each call site whose callee is known."""
        return {call.site: call.target for call in self.code.calls if call.target is not None}

    def callee(self, site: int) -> int | None:
        """The function the call at `site` goes to, None where it is not a literal."""
        return self._calls.get(site)

    def _dispatcher(self, label: int) -> int | None:
        """The overlay function the case at `label` calls."""
        for case in range(CASE_SETUP):
            if (target := self._calls.get(label + 4 * case)) is not None:
                return target if target in self.code.text else None
        return None

    def _switch_on_sub(self, function: int) -> Switch | None:
        where = self.code.function(function)
        found = sorted(
            (switch for switch in self.code.switches.values() if switch.jump_address in where),
            key=_jr,
        )
        return next((switch for switch in found if loads(switch.operand, SUB)), None)

    @cached_property
    def tick(self) -> Switch | None:
        """The switch on MAIN whose cases reach the most switches on SUB."""
        best, most = None, -1
        for switch in sorted(self.code.switches.values(), key=_jr):
            if not loads(switch.operand, MAIN):
                continue
            fan = sum(
                1
                for label in switch.targets
                if (dispatcher := self._dispatcher(label)) is not None
                and self._switch_on_sub(dispatcher)
            )
            if fan > most:
                best, most = switch, fan
        return best

    @cached_property
    def _vtable(self) -> tuple[int | None, int | None]:
        """(species vtable, action tick function): the vtable holding the tick at VT_TICK.

        The tick often starts right at its load of MAIN, which no call or prologue marks as an
        entry, so that address is tried after the function's start."""
        if self.tick is None or self.tick.operand is None:
            return None, None
        operand_address, initialised = self.tick.operand.vram, self.ovl.initialised
        words = struct.unpack(
            f"<{len(initialised) // 4}I",
            self.ovl.read(initialised.start, len(initialised) // 4 * 4),
        )
        for entry in (self.code.function(operand_address).start, operand_address):
            for index, word in enumerate(words):
                address = initialised.start + 4 * index
                if word == entry and address - VT_TICK >= initialised.start:
                    if self.ovl.u32(address - VT_TICK) in self.ovl.text:
                        return address - VT_TICK, entry
        return None, operand_address

    @property
    def vtable(self) -> int | None:
        """The species vtable, None where no vtable holds the tick."""
        return self._vtable[0]

    @property
    def tick_entry(self) -> int | None:
        """The action tick function."""
        return self._vtable[1]

    @property
    def main_count(self) -> int:
        """How many MAIN values the tick switches on."""
        return 0 if self.tick is None else self.tick.first + len(self.tick.targets)

    # --- the translator ---

    @cached_property
    def translator(self) -> dict[Pairs, frozenset[Pairs]]:
        """What the species translator can leave in place of each pair it rewrites.

        Run for every main the tick switches on and every sub, along every path an unknown (an
        entity cell, a call's result) forks. A pair it leaves alone is not listed; one it rewrites
        only in some state is among its own destinations. A rewrite every pair of a main gets (a
        state override) is listed like the rest."""
        vtable = self.vtable
        if vtable is None or (function := self.ovl.u32(vtable + VT_TRANSLATE)) not in self.ovl.text:
            return {}
        run = _Translator(self.code, function, self.facts)
        out = {}
        for main in range(self.main_count):
            for sub in range(SUBS):
                if (into := run(main, sub)) - {(main, sub)}:
                    out[main, sub] = into
        return out

    def stance(self, arg: int) -> Stance | None:
        """What the script's `switch_query arg` goes by; None where that is not one byte."""
        return self._query(arg) if self._query else None

    def usual(self, arg: int) -> int | None:
        """What `switch_query arg` answers in a plain fight; None where that is not one answer."""
        return self._query.usual(arg) if self._query else None

    @cached_property
    def _query(self) -> _Query | None:
        vtable = self.vtable
        if vtable is None or (function := self.ovl.u32(vtable + VT_QUERY)) not in self.ovl.text:
            return None
        return _Query(self.code, function, self.facts)

    # --- the pairs ---

    @cached_property
    def _structure(self) -> Walker:
        """Records every call a path makes, to see the dispatch shape."""
        entries = dict.fromkeys((function.start for function in self.code.functions), "fn")
        outside = dict.fromkeys(
            (
                call.target
                for call in self.code.calls
                if call.target and call.target not in self.code.text
            ),
            "ext",
        )
        methods = {slot: f"vt+{slot:#x}" for slot in VT_SLOTS}
        return Walker(
            self.code, {**outside, **entries}, methods=methods, depth=0, guards=False, args=ARGS
        )

    @cached_property
    def _clips(self) -> Walker:
        return Walker(self.code, WATCH, depth=3, guards=False, args=ARGS)

    def _route(self, tick: int, main: int, sub: int) -> _Route:
        """Follow the tick's one call out of each level (later ones only by a tail call)."""
        facts = {**self.facts, **known({MAIN: main, SUB: sub})}
        chain: list[int] = []
        entry: tuple[int | None, ...] = ()
        shape = []
        cur = tick
        while True:
            sites = self._structure.run(cur, facts=facts)
            shape.append(frozenset((site.kind, self._calls.get(site.site)) for site in sites))
            onward: dict[int, tuple[int | None, ...]] = {}
            for site in sites:
                ins = self.code.instruction_at(site.site)
                if not ins.isJumpWithAddress():
                    continue
                target = ins.getInstrIndexAsVram()
                if target in self.code.text and target not in self.code.function(tick):
                    if cur == tick or ins.uniqueId == InstrId.cpu_j:
                        onward.setdefault(target, site.args)
            if len(onward) != 1 or (cur := next(iter(onward))) in chain:
                return _Route(tuple(chain), entry, tuple(shape), not sites)
            chain.append(cur)
            entry = onward[cur]

    @cached_property
    def _rows(self) -> dict[Pairs, Pair]:
        """The pairs the tick dispatches to a handler of their own, without the translator's.

        A sub the switch has no case for takes the default, the shape most subs of a main share;
        the rest are pairs."""
        tick = self.tick_entry
        if tick is None:
            return {}
        out = {}
        for main in range(self.main_count):
            routes = [self._route(tick, main, sub) for sub in range(SUBS)]
            default = Counter((route.chain, route.shape) for route in routes).most_common(1)[0][0]
            own = [sub for sub, route in enumerate(routes) if (route.chain, route.shape) != default]
            firsts = {routes[sub].chain[0] for sub in own if routes[sub].chain}
            for sub in own:
                route = routes[sub]
                if not route.chain and route.quiet:
                    continue
                handler: int | None = None
                if len(route.chain) >= 2 or (len(route.chain) == 1 and len(firsts) > 1):
                    handler = route.chain[-1]
                elif route.chain:
                    handler = self._case(route.chain[0], sub)
                sites = self._clips.run(tick, facts={**self.facts, **known({MAIN: main, SUB: sub})})
                out[main, sub] = _pair(
                    main, sub, handler, self._read(sites, route.entry), route.entry
                )
        return out

    def _case(self, dispatcher: int, sub: int) -> int | None:
        """The label of `sub` in a dispatcher's switch on SUB."""
        switch = self._switch_on_sub(dispatcher)
        case = sub - switch.first if switch is not None else -1
        return (
            switch.targets[case] if switch is not None and 0 <= case < len(switch.targets) else None
        )

    @cached_property
    def pairs(self) -> dict[Pairs, Pair]:
        """The pairs the tick dispatches, and each pair without a handler that the translator
        rewrites, which takes its destination's handler and clips. A rewrite most of a main's subs
        share is that main's override, not an alias: no rows. Sorted by (main, sub)."""
        rows = dict(self._rows)
        rewrites = {src: dests - {src} for src, dests in self.translator.items()}
        reach = Counter((src[0], dests) for src, dests in rewrites.items())
        for src, dests in rewrites.items():
            into = [rows[destination] for destination in sorted(dests) if destination in rows]
            if src not in rows and into and reach[src[0], dests] * 2 <= SUBS:
                rows[src] = _alias(src, into)
        return dict(sorted(rows.items()))

    @cached_property
    def sites(self) -> frozenset[int]:
        """Every call in the overlay that plays a clip."""
        plays = {*PLAYERS, *RECORDS, *REACTIONS}
        return frozenset(call.site for call in self.code.calls if call.target in plays)

    @property
    def orphans(self) -> frozenset[int]:
        """The play calls no pair's handler reaches."""
        return self.sites - frozenset().union(*(pair.sites for pair in self._rows.values()))

    # --- what a walk found ---

    def _read(self, sites: Iterable[Site], entry: tuple[int | None, ...]) -> _Found:
        """Sort a pair walk's calls into clips, reactions, attacks and the pairs entered."""
        found = _Found()
        for site in sites:
            args = site.args
            if site.kind == PLAY:
                found.sites.add(site.site)
                if args[0] is not None:
                    found.clips.add(args[0])
                elif (ids := self.table_ids(site.site, entry)) is not None:
                    found.clips.update(ids)
                else:
                    found.computed = True
            elif site.kind == RECORD:
                helper = RECORDS[self._calls[site.site]]
                ids = self.descriptors(args[helper.arg], helper.offsets)
                found.sites.add(site.site)
                if ids is None:
                    found.computed = True
                else:
                    found.clips.update(ids)
            elif site.kind == REACT:
                found.sites.add(site.site)
                if args[0] is None or args[0] not in self.ovl.initialised:
                    found.computed = True
                else:
                    found.reactions.update(self.steps(args[0]))
            elif site.kind == ATTACKS:
                found.attacks[Attack(*args[:3])] = None
            elif site.kind == ATTACKS0:
                found.attacks[Attack(args[0], args[1], 0)] = None
            elif site.kind == ENTERS:
                if args[0] is not None and args[1] is not None:
                    found.next.add((args[0], args[1]))
            elif site.kind == ENDS:
                found.next.update(END[self._calls[site.site]])
        return found

    def descriptors(self, rec: int | None, offsets: tuple[int, ...]) -> list[int] | None:
        """The clip ids of the descriptors at `offsets` of the record at `rec`; None if the
        record is not a literal."""
        if rec is None or rec not in self.ovl.initialised:
            return None
        found = (DESCRIPTOR.unpack(self.ovl.read(rec + off, DESCRIPTOR.size)) for off in offsets)
        return [entry[0] for entry in found if any(entry)]

    def steps(self, table: int) -> list[int]:
        """The clip ids a reaction step list plays, up to its end step."""
        ids = []
        for step in range(STEPS):
            address = table + STEP * step
            opcode = self.ovl.u8(address)
            arg = self.ovl.u32(address + 4)
            if opcode in STEP_END:
                break
            if opcode in STEP_PLAY and arg in self.ovl.initialised:
                ids.append(self.ovl.u16(arg))
        return ids

    def table_ids(self, site: int, entry: tuple[int | None, ...]) -> list[int] | None:
        """The ids of a play whose id is a byte of the constant table its handler copies to its
        stack at entry, indexed `variant * PHASES + phase`: the variant's row, or the whole table
        where the call into the handler passes none."""
        if not _loaded(self.code, site, Gpr.a1):
            return None
        function = self.code.function(site)
        for ins in self.code.span(range(function.start, function.start + 4 * 24)):
            if ins.uniqueId != InstrId.cpu_lw or ins.rs == Gpr.sp:
                continue
            base = self.code.constant(ins.vram, ins.rs)
            spills = [
                instruction
                for instruction in self.code.span(range(ins.vram, ins.vram + 4 * 12))
                if instruction.doesStore()
                and instruction.rs == Gpr.sp
                and instruction.getProcessedImmediate() == 0
            ]
            if base is None or not spills:
                continue
            table = self.ovl.read(
                (base + ins.getProcessedImmediate()) & WORD_MASK, VARIANTS * PHASES
            )
            variant = entry[0] if entry else None
            if variant is not None and variant < VARIANTS:
                return list(table[variant * PHASES : (variant + 1) * PHASES])
            return list(table)
        return None


def _jr(switch: Switch) -> int:
    return switch.jump_address


def _loaded(code: Code, site: int, reg: Register) -> bool:
    """`reg` at `site` is a load, possibly masked or moved on the way."""
    for _ in range(8):
        ins = code.source(site, reg)
        if ins is None or ins.doesLink():
            return False
        if ins.doesLoad():
            return True
        if ins.uniqueId == InstrId.cpu_andi or (
            ins.uniqueId == InstrId.cpu_addiu and ins.getProcessedImmediate() == 0
        ):
            reg, site = ins.rs, ins.vram
        elif (moved := move_source(ins)) is not None:
            reg, site = moved, ins.vram
        else:
            return False
    return False


def _pair(
    main: int, sub: int, handler: int | None, found: _Found, entry: tuple[int | None, ...]
) -> Pair:
    return Pair(
        main,
        sub,
        handler,
        tuple(sorted((found.clips | found.reactions) - {0})),
        found.computed,
        "reaction" if found.reactions else "move",
        tuple(found.attacks),
        tuple(sorted(found.next)),
        frozenset(found.sites),
        entry,
    )


def _alias(src: Pairs, into: list[Pair]) -> Pair:
    """The pair `src` stands for when the translator rewrites it into one of `into`."""
    first = into[0]
    return Pair(
        *src,
        first.handler if len({pair.handler for pair in into}) == 1 else None,
        tuple(sorted({clip for pair in into for clip in pair.clips})),
        any(pair.computed for pair in into),
        "reaction" if any(pair.kind == "reaction" for pair in into) else "move",
        tuple(dict.fromkeys(attack for pair in into for attack in pair.attacks)),
        tuple(sorted({next_pair for pair in into for next_pair in pair.next})),
        frozenset().union(*(pair.sites for pair in into)),
        first.entry if len({pair.entry for pair in into}) == 1 else (),
    )


# --- the translator, run on one pair ---


class _Sym:
    """A value the translator reads and this run does not know."""


_Value = int | _Sym
_AT_MAIN, _AT_SUB, _AT_ENTITY = 0x1000, 0x1004, 0x2000
"""Where the run puts the two bytes the translator gets pointers to, and the entity."""
_ENTITY = range(_AT_ENTITY, 2 * _AT_ENTITY)
"""The addresses of the entity's own cells there."""


@dataclass
class _State:
    pc: int
    regs: dict[Register, _Value]
    cells: dict[int, _Value]
    seen: set[int] = field(default_factory=set)

    def fork(self, pc: int) -> _State:
        return _State(pc, dict(self.regs), dict(self.cells), set(self.seen))

    def get(self, reg: Register) -> _Value:
        if reg == Gpr.zero:
            return 0
        return self.regs.setdefault(reg, _Sym())

    def learn(self, sym: _Sym, value: int) -> None:
        """A branch showed the unknown `sym` equals `value`."""
        for reg in [register for register, value in self.regs.items() if value is sym]:
            self.regs[reg] = value
        for cell_address in [cell for cell, value in self.cells.items() if value is sym]:
            self.cells[cell_address] = value


class _Interpreter:
    """A species function `f(entity, ...)` interpreted along every path.

    It knows the entity's bytes in `facts` and what it computes from literals; other entity cells
    and call results are unknown, a branch on one forks, and the equal side learns its value. A pc
    runs once per path."""

    def __init__(self, code: Code, function: int, facts: Mapping[Cell, int] | None = None) -> None:
        self.code, self.function = code, function
        self.cells = {_AT_ENTITY + offset: value for (offset, _), value in (facts or {}).items()}

    def _ends(self, args: dict[Register, _Value], cells: dict[int, _Value]) -> Iterator[_State]:
        """Where each path ends."""
        start = _State(self.function, {Gpr.a0: _AT_ENTITY, **args}, {**self.cells, **cells})
        work, paths = [start], 0
        while work and paths < MAX_PATHS:
            paths += 1
            state = work.pop()
            self._walk(state, work)
            yield state

    def _walk(self, state: _State, work: list[_State]) -> None:
        text = self.code.text
        while state.pc in text and state.pc not in state.seen and len(state.seen) < MAX_STEPS:
            state.seen.add(state.pc)
            ins = self.code.instruction_at(state.pc)
            if not ins.hasDelaySlot():
                self._exec(ins, state)
                state.pc += 4
                continue
            slot = self.code.instruction_at(state.pc + 4)
            if ins.isBranch():
                self._branch(ins, slot, state, work)
            elif ins.isReturn():
                self._exec(slot, state)
                return
            elif ins.isJumpWithAddress():
                target = ins.getInstrIndexAsVram()
                self._exec(slot, state)
                if ins.doesLink():
                    self._call(state, target)
                    state.pc += 8
                elif target in self.code.function(self.function):
                    state.pc = target
                else:
                    return
            else:
                where = state.get(ins.rs)
                self._exec(slot, state)
                if ins.doesLink():
                    self._call(state, where)
                    state.pc += 8
                elif isinstance(where, int):
                    state.pc = where
                else:
                    return

    def _call(self, state: _State, function: _Value) -> None:
        for reg in CALL_CLOBBERS:
            state.regs.pop(reg, None)

    def _branch(
        self, ins: Instruction, slot: Instruction, state: _State, work: list[_State]
    ) -> None:
        target = ins.getBranchVramGeneric()
        if ins.isUnconditionalBranch():
            self._exec(slot, state)
            state.pc = target
            return
        taken, learn_taken, learn_fell = self._cond(ins, state)
        likely = ins.isBranchLikely()
        if taken is not None:
            if taken or not likely:
                self._exec(slot, state)
            state.pc = target if taken else state.pc + 8
            return
        side = state.fork(target)
        if learn_taken:
            side.learn(*learn_taken)
        if learn_fell:
            state.learn(*learn_fell)
        self._exec(slot, side)
        work.append(side)
        if not likely:
            self._exec(slot, state)
        state.pc += 8

    def _cond(
        self, ins: Instruction, state: _State
    ) -> tuple[bool | None, tuple[_Sym, int] | None, tuple[_Sym, int] | None]:
        """(whether it is taken, if known; what the taken side learns; what the other learns)."""
        unique_id = ins.uniqueId
        if unique_id in EQUALITY_BRANCHES:
            x = state.get(ins.rs)
            y = 0 if unique_id in ZERO_BRANCHES else state.get(ins.rt)
            if isinstance(x, int) and isinstance(y, int):
                return (x == y) == EQUALITY_BRANCHES[unique_id], None, None
            sym, lit = (x, y) if isinstance(x, _Sym) else (y, x)
            fact = (sym, lit) if isinstance(sym, _Sym) and isinstance(lit, int) else None
            return (None, fact, None) if EQUALITY_BRANCHES[unique_id] else (None, None, fact)
        if unique_id in SIGN_BRANCHES and isinstance(x := state.get(ins.rs), int):
            return SIGN_BRANCHES[unique_id][0](signed(x)), None, None
        return None, None, None

    def _exec(self, ins: Instruction, state: _State) -> None:
        """One non-control instruction; what it writes that is not known becomes unknown."""
        if ins.isNop():
            return
        if ins.doesStore():
            base = state.get(ins.rs)
            if ins.uniqueId == InstrId.cpu_sb and isinstance(base, int):
                address = (base + ins.getProcessedImmediate()) & WORD_MASK
                if address in state.cells:
                    value = state.get(ins.rt)
                    state.cells[address] = value & 0xFF if isinstance(value, int) else value
            return
        dest = ins.getDestinationGpr()
        if dest is not None and dest != Gpr.zero:
            state.regs[dest] = self._value(ins, state)

    def _value(self, ins: Instruction, state: _State) -> _Value:
        unique_id = ins.uniqueId
        if ins.doesLoad():
            base = state.get(ins.rs)
            if isinstance(base, int):
                address = (base + ins.getProcessedImmediate()) & WORD_MASK
                if unique_id in (InstrId.cpu_lbu, InstrId.cpu_lb) and address in state.cells:
                    return state.cells[address]
                if unique_id == InstrId.cpu_lw:
                    try:
                        return self.code.mem.u32(address)
                    except Unmapped:
                        pass
            return _Sym()
        if (moved := move_source(ins)) is not None:
            return state.get(moved)
        if unique_id == InstrId.cpu_lui:
            return (ins.getProcessedImmediate() << 16) & WORD_MASK
        if unique_id in IMMEDIATE_OPS and isinstance(x := state.get(ins.rs), int):
            return IMMEDIATE_OPS[unique_id](x, ins.getProcessedImmediate()) & WORD_MASK
        if unique_id in REGISTER_OPS:
            x, y = state.get(ins.rs), state.get(ins.rt)
            if isinstance(x, int) and isinstance(y, int):
                return REGISTER_OPS[unique_id](x, y) & WORD_MASK
        if unique_id in SHIFT_OPS and isinstance(x := state.get(ins.rt), int):
            return SHIFT_OPS[unique_id](x, ins.sa) & WORD_MASK
        return _Sym()


class _Translator(_Interpreter):
    """The species translator, `f(entity, u8 *main, u8 *sub)`, run on one pair."""

    def __call__(self, main: int, sub: int) -> frozenset[Pairs]:
        """The (main, sub) pairs the translator can end with for this input."""
        out: set[Pairs] = set()
        ends = self._ends({Gpr.a1: _AT_MAIN, Gpr.a2: _AT_SUB}, {_AT_MAIN: main, _AT_SUB: sub})
        for state in ends:
            if isinstance(main_value := state.cells[_AT_MAIN], int) and isinstance(
                sub_value := state.cells[_AT_SUB], int
            ):
                out.add((main_value, sub_value))
        return frozenset(out)


class _Query(_Interpreter):
    """What the script's `switch_query` asks, `f(entity, arg)`; it tells the entity's bytes it
    reads apart."""

    def __call__(self, arg: int) -> Stance | None:
        """The one byte the answer goes by, and its value for each; None for any other question."""
        told = {}
        for state in self._ends({Gpr.a1: arg}, {}):
            read = {cell: value for cell, value in state.cells.items() if cell not in self.cells}
            answer = state.regs.get(Gpr.v0)
            if len(read) != 1 or not isinstance(answer, int) or answer in told:
                return None
            ((cell, value),) = read.items()
            told[answer] = cell - _AT_ENTITY, value if isinstance(value, int) else None
        known_values = [value for _, value in told.values()]
        if len(told) < 2 or len({cell for cell, _ in told.values()}) > 1 or 0 in known_values:
            return None
        values = {answer: value or 0 for answer, (_, value) in told.items()}
        if len(set(values.values())) < len(values):
            return None
        ((offset, _), *_) = told.values()
        return Stance((offset, 1), dict(sorted(values.items(), key=lambda one: one[1])))

    def usual(self, arg: int) -> int | None:
        """The answer in a plain fight; None where it goes by the monster's own state."""
        answers = {state.regs.get(Gpr.v0) for state in self._ends({Gpr.a1: arg}, {})}
        answer = answers.pop() if len(answers) == 1 else None
        return answer if isinstance(answer, int) else None

    def _call(self, state: _State, function: _Value) -> None:
        super()._call(state, function)
        if function in PLAIN:
            state.regs[Gpr.v0] = 0

    def _value(self, ins: Instruction, state: _State) -> _Value:
        reads = ins.uniqueId in (InstrId.cpu_lbu, InstrId.cpu_lb)
        if reads and isinstance(base := state.get(ins.rs), int):
            address = (base + ins.getProcessedImmediate()) & WORD_MASK
            if address in _ENTITY:
                return state.cells.setdefault(address, _Sym())
        return super()._value(ins, state)
