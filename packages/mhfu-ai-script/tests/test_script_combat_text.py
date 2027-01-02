# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from fractions import Fraction
from math import inf

import pytest
from mhfu.cli import main
from mhfu_ai_script import (
    brainfile,
    build,
    combat,
    combat_model,
    combat_text,
    combat_words,
    edit,
    editset,
    ir,
)
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.opcodes import BY_NAME, Shape
from mhfu_ai_script.testing import native, program_of


def enter(main=0, sub=1):
    return edit.insn("enter", main, sub, 0)


def end(kind=0):
    return edit.insn("end", kind)


def fight():
    close = edit.random(
        [
            (16, [enter(1, 1), enter(3, 0)]),
            (8, [enter(1, 1), edit.random([(8, [enter(3, 4)]), (24, [enter(3, 11)])])]),
            (8, [edit.insn("call", 0)]),
        ]
    )
    away = edit.random([(32, [enter(16, 1)])])
    ranges = [[close], [away], [], [], []]
    return edit.switch("switch_range", cases=[(body,) for body in ranges])


def synthetic():
    """A program of no species: two situations, a split pick, a call and a range."""
    routines = {
        "base_0": [edit.if_("if_enraged", then=[fight()], else_=[fight(), enter(2, 2)]), end()],
        "base_1": [enter(2, 1), end()],
        "call_0": [enter(1, 2), end(1)],
    }
    return program_of(routines, {"h0": {"base": ["base_0", "base_1"], "call": ["call_0"]}})


WORDS = cat.Words(
    pairs={(1, 1): "turn", (16, 1): "p3_2_3_a1_s2"},
)
LIMITED = cat.Words(limits=((450.0, 1000.0, 2700.0, 5000.0),))

GOLDEN = """\
Fight: 2 sheets

enraged
                                         touch   near    mid    far  beyond
  turn > move 3-0                          50%      -      -      -       -
  turn > (25% move 3-4 | 75% move 3-11)    25%      -      -      -       -
  move 1-2                                 25%      -      -      -       -
  own 2-3                                    -   100%      -      -       -
  nothing                                    -      -   100%   100%    100%

calm
                                            touch   near    mid    far  beyond
  turn > move 3-0 ->                          50%      -      -      -       -
  turn > (25% move 3-4 | 75% move 3-11) ->    25%      -      -      -       -
  move 1-2 ->                                 25%      -      -      -       -
  own 2-3 ->                                    -   100%      -      -       -
  (goes on)                                     -      -   100%   100%    100%
  goes on to: the special case of base_0

Special cases
  calm: move 2-2 (base_0)

Other decision 1: 0 sheets, 1 special case"""


def test_a_headline_keeps_what_the_caller_still_plays():
    out = edit.if_("if_latch", then=[end(1)], else_=[enter(1, 1)])
    routines = {
        "base_0": [edit.random([(32, [edit.insn("call", 0), enter(7, 7)])]), end()],
        "call_0": [out, end(1)],
    }
    model = combat.read(program_of(routines, {"h0": {"base": ["base_0"], "call": ["call_0"]}}))
    ((row,),) = [sheet.rows for sheet in model.sheets]
    assert combat_text.headline(row.combo, cat.NO_WORDS) == "(move 1-1) > move 7-7"


def said(*body, **routines):
    """The headlines of the one sheet of `base_0`."""
    routines = {"base_0": [*body, end()], **routines}
    lists = {"base": ["base_0"]}
    for name in routines.keys() - {"base_0"}:
        lists[name[:-2]] = [name]
    model = combat.read(program_of(routines, {"h0": lists}))
    return [combat_text.headline(row.combo, cat.NO_WORDS) for row in model.sheets[0].rows]


def test_what_an_end_in_a_repeat_stops_is_not_said_to_follow():
    stop = edit.random([(16, [edit.repeat(2, [end()])]), (16, [])])
    body = edit.random([(32, [enter(4, 1), stop, enter(5, 1)])])
    assert said(body) == ["move 4-1 > (50% nothing | 50% move 5-1)"]


def shifted(*bodies):
    return edit.random([(16, body) for body in bodies], shift=2)


def test_a_headline_is_marked_where_it_says_a_doubtful_chance():
    body = edit.random([(32, [enter(1, 1), shifted([enter(2, 1)], [enter(3, 1)])])])
    mark = combat_words.UNCERTAIN
    assert said(body) == [f"move 1-1 > (50% move 2-1 | 50% move 3-1) {mark}"]


def test_a_headline_without_a_doubtful_chance_is_not_marked():
    silent = shifted([edit.insn("set_var", 1, 1)], [edit.insn("set_var", 1, 2)])
    assert said(edit.random([(32, [silent, enter(1, 1)])])) == ["move 1-1"]
    many = edit.random([(4, [enter(1, at)]) for at in range(8)], shift=2)
    body = edit.random([(32, [enter(2, 1), many, enter(2, 2)])])
    assert said(body) == ["move 2-1 > (one of 8 moves) > move 2-2"]


def test_a_pick_that_only_a_test_reaches_may_play_nothing():
    pick = edit.random([(16, [enter(3, 3)]), (16, [enter(3, 4)])])
    body = edit.random([(32, [enter(1, 1), edit.if_("if_aware", then=[pick])])])
    assert said(body) == ["move 1-1 > (nothing | (50% move 3-3 | 50% move 3-4))"]


def test_rows_are_numbered_among_those_shown():
    never = edit.random([(32, [enter(2, 1)]), (0, [edit.insn("set_var", 1, 2), enter(2, 1)])])
    program = program_of({"base_0": [never, end()]}, {"h0": {"base": ["base_0"]}})
    page = combat_text.render(combat.read(program), program, cat.NO_WORDS, everything=True)
    assert "move 2-1" in page and "#" not in page


def test_a_synthetic_fight_reads_like_this():
    program = synthetic()
    text = combat_text.render(combat.read(program), program, WORDS)
    assert text == GOLDEN


def test_every_group_is_shown_when_asked():
    program = synthetic()
    text = combat_text.render(combat.read(program), program, WORDS, everything=True)
    assert "Other decision 1: 0 sheets" in text and "any case: move 2-1 (base_1)" in text


def test_the_parts_say_what_each_cell_is():
    program = synthetic()
    model = combat.read(program)
    found = combat_text.groups(model, program)
    group = found[0]
    common, _ = combat_text.titles(group, cat.NO_WORDS)
    names = combat_text.sheet_names(found, cat.NO_WORDS)
    calm = combat_text.sheet_table(group.sheets[1], common, names, cat.NO_WORDS)
    assert combat_text.heading(group, cat.NO_WORDS) == "Fight: 2 sheets"
    assert calm.heads == ("touch", "near", "mid", "far", "beyond")
    assert calm.notes == ("goes on to: the special case of base_0",)
    (part,) = calm.parts
    assert part.coming_from == ""
    assert [(cell.text, cell.kind) for cell in part.rows[0].cells[:2]] == [
        ("50%", "share"),
        ("-", "none"),
    ]
    line = combat_text.special_line(group.specials[0], common, cat.NO_WORDS)
    assert line == ("calm", "move 2-2", "base_0")


def test_changed_cells_show_what_they_were():
    fight = edit.random([(16, [enter(1, 1)]), (12, [enter(1, 2)]), (4, [enter(1, 1)])])
    program = program_of({"base_0": [fight, end()]}, {"h0": {"base": ["base_0"]}})
    (block,) = [node for node in program.nodes() if isinstance(node, ir.Block)]
    edit_set = editset.EditSet.from_lift(program)
    edit_set.combos["mine"] = ("2,2",)
    edit_set.cells[block.id] = ColumnEdit({block.arms[0].id: 8, block.arms[2].id: 4, "mine": 8})
    got = editset.apply(program, edit_set)
    text = combat_text.render(
        combat.read(got.program), got.program, cat.NO_WORDS, everything=True, changes=got.shares
    )
    lines = [line.split() for line in text.splitlines() if "move" in line]
    assert lines == [
        ["move", "1-1", "38%*", "(63%)"],
        ["move", "1-2", "37%"],
        ["mine:", "move", "2-2", "25%*", "(0%)"],
    ]
    assert text.startswith("* set by the edits")
    plain = combat_text.render(combat.read(got.program), got.program, cat.NO_WORDS, everything=True)
    assert "*" not in plain and "(63%)" not in plain


def changed(body, **shares):
    """The tables of the first sheet with these shares in its first column, by the number of the
    branch."""
    program = program_of({"base_0": [*body, end()]}, {"h0": {"base": ["base_0"]}})
    sheet = combat.read(program).sheets[0]
    pick = ir.Index(program).node(sheet.columns[0].pick)
    edit_set = editset.EditSet.from_lift(program)
    cells = {pick.arms[int(name[1:])].id: share for name, share in shares.items()}
    edit_set.cells[pick.id] = ColumnEdit(cells)
    got = editset.apply(program, edit_set)
    sheet = next(one for one in combat.read(got.program).sheets if one.columns[0].pick == pick.id)
    return combat_text.sheet_table(sheet, (), {}, cat.NO_WORDS, got.shares).parts


def test_a_combo_set_to_nothing_stays_in_the_table():
    (part,) = changed([edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])])], b0=0)
    assert [(row.label, row.cells[0].text, row.cells[0].was) for row in part.rows] == [
        ("move 1-1", "0%", "50%"),
        ("move 1-2", "100%", "50%"),
    ]


def test_an_own_combo_goes_by_its_name():
    half = [edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])]), end()]
    program = program_of({"base_0": half}, {"h0": {"base": ["base_0"]}})
    pick = ir.Index(program).node(combat.read(program).sheets[0].columns[0].pick)
    edit_set = editset.EditSet.from_lift(program)
    edit_set.combos["mine"] = ("2,2", "set_var 1 7")
    edit_set.cells[pick.id] = ColumnEdit({"mine": 8, pick.arms[0].id: 8})
    got = editset.apply(program, edit_set)
    (sheet,) = combat.read(got.program).sheets
    (part,) = combat_text.sheet_table(sheet, (), {}, cat.NO_WORDS, got.shares).parts
    made = combat_text.combo_of(edit_set.combos["mine"])
    said = combat_text.named_label("mine", combat_text.headline(made, cat.NO_WORDS))
    assert sorted((row.name, row.label) for row in part.rows) == [
        ("", "move 1-1"),
        ("", "move 1-2"),
        ("mine", said),
    ]


def test_a_copied_combo_goes_by_its_moves():
    near, far = ([edit.random([(32, [enter(at, 1)])]), end()] for at in (1, 2))
    case = edit.switch("switch_range", cases=[(near,), (far,)])
    program = native(program_of({"base_0": [case, end()]}), pc_ids=True)
    edit_set = editset.EditSet.from_lift(program)
    edit_set.cells[near[0].id] = ColumnEdit({far[0].arms[0].id: 8})
    got = editset.apply(program, edit_set)
    (sheet,) = combat.read(got.program).sheets
    (part,) = combat_text.sheet_table(sheet, (), {}, cat.NO_WORDS, got.shares).parts
    assert [(row.name, row.label) for row in part.rows] == [("", "move 1-1"), ("", "move 2-1")]


def test_only_the_sheets_own_numbers_say_what_they_were():
    step = edit.random([(8, [edit.insn("rng_step")]), (24, [enter(3, 3), end()])])
    half = edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])])
    parts = changed([half, end()], b0=8)
    assert [cell.typed for part in parts for row in part.rows for cell in row.cells] == [
        True,
        False,
    ]
    body = [edit.if_("if_latch", then=[step]), half]
    program = program_of({"base_0": [*body, end()]}, {"h0": {"base": ["base_0"]}})
    sheet = next(one for one in combat.read(program).sheets if len(one.ways) == 2)
    pick = ir.Index(program).node(sheet.columns[0].pick)
    edit_set = editset.EditSet.from_lift(program)
    edit_set.cells[pick.id] = ColumnEdit({pick.arms[0].id: 4})
    got = editset.apply(program, edit_set)
    sheet = next(one for one in combat.read(got.program).sheets if len(one.ways) == 2)
    own, other = combat_text.sheet_table(sheet, (), {}, cat.NO_WORDS, got.shares).parts
    assert [row.cells[0].typed for row in own.rows] == [True, False]
    assert not any(row.cells[0].typed or row.cells[0].was for row in other.rows)


def test_the_detail_has_the_shares_and_the_calls():
    program = synthetic()
    sheet = combat.read(program).sheets[0]
    lines = [combat_text.detail(row.combo, WORDS) for row in sheet.rows]
    assert lines[1] == ["turn", "25%", "  move 3-4", "75%", "  move 3-11"]
    assert lines[2] == ["call call_0", "  move 1-2", "  end (return)"]


@pytest.mark.parametrize(
    ("index", "said"),
    [(0, "touch <450"), (3, "far <5000"), (4, "beyond >5000")],
)
def test_distances(index, said):
    assert combat_words.distance(index, 5, LIMITED) == said


def test_distances_of_the_user_and_skipped_ones():
    words = cat.Words(ranges={1: "close"}, limits=((-1.0, 100.0),))
    assert combat_words.distance(0, 2, words) == "close (never)"
    assert combat_words.distance(1, 3, words) == "range 2 <100"


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("p3_2_3", "own 2-3"),
        ("p3_2_3_c0_2", "own 2-3"),
        ("p3_2_3 + p3_1_10_s1", "own 2-3, own 1-10"),
        ("tail spin", "tail spin"),
    ],
)
def test_move_names(name, said):
    words = cat.Words(pairs={(3, 1): name})
    assert ", ".join(combat_words.move_names(3, 1, words)) == said


@pytest.mark.parametrize(
    ("opcode", "arm", "args", "said"),
    [
        ("if_enraged", 0, {}, "calm"),
        ("if_combat_mode", 0, {"mode": 0}, "in combat"),
        ("if_latch", -1, {}, "latch set"),
        ("if_sole_hunter", 0, {}, "not: only one hunter"),
        ("switch_flags16", 0, {"case": 3, "arms": 1}, "flags value: 3"),
        ("switch_flags16", 1, {"arms": 1}, "flags value: none of these"),
        ("switch_enemy_var", 1, {"arms": 1}, "enemy manager value: none of these "
         "(not certain in the game)"),
    ],
)  # fmt: skip
def test_situations(opcode, arm, args, said):
    answer = combat_model.Answer(opcode, arm, tuple(args.items()))
    assert combat_words.phrase(answer, cat.NO_WORDS) == said


def at_range(arm):
    return combat_model.Answer("switch_range", arm, (("arms", 5),))


def at_case(name, case, past=None):
    """The way of a switch's `case`, or of none of them, behind the cases up to `past`."""
    args = (("arms", 1),) if case is None else (("case", case), ("arms", 1))
    return combat_model.Answer(name, 0 if case else 1, args, past=past)


ENRAGED = combat_model.Answer("if_enraged", -1)


@pytest.mark.parametrize(
    ("where", "ends", "head"),
    [
        ([], (0, inf), "chance"),
        ([at_range(0)], (0, 450), "touch <450"),
        ([at_range(4)], (5000, inf), "beyond >5000"),
        ([at_case("switch_dist", 7)], (0, 700), "<700"),
        ([at_case("switch_dist", None, 7)], (700, inf), ">700"),
        ([at_case("switch_dist", 9, 7)], (700, 900), "<900"),
        ([at_range(1), at_case("switch_dist", 7)], (450, 700), "near <700"),
        ([at_range(1), at_case("switch_dist", None, 7)], (700, 1000), "near <1000"),
        ([at_range(4), at_case("switch_dist", None, 60)], (6000, inf), "beyond >6000"),
        ([at_range(4), ENRAGED, at_case("switch_dist", 60)], (5000, 6000), "beyond <6000, enraged"),
        ([at_range(0), at_case("switch_dist", None, 9)], (900, 450), "touch <450, >900"),
    ],
)
def test_how_far_a_column_reaches(where, ends, head):
    assert combat_words.reach(where, LIMITED) == ends
    column = combat_model.Column(tuple(where), "")
    sheet = combat_model.Sheet("base_0", (), (column,), ())
    assert combat_text.sheet_table(sheet, (), {}, LIMITED).heads == (head,)


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("switch_hp", "HP above 50 %"),
        ("switch_yaw", "angle beyond 70.3125 deg"),
        ("switch_dist", ">5000"),
    ],
)
def test_none_of_the_cases_names_the_last(name, said):
    assert combat_words.phrase(at_case(name, None, 50), cat.NO_WORDS) == said
    assert combat_words.phrase(at_case(name, None), cat.NO_WORDS).endswith(": none of these")


@pytest.mark.parametrize(
    ("limits", "default", "want"),
    [
        ((30, 60), True, {(30, None), (60, 30), (None, 60)}),
        ((60, 30), True, {(60, None), (None, 60)}),
        ((30, 60), False, {(30, None), (60, 30), (None, 60)}),
    ],
)
def test_the_cases_before_a_way_are_read(limits, default, want):
    picks = [edit.random([(20, [enter(1, one)]), (12, [enter(2, one)])]) for one in range(3)]
    cases = [(case, [pick, end()]) for case, pick in zip(limits, picks, strict=False)]
    last = [picks[2], end()]
    switch = edit.switch("switch_hp", cases=cases, default=last if default else None)
    after = [] if default else last
    program = program_of({"base_0": [switch, *after]})
    answers = [way.answers[-1] for sheet in combat.read(program).sheets for way in sheet.ways]
    assert {(dict(one.args).get("case"), one.past) for one in answers} == want


def test_the_data_keeps_the_ids():
    program = synthetic()
    data = json.loads(json.dumps(combat_model.to_data(combat.read(program))))
    known = {node.id for node in program.nodes()}
    rows = [row for sheet in data["sheets"] for row in sheet["rows"]]
    cells = [cell for row in rows for cell in row["cells"].values()]
    ids = [weight["node"] for cell in cells for weight in cell["weights"]]
    ids += [sheet["id"] for sheet in data["sheets"]]
    assert ids and set(filter(None, ids)) <= known


def test_the_command_reads_a_brain_file(game, tmp_path, capsys):
    doc = tmp_path / "em75.toml"
    brainfile.save(brainfile.BrainFile(75, pairs={(1, 2): "turn"}), doc)
    out = tmp_path / "table.txt"
    args = ["script", "--doc", str(doc), "--table", "--data", str(game.root), "-o", str(out)]
    assert main(args) == 0
    assert "Fight:" in out.read_text() and "turn > " in out.read_text()
    edit_set = editset.EditSet.from_lift(build.lift_row(game, 75, 75))
    edit_set.cells["75:00000001"] = ColumnEdit({"75:00000002": 4}, "calm > near")
    brainfile.save(brainfile.BrainFile(75, rows={75: edit_set}), doc)
    assert main(args) == 0
    assert out.read_text().startswith("left out: calm > near: the choice is gone\n")
    assert main([*args, "--variant", "99"]) == 1
    assert "no map type 99" in capsys.readouterr().err
    assert main([*args, "--json"]) == 0
    assert json.loads(out.read_text())["species"] == 75
    assert main([*args, "--stats"]) == 1
    assert "exclusive" in capsys.readouterr().err


TESTS = [
    name
    for name, opcode in BY_NAME.items()
    if opcode.shape in (Shape.IF_ELSE, Shape.SWITCH, Shape.BUCKET, Shape.ZONE)
]


@pytest.mark.parametrize("name", TESTS)
def test_every_test_has_words(name):
    args = {operand.name: 1 for operand in cat.entry(name).operands}
    args["arms"] = 3
    for arm in (-1, 0, 1):
        answer = combat_model.Answer(name, arm, tuple(args.items()))
        said = combat_words.phrase(answer, cat.NO_WORDS)
        assert said or name == "switch_species" or (name == "if_never" and arm != -1)


def test_chances_add_up_to_what_they_are_of():
    thirds = [Fraction(1, 3)] * 3
    assert combat_words.percents(thirds) == ["34%", "33%", "33%"]
    assert combat_words.percents([Fraction(1, 32), Fraction(31, 32)]) == ["3%", "97%"]


def told(routines, lists=None, **options):
    program = program_of(routines, lists and {"h0": lists})
    return combat_text.render(combat.read(program), program, cat.NO_WORDS, **options)


def test_a_branch_that_leaves_is_a_choice_not_a_sequence():
    leaving = edit.random([(16, [enter(1, 1), end()]), (16, [])])
    body = [edit.random([(32, [leaving, enter(2, 2)])]), end()]
    assert "(50% move 1-1 | 50% move 2-2)" in told({"base_0": body}, everything=True)


def test_a_sheet_behind_a_leaving_branch_says_not():
    pick = edit.random([(16, [enter(1, 1)]), (16, [enter(2, 2)])])
    body = [edit.if_("if_enraged", then=[enter(3, 3), end()]), pick, end()]
    assert "\ncalm" in told({"base_0": body}, everything=True)


def test_a_call_that_saves_no_return_is_marked():
    routines = {
        "base_0": [edit.insn("call_deep", 0, 0), enter(2, 2), end()],
        "deep_0": [edit.random([(32, [enter(1, 1)])]), end(2)],
    }
    assert combat_words.UNCERTAIN in told(
        routines, {"base": ["base_0"], "deep0": ["deep_0"]}, everything=True
    )


@pytest.mark.timeout(60)
def test_the_sheets_of_every_script_read_as_text(combat_models):
    done = set()
    for program, model in combat_models.values():
        if id(model) in done:
            continue
        done.add(id(model))
        combat_text.render(model, program, cat.NO_WORDS, everything=True)
        for case in model.specials:
            combat_text.detail(combat_model.Combo(case.steps), cat.NO_WORDS)
        for sheet in model.sheets:
            for row in sheet.rows:
                combat_text.detail(row.combo, cat.NO_WORDS)
