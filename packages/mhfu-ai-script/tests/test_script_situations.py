# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Combat tables of their own for a situation (`mhfu_ai_script.situations`)."""

import pytest
from mhfu_ai_script import (
    asm,
    build,
    check,
    combat,
    combat_edit,
    edit,
    editset,
    ir,
    refs,
    situations,
)
from mhfu_ai_script.combat_edit import FULL, GONE, ColumnEdit
from mhfu_ai_script.doc import DocError
from mhfu_ai_script.editset import EditSet
from mhfu_ai_script.situations import Situation, Situations, needing
from mhfu_ai_script.testing import program_of

ENDS = edit.insn("end", 0)


def table(*weights, filler=0):
    """A choice whose branch `k` plays `(1, k)`, after `filler` steps that do nothing."""
    idle = [edit.insn("rng_step")] * filler
    arms = [
        (weight, [*idle, edit.insn("enter", 1, number, 0)]) for number, weight in enumerate(weights)
    ]
    return edit.random(arms)


def tables_of(program):
    return [x for x in program.nodes() if isinstance(x, ir.Block) and x.opcode.name == "random"]


def applied(program, cells=None, **tables):
    edit_set = EditSet.from_lift(program)
    edit_set.tables = Situations({name: Situation(*one) for name, one in tables.items()})
    edit_set.cells = {key: ColumnEdit(shares) for key, shares in (cells or {}).items()}
    return editset.apply(program, edit_set)


def shape(nodes):
    """The tests and the tables of some code, each block with what is in its parts."""
    out = []
    for node in nodes:
        if isinstance(node, ir.Block):
            weights = [arm.args.get("weight") for arm in node.arms]
            if node.opcode.name == "random":
                out.append((node.id, weights))
            else:
                parts = [shape(part) for part in (node.head, *(arm.body for arm in node.arms))]
                out.append((node.opcode.name, *parts))
    return out


@pytest.fixture
def one():
    program = program_of({"base_0": [table(20, 12), ENDS]})
    (pick,) = tables_of(program)
    return program, pick


def body(got, routine="base_0"):
    return shape(got.program.item(routine).body)


def test_a_copy_plays_where_the_test_holds(one):
    program, pick = one
    first = pick.arms[0].id
    got = applied(program, {f"hurt/{pick.id}": {f"hurt/{first}": 1}}, hurt=(pick.id, "if_enraged"))
    assert body(got) == [("if_enraged", [(f"hurt/{pick.id}", [1, 31])], [(pick.id, [20, 12])])]
    assert got.findings == [] and got.touched == ("base_0",)
    assert [x for x in check.check(got.program) if x.level == "error"] == []
    assert shape(program.item("base_0").body) == [(pick.id, [20, 12])], "the lift stays"
    ids = [node.id for node in got.program.nodes()]
    assert len(ids) == len(set(ids)) and all(ids)


def test_a_switch_asks_for_its_case(one):
    program, pick = one
    got = applied(program, hurt=(pick.id, "switch_hp 30"))
    (((name, head, case, default),), hurt) = body(got), f"hurt/{pick.id}"
    assert (name, head) == ("switch_hp", []) and (case, default) == (
        [(hurt, [20, 12])],
        [(pick.id, [20, 12])],
    )
    (block, *_) = got.program.item("base_0").body
    assert [arm.args for arm in block.arms] == [{"case": 30}, {}]


def test_the_first_is_asked_first(one):
    program, pick = one
    both = {"hurt": (pick.id, "switch_hp 30"), "angry": (pick.id, "if_enraged")}
    for names in (["hurt", "angry"], ["angry", "hurt"]):
        got = applied(program, **{name: both[name] for name in names})
        first, second = names
        assert [sheet.id.split("/")[0] for sheet in combat.read(got.program).sheets] == [
            first,
            second,
            pick.id,
        ]
    made = [Situations({name: Situation(*both[name]) for name in names}) for names in (both, names)]
    assert EditSet(1, "", tables=made[0]) != EditSet(1, "", tables=made[1])


def test_a_situation_of_a_situation(one):
    program, pick = one
    inner = {"worse": (f"hurt/{pick.id}", "if_enraged"), "hurt": (pick.id, "switch_hp 30")}
    got = applied(program, **inner)
    hurt, worse = f"hurt/{pick.id}", f"worse/hurt/{pick.id}"
    ((_, _, case, default),) = body(got)
    assert case == [("if_enraged", [(worse, [20, 12])], [(hurt, [20, 12])])]
    assert default == [(pick.id, [20, 12])]
    assert refs.inside(worse) == (["worse", "hurt"], pick.id)
    assert refs.base(worse) == pick.id


def test_every_map_of_the_table_has_the_copy():
    bodies = {
        "base_0": [table(20, 12), ENDS],
        "h1_base_0": [edit.insn("enter", 5, 5, 0), table(20, 12), ENDS],
        "h2_base_0": [table(1, 31), ENDS],
    }
    lists = {f"h{at}": {"base": [name]} for at, name in enumerate(bodies)}
    program = program_of(bodies, lists)
    here, there, _ = tables_of(program)
    hurt = {f"hurt/{one.id}": {f"hurt/{one.arms[0].id}": 1} for one in (here, there)}
    got = applied(program, hurt, hurt=(here.id, "if_enraged"), angry=(there.id, "if_latch"))
    for name, pick in (("base_0", here), ("h1_base_0", there)):
        rest = ("if_latch", [(f"angry/{pick.id}", [20, 12])], [(pick.id, [20, 12])])
        assert body(got, name) == [("if_enraged", [(f"hurt/{pick.id}", [1, 31])], [rest])]
    assert got.touched == ("base_0", "h1_base_0") and got.findings == []


def test_a_copy_is_of_what_the_other_edits_left(one):
    program, pick = one
    edit_set = EditSet.from_lift(program)
    edit_set.tables["hurt"] = Situation(pick.id, "if_enraged")
    edit_set.node(pick.arms[0].id).args["weight"] = 30
    edit_set.node(pick.arms[1].id).args["weight"] = 2
    got = editset.apply(program, edit_set)
    assert [weights for _, weights in (x for x in shape(tables_of(got.program)))] == [[30, 2]] * 2


@pytest.mark.parametrize(
    ("ref", "when", "code", "said"),
    [
        ("1:00000099", "if_enraged", GONE, "the table is gone"),
        ("hurt/1:00000099", "if_enraged", GONE, "the table is gone"),
        (None, "if_enraged 4", GONE, "if_enraged"),
        (None, "switch_hp", GONE, "switch_hp"),
        (None, "switch_hp low", GONE, "its operands are numbers"),
        (None, "enter 1 1 0", GONE, "is no test"),
        (None, "", GONE, "is no test"),
    ],
)
def test_one_that_does_not_fit_leaves_the_table(one, ref, when, code, said):
    program, pick = one
    got = applied(program, {f"hurt/{pick.id}": {"1:0": 4}}, hurt=(ref or pick.id, when))
    (found,) = got.findings
    assert (found.code, check.node_of(found)) == (code, "hurt") and said in found.message
    assert body(got) == [(pick.id, [20, 12])]


def test_a_table_too_long_to_stand_twice_stands_once():
    program = program_of({"base_0": [table(20, 6, 6, filler=400), ENDS]})
    (pick,) = tables_of(program)
    assert [x for x in check.check(program) if x.level == "error"] == []
    got = applied(program, hurt=(pick.id, "if_enraged"))
    (found,) = got.findings
    assert found.code == FULL and "too long to stand twice" in found.message
    assert asm.assemble(got.program).data == asm.assemble(program).data


def test_a_table_with_a_pick_over_a_shifted_one_stands_once():
    shifted = edit.random([(32, [edit.insn("enter", 2, 1, 0)])], shift=1)
    block = edit.switch("switch_range", cases=[([table(20, 12)],), ([shifted],)])
    program = program_of({"base_0": [edit.random([(32, [block])]), ENDS]})
    (sheet,) = {sheet.id for sheet in combat.read(program).sheets}
    got = applied(program, hurt=(sheet, "if_enraged"))
    (found,) = got.findings
    assert found.code == FULL and "cannot stand twice" in found.message
    assert asm.assemble(got.program).data == asm.assemble(program).data


def test_what_goes_with_a_situation():
    made = Situations(
        a=Situation("1:00000010", "if_enraged"),
        b=Situation("a/1:00000010", "switch_hp 30"),
        c=Situation("b/a/1:00000010", "switch_hp 10"),
        d=Situation("1:00000010", "switch_hp 50"),
    )
    assert needing(made, ["a"]) == {"a", "b", "c"}
    assert needing(made, ["b", "gone"]) == {"b", "c"}


def test_data_round_trip(one):
    _, pick = one
    made = Situations(b=Situation(pick.id, "if_enraged"), a=Situation(pick.id, "switch_hp 30"))
    edit_set = EditSet(1, "0" * 40, tables=made)
    data = edit_set.to_data()
    assert list(data["table"]) == ["b", "a"]
    assert data["table"]["a"] == {"of": pick.id, "when": "switch_hp 30"}
    assert EditSet.from_data(1, data) == edit_set and not edit_set.is_empty()
    assert edit_set.copy() == edit_set and edit_set.copy().tables is not edit_set.tables


@pytest.mark.parametrize(
    ("value", "said"),
    [
        ({" ": {}}, "no name"),
        ({"a/b": {}}, "no name"),
        ({"1:00000010": {}}, "no name"),
        ({"hurt": {"of": 4}}, "table hurt of"),
        ({"hurt": {"at": ""}}, "has no at"),
        ({"hurt": "if_enraged"}, "table hurt"),
    ],
)
def test_bad_data(value, said):
    with pytest.raises(DocError, match=said):
        situations.read(value)


def test_another_row_has_its_own_ids():
    edit_set = EditSet(1, "0" * 40, tables=Situations(x=Situation("y/1:00000010", "if_enraged")))
    edit_set.cells = {"x/y/1:00000010": ColumnEdit({"x/y/1:00000013": 4, "mine": 0})}
    got = edit_set.retarget(2)
    assert got.tables == {"x": Situation("y/2:00000010", "if_enraged")}
    assert got.cells == {"x/y/2:00000010": ColumnEdit({"x/y/2:00000013": 4, "mine": 0})}


def test_renumbered_code_takes_its_copies_along():
    edit_set = EditSet(1, "0" * 40, tables=Situations(x=Situation("y/u1.8", "if_enraged")))
    edit_set.cells = {"x/y/u1.8": ColumnEdit({"x/y/u1.9": 4, "mine": 0}, "", {"mine": "other"})}
    edit_set.rename({"u1.8": "u1.10", "u1.9": "u1.11"}.__getitem__)
    assert edit_set.tables == {"x": Situation("y/u1.10", "if_enraged")}
    assert edit_set.cells == {
        "x/y/u1.10": ColumnEdit({"x/y/u1.11": 4, "mine": 0}, "", {"mine": "other"})
    }


@pytest.fixture
def ranged():
    """A table of two columns, and what is set in the first: of its own and of two copies."""
    near, far = table(20, 12), table(8, 24)
    block = edit.switch("switch_range", cases=[([near],), ([far],)])
    program = program_of({"base_0": [block, ENDS]})
    block, *_ = program.item("base_0").body
    pick = block.arms[0].body[0]
    edit_set = EditSet.from_lift(program)
    edit_set.tables["hurt"] = Situation(block.id, "switch_hp 30")
    edit_set.tables["angry"] = Situation(f"hurt/{block.id}", "if_enraged")
    for before in ("", "hurt/", "angry/hurt/"):
        edit_set.cells[before + pick.id] = ColumnEdit({before + pick.arms[0].id: 4})
    return program, block, pick, edit_set


def test_reverting_a_table_takes_its_situations_along(ranged):
    program, block, _, edit_set = ranged
    editset.revert_node(edit_set, program, block.id)
    assert edit_set.is_blank()


def test_reverting_a_choice_leaves_those_of_its_copies(ranged):
    program, _, pick, edit_set = ranged
    editset.revert_node(edit_set, program, pick.id)
    assert [*edit_set.tables] == ["hurt", "angry"]
    assert [*edit_set.cells] == [f"hurt/{pick.id}", f"angry/hurt/{pick.id}"]


def test_a_copy_plays_what_another_edit_took_out(ranged):
    program, block, pick, edit_set = ranged
    other = block.arms[1].body[0].arms[0].id
    for before in ("", "hurt/"):
        edit_set.cells[before + pick.id] = ColumnEdit({before + other: 8})
    del edit_set.tables["angry"], edit_set.cells[f"angry/hurt/{pick.id}"]
    edit_set.node(other).delete = True
    edit_set.node(block.arms[1].body[0].arms[1].id).args = {"weight": 32}
    got = editset.apply(program, edit_set)
    assert [found.message for found in got.findings] == []
    weights = {
        node.id: [arm.args["weight"] for arm in node.arms] for node in tables_of(got.program)
    }
    assert weights[pick.id] == weights[f"hurt/{pick.id}"] and len(weights[pick.id]) == 3


@pytest.mark.parametrize(
    ("around", "tables", "last"),
    [
        ("if_enraged", {"angry": "if_enraged"}, True),
        ("if_enraged", {"hurt": "switch_hp 30"}, False),
        ("if_latch", {"half": "switch_hp 50", "low": "switch_hp 20"}, True),
        ("if_latch", {"low": "switch_hp 20", "half": "switch_hp 50"}, False),
        ("if_latch", {"low": "switch_hp 20", "low/half": "switch_hp 50"}, True),
        ("if_latch", {"half": "switch_hp 50", "half/low": "switch_hp 20"}, False),
        ("if_latch", {"none": "switch_hp 0"}, True),
    ],
)
def test_a_test_that_is_settled_on_the_way(around, tables, last):
    program = program_of({"base_0": [edit.if_(around, then=[table(20, 12)]), ENDS]})
    (pick,) = tables_of(program)
    made = {}
    for name, when in tables.items():
        copy, slash, own = name.rpartition("/")
        made[own] = Situation(f"{copy}{slash}{pick.id}", when)
    got = applied(program, **{name: (one.table, one.when) for name, one in made.items()})
    assert got.findings == []
    name, one = [*made.items()][-1]
    assert situations.settled(got.program, name, one) is last


def test_a_table_that_only_another_map_runs():
    bodies = {"base_0": [edit.insn("enter", 1, 1, 0), ENDS], "h1_base_0": [table(20, 12), ENDS]}
    lists = {f"h{at}": {"base": [name]} for at, name in enumerate(bodies)}
    program = program_of(bodies, lists)
    (pick,) = tables_of(program)
    got = applied(program, hurt=(pick.id, "switch_hp 30"))
    assert not situations.settled(got.program, "hurt", Situation(pick.id, "switch_hp 30"))


@pytest.mark.parametrize("overlay", [2, 14, 15, 17, 20, 21, 33, 40, 54, 59, 75, 82, 83])
def test_every_table_of_the_game_takes_a_situation(game, overlay):
    lifted = build.lift_row(game, overlay, overlay)
    before = [sheet.id for sheet in combat.read(lifted).sheets]
    told = set()
    edit_set = EditSet.from_lift(lifted)
    for number, sheet in enumerate(before[:: 1 + len(before) // 40]):
        twins = {names[sheet] for names in combat_edit.on_other_maps(lifted, sheet)}
        if told.isdisjoint({sheet, *twins}):
            told |= {sheet}
            edit_set.tables[f"copy {number}"] = Situation(sheet, "if_var 9 200")
    got = editset.apply(lifted, edit_set)
    assert {found.code for found in got.findings} <= {FULL}
    assert len(got.findings) <= 0.2 * len(edit_set.tables)
    assert [x for x in check.check(got.program) if x.level == "error"] == []
    after = {sheet.id: sheet for sheet in combat.read(got.program).sheets}
    copied = [name for name in after if refs.inside(name)[0]]
    assert len(copied) >= 0.8 * len(edit_set.tables)
    for name in copied:
        sheet = refs.base(name)
        copy, left = ([row.combo.key for row in after[one].rows] for one in (name, sheet))
        assert copy == left
