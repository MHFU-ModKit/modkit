# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A program as source text, one Line per row of it.

    lines = render(prog)                  # or render(prog, "h3"): links as that header sees them
    text = "\\n".join(l.text for l in lines)
    code = render_nodes(nodes)            # new code alone: a snippet, no items around it

A name, then its operands by position. A block's arms sit level with its opener and a dedent
closes it; its count and the numbering of its markers are the tree's. u16 operands are hex, a
list slot that is empty is `-`, a word outside the program is `extern ADDR`, an operand that is
a Sym is `@label`. Data and blobs are rows of bytes, a label before the colon.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from mhfu_ai_script import ir
from mhfu_ai_script.opcodes import BLOCKS, END_KINDS, Flow, Opcode, operands, slot

__all__ = ["Line", "entry_text", "ranges", "render", "render_nodes"]

_INDENT = "  "
_ROW = 16
"""Bytes per row of data."""


@dataclass(frozen=True)
class Line:
    node: str | None
    """The id of the node the line is: an instruction, a block's opener, an arm."""
    depth: int
    text: str
    """With its indentation, so that the lines joined are the source."""
    pc: int | None
    """The native address of the bytes the line stands for."""
    kind: str
    """condition, action, random, flow, state, structure or data."""
    target: str | None
    """The id of the first node of the routine a call, goto or walk line leads to, when its
    entry resolves to one."""


def _kind(opcode: Opcode) -> str:
    if opcode.flow is not Flow.NEXT:
        return "flow"
    return {"wait": "action", "other": "structure"}.get(opcode.kind, opcode.kind)


def _value(opcode: Opcode, name: str, value: ir.Value, size: int) -> str:
    if isinstance(value, ir.Sym):
        return f"@{value.label}"
    if opcode.flow is Flow.END and name == "kind":
        return END_KINDS.get(value, str(value))
    return f"0x{value:04X}" if size == 2 else str(value)


def _args(opcode: Opcode, layout: str, args: Mapping[str, ir.Value]) -> list[str]:
    return [
        _value(opcode, operand.name, args[operand.name], operand.size)
        for operand in operands(layout)
    ]


def entry_text(entry: ir.Entry) -> str:
    """A table entry as source text: `-`, `extern 0x...` or the routine name."""
    match entry:
        case None:
            return "-"
        case ir.External(addr):
            return f"extern 0x{addr:08X}"
        case _:
            return entry


def ranges(values: Iterable[int]) -> str:
    """Map types as `0-4,6,9-10`."""
    out: list[list[int]] = []
    for value in sorted(values):
        if out and out[-1][1] == value - 1:
            out[-1][1] = value
        else:
            out.append([value, value])
    return ",".join(str(first) if first == last else f"{first}-{last}" for first, last in out)


def _rows(data: bytes) -> list[str]:
    return [data[offset : offset + _ROW].hex(" ") for offset in range(0, len(data), _ROW)]


class _Links:
    """Where a routine-naming operand leads, as the headers that run the routine see it."""

    def __init__(self, program: ir.Program, header: str | None) -> None:
        self.program = program
        self.only = header
        self.tables = program.tables()
        self.headers = {header.name: header for header in program.headers()}
        if header is not None and header not in self.headers:
            raise KeyError(header)
        self.first = {
            routine.name: routine.body[0].id for routine in program.routines() if routine.body
        }
        self._reach: dict[str, tuple[str, ...]] | None = None

    def target(self, routine: str, node: ir.Node) -> str | None:
        if self.only is not None:
            seen = [self.headers[self.only]]
        else:
            if self._reach is None:
                self._reach = self.program.reach()
            seen = [self.headers[header_name] for header_name in self._reach.get(routine, ())]
        for ref in ir.refs(node):
            if ref.kind in ("stages", "route"):
                continue
            names = {self.program.entry(header, ref, self.tables) for header in seen} - {None}
            if len(names) == 1:
                return self.first.get(next(iter(names)) or "")
            return None
        return None


class _Writer:
    def __init__(self, program: ir.Program, header: str | None) -> None:
        self.links = _Links(program, header)
        self.out: list[Line] = []

    def add(
        self,
        depth: int,
        text: str,
        kind: str,
        node: str | None = None,
        pc: int | None = None,
        target: str | None = None,
    ) -> None:
        self.out.append(Line(node, depth, _INDENT * depth + text, pc, kind, target))

    def body(self, routine: str, nodes: list[ir.Node], depth: int) -> None:
        for node in nodes:
            if isinstance(node, ir.Insn):
                opcode = node.opcode
                text = " ".join(
                    [opcode.name, *_args(opcode, opcode.plain_layout(node.args), node.args)]
                )
                self.add(
                    depth, text, _kind(opcode), node.id, node.pc, self.links.target(routine, node)
                )
            else:
                self.block(routine, node, depth)

    def block(self, routine: str, block: ir.Block, depth: int) -> None:
        opcode, kind = block.opcode, _kind(block.opcode)
        args = [
            _value(opcode, operand.name, block.args[operand.name], operand.size)
            for operand in opcode.opener
        ]
        self.add(depth, " ".join([opcode.name, *args]), kind, block.id, block.pc)
        self.body(routine, block.head, depth + 1)
        for arm in block.arms:
            name = BLOCKS[opcode.shape][arm.sub]
            text = " ".join([name, *_args(opcode, opcode.layout(arm.sub), arm.args)])
            self.add(depth, text, kind, arm.id, arm.pc)
            self.body(routine, arm.body, depth + 1)

    def rows(self, depth: int, data: bytes, address: int | None, labels: Mapping[int, str]) -> None:
        """Rows of bytes, a label before the colon on the row it names."""
        cuts = sorted({0, *labels, len(data)})
        for start, stop in zip(cuts, cuts[1:], strict=False):
            for index, row in enumerate(_rows(data[start:stop])):
                head = labels[start] if index == 0 and start in labels else ""
                row_address = None if address is None else address + start + index * _ROW
                self.add(depth, f"{head}: {row}", "data", None, row_address)

    def item(self, item: ir.Item) -> None:
        match item:
            case ir.Routine():
                self.add(0, f"routine {item.name}", "structure", None, item.address)
                self.body(item.name, item.body, 1)
                if item.tail:
                    tail = _rows(item.tail)
                    self.add(1, f"tail {tail[0]}", "data")
                    for row in tail[1:]:
                        self.add(1, f": {row}", "data")
            case ir.Table():
                slots = " ".join(entry_text(entry) for entry in item.slots)
                self.add(
                    0,
                    f"table {item.name}:" + (f" {slots}" if slots else ""),
                    "structure",
                    None,
                    item.address,
                )
            case ir.Data():
                self.add(0, f"data {item.name}", "structure", None, item.address)
                self.rows(
                    1,
                    item.data,
                    item.address,
                    {offset: name for name, offset in item.labels.items()},
                )
            case ir.Blob():
                self.add(0, "blob", "structure", None, item.address)
                self.rows(1, item.data, item.address, {})
            case ir.Header():
                variants = f" variants {ranges(item.variants)}" if item.variants else ""
                self.add(0, f"header {item.name}{variants}", "structure", None, item.address)
                for field_index, entry in enumerate(item.fields):
                    self.add(1, f"{slot(field_index).name} {entry_text(entry)}", "structure")


def render(program: ir.Program, header: str | None = None) -> list[Line]:
    """The program's source, one line per row. `header` names the header that links resolve
    through; by default a link is given where every header that runs the routine agrees."""
    writer = _Writer(program, header)
    region = f"row {program.row} at 0x{program.base:08X}"
    if program.end:
        region += f" end 0x{program.end:08X} sha1 {program.sha1}"
    writer.add(0, region, "structure")
    for item in program.items:
        writer.item(item)
    return writer.out


def render_nodes(nodes: Sequence[ir.Node]) -> list[Line]:
    """The source of nodes alone, as `parse.nodes` reads them; links are not resolved."""
    writer = _Writer(ir.Program(0, 0, []), None)
    writer.body("", list(nodes), 0)
    return writer.out
