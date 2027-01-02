# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The brain file: edits per species row as TOML, code as source text."""

import re
import tomllib

import mhfu_ai_script as script
import pytest
from mhfu import checkout
from mhfu.files import EM_SPECIES
from mhfu_ai_script import brainfile, build, edit, editset, ir, parse
from mhfu_ai_script.brainfile import BrainFileError
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.editset import Anchor, EditSet, Insert, ListEdit
from mhfu_ai_script.situations import Situation, Situations

SHA = "ab" * 20


def enter(main, sub):
    return edit.insn("enter", main, sub, 0)


def sample():
    """An edit set with every kind of edit, code built by hand and as text."""
    edit_set = EditSet(75, SHA, also=[76, 88])
    edit_set.node("75:00000001").args["weight"] = 10
    edit_set.node("75:00000002").delete = True
    edit_set.node("75:00000003").bypass = "then"
    edit_set.node("75:00000004").move = Anchor("after", "75:00000005")
    edit_set.node("75:00000006").arms = ["75:00000008", "75:00000007"]
    edit_set.inserts["u2"] = Insert(
        Anchor("before", "75:00000009"),
        [edit.if_("if_enraged", then=[enter(3, 0), edit.insn("call", ir.Sym("spin"))])],
    )
    edit_set.inserts["u10"] = Insert(
        Anchor("into", "75:0000000A", 0),
        parse.nodes("if_in_pair 0 1\n  enter 3 0 0\nelse\n  call 2\nrepeat 2\n  enter 0 1 0\n"),
    )
    edit_set.inserts["u3"] = Insert(
        Anchor("after", "u2.0"), [], ir.Arm(1, {"weight": 4}, [enter(0, 2)])
    )
    edit_set.routines["spin"] = [
        edit.random([(16, [enter(3, 3)]), (8, [enter(3, 27)])]),
        edit.switch("switch_hp", cases=[(1, [enter(2, 0)])], default=[enter(2, 1)]),
        edit.insn("end", 1),
    ]
    edit_set.lists["h0.call"] = ListEdit({1: "spin", 3: None}, ["spin"], fork=True)
    edit_set.lists["h0.deep0"] = ListEdit({0: ir.External(0x1234)})
    edit_set.names["base_0"] = "Top"
    edit_set.notes["75:00000001"] = "more of the bite"
    return edit_set


def filled():
    brain_file = brainfile.new(75, "Tigrex")
    brain_file.pairs.update({(3, 27): "tail spin", (0, 2): "alert hub"})
    brain_file.put(sample())
    return brain_file


# ---- the format


def test_a_new_file_is_a_header():
    brain_file = brainfile.new(75, "Tigrex")
    brain_file.pairs[(1, 4)] = "charge"
    assert brainfile.dumps(brain_file) == (
        'schema = 1\noverlay = 75\nlabel = "Tigrex"\n\n[pairs]\n"1,4" = "charge"\n'
    )
    assert brainfile.dumps(brainfile.new(7)) == "schema = 1\noverlay = 7\n"


def test_names_of_variables_and_ranges():
    brain_file = brainfile.new(75)
    brain_file.vars.update({4: "in_hunt_area", 2: ""})
    brain_file.ranges[5] = "out of reach"
    text = brainfile.dumps(brain_file)
    assert text.endswith('[vars]\n4 = "in_hunt_area"\n\n[ranges]\n5 = "out of reach"\n')
    back = brainfile.loads(text)
    assert (back.vars, back.ranges) == ({4: "in_hunt_area"}, {5: "out of reach"})
    assert brainfile.dumps(back.copy()) == text


def test_round_trip_in_normal_form():
    brain_file = filled()
    text = brainfile.dumps(brain_file)
    back = brainfile.loads(text)
    assert brainfile.dumps(back) == text
    assert (back.overlay, back.label, back.pairs) == (75, "Tigrex", brain_file.pairs)
    assert editset.equal(back.rows[75], brain_file.rows[75])


def test_normal_form_is_sorted():
    text = brainfile.dumps(filled())
    sections = re.findall(r"^\[(.*)\]$", text, re.M)
    assert sections[:2] == ["pairs", "row.75"]
    assert [section for section in sections if re.fullmatch(r"row\.75\.insert\.u\d+", section)] == [
        "row.75.insert.u2",
        "row.75.insert.u3",
        "row.75.insert.u10",
    ]
    nodes = [
        section for section in sections if ".node." in section and not section.endswith("move")
    ]
    assert len(nodes) == 4 and nodes == sorted(nodes)
    assert tomllib.loads(text)["row"]["75"]["also"] == [76, 88]


def test_code_is_text():
    text = brainfile.dumps(filled())
    assert 'code = """\nif_enraged\n  enter 3 0 0\n  call @spin\n"""' in text
    assert "[row.75.routine]" in text and 'spin = """\nrandom\n' in text


def test_the_repo_file_is_in_normal_form():
    path = checkout.path("brains") / "em75.toml"
    brain_file = brainfile.load(path)
    assert (brain_file.overlay, brain_file.label, brain_file.rows) == (75, "Tigrex", {})
    assert brain_file.pairs[(0, 2)] == "alert hub"
    assert brainfile.dumps(brain_file) == path.read_text()


def test_every_brain_file_in_the_repo_is_named_for_its_overlay():
    for path in sorted((checkout.path("brains")).glob("em*.toml")):
        brain_file = brainfile.load(path)
        assert path.name == brainfile.filename(brain_file.overlay)
        assert brainfile.dumps(brain_file) == path.read_text()
    assert brainfile.filename(1) == "em01.toml" and brainfile.filename(75) == "em75.toml"


def test_only_what_differs_is_written():
    brain_file = brainfile.new(75)
    brain_file.put(EditSet(75, SHA))
    brain_file.put(EditSet(81, SHA, also=[]))
    assert brainfile.dumps(brain_file) == "schema = 1\noverlay = 75\n"
    only_notes = EditSet(75, SHA)
    only_notes.notes["75:00000001"] = "keep"
    brain_file.put(only_notes)
    assert "[row.75.note]" in brainfile.dumps(brain_file)
    pruned = EditSet(75, SHA)
    pruned.node("75:00000001")  # an edit with nothing in it
    brain_file.put(pruned)
    assert "row" not in tomllib.loads(brainfile.dumps(brain_file))


def test_the_build_is_written_in_lower_case_and_also_sorted():
    brain_file = brainfile.new(75)
    edit_set = sample()
    edit_set.build, edit_set.also = SHA.upper(), [88, 76, 88]
    brain_file.put(edit_set)
    row_data = tomllib.loads(brainfile.dumps(brain_file))["row"]["75"]
    assert row_data["build"] == SHA and row_data["also"] == [76, 88]


def test_edits_are_found_by_row_and_alias():
    brain_file = filled()
    other = EditSet(81, SHA)
    other.names["x"] = "y"
    brain_file.put(other)
    assert brain_file.edits(75) is brain_file.rows[75]
    assert (
        brain_file.edits(76) is brain_file.rows[75] and brain_file.edits(88) is brain_file.rows[75]
    )
    assert brain_file.edits(81) is other
    assert brain_file.edits(82) is None


def test_copy_is_deep():
    brain_file = filled()
    twin = brain_file.copy()
    twin.rows[75].inserts.clear()
    twin.pairs.clear()
    assert brain_file.rows[75].inserts and brain_file.pairs


# ---- snippets


def snippet_cases():
    pick = edit.random([(16, [enter(3, 3)]), (8, [enter(3, 27)])], shift=None)
    return [
        [enter(3, 0)],
        [edit.if_("if_enraged", then=[enter(3, 0)], else_=[enter(0, 1)])],
        [edit.if_("if_in_section", 0x0102, then=[enter(1, 1)])],
        [pick],
        [edit.switch("switch_hp", cases=[(1, [enter(2, 0)]), (4, [enter(2, 1)])], default=[])],
        [edit.repeat(3, [enter(0, 1), edit.insn("call", ir.Sym("spin"))]), edit.insn("end", 1)],
        [],
    ]


@pytest.mark.parametrize("nodes", snippet_cases())
def test_a_snippet_reads_back_as_built(nodes):
    assert parse.nodes(brainfile.code(nodes)) == nodes


def test_snippet_text_has_no_comments_or_ids():
    text = brainfile.code(snippet_cases()[1])
    assert text == "if_enraged\n  enter 3 0 0\nelse\n  enter 0 1 0\n"
    assert all(node.id == "" and node.pc is None for node in ir.walk(parse.nodes(text)))


def test_snippets_are_numbered_past_a_program():
    program = ir.Program(1, 0, [ir.Routine("r", [edit.insn("end", 1)])])
    program.routines()[0].body[0].id = "n7"
    got = parse.nodes("if_enraged\n  enter 3 0 0\n", like=program)
    assert [node.id for node in ir.walk(got)] == ["n8", "n9"]


def test_a_snippet_error_names_its_line():
    with pytest.raises(parse.ParseError, match="line 2: enter takes 3 operand"):
        parse.nodes("if_enraged\n  enter 3\n")
    with pytest.raises(parse.ParseError, match="belongs to no block"):
        parse.nodes("else\n")


# ---- errors


def loads_error(text):
    with pytest.raises(BrainFileError) as error:
        brainfile.loads(text)
    return str(error.value)


def test_a_file_that_is_wrong():
    assert "not TOML" in loads_error("schema = ")
    assert "schema is 2" in loads_error("schema = 2\noverlay = 75\n")
    assert "schema is None" in loads_error("overlay = 75\n")
    assert "no colour" in loads_error("schema = 1\noverlay = 75\ncolour = 1\n")
    assert "overlay is no number" in loads_error('schema = 1\noverlay = "75"\n')
    assert "not one of the em overlays" in loads_error("schema = 1\noverlay = 76\n")
    assert "label is no text" in loads_error("schema = 1\noverlay = 75\nlabel = 1\n")
    assert 'no pair: "main,sub"' in loads_error('schema = 1\noverlay = 75\n[pairs]\n"1" = "x"\n')
    assert "no text" in loads_error('schema = 1\noverlay = 75\n[pairs]\n"1,2" = 3\n')
    assert "row is no table" in loads_error("schema = 1\noverlay = 75\nrow = 1\n")
    assert "vars: 'x' is no number" in loads_error('schema = 1\noverlay = 75\n[vars]\nx = "a"\n')
    assert "vars: 10 is not 1 to 9" in loads_error('schema = 1\noverlay = 75\n[vars]\n10 = "a"\n')
    assert "ranges: 0 is not 1 to 5" in loads_error('schema = 1\noverlay = 75\n[ranges]\n0 = "a"\n')
    assert "no text" in loads_error("schema = 1\noverlay = 75\n[ranges]\n1 = 2\n")


def test_rows_that_cannot_be_read():
    head = "schema = 1\noverlay = 75\n"
    assert "no species row number" in loads_error(head + '[row.x]\nbuild = "a"\n')
    assert "not a species row" in loads_error(head + '[row.0]\nbuild = "a"\n')
    assert "row 75: the edit set has no colour" in loads_error(head + "[row.75]\ncolour = 1\n")
    assert "row 75: " in loads_error(head + "[row.75.node.x]\nargs = 1\n")
    assert "lists itself" in loads_error(head + '[row.75]\nbuild = "a"\nalso = [75]\n')
    two = head + '[row.75]\nbuild = "a"\nalso = [76]\n[row.76]\nbuild = "a"\n'
    assert "row 76 is in the sections of row 75 and 76" in loads_error(two)
    three = '[row.75]\nbuild = "a"\nalso = [88]\n[row.81]\nbuild = "a"\nalso = [88]\n'
    assert "row 88 is in the sections of row 75 and 81" in loads_error(head + three)


def test_code_that_does_not_parse_is_found():
    text = (
        'schema = 1\noverlay = 75\n[row.75]\nbuild = "a"\n'
        '[row.75.insert.u1]\nafter = "75:00000001"\ncode = "enter 3 0 0\\n"\n'
        '[row.75.insert.u2]\nafter = "75:00000001"\ncode = "enter 3\\n"\n'
    )
    assert "row 75 insert u2: line 1: enter takes 3 operand(s)" in loads_error(text)
    head = 'schema = 1\noverlay = 75\n[row.75]\nbuild = "a"\n'
    text = head + '[row.75.routine]\nspin = "frob\\n"\n'
    assert "row 75 routine spin: line 1: frob is no instruction" in loads_error(text)


def test_the_bad_code_is_found_past_other_bad_data():
    text = (
        'schema = 1\noverlay = 75\n[row.75]\nbuild = "a"\n'
        '[row.75.insert.u1]\nafter = "75:00000001"\ncode = "enter 3\\n"\n'
        "[row.75.insert]\nu2 = 1\n"
    )
    assert "row 75 insert u1: line 1: enter takes 3 operand(s)" in loads_error(text)


def test_a_file_is_refused_with_its_path(tmp_path):
    path = tmp_path / "em75.toml"
    path.write_text("schema = 7\n")
    with pytest.raises(BrainFileError, match=re.escape(str(path)) + ": schema is 7"):
        brainfile.load(path)


def test_a_file_that_cannot_be_written():
    brain_file = brainfile.new(75)
    brain_file.overlay = 76
    with pytest.raises(BrainFileError, match="not one of the em overlays"):
        brainfile.dumps(brain_file)
    brain_file = brainfile.new(75)
    brain_file.rows[75] = EditSet(81, SHA)
    with pytest.raises(BrainFileError, match="under row 75 are row 81's"):
        brainfile.dumps(brain_file)
    with pytest.raises(BrainFileError):
        brainfile.new(3)


@pytest.mark.parametrize(
    "edits",
    [
        {"combos": {"said": ("1,1",)}},
        {"combos": {"v1.2": ("1,1",)}},
        {"combos": {"mine": ()}},
        {"combos": {"mine": ("1,1",)}, "cells": {"75:00000001": ColumnEdit({"mine": 40})}},
        {"tables": Situations({"a/b": Situation("75:00000001", "if_enraged")})},
        {"tables": Situations({"u1.2": Situation("75:00000001", "if_enraged")})},
    ],
)
def test_a_table_edit_that_would_not_load_is_not_written(edits):
    brain_file = brainfile.new(75)
    brain_file.rows[75] = EditSet(75, SHA, **edits)
    with pytest.raises(BrainFileError, match="row 75: "):
        brainfile.dumps(brain_file)


# ---- on disk


def test_save_and_load(tmp_path):
    path = tmp_path / "brains" / "em75.toml"
    brain_file = filled()
    assert brainfile.save(brain_file, path) == path
    assert path.read_text() == brainfile.dumps(brain_file)
    assert editset.equal(brainfile.load(path).rows[75], brain_file.rows[75])
    brain_file.label = "again"
    brainfile.save(brain_file, path)
    assert 'label = "again"' in path.read_text()
    assert [child.name for child in path.parent.iterdir()] == ["em75.toml"]


def test_save_replaces_through_a_temp_file(tmp_path):
    path = tmp_path / "em75.toml"
    path.write_text("old")
    brainfile.save(brainfile.new(75), path)
    assert path.read_text() == "schema = 1\noverlay = 75\n"
    assert [child.name for child in tmp_path.iterdir()] == ["em75.toml"]


# ---- with the game


@pytest.fixture(scope="module")
def lifts(game):
    """Every species row of every overlay as lifted, by overlay."""
    return {species: script.lift.lift_all(script.Scripts(game, species)) for species in EM_SPECIES}


def test_twins_are_rows_that_lift_the_same(lifts):
    assert brainfile.twins(lifts[75]) == [[76, 88]]
    assert brainfile.twins(lifts[1]) == [[1, 37, 42], [11, 41, 49]]
    assert brainfile.twins(lifts[33]) == []
    assert [76, 88] in brainfile.twins(lifts[75])
    assert sorted(row for twin_group in brainfile.twins(lifts[14]) for row in twin_group) == [
        14,
        26,
        43,
        44,
    ]


def test_snippet_ids_survive_a_save_and_load(game, lifts, tmp_path):
    lifted = lifts[75][75]
    edit_set = EditSet.from_lift(lifted)
    first = lifted.routines()[0].body[0]
    edit_set.inserts["u1"] = Insert(
        Anchor("before", first.id), parse.nodes("if_enraged\n  enter 3 0 0\n")
    )
    edit_set.inserts["u2"] = Insert(Anchor("after", "u1.0"), parse.nodes("enter 0 1 0\n"))
    brain_file = brainfile.new(75)
    brain_file.put(edit_set)
    before = build.compile(brain_file, game, 75, lift=lifted)
    brainfile.save(brain_file, tmp_path / "em75.toml")
    after = build.compile(brainfile.load(tmp_path / "em75.toml"), game, 75, lift=lifted)

    def ids(built):
        return [node.id for routine in built.program.routines() for node in ir.walk(routine.body)]

    assert before.ok and after.ok
    assert ids(before) == ids(after)
    assert {"u1.0", "u1.1", "u2.0"} <= set(ids(after))
    assert before.container == after.container and before.id == after.id
