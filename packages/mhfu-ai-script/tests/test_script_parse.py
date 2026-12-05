# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace

import mhfu_ai_script as script
import pytest
from mhfu.cli import main
from mhfu_ai_script import asm, check, cli, edit, ir, lift, source
from mhfu_ai_script.opcodes import BLOCKS, BY_NAME, CLOSE
from mhfu_ai_script.parse import ParseError, nodes, parse
from mhfu_ai_script.testing import PROGRAM_BASE as BASE
from mhfu_ai_script.testing import native as native_program

native = partial(native_program, tails=True, pc_ids=True, sha1=True)

HEAD = "row 1 at 0x00100000\n"


def ins(name, *args):
    return edit.insn(name, *args)


def enter(main, sub):
    return ins("enter", main, sub, 0)


def world():
    """One of each construct the text has: every block shape, both layouts of set_target, an
    s8 operand, an end kind by name, a tail of two rows, lists with an
    empty slot and an External, labelled data, a blob and a header for some map types."""
    hub = edit.if_(
        "if_latch",
        then=[
            edit.if_(
                "if_combat_mode",
                0,
                then=[enter(0, 1)],
                else_=[edit.random([(8, [enter(3, 0)]), (16, [enter(0, 5), enter(3, 27)])])],
            ),
            ins("set_var", 4, 1),
            ins("call", 0),
        ],
        else_=[enter(0, 2)],
    )
    cases = edit.switch(
        "switch_area",
        cases=[(3, [ins("call", 0)]), (11, [ins("call", 1)])],
        default=[ins("call_ret", 0)],
    )
    shapes = [
        edit.repeat(3, [ins("wait", 5)]),
        edit.switch("switch_range", cases=[([enter(0, 1)],), ([enter(0, 2)],)]),
        edit.switch("switch_zone_relation", cases=[([enter(1, 0)],), ([],)]),
        edit.random([(10, [enter(0, 7)])], shift=3),
        ins("set_target", 3, 1, 0x0123),
        ins("set_target", 1, 2, 3),
        ins("walk", 0, 1, 0, 0, 0),
        edit.if_("if_pursuit_off_facing", -5, then=[ins("end", 0xF5)]),
    ]
    program = ir.Program(
        1,
        BASE,
        [
            ir.Routine("base_0", [hub, cases, ins("end", 0)], bytes(range(1, 21))),
            ir.Routine("call_0", [*shapes, ins("end", 1)]),
            ir.Routine("call_1", [ins("end", 1)]),
            ir.Table("base_l", ["base_0", None]),
            ir.Table("call_l", ["call_0", "call_1"]),
            ir.Table("walk_l", ["d0", ir.External(0x0020_0000), "d0_b"]),
            ir.Header("h0", ["base_l", "call_l", "walk_l", *[None] * 12], (0, 1, 2, 3, 5, 6, 7)),
            ir.Data("d0", bytes(range(1, 21)), {"d0": 0, "d0_b": 5}),
            ir.Blob(bytes.fromhex("0000803f") * 3),
        ],
    )
    return native(program)


def text_of(program):
    return "\n".join(line.text for line in source.render(program))


def lines_of(program):
    return text_of(program).split("\n")


def where(lines, stripped, start=0):
    """The index of the first line at or after `start` that reads `stripped`."""
    return next(index for index in range(start, len(lines)) if lines[index].strip() == stripped)


def indent(line):
    return line[: len(line) - len(line.lstrip())]


def all_nodes(program):
    return list(program.nodes())


def new_nodes(program):
    return [node for node in all_nodes(program) if node.pc is None]


def first_enter(program):
    """The node of the first `enter 0 1 0` of the program."""
    return next(
        node
        for node in all_nodes(program)
        if isinstance(node, ir.Insn) and node.args == {"main": 0, "sub": 1, "gate": 0}
    )


def native_ids(program):
    return {(node.id, node.pc) for node in all_nodes(program) if node.pc is not None}


# ---- the text


def test_arms_are_no_opcodes():
    arms = {node for marks in BLOCKS.values() for sub, node in marks.items()} - {"end"}
    assert not arms & set(BY_NAME)
    assert all(marks[CLOSE[shape]] == "end" for shape, marks in BLOCKS.items())


def test_round_trip():
    program = world()
    assert parse(text_of(program), like=program) == program


def test_round_trip_assembles_to_the_same_bytes():
    program = world()
    assert asm.assemble(parse(text_of(program), like=program)).data == asm.assemble(program).data


def test_render_of_parse_is_the_text():
    program = world()
    reparsed = parse(text_of(program))
    assert text_of(reparsed).split("\n")[1:] == lines_of(program)[1:]


def test_without_like_nothing_is_native():
    program = world()
    reparsed = parse(text_of(program))
    assert (reparsed.row, reparsed.base, reparsed.end, reparsed.sha1) == (1, BASE, 0, "")
    assert all(item.address is None for item in reparsed.items)
    assert all(node.pc is None for node in all_nodes(reparsed))
    assert [node.id for node in all_nodes(reparsed)] == [
        f"n{index}" for index in range(len(all_nodes(reparsed)))
    ]
    assert all(node.close is None for node in all_nodes(reparsed) if isinstance(node, ir.Block))


def test_the_text_is_forgiving():
    program = world()
    lines = lines_of(program)
    lines.insert(2, "   # a comment in the middle, anywhere")
    lines.insert(1, "")
    lines[where(lines, "end base")] += "   # and after a line"
    text = "\n".join(["# a header comment", *lines, "", "# the end"])
    assert parse(text, like=program) == program
    assert parse(text.replace("\n", "\r\n"), like=program) == program
    assert parse(text.replace("  ", "\t"), like=program) == program
    assert parse(text.replace("  ", "    "), like=program) == program


def test_names_and_numbers():
    text = HEAD + "routine r\n  end route\n  end 4\n  end 0xF5\n  end 245\n  enter 0 0x1 0\n"
    routine = parse(text).routines()[0]
    assert [node.args["kind"] for node in routine.body[:4]] == [4, 4, 0xF5, 0xF5]
    assert routine.body[4].args == {"main": 0, "sub": 1, "gate": 0}
    wide = parse(HEAD + "routine r\n  if_in_section 0x1F\n    end 1\n").routines()[0]
    assert wide.body[0].args == {"section": 31}


def test_label_operand():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "call 0")
    lines[line_index] = indent(lines[line_index]) + "call @call_1"
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert new.args == {"routine": ir.Sym("call_1")}
    assert check.check(edit.resolve(reparsed)) == []


# ---- identity


def test_changed_line_is_one_new_node():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "enter 0 1 0")
    lines[line_index] = indent(lines[line_index]) + "enter 3 0 0"
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert new.args == {"main": 3, "sub": 0, "gate": 0} and new.id == "n0"
    gone = first_enter(program)
    assert native_ids(reparsed) == native_ids(program) - {(gone.id, gone.pc)}
    assert check.check(edit.resolve(reparsed)) == []


def test_inserted_line_keeps_its_neighbours():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "enter 0 1 0")
    lines.insert(line_index, indent(lines[line_index]) + "wait 5")
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert new.opcode.name == "wait"
    assert native_ids(reparsed) == native_ids(program)
    assert check.check(edit.resolve(reparsed)) == []


def test_deleted_line_keeps_the_rest():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "enter 0 1 0")
    gone = first_enter(program)
    del lines[line_index]
    reparsed = parse("\n".join(lines), like=program)
    assert new_nodes(reparsed) == []
    assert native_ids(reparsed) == native_ids(program) - {(gone.id, gone.pc)}


def test_added_arm_keeps_the_code_inside():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "switch_area")
    default_index = where(lines, "default", line_index)
    lines[default_index:default_index] = [
        indent(lines[line_index]) + "case 27",
        indent(lines[line_index]) + "  wait 1",
    ]
    reparsed = parse("\n".join(lines), like=program)
    assert [(type(node).__name__, node.id) for node in new_nodes(reparsed)] == [
        ("Arm", "n0"),
        ("Insn", "n1"),
    ]
    assert native_ids(reparsed) == native_ids(program)
    switch = next(
        node
        for node in all_nodes(reparsed)
        if isinstance(node, ir.Block) and node.opcode.name == "switch_area"
    )
    assert switch.pc is not None and switch.close is not None
    assert check.check(edit.resolve(reparsed)) == []


def test_changed_arm_operand_is_a_new_arm_with_its_body():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "case 11")
    lines[line_index] = indent(lines[line_index]) + "case 12"
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert isinstance(new, ir.Arm) and new.args == {"case": 12} and new.body[0].pc is not None


def test_changed_opener_is_a_new_block_with_its_insides():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "if_pursuit_off_facing -5")
    lines[line_index] = indent(lines[line_index]) + "if_pursuit_off_facing 5"
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert isinstance(new, ir.Block) and new.args == {"deg": 5} and new.head[0].pc is not None


def test_moved_code_is_new():
    program = world()
    lines = lines_of(program)
    line_index = where(lines, "set_var 4 1")
    moved = lines.pop(line_index)
    wait_index = where(lines, "wait 5")
    lines.insert(wait_index, indent(lines[wait_index]) + moved.strip())
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert new.opcode.name == "set_var"


def test_new_ids_follow_the_ones_in_use():
    program = world()
    program.items[0].body[-1].id = "n7"
    reparsed = parse(text_of(program) + "\nroutine more\n  wait 1\n  wait 2\n", like=program)
    assert [node.id for node in new_nodes(reparsed)] == ["n8", "n9"]


def test_items_take_their_address_by_name():
    program = world()
    lines = lines_of(program)
    lines[where(lines, "routine call_1")] = "routine call_2"
    lines[where(lines, "table base_l: base_0 -")] = "table base_l: base_0 - -"
    reparsed = parse(
        "\n".join(lines).replace("call_l: call_0 call_1", "call_l: call_0 call_2"), like=program
    )
    items_by_name = {item.name: item for item in reparsed.items if not isinstance(item, ir.Blob)}
    old = {item.name: item for item in program.items if not isinstance(item, ir.Blob)}
    assert items_by_name["call_2"].address is None and all(
        node.pc is None for node in ir.walk(items_by_name["call_2"].body)
    )
    assert (
        items_by_name["base_l"].address == old["base_l"].address
        and items_by_name["call_0"].address == old["call_0"].address
    )
    assert (reparsed.base, reparsed.end, reparsed.sha1) == (program.base, program.end, program.sha1)


def test_blobs_match_by_their_bytes():
    program = world()
    lines = lines_of(program)
    assert parse("\n".join(lines), like=program).items[-1].address == program.items[-1].address
    lines[-1] = lines[-1].replace("3f", "3e", 1)
    assert parse("\n".join(lines), like=program).items[-1].address is None


def test_unlisted_nodes_of_a_new_routine_are_new():
    program = world()
    reparsed = parse(text_of(program) + "\nroutine more\n  enter 0 1 0\n", like=program)
    assert reparsed.routines()[-1].address is None and new_nodes(reparsed)[0].pc is None


def test_like_must_be_the_row():
    program = world()
    lines = lines_of(program)
    other = "\n".join(["row 2" + lines[0][5:], *lines[1:]])
    with pytest.raises(ParseError, match="line 1: .*row 2, not row 1"):
        parse(other, like=program)
    sha = "\n".join([lines[0][:-3] + "abc", *lines[1:]])
    with pytest.raises(ParseError, match="line 1: .*another game build"):
        parse(sha, like=program)
    with pytest.raises(ParseError, match="another game build"):
        parse("\n".join(["row 1 at 0x00100000", *lines[1:]]), like=program)
    assert parse("\n".join(lines), like=program) == program


# ---- errors

ERRORS = [
    ("routine r\n  frob 1", 3, 3, "frob is no instruction"),
    ("routine r\n  enter 0 1", 3, 3, "enter takes 3 operand(s) (main sub gate), not 2"),
    ("routine r\n  nop 1", 3, 3, "nop takes 0 operand(s), not 1"),
    ("routine r\n  enter 0 1 x", 3, 13, "gate is 'x', not a number"),
    ("routine r\n  enter 0 256 0", 3, 11, "sub 256 does not fit 1 byte(s)"),
    ("routine r\n  if_pursuit_off_facing -129", 3, 25, "deg -129 does not fit 1 byte(s)"),
    ("routine r\n  end nonsense", 3, 7, "kind is 'nonsense', not a number"),
    ("routine r\n  enter @a 0 0", 3, 9, "main is no list index: it takes a number, not @a"),
    ("routine r\n  call @nowhere", 3, 9, "nothing is named nowhere"),
    ("routine r\n  if_latch\n  case 3", 4, 3, "if_latch takes no case (its arms: else)"),
    ("routine r\n  else", 3, 3, "else belongs to no block here"),
    ("routine r\n  wait 1\n  else", 4, 3, "else belongs to no block here"),
    ("routine r\n  repeat 2\n  else", 4, 3, "repeat takes no else (its arms: none)"),
    ("routine r\n  if_latch\n  else\n  else", 5, 3, "else is out of order in if_latch"),
    ("routine r\n  switch_area\n  default\n  case 1", 5, 3, "case is out of order in switch_area"),
    (
        "routine r\n  switch_area\n  default\n  default",
        5,
        3,
        "default is out of order in switch_area",
    ),
    ("routine r\n  switch_section\n  case", 4, 3, "case takes 1 operand(s) (section), not 0"),
    ("routine r\n  random\n" + "  branch 1\n" * 14, 17, 3, "random has at most 13 arms"),
    ("routine r\n  wait 1\n    wait 2", 4, 5, "wait is an instruction: nothing goes under it"),
    ("routine r\n  : 00", 3, 3, "unexpected `:`"),
    ("routine r\n  wait: 1", 3, 7, "unexpected `:`"),
    ("routine r\n  end 1\n  tail 00 0", 4, 11, "'0' is no byte: two hex digits"),
    ("routine r\n  end 1\n  tail 00\n  end 1", 5, 3, "only `: 00 01` rows follow the tail"),
    ("routine r\n    wait 1\n  wait 2", 4, 1, "indentation matches no enclosing level"),
    ("routine r\nroutine r", 3, 9, "r is named already, on line 2"),
    ("routine r\ntable r:", 3, 7, "r is named already, on line 2"),
    ("routine 1r", 2, 9, "'1r' is no name: letters, digits and _, not starting with a digit"),
    (
        "routine extern",
        2,
        9,
        "'extern' is no name: letters, digits and _, not starting with a digit",
    ),
    ("routine", 2, 1, "a routine is `routine NAME`"),
    ("table t: x", 2, 10, "nothing is named x"),
    ("table t: extern", 2, 10, "extern takes an address"),
    ("table t extern", 2, 1, "a list is `table NAME: entries`"),
    ("table t:\n  wait 1", 2, 1, "a list is `table NAME: entries`"),
    ("data d\n  d: 00\n  d: 01", 4, 3, "d is named already, on line 2"),
    ("data d\n  e: 00\n  d: 01", 4, 3, "d is named already, on line 2"),
    ("data d\n  00", 3, 3, "a row of bytes is `label: 00 01` or `: 00 01`"),
    ("blob\n  x: 00", 3, 3, "a row of bytes is `label: 00 01` or `: 00 01`"),
    ("blob\n  : zz", 3, 5, "'zz' is no byte: two hex digits"),
    ("header h variants 0-x", 2, 19, "'0-x' is no list of map types: `0-4,6`"),
    ("header h\n  base -\n  walk -", 4, 3, "field 1 is call, not walk"),
    ("header h\n  base - -", 3, 3, "base takes one entry: a name, `-` or `extern ADDR`"),
    ("header h\n  base nowhere", 3, 8, "nothing is named nowhere"),
    ("header h variants 3-1", 2, 19, "'3-1' is no list of map types: `0-4,6`"),
    ("wait 1", 2, 1, "wait starts no item: routine, table, data, blob or header"),
    ("routine r\n  wait $", 3, 8, "frames is '$', not a number"),
    ("header h variants 0-4,x", 2, 19, "'0-4,x' is no list of map types: `0-4,6`"),
    ("header h\n  base extern", 3, 8, "extern takes an address"),
    ("header h\n  base extern zz", 3, 15, "the address is 'zz', not a number"),
    ("blob\nblob x", 3, 1, "a blob is `blob`, then rows of bytes"),
    ("data", 2, 1, "a data run is `data NAME`"),
    ("data a b", 2, 1, "a data run is `data NAME`"),
    ("routine r\n  end 1\n  tail:", 4, 3, "tail takes bytes: `tail 00 01`"),
    ("routine r\n  wait 1\n  case 1", 4, 3, "case belongs to no block here"),
    ("table t extern x:", 2, 1, "a list is `table NAME: entries`"),
]


@pytest.mark.parametrize(("body", "line", "column", "what"), ERRORS)
def test_errors(body, line, column, what):
    with pytest.raises(ParseError) as error:
        parse(HEAD + body)
    assert str(error.value) == f"line {line}: {what}"
    assert (error.value.line, error.value.column) == (line, column)


def test_error_columns():
    with pytest.raises(ParseError) as error:
        parse(HEAD + "routine r\n  enter 0 1 x")
    assert (error.value.line, error.value.column) == (3, 13)


@pytest.mark.parametrize(
    ("text", "line", "column", "what"),
    [
        ("", 1, 1, "the text is empty: the first line is `row N at ADDR`"),
        ("# nothing but a comment\n", 1, 1, "the text is empty: the first line is `row N at ADDR`"),
        ("routine r", 1, 1, "the first line is `row N at ADDR [end ADDR sha1 HEX]`"),
        ("row 1", 1, 1, "the first line is `row N at ADDR [end ADDR sha1 HEX]`"),
        ("row 1 at 0x10 end 0x20", 1, 1, "the first line is `row N at ADDR [end ADDR sha1 HEX]`"),
        ("row x at 0x10", 1, 5, "the row is 'x', not a number"),
        ("\n  row 1 at 0x10", 2, 1, "unexpected indent"),
        (
            "row 1 at 0x10\n  routine r",
            1,
            1,
            "the first line is `row N at ADDR [end ADDR sha1 HEX]`",
        ),
    ],
)
def test_region_errors(text, line, column, what):
    with pytest.raises(ParseError) as error:
        parse(text)
    assert str(error.value) == f"line {line}: {what}"
    assert (error.value.line, error.value.column) == (line, column)


def test_region_line_forms():
    assert parse("row 1 at 0x00100000").items == []
    program = parse("row 7 at 0x0010 end 0x0020 sha1 ab12")
    assert (program.row, program.base, program.end, program.sha1) == (7, 0x10, 0, "")
    assert parse("row 7 at 0x0010 end 0x0020 sha1").items == []


# ---- the game


def test_game_round_trip(rows):
    slowest = (0.0, 0, 0)
    for species, (scripts, progs) in rows.items():
        for row, program in progs.items():
            text = text_of(program)
            start_time = time.perf_counter()
            reparsed = parse(text, like=program)
            took = time.perf_counter() - start_time
            assert reparsed == program, (species, row)
            assert asm.assemble(reparsed).data == scripts.ovl.read(
                program.base, program.end - program.base
            ), (species, row)
            slowest = max(slowest, (took, species, row))
    print(f"slowest parse: {slowest[0]:.2f} s, em{slowest[1]:02d} row {slowest[2]}")
    assert slowest[0] < 10


@pytest.fixture(scope="module")
def em75(rows):
    return rows[75][1][75]


def routine_start(lines, name):
    return where(lines, f"routine {name}")


def test_game_without_like(em75):
    lines = lines_of(em75)
    reparsed = parse("\n".join(lines))
    assert text_of(reparsed).split("\n")[1:] == lines[1:]
    assert all(node.pc is None for node in all_nodes(reparsed)) and all(
        item.address is None for item in reparsed.items
    )


def test_game_changed_line(em75):
    program, lines = em75, lines_of(em75)
    line_index = where(lines, "enter 0 1 0", routine_start(lines, "base_0"))
    lines[line_index] = indent(lines[line_index]) + "enter 3 0 0"
    reparsed = parse("\n".join(lines), like=program)
    (new,) = new_nodes(reparsed)
    assert new.args == {"main": 3, "sub": 0, "gate": 0}
    assert check.check(edit.resolve(reparsed)) == []
    assert len(native_ids(reparsed)) == len(native_ids(program)) - 1


def test_game_inserted_and_deleted_lines(em75):
    program, lines = em75, lines_of(em75)
    line_index = where(lines, "enter 0 1 0", routine_start(lines, "base_0"))
    more = [*lines[:line_index], indent(lines[line_index]) + "wait 5", *lines[line_index:]]
    reparsed = parse("\n".join(more), like=program)
    assert [node.opcode.name for node in new_nodes(reparsed)] == ["wait"] and native_ids(
        reparsed
    ) == native_ids(program)
    assert check.check(edit.resolve(reparsed)) == []
    fewer = parse("\n".join([*lines[:line_index], *lines[line_index + 1 :]]), like=program)
    assert new_nodes(fewer) == [] and len(native_ids(fewer)) == len(native_ids(program)) - 1


def test_game_added_case(em75):
    program, lines = em75, lines_of(em75)
    line_index = where(lines, "switch_area", routine_start(lines, "base_1"))
    lines[line_index + 1 : line_index + 1] = [
        indent(lines[line_index]) + "case 2",
        indent(lines[line_index]) + "  wait 1",
    ]
    reparsed = parse("\n".join(lines), like=program)
    assert [type(node).__name__ for node in new_nodes(reparsed)] == ["Arm", "Insn"]
    assert native_ids(reparsed) == native_ids(program)
    assert check.check(edit.resolve(reparsed)) == []


def test_game_misordered_case_is_found(em75):
    program, lines = em75, lines_of(em75)
    line_index = where(lines, "switch_area", routine_start(lines, "base_1"))
    lines[line_index + 1 : line_index + 1] = [
        indent(lines[line_index]) + "case 4",
        indent(lines[line_index]) + "  wait 1",
    ]
    found = check.check(edit.resolve(parse("\n".join(lines), like=program)))
    assert [path.code for path in found] == ["ORDERED"]


# ---- the command


@pytest.fixture
def synthetic(monkeypatch):
    program = world()
    monkeypatch.setattr(cli, "Extracted", SimpleNamespace(find=lambda root: None))
    monkeypatch.setattr(script, "Scripts", lambda game, _: None)
    monkeypatch.setattr(lift, "lift", lambda _, row=None: program)
    return program


def write(tmp_path, lines, name="edited.txt"):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_cli_check_clean(synthetic, tmp_path, capsys):
    path = write(tmp_path, lines_of(synthetic))
    assert main(["script", "75", "--check", path]) == 0
    assert capsys.readouterr().out == ""


def test_cli_check_lists_findings(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    line_index = where(lines, "random_shifted 3")
    lines[line_index + 1] = lines[line_index + 1].replace("branch 10", "branch 11")
    assert main(["script", "75", "--check", write(tmp_path, lines)]) == 1
    (out,) = capsys.readouterr().out.splitlines()
    assert re.fullmatch(
        r"error \S+: random_shifted weights add up to 33.*\[RANDOM_WEIGHTS\].*", out
    )


def test_cli_check_index_past_list(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    line_index = where(lines, "call 0")
    lines[line_index] = indent(lines[line_index]) + "call 2"
    assert main(["script", "75", "--check", write(tmp_path, lines)]) == 1
    assert (
        "error base_0: call call[2] under h0: the list has 2 entries [INDEX_PAST_LIST] (node n0)"
        in capsys.readouterr().out
    )


def test_cli_check_warning_passes(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    line_index = where(lines, "end return", where(lines, "routine call_0"))
    lines[line_index] = indent(lines[line_index]) + "goto 1"
    assert main(["script", "75", "--check", write(tmp_path, lines)]) == 0
    assert capsys.readouterr().out.startswith("warning call_0: goto base[1] under h0")


def test_cli_parse_error(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    lines[where(lines, "enter 0 2 0")] += " 1"
    path = write(tmp_path, lines)
    assert main(["script", "75", "--check", path]) == 1
    err = capsys.readouterr().err
    assert path in err and "enter takes 3 operand(s)" in err and "line " in err


def test_cli_build(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    out, tab = tmp_path / "out.bin", tmp_path / "out.json"
    path = write(tmp_path, lines)
    assert main(["script", "75", "--build", path, "-o", str(out), "--map", str(tab)]) == 0
    img = asm.assemble(synthetic)
    assert out.read_bytes() == img.data and "bytes" in capsys.readouterr().out
    manifest = json.loads(tab.read_text())
    assert (
        manifest["base"] == BASE
        and manifest["size"] == len(img.data)
        and manifest["relocs"] == img.relocs
    )
    assert manifest["headers"] == {
        f"0x{address:08X}": offset for address, offset in img.headers.items()
    }
    assert manifest["origin"] == {f"0x{pc:08X}": offset for pc, offset in img.origin.items()}
    assert (
        manifest["items"]["call_0"] == list(img.items["call_0"])
        and manifest["closes"] == img.closes
    )


def test_cli_build_edited_at_a_base(synthetic, tmp_path):
    lines = lines_of(synthetic)
    line_index = where(lines, "enter 0 2 0")
    lines.insert(line_index, indent(lines[line_index]) + "wait 9")
    out = tmp_path / "out.bin"
    argv = ["script", "75", "--build", write(tmp_path, lines), "-o", str(out)]
    assert main([*argv, "--base", "0x00300000"]) == 0
    got = out.read_bytes()
    assert got != asm.assemble(synthetic).data
    resolved = edit.resolve(parse("\n".join(lines), like=synthetic))
    assert got == asm.assemble(resolved, 0x0030_0000).data


def test_cli_build_refuses_an_error(synthetic, tmp_path, capsys):
    lines = lines_of(synthetic)
    line_index = where(lines, "random_shifted 3")
    lines[line_index + 1] = lines[line_index + 1].replace("branch 10", "branch 11")
    out = tmp_path / "out.bin"
    assert main(["script", "75", "--build", write(tmp_path, lines), "-o", str(out)]) == 1
    assert not out.exists() and "[RANDOM_WEIGHTS]" in capsys.readouterr().out


def test_cli_build_arguments(synthetic, tmp_path, capsys):
    path = write(tmp_path, lines_of(synthetic))
    assert main(["script", "75", "--build", path]) == 1
    assert "--build needs -o OUT" in capsys.readouterr().err
    assert main(["script", "75", "--build", path, "--check", path, "-o", str(tmp_path / "x")]) == 1
    assert "exclusive" in capsys.readouterr().err
    assert main(["script", "75", "--check", str(tmp_path / "missing.txt")]) == 1


def test_cli_game(game, tmp_path, capsys):
    data = str(game.root)
    src = tmp_path / "em75.txt"
    assert main(["script", "75", "--source", "-o", str(src), "--data", data]) == 0
    assert main(["script", "75", "--check", str(src), "--data", data]) == 0
    assert capsys.readouterr().out == ""
    out, tab = tmp_path / "em75.bin", tmp_path / "em75.json"
    argv = ["script", "75", "--build", str(src), "-o", str(out), "--map", str(tab), "--data", data]
    assert main(argv) == 0
    scripts = script.Scripts(game, 75)
    program = lift.lift(scripts)
    assert out.read_bytes() == scripts.ovl.read(program.base, program.end - program.base)
    assert json.loads(tab.read_text())["headers"][f"0x{program.headers()[0].address:08X}"] >= 0
    lines = src.read_text().split("\n")
    line_index = where(lines, "enter 0 1 0", routine_start(lines, "base_0"))
    lines[line_index] = indent(lines[line_index]) + "enter 3 0 0"
    edited = write(tmp_path, lines)
    assert main(["script", "75", "--build", edited, "-o", str(out), "--data", data]) == 0
    got, was = out.read_bytes(), scripts.ovl.read(program.base, program.end - program.base)
    assert (
        len(got) == len(was)
        and [index for index in range(len(was)) if got[index] != was[index]] != []
    )
    assert main(["script", "75", "--check", edited, "--row", "76", "--data", data]) == 1


def test_threads_parse_alone():
    def arm(word: str, level: int) -> str:
        return f"{'  ' * level}{word}\n{'  ' * (level + 1)}enter 2 1 0"

    depth = range(12)
    text = "\n".join(
        [arm("if_mode2", level) for level in depth]
        + [arm("else", level) for level in reversed(depth)]
    )
    alone = nodes(text)

    def parses(_: int) -> bool:
        return all(nodes(text) == alone for _ in range(40))

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(parses, range(8)))
