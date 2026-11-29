# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from collections import defaultdict
from pathlib import Path

import pytest
from mhfu import addresses, files
from mhfu.cli import main
from mhfu.em.chain import Chain
from mhfu.em.moveset import Moveset
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm

LOAD = 0x0010_0000
PROLOGUE = asm.addiu("sp", "sp", -0x10)
EPILOGUE = asm.addiu("sp", "sp", 0x10)
STATE = addresses.ENTITY.MAIN_STATE
SUB = addresses.ENTITY.SUB_STATE


def switch(at, name, operand, case_words, register="v0"):
    """A function switching on `register` (set by `operand`) through its jump table, one case
    per entry of `case_words`: (words, targets), the table named `table:<name>`."""
    table = at[f"table:{name}"]
    head = [
        PROLOGUE,
        operand,
        asm.sltiu("at", register, len(case_words)),
        0,  # the bound branch, to the default
        asm.NOP,
        asm.lui("t0", asm.hi(table)),
        asm.addiu("t0", "t0", asm.lo(table)),
        asm.sll("v1", register, 2),
        asm.addu("v1", "v1", "t0"),
        asm.lw("v1", 0, "v1"),
        asm.jr("v1"),
        asm.NOP,
        asm.RET,  # the default
        EPILOGUE,
    ]
    head[3] = asm.beq("at", "zero", at[name] + 4 * 12, at[name] + 4 * 3)
    words, targets = list(head), []
    for case in case_words:
        targets.append(at[name] + 4 * len(words))
        words += [*case, asm.RET, EPILOGUE]
    return words, targets


def function(*body):
    return [PROLOGUE, *body, asm.RET, EPILOGUE]


class Layout:
    """Code and jump tables of named functions; two passes, so one may call a later one."""

    def __init__(self, builders):
        self.at = defaultdict(int)
        self.tables = {}
        for _ in range(2):
            address = LOAD + TEXT
            code = {}
            for name, build in builders.items():
                self.at[name] = address
                made = build(self.at)
                words, targets = made if isinstance(made, tuple) else (made, None)
                code[name] = words
                if targets is not None:
                    self.tables[name] = targets
                address += 4 * len(words)
            self.text = [word for words in code.values() for word in words]
            table_at = address
            for name, targets in self.tables.items():
                self.at[f"table:{name}"] = table_at
                table_at += 4 * len(targets)
        self.data = b"".join(struct.pack(f"<{len(row)}I", *row) for row in self.tables.values())

    def overlay(self, name="em75.ovl"):
        text = struct.pack(f"<{len(self.text)}I", *self.text)
        header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, len(text), len(self.data), 0, 0, 0)
        return Overlay((header + name.encode()).ljust(TEXT, b"\0") + text + self.data)


def moveset_layout():
    """Pairs: (0,0) plays clip 10 until it ends; (0,1) seeds a budget, plays 11 and sets (1,0);
    (0,2) enters (1,1) through a helper and ENTER_ACTION; (1,0) sets (0,0) once its clip
    reached a frame; (1,1) enters an id read from the entity; (1,2) has no handler."""

    def dispatcher(label, handlers):
        return lambda at: switch(
            at,
            label,
            asm.lbu("v0", SUB, "a0"),
            [[asm.jal(at[handler]), asm.NOP] if handler else [asm.NOP] for handler in handlers],
        )

    def act_set(main, sub, clip):
        return lambda at: function(
            asm.li("a1", clip),
            asm.jal(addresses.ACTION_EXECUTOR),
            asm.NOP,
            asm.li("a1", main),
            asm.li("a2", sub),
            asm.jal(addresses.ACT_SET),
            asm.NOP,
        )

    def translator(main, subs):
        return lambda at: switch(
            at,
            f"translate{main}",
            asm.NOP,
            [
                [
                    asm.li("a1", target_main),
                    asm.li("a2", target_sub),
                    asm.jal(addresses.ACT_SET),
                    asm.NOP,
                ]
                for target_main, target_sub in subs
            ],
            register="a2",
        )

    return Layout(
        {
            "tick": lambda at: switch(
                at,
                "tick",
                asm.lbu("v0", STATE, "a0"),
                [[asm.jal(at["main0"]), asm.NOP], [asm.jal(at["main1"]), asm.NOP]],
            ),
            "main0": dispatcher("main0", ["h00", "h01", "h02"]),
            "main1": dispatcher("main1", ["h10", "h11", None]),
            "h00": lambda at: function(
                asm.lhu("v0", addresses.ENTITY.CLIP_FLAGS, "a0"),
                asm.li("a1", 10),
                asm.jal(addresses.ACTION_EXECUTOR),
                asm.NOP,
            ),
            "h01": lambda at: function(
                asm.sb("zero", addresses.ENTITY.PHASE, "a0"),
                asm.li("v0", 90),
                asm.sw("v0", addresses.ENTITY.ACTION_BUDGET, "a0"),
                asm.beq("zero", "zero", at["h01"] + 4 * 7, at["h01"] + 4 * 4),
                asm.NOP,
                asm.NOP,  # never run: the branch skips it
                asm.lw("v1", addresses.ENTITY.ACTION_BUDGET, "a0"),
                *act_set(1, 0, 11)(at)[1:-2],
            ),
            "h02": lambda at: function(asm.jal(at["helper"]), asm.NOP),
            "helper": lambda at: function(
                asm.li("a1", 1), asm.li("a2", 1), asm.jal(addresses.ENTER_ACTION), asm.NOP
            ),
            "h10": lambda at: function(
                asm.li("a1", 3),
                asm.jal(addresses.CLIP_CURSOR_REACHED),
                asm.NOP,
                asm.beq("v0", "zero", at["h10"] + 4 * 10, at["h10"] + 4 * 4),
                asm.NOP,
                asm.li("a1", 0),
                asm.li("a2", 0),
                asm.jal(addresses.ACT_SET),
                asm.NOP,
            ),
            "h11": lambda at: function(
                asm.lw("v1", addresses.ENTITY.ACTION_BUDGET, "a0"),
                asm.lbu("a2", 0x10, "a0"),
                asm.li("a1", 1),
                asm.jal(addresses.ENTER_ACTION),
                asm.NOP,
            ),
            "enter": lambda at: switch(
                at,
                "enter",
                asm.NOP,
                [[asm.jal(at["translate0"]), asm.NOP], [asm.jal(at["translate1"]), asm.NOP]],
                register="a1",
            ),
            "translate0": translator(0, [(0, 1), (0, 2)]),
            "translate1": translator(1, [(1, 0), (1, 1)]),
            "brain": lambda at: function(
                asm.li("a1", 1), asm.li("a2", 0), asm.jal(addresses.ENTER_ACTION), asm.NOP
            ),
        }
    )


def game_dir(tmp_path: Path, **overlays: Overlay) -> str:
    """An extracted-game directory holding the overlays (`em75=...`) it is given."""
    folder = tmp_path / "data_files"
    folder.mkdir()
    for name, overlay in overlays.items():
        file_id = files.em_overlay(int(name.removeprefix("em")))
        (folder / f"file_{file_id:05d}.bin").write_bytes(overlay.file)
    return str(tmp_path)


@pytest.fixture(scope="module")
def layout():
    return moveset_layout()


@pytest.fixture
def data(tmp_path, layout):
    return game_dir(tmp_path, em75=layout.overlay())


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


def test_moveset(capsys, data, layout):
    code, out = run(capsys, "moveset", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em75.ovl: action tick 0x00100040"
    at = layout.at
    assert f"main 0: 0x{at['main0']:08X}  3 subs" in lines
    assert f"main 1: 0x{at['main1']:08X}  3 subs" in lines
    assert any(line.startswith(f"  (0,  0)  0x{at['h00']:08X}  anim 10") for line in lines)
    assert any(line.startswith("  (0,  1)") and "anim 11" in line for line in lines)
    assert any(line.startswith("  (0,  2)") and "anim -" in line for line in lines)
    assert any(line.startswith("  (1,  2)  inline at 0x") for line in lines)
    only = run(capsys, "moveset", "75", "--main", "1", "--data", data)[1]
    assert "main 0:" not in only and "(0," not in only and "(1,  1)" in only


def test_moveset_without_a_tick(capsys, tmp_path):
    bare = Layout({"nothing": lambda at: function(asm.NOP)}).overlay()
    code, out = run(capsys, "moveset", "75", "--data", game_dir(tmp_path, em75=bare))
    assert (code, out) == (1, "em75.ovl: no switch on the main state\n")


@pytest.mark.parametrize("command", ["moveset", "phases", "chain"])
def test_species_without_an_overlay(command, capsys, data):
    assert main([command, "3", "--data", data]) == 1
    assert "no big-monster overlay for species 3" in capsys.readouterr().err


def test_phases(capsys, data):
    out = run(capsys, "phases", "75", "--data", data)[1]
    rows = {
        line.split()[0] + line.split()[1]: line for line in out.splitlines() if "reached" in line
    }
    assert "clip " in rows["(0,0)"] and "clip 1  budget 0" in rows["(0,0)"]
    assert "budget" in rows["(0,1)"] and "budget 1" in rows["(0,1)"]
    assert "cursor " in rows["(1,0)"] and "reached ?" in rows["(1,0)"]
    assert out.splitlines()[-1].strip() == "2 budget, 1 clip, 1 unknown, 1 cursor"
    only = run(capsys, "phases", "75", "--main", "1", "--data", data)[1]
    assert "(0," not in only and only.splitlines()[-1].strip() == "1 cursor, 1 budget"


def test_phases_budget_names_who_owns_it(capsys, data, layout):
    out = run(capsys, "phases", "75", "--budget", "--data", data)[1]
    owners = [line.split("  ", 3)[-1] for line in out.splitlines()]
    assert owners == [
        f"0x{layout.at['h01']:08X}  phase 0 seeds [90]",
        f"0x{layout.at['h11']:08X}  a post-hook owns it",
    ]


def test_chain_summary(capsys, data, layout):
    out = run(capsys, "chain", "75", "--data", data)[1].splitlines()
    assert (
        out[0]
        == f"em75.ovl: 5 pairs with a handler, 4 hand off; enter-action 0x{layout.at['enter']:08X}"
    )
    assert out[1:] == [
        "  (0,  1) -> (1,0)",
        "  (0,  2) -> (1,1)",
        "  (1,  0) -> (0,0)",
        "  (1,  1) -> -  +1 computed",
    ]


def test_chain_one_pair(capsys, data):
    out = run(capsys, "chain", "75", "1", "0", "--data", data)[1].splitlines()
    assert out[0].startswith("(1,0) handler 0x")
    assert out[1].startswith("    act_set(0,0,None) -> (0,0)  [cursor reached ?]  @0x")
    out = run(capsys, "chain", "75", "0", "2", "--data", data)[1].splitlines()
    assert out[1].startswith("    enter(1,1,None) -> (1,1) via 0x")


def test_chain_computed_edge_and_missing_pair(capsys, data):
    assert (
        "enter(1,None,None) -> (computed)"
        in run(capsys, "chain", "75", "1", "1", "--data", data)[1]
    )
    code, out = run(capsys, "chain", "75", "1", "2", "--data", data)
    assert (code, out) == (1, "(1,2) has no handler\n")


def test_chain_pair_needs_two_numbers(capsys, data):
    assert main(["chain", "75", "1", "--data", data]) == 1
    assert "a pair is MAIN SUB" in capsys.readouterr().err


def test_chain_brain_and_enter_table(capsys, data, layout):
    out = (
        run(capsys, "chain", "75", "--brain", "--data", data)[1]
        .rstrip()
        .replace("\n    ", "\n    ")
        .split("\n0x")
    )
    out = [out[0]] + ["0x" + part for part in out[1:]]
    assert out == [
        f"0x{layout.at[name]:08X}: 1 edge(s)\n    enter(1,{sub},None) -> (1,{sub})  @0x{site:08X}"
        for name, sub, site in (
            ("helper", 1, layout.at["helper"] + 12),
            ("brain", 0, layout.at["brain"] + 12),
        )
    ]
    out = run(capsys, "chain", "75", "--enter", "--data", data)[1].splitlines()
    assert out == [
        "  enter(0,  0) -> (0, 1)",
        "  enter(0,  1) -> (0, 2)",
        "  enter(1,  0) -> (1, 0)",
        "  enter(1,  1) -> (1, 1)",
    ]


def test_chain_as_another_species(layout):
    moves = Moveset(layout.overlay())
    assert Chain(moves).species == 75 and Chain(moves, 81).cells[addresses.ENTITY.SPECIES] == 81
    assert Chain(moves).predecessors() == {
        (1, 0): [(0, 1)],
        (1, 1): [(0, 2)],
        (0, 0): [(1, 0)],
    }
