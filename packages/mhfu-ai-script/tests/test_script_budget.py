# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu import addresses
from mhfu_ai_script import budget, check, edit, ir, lift
from mhfu_ai_script.budget import Budget
from mhfu_ai_script.check import node_of
from mhfu_ai_script.opcodes import FIRST_DEEP, LISTS
from mhfu_ai_script.testing import PROGRAM_BASE as BASE
from mhfu_ai_script.testing import native


def nop():
    return edit.insn("nop")


def nops(count):
    return [nop() for _ in range(count)]


def enter(main=0, sub=1, gate=0):
    return edit.insn("enter", main, sub, gate)


def build(routines, lists=None):
    """A native program of routines by name and the entries of each list by slot name; the
    base list defaults to the first routine."""
    lists = lists or {"base": [next(iter(routines))]}
    items = [ir.Routine(name, body) for name, body in routines.items()]
    fields = [None] * FIRST_DEEP
    for name, entries in lists.items():
        address = LISTS[name] if name in LISTS else FIRST_DEEP + int(name.removeprefix("deep"))
        fields += [None] * (address + 1 - len(fields))
        fields[address] = f"{name}_l"
        items.append(ir.Table(f"{name}_l", entries))
    items.append(ir.Header("h0", fields, tuple(range(17))))
    return native(ir.Program(1, BASE, items))


_ROUTINES = {"call": "call_0", "ret": "ret_0", "deep0": "deep0_0", "loop": "loop_0"}


def _lists_base(count):
    return {"base": [f"base_{index}" for index in range(count)]}


def _lists(*names):
    """The base list and a list holding one routine for each name, as `build` takes them."""
    return {"base": ["base_0"], **{name: [_ROUTINES[name]] for name in names}}


def count(routines, lists=None, entry="base_0"):
    return Budget(build(routines, lists)).runs[entry].count


# ---- how the game counts


def test_enter_only():
    assert count({"base_0": [enter()]}) == 1


@pytest.mark.parametrize(
    ("body", "want"),
    [
        # opener + body + the marker it falls onto, or the opener alone when it is skipped
        (lambda: edit.if_("if_latch", then=[nop(), nop()], else_=[nop()]), 5),
        (lambda: edit.if_("if_latch", then=[nop(), nop()]), 5),
        (lambda: edit.if_("if_latch", then=[], else_=[nop(), nop()]), 5),
        (lambda: edit.if_("if_latch", then=[nop()], else_=[]), 4),
        (
            lambda: edit.switch(
                "switch_species",
                cases=[(1, [nop()]), (2, [nop(), nop()])],
                default=[nop(), nop(), nop()],
            ),
            6,
        ),
        (lambda: edit.switch("switch_species", cases=[(1, [nop()]), (2, [nop(), nop()])]), 5),
        (
            lambda: edit.random([(10, [nop()]), (10, [nop(), nop()]), (12, [nop(), nop(), nop()])]),
            6,
        ),
        (lambda: edit.repeat(3, [nop(), nop()]), 11),
    ],
    ids=[
        "if_else",
        "if",
        "if_empty_then",
        "else_empty",
        "switch",
        "no_default",
        "random",
        "repeat",
    ],
)
def test_blocks(body, want):
    assert count({"base_0": [body(), enter()]}) == want  # the enter is 1 more


def test_path_ids():
    program = build({"base_0": [nop(), edit.if_("if_latch", then=[nop()]), enter()]})
    run = Budget(program).runs["base_0"]
    assert (run.path, run.ends, run.count) == (("n0", "n1", "n2", "n1", "n3"), "enter", 5)


def test_calls():
    base = [edit.insn("call", 0), nop(), enter()]
    assert (
        count({"base_0": base, "call_0": [nop(), nop(), edit.insn("end", 1)]}, _lists("call")) == 6
    )
    deep = {
        "base_0": base,
        "call_0": [edit.insn("call_deep", 0, 0), nop(), edit.insn("end", 1)],
        "deep0_0": [nop(), edit.insn("end", 2)],
    }
    assert count(deep, _lists("call", "deep0")) == 8
    result = {
        "base_0": [edit.insn("call_ret", 0), nop(), enter()],
        "ret_0": [nop(), nop(), edit.insn("end", 3)],
    }
    assert count(result, _lists("ret")) == 6


def test_goto_and_fall_off():
    two = {"base_0": [edit.insn("goto", 1)], "base_1": [nop(), enter()]}
    assert count(two, {"base": ["base_0", "base_1"]}) == 3
    run = Budget(build({"base_0": [nop()]})).runs["base_0"]
    assert (run.count, run.ends) == (2, "reset")  # the byte past the end is dispatched


def test_unbounded():
    spin = {"base_0": [enter()], "base_1": [edit.insn("goto", 1)]}
    run = Budget(build(spin, {"base": ["base_0", "base_1"]})).runs["base_1"]
    assert (run.unbounded, run.ends, run.count) == (True, "unbounded", budget.LIMIT + 1)


def test_unbounded_run_in_full():
    spin = {"base_0": [enter()], "base_1": [edit.insn("goto", 1)]}
    program = build(spin, {"base": ["base_0", "base_1"]})
    run = Budget(program).runs["base_1"]
    assert run == budget.Run(
        "base_1",
        "h0",
        budget.LIMIT + 1,
        budget.LIMIT + 1,
        (program.item("base_1").body[0].id,),
        "unbounded",
        False,
        True,
    )
    assert Budget(program).new == {}  # nothing new in it


def test_new_unbounded_run_is_new():
    spin = {"base_0": [enter()], "base_1": [nop(), edit.insn("end", 0)]}
    program = build(spin, {"base": ["base_0", "base_1"]})
    edit.put(program, "base_1", [edit.insn("goto", 1)])
    run = Budget(program).new["base_1"]
    assert (run.new, run.unbounded, run.ends, run.count) == (True, True, "unbounded", 1000)


def test_interrupt_run_through_new_code():
    routines = {
        "base_0": [enter(), nop(), enter()],
        "int_0": [edit.insn("end", 0xFC)],
    }
    program = build(routines, {"base": ["base_0"], "int_0x20": ["int_0"]})
    edit.put(program, "int_0", [nop(), nop()])
    program_budget = Budget(program)
    run = program_budget.new["int_0"]
    assert (run.own, run.count, run.ends, run.new) == (3, 4, "int", True)
    assert program_budget.runs["int_0"].count == 4


def test_restart_once():
    body = [edit.if_("if_latch", then=[nop(), nop(), enter()]), nop(), edit.insn("end", 0)]
    program_budget = Budget(build({"base_0": body}))
    # a first pass that restarts (open, nop, end), then one that yields (open, nop, nop, enter)
    assert (program_budget.runs["base_0"].count, program_budget.direct["base_0"].count) == (7, 4)
    assert program_budget.runs["base_0"].path == ("n0", "n4", "n5", "n0", "n1", "n2", "n3")
    assert program_budget.direct["base_0"].path == ("n0", "n1", "n2", "n3")


def test_interrupt_end_restarts_base():
    routines = {
        "base_0": [enter(), nop(), nop(), nop(), enter()],
        "int_0": [nop(), edit.insn("end", 0xFC)],
    }
    program_budget = Budget(build(routines, {"base": ["base_0"], "int_0x20": ["int_0"]}))
    run = program_budget.runs["int_0"]
    # not at the resume point after the first enter, which is 4 more: base[0] again
    assert (run.own, run.count, run.ends) == (2, 3, "int")
    assert run.path == ("n5", "n6", "n0")


def test_resume_points():
    program = build({"base_0": [enter(0, 1), nop(), enter(0, 2)]})
    program_budget = Budget(program)
    assert program_budget.runs["base_0"].count == 1
    assert program_budget.runs["after n0"].count == 2  # nop, enter


def test_resume_keeps_the_stack():
    routines = {
        "base_0": [edit.insn("call", 0), nop(), enter()],
        "call_0": [enter(), nop(), edit.insn("end", 1)],
    }
    program_budget = Budget(build(routines, _lists("call")))
    assert program_budget.runs["base_0"].count == 2  # call, enter
    assert (
        program_budget.runs["after n3"].count == 4
    )  # nop, end return, then back in the caller: nop, enter


def test_route_ops_may_be_unarmed():
    routines = {
        "base_0": [edit.insn("route_run"), enter()],
        "loop_0": [nop(), edit.insn("end", 0xFB)],
    }
    # armed: route_run, nop, end loop_next, enter; unarmed: route_run, enter
    assert count(routines, {"base": ["base_0"], "loop": ["loop_0"]}) == 4


def test_walk_runs_its_routines():
    routines = {
        "base_0": [edit.insn("walk", 0, 0, 0, 0, 1), enter()],
        "w0": [nop(), edit.insn("end", 0xFE)],
        "w1": [nop(), nop(), edit.insn("end", 0xFF)],
    }
    lists = {"base": ["base_0"], "walk": ["w0", "w1"]}
    assert count(routines, lists) == 5  # walk, w1's two nops and end, enter


def test_nested_call_keeps_the_return():
    routines = {
        "base_0": [edit.insn("call", 0), nop(), enter()],
        "call_0": [edit.insn("call", 1), nop(), nop(), edit.insn("end", 1)],
        "call_1": [edit.insn("end", 1)],
    }
    lists = {"base": ["base_0"], "call": ["call_0", "call_1"]}
    assert count(routines, lists) == 5  # the inner return goes to base_0


def test_return2_depth():
    routines = {
        "base_0": [edit.insn("call", 0), nop(), enter()],
        "call_0": [edit.insn("call_deep", 0, 0), nop(), edit.insn("end", 1)],
        "deep0_0": [edit.insn("call_deep", 0, 1), nop(), edit.insn("end", 2)],
        "deep0_1": [edit.insn("end", 2)],
    }
    lists = {"base": ["base_0"], "call": ["call_0"], "deep0": ["deep0_0", "deep0_1"]}
    # the inner call_deep saves nothing: its return2 goes back to call_0, past deep0_0's nop
    assert count(routines, lists) == 8


def test_return_frees_the_slot():
    routines = {"base_0": [edit.insn("call", 0), edit.insn("call", 0), nop(), enter()]}
    routines["call_0"] = [edit.insn("end", 1)]
    assert count(routines, _lists("call")) == 6  # both calls come back


def test_return2_frees_the_deep_slot():
    routines = {
        "base_0": [edit.insn("call", 0), nop(), enter()],
        "call_0": [edit.insn("call_deep", 0, 0)] * 2 + [nop(), edit.insn("end", 1)],
        "deep0_0": [edit.insn("end", 2)],
    }
    lists = {"base": ["base_0"], "call": ["call_0"], "deep0": ["deep0_0"]}
    assert count(routines, lists) == 9


def test_return_ret_keeps_the_depth():
    routines = {
        "base_0": [edit.insn("call", 0), nop(), enter()],
        "call_0": [
            edit.insn("call_ret", 0),
            edit.insn("call", 1),
            nop(),
            nop(),
            edit.insn("end", 1),
        ],
        "call_1": [edit.insn("end", 1)],
        "ret_0": [edit.insn("end", 3)],
    }
    lists = {"base": ["base_0"], "call": ["call_0", "call_1"], "ret": ["ret_0"]}
    assert count(routines, lists) == 7  # the inner call still returns to base_0


@pytest.mark.parametrize("kind", [4, 5, 0xFB, 0xFE, 0xFF])
def test_route_ends_return(kind):
    routines = {
        "base_0": [edit.insn("route_run"), enter()],
        "loop_0": [nop(), edit.insn("end", kind)],
    }
    assert count(routines, {"base": ["base_0"], "loop": ["loop_0"]}) == 4


_LISTS = {name: [f"{name}_{index}" for index in range(2)] for name in ("base", *_ROUTINES, "node")}


def _step(draw):
    """An instruction that goes on, calls, jumps, yields or ends."""
    which = st.integers(0, 1)
    makers = [
        nop,
        enter,
        lambda: edit.insn(draw(st.sampled_from(["call", "call_ret", "goto"])), draw(which)),
        lambda: edit.insn("call_deep", 0, draw(which)),
        lambda: edit.insn("call_spot", 1, 1),
        lambda: edit.insn("route_run"),
        lambda: edit.insn("end", draw(st.sampled_from([0, 1, 2, 3, 4, 0xFB]))),
    ]
    return draw(st.sampled_from(makers))()


@st.composite
def _calling(draw):
    """A program whose routines call each other every way there is; some of its code is new."""
    body = st.composite(lambda pick, size: [_step(pick) for _ in range(pick(st.integers(1, size)))])
    routines = {
        name: [*draw(body(3)), edit.if_("if_mode2", then=draw(body(2)), else_=draw(body(2)))]
        for names in _LISTS.values()
        for name in names
    }
    program = build(routines, _LISTS)
    edit.put(
        program, draw(st.sampled_from(sorted(routines))), [pick([1, 1], nop()), *draw(body(2))]
    )
    return program


@given(program=_calling())
def test_a_return_no_run_reads_changes_nothing(program):
    def found():
        made = Budget(program)
        runs = {
            name: (run_info.count, run_info.unbounded or run_info.path)
            for name, run_info in made.runs.items()
            if not name.startswith("after")
        }
        said = [(finding.code, finding.message) for finding in check.check(program)]
        return runs, made.worst.count, made.restarts, made.draws, made.stalls, said

    lean = found()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(budget._Walk, "_lean", lambda self, state: state)
        assert found() == lean


def test_a_return_no_run_reads_is_dropped():
    arms = [(1, [edit.insn("call_ret", index)]) for index in range(3)]
    routines = {
        "base_0": [edit.random(arms), enter()],
        "base_1": [nop(), edit.insn("goto", 0)],
        **{f"ret_{index}": [edit.insn("goto", 1)] for index in range(3)},
    }
    lists = {"base": ["base_0", "base_1"], "ret": [f"ret_{index}" for index in range(3)]}
    (walk,) = Budget(build(routines, lists)).walks
    inside = [state for state in walk.memo if state.site == walk.graph.entry["base_1"]]
    assert {state.rets for state in inside} == {(-1,) * 4}


def test_ignored_end_ends_the_run():
    run = Budget(build({"base_0": [edit.insn("end", 7)]})).runs["base_0"]
    assert (run.count, run.ends) == (1, "end")


def test_call_to_an_empty_slot_resets():
    program = build(
        {"base_0": [edit.insn("call", 1), enter()], "call_0": [enter()]}, _lists("call")
    )
    run = Budget(program).runs["base_0"]
    assert (run.count, run.ends) == (1, "reset")


def test_return_with_no_caller():
    run = Budget(build({"base_0": [edit.insn("end", 1)]})).runs["base_0"]
    assert (run.count, run.ends) == (1, "end")


def test_goto_stays_inside_a_list():
    lone = build({"base_0": [edit.insn("goto", 5), enter()]})
    run = Budget(lone).runs["base_0"]
    assert (run.count, run.ends) == (1, "reset")  # no such entry


def test_goto_base_is_a_restart():
    routines = {"base_0": [enter()], "base_1": [edit.insn("goto", 0)]}
    run = Budget(build(routines, {"base": ["base_0", "base_1"]})).runs["base_1"]
    assert (run.count, run.ends) == (2, "enter")  # goto, then base[0] yields


def test_restart_without_a_base_list():
    program = build({"loop": [edit.insn("end", 0)]}, {"loop": ["loop"]})
    assert Budget(program).runs == {}


def test_a_second_restart_ends_the_run():
    program = build({"base_0": [edit.insn("goto", 0)]})
    run = Budget(program).runs["base_0"]
    assert (run.ends, run.count) == ("loop", 2)


# ---- new code


def test_new_runs():
    program = build({"base_0": [nop(), enter()]})
    program_budget = Budget(program)
    assert program_budget.new == {}
    edit.put(program, "base_0", [nop()])
    program_budget = Budget(program)
    assert (
        program_budget.runs["base_0"].count,
        program_budget.new["base_0"].count,
        program_budget.new["base_0"].new,
    ) == (3, 3, True)
    assert program_budget.new["base_0"].path[0] == "n2"


# ---- contexts


def test_contexts():
    routines = {
        "base_0": [edit.insn("call", 0), enter(), edit.insn("end", 0)],
        "call_0": [edit.insn("call_deep", 0, 0), edit.insn("end", 1)],
        "deep0_0": [edit.insn("end", 2)],
        "int_0": [edit.insn("end", 0xFC)],
        "orphan": [edit.insn("end", 1)],
    }
    lists = {"base": ["base_0"], "call": ["call_0"], "deep0": ["deep0_0"], "int_0x20": ["int_0"]}
    got = budget.contexts(build(routines, lists))
    assert got["base_0"] == {"base"}
    assert got["call_0"] == {"base", "call"}  # a call's return label stays with the callee
    assert got["deep0_0"] == {"base", "deep"}
    assert got["int_0"] == {"int_0x20"} and got["orphan"] == set()


def test_contexts_of_routes():
    routines = {
        "base_0": [edit.insn("route_run"), edit.insn("call_spot", 1, 2), edit.insn("goto", 1)],
        "base_1": [edit.insn("walk", 0, 1, 0, 0, 1), edit.insn("end", 0)],
        "step": [edit.insn("end", 0xFE)],
        "arrive": [edit.insn("end", 0xFF)],
        "loop_0": [edit.insn("end", 0xFB)],
        "node_0": [edit.insn("end", 4)],
        "int_0": [edit.insn("call", 0), edit.insn("end", 0xFC)],
        "callee": [edit.insn("end", 1)],
    }
    lists = {
        "base": ["base_0", "base_1"],
        "walk": ["step", "arrive"],
        "loop": ["loop_0"],
        "node": ["node_0"],
        "call": ["callee"],
        "int_0x20": ["int_0"],
    }
    got = budget.contexts(build(routines, lists))
    assert got["base_1"] == {"base"}  # a goto gives what the caller has
    assert got["step"] == got["arrive"] == {"base", "walk"}
    assert got["loop_0"] == {"base", "loop"} and got["node_0"] == {"base", "node"}
    assert got["callee"] == {"int_0x20", "call"}  # the interrupt's own label goes on


def test_contexts_past_a_slot_with_data():
    items = [
        ir.Routine("base_0", [edit.insn("call", 0), edit.insn("end", 0)]),
        ir.Data("call_0", b"\x02\x03", {"call_0": 0}),
        ir.Table("base_l", ["base_0"]),
        ir.Table("call_l", ["call_0"]),
        ir.Header("h0", ["base_l", "call_l"], tuple(range(17))),
    ]
    assert budget.contexts(native(ir.Program(1, BASE, items))) == {"base_0": {"base"}}


def test_contexts_short_header():
    items = [
        ir.Routine("base_0", [edit.insn("route_run"), edit.insn("end", 0)]),
        ir.Table("base_l", ["base_0"]),
        ir.Header("h0", ["base_l"], tuple(range(17))),
    ]
    assert budget.contexts(native(ir.Program(1, BASE, items))) == {"base_0": {"base"}}


def test_needs():
    assert [budget.needs(index) for index in (0, 1, 2, 3, 0xFC, 0xF8, 0xFF, 99)] == [
        "base",
        "call",
        "deep",
        "ret",
        "int_0x20",
        "int_0x08",
        "walk",
        None,
    ]


# ---- findings on edited code


def world():
    """A hub with a random pick and a call, the pieces most edits touch."""
    base = [
        edit.if_("if_latch", then=[enter(0, 1)]),
        edit.random([(16, [enter(1, 0)]), (16, [])]),
        edit.insn("call", 0),
        edit.insn("end", 0),
    ]
    call = [nop(), edit.insn("end", 1)]
    return build({"base_0": base, "call_0": call}, _lists("call"))


def findings(program, code=None):
    got = check.check(edit.resolve(program))
    return [finding for finding in got if finding.code == code] if code else got


def codes(program):
    return [(finding.level, finding.code) for finding in findings(program)]


def test_world_is_clean():
    program = world()
    assert codes(program) == []
    edit.insert(program, "n1", [nop()])
    edit.put(program, "call_0", [nop()])
    edit.insert(program, "n3", [nop()])
    assert codes(program) == []  # a valid edit passes
    second_program = world()
    edit.put(second_program, "base_0", [edit.if_("if_enraged", then=[enter(3, 1)])])
    assert codes(second_program) == []


def only_ops(bodies, passes, extra=0):
    """The longest run through the new code and the OPS_PER_RUN finding of a repeat that runs
    `passes` times over `bodies` nops, with `extra` more nops after it."""
    program = build({"base_0": [enter()]})
    edit.put(program, "base_0", [edit.repeat(passes, nops(bodies)), *nops(extra)])
    got = [finding for finding in findings(program) if finding.code == "OPS_PER_RUN"]
    return Budget(program).new["base_0"].count, [
        (finding.level, node_of(finding), finding.where) for finding in got
    ]


def test_ops_per_run():
    assert only_ops(4, 255) == (1277, [("error", "n1", "base_0")])
    assert only_ops(4, 180) == (902, [("warning", "n1", "base_0")])
    assert only_ops(4, 100) == (502, [])


def test_ops_run_limit_is_the_999th():
    assert only_ops(4, 199, 2) == (999, [("warning", "n1", "base_0")])
    assert only_ops(4, 199, 3) == (1000, [("error", "n1", "base_0")])


def test_ops_one_finding_per_new_node():
    program = world()
    edit.put(program, "call_0", [edit.repeat(255, nops(4))])
    assert [finding.code for finding in findings(program)] == [
        "OPS_PER_RUN"
    ]  # not one per entry and resume point


def test_ops_unbounded():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("goto", 1)]))
    edit.set_slot(program, "base_l", 1, "spin")
    edit.put(program, "base_0", [edit.insn("goto", 1)])
    finding = findings(program, "OPS_PER_RUN")[0]
    assert finding.level == "error" and "go round" in finding.message


def test_falls_off():
    program = world()
    edit.add(program, ir.Routine("loose", [enter()]))
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("loose"))])
    assert [(node_of(finding), finding.where) for finding in findings(program, "FALLS_OFF")] == [
        ("n10", "loose")
    ]
    second_program = world()
    edit.replace(second_program, "n9", nop())  # the native end becomes a new nop
    assert [
        (node_of(finding), finding.where) for finding in findings(second_program, "FALLS_OFF")
    ] == [("n10", "call_0")]
    third_program = world()
    edit.replace(third_program, "n9", edit.if_("if_latch", then=[edit.insn("end", 1)]))
    assert [node_of(finding) for finding in findings(third_program, "FALLS_OFF")] == [
        ("n10")
    ]  # a new if lets it through
    fourth_program = world()
    edit.replace(fourth_program, "n9", edit.random([(16, [edit.insn("end", 1)]), (16, [])]))
    assert [node_of(finding) for finding in findings(fourth_program, "FALLS_OFF")] == [
        "n13"
    ]  # the empty new arm
    fifth_program = world()
    edit.remove(fifth_program, "n9")
    edit.put(fifth_program, "call_0", [nop()])  # the end is gone and the routine has new code in it
    assert [node_of(finding) for finding in findings(fifth_program, "FALLS_OFF")] == ["n8"]
    sixth_program = world()
    edit.remove(sixth_program, "n9")
    assert findings(sixth_program, "FALLS_OFF") == []  # nothing new: the decoder says it
    assert [finding.code for finding in findings(sixth_program)] == ["DECODE"]


def test_restart_loop():
    forced = world()
    edit.put(forced, "base_0", [nop(), edit.insn("end", 0)])
    assert [(finding.level, node_of(finding)) for finding in findings(forced, "RESTART_LOOP")] == [
        ("error", "n11")
    ]
    cond = world()
    edit.put(cond, "base_0", [edit.if_("if_enraged", then=[edit.insn("end", 0)])])
    assert [(finding.level, node_of(finding)) for finding in findings(cond, "RESTART_LOOP")] == [
        ("warning", "n11")
    ]
    (restart,) = Budget(edit.resolve(cond)).restarts
    assert restart.forced is False and restart.path == ("n10", "n11")
    callee = world()
    edit.put(callee, "call_0", [edit.insn("goto", 0)])  # a goto 0 restarts too, from a call
    assert [finding.level for finding in findings(callee, "RESTART_LOOP")] == ["warning"]


def test_native_restart_is_not_new_code():
    program = world()
    edit.put(program, "base_0", [nop()])  # the native end base restarts too, and it is native
    assert findings(program, "RESTART_LOOP") == []


def test_dead_code():
    program = world()
    edit.insert(program, "n9", [nop()], after=True)
    assert [
        (finding.level, node_of(finding), finding.where)
        for finding in findings(program, "DEAD_CODE")
    ] == [("warning", "n10", "call_0")]
    second_program = world()
    edit.insert(second_program, "n1", [edit.insn("end", 0), nop()], after=True)
    assert [node_of(finding) for finding in findings(second_program, "DEAD_CODE")] == [
        "n11"
    ]  # inside a block
    ok = world()
    edit.put(ok, "base_0", [edit.if_("if_latch", then=[edit.insn("end", 0)], else_=[nop()])])
    assert findings(ok, "DEAD_CODE") == []
    both = world()
    ends = [edit.insn("end", 0)]
    edit.put(both, "base_0", [edit.if_("if_latch", then=ends, else_=[edit.insn("end", 0)]), nop()])
    assert [node_of(finding) for finding in findings(both, "DEAD_CODE")] == [
        "n14"
    ]  # every way through ends
    third_program = world()
    edit.put(third_program, "base_0", [edit.random([(16, [edit.insn("end", 0)]), (16, [])]), nop()])
    assert findings(third_program, "DEAD_CODE") == []  # one branch goes on


def test_native_dead_code_is_left_alone():
    switch_node = edit.switch("switch_species", cases=[(1, [edit.insn("end", 0), nop()])])
    program = build({"base_0": [switch_node, edit.insn("end", 0)]})
    assert check.check(program) == []
    edit.put(program, "base_0", [nop()])
    assert findings(program, "DEAD_CODE") == []
    # the defensive end base after gotos, with an edit inside the block
    gotos = edit.if_("if_latch", then=[edit.insn("goto", 1)], else_=[edit.insn("goto", 1)])
    second_program = build(
        {"base_0": [gotos, edit.insn("end", 0)], "base_1": [enter(), edit.insn("end", 0)]},
        _lists_base(2),
    )
    assert check.check(second_program) == []
    edit.insert(second_program, "n1", [nop()])
    assert findings(second_program, "DEAD_CODE") == []
    third_program = build(
        {"base_0": [edit.if_("if_latch", then=[enter()], else_=[edit.insn("end", 0)]), nop()]}
    )
    edit.replace(
        third_program, "n1", edit.insn("end", 0)
    )  # the new end makes the if end: the nop is dead
    assert [node_of(finding) for finding in findings(third_program, "DEAD_CODE")] == ["n4"]


def test_end_kind_context():
    def bad(kind, routine="base_0"):
        program = world()
        edit.put(program, routine, [edit.insn("end", kind)])
        return [node_of(finding) for finding in findings(program, "END_KIND_CONTEXT")]

    assert bad(0xFC) == ["n10"]  # notice outside int 0x20
    assert bad(2) == ["n10"]  # return2 outside a call_deep
    assert bad(7) == ["n10"]  # a kind the game ignores
    assert bad(1, "call_0") == [] and bad(0, "call_0") == []
    program = world()
    edit.add(program, ir.Routine("spin", [enter(), edit.insn("end", 2)]))
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("spin"))])
    assert [finding.where for finding in findings(program, "END_KIND_CONTEXT")] == [
        "spin"
    ]  # a call routine


def test_enter_fields():
    def bad(*args):
        program = world()
        edit.put(program, "base_0", [edit.insn("enter", *args)])
        return {finding.code for finding in findings(program)} - {"DEAD_CODE", "DECODE"}

    assert bad(3, 0, 1) == {"GATE_NONZERO"}
    assert bad(8, 0, 0) == {"PAIR_RANGE"}
    assert bad(255, 0, 7) == {"GATE_NONZERO", "PAIR_RANGE"}
    assert bad(7, 255, 0) == set()
    assert bad(addresses.OWN_MOVE_MAIN, 3, 0) == set()  # em_vhook's own move


def test_weight_zero():
    program = world()
    edit.put(program, "base_0", [edit.random([(0, [enter(0, 1)]), (32, [])])])
    assert [(finding.level, node_of(finding)) for finding in findings(program, "WEIGHT_ZERO")] == [
        ("warning", "n11")
    ]
    run = Budget(edit.resolve(program)).new["base_0"]
    assert "n12" not in run.path  # the branch that never runs is not on the worst path


def test_correlated_draw():
    program = world()
    edit.insert(program, "n2", [edit.random([(16, [enter(2, 0)]), (16, [])])], after=True)
    assert [(finding.level, finding.where) for finding in findings(program, "CORRELATED_DRAW")] == [
        ("warning", "base_0")
    ]
    second_program = world()
    edit.put(second_program, "base_0", [edit.random([(16, [enter(2, 0)]), (16, [])])])
    assert (
        findings(second_program, "CORRELATED_DRAW") == []
    )  # the native draw after it is not the edit's
    third_program = world()
    edit.put(third_program, "call_0", [edit.random([(16, [enter(2, 0)]), (16, [])])])
    assert [finding.where for finding in findings(third_program, "CORRELATED_DRAW")] == [
        "call_0"
    ]  # after the hub's pick


def test_correlated_draw_edited_random():
    def two():
        pick = edit.random([(16, []), (16, [])])
        return build({"base_0": [edit.random([(16, []), (16, [])]), pick, enter()]})

    program = two()
    edit.insert(program, "n4", [nop()])  # into an arm of the second pick: its odds are as they were
    assert findings(program, "CORRELATED_DRAW") == []
    second_program = two()
    second_program.item("base_0").body[1].arms[0].pc = None  # a branch of it edited in place
    assert [node_of(finding) for finding in findings(second_program, "CORRELATED_DRAW")] == ["n3"]
    third_program = two()
    third_program.item("base_0").body[0].arms[
        0
    ].pc = None  # and of the first, which has no draw before it
    assert findings(third_program, "CORRELATED_DRAW") == []


def test_correlated_draw_in_a_repeat():
    program = world()
    edit.put(program, "base_0", [edit.repeat(2, [edit.random([(16, []), (16, [])])])])
    assert [node_of(finding) for finding in findings(program, "CORRELATED_DRAW")] == [
        "n11"
    ]  # the second pass


def pick(weights, inside=None, branch_index=0):
    """A pick of `weights`, branch `branch_index` opening with `inside`."""
    return edit.random(
        [
            (weight, [inside] if index == branch_index and inside else [])
            for index, weight in enumerate(weights)
        ]
    )


def nested_pick(outer, inner, branch_index=0):
    """A pick of weights `outer` whose branch `branch_index` opens with a pick of weights
    `inner`."""
    program = world()
    edit.put(program, "call_0", [pick(outer, pick(inner), branch_index)])
    return program


def test_a_random_that_opens_a_branch_reads_its_parents_draw():
    program = nested_pick([16, 16], [16, 16])
    assert (
        len(findings(program, "CORRELATED_DRAW")) == 1
    )  # the pick, after the hub's; not its inner
    second_program = world()
    edit.put(second_program, "call_0", [pick([16, 16], pick([16, 16]))])
    second_program.item("call_0").body[0].arms[0].body.insert(0, nop())
    assert (
        len(findings(second_program, "CORRELATED_DRAW")) == 2
    )  # a nop in, it is a draw of its own
    third_program = world()
    edit.put(third_program, "call_0", [pick([16, 16], pick([16, 16])), pick([16, 16])])
    assert len(findings(third_program, "CORRELATED_DRAW")) == 2  # a draw after a draw still is


STEP = edit.insn("rng_step2")
EMPTY: list[ir.Node] = []
MAYBE = [edit.if_("if_enraged", then=[enter(2, 0)])]
PLAYS = [enter(2, 0)]
BRANCH = "this branch plays no move: base[0] restarts, and the same draw takes it again"
RANDOM = "every branch of this random can play nothing: base[0] restarts with no yield"


@pytest.mark.parametrize(
    ("before", "branches", "after", "want"),
    [
        ([], [PLAYS, PLAYS], [], []),
        ([], [PLAYS, EMPTY], [], [(BRANCH, 1)]),
        ([], [PLAYS, MAYBE], [], []),
        ([], [PLAYS, EMPTY], [STEP], []),
        ([STEP], [PLAYS, EMPTY], [], []),
        ([], [PLAYS, [STEP]], [], []),
        ([], [EMPTY, [STEP]], [], [(RANDOM, None), (BRANCH, 0)]),
        ([], [MAYBE, EMPTY], [STEP], [(RANDOM, None)]),
        ([], [EMPTY, EMPTY], PLAYS, []),
        ([], [EMPTY, EMPTY], [edit.insn("end", 2)], []),
    ],
    ids=[
        "plays",
        "one_empty",
        "one_may",
        "step_behind",
        "step_before",
        "step_in_the_branch",
        "none_plays",
        "none_surely_plays",
        "plays_behind",
        "ends_otherwise",
    ],
)
def test_stalls(before, branches, after, want):
    program = build({"base_0": [edit.insn("end", 0)]})
    pick = edit.random([(16, body) for body in branches])
    edit.insert(program, "n0", edit.clone([*before, pick, *after]))
    (block,) = (
        node for node in program.nodes() if isinstance(node, ir.Block) and len(node.arms) > 1
    )
    assert said(program, "RESTART_LOOP") == [
        ("warning", "base_0", text, ("node", block.id if at is None else block.arms[at].id))
        for text, at in want
    ]


def test_a_weight_of_zero_is_no_way_out():
    program = build({"base_0": [edit.insn("end", 0)]})
    edit.insert(program, "n0", [edit.random([(32, edit.clone(MAYBE)), (0, edit.clone(PLAYS))])])
    assert [text for _, _, text, _ in said(program, "RESTART_LOOP")] == [RANDOM]


def test_a_native_random_is_not_held_to_it():
    program = build({"base_0": [edit.random([(16, EMPTY), (16, EMPTY)]), edit.insn("end", 0)]})
    edit.insert(program, "n0", edit.clone([edit.random([(16, PLAYS), (16, MAYBE)])]))
    assert Budget(edit.resolve(program)).stalls == []


@pytest.mark.parametrize(
    ("outer", "inner", "branch_index", "unreachable"),
    [
        ([16, 16], [16, 16], 0, 1),  # the second branch starts past the outer's band
        ([5, 27], [3, 29], 0, 0),  # laid out over the band 0..5
        ([4, 4, 24], [5, 27], 1, 0),  # and over 4..8
        ([4, 4, 24], [1, 31], 1, 1),  # not: the first branch is below 4
        ([8, 24], [32, 0], 0, 0),  # a branch with no weight is WEIGHT_ZERO's
    ],
)
def test_arm_unreachable(outer, inner, branch_index, unreachable):
    program = nested_pick(outer, inner, branch_index)
    assert [finding.level for finding in findings(program, "ARM_UNREACHABLE")] == [
        "warning"
    ] * unreachable


def test_a_draw_after_a_restart_is_not_one_after_a_draw():
    program = world()
    edit.put(program, "base_0", [edit.random([(16, []), (16, [])])])
    assert findings(program, "CORRELATED_DRAW") == []  # native pick, `end base`, the new pick again


def test_unresolved_labels_skip_run_checks():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("end", 1)]))
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("spin"))])
    assert [finding.code for finding in check.check(program)] == ["UNRESOLVED"]


# ---- the game


def test_game_rows_stay_in_budget(rows):
    worst = (0, 0, "")
    for _, programs in rows.values():
        for row, program in programs.items():
            program_budget = Budget(program)
            top = program_budget.worst
            assert top is not None and not any(
                run_info.unbounded for run_info in program_budget.runs.values()
            ), row
            assert program_budget.new == {} and check.check(program) == [], row
            worst = max(worst, (top.count, row, top.entry))
    assert worst == (162, 45, "h1_int_0x10_0")  # an interrupt, then the base run it cuts in on
    assert worst[0] < budget.LIMIT


def test_game_em75(rows):
    program = rows[75][1][75]
    program_budget = Budget(program)
    got = {
        index: (run_info.count, run_info.own)
        for index, run_info in program_budget.runs.items()
        if not index.startswith("after")
    }
    # the longest runs per routine; routes may be armed or not, which the first counts of the
    # planner (base_1 20) did not
    assert got["base_0"] == (85, 85) and got["base_2"] == (26, 26) and got["base_3"] == (19, 19)
    assert got["int_0x20_0"] == (12, 12) and got["int_0x08_0"] == (5, 5)
    assert got["int_0x02_0"] == (90, 5)  # and then the longest base run it can cut in on
    assert (
        program_budget.direct["base_0"].count == 44 and program_budget.direct["base_1"].count == 23
    )
    assert program_budget.direct["base_2"].count == 26
    run = program_budget.runs["base_0"]
    assert (run.ends, run.path[0]) == ("enter", program.item("base_0").body[0].id)
    assert (
        run.count - program_budget.direct["base_0"].count == 41
    )  # a restart pass that yields nothing


def test_game_edits_on_em75(rows):
    scripts = rows[75][0]
    program = lift.lift(scripts, 75)
    edit.put(program, "base_0", [edit.if_("if_enraged", then=[enter(3, 1)])])
    assert check.check(edit.resolve(program)) == []
    program_budget = Budget(edit.resolve(program))
    assert (
        program_budget.new["base_0"].count == program_budget.runs["base_0"].count == 87
    )  # the guard, once a pass
    lifted = lift.lift(scripts, 75)
    edit.put(lifted, "base_0", [edit.repeat(255, nops(4))])
    (finding,) = check.check(edit.resolve(lifted))
    assert (finding.level, finding.code, finding.where) == ("error", "OPS_PER_RUN", "base_0")
    assert "a run from" in finding.message and "stops a run at 999" in finding.message
    third_program = lift.lift(scripts, 75)
    edit.put(third_program, "base_0", [edit.insn("end", 0)])
    assert {finding.code for finding in check.check(edit.resolve(third_program))} >= {
        "RESTART_LOOP",
        "DEAD_CODE",
    }


def said(program, code):
    return [
        (finding.level, finding.where, finding.message, finding.target)
        for finding in findings(program, code)
    ]


def test_enter_finding_text():
    program = world()
    edit.put(program, "base_0", [edit.insn("enter", 3, 0, 1)])
    assert said(program, "GATE_NONZERO") == [
        (
            "error",
            "base_0",
            "enter: gate 1 lands in the freeze gate; natively it is 0",
            ("node", "n10"),
        )
    ]
    program = world()
    edit.put(program, "base_0", [edit.insn("enter", 8, 0, 0)])
    assert said(program, "PAIR_RANGE") == [
        ("error", "base_0", "enter: main 8 is outside 0..7", ("node", "n10"))
    ]


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        (0xFC, "end notice belongs to int_0x20; base_0 runs as base"),
        (2, "end return2 belongs to deep; base_0 runs as base"),
        (7, "end 7: the game acts on no such kind"),
    ],
)
def test_end_finding_text(kind, message):
    program = world()
    edit.put(program, "base_0", [edit.insn("end", kind)])
    assert said(program, "END_KIND_CONTEXT") == [("error", "base_0", message, ("node", "n10"))]


def test_restart_finding_text():
    forced = world()
    edit.put(forced, "base_0", [nop(), edit.insn("end", 0)])
    assert said(forced, "RESTART_LOOP") == [
        (
            "error",
            "",
            "base[0] restarts with no yield: nothing on the path decides, so it spins to the run "
            "limit every time",
            ("node", "n11"),
        )
    ]
    cond = world()
    edit.put(cond, "base_0", [edit.if_("if_enraged", then=[edit.insn("end", 0)])])
    assert said(cond, "RESTART_LOOP") == [
        (
            "warning",
            "",
            "base[0] restarts with no yield when the conditions on the path hold",
            ("node", "n11"),
        )
    ]


def test_correlated_finding_text():
    program = world()
    edit.insert(program, "n2", [edit.random([(16, [enter(2, 0)]), (16, [])])], after=True)
    assert said(program, "CORRELATED_DRAW") == [
        (
            "warning",
            "base_0",
            "this random follows another draw in the run; the draw is a counter that a step "
            "adds 1 to, so its branch follows the earlier draw's, steps or not",
            ("node", "n10"),
        )
    ]


@pytest.mark.parametrize(("passes", "want"), [(0, 5), (1, 5), (2, 8), (3, 11), (255, 767)])
def test_repeat_passes(passes, want):
    # opener, (two nops and the loop end) per pass, and the enter; a count under 1 is one pass
    assert count({"base_0": [edit.repeat(passes, nops(2)), enter()]}) == want


def test_repeat_falls_through():
    body = [edit.repeat(2, nops(1)), nop(), enter()]
    assert count({"base_0": body}) == 1 + 2 * 2 + 1 + 1


def test_weight_zero_never_runs():
    never = count({"base_0": [edit.random([(0, nops(9)), (16, nops(1))]), enter()]})
    only = count({"base_0": [edit.random([(16, nops(1))]), enter()]})
    assert never == only < count({"base_0": [edit.random([(1, nops(9)), (16, nops(1))]), enter()]})


@pytest.mark.parametrize(
    ("outer", "inner", "message"),
    [
        ([16, 16], [16, 16], "random: only draws 0 to 15 reach it, none this branch"),
        ([4, 4, 24], [1, 31], "random: only draws 4 to 7 reach it, none this branch"),
    ],
)
def test_arm_unreachable_text(outer, inner, message):
    program = nested_pick(outer, inner, len(outer) - 2 if len(outer) == 3 else 0)
    assert said(program, "ARM_UNREACHABLE") == [("warning", "call_0", message, ("node", "n14"))]


def test_ops_texts():
    program = world()
    edit.add(program, ir.Routine("spin", [edit.insn("goto", 1)]))
    edit.set_slot(program, "base_l", 1, "spin")
    edit.put(program, "base_0", [edit.insn("goto", 1)])
    assert said(program, "OPS_PER_RUN") == [
        (
            "error",
            "spin",
            "a run from base_0 can go round without yielding; the game stops a run at 999",
            ("node", "n10"),
        )
    ]
    assert only_ops(4, 255)[1] == [("error", "n1", "base_0")]


def test_unresolved_and_bare_list_texts():
    program = world()
    edit.put(program, "base_0", [edit.insn("call", ir.Sym("nowhere"))])
    assert [
        (item.level, item.where, item.message, item.target) for item in check.check(program)
    ] == [
        (
            "error",
            "base_0",
            "call: routine is the label 'nowhere'; resolve it first",
            ("node", "n10"),
        )
    ]
    bare = world()
    bare.item("h0").fields[1] = None
    edit.put(bare, "base_0", [edit.insn("call", 0)])
    assert said(bare, "INDEX_PAST_LIST") == [
        ("error", "base_0", "call call[0] under h0: no call list", ("node", "n10"))
    ]
