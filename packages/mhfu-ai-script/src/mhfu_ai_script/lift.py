# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Lift a species row's script bytes into a Program.

    prog = lift(Scripts(game, 75), 75)        # one row; lift_all(sc) every row of the overlay

A row's region runs from its lowest item to the end of its last header. Each item owns its bytes
up to the next item, a start of any row the overlay serves bounding it (siblings interleave their
variant-private items), and bytes no item owns, the float parameters after a header and another
row's items, are kept as Blobs. A routine's bytes past its last instruction are its tail. Native
list words stay as they are: a pointer inside the region becomes the item's name, one outside it
(the overlay's bss) an External. Routines become trees by a strict bracket parse: a marker
belongs to the innermost open block.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mhfu.files import em_label

from mhfu_ai_script import disasm, ir
from mhfu_ai_script.disasm import BadScript, Scripts
from mhfu_ai_script.opcodes import (
    COUNT,
    NUMBERED,
    OPCODES,
    Opcode,
    Shape,
    derived_count,
    marker_sub,
    slot,
)

__all__ = ["LiftError", "lift", "lift_all", "routine"]

_HEADLESS = frozenset({Shape.SWITCH, Shape.RANDOM, Shape.BUCKET, Shape.ZONE})
"""Shapes whose first marker follows the header with nothing between."""


class LiftError(ValueError):
    """Bytes the program model does not cover."""


@dataclass
class _Frame:
    block: ir.Block
    outer: list[ir.Node]
    """The list the block sits in."""
    body: list[ir.Node]
    """Where nodes go now: the head, or the last arm's body."""
    count: int | None
    """The opener's `n`, which the arms must add up to."""


def _tree(row: int, insns: Sequence[disasm.Insn]) -> list[ir.Node]:
    """The nodes of a routine's instructions by a strict bracket parse."""
    out: list[ir.Node] = []
    stack: list[_Frame] = []
    cur = out
    for ins in insns:
        opcode, role = ins.opcode, ins.role
        nid = f"{row}:{ins.pc:08X}"
        if role is None:
            cur.append(ir.Insn(opcode, dict(ins.args), nid, ins.pc))
        elif role == "open":
            args: dict[str, ir.Value] = {
                operand.name: ins.args[operand.name] for operand in opcode.opener
            }
            block = ir.Block(opcode, args, [], [], nid, ins.pc)
            cur.append(block)
            stack.append(_Frame(block, cur, block.head, ins.args.get(COUNT)))
            cur = block.head
        else:
            if not stack or stack[-1].block.opcode.marker != opcode.code:
                raise LiftError(f"{ins.mnemonic} at 0x{ins.pc:08X} belongs to no open block")
            frame = stack[-1]
            block = frame.block
            shape, sub = block.opcode.shape, ins.sub or 0
            if role == "mid":
                if not block.arms and block.head and shape in _HEADLESS:
                    raise LiftError(f"nodes between {block.opcode.name} and its first marker")
                kind = 1 if shape in NUMBERED else sub
                if marker_sub(shape, kind, len(block.arms)) != sub:
                    raise LiftError(f"{ins.mnemonic} at 0x{ins.pc:08X} is out of order")
                arm = ir.Arm(kind, dict(ins.args), [], nid, ins.pc)
                block.arms.append(arm)
                frame.body = cur = arm.body
            else:
                count = derived_count(shape, [arm.sub for arm in block.arms])
                if count != frame.count:
                    raise LiftError(
                        f"{block.opcode.name} at 0x{block.pc:08X} counts {frame.count}, not {count}"
                    )
                block.close = ins.pc
                stack.pop()
                cur = frame.outer
    if stack:
        raise LiftError(
            f"{stack[-1].block.opcode.name} at 0x{stack[-1].block.pc:08X} is never closed"
        )
    return out


def routine(
    read: disasm.Reader,
    entry: int,
    row: int = 0,
    dec: disasm.Routine | None = None,
    table: Mapping[int, Opcode] = OPCODES,
) -> tuple[list[ir.Node], int]:
    """The tree of the routine at `entry` and where its last instruction ends; `row` prefixes
    the node ids, `dec` is the routine decoded already, `table` the game's opcodes."""
    dec = disasm.decode(read, entry, table) if dec is None else dec
    if not dec.clean or not dec.insns:
        why = dec.problems[0].text if dec.problems else "no instructions"
        raise LiftError(f"the routine at 0x{entry:08X} does not decode: {why}")
    stop = max(insn.pc + insn.length for insn in dec.insns)
    insns: list[disasm.Insn] = []
    pc = entry
    try:
        while pc < stop:
            insns.append(disasm.fetch(read, pc, table))
            pc += insns[-1].length
        if pc != stop:
            raise LiftError(f"the routine at 0x{entry:08X} does not end where its flow does")
        return _tree(row, insns), stop
    except BadScript as error:
        raise LiftError(f"the routine at 0x{entry:08X}: {error}") from error


class _Lifter:
    def __init__(self, scripts: Scripts) -> None:
        self.scripts = scripts
        self.ovl = scripts.ovl
        self.read = scripts.read
        self.data = range(self.ovl.text.stop, self.ovl.initialised.stop)
        self.fence = sorted(set().union(*(self._starts(row) for row in scripts.rows)))

    def _starts(self, row: int) -> set[int]:
        """Where the items a row's headers point at begin: the headers, their lists and every
        list word that points into the overlay's data."""
        out: set[int] = set()
        for address in self.scripts.variants(row):
            header = self.scripts.header_in(address)
            out.add(address)
            out.update(pointer for pointer in header.fields if pointer in self.data)
            out.update(
                pointer
                for pointer_list in header.pointers.values()
                for pointer in pointer_list
                if pointer in self.data
            )
        return out

    def _kinds(self, headers: dict[int, disasm.Header]) -> dict[int, str]:
        """Routine, data or idle (to be decoded), by the address a list word names. A walk list
        mixes routines and stage arrays: a slot some walk names is known, any other is idle. An
        address the lists disagree on is a routine."""
        routines: set[int] = set()
        data: set[int] = set()
        idle: set[int] = set()
        for address, header in headers.items():
            listing = self.scripts.listing(address)
            named = set(listing.routines)
            data.update(pointer for pointer in listing.stages if pointer in self.data)
            for field_index, pointer_list in header.pointers.items():
                kind = slot(field_index).kind
                for pointer in (pointer for pointer in pointer_list if pointer in self.data):
                    if kind == "routines":
                        routines.add(pointer)
                    elif kind == "data":
                        data.add(pointer)
                    elif pointer in named:
                        routines.add(pointer)
                    elif pointer not in listing.stages:
                        idle.add(pointer)
        return {
            **dict.fromkeys(data, "data"),
            **dict.fromkeys(idle - routines - data, "idle"),
            **dict.fromkeys(routines, "routine"),
        }

    def program(self, row: int) -> ir.Program:
        scripts, ovl = self.scripts, self.ovl
        variants = scripts.variants(row)
        headers = {address: scripts.header_in(address) for address in sorted(variants)}
        kinds = self._kinds(headers)
        starts: dict[int, str] = {address: "header" for address in headers}
        for header in headers.values():
            starts.update((pointer, "table") for pointer in header.fields if pointer in self.data)
        for word, region_kind in kinds.items():
            starts.setdefault(word, region_kind)
        low = min(starts)
        high = max(header.address + 4 * len(header.fields) for header in headers.values())
        if max(starts) >= high:
            raise LiftError(f"row {row} has items after its last header")
        fence = sorted({*self.fence, *starts})

        def reach(address: int) -> int:
            index = bisect_right(fence, address)
            return min(fence[index], high) if index < len(fence) else high

        end = {
            start: (
                start + 4 * len(headers[start].fields) if region_kind == "header" else reach(start)
            )
            for start, region_kind in starts.items()
        }
        words = {
            start: [ovl.u32(start + 4 * index) for index in range((end[start] - start) // 4)]
            for start, region_kind in starts.items()
            if region_kind == "table"
        }
        names = self._names(headers, starts, words, low)

        def entry(word: int) -> ir.Entry:
            if word == 0:
                return None
            return names[word] if word in names else ir.External(word)

        items: list[ir.Item] = []
        pos = low
        for start in sorted(starts):
            if start < pos:
                raise LiftError(
                    f"row {row}: the item at 0x{start:08X} starts inside the one before"
                )
            if start > pos:
                items.append(ir.Blob(ovl.read(pos, start - pos), pos))
            stop, kind = end[start], starts[start]
            if kind == "header":
                header = headers[start]
                items.append(
                    ir.Header(
                        names[start],
                        [entry(pointer) for pointer in header.fields],
                        variants[start],
                        start,
                    )
                )
            elif kind == "table":
                if (stop - start) % 4:
                    raise LiftError(f"row {row}: the list at 0x{start:08X} is not whole words")
                items.append(ir.Table(names[start], [entry(word) for word in words[start]], start))
            elif (routine := self._routine_item(row, names[start], start, stop, kind)) is not None:
                items.append(routine)
            else:
                self._data(items, names[start], start, ovl.read(start, stop - start))
            pos = stop
        region = ovl.read(low, high - low)
        return ir.Program(row, low, items, high, hashlib.sha1(region).hexdigest())

    @staticmethod
    def _data(items: list[ir.Item], name: str, address: int, chunk: bytes) -> None:
        """Data at `address`, joining the data run before it when that ends here."""
        last = items[-1] if items else None
        if (
            isinstance(last, ir.Data)
            and last.address is not None
            and last.address + len(last.data) == address
        ):
            last.labels[name] = len(last.data)
            last.data += chunk
        else:
            items.append(ir.Data(name, chunk, {name: 0}, address))

    def _routine_item(
        self, row: int, name: str, start: int, limit: int, kind: str
    ) -> ir.Routine | None:
        """The routine at `start`, owning bytes up to `limit`. None for data, and for an unnamed
        walk slot whose bytes are no routine or run past their item; any other that does not lift
        is an error."""
        if kind == "data":
            return None
        try:
            body, stop = routine(self.read, start, row, self.scripts.decode(start))
            if stop > limit:
                raise LiftError(f"the routine at 0x{start:08X} runs into the next item")
        except LiftError as err:
            if kind == "routine":
                raise LiftError(f"row {row}: {err}") from err
            return None
        return ir.Routine(name, body, self.ovl.read(stop, limit - stop), start)

    def _names(
        self,
        headers: dict[int, disasm.Header],
        starts: dict[int, str],
        words: dict[int, list[int]],
        low: int,
    ) -> dict[int, str]:
        """A name for every item and data label, from the first list slot that names it: the
        first header's plainly, a later header's with its position in front."""
        names: dict[int, str] = {}
        for header_index, (address, header) in enumerate(headers.items()):
            pre = "" if header_index == 0 else f"h{header_index}_"
            names[address] = f"h{header_index}"
            for field_index, pointer in enumerate(header.fields):
                if pointer not in words:
                    continue
                slot_info = slot(field_index)
                names.setdefault(pointer, f"{pre}{slot_info.name}_l")
                for slot_index, word in enumerate(words[pointer]):
                    if word in starts and word not in names:
                        names[word] = f"{pre}{slot_info.name}_{slot_index}"
        for start in starts:
            names.setdefault(start, f"x{start - low:X}")
        return names


def lift(scripts: Scripts, row: int | None = None) -> ir.Program:
    """The program of one species row, by default the overlay's own."""
    row = scripts.species if row is None else row
    if row not in scripts.rows:
        raise ValueError(f"{em_label(scripts.species)} does not serve species row {row}")
    return _Lifter(scripts).program(row)


def lift_all(scripts: Scripts) -> dict[int, ir.Program]:
    """A program for every species row the overlay serves."""
    lifter = _Lifter(scripts)
    return {row: lifter.program(row) for row in scripts.rows}
