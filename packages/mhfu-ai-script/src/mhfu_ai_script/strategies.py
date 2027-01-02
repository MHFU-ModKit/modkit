# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hypothesis strategies that build valid AI scripts, containers and brain files, kept small.

Needs the `strategies` extra. A program a strategy draws renders to source text that parses back
to an equal program, and a native one assembles to bytes that lift back to its routines."""

from collections.abc import Sequence

from hypothesis import strategies as st
from mhfu.files import EM_SPECIES, SPECIES_ROWS

from mhfu_ai_script import asm, ir
from mhfu_ai_script.brainfile import BrainFile
from mhfu_ai_script.catalogue import BEYOND, VARS
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.container import Container, container
from mhfu_ai_script.draw import DRAW
from mhfu_ai_script.editset import Anchor, EditSet, Insert, ListEdit, NodeEdit
from mhfu_ai_script.opcodes import (
    BY_NAME,
    END_KINDS,
    LISTS,
    OPCODES,
    Flow,
    Opcode,
    Operand,
    Shape,
    operands,
)
from mhfu_ai_script.situations import Situation, Situations
from mhfu_ai_script.testing import LOAD_ADDRESS, PROGRAM_BASE, native

__all__ = ["brain_files", "containers", "edit_sets", "node_lists", "programs"]

_BYTE = st.integers(0, 0xFF)
_NAME = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,7}", fullmatch=True)
_TEXT = st.text(max_size=12)
_MAX_ARMS = {Shape.RANDOM: 4, Shape.BUCKET: 5, Shape.ZONE: 3, Shape.SWITCH: 3}
_TERMINAL = (Flow.GOTO, Flow.END)
_PLAIN = [
    opcode
    for opcode in OPCODES.values()
    if opcode.shape is Shape.PLAIN and opcode.flow not in _TERMINAL
]
_ENDS = [
    opcode
    for opcode in OPCODES.values()
    if opcode.shape is Shape.PLAIN and opcode.flow in _TERMINAL
]
_BLOCKS = [opcode for opcode in OPCODES.values() if opcode.shape is not Shape.PLAIN]


def _value(operand: Operand, labels: Sequence[str]) -> st.SearchStrategy[ir.Value]:
    if operand.signed:
        number = st.integers(-0x80, 0x7F)
    else:
        number = st.integers(0, (1 << 8 * operand.size) - 1)
    if operand.ref is not None and labels:
        return number | st.builds(ir.Sym, st.sampled_from(labels))
    return number


def _args(layout: str, labels: Sequence[str]) -> st.SearchStrategy[dict[str, ir.Value]]:
    return st.fixed_dictionaries(
        {operand.name: _value(operand, labels) for operand in operands(layout)}
    )


@st.composite
def _plain_insn(draw: st.DrawFn, opcode: Opcode, labels: Sequence[str]) -> ir.Insn:
    """An instruction of a plain opcode; the byte that picks a layout is drawn first."""
    layout = opcode.args
    key = None
    if opcode.sub_layouts:
        key = draw(st.sampled_from([*opcode.sub_layouts, 0]) | _BYTE)
        layout = opcode.layout(key)
    args = draw(_args(layout, labels))
    if key is not None:
        args[operands(opcode.args)[0].name] = key
    if opcode.flow is Flow.END:
        args["kind"] = draw(st.sampled_from(sorted(END_KINDS)))
    return ir.Insn(opcode, args)


@st.composite
def _arm(draw: st.DrawFn, opcode: Opcode, sub: int, depth: int, labels: Sequence[str]) -> ir.Arm:
    body = draw(node_lists(depth - 1, labels))
    return ir.Arm(sub, draw(_args(opcode.layout(sub), labels)), body)


@st.composite
def _block(draw: st.DrawFn, depth: int, labels: Sequence[str]) -> ir.Block:
    opcode = draw(st.sampled_from(_BLOCKS))
    shape = opcode.shape
    opener = draw(
        st.fixed_dictionaries({operand.name: _value(operand, labels) for operand in opcode.opener})
    )
    head = draw(node_lists(depth - 1, labels)) if shape in (Shape.IF_ELSE, Shape.REPEAT) else []
    subs: list[int] = []
    if shape is Shape.IF_ELSE:
        subs = draw(st.sampled_from([[], [1]]))
    elif shape is Shape.SWITCH:
        subs = [1] * draw(st.integers(0, _MAX_ARMS[shape])) + draw(st.sampled_from([[], [2]]))
    elif shape in _MAX_ARMS:
        subs = [1] * draw(st.integers(1, _MAX_ARMS[shape]))
    arms = [draw(_arm(opcode, sub, depth, labels)) for sub in subs]
    return ir.Block(opcode, opener, head, arms)


@st.composite
def node_lists(draw: st.DrawFn, depth: int = 2, labels: Sequence[str] = ()) -> list[ir.Node]:
    """Instructions and nested blocks that end no routine: no goto and no end, no ids.
    `labels` are the names an `@label` operand may take."""
    kinds: list[st.SearchStrategy[ir.Node]] = [
        st.sampled_from(_PLAIN).flatmap(lambda opcode: _plain_insn(opcode, labels))
    ]
    if depth > 0:
        kinds.append(_block(depth, labels))
    return draw(st.lists(st.one_of(kinds), max_size=3))


@st.composite
def _routine(draw: st.DrawFn, name: str) -> ir.Routine:
    body = draw(node_lists())
    last = draw(st.sampled_from(_ENDS).flatmap(lambda opcode: _plain_insn(opcode, ())))
    return ir.Routine(name, [*body, last], draw(st.binary(max_size=8)))


@st.composite
def _entries(draw: st.DrawFn, names: Sequence[str]) -> ir.Entry:
    options: list[st.SearchStrategy[ir.Entry]] = [
        st.none(),
        st.builds(ir.External, st.integers(0, 0xFFFFFFFF)),
    ]
    if names:
        options.append(st.sampled_from(names))
    return draw(st.one_of(options))


@st.composite
def programs(draw: st.DrawFn) -> ir.Program:
    """A program with no addresses, its nodes numbered `n0`, `n1` in source order: routines
    that end, lists, labelled data, blobs and headers over the lists."""
    routines = [draw(_routine(f"r{index}")) for index in range(draw(st.integers(1, 3)))]
    data: list[ir.Item] = []
    labelled: list[str] = []
    for index in range(draw(st.integers(0, 2))):
        raw = draw(st.binary(min_size=1, max_size=20))
        cuts = draw(st.lists(st.integers(0, len(raw) - 1), unique=True, max_size=3))
        labels = {f"d{index}_{number}": cut for number, cut in enumerate(cuts)}
        if 0 not in cuts and draw(st.booleans()):
            labels[f"d{index}"] = 0
        data.append(ir.Data(f"d{index}", raw, labels))
        labelled += labels
    targets = [routine.name for routine in routines] + labelled
    tables: list[ir.Item] = [
        ir.Table(f"t{index}", draw(st.lists(_entries(targets), max_size=4)))
        for index in range(draw(st.integers(0, 3)))
    ]
    listed = [item.name for item in tables if isinstance(item, ir.Table)]
    headers: list[ir.Item] = [
        ir.Header(
            f"h{index}",
            draw(st.lists(_entries(listed), max_size=17)),
            tuple(sorted(draw(st.sets(st.integers(0, 16), max_size=5)))),
        )
        for index in range(draw(st.integers(0, 2)))
    ]
    blobs: list[ir.Item] = [ir.Blob(draw(st.binary(min_size=1, max_size=8))) for _ in range(2)]
    items = draw(
        st.permutations([*routines, *data, *tables, *headers, *blobs[: draw(st.integers(0, 2))]])
    )
    program = ir.Program(draw(st.integers(0, SPECIES_ROWS - 1)), PROGRAM_BASE, list(items))
    for node in program.nodes():
        node.id = program.fresh()
    return program


@st.composite
def containers(draw: st.DrawFn) -> Container:
    """A container read from an assembled program: a stick one or a full one, at any load."""
    program = native(draw(programs()))
    full = draw(st.booleans())
    load = draw(st.sampled_from([0, LOAD_ADDRESS]) | st.integers(0, 0xFFFFFFFF))
    return Container.read(container(program, asm.assemble(program), load, origin=full))


def _anchor(draw: st.DrawFn, row: int) -> Anchor:
    ref = f"{row}:{draw(st.integers(0, 0xFFFF)):08X}"
    kind = draw(st.sampled_from(["before", "after", "into"]))
    position = draw(st.none() | st.integers(0, 3)) if kind == "into" else None
    return Anchor(kind, ref, position)


@st.composite
def _node_edit(draw: st.DrawFn, row: int) -> NodeEdit:
    node_edit = NodeEdit()
    if draw(st.booleans()):
        node_edit.args = draw(st.dictionaries(_NAME, _value(Operand("x"), ()), max_size=2))
    node_edit.delete = draw(st.booleans())
    if draw(st.booleans()):
        node_edit.bypass = draw(st.sampled_from(["none", "then", "else", f"{row}:0000000A"]))
    if draw(st.booleans()):
        node_edit.move = _anchor(draw, row)
    if draw(st.booleans()):
        node_edit.arms = draw(st.lists(st.just(f"{row}:00000003"), max_size=2))
    if draw(st.booleans()):
        node_edit.opcode = draw(st.sampled_from(sorted(BY_NAME)))
    if node_edit.is_empty():
        node_edit.delete = True
    return node_edit


@st.composite
def _insert(draw: st.DrawFn, row: int, labels: Sequence[str]) -> Insert:
    anchor = _anchor(draw, row)
    body = draw(node_lists(1, labels))
    if draw(st.booleans()):
        return Insert(anchor, body)
    sub = draw(st.sampled_from([1, 2]))
    return Insert(anchor, [], ir.Arm(sub, draw(st.dictionaries(_NAME, _BYTE, max_size=1)), body))


@st.composite
def _list_edit(draw: st.DrawFn, labels: Sequence[str]) -> ListEdit:
    entry = _entries(labels)
    slots = draw(st.dictionaries(st.integers(0, 9), entry, max_size=3))
    appended = draw(st.lists(entry, max_size=2))
    return ListEdit(slots, appended, draw(st.booleans()) or not (slots or appended))


@st.composite
def edit_sets(draw: st.DrawFn, row: int, also: Sequence[int] = ()) -> EditSet:
    """The edits of one species row in normal form, with at least one real edit."""
    labels = ["spin", "bite", "roar"]
    edit_set = EditSet(row, draw(st.text("0123456789abcdef", min_size=40, max_size=40)))
    edit_set.also = sorted(also)
    edit_set.nodes = draw(
        st.dictionaries(st.just(f"{row}:00000001") | _anchor_ref(row), _node_edit(row), max_size=3)
    )
    edit_set.inserts = {
        f"u{number}": draw(_insert(row, labels))
        for number in draw(st.sets(st.integers(0, 30), max_size=3))
    }
    edit_set.routines = draw(
        st.dictionaries(st.sampled_from(labels), node_lists(1, labels), max_size=3)
    )
    list_names = [*LISTS, "deep0", "deep3"]
    keys = st.builds("h{}.{}".format, st.integers(0, 2), st.sampled_from(list_names))
    edit_set.lists = draw(st.dictionaries(keys, _list_edit(labels), max_size=2))
    edit_set.names = draw(st.dictionaries(_TEXT, _TEXT.filter(bool), max_size=2))
    edit_set.notes = draw(st.dictionaries(_TEXT, _TEXT.filter(bool), max_size=2))
    steps = st.builds("{},{}".format, _BYTE, _BYTE) | st.sampled_from(["rng_step", "set_var 1 7"])
    edit_set.combos = draw(
        st.dictionaries(_NAME, st.lists(steps, min_size=1, max_size=3).map(tuple), max_size=2)
    )
    copied = st.builds("{}{}".format, st.sampled_from(["", "hurt/"]), _anchor_ref(row))
    cells = st.dictionaries(copied | _NAME, st.integers(0, DRAW), min_size=1, max_size=3)
    edit_set.cells = draw(st.dictionaries(copied, st.builds(ColumnEdit, cells, _TEXT), max_size=2))
    names = st.sampled_from(["hurt", "angry", "low"])
    whens = st.sampled_from(["if_enraged", "switch_hp 30", "if_var 2 7", "not switch_dist 7"])
    tables = st.builds(Situation, copied, whens, st.just("") | copied)
    edit_set.tables = Situations(draw(st.dictionaries(names, tables, max_size=2)))
    if edit_set.is_blank():
        edit_set.names = {"base_0": "Top"}
    return edit_set


def _anchor_ref(row: int) -> st.SearchStrategy[str]:
    return st.builds("{}:{:08X}".format, st.just(row), st.integers(0, 0xFFFF))


@st.composite
def brain_files(draw: st.DrawFn) -> BrainFile:
    """A brain file in normal form: names, and rows (each in one section) with edits."""
    rows = draw(st.lists(st.integers(1, SPECIES_ROWS - 1), unique=True, max_size=5))
    owners = rows[: draw(st.integers(min(1, len(rows)), len(rows)))]
    also: dict[int, list[int]] = {owner: [] for owner in owners}
    for member in rows[len(owners) :]:
        also[draw(st.sampled_from(owners))].append(member)
    brain_file = BrainFile(draw(st.sampled_from(EM_SPECIES)), draw(_TEXT))
    brain_file.pairs = draw(
        st.dictionaries(st.tuples(_BYTE, _BYTE), _TEXT.filter(bool), max_size=3)
    )
    brain_file.vars = draw(st.dictionaries(st.integers(1, VARS), _TEXT.filter(bool), max_size=3))
    brain_file.ranges = draw(
        st.dictionaries(st.integers(1, BEYOND), _TEXT.filter(bool), max_size=3)
    )
    for owner, members in also.items():
        brain_file.put(draw(edit_sets(owner, members)))
    return brain_file
