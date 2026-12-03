# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import addresses, files, reloc
from mhfu.cli import main
from mhfu.mips import Code
from mhfu.overlay import TEXT
from mhfu.testing import overlay_image, words_text, write_game
from modkit_testing import mips as asm

LOAD = 0x0012_0180
CODE = LOAD + TEXT + 0x40
CALLEE = CODE + 4 * 6
DATA = CODE + 4 * 8


def extracted(tmp_path):
    """A game directory holding one synthetic em75 overlay."""
    words = [
        asm.lui("a0", asm.hi(DATA)),
        asm.jal(CALLEE),
        asm.addiu("a0", "a0", asm.lo(DATA)),
        *asm.LEAF,
    ]
    words = asm.pad_to(words, 6) + list(asm.LEAF)  # CALLEE
    text = words_text(words, lead=0x40)
    data = struct.pack("<2I", CALLEE, 7)
    ovl = overlay_image("", text, data, load=LOAD, ctors=(DATA, DATA))
    root = write_game(tmp_path, {files.em_overlay(75): ovl})
    return ["--overlay", "em75", "--data", root], ovl


def run(capsys, *args):
    assert main([str(x) for x in args]) == 0
    return capsys.readouterr().out.splitlines()


def test_dis(tmp_path, capsys):
    source, _ = extracted(tmp_path)
    lines = run(capsys, "dis", hex(CODE), 3, *source)
    assert [line.split()[2] for line in lines] == ["lui", "jal", "addiu"]
    assert lines[0].startswith(f"0x{CODE:08X}")


def test_xref(tmp_path, capsys):
    source, _ = extracted(tmp_path)
    calls = run(capsys, "xref", hex(CALLEE), *source)
    assert calls[0].split()[:2] == ["call", f"0x{CODE + 4:08X}"]
    assert calls[1].split() == ["data", f"0x{DATA:08X}"]
    (pair,) = run(capsys, "xref", hex(DATA), *source)
    assert pair.split()[:3] == ["hi/lo", f"0x{CODE:08X}", f"0x{CODE + 8:08X}"]


REFS_CALLEE = CODE + 4 * 16


def references_overlay():
    """A function that calls, hi/lo-loads, calls through a register and jumps to REFS_CALLEE,
    with the callee's address twice in the data."""
    words = [
        asm.addiu("sp", "sp", -16),
        asm.jal(REFS_CALLEE),
        asm.NOP,
        asm.lui("t9", asm.hi(REFS_CALLEE)),
        asm.addiu("t9", "t9", asm.lo(REFS_CALLEE)),
        asm.jalr("t9"),
        asm.NOP,
        asm.j(REFS_CALLEE),
        asm.NOP,
        *asm.LEAF,
    ]
    words = asm.pad_to(words, 16) + list(asm.LEAF)
    data = struct.pack("<3I", 5, REFS_CALLEE, REFS_CALLEE)
    return overlay_image("", words_text(words, lead=0x40), data, load=LOAD)


def test_xref_kinds(tmp_path, capsys):
    ovl = references_overlay()
    root = write_game(tmp_path, {files.em_overlay(75): ovl})
    lines = run(capsys, "xref", hex(REFS_CALLEE), "--overlay", "em75", "--data", root)
    start = f"0x{CODE:08X}"
    data = ovl.initialised.start
    assert lines == [
        f"call   0x{CODE + 4:08X}  in {start}",
        f"jump   0x{CODE + 28:08X}  in {start}",
        f"call   0x{CODE + 20:08X}  in {start}  through a register",
        f"hi/lo  0x{CODE + 12:08X} 0x{CODE + 16:08X}  in {start}",
        f"data   0x{data + 4:08X}",
        f"data   0x{data + 8:08X}",
    ]
    last = run(capsys, "xref", hex(5), "--overlay", "em75", "--data", root)
    assert last == [f"data   0x{data:08X}"]
    unknown = run(capsys, "xref", "0x1234", "--overlay", "em75", "--data", root)
    assert unknown == ["no references to 0x00001234"]


def test_reloc(tmp_path, capsys):
    source, ovl = extracted(tmp_path)
    out = tmp_path / "moved.bin"
    run(capsys, "reloc", "em75", "-o", out, "--data", tmp_path, "--", "-0x10000")
    assert out.read_bytes() == reloc.relocate(ovl, -0x10000)


@pytest.mark.parametrize(
    "args",
    [["dis", "0", "--overlay", "em99"], ["switch", "0x100000", "--overlay", "em75"]],
)
def test_errors(tmp_path, capsys, args):
    extracted(tmp_path)
    assert main([*args, "--data", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith(f"mhfu {args[0]}: ")


def test_named_address(game, capsys):
    (line,) = run(capsys, "dis", "ACTION_EXECUTOR", 1, "--overlay", "game_task")
    assert line.startswith(f"0x{addresses.ACTION_EXECUTOR:08X}")
    assert f"0x{addresses.OVERLAY_LOAD_CALL:08X}" in "".join(
        run(capsys, "xref", "OVERLAY_SEGMENT_LOAD")
    )


def test_switch(game, capsys):
    ovl = game.species_overlay(75)
    switch = next(iter(Code(ovl, ovl.text).switches.values()))
    head, *cases = run(capsys, "switch", hex(switch.jump_address), "--overlay", "em75")
    assert head.startswith(f"jr 0x{switch.jump_address:08X}  table 0x{switch.table:08X}")
    assert [int(case.split()[1], 16) for case in cases] == list(switch.targets)
