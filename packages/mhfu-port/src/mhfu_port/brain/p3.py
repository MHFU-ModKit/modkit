# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MHP3rd's AI script as a tree: the species table, each species' lists of routines, and the
routines decoded, encoded back to the game's bytes and written as text.

    from mhfu.files import Extracted
    from mhfu_port.brain import p3

    extracted = Extracted.find(env="MHP3RD_DATA")
    brain = p3.lift(extracted, 23)           # Brute Tigrex: its lists and routines
    routine = brain.routines["call_12"]      # name, address, body (a tree), problems
    p3.encode(routine)                       # its bytes, as the game has them
    p3.render(brain)                         # the text lines
    p3.check(extracted).ok                   # every id and slot lifts and encodes back

A list ends where the next item starts (an item is whatever a descriptor, a list table or a
list points at), usually after a zero word. A routine runs from its entry to the end instruction
at block depth 0; nothing jumps inside one, so reading it linearly is exact.
"""

from __future__ import annotations

import struct
from bisect import bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from mhfu.files import Extracted
from mhfu.overlay import Overlay
from mhfu_ai_script import ir

from ..p3species import IDS, Species
from .p3ops import CASE, CLOSE, ELSE, ENDS, LISTS, OPEN, OPS, P3Op

__all__ = [
    "Arm",
    "Block",
    "Brain",
    "CUT",
    "Insn",
    "KNOWN",
    "Leave",
    "List",
    "Located",
    "NESTING",
    "Node",
    "Report",
    "Routine",
    "Totals",
    "TRANSFERS",
    "UNKNOWN",
    "branches",
    "called",
    "check",
    "count",
    "decode",
    "encode",
    "encode_nodes",
    "lift",
    "pair_in",
    "reached",
    "render",
    "taken",
    "walk",
]

DESCRIPTOR_WORDS = 24
"""Words of a descriptor read for pointers into the script data."""
TABLE_AT = 0x14
"""The descriptor field that points at its table of list pointers."""
KNOWN = {3: "call_59", 51: "call_59"}
"""Routines the game leaves without an end instruction: em003's, which runs into the next item.
Each slot of those ids has one."""

UNKNOWN = "unknown opcode"
CUT = "runs into the next item"
NESTING = "marker outside its block"
TRANSFERS = ("call", "call_base")
"""The ops that go on in another routine."""


@dataclass(frozen=True)
class Problem:
    kind: str
    """UNKNOWN, CUT or NESTING."""
    pc: int
    detail: str = ""

    def __str__(self) -> str:
        return f"0x{self.pc:08X}: {self.kind}" + (f": {self.detail}" if self.detail else "")


@dataclass
class Insn:
    opcode: P3Op
    args: dict[str, int]
    pc: int | None = None
    """The address it was decoded at; None for a new one."""


@dataclass
class Leave:
    """A marker of an enclosing block met inside a block of another opcode: the repeat's
    break inside an if, which leaves the loop."""

    opcode: P3Op
    sub: int
    value: int | None = None
    pc: int | None = None


@dataclass
class Arm:
    """A marker inside a block and the nodes under it: an else, a case, a default, a branch."""

    sub: int
    value: int | None
    """The case marker's byte (a case value, a branch's weight); None for any other marker."""
    body: list[Node]
    pc: int | None = None


@dataclass
class Block:
    opcode: P3Op
    args: dict[str, int]
    """The opener's operands."""
    head: list[Node]
    """What runs before the first marker: an if's then-branch, a loop or bracket body."""
    arms: list[Arm]
    pc: int | None = None
    close: int | None = None
    """The address of the closing marker."""


Node = Insn | Block | Leave
Located = Insn | Block | Leave | Arm


@dataclass
class Routine:
    name: str
    address: int
    body: list[Node]
    problems: list[Problem] = field(default_factory=list)

    @property
    def ends(self) -> bool:
        """Whether it stops at an end instruction, as opposed to running into the next item."""
        last = self.body[-1] if self.body else None
        return isinstance(last, Insn) and last.opcode.code in ENDS

    @property
    def instructions(self) -> int:
        return count(self.body)


@dataclass
class List:
    index: int
    """The list's number: LISTS[index] names it."""
    address: int
    entries: list[str | None]
    """A routine's name per slot, None for an empty one. The zero words that end the list in the
    data (a terminator, or padding to the next item) are not slots."""


@dataclass
class Brain:
    id: int
    slot: int
    overlay: str
    descriptor: int
    lists: list[List | None]
    """By list number; None where the descriptor has no such list."""
    routines: dict[str, Routine]
    """In list order; named `<list>_<index>` after the first slot that holds each."""

    @property
    def instructions(self) -> int:
        return sum(routine.instructions for routine in self.routines.values())

    def entry(self, list_: int, index: int) -> str | None:
        """The routine in a list slot; None if the list or the slot is not there or is empty."""
        found = self.lists[list_] if list_ < len(self.lists) else None
        return found.entries[index] if found and index < len(found.entries) else None


def walk(nodes: Iterable[Node]) -> Iterator[Located]:
    """Every node and arm under `nodes`, in source order."""
    return ir.walk_tree(nodes)


def branches(block: Block) -> tuple[list[Node], list[Node]]:
    """An if's then and else bodies."""
    return block.head, next((arm.body for arm in block.arms if arm.sub == ELSE), [])


def taken(block: Block, value: int) -> Arm | None:
    """The arm a switch takes for `value`: the case with it, else the default."""
    arms = [arm for arm in block.arms if arm.sub == CASE and arm.value == value]
    return next(iter(arms or [arm for arm in block.arms if arm.sub != CASE]), None)


def called(brain: Brain, node: Located) -> str | None:
    """The routine a call names; None for any other node, and for a slot that holds none."""
    if not isinstance(node, Insn) or node.opcode.name not in TRANSFERS:
        return None
    slot = node.opcode.entry(node.args)
    return brain.entry(*slot) if slot else None


def pair_in(insn: Insn | ir.Insn) -> tuple[int, int]:
    """The pair an `enter` of a game's own script names."""
    main, sub = insn.args["main"], insn.args["sub"]
    assert isinstance(main, int) and isinstance(sub, int)
    return main, sub


def reached(brain: Brain, name: str, *more: str) -> Iterator[Routine]:
    """The routine `name`, those of `more` and all they call, each once."""
    seen: set[str] = set()
    todo = [name, *more]
    while todo:
        current = todo.pop()
        routine = brain.routines.get(current)
        if current in seen or routine is None:
            continue
        seen.add(current)
        yield routine
        todo += filter(None, (called(brain, node) for node in walk(routine.body)))


def count(nodes: Iterable[Node]) -> int:
    """The instructions, markers and closers under `nodes`: what the game steps over."""
    return sum(2 if isinstance(node, Block) else 1 for node in walk(nodes))


def decode(code: bytes, address: int = 0, name: str = "") -> Routine:
    """The routine at the start of `code`, which ends where the item ends: decoding stops at the
    end instruction at depth 0, or where the bytes run out (a problem)."""
    body: list[Node] = []
    problems: list[Problem] = []
    frames: list[tuple[Block, list[Node]]] = []  # open blocks, each with where its next node goes
    pos = 0
    while True:
        pc = address + pos
        into = frames[-1][1] if frames else body
        if pos >= len(code):
            problems.append(Problem(CUT, pc))
            break
        code_byte = code[pos]
        if code_byte in ENDS:
            into.append(Insn(OPS[code_byte], {}, pc))
            pos += 1
            if not frames:
                break
            continue
        operation = OPS.get(code_byte)
        if operation is None:
            problems.append(Problem(UNKNOWN, pc, f"0x{code_byte:02X}"))
            break
        sub = code[pos + 1] if operation.block and pos + 1 < len(code) else 0
        size = operation.length(sub)
        if pos + size > len(code):
            problems.append(Problem(CUT, pc))
            break
        operands = code[pos + 1 + operation.block : pos + size]
        if not operation.block:
            into.append(Insn(operation, dict(zip(operation.operands, operands, strict=True)), pc))
        elif sub == OPEN:
            block = Block(
                operation, dict(zip(operation.operands, operands, strict=True)), [], [], pc
            )
            into.append(block)
            frames.append((block, block.head))
        else:
            value = operands[0] if sub == CASE else None
            owner = next(
                (
                    index
                    for index in reversed(range(len(frames)))
                    if frames[index][0].opcode is operation
                ),
                None,
            )
            if owner is None or (owner != len(frames) - 1 and sub == CLOSE):
                problems.append(Problem(NESTING, pc, operation.mnemonic(sub)))
                break
            if owner != len(frames) - 1:
                into.append(Leave(operation, sub, value, pc))
            elif sub == CLOSE:
                frames.pop()[0].close = pc
            else:
                arm = Arm(sub, value, [], pc)
                frames[-1][0].arms.append(arm)
                frames[-1] = (frames[-1][0], arm.body)
        pos += size
    return Routine(name, address, body, problems)


def _operands(operation: P3Op, args: Mapping[str, int]) -> bytes:
    if args.keys() != set(operation.operands):
        raise ValueError(
            f"{operation.name} takes {' '.join(operation.operands) or 'no operands'}, got "
            f"{dict(args)}"
        )
    return bytes(args[name] for name in operation.operands)


def _marker(operation: P3Op, sub: int, value: int | None) -> bytes:
    if (value is None) == (sub == CASE):
        raise ValueError(
            f"{operation.mnemonic(sub)} {'needs' if sub == CASE else 'takes no'} value"
        )
    return bytes([operation.code, sub]) + (b"" if value is None else bytes([value]))


def _own(node: Node) -> bytes:
    """The bytes of the instruction, opener or marker itself: not what is inside a block."""
    match node:
        case Insn():
            return bytes([node.opcode.code]) + _operands(node.opcode, node.args)
        case Block():
            return bytes([node.opcode.code, OPEN]) + _operands(node.opcode, node.args)
        case Leave():
            return _marker(node.opcode, node.sub, node.value)


def encode_nodes(nodes: Iterable[Node]) -> bytes:
    out = bytearray()
    for node in nodes:
        out += _own(node)
        if isinstance(node, Block):
            out += encode_nodes(node.head)
            for arm in node.arms:
                out += _marker(node.opcode, arm.sub, arm.value) + encode_nodes(arm.body)
            out += _marker(node.opcode, CLOSE, None)
    return bytes(out)


def encode(routine: Routine) -> bytes:
    """The routine's bytes: what `decode` was given, up to its end."""
    return encode_nodes(routine.body)


class Region:
    """One overlay's script data: the lists of its descriptors and where every item starts."""

    def __init__(self, overlay: Overlay, descriptors: Iterable[int]) -> None:
        self.overlay = overlay
        self.data = range(overlay.text.stop, overlay.initialised.stop)
        self.descriptors = sorted(descriptors)
        fence: set[int] = set()  # item starts known without reading a list
        starts: set[int] = set()
        for descriptor in self.descriptors:
            fence.add(descriptor)
            fence.update(
                word for word in self._words(descriptor, DESCRIPTOR_WORDS) if word in self.data
            )
            table = [word for word in self.table(descriptor) if word in self.data]
            fence.update(table)
            starts.update(table)
        self.lists: dict[int, list[int]] = {}
        while True:
            ordered = sorted(fence)
            self.lists = {
                start: self._words(start, (self._next(ordered, start) - start) // 4)
                for start in sorted(starts)
            }
            grown = fence | {
                word for words in self.lists.values() for word in words if word in self.data
            }
            if grown == fence:
                break
            fence = grown
        self.fence = sorted(fence)

    def _words(self, addr: int, count: int) -> list[int]:
        return list(struct.unpack(f"<{count}I", self.overlay.read(addr, 4 * count)))

    def _next(self, ordered: Sequence[int], address: int) -> int:
        index = bisect_right(ordered, address)
        return ordered[index] if index < len(ordered) else self.data.stop

    def table(self, descriptor: int) -> list[int]:
        """The descriptor's 13 list addresses; empty when it has no script."""
        table_address = self.overlay.u32(descriptor + TABLE_AT)
        return self._words(table_address, len(LISTS)) if table_address in self.data else []

    def entries(self) -> list[int]:
        """Every routine's address, of all descriptors."""
        return sorted(
            {word for words in self.lists.values() for word in words if word in self.data}
        )

    def limit(self, address: int) -> int:
        """Where the item at `address` must end: the next item's start."""
        return self._next(self.fence, address)

    def routine(self, address: int, name: str = "") -> Routine:
        return decode(self.overlay.read(address, self.limit(address) - address), address, name)

    def brain(self, ident: int, slot: int, descriptor: int) -> Brain:
        table = self.table(descriptor)
        if not table:
            raise ValueError(f"id {ident} slot {slot} has no script")
        names: dict[int, str] = {}
        routines: dict[str, Routine] = {}
        lists: list[List | None] = []
        for number, start in enumerate(table):
            if start not in self.lists:
                lists.append(None)
                continue
            words = self.lists[start]
            while words and not words[-1]:
                words = words[:-1]
            entries: list[str | None] = []
            for index, address in enumerate(words):
                if not address:
                    entries.append(None)
                    continue
                if address not in self.data:
                    raise ValueError(
                        f"{LISTS[number]} slot {index} points to 0x{address:08X}, no script"
                    )
                if address not in names:
                    names[address] = f"{LISTS[number]}_{index}"
                    routines[names[address]] = self.routine(address, names[address])
                entries.append(names[address])
            lists.append(List(number, start, entries))
        return Brain(
            ident, slot, self.overlay.name.removesuffix(".ovl"), descriptor, lists, routines
        )


def lift(extracted: Extracted, ident: int, slot: int = 0, species: Species | None = None) -> Brain:
    """One species' brain from slot `slot` (m0, m1, ...); ValueError for an id or slot without
    a script."""
    species = species or Species.read(extracted)
    slots = species.slots.get(ident, ())
    if slot >= len(slots):
        raise ValueError(f"id {ident} has {len(slots)} slots, not {slot + 1}")
    where = slots[slot]
    region = Region(extracted.overlay(where.file), species.descriptors(where.file))
    return region.brain(ident, slot, where.addr)


def render(brain: Brain, routine: str | None = None, raw: bool = False) -> list[str]:
    """The brain as text lines, or one routine of it; `raw` puts each instruction's address and
    bytes first. A block's markers sit level with its opener and a dedent closes it."""
    if routine is not None and routine not in brain.routines:
        raise ValueError(f"no routine {routine}: try {next(iter(brain.routines), 'none')}")
    out: list[str] = []
    if routine is None:
        out.append(f"; id {brain.id} slot {brain.slot} {brain.overlay} 0x{brain.descriptor:08X}")
        for found in brain.lists:
            if found is not None:
                count = sum(entry is not None for entry in found.entries)
                out.append(
                    f"; list {found.index} {LISTS[found.index]} 0x{found.address:08X} ({count})"
                )
    for shown in brain.routines.values() if routine is None else [brain.routines[routine]]:
        out += (
            ["", f"; {shown.name} 0x{shown.address:08X}"]
            if out
            else [f"; {shown.name} 0x{shown.address:08X}"]
        )
        _lines(brain, shown.body, 0, raw, out)
        out += [f"; {problem}" for problem in shown.problems]
    return out


def _lines(brain: Brain, nodes: list[Node], depth: int, raw: bool, out: list[str]) -> None:
    def put(level: int, pc: int | None, data: bytes, text: str) -> None:
        prefix = f"{'' if pc is None else f'{pc:08X}'}  {data.hex(' '):<12}  " if raw else ""
        out.append(prefix + "  " * level + text)

    for node in nodes:
        put(depth, node.pc, _own(node), _text(brain, node))
        if isinstance(node, Block):
            _lines(brain, node.head, depth + 1, raw, out)
            for arm in node.arms:
                put(
                    depth,
                    arm.pc,
                    _marker(node.opcode, arm.sub, arm.value),
                    _marker_text(node.opcode, arm.sub, arm.value),
                )
                _lines(brain, arm.body, depth + 1, raw, out)
            put(
                depth,
                node.close,
                _marker(node.opcode, CLOSE, None),
                _marker_text(node.opcode, CLOSE, None),
            )


def _text(brain: Brain, node: Node) -> str:
    """A line's words: the mnemonic and its operands, and the routine a call or goto enters."""
    if isinstance(node, Leave):
        return _marker_text(node.opcode, node.sub, node.value)
    text = node.opcode.name + "".join(f" {name}={value}" for name, value in node.args.items())
    if (entered := node.opcode.entry(node.args)) is not None:
        text += f"  ; {brain.entry(*entered) or '?'}"
    return text


def _marker_text(operation: P3Op, sub: int, value: int | None) -> str:
    return operation.mnemonic(sub) + ("" if value is None else f" {operation.case}={value}")


@dataclass(frozen=True)
class Totals:
    routines: int = 0
    instructions: int = 0
    unknown: int = 0
    """Routines that stop at an opcode the table does not have."""
    uncovered: int = 0
    """Bytes between a routine's end and the next item that are not zero padding."""
    mismatched: int = 0
    """Routines whose encoding is not the bytes they were decoded from."""

    def __add__(self, other: Totals) -> Totals:
        return Totals(
            *(left + right for left, right in zip(self.fields, other.fields, strict=True))
        )

    @property
    def fields(self) -> tuple[int, ...]:
        return (self.routines, self.instructions, self.unknown, self.uncovered, self.mismatched)


@dataclass
class Report:
    slots: dict[int, Totals] = field(default_factory=dict)
    """By slot (m0, m1, ...): each overlay's routines counted once, whatever ids share them."""
    skipped: list[int] = field(default_factory=list)
    """The ids that have no script."""
    problems: list[str] = field(default_factory=list)
    """Everything wrong except the known quirk, as `id slot routine: what`."""
    quirks: list[str] = field(default_factory=list)
    """The known problems met, as `id slot routine`."""
    missing: list[str] = field(default_factory=list)
    """The known problems that were not met."""

    @property
    def total(self) -> Totals:
        return sum(self.slots.values(), Totals())

    @property
    def ok(self) -> bool:
        total = self.total
        return not (
            self.problems or self.missing or total.unknown or total.uncovered or total.mismatched
        )


def _padding(region: Region, routine: Routine, data: bytes) -> int:
    """Bytes after the routine's end that the next item does not account for: anything but
    fewer than a word of zeros."""
    end = routine.address + len(data)
    gap = region.limit(routine.address) - end
    return gap if gap >= 4 or any(region.overlay.read(end, gap)) else 0


def check(extracted: Extracted, ids: Iterable[int] | None = None) -> Report:
    """Lift every id and slot (or `ids`) and compare each routine with its bytes: unknown opcodes,
    bytes no routine accounts for, encodings that differ, and problems beyond KNOWN."""
    species = Species.read(extracted)
    wanted = sorted(IDS if ids is None else ids)
    report = Report()
    regions: dict[int, Region] = {}
    slot_of: dict[int, int] = {}
    met: set[tuple[int, int]] = set()
    for ident in wanted:
        for slot, where in enumerate(species.slots.get(ident, ())):
            if where.file not in regions:
                regions[where.file] = Region(
                    extracted.overlay(where.file), species.descriptors(where.file)
                )
            slot_of.setdefault(where.file, slot)
            region = regions[where.file]
            if not region.table(where.addr):
                if ident not in report.skipped:
                    report.skipped.append(ident)
                continue
            try:
                brain = region.brain(ident, slot, where.addr)
            except ValueError as error:
                report.problems.append(f"id {ident} slot {slot}: {error}")
                continue
            for routine in brain.routines.values():
                for problem in routine.problems:
                    here = f"id {ident} slot {slot} {routine.name}"
                    if KNOWN.get(ident) == routine.name and problem.kind == CUT:
                        met.add((ident, slot))
                        report.quirks.append(here)
                    else:
                        report.problems.append(f"{here}: {problem}")
    report.missing = [
        f"id {ident} slot {slot} {name}"
        for ident, name in KNOWN.items()
        if ident in wanted
        for slot in range(len(species.slots[ident]))
        if (ident, slot) not in met
    ]
    for file, region in regions.items():
        total = Totals()
        for address in region.entries():
            routine = region.routine(address)
            data = encode(routine)
            total += Totals(
                1,
                routine.instructions,
                sum(problem.kind == UNKNOWN for problem in routine.problems),
                _padding(region, routine, data) if routine.ends else 0,
                region.overlay.read(address, len(data)) != data,
            )
        report.slots[slot_of[file]] = report.slots.get(slot_of[file], Totals()) + total
    return report
