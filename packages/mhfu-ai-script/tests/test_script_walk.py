# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The game's block scan and the `nop` the assembler puts where it goes wrong."""

from functools import cache

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mhfu import addresses
from mhfu.files import GAME_TASK
from mhfu_ai_script import asm, budget, check, edit, ir, walk
from mhfu_ai_script.disasm import SENTINEL
from mhfu_ai_script.opcodes import CLOSE, Shape
from mhfu_ai_script.testing import PROGRAM_BASE, native, sample_program
from unicorn import (
    UC_ARCH_MIPS,
    UC_HOOK_MEM_WRITE,
    UC_MODE_LITTLE_ENDIAN,
    UC_MODE_MIPS32,
    Uc,
    mips_const,
)

_LEAVES = ("enter", "nop")
_SHAPES = ("random", "switch_hp", "if_latch", "if_enraged", "repeat")


def _leaf(name: str) -> ir.Node:
    return edit.insn(name, 1, 2, 0) if name == "enter" else edit.insn(name)


@st.composite
def _nodes(draw: st.DrawFn, depth: int = 4) -> list[ir.Node]:
    out: list[ir.Node] = []
    for _ in range(draw(st.integers(0, 2))):
        kind = draw(st.sampled_from(_SHAPES if depth else _LEAVES))
        if kind in _LEAVES:
            out.append(_leaf(kind))
            continue
        below = _nodes(depth - 1)
        if kind == "random":
            out.append(edit.random([(16, draw(below)) for _ in range(draw(st.integers(1, 2)))]))
        elif kind == "switch_hp":
            count = draw(st.integers(1, 2))
            cases = [(10 * case, draw(below)) for case in range(count)]
            out.append(edit.switch(kind, cases=cases))
        elif kind == "repeat":
            out.append(edit.repeat(2, draw(below)))
        else:
            out.append(edit.if_(kind, then=draw(below), else_=draw(st.none() | below)))
    return out


def _zinogre() -> list[ir.Node]:
    """The shape of the Zinogre's broken routine: an arc test that opens the then-branch of an
    arc test, two more around them."""

    def arc(degrees: int, then: list[ir.Node], other: list[ir.Node]) -> ir.Block:
        return edit.if_("if_pursuit_off_facing", degrees, then=then, else_=other)

    enter = [edit.insn("enter", 7, sub, 0) for sub in (14, 19, 70, 17)]
    pair = arc(49, [arc(85, [enter[0]], [enter[1]])], [enter[2]])
    return [arc(21, [arc(35, [enter[3], pair], [])], [])]


def _program(nodes: list[ir.Node]) -> ir.Program:
    """A new program of one routine."""
    body = [*edit.clone(nodes), edit.insn("end", 1)]
    program = ir.Program(0, PROGRAM_BASE, [ir.Routine("r0", body, b"", None)], 0)
    for number, node in enumerate(edit.everything(body)):
        node.id = f"n{number}"
    return program


def _misread(program: ir.Program, img: asm.Image) -> list[ir.Block]:
    """The blocks whose markers the game's scan finds elsewhere than the tree has them."""

    def read(address: int) -> int:
        offset = address - img.base
        return img.data[offset] if 0 <= offset < len(img.data) else SENTINEL

    out = []
    for node in program.nodes():
        if not isinstance(node, ir.Block):
            continue
        found = walk.scan(read, img.base + img.nodes[node.id][0])
        want = [img.base + img.nodes[arm.id][0] for arm in node.arms]
        if found.stop or found.markers != [*want, img.base + img.closes[node.id]]:
            out.append(node)
    return out


def _unpadded(program: ir.Program) -> asm.Image:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(walk, "swallowed", lambda nodes: iter(()))
        return asm.assemble(program)


# ---- offline


@given(_nodes())
@settings(deadline=None)
def test_scan_finds_what_the_tree_has(nodes):
    program = _program(nodes)
    assert not _misread(program, asm.assemble(program))
    swallowed = list(walk.swallowed(program.routines()[0].body))
    assert bool(_misread(program, _unpadded(program))) == bool(swallowed)


def test_zinogre_shape():
    program = _program(_zinogre())
    img = asm.assemble(program)
    (inner,) = walk.swallowed(program.routines()[0].body)
    offset = img.pads[inner.id]
    assert img.data[offset : offset + 2] == bytes([0x92, inner.opcode.code])
    assert img.nodes[inner.id][0] == offset + 1
    assert not _misread(program, img)
    assert _misread(program, _unpadded(program))
    assert not [finding for finding in check.check(program, img) if finding.level == "error"]


def test_check_reports_an_unpadded_build():
    program = _program(_zinogre())
    found = {finding.code for finding in check.check(program, _unpadded(program))}
    assert "SKIP_DISAGREES" in found


def test_native_opener_resumes_at_its_pad():
    program = native(_program(_zinogre()))
    img = asm.assemble(program)
    (inner,) = walk.swallowed(program.routines()[0].body)
    assert img.origin[inner.pc] == img.pads[inner.id]


def test_budget_counts_the_pad():
    program, _ = sample_program()
    enter = edit.insn("enter", 1, 2, 0)
    for _ in range(3):
        enter = edit.if_("if_latch", then=[enter])
    edit.put(program, "base_0", [enter], 0)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(budget, "swallowed", lambda nodes: iter(()))
        without = budget.Budget(program).runs["base_0"].count
    assert budget.Budget(program).runs["base_0"].count == without + 1


# ---- the game


@pytest.fixture(scope="module")
def game_scan(game):
    """`SCRIPT_SCAN` of the game: (script, offset, marker, end) -> the offset it returns, None
    when it gives up."""
    overlay = game.overlay(GAME_TASK)
    script, stack, entity, back = 0x0100_0000, 0x0200_0000, 0x0300_0000, 0x0400_0000
    machine = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
    low = overlay.base & ~0xFFFF
    machine.mem_map(low, (overlay.end - low + 0xFFFF) & ~0xFFFF)
    machine.mem_write(overlay.base, bytes(overlay.data))
    for address in (script, stack, entity, back):
        machine.mem_map(address, 0x10000)
    gave_up: list[bool] = []

    def restart(_machine, _access, _address, _size, _value, _data):
        gave_up.append(True)
        _machine.emu_stop()

    cell = entity + int(addresses.ENTITY.SCRIPT_BASE)
    machine.hook_add(UC_HOOK_MEM_WRITE, restart, begin=cell, end=cell + 1)

    @cache
    def scan(data: bytes, offset: int, marker: int, end: int) -> int | None:
        machine.mem_write(script, data + bytes([SENTINEL] * 16))
        values = (entity, script + offset, marker, end, stack + 0x8000, back)
        names = ("A0", "A1", "A2", "A3", "SP", "RA")
        for name, value in zip(names, values, strict=True):
            machine.reg_write(getattr(mips_const, f"UC_MIPS_REG_{name}"), value)
        gave_up.clear()
        machine.emu_start(int(addresses.SCRIPT_SCAN), back, count=2_000_000)
        if gave_up:
            return None
        assert machine.reg_read(mips_const.UC_MIPS_REG_PC) == back
        return machine.reg_read(mips_const.UC_MIPS_REG_V0) - script

    return scan


def _assert_as_the_game(scan, program: ir.Program, img: asm.Image) -> None:
    """`walk.scan` against the game's scan, called as its handlers do: from behind an if's or a
    repeat's opener or a pick's first marker, then from behind each marker it returned."""
    for node in program.nodes():
        if not isinstance(node, ir.Block):
            continue
        opener, size = img.nodes[node.id]
        end = CLOSE[node.opcode.shape]
        markers = []
        if node.opcode.shape in (Shape.IF_ELSE, Shape.REPEAT):
            start = opener + size
        else:
            markers.append(img.nodes[node.arms[0].id][0])
            start = sum(img.nodes[node.arms[0].id])
        while not markers or img.data[markers[-1] + 1] != end:
            marked = scan(img.data, start, node.opcode.marker, end)
            assert marked is not None
            markers.append(marked)
            start = marked + walk.step(lambda address: _byte(img.data, address), marked)
        assert walk.scan(lambda address: _byte(img.data, address), opener).markers == markers


def _byte(data: bytes, address: int) -> int:
    return data[address] if 0 <= address < len(data) else SENTINEL


def test_walk_is_the_games_scan(game_scan):
    @given(_nodes())
    @settings(deadline=None, max_examples=300)
    def run(nodes):
        program = _program(nodes)
        _assert_as_the_game(game_scan, program, asm.assemble(program))
        _assert_as_the_game(game_scan, program, _unpadded(program))

    run()
    program = _program(_zinogre())
    _assert_as_the_game(game_scan, program, _unpadded(program))


@pytest.mark.parametrize(("nops", "gives_up"), [(999, False), (1000, True)])
def test_the_guard_is_the_games(game_scan, nops, gives_up):
    data = bytes.fromhex("3900") + b"\x92" * nops + bytes.fromhex("3902")
    got = game_scan(data, 2, 0x39, 2)
    assert (got is None) == gives_up
    assert (walk.scan(lambda address: _byte(data, address), 0).stop == "guard") == gives_up
