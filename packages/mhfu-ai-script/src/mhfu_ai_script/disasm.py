# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A big monster's AI script, disassembled: the bytecode AI_SCRIPT interprets, found through the
header each species row points at.

    import mhfu_ai_script as script
    sc = script.Scripts(game, 75)         # an em overlay and the species table in game_task
    sc.variants()                         # {header address: the map types that use it}
    lst = sc.disassemble(variant=0)       # every routine the header reaches
    lst.routines[entry].insns             # Insn(pc, op, sub, raw, args, depth, succ, refs)
    lst.stats()                           # counts by kind and opcode, enter pairs, conditions
    print(lst.text())                     # the listing
    script.decode(read, entry)            # one routine, from any byte reader

The header is a list of pointer fields, each a routine list: base, calls, interrupts by bit,
loop bodies. Routines are not found by sweeping, since data tables sit among them: each is followed
from its entry through the structured control flow (if, switch, repeat, weighted branch) and ends
where every path ends in a goto or an `end`. OPCODES is the one table of lengths, the ones the
game's own skipper (SCRIPT_SKIP) steps by.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property, partial

from mhfu import addresses
from mhfu.files import GAME_TASK, SPECIES_ROWS, Extracted, em_label
from mhfu.memory import Memory, Space, Unmapped
from mhfu.overlay import Overlay

from mhfu_ai_script.opcodes import (
    CLOSE,
    END_KINDS,
    FIRST_DEEP,
    OPCODES,
    Flow,
    Opcode,
    Ref,
    Shape,
    operands,
    slot,
)

__all__ = [
    "SCAN_LIMIT",
    "SENTINEL",
    "VARIANTS",
    "BadScript",
    "Header",
    "Insn",
    "Listing",
    "Problem",
    "Reader",
    "Routine",
    "Scan",
    "Scripts",
    "Source",
    "Stats",
    "decode",
    "disassemble",
    "fetch",
    "length",
    "markers",
    "merge",
    "op_at",
    "sweep",
]

Reader = Callable[[int], int]
"""The byte at an address."""

VARIANTS: int = addresses.SCRIPT_HEADERS.count or 0
"""Headers per species row: one per map type."""
SCAN_LIMIT = 100_000
"""Instructions a scan for the end of a block steps before it is taken for a runaway."""
SENTINEL = 0x95
"""The byte a scan for the end of a block stops on; no script holds it."""
_MAX_FIELDS = 64
_MIN_ROUTINES = 5
"""Fewer routines than this is not a species' script."""


@dataclass(frozen=True)
class Problem:
    """Why a routine does not decode cleanly."""

    kind: str
    """opcode, sub-code, end, structure, unmapped or overlap."""
    pc: int
    text: str


class BadScript(ValueError):
    """Bytes that are not a script: an opcode the game has no case for, a sub-code the opcode
    has none for, a block with no end."""

    def __init__(self, kind: str, pc: int, text: str) -> None:
        super().__init__(text)
        self.problem = Problem(kind, pc, text)


def op_at(read: Reader, pc: int, table: Mapping[int, Opcode] = OPCODES) -> Opcode:
    code = read(pc)
    try:
        return table[code]
    except KeyError:
        raise BadScript(
            "opcode", pc, f"0x{code:02X} at 0x{pc:08X} has no case in the dispatch"
        ) from None


def length(read: Reader, pc: int, table: Mapping[int, Opcode] = OPCODES) -> int:
    """Bytes of the instruction at `pc`, as the game's skipper counts them, except that a header
    counts apart from the marker after it, which the skipper steps with it. A sub-code the
    opcode has none for counts as one byte; `Op.valid` tells it apart."""
    opcode = op_at(read, pc, table)
    return opcode.lengths.get(read(pc + 1), opcode.size) if opcode.lengths else opcode.size


@dataclass(frozen=True)
class Scan:
    """What a scan for the end of a block found."""

    markers: list[int]
    """Where the block's markers start, up to the one that ends it."""
    steps: int
    """The most steps taken between two markers."""
    stop: str | None
    """Why it ended early: `sentinel`, `stall` or `guard`; None when it reached the block's end."""


def sweep(
    read: Reader,
    pc: int,
    step: Callable[[Reader, int], int],
    guard: int,
    table: Mapping[int, Opcode] = OPCODES,
) -> Scan:
    """The markers of the block the instruction at `pc` opens or sits in, found by stepping
    with `step`: a block of the same marker inside is skipped whole, one of another opcode is
    stepped over. It stops at SENTINEL, where `step` gives 0, and after `guard` steps between
    two markers."""
    opcode = op_at(read, pc, table)
    end = CLOSE[opcode.shape]
    found: list[int] = []
    depth = since = longest = 0
    address = pc
    while True:
        step_size = step(read, address)
        if step_size == 0:
            return Scan(found, max(longest, since), "stall")
        address += step_size
        since += 1
        if read(address) == SENTINEL:
            return Scan(found, max(longest, since), "sentinel")
        if read(address) == opcode.marker:
            sub = read(address + 1)
            if sub == 0:
                depth += 1
            elif sub == end and depth:
                depth -= 1
            elif not depth:
                found.append(address)
                longest, since = max(longest, since), 0
                if sub == end:
                    return Scan(found, longest, None)
        if since >= guard:
            return Scan(found, max(longest, since), "guard")


def markers(read: Reader, pc: int, table: Mapping[int, Opcode] = OPCODES) -> list[int]:
    """The markers of the block the instruction at `pc` opens or sits in, up to the one that
    ends it, as the game's scan finds them (`sweep` with the lengths of `length`)."""
    scan = sweep(read, pc, partial(length, table=table), SCAN_LIMIT, table)
    if scan.stop is not None:
        raise BadScript("structure", pc, f"no end for the block at 0x{pc:08X}")
    return scan.markers


@dataclass(frozen=True)
class Insn:
    """One decoded instruction."""

    pc: int
    opcode: Opcode
    sub: int | None
    """The byte after the opcode of an instruction that has a sub-code, else None."""
    raw: bytes
    args: Mapping[str, int]
    depth: int = 0
    """Blocks it sits in; a marker sits level with the block it belongs to."""
    succ: tuple[int, ...] = ()
    """Where control goes inside the routine; empty at a goto and an `end`."""
    refs: tuple[Ref, ...] = ()

    @property
    def length(self) -> int:
        return len(self.raw)

    @property
    def kind(self) -> str:
        return self.opcode.kind

    @property
    def role(self) -> str | None:
        return self.opcode.role(self.sub)

    @property
    def mnemonic(self) -> str:
        if self.opcode.flow is Flow.END:
            return f"{self.opcode.name}.{END_KINDS[self.args['kind']]}"
        return self.opcode.mnemonic(self.sub)


def _operands(opcode: Opcode, sub: int | None, raw: bytes) -> dict[str, int]:
    key = sub if opcode.coded else (raw[1] if opcode.sub_layouts and len(raw) > 1 else None)
    out: dict[str, int] = {}
    offset = 1 if sub is None else 2
    for operand in operands(opcode.layout(key)):
        out[operand.name] = int.from_bytes(
            raw[offset : offset + operand.size], "big", signed=operand.signed
        )
        offset += operand.size
    return out


def fetch(read: Reader, pc: int, table: Mapping[int, Opcode] = OPCODES) -> Insn:
    """The instruction at `pc` without its flow: length, operands and the routines it names."""
    opcode = op_at(read, pc, table)
    sub = read(pc + 1) if opcode.coded else None
    if sub is not None and not opcode.valid(sub):
        raise BadScript("sub-code", pc, f"{opcode.name} at 0x{pc:08X} has no sub-code 0x{sub:02X}")
    raw = bytes(read(pc + offset) for offset in range(length(read, pc, table)))
    args = _operands(opcode, sub, raw)
    if opcode.flow is Flow.END and args["kind"] not in END_KINDS:
        raise BadScript(
            "end", pc, f"end 0x{args['kind']:02X} at 0x{pc:08X} is no kind the game acts on"
        )
    # a route's lists are not followed: its bodies are roots already, its stage arrays data
    refs = tuple(ref for ref in opcode.refs(args, sub) if ref.kind != "route")
    return Insn(pc, opcode, sub, raw, args, refs=refs)


@dataclass(frozen=True)
class Routine:
    """The instructions reached from one entry, by address."""

    entry: int
    insns: tuple[Insn, ...]
    problems: tuple[Problem, ...] = ()

    @property
    def clean(self) -> bool:
        """Every path ends in a goto or an `end`, on instructions the game dispatches."""
        return not self.problems

    @cached_property
    def by_pc(self) -> dict[int, Insn]:
        return {insn.pc: insn for insn in self.insns}

    @property
    def unknown(self) -> int:
        """Opcodes the game's dispatch has no case for."""
        return sum(problem.kind == "opcode" for problem in self.problems)


def _flow(
    read: Reader,
    ins: Insn,
    loops: dict[int, int],
    ends: dict[int, int],
    table: Mapping[int, Opcode],
) -> tuple[list[int], list[int]]:
    """Where control goes after `ins`, the first successor being the fall-through, and the
    markers of the block it opens, which belong to the routine whether or not a path runs
    through them. `ends` holds the end marker of each marker an opener's scan found, so an arm
    is not scanned again."""
    opcode, pc, nxt = ins.opcode, ins.pc, ins.pc + ins.length
    role = ins.role
    if opcode.flow in (Flow.GOTO, Flow.END):
        return [], []
    if role is None:
        return [nxt], []
    if role == "mid":
        end = ends[pc] if pc in ends else markers(read, pc, table)[-1]
        return [end + length(read, end, table)], []
    if role == "close":
        return [nxt, *([loops[pc]] if pc in loops else [])], []
    found = markers(read, pc, table)
    end = found[-1]
    ends.update(dict.fromkeys(found, end))
    bodies = [address + length(read, address, table) for address in found[:-1]]
    match opcode.shape:
        case Shape.IF_ELSE:
            return [nxt, bodies[0] if bodies else end + length(read, end, table)], found
        case Shape.REPEAT:
            loops[end] = nxt
            return [nxt], found
        case Shape.SWITCH:
            default = any(read(address + 1) == 2 for address in found)
            return [*bodies, *([] if default else [end + length(read, end, table)])], found
        case Shape.ZONE:
            return [nxt, *bodies], found
    return bodies, found


def decode(read: Reader, entry: int, table: Mapping[int, Opcode] = OPCODES) -> Routine:
    """The routine at `entry`: every instruction a path from it reaches, and the markers of
    every block it opens. A path ends at a goto or an `end`; bytes that are no instruction, and
    a block with no end, are problems and not guesses. What was decoded before them is kept.
    `table` is the game's opcodes (`opcodes.FRONTIER` for Frontier's)."""
    insns: dict[int, Insn] = {}
    succs: dict[int, tuple[int, ...]] = {}
    problems: list[Problem] = []
    blocks: list[tuple[int, int]] = []
    loops: dict[int, int] = {}
    ends: dict[int, int] = {}
    todo = [entry]
    while todo:
        pc = todo.pop()
        while pc not in insns:
            try:
                ins = fetch(read, pc, table)
            except (BadScript, Unmapped) as error:
                problems.append(_problem(error, pc))
                break
            try:
                succ, found = _flow(read, ins, loops, ends, table)
            except (BadScript, Unmapped) as error:
                problems.append(_problem(error, pc))
                succ, found = [pc + ins.length], []
            if found:
                blocks.append((pc, found[-1]))
            insns[pc], succs[pc] = ins, tuple(succ)
            todo += found + succ[1:]
            if not succ:
                break
            pc = succ[0]
    starts, stops = sorted(start for start, _ in blocks), sorted(stop for _, stop in blocks)
    placed = tuple(
        replace(insn, succ=succs[pc], depth=_depth(insn, starts, stops))
        for pc, insn in sorted(insns.items())
    )
    return Routine(entry, placed, tuple(dict.fromkeys(problems)))


def _problem(error: BadScript | Unmapped, pc: int) -> Problem:
    return error.problem if isinstance(error, BadScript) else Problem("unmapped", pc, str(error))


def _depth(ins: Insn, starts: list[int], stops: list[int]) -> int:
    """The blocks `ins` lies strictly inside, by their sorted starts and stops (a stop is past its
    start, so a block stopped by `ins.pc` started before it)."""
    inside = bisect_left(starts, ins.pc) - bisect_right(stops, ins.pc)
    return inside - (ins.role == "mid")


@dataclass(frozen=True)
class Source:
    """Where an entry point came from: a header field and an index in its list."""

    field: int
    index: int

    def __str__(self) -> str:
        return f"{slot(self.field).name}[{self.index}]"


def _word(read: Reader, address: int) -> int:
    return int.from_bytes(bytes(read(address + offset) for offset in range(4)), "little")


def _plausible(word: int, window: range) -> bool:
    """A header word is empty or points past the code, into the overlay's data."""
    return word == 0 or word in window


@dataclass(frozen=True)
class Header:
    """A species' script header: pointer fields, then the words of each list."""

    address: int
    fields: tuple[int, ...]
    """The pointer fields, 0 for none; floats follow them in memory."""
    lists: Mapping[int, tuple[int, ...]]
    """The words of each routine or walk list field, up to the next list or the header. A list
    has no terminator: a slot that is 0 is unused."""
    pointers: Mapping[int, tuple[int, ...]] = field(default_factory=dict)
    """The same for every field, the data lists (stages, pick) too."""

    @classmethod
    def read(
        cls,
        mem: Memory | Reader,
        address: int,
        window: range | None = None,
        data: range | None = None,
    ) -> Header:
        """The header at `address`, read through a memory or a byte reader. `window` is where its
        words may point (an overlay's data and bss by default) and `data` where its lists can
        be read (the overlay's initialised data)."""
        if window is None or data is None:
            if not isinstance(mem, Overlay):
                raise ValueError("a memory that is no overlay needs its window and data ranges")
            window = window or range(mem.text.stop, mem.bss.stop)
            data = data or range(mem.text.stop, mem.initialised.stop)
        u32 = mem.u32 if isinstance(mem, Memory) else partial(_word, mem)
        words = []
        for index in range(_MAX_FIELDS):
            try:
                words.append(u32(address + 4 * index))
            except Unmapped:
                break
        valid = next(
            (index for index, word in enumerate(words) if not _plausible(word, window)), len(words)
        )
        if valid < FIRST_DEEP or not words[0]:
            raise BadScript("structure", address, f"0x{address:08X} is not a script header")
        last = max(index for index in range(valid) if words[index] or index < FIRST_DEEP)
        fields = tuple(words[: last + 1])
        bounds = sorted({address, data.stop, *(word for word in fields if word)})
        pointers = {}
        for field_index, pointer in enumerate(fields):
            if pointer in data:
                stop = next((bound for bound in bounds if bound > pointer), data.stop)
                count = 0
                while pointer + 4 * count < stop and _plausible(u32(pointer + 4 * count), window):
                    count += 1
                pointers[field_index] = tuple(u32(pointer + 4 * index) for index in range(count))
        lists = {
            field_index: pointer_list
            for field_index, pointer_list in pointers.items()
            if slot(field_index).kind != "data"
        }
        return cls(address, fields, lists, pointers)

    def entries(self) -> list[tuple[Source, int]]:
        """Every nonzero slot of the routine lists and the walk list, in header order."""
        return [
            (Source(field_index, index), pointer)
            for field_index, pointer_list in self.lists.items()
            for index, pointer in enumerate(pointer_list)
            if pointer
        ]

    @property
    def interrupts(self) -> dict[int, int]:
        """The routine each pending-interrupt bit starts, by bit."""
        return {
            slot(field_index).interrupt: pointer_list[0]
            for field_index, pointer_list in self.lists.items()
            if slot(field_index).interrupt and pointer_list and pointer_list[0]
        }

    def target(self, ref: Ref) -> int | None:
        """The entry a reference names; None when its slot is empty or past its list."""
        pointer_list = self.lists.get(ref.field, ())
        return (pointer_list[ref.index] or None) if ref.index < len(pointer_list) else None


@dataclass(frozen=True)
class Stats:
    """What a set of routines is made of; plain counts, `as_dict` is JSON."""

    routines: int = 0
    instructions: int = 0
    """All of them: an else, an end and a case marker count here and in no other count."""
    unknown: int = 0
    """Opcodes the game's dispatch has no case for."""
    unterminated: int = 0
    """Routines with a problem."""
    by_kind: Mapping[str, int] = field(default_factory=dict)
    by_op: Mapping[int, int] = field(default_factory=dict)
    enters: Mapping[tuple[int, int], int] = field(default_factory=dict)
    """The (main, sub) pairs `enter` asks for, and how often."""
    conditions: Mapping[int, int] = field(default_factory=dict)
    """Tests by opcode, an if or a switch counted where it opens."""

    @classmethod
    def from_routines(cls, routines: Iterable[Routine]) -> Stats:
        """The routines' counts; an instruction two routines share counts once."""
        routine_list = list(routines)
        seen: dict[int, Insn] = {}
        for routine in routine_list:
            seen |= routine.by_pc
        real = [insn for insn in seen.values() if insn.role not in ("mid", "close")]
        enters = Counter(
            (insn.args["main"], insn.args["sub"]) for insn in real if insn.opcode.name == "enter"
        )
        tests = Counter(insn.opcode.code for insn in real if insn.kind == "condition")
        return cls(
            len(routine_list),
            len(seen),
            sum(routine.unknown for routine in routine_list),
            sum(not routine.clean for routine in routine_list),
            dict(Counter(insn.kind for insn in real)),
            dict(sorted(Counter(insn.opcode.code for insn in real).items())),
            dict(sorted(enters.items())),
            dict(sorted(tests.items())),
        )

    def as_dict(self) -> dict[str, object]:
        def named(counts: Mapping[int, int]) -> dict[str, object]:
            return {
                f"0x{code:02X}": {"name": OPCODES[code].name, "count": count}
                for code, count in counts.items()
            }

        return {
            "routines": self.routines,
            "instructions": self.instructions,
            "unknown": self.unknown,
            "unterminated": self.unterminated,
            "by_kind": dict(self.by_kind),
            "by_op": named(self.by_op),
            "enters": {
                f"{main_action},{sub_action}": count
                for (main_action, sub_action), count in self.enters.items()
            },
            "conditions": named(self.conditions),
        }


@dataclass(frozen=True)
class Listing:
    """Every routine one header reaches."""

    header: Header
    routines: Mapping[int, Routine]
    """By entry address."""
    sources: Mapping[int, tuple[Source, ...]]
    """The header slots that hold each entry, and the `walk` slots that name it."""
    stages: tuple[int, ...] = ()
    """The stage arrays `walk` names: data, not code."""
    unresolved: tuple[tuple[int, Ref], ...] = ()
    """References whose slot is empty or past its list, with the instruction's address."""
    idle: tuple[Source, ...] = ()
    """Walk-list slots nothing names: unused scripts and stage arrays."""

    def pick(self, entries: Iterable[int] | None = None) -> list[Routine]:
        """The routines at these entries, by address; by default all of them."""
        return [
            self.routines[entry] for entry in sorted(self.routines if entries is None else entries)
        ]

    def stats(self, entries: Iterable[int] | None = None) -> Stats:
        return Stats.from_routines(self.pick(entries))

    def target(self, ref: Ref) -> int | None:
        return self.header.target(ref)

    def text(self, entries: Iterable[int] | None = None) -> str:
        """The listing of the routines at these entries, by default every one."""
        out = []
        for routine in self.pick(entries):
            tags = ", ".join(map(str, self.sources.get(routine.entry, ())))
            head = f"; routine 0x{routine.entry:08X}" + (f"  {tags}" if tags else "")
            out.append(head + ("" if routine.clean else "  UNCLEAN"))
            out += [self.line(insn) for insn in routine.insns]
            out += [f"; {problem.kind}: {problem.text}" for problem in routine.problems]
            out.append("")
        return "\n".join(out)

    def line(self, ins: Insn) -> str:
        args = (
            ""
            if ins.opcode.flow is Flow.END
            else " ".join(f"{name}={value}" for name, value in ins.args.items())
        )
        text = f"{ins.pc:08X}  {ins.raw.hex(' '):<20s}  {'  ' * ins.depth}{ins.mnemonic} {args}"
        for ref in ins.refs:
            target = self.target(ref)
            text += f"  ; {ref.kind} -> " + ("?" if target is None else f"{target:08X}")
        return text.rstrip()

    def to_dict(self, entries: Iterable[int] | None = None) -> dict[str, object]:
        return {
            "header": self.header.address,
            "interrupts": {
                f"0x{bit:02X}": interrupt
                for bit, interrupt in sorted(self.header.interrupts.items())
            },
            "routines": [
                {
                    "entry": routine.entry,
                    "sources": [str(source) for source in self.sources.get(routine.entry, ())],
                    "clean": routine.clean,
                    "problems": [vars(problem) for problem in routine.problems],
                    "insns": [self._insn(insn) for insn in routine.insns],
                }
                for routine in self.pick(entries)
            ],
            "stats": self.stats(entries).as_dict(),
        }

    def _insn(self, insn: Insn) -> dict[str, object]:
        return {
            "pc": insn.pc,
            "op": insn.opcode.code,
            "name": insn.mnemonic,
            "sub": insn.sub,
            "raw": insn.raw.hex(),
            "args": dict(insn.args),
            "length": insn.length,
            "kind": insn.kind,
            "depth": insn.depth,
            "succ": list(insn.succ),
            "refs": [
                {
                    "kind": ref.kind,
                    "field": ref.field,
                    "index": ref.index,
                    "target": self.target(ref),
                }
                for ref in insn.refs
            ],
        }


def disassemble(read: Reader, header: Header, decoded: dict[int, Routine] | None = None) -> Listing:
    """Every routine the header's lists name, and the walk routines those routines name.
    `decoded` keeps routines by entry across calls on the same bytes."""
    cache = {} if decoded is None else decoded
    sources: dict[int, list[Source]] = {}
    for src, word in header.entries():
        if slot(src.field).kind == "routines":
            sources.setdefault(word, []).append(src)
    routines: dict[int, Routine] = {}
    stages: set[int] = set()
    named: set[tuple[int, int]] = set()
    unresolved: list[tuple[int, Ref]] = []
    todo = list(sources)
    while todo:
        entry = todo.pop()
        if entry in routines:
            continue
        if entry not in cache:
            cache[entry] = decode(read, entry)
        routines[entry] = cache[entry]
        for ins in routines[entry].insns:
            for ref in ins.refs:
                target = header.target(ref)
                if target is None:
                    unresolved.append((ins.pc, ref))
                    continue
                if ref.kind == "stages":
                    stages.add(target)
                    named.add((ref.field, ref.index))
                elif ref.kind == "walk":
                    named.add((ref.field, ref.index))
                    if Source(ref.field, ref.index) not in sources.setdefault(target, []):
                        sources[target].append(Source(ref.field, ref.index))
                    todo.append(target)
    for entry_address, routine in routines.items():
        into = [x for x in routines if x != entry_address and x in routine.by_pc]
        if into:
            texts = ", ".join(f"0x{x:08X}" for x in into)
            routines[entry_address] = replace(
                routine,
                problems=(
                    *routine.problems,
                    Problem("overlap", entry_address, f"runs into the routine at {texts}"),
                ),
            )
    idle = tuple(
        src
        for src, _ in header.entries()
        if slot(src.field).kind == "walk" and (src.field, src.index) not in named
    )
    return Listing(
        header,
        dict(sorted(routines.items())),
        {
            entry_address: tuple(
                sorted(entry_sources, key=lambda source: (source.field, source.index))
            )
            for entry_address, entry_sources in sources.items()
        },
        tuple(sorted(stages)),
        tuple(unresolved),
        idle,
    )


def merge(listings: Iterable[Listing]) -> Stats:
    """The counts over several headers' listings; a routine two of them reach counts once."""
    routines: dict[int, Routine] = {}
    for listing in listings:
        routines |= listing.routines
    return Stats.from_routines(routines.values())


class Scripts:
    """The AI scripts of one species overlay, read from the extracted game."""

    def __init__(self, game: Extracted, species: int) -> None:
        self.species = species
        self._open(game.overlay(GAME_TASK), game.species_overlay(species))

    def _open(self, task: Overlay, ovl: Overlay) -> None:
        """Reads from `task` and `ovl` (one image may be both), with nothing decoded yet."""
        self.task, self.ovl = task, ovl
        self.mem = Space([task] if task is ovl else [task, ovl])
        self.read: Reader = self.mem.reader()
        self._listings: dict[int, Listing] = {}
        self._decoded: dict[int, Routine] = {}

    def header_at(self, variant: int, row: int | None = None) -> int:
        """The header a species row has for a map type. `row` is a species id, by default this
        overlay's own: an overlay also serves the rows of its sibling species (em75: 76, 81,
        88), and some rows' headers sit in game_task."""
        if not 0 <= variant < VARIANTS:
            raise ValueError(f"map type {variant} is not 0..{VARIANTS - 1}")
        species = self.species if row is None else row
        try:
            return self.task.u32(
                addresses.SCRIPT_HEADERS + species * addresses.SPECIES.stride + 4 * variant
            )
        except Unmapped:
            raise ValueError(f"species row {species} is not in the table") from None

    def variants(self, row: int | None = None) -> dict[int, tuple[int, ...]]:
        """The distinct headers of a row, with the map types that use each."""
        out: dict[int, list[int]] = {}
        for variant in range(VARIANTS):
            out.setdefault(self.header_at(variant, row), []).append(variant)
        return {address: tuple(variant_numbers) for address, variant_numbers in out.items()}

    def header_in(self, address: int) -> Header:
        """The header at `address`, in this overlay or in game_task."""
        holder = next((overlay for overlay in (self.ovl, self.task) if address in overlay), None)
        if holder is None:
            raise ValueError(
                f"0x{address:08X} is in neither game_task nor {em_label(self.species)}"
            )
        return Header.read(holder, address)

    def header(self, variant: int = 0, row: int | None = None) -> Header:
        return self.header_in(self.header_at(variant, row))

    def listing(self, address: int) -> Listing:
        """Every routine the header at `address` reaches; each header is disassembled once."""
        if address not in self._listings:
            self._listings[address] = disassemble(self.read, self.header_in(address), self._decoded)
        return self._listings[address]

    def decode(self, entry: int) -> Routine:
        """The routine at `entry`, decoded once for every header and the lift."""
        if entry not in self._decoded:
            self._decoded[entry] = decode(self.read, entry)
        return self._decoded[entry]

    def disassemble(self, variant: int = 0, row: int | None = None) -> Listing:
        return self.listing(self.header_at(variant, row))

    def listings(self, row: int | None = None) -> dict[int, Listing]:
        """One listing per distinct header of the row, by header address."""
        return {address: self.listing(address) for address in self.variants(row)}

    def stats(self, row: int | None = None) -> Stats:
        return merge(self.listings(row).values())

    @cached_property
    def rows(self) -> tuple[int, ...]:
        """The species rows whose headers all sit in this overlay: its own and its siblings'. A
        row of another overlay points at the same addresses and does not decode cleanly here."""
        return tuple(row for row in range(SPECIES_ROWS) if self._serves(row))

    def _serves(self, row: int) -> bool:
        try:
            for address in self.variants(row):
                if address not in self.ovl.initialised:
                    return False
                first = self.header_in(address).lists[0][0]
                if not self.decode(first).clean:
                    return False
                stats = self.listing(address).stats()
                if stats.unknown or stats.unterminated or stats.routines < _MIN_ROUTINES:
                    return False
        except (BadScript, Unmapped, ValueError, KeyError, IndexError):
            return False
        return True
