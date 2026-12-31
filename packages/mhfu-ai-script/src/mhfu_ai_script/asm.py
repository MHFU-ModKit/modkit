# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Encode a Program back into bytes.

    image = assemble(prog)              # at the native base: the bytes the game has
    moved = image.placed_at(0x00100000)        # the same bytes placed elsewhere, pointers rebased

A block opener the game's scan would misread (`walk.swallowed`) gets a `nop` in front of it.
No program of the game's has one, so theirs are unchanged.

A native item that fits its place stays there (a routine that does not first gives up zero
bytes of its tail); the ones that do not, and the new items, follow the native region, 8-aligned
in program order, a header that grew last. An unresolved `Sym` is an error: `edit.resolve` first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from mhfu_ai_script import ir, walk
from mhfu_ai_script.opcodes import (
    BY_NAME,
    CLOSE,
    COUNT,
    COUNTED,
    derived_count,
    marker_sub,
    operands,
)

__all__ = ["AssembleError", "Image", "assemble"]

_ALIGN = 8
_PAD = bytes([BY_NAME["nop"].code])


class AssembleError(ValueError):
    """A program that cannot be encoded as it stands."""


@dataclass
class Image:
    """A program's bytes, written for `base`."""

    data: bytes
    base: int
    relocs: list[int]
    """The offsets of the pointer words that move with the image, each a u32 address in it."""
    headers: dict[int, int]
    """The offset of each header, by its native address."""
    origin: dict[int, int]
    """The offset of every native address an instruction, marker or block end sits at, so a live
    address (a resume or return slot) can be rebased."""
    nodes: dict[str, tuple[int, int]]
    """Offset and length of the bytes of each node id: an instruction, a block's opener, a
    marker."""
    items: dict[str, tuple[int, int]] = field(default_factory=dict)
    """Offset and length of each named item."""
    closes: dict[str, int] = field(default_factory=dict)
    """The offset of each block's closing marker, by block id."""
    pads: dict[str, int] = field(default_factory=dict)
    """The offset of the `nop` in front of each padded opener, by block id."""

    def placed_at(self, base: int) -> bytes:
        """The bytes placed at `base`: header and list words rebased, External words kept."""
        out = bytearray(self.data)
        delta = base - self.base
        for off in self.relocs:
            word = int.from_bytes(out[off : off + 4], "little") + delta
            out[off : off + 4] = (word & 0xFFFF_FFFF).to_bytes(4, "little")
        return bytes(out)


@dataclass
class _Piece:
    """One item's bytes, its pointer words and the native addresses inside it."""

    data: bytearray = field(default_factory=bytearray)
    fixups: list[tuple[int, str]] = field(default_factory=list)
    """Offset in the piece of a word that holds the address of the named item."""
    starts: list[tuple[int, int]] = field(default_factory=list)
    """A native address where an instruction starts and its offset in the piece."""
    ends: list[tuple[int, int]] = field(default_factory=list)
    """The same for where one ends."""
    nodes: dict[str, tuple[int, int]] = field(default_factory=dict)
    closes: dict[str, int] = field(default_factory=dict)
    pads: dict[str, int] = field(default_factory=dict)
    labels: dict[str, int] = field(default_factory=dict)


def _bytes(
    what: str,
    layout: str,
    args: Mapping[str, ir.Value],
    derived: Mapping[str, int] | None = None,
) -> bytes:
    """The operands of `layout` from `args`, in order; `derived` supplies the ones the tree
    implies, which `args` must leave out."""
    derived = derived or {}
    ops = operands(layout)
    names = [operand.name for operand in ops if operand.name not in derived]
    if set(args) != set(names):
        raise AssembleError(f"{what} takes {names}, not {sorted(args)}")
    out = bytearray()
    for operand in ops:
        value = derived[operand.name] if operand.name in derived else args[operand.name]
        if isinstance(value, ir.Sym):
            raise AssembleError(
                f"{what}: {operand.name} is the label {value.label!r}; call edit.resolve first"
            )
        try:
            out += value.to_bytes(operand.size, "big", signed=operand.signed)
        except OverflowError:
            raise AssembleError(
                f"{what}: {operand.name} {value} does not fit {operand.size} byte(s)"
            ) from None
    return bytes(out)


class _Routine:
    """The bytes of a routine's nodes."""

    def __init__(self) -> None:
        self.piece = _Piece()
        self.padded: set[int] = set()
        """The `id()` of the blocks `routine` puts a `nop` in front of."""

    def routine(self, body: list[ir.Node]) -> None:
        self.padded = {id(block) for block in walk.swallowed(body)}
        self.nodes(body)

    def emit(self, raw: bytes, pc: int | None, nid: str = "") -> None:
        offset = len(self.piece.data)
        self.piece.data += raw
        if pc is not None:
            self.piece.starts.append((pc, offset))
            self.piece.ends.append((pc + len(raw), offset + len(raw)))
        if nid:
            self.piece.nodes[nid] = (offset, len(raw))

    def nodes(self, body: list[ir.Node]) -> None:
        for node in body:
            if isinstance(node, ir.Insn):
                self.insn(node)
            else:
                self.block(node)

    def insn(self, insn: ir.Insn) -> None:
        opcode = insn.opcode
        if opcode.coded:
            raise AssembleError(f"{opcode.name} opens a block, which a Block holds")
        raw = bytes([opcode.code]) + _bytes(opcode.name, opcode.plain_layout(insn.args), insn.args)
        self.emit(raw, insn.pc, insn.id)

    def block(self, block: ir.Block) -> None:
        opcode, shape = block.opcode, block.opcode.shape
        if not opcode.coded:
            raise AssembleError(f"{opcode.name} is a plain instruction, not a block")
        count = derived_count(shape, [arm.sub for arm in block.arms])
        derived = {COUNT: count} if shape in COUNTED and count is not None else {}
        pad = len(self.piece.data) if id(block) in self.padded else None
        if pad is not None:
            self.emit(_PAD, None)
        self.emit(
            bytes([opcode.code, 0]) + _bytes(opcode.name, opcode.args, block.args, derived),
            block.pc,
            block.id,
        )
        if pad is not None:
            self.piece.pads[block.id] = pad
            if block.pc is not None:  # a run that resumes at the opener runs the pad too
                self.piece.starts.append((block.pc, pad))
        self.nodes(block.head)
        for arm_index, arm in enumerate(block.arms):
            sub = marker_sub(shape, arm.sub, arm_index)
            if opcode.role(sub) != "mid":
                raise AssembleError(f"{opcode.name} has no marker {sub} to start an arm with")
            what = f"{opcode.name}.{opcode.mnemonic(sub).rpartition('.')[2]}"
            self.emit(
                bytes([opcode.marker, sub]) + _bytes(what, opcode.layout(sub), arm.args),
                arm.pc,
                arm.id,
            )
            self.nodes(arm.body)
        if block.id:
            self.piece.closes[block.id] = len(self.piece.data)
        self.emit(bytes([opcode.marker, CLOSE[shape]]), block.close)


def _words(entries: list[ir.Entry]) -> _Piece:
    """The words of a list or a header's fields."""
    piece = _Piece()
    for index, entry in enumerate(entries):
        match entry:
            case None:
                word = 0
            case ir.External(addr):
                word = addr
            case str(name):
                piece.fixups.append((4 * index, name))
                word = 0
        piece.data += word.to_bytes(4, "little")
    return piece


def _piece(item: ir.Item) -> _Piece:
    match item:
        case ir.Routine():
            enc = _Routine()
            enc.routine(item.body)
            enc.piece.data += item.tail
            return enc.piece
        case ir.Table():
            return _words(item.slots)
        case ir.Header():
            return _words(item.fields)
        case ir.Data():
            return _Piece(bytearray(item.data), labels=dict(item.labels))
        case ir.Blob():
            return _Piece(bytearray(item.data))


def _name(item: ir.Item) -> str | None:
    return None if isinstance(item, ir.Blob) else item.name


def _fits(item: ir.Item, piece: _Piece, room: int | None) -> bool:
    """Whether the piece fits `room` bytes (None: any), a routine giving up the zero bytes at the
    end of its tail if that is what it takes."""
    if room is None or len(piece.data) <= room:
        return True
    zeros = len(item.tail) - len(item.tail.rstrip(b"\0")) if isinstance(item, ir.Routine) else 0
    if len(piece.data) - room <= zeros:
        del piece.data[room:]
        return True
    return False


def _layout(program: ir.Program, pieces: list[_Piece]) -> tuple[list[int], int]:
    """The offset of each item and the size of the whole: a native item stays where it was if
    it fits up to the next native item; the others follow the native region."""
    native = sorted(
        (item.address - program.base, item_index)
        for item_index, item in enumerate(program.items)
        if item.address is not None
    )
    limit = program.end - program.base if program.end else None
    where: dict[int, int] = {}
    moved: list[int] = []
    for rank, (off, item_index) in enumerate(native):
        if off < 0:
            raise AssembleError(
                f"{_name(program.items[item_index])} lies before the program's base"
            )
        nxt = native[rank + 1][0] if rank + 1 < len(native) else limit
        if _fits(program.items[item_index], pieces[item_index], None if nxt is None else nxt - off):
            where[item_index] = off
        else:
            moved.append(item_index)
    end = limit or max(
        (where[item_index] + len(pieces[item_index].data) for item_index in where), default=0
    )
    grown = [item_index for item_index in moved if isinstance(program.items[item_index], ir.Header)]
    new = [item_index for item_index, item in enumerate(program.items) if item.address is None]
    for item_index in sorted({*moved, *new} - set(grown)) + grown:
        end = -(-end // _ALIGN) * _ALIGN
        where[item_index] = end
        end += len(pieces[item_index].data)
    return [where[item_index] for item_index in range(len(program.items))], end


def assemble(program: ir.Program, base: int | None = None) -> Image:
    """The bytes of the program, written for `base` (by default its native one)."""
    base = program.base if base is None else base
    pieces = [_piece(item) for item in program.items]
    offsets, size = _layout(program, pieces)
    data = bytearray(size)
    img = Image(b"", base, [], {}, {}, {})
    names: dict[str, int] = {}

    def claim(name: str, offset: int) -> None:
        if name in names:
            raise AssembleError(f"{name} names two things")
        names[name] = offset

    for item, piece, off in zip(program.items, pieces, offsets, strict=True):
        data[off : off + len(piece.data)] = piece.data
        name = _name(item)
        if name is not None:
            img.items[name] = (off, len(piece.data))
            claim(name, off)
        for label, piece_offset in piece.labels.items():
            if (label, piece_offset) != (name, 0):  # a data run's first label may be its own name
                claim(label, off + piece_offset)
        img.nodes |= {
            nid: (off + node_offset, node) for nid, (node_offset, node) in piece.nodes.items()
        }
        img.closes |= {nid: off + close_offset for nid, close_offset in piece.closes.items()}
        img.pads |= {nid: off + pad for nid, pad in piece.pads.items()}
    starts: dict[int, int] = {}
    ends: dict[int, int] = {}
    for item, piece, off in zip(program.items, pieces, offsets, strict=True):
        for piece_offset, name in piece.fixups:
            if name not in names:
                raise AssembleError(f"nothing is named {name}")
            data[off + piece_offset : off + piece_offset + 4] = (base + names[name]).to_bytes(
                4, "little"
            )
            img.relocs.append(off + piece_offset)
        if isinstance(item, ir.Header) and item.address is not None:
            img.headers[item.address] = off
        for pc, piece_offset in piece.starts:
            starts[pc] = off + piece_offset
        for pc, piece_offset in piece.ends:
            ends[pc] = off + piece_offset
    img.origin = ends | starts
    img.relocs.sort()
    img.data = bytes(data)
    return img
