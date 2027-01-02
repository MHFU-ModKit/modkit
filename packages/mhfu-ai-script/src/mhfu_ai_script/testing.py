# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A tiny synthetic AI script (two routines, a route, two lists, a header) for tests."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

from mhfu import addresses
from mhfu.testing import words_text

from mhfu_ai_script import asm, edit, ir, lift
from mhfu_ai_script.container import IMAGE_OFF
from mhfu_ai_script.disasm import SENTINEL, VARIANTS
from mhfu_ai_script.editset import Anchor, EditSet, Insert, set_args
from mhfu_ai_script.opcodes import FIRST_DEEP, LISTS, Opcode, Shape, operands

__all__ = [
    "ENTITY_BASE",
    "FAKE_BASE",
    "FAKE_SIZE",
    "HEADER_OFFSET",
    "LOAD_ADDRESS",
    "NATIVE_BASE",
    "NATIVE_REGION",
    "PROGRAM_BASE",
    "PUSH_ADDRESS",
    "ROW",
    "TWO_HEADER_ROW",
    "edited_program",
    "enraged_after_hub",
    "first_enter",
    "native",
    "numbered",
    "opcode_nodes",
    "plain",
    "program_of",
    "poke_bytes",
    "sample_program",
    "shared_list_program",
    "two_header_program",
]

FAKE_BASE = addresses.RAM.start + 0x1BB_0000
"""The first byte of a fake game's memory, below SCRIPT_HEADERS."""
NATIVE_BASE = FAKE_BASE + 0x1000
"""Where the synthetic native region sits."""
ENTITY_BASE = FAKE_BASE + 0x40000
"""Where a fake game's first entity sits."""
ROW = 5
"""The species row of the synthetic program."""
PUSH_ADDRESS = int(addresses.SCRIPT_PUSH)
LOAD_ADDRESS = PUSH_ADDRESS + IMAGE_OFF
"""Where a pushed container's image loads."""
HEADER_OFFSET = 56
"""The script header's offset in the image."""
FAKE_SIZE = int(addresses.CLI_BRIDGE_BLOCK) - FAKE_BASE
"""Bytes of a fake game's memory."""


NATIVE_REGION = (
    bytes.fromhex("0500010005000200ff00")  # base_0: two enters, an end
    + bytes(6)
    + bytes.fromhex("3900050003003901050004003902ff00")  # base_1: if / else
    + bytes(range(1, 9))  # route
    + words_text([NATIVE_BASE, NATIVE_BASE + 0x10])  # base_l
    + words_text([NATIVE_BASE + 0x20, 0])  # walk_l
    + words_text([NATIVE_BASE + 0x28, 0, NATIVE_BASE + 0x30])  # h0: base, -, walk
    + bytes.fromhex("0000803f00000040")  # its floats
)
"""The game's bytes the program is lifted from."""


def sample_program() -> tuple[ir.Program, asm.Image]:
    """The synthetic program lifted from `NATIVE_REGION`, and its assembled image."""
    base = NATIVE_BASE

    def read(address: int) -> int:
        offset = address - base
        return NATIVE_REGION[offset] if 0 <= offset < len(NATIVE_REGION) else SENTINEL

    body0, end0 = lift.routine(read, base, ROW)
    body1, _ = lift.routine(read, base + 0x10, ROW)
    items: list[ir.Item] = [
        ir.Routine("base_0", body0, NATIVE_REGION[end0 - base : 0x10], base),
        ir.Routine("base_1", body1, b"", base + 0x10),
        ir.Data("route", NATIVE_REGION[0x20:0x28], {"route": 0}, base + 0x20),
        ir.Table("base_l", ["base_0", "base_1"], base + 0x28),
        ir.Table("walk_l", ["route", None], base + 0x30),
        ir.Header("h0", ["base_l", None, "walk_l"], tuple(range(17)), base + 0x38),
        ir.Blob(NATIVE_REGION[0x44:0x4C], base + 0x44),
    ]
    program = ir.Program(ROW, base, items, base + len(NATIVE_REGION))
    return program, asm.assemble(program)


TWO_HEADER_ROW = 0x2A
"""The species row of `two_header_program`."""
TWO_HEADER_BASE = int(addresses.AI_OVERLAY) + 0x1000
"""Where `two_header_program`'s native region sits."""
TWO_HEADER_REGION = (
    bytes.fromhex("0500010005000200ff00")  # r0: two enters and an end
    + bytes(6)
    + words_text([TWO_HEADER_BASE, 0])  # base_l: r0 and an empty slot
    + words_text([TWO_HEADER_BASE + 0x10, TWO_HEADER_BASE + 0x10])  # h0 and h1
)
"""The bytes `two_header_program` is lifted from."""


def two_header_program() -> tuple[ir.Program, asm.Image]:
    """Two headers over one list, for map types 0-4 and 5-16, and its assembled image."""
    base = TWO_HEADER_BASE

    def read(address: int) -> int:
        offset = address - base
        return TWO_HEADER_REGION[offset] if 0 <= offset < len(TWO_HEADER_REGION) else SENTINEL

    body, end = lift.routine(read, base, TWO_HEADER_ROW)
    items: list[ir.Item] = [
        ir.Routine("r0", body, TWO_HEADER_REGION[end - base : 0x10], base),
        ir.Table("base_l", ["r0", None], base + 0x10),
        ir.Header("h0", ["base_l"], tuple(range(5)), base + 0x18),
        ir.Header("h1", ["base_l"], tuple(range(5, VARIANTS)), base + 0x1C),
    ]
    program = ir.Program(TWO_HEADER_ROW, base, items, base + len(TWO_HEADER_REGION))
    return program, asm.assemble(program)


def edited_program() -> tuple[ir.Program, asm.Image]:
    """The program with a new enter in front of base_0, which moves its other instructions."""
    program, _ = sample_program()
    edit.put(program, "base_0", [edit.insn("enter", 0, 9, 0)], 0)
    return program, asm.assemble(program)


PROGRAM_BASE = 0x0010_0000
"""Where `native` puts a hand-built program."""


def _free_run(data: bytes, wanted: bytes, taken: list[tuple[int, int]]) -> int:
    """Where `wanted` is in `data` outside every `(offset, size)` of `taken`: a blob that
    looks like padding must not be taken for an item's bytes."""
    start = data.find(wanted)
    while start >= 0:
        if all(start + len(wanted) <= off or off + size <= start for off, size in taken):
            return start
        start = data.find(wanted, start + 1)
    raise ValueError("the blob is in no free run of the image")


def native(
    program: ir.Program, *, tails: bool = False, pc_ids: bool = False, sha1: bool = False
) -> ir.Program:
    """Give a program the ids, addresses, `pc`, `close` and `end` a lift has, from its own layout.
    `tails` makes a routine's padding up to the next item its tail, `pc_ids` names each node
    `{row}:{pc:08X}`, `sha1` sets the program's hash."""
    for position, node in enumerate(program.nodes()):
        node.id = f"t{position}" if pc_ids else node.id or f"n{position}"
    img = asm.assemble(program)
    if tails:
        order = sorted(img.items.values())
        for routine in program.routines():
            offset, size = img.items[routine.name]
            following = next((start for start, _ in order if start > offset), len(img.data))
            routine.tail += bytes(following - offset - size)
        img = asm.assemble(program)
    taken = list(img.items.values())
    for item in program.items:
        if isinstance(item, ir.Blob):
            start = _free_run(img.data, item.data, taken)
            taken.append((start, len(item.data)))
            item.address = PROGRAM_BASE + start
        else:
            item.address = PROGRAM_BASE + img.items[item.name][0]
    for node in program.nodes():
        node.pc = PROGRAM_BASE + img.nodes[node.id][0]
        if isinstance(node, ir.Block):
            node.close = PROGRAM_BASE + img.closes[node.id]
    if pc_ids:
        for node in program.nodes():
            node.id = f"{program.row}:{node.pc:08X}"
    program.end = PROGRAM_BASE + len(img.data)
    if sha1:
        program.sha1 = hashlib.sha1(asm.assemble(program).data).hexdigest()
    return program


def numbered(program: ir.Program) -> ir.Program:
    """Name each node `{row}:{number:08X}`, as a lift does by the address."""
    for number, node in enumerate(program.nodes()):
        node.id = f"{program.row}:{number:08X}"
    return program


def opcode_nodes(opcode: Opcode, *, filled: bool = False) -> list[ir.Node]:
    """Nodes of the opcode with every operand 0: one per layout of a plain opcode. `filled` puts
    a nop in a block's head and in the arms that can hold one."""
    if opcode.shape is Shape.PLAIN:
        out: list[ir.Node] = []
        for key in (None, *opcode.sub_layouts):
            args: dict[str, ir.Value] = dict.fromkeys(
                (operand.name for operand in operands(opcode.layout(key))), 0
            )
            if key is not None:
                args[next(iter(args))] = key
            out.append(ir.Insn(opcode, args))
        return out

    def body() -> list[ir.Node]:
        return [edit.insn("nop")] if filled else []

    case: dict[str, ir.Value] = dict.fromkeys(
        (operand.name for operand in operands(opcode.label)), 16
    )
    match opcode.shape:
        case Shape.SWITCH:
            arms = [ir.Arm(1, dict.fromkeys(case, 0), body()), ir.Arm(2, {}, [])]
        case Shape.RANDOM:
            arms = [ir.Arm(1, case, body()), ir.Arm(1, case, [])]
        case Shape.BUCKET | Shape.ZONE:
            arms = [ir.Arm(1, {}, body()) for _ in range(3)]
        case Shape.IF_ELSE:
            arms = [ir.Arm(1, {}, body())]
        case _:
            arms = []
    head = body() if opcode.shape in (Shape.IF_ELSE, Shape.REPEAT) else []
    opener: dict[str, ir.Value] = dict.fromkeys((operand.name for operand in opcode.opener), 0)
    return [ir.Block(opcode, opener, head, arms)]


def first_enter(program: ir.Program, routine: str | None = "base_0", /, **args: int) -> ir.Insn:
    """The first `enter` of `routine` (of every routine for None) whose operands include `args`;
    LookupError when there is none."""
    items = program.routines() if routine is None else [program.item(routine)]
    for item in items:
        assert isinstance(item, ir.Routine)
        for node in ir.walk(item.body):
            if (
                isinstance(node, ir.Insn)
                and node.opcode.name == "enter"
                and all(node.args.get(name) == value for name, value in args.items())
            ):
                return node
    raise LookupError(f"no enter {args} in {routine or 'the program'}")


def shared_list_program(row: int, routines: list[ir.Routine]) -> ir.Program:
    """A native program of four routines (`base_0`, `base_1`, `call_0`, `call_1`) and two headers
    that share the lists `base_l` and `call_l`, for map types 0-4 and 5-16."""
    fields: list[ir.Entry] = ["base_l", "call_l", *[None] * 13]
    items: list[ir.Item] = [
        *routines,
        ir.Table("base_l", ["base_0", "base_1"]),
        ir.Table("call_l", ["call_0", "call_1", None]),
        ir.Header("h0", list(fields), tuple(range(5))),
        ir.Header("h1", list(fields), tuple(range(5, 17))),
    ]
    return native(ir.Program(row, PROGRAM_BASE, items), tails=True, pc_ids=True, sha1=True)


def program_of(
    routines: dict[str, list[ir.Node]],
    headers: dict[str, dict[str, list[ir.Entry]]] | None = None,
    data: Sequence[str] = (),
    row: int = 1,
) -> ir.Program:
    """A native program of routines by name; `headers` maps a header's name to its lists by
    slot name, by default the base list holding the first routine."""
    headers = headers or {"h0": {"base": [next(iter(routines))]}}
    items: list[ir.Item] = [ir.Routine(name, body) for name, body in routines.items()]
    items += [ir.Data(name, b"\x00\x00", {name: 0}) for name in data]
    for position, (name, lists) in enumerate(headers.items()):
        fields: list[ir.Entry] = [None] * FIRST_DEEP
        for listing, entries in lists.items():
            number = (
                LISTS[listing]
                if listing in LISTS
                else FIRST_DEEP + int(listing.removeprefix("deep"))
            )
            fields += [None] * (number + 1 - len(fields))
            fields[number] = f"{name}_{listing}_l"
            items.append(ir.Table(f"{name}_{listing}_l", list(entries)))
        types = range(0, 9) if position == 0 else range(9, VARIANTS)
        items.append(ir.Header(name, fields, tuple(types)))
    return native(ir.Program(row, PROGRAM_BASE, items))


def plain(nodes: list[ir.Node]) -> list[tuple[Any, ...]]:
    """A tree as nested tuples, without ids and addresses."""
    return [
        (node.opcode.name, sorted(node.args.items()))
        if isinstance(node, ir.Insn)
        else (
            node.opcode.name,
            sorted(node.args.items()),
            plain(node.head),
            [(arm.sub, sorted(arm.args.items()), plain(arm.body)) for arm in node.arms],
        )
        for node in nodes
    ]


def enraged_after_hub(program: ir.Program, **hub_args: int) -> tuple[ir.Insn, EditSet]:
    """The hub (`first_enter` with `hub_args`) and an edit set that gives it `enter 3 0` and puts
    an `if_enraged` over an `enter 3 0` after it."""
    hub = first_enter(program, **hub_args)
    edit_set = EditSet.from_lift(program)
    set_args(edit_set, program, hub.id, main=3, sub=0)
    edit_set.inserts["u1"] = Insert(
        Anchor("after", hub.id), [edit.if_("if_enraged", then=[edit.insn("enter", 3, 0, 0)])]
    )
    return hub, edit_set


def poke_bytes(raw: bytes, offset: int, value: int, size: int = 4) -> bytes:
    """`raw` with `value` written little-endian over `size` bytes at `offset`."""
    out = bytearray(raw)
    out[offset : offset + size] = value.to_bytes(size, "little")
    return bytes(out)
