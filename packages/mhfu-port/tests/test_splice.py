# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

import pytest
from mhfu import addresses
from mhfu_ai_script import (
    brainfile,
    budget,
    build,
    draw,
    edit,
    ir,
    machine,
    opcodes,
    refs,
    source,
    walk,
)
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.editset import Anchor
from mhfu_ai_script.testing import numbered
from mhfu_port import hosts, manifest
from mhfu_port.brain import cells, defaults, p3, p3ops, splice
from mhfu_port.cli import main
from mhfu_port.data import Data
from mhfu_port.testing import entered_pairs

PAIRS = {"2,3": (1, 2), "2,4": (1, 3), "7,5": (1, 4)}
TWO = {key: PAIRS[key] for key in ("2,3", "2,4")}
ONE = {"2,3": (1, 2)}
END = "ff"
AGAIN = ["rng_step2"] * splice.AGAIN


def opcode_hex(name: str, *args: int) -> str:
    """A plain MHP3rd instruction as hex."""
    return " ".join(f"{byte:02x}" for byte in (p3ops.BY_NAME[name].code, *args))


def enter(main_: int, sub: int) -> str:
    return opcode_hex("enter", main_, sub)


def case(value: int, body: str) -> tuple[int, int | None, str]:
    return 1, value, body


def other(body: str) -> tuple[int, int | None, str]:
    return 2, None, body


def blk(
    name: str, *args: int, head: str = "", arms: Iterable[tuple[int, int | None, str]] = ()
) -> str:
    """A block as hex: its opener and head, then each arm, then the closer."""
    code = f"{p3ops.BY_NAME[name].code:02x}"
    parts = [f"{code} 00", *(f"{arg:02x}" for arg in args), head]
    for sub, value, body in arms:
        parts += [f"{code} {sub:02x}" + ("" if value is None else f" {value:02x}"), body]
    return " ".join([*parts, f"{code} ff"])


def donor(**routines: str) -> p3.Brain:
    """A donor whose routines are `<list>_<index>=hex`, each given an end."""
    found: dict[str, p3.Routine] = {}
    slots: dict[str, list[str | None]] = {}
    for name, text in routines.items():
        kind, _, index = name.partition("_")
        entries = slots.setdefault(kind, [])
        entries += [None] * (int(index) + 1 - len(entries))
        entries[int(index)] = name
        found[name] = p3.decode(bytes.fromhex(f"{text} {END}"), 0x1000 + 0x100 * len(found), name)
    lists = [
        p3.List(index, 0, slots[name]) if name in slots else None
        for index, name in enumerate(p3ops.LISTS)
    ]
    return p3.Brain(23, 0, "em", 0, lists, found)


def spec(**spec_kwargs: object) -> manifest.Brain:
    return manifest.Brain(
        **{"donor": 23, "splice": "base_3", "entry": "base_0", "pairs": PAIRS} | spec_kwargs
    )


def lines(nodes: Sequence[ir.Node]) -> list[str]:
    return [line.text for line in source.render_nodes(nodes)]


def translate(
    brain_spec: manifest.Brain | None = None,
    survey: dict[int, script_vars.Var] | None = None,
    slots: dict[str, int] | None = None,
    picks: dict[str, manifest.Move] | None = None,
    combos: dict[tuple[str, str], int] | None = None,
    stands: dict[str, int] | None = None,
    **routines: str,
) -> tuple[list[str], splice.Translator]:
    translator = splice.Translator(
        donor(**routines), brain_spec or spec(), survey, slots, picks, combos, stands
    )
    return lines(translator.paste("base_0", "base_3")), translator


def found(translator: splice.Translator) -> list[tuple[str, str]]:
    return [(finding.level, finding.code) for finding in translator.findings]


def host(prologue: bool = True) -> ir.Program:
    """The shape of em75's: base_3 is a plain instruction, a test that calls, and an end."""
    test = edit.if_("if_enraged", then=[edit.insn("call", 1)], else_=[edit.insn("call", 2)])
    body = [edit.insn("target_remembered")] if prologue else []
    body += [test, edit.insn("end", 0)]
    items: list[ir.Item] = [
        ir.Header("h0", ["base_l", "call_l"], (0,)),
        ir.Table("base_l", ["base_0", None, None, "base_3"]),
        ir.Table("call_l", ["call_0", "call_0", "call_0"]),
        ir.Routine("base_0", [edit.insn("enter", 0, 1, 0), edit.insn("end", 0)]),
        ir.Routine("base_3", body),
        ir.Routine("call_0", [edit.insn("end", 1)]),
    ]
    return numbered(ir.Program(75, 0, items, 0, "ab" * 20))


# ---- weights


def test_random_scales_and_drops_zero_arms():
    arms = [case(1, enter(2, 3)), case(0, enter(2, 4)), case(99, enter(2, 4))]
    got, translator = translate(base_0=blk("random", arms=arms))
    assert got == ["random", "branch 1", "  enter 1 2 0", "branch 31", "  enter 1 3 0"]
    assert found(translator) == [("info", "P3_WEIGHT")]


def test_random_pads_when_weights_fall_short():
    got, _ = translate(base_0=blk("random", arms=[case(50, enter(2, 3))]))
    assert got == ["random", "branch 16", "  enter 1 2 0", "branch 16"]


def taken(nodes: Sequence[ir.Node], roll: int) -> int | None:
    """The k of the `enter 1 k` that the draw `roll` reaches, through randoms that all read it."""
    for node in nodes:
        if isinstance(node, ir.Insn) and node.opcode.name == "enter":
            return int(node.args["sub"])
        if isinstance(node, ir.Block) and node.opcode.name == "random":
            total = 0
            for arm in node.arms:
                total += arm.args["weight"]
                if roll < total:
                    return taken(arm.body, roll)
    return None


def one_layout(weights: Sequence[int]) -> list[int | None]:
    """The arm each draw takes in a single random over the arms' shares."""
    out: list[int | None] = []
    for index, share in enumerate(draw.shares(weights, 100)[0]):
        out += [index] * share
    return out + [None] * (draw.DRAW - len(out))


def wide(weights: Sequence[int], **spec_kwargs: object) -> tuple[list[ir.Node], splice.Translator]:
    arms = [case(weight, enter(2, index)) for index, weight in enumerate(weights)]
    brain_spec = spec(
        pairs={f"2,{index}": (1, index) for index in range(len(weights))}, **spec_kwargs
    )
    translator = splice.Translator(donor(base_0=blk("random", arms=arms)), brain_spec)
    return translator.paste("base_0", "base_3"), translator


def test_random_too_wide():
    arms = [case(1, enter(2, 3)) for _ in range(draw.ARMS * splice.GROUP + 1)]
    got, translator = translate(base_0=blk("random", arms=arms))
    assert got == [] and found(translator) == [("error", "P3_WIDE")]


def test_random_with_thirteen_arms_and_no_padding_fits():
    nodes, translator = wide([8, 8, 8, 8, 8, 8, 8, 8, 7, 7, 7, 7, 8])
    assert [node.opcode.name for node in nodes] == ["random"] and len(nodes[0].arms) == draw.ARMS
    assert not translator.findings


def test_random_with_thirteen_arms_and_padding_is_split():
    nodes, translator = wide([6] * 13)
    assert found(translator) == [("info", "P3_SPLIT")]
    (outer,) = nodes
    assert [arm.body[0].opcode.name for arm in outer.arms[:2]] == ["random", "random"]
    assert [sum(arm.args["weight"] for arm in outer.arms)] == [draw.DRAW]
    assert [len(arm.body[0].arms) for arm in outer.arms[:2]] == [7, 6]


@pytest.mark.parametrize(
    "weights",
    [
        [10, 10, 10, 10, 10, 10, 10, 10, 5, 5, 5, 5, 3, 2],
        [7, 3, 12, 5, 9, 4, 6, 10, 2, 8, 1, 5, 6, 3, 4, 5],  # adds up to 90
        [13, 2, 9, 6, 4, 8, 5, 11, 3, 7, 1, 6, 5, 4, 10, 6],
        [1] * 3 + [29] * 3 + [1] * 8 + [3],
    ],
)
def test_a_wide_random_takes_the_arm_of_one_layout(weights):
    nodes, translator = wide(weights)
    assert ("info", "P3_SPLIT") in found(translator)
    got = [taken(nodes, roll) for roll in range(draw.DRAW)]
    assert got == one_layout(weights)
    assert {taken_arm for taken_arm in got if taken_arm is not None} == set(range(len(weights)))
    for outer in nodes[0].arms:
        for inner in outer.body:
            assert sum(arm.args["weight"] for arm in inner.arms) == draw.DRAW
            assert len(inner.arms) <= draw.ARMS


def test_a_wide_random_keeps_the_arms_in_order():
    nodes, _ = wide([4] * 16 + [9] * 4)
    order = [
        arm.body[0].args["sub"]
        for outer in nodes[0].arms
        if outer.body
        for arm in outer.body[0].arms
        if arm.body
    ]
    assert order == list(range(20))


def test_a_wide_random_that_falls_short_keeps_its_pad():
    nodes, _ = wide([4] * 14)
    reached = [taken(nodes, roll) for roll in range(draw.DRAW)]
    assert reached.count(None) == nodes[0].arms[-1].args["weight"] == 14
    assert nodes[0].arms[-1].body == []


def test_a_wide_random_names_what_it_raises():
    nodes, translator = wide([1] * 3 + [29] * 3 + [1] * 8 + [3])
    assert ("info", "P3_WEIGHT") in found(translator) and ("info", "P3_SPLIT") in found(translator)
    assert all(
        "random weight 1 is raised" in finding.message
        for finding in translator.findings
        if finding.code == "P3_WEIGHT"
    )


def test_a_wide_random_of_nothing_is_dropped():
    nothing = opcode_hex("set_target", 0, 0, 0)
    got, translator = translate(base_0=blk("random", arms=[case(7, nothing) for _ in range(14)]))
    assert got == [] and ("info", "P3_SPLIT") not in found(translator)
    assert found(translator).count(("info", "P3_DROPPED")) == 15


def test_a_group_with_nothing_to_do_stays_a_wait():
    nothing = opcode_hex("set_target", 0, 0, 0)
    arms = [case(5, nothing) for _ in range(7)] + [case(5, enter(2, index)) for index in range(7)]
    brain_spec = spec(pairs={f"2,{index}": (1, index) for index in range(7)})
    translator = splice.Translator(donor(base_0=blk("random", arms=arms)), brain_spec)
    (outer,) = translator.paste("base_0", "base_3")
    assert [bool(arm.body) for arm in outer.arms[:2]] == [False, True]


# ---- buckets, modes, facing


def test_range_cases_become_buckets():
    arms = [case(0, enter(2, 3)), case(2, enter(2, 4)), other(enter(7, 5))]
    got, translator = translate(base_0=blk("switch_range", arms=arms))
    buckets = ["enter 1 2 0", "enter 1 4 0", "enter 1 3 0", "enter 1 4 0"]
    assert got == ["switch_range", *(x for bucket in buckets for x in ("bucket", f"  {bucket}"))]
    assert found(translator) == [("info", "P3_DROPPED")]


def test_range_without_default_ends_empty():
    got, _ = translate(base_0=blk("switch_range", arms=[case(0, enter(2, 3))]))
    assert got == ["switch_range", "bucket", "  enter 1 2 0", "bucket"]


def test_range_too_wide():
    got, translator = translate(
        base_0=blk("switch_range", arms=[case(splice.BUCKETS - 1, enter(2, 3))])
    )
    assert got == [] and found(translator) == [("error", "P3_WIDE")]


def test_mode_one_is_if_mode2():
    arms = [case(1, enter(2, 3)), other(enter(2, 4))]
    got, translator = translate(base_0=blk("switch_mode", arms=arms))
    assert got == ["if_mode2", "  enter 1 2 0", "else", "  enter 1 3 0"] and not translator.findings
    assert translate(base_0=blk("switch_mode", arms=arms[:1]))[0] == ["if_mode2", "  enter 1 2 0"]


def test_mode_without_host_mode():
    arms = [case(2, enter(2, 3)), other(enter(2, 4))]
    got, translator = translate(base_0=blk("switch_mode", arms=arms))
    assert got == ["enter 1 3 0"] and found(translator) == [("error", "P3_UNSUPPORTED")]


def test_rage_is_enraged():
    arms = [other(enter(2, 4))]
    got, _ = translate(base_0=blk("if_enraged", head=enter(2, 3), arms=arms))
    assert got == ["if_enraged", "  enter 1 2 0", "else", "  enter 1 3 0"]


@pytest.mark.parametrize(
    ("ang", "name", "deg"),
    [
        (64, "if_pursuit_off_facing", 90),
        (67, "if_pursuit_off_facing", 94),
        (90, "if_pursuit_off_facing", 127),
        (91, "if_off_facing", 128),
        (200, "if_off_facing", 255),
    ],
)
def test_facing_swaps_arms_and_scales(ang, name, deg):
    arms = [other(enter(2, 4))]
    got, translator = translate(base_0=blk("if_facing", ang, head=enter(2, 3), arms=arms))
    assert got == [f"{name} {deg}", "  enter 1 3 0", "else", "  enter 1 2 0"]
    assert found(translator) == ([("warning", "P3_APPROX")] if name == "if_off_facing" else [])


# ---- distance, side, HP, the global word


def test_dist_cases_keep_their_hundreds_and_the_default():
    arms = [case(5, enter(2, 3)), case(10, ""), other(enter(2, 4))]
    got, translator = translate(base_0=blk("switch_dist", arms=arms))
    assert got == ["switch_dist", "case 5", "  enter 1 2 0", "case 10", "default", "  enter 1 3 0"]
    assert not translator.findings


def test_dist_without_a_default_adds_none():
    got, _ = translate(base_0=blk("switch_dist", arms=[case(5, enter(2, 3))]))
    assert got == ["switch_dist", "case 5", "  enter 1 2 0"]


def test_a_case_nothing_reaches_goes_before_it_is_translated():
    arms = [case(10, enter(2, 3)), case(10, opcode_hex("call", 1)), case(4, enter(2, 4))]
    got, translator = translate(base_0=blk("switch_dist", arms=arms), call_1=enter(2, 4))
    assert got == ["switch_dist", "case 10", "  enter 1 2 0"]
    assert found(translator) == [("info", "P3_DROPPED")] * 2 and not translator.routines


def test_dist_with_nothing_to_do():
    arms = [case(5, ""), other("")]
    got, translator = translate(base_0=blk("switch_dist", arms=arms))
    assert got == [] and found(translator) == [("info", "P3_DROPPED")]


def test_hp_cases_are_one_percent_up():
    arms = [case(25, enter(2, 3)), case(70, enter(2, 4)), other(enter(7, 5))]
    got, translator = translate(base_0=blk("switch_hp", arms=arms))
    assert got == [
        "switch_hp",
        "case 26",
        "  enter 1 2 0",
        "case 71",
        "  enter 1 3 0",
        "default",
        "  enter 1 4 0",
    ]
    assert not translator.findings


GONE = manifest.Leaving("walk_0", 25, [(2, 4), (7, 5)])


def walks(walk: str, **kwargs: object) -> tuple[list[str], splice.Translator]:
    """What the donor's `walk` comes to on the way out of an area."""
    translator = splice.Translator(
        donor(base_0=enter(2, 3), walk_0=walk), spec(leaving=GONE), **kwargs
    )
    translator.paste("base_0", "base_3")
    return lines(translator.walk_out() or []), translator


def test_the_way_out_is_the_donors_with_its_low_hp():
    low = blk("if_hp_low", head=enter(2, 4), arms=[other(enter(7, 5))])
    got, translator = walks(f"{opcode_hex('set_flag_eb8')} {low}")
    assert got == [
        "switch_hp",
        "case 26",
        "  enter 1 3 0",
        "default",
        "  enter 1 4 0",
        "end route",
    ]
    assert found(translator) == []
    assert translator.entered == {(2, 3), (2, 4), (7, 5)}, "what it enters is played too"


def test_low_hp_and_the_mark_of_leaving_mean_nothing_in_a_fight():
    low = blk("if_hp_low", head=enter(2, 3))
    _, translator = translate(base_0=f"{opcode_hex('set_flag_eb8')} {low}")
    assert ("error", "P3_UNSUPPORTED") in found(translator)
    assert splice.Translator(donor(), spec()).walk_out() is None


TO_A_STOP = [
    (0, 42, "on"),
    (43, 99, "left"),
    (100, 156, "left"),
    (157, 213, "right"),
    (214, 255, "on"),
]


def test_a_picker_on_the_way_out_asks_how_far_off_the_stop_is():
    """No arc test, which takes a hunter: a combo without a first picks the side. 1/256 of a turn
    past the 127 degrees the test takes are dropped."""
    picks = {"turn": manifest.Move(pick=TO_A_STOP)}
    slots = {"on": 0, "left": 1, "right": 2}
    kwargs = {"picks": picks, "slots": slots, "combos": {("", "left_or_right"): 5}}
    plays = spec(leaving=GONE, pairs={"2,3": (1, 2), "2,4": "turn"})
    translator = splice.Translator(donor(base_0=enter(2, 3), walk_0=enter(2, 4)), plays, **kwargs)
    assert lines(translator.walk_out() or []) == [
        "if_pursuit_off_facing 60",
        "  enter 17 5 0",
        "else",
        "  enter 16 0 0",
        "end route",
    ]
    assert found(translator) == []
    kwargs["combos"] = {}
    translator = splice.Translator(donor(base_0=enter(2, 3), walk_0=enter(2, 4)), plays, **kwargs)
    translator.walk_out()
    assert ("error", "P3_OWN_MISSING") in found(translator)


def test_hp_cases_stop_at_a_byte():
    arms = [case(254, enter(2, 3)), case(255, enter(2, 4))]
    got, translator = translate(base_0=blk("switch_hp", arms=arms))
    assert got == ["switch_hp", "case 255", "  enter 1 2 0"] and found(translator) == [
        ("info", "P3_DROPPED")
    ]


def test_side_is_an_arc_with_the_arms_as_they_are():
    got, translator = translate(
        base_0=blk("if_target_side", head=enter(2, 3), arms=[other(enter(2, 4))])
    )
    assert got == ["if_target_in_arc 0 127", "  enter 1 2 0", "else", "  enter 1 3 0"]
    assert not translator.findings


def test_an_arc_is_the_hosts():
    got, translator = translate(
        base_0=blk("if_target_in_arc", 32, 96, head=enter(2, 3), arms=[other(enter(2, 4))])
    )
    assert got == ["if_target_in_arc 32 96", "  enter 1 2 0", "else", "  enter 1 3 0"]
    assert not translator.findings


def test_a_nop_is_nothing():
    assert translate(base_0=f"{opcode_hex('nop')} {enter(2, 3)}")[0] == ["enter 1 2 0"]


def test_global_540_is_case_2():
    got, translator = translate(base_0=blk("switch_global_540", arms=[case(2, enter(2, 3))]))
    assert got == ["enter 1 2 0"] and found(translator) == [("info", "P3_FOLDED")]


def test_global_540_names_the_arms_it_drops():
    arms = [case(1, enter(2, 4)), case(2, enter(2, 3)), other(enter(7, 5))]
    got, translator = translate(base_0=blk("switch_global_540", arms=arms))
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]
    assert (
        "case 1 (1 instructions" in translator.findings[0].message
        and "default" in translator.findings[0].message
    )


def test_global_540_without_case_2_takes_the_default():
    arms = [case(1, enter(2, 4)), other(enter(2, 3))]
    got, translator = translate(base_0=blk("switch_global_540", arms=arms))
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]


# ---- the species query

CHARGED = [case(1, enter(2, 3)), other(enter(2, 4))]


def test_the_queries_are_the_charge_helpers():
    assert splice.QUERIES == (addresses.CHARGE_QUERY_CHARGED, addresses.CHARGE_QUERY_COOLDOWN)
    assert splice.QUERIES == (0, 6)


@pytest.mark.parametrize("arg", splice.QUERIES)
def test_an_answered_query_stays_a_switch(arg):
    got, translator = translate(spec(charge=True), base_0=blk("switch_query", arg, arms=CHARGED))
    want = [f"switch_query {arg}", "case 1", "  enter 1 2 0", "default", "  enter 1 3 0"]
    assert got == want and not translator.findings


def test_query_cases_ascend_and_repeats_go():
    arms = [case(3, enter(2, 3)), case(1, enter(2, 4)), case(3, enter(7, 5)), other("")]
    got, translator = translate(spec(charge=True), base_0=blk("switch_query", 0, arms=arms))
    assert got == ["switch_query 0", "case 1", "  enter 1 3 0", "case 3", "  enter 1 2 0"]
    assert found(translator) == [("info", "P3_DROPPED")]


def test_an_empty_case_still_shields_the_default():
    arms = [case(1, ""), other(enter(2, 3))]
    got, _ = translate(spec(charge=True), base_0=blk("switch_query", 0, arms=arms))
    assert got == ["switch_query 0", "case 1", "default", "  enter 1 2 0"]


def test_a_query_with_nothing_to_do():
    got, translator = translate(
        spec(charge=True), base_0=blk("switch_query", 0, arms=[case(1, "")])
    )
    assert got == [] and found(translator) == [("info", "P3_DROPPED")]


@pytest.mark.parametrize(
    ("arg", "charge"), [(2, True), (3, True), (7, True), (0, False), (6, False)]
)
def test_any_other_query_is_answer_0(arg, charge):
    arms = [case(0, enter(2, 3)), case(1, enter(2, 4)), other(enter(7, 5))]
    got, translator = translate(spec(charge=charge), base_0=blk("switch_query", arg, arms=arms))
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]
    text = translator.findings[0].message
    assert f"switch_query {arg} taken as answer 0" in text
    assert "case 1 (1 instructions, first enter 2 4), default (1 instructions" in text
    assert "case 0" not in text


def test_answer_0_without_a_case_0_is_the_default():
    got, translator = translate(
        base_0=blk("switch_query", 2, arms=[case(1, enter(2, 4)), other(enter(2, 3))])
    )
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]
    got, translator = translate(base_0=blk("switch_query", 2, arms=[case(1, enter(2, 4))]))
    assert got == [] and found(translator) == [("warning", "P3_FOLDED")]


def test_a_fold_that_drops_no_code_is_quiet():
    arms = [case(0, enter(2, 3)), case(1, ""), other("")]
    got, translator = translate(base_0=blk("switch_query", 2, arms=arms))
    assert got == ["enter 1 2 0"] and not translator.findings


def test_a_folded_arm_makes_no_routine():
    arms = [case(0, enter(2, 3)), case(1, opcode_hex("call", 1))]
    _, translator = translate(base_0=blk("switch_query", 2, arms=arms), call_1=enter(2, 4))
    assert not translator.routines


def test_the_splice_builds_a_query():
    brain_spec = spec(charge=True, pairs=TWO)
    host_program = host()
    splice_result = splice.splice(
        donor(base_0=blk("switch_query", 0, arms=CHARGED)), host_program, brain_spec
    )
    assert not splice_result.findings
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    base_3 = next(routine for routine in built.program.routines() if routine.name == "base_3")
    assert lines(base_3.body)[1:3] == ["switch_query 0", "case 1"]


# ---- tests without a host state


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("if_target_state", (3, 0)),
        ("if_tired", ()),
        ("if_stamina_low", (3,)),
        ("if_target_set", ()),
    ],
)
def test_when_picks_the_arm(name, args):
    code = blk(name, *args, head=enter(2, 3), arms=[other(enter(2, 4))])
    got, translator = translate(spec(when={name: True}), base_0=code)
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]
    got, translator = translate(spec(when={name: False}), base_0=code)
    assert got == ["enter 1 3 0"] and found(translator) == [("warning", "P3_FOLDED")]
    got, translator = translate(base_0=code)
    assert got == [] and found(translator) == [("error", "P3_UNDECIDED")]


@pytest.mark.parametrize(("sel", "sub"), [(7, 2), (9, 3)])
def test_a_fights_target_is_in_the_area_and_fit(sel, sub):
    code = blk("if_target_state", sel, 0, head=enter(2, 3), arms=[other(enter(2, 4))])
    got, translator = translate(base_0=code)
    assert got == [f"enter 1 {sub} 0"] and found(translator) == [("warning", "P3_FOLDED")]


def test_when_is_not_asked_of_empty_arms():
    roll = blk("random", arms=[case(30, blk("if_object_near")), case(70, "")])
    got, translator = translate(base_0=blk("if_stamina_low", 0, head=roll))
    assert got == [] and ("error", "P3_UNDECIDED") not in found(translator)
    assert found(translator)[-1] == ("info", "P3_DROPPED")


def test_when_drops_nothing_quietly():
    got, translator = translate(
        spec(when={"if_tired": True}), base_0=blk("if_tired", head=enter(2, 3))
    )
    assert got == ["enter 1 2 0"] and not translator.findings


# ---- fatigue

TIRED = blk("if_tired", head=enter(2, 3), arms=[other(enter(2, 4))])


def test_fatigue_turns_if_tired_into_gauge_a():
    got, translator = translate(spec(fatigue=True), base_0=TIRED)
    assert (
        got == ["if_gauge_a_low", "  enter 1 2 0", "else", "  enter 1 3 0"]
        and not translator.findings
    )
    assert translator.asked == set()


@pytest.mark.parametrize(("name", "args"), [("if_tired", ()), ("if_stamina_low", (0,))])
def test_fatigue_leaves_nothing_to_when(name, args):
    got, translator = translate(spec(fatigue=True), base_0=blk(name, *args, head=enter(2, 3)))
    assert got == ["if_gauge_a_low", "  enter 1 2 0"] and not translator.findings


def test_fatigue_takes_stamina_low_only_at_zero():
    code = blk("if_stamina_low", 3, head=enter(2, 3), arms=[other(enter(2, 4))])
    got, translator = translate(spec(fatigue=True, when={"if_stamina_low": True}), base_0=code)
    assert got == ["enter 1 2 0"] and found(translator) == [("warning", "P3_FOLDED")]
    got, translator = translate(spec(fatigue=True), base_0=code)
    assert got == [] and found(translator) == [("error", "P3_UNDECIDED")]


def test_fatigue_drops_an_empty_test():
    roll = blk("random", arms=[case(30, blk("if_object_near")), case(70, "")])
    got, translator = translate(spec(fatigue=True), base_0=blk("if_stamina_low", 0, head=roll))
    assert got == [] and set(found(translator)) == {("info", "P3_DROPPED")}


def test_without_fatigue_if_tired_still_asks():
    got, translator = translate(spec(when={"if_tired": False}), base_0=TIRED)
    assert got == ["enter 1 3 0"] and found(translator) == [("warning", "P3_FOLDED")]


def test_a_when_the_helper_answers_is_ignored():
    brain_spec = spec(fatigue=True, pairs=TWO, when={"if_tired": True, "if_stamina_low": True})
    splice_result = splice.splice(donor(base_0=TIRED), host(), brain_spec)
    assert [(finding.level, finding.code) for finding in splice_result.findings] == [
        ("warning", "P3_WHEN_IGNORED"),
        ("warning", "P3_WHEN_IGNORED"),
    ]
    assert [finding.message.split()[0] for finding in splice_result.findings] == [
        "when.if_tired",
        "when.if_stamina_low",
    ]
    late = blk("if_stamina_low", 3, head=enter(2, 3), arms=[other(enter(2, 4))])
    splice_result = splice.splice(donor(base_0=f"{TIRED} {late}"), host(), brain_spec)
    assert [
        finding.message.split()[0]
        for finding in splice_result.findings
        if finding.code == "P3_WHEN_IGNORED"
    ] == ["when.if_tired"]


def test_when_is_not_ignored_without_fatigue():
    splice_result = splice.splice(
        donor(base_0=TIRED), host(), spec(pairs=TWO, when={"if_tired": True})
    )
    assert [finding.code for finding in splice_result.findings] == ["P3_FOLDED"]


def host_using(*body: ir.Node, where: str = "call_0") -> ir.Program:
    host_program = host()
    next(routine for routine in host_program.routines() if routine.name == where).body[:0] = body
    return host_program


@pytest.mark.parametrize("op_", ["refill_gauge_a", "if_gauge_a_low"])
def test_fatigue_wants_the_host_to_leave_gauge_a(op_):
    use = edit.insn(op_, 0) if op_ == "refill_gauge_a" else edit.if_(op_, then=[], else_=None)
    brain_spec = spec(fatigue=True, pairs=ONE)
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host_using(use), brain_spec)
    assert [(finding.level, finding.code) for finding in splice_result.findings] == [
        ("error", "P3_FATIGUE_HOST")
    ]
    assert (
        op_ in splice_result.findings[0].message
        and "outside base_3" in splice_result.findings[0].message
    )
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host_using(use), spec(pairs=ONE))
    assert not splice_result.findings
    splice_result = splice.splice(
        donor(base_0=enter(2, 3)), host_using(use, where="base_3"), brain_spec
    )
    assert not splice_result.findings


def test_fatigue_wants_a_species_that_does_not_drain_gauge_a(monkeypatch):
    latch = int(addresses.GAUGE_A_LATCH)
    monkeypatch.setattr(script_vars, "scan", lambda _: script_vars.Sites({}, {latch: 2}))
    brain_spec = spec(fatigue=True, pairs=ONE)
    lifted = donor(base_0=enter(2, 3))
    splice_result = splice.splice(lifted, host(), brain_spec, overlay=object())  # type: ignore[arg-type]
    assert [(finding.level, finding.code) for finding in splice_result.findings] == [
        ("error", "P3_FATIGUE_HOST")
    ]
    assert "GAUGE_A_LATCH 2x" in splice_result.findings[0].message
    assert not splice.splice(lifted, host(), brain_spec).findings
    other_spec = spec(pairs=ONE)
    assert not splice.splice(lifted, host(), other_spec, overlay=object()).findings  # type: ignore[arg-type]


def test_object_near_is_false():
    got, translator = translate(base_0=blk("if_object_near", arms=[other(enter(2, 4))]))
    assert got == ["enter 1 3 0"] and not translator.findings
    got, translator = translate(base_0=blk("if_object_near", head=enter(2, 3)))
    assert got == [] and found(translator) == [("warning", "P3_FOLDED")]


def test_set_target_zero_is_dropped():
    got, translator = translate(base_0=opcode_hex("set_target", 0, 0, 0))
    assert got == [] and found(translator) == [("info", "P3_DROPPED")]
    got, translator = translate(base_0=opcode_hex("set_target", 1, 0, 0))
    assert got == [] and found(translator) == [("error", "P3_UNSUPPORTED")]


# ---- the latch


def latched(between: str) -> str:
    arms = [case(0, enter(2, 3)), other(enter(2, 4))]
    return f"{opcode_hex('set_latch', 1)} {between} {blk('switch_latch', arms=arms)}"


def test_latch_after_a_yield_takes_case_0():
    got, translator = translate(base_0=latched(enter(7, 5)))
    assert got == ["enter 1 4 0", "enter 1 2 0"] and not translator.findings


def test_latch_with_no_yield_takes_the_default():
    got, translator = translate(base_0=latched(""))
    assert got == ["enter 1 3 0"] and not translator.findings


def test_latch_over_a_decided_test():
    between = blk("if_tired", head=enter(7, 5))
    got, _ = translate(spec(when={"if_tired": True}), base_0=latched(between))
    assert got == ["enter 1 4 0", "enter 1 2 0"]
    got, _ = translate(spec(when={"if_tired": False}), base_0=latched(between))
    assert got == ["enter 1 3 0"]


def test_latch_that_may_yield():
    got, translator = translate(base_0=latched(blk("if_enraged", head=enter(7, 5))))
    assert got == ["if_enraged", "  enter 1 4 0"] and found(translator) == [("error", "P3_LATCH")]


def test_latch_with_no_set():
    arms = [case(0, enter(2, 3))]
    got, translator = translate(base_0=blk("switch_latch", arms=arms))
    assert got == [] and found(translator) == [("error", "P3_LATCH")]


# ---- own moves

OWN, COMBO = addresses.OWN_MOVE_MAIN, addresses.OWN_COMBO_MAIN
SLAM = {"2,3": (1, 2), "7,13": "slam"}


def test_an_own_move_is_enter_16_slot():
    got, translator = translate(
        spec(pairs=SLAM), slots={"bite": 0, "slam": 5}, base_0=f"{enter(2, 3)} {enter(7, 13)}"
    )
    assert got == ["enter 1 2 0", f"enter {OWN} 5 0"] and not translator.findings
    assert dict(translator.uses) == {((2, 3), (1, 2)): 1, ((7, 13), "slam"): 1}


def test_own_names_a_derived_move():
    brain_spec = spec(pairs={"7,13": manifest.OWN})
    got, translator = translate(brain_spec, slots={"p3_7_13": 2}, base_0=enter(7, 13))
    assert got == [f"enter {OWN} 2 0"] and dict(translator.uses) == {((7, 13), "p3_7_13"): 1}


@pytest.mark.parametrize("slots", [None, {}, {"bite": 0}])
def test_an_own_move_with_no_slot(slots):
    got, translator = translate(
        spec(pairs=SLAM), slots=slots, base_0=f"{enter(2, 3)} {enter(7, 13)}"
    )
    assert got == ["enter 1 2 0"] and found(translator) == [("error", "P3_OWN_MISSING")]
    assert "7,13" in translator.findings[0].message and "slam" in translator.findings[0].message
    assert dict(translator.uses) == {((2, 3), (1, 2)): 1}


def test_own_enters_are_in_a_called_routine():
    _, translator = translate(
        spec(pairs=SLAM), slots={"slam": 5}, base_0=opcode_hex("call", 1), call_1=enter(7, 13)
    )
    assert lines(translator.routines["p3_call_1"]) == [f"enter {OWN} 5 0", "end return"]


def test_an_own_enter_yields_for_the_latch():
    got, translator = translate(spec(pairs=SLAM), slots={"slam": 5}, base_0=latched(enter(7, 13)))
    assert got == [f"enter {OWN} 5 0", "enter 1 2 0"] and not translator.findings


def test_the_splice_names_the_slots_it_used():
    host_program = host()
    splice_result = splice.splice(
        donor(base_0=f"{enter(2, 3)} {enter(7, 13)}"),
        host_program,
        spec(pairs=SLAM),
        slots={"slam": 5},
    )
    assert not splice_result.findings and splice_result.slots == {"slam": 5}
    assert dict(splice_result.uses) == {((2, 3), (1, 2)): 1, ((7, 13), "slam"): 1}
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    base_3 = next(routine for routine in built.program.routines() if routine.name == "base_3")
    assert lines(base_3.body)[1:3] == ["enter 1 2 0", f"enter {OWN} 5 0"]
    splice_result = splice.splice(
        donor(base_0=enter(2, 3)), host(), spec(pairs=SLAM), slots={"slam": 5}
    )
    assert splice_result.slots == {}  # the donor enters none


def test_the_splice_without_slots_fails_an_own_pair():
    splice_result = splice.splice(
        donor(base_0=f"{enter(2, 3)} {enter(7, 13)}"), host(), spec(pairs=SLAM)
    )
    assert [finding.code for finding in splice_result.findings] == [
        "P3_OWN_MISSING"
    ] and splice_result.slots == {}


def test_a_list_enters_its_targets_in_order():
    brain_spec = spec(pairs={"7,13": [(1, 2), "slam"], "2,3": [(1, 2), (1, 3)]})
    got, translator = translate(
        brain_spec, slots={"slam": 5}, base_0=f"{enter(7, 13)} {enter(2, 3)}"
    )
    assert got == ["enter 1 2 0", f"enter {OWN} 5 0", "enter 1 2 0", "enter 1 3 0"]
    assert not translator.findings
    assert dict(translator.uses) == {
        ((7, 13), (1, 2)): 1,
        ((7, 13), "slam"): 1,
        ((2, 3), (1, 2)): 1,
        ((2, 3), (1, 3)): 1,
    }


def test_a_list_names_a_derived_move():
    brain_spec = spec(pairs={"7,13": [(1, 2), manifest.OWN]})
    got, _ = translate(brain_spec, slots={"p3_7_13": 2}, base_0=enter(7, 13))
    assert got == ["enter 1 2 0", f"enter {OWN} 2 0"]


def test_a_list_with_a_move_that_has_no_slot_keeps_the_rest():
    got, translator = translate(spec(pairs={"7,13": [(1, 2), "slam"]}), base_0=enter(7, 13))
    assert got == ["enter 1 2 0"] and found(translator) == [("error", "P3_OWN_MISSING")]


def test_every_enter_of_a_list_yields_for_the_latch():
    brain_spec = spec(pairs=TWO | {"7,13": [(1, 2), "slam"]})
    got, translator = translate(brain_spec, slots={"slam": 5}, base_0=latched(enter(7, 13)))
    assert got == ["enter 1 2 0", f"enter {OWN} 5 0", "enter 1 2 0"] and not translator.findings


# ---- pickers

ARCS = [(0, 63, "a"), (64, 127, "b"), (128, 255, "c")]
TURN = {"turn": manifest.Move(pick=ARCS)}
VARIANTS = {"a": 1, "b": 2, "c": 3, "slam": 5}


def test_a_picker_is_nested_arcs_that_enter_a_variant_each():
    got, translator = translate(
        spec(pairs={"7,13": "turn"}), slots=VARIANTS, picks=TURN, base_0=enter(7, 13)
    )
    assert got == [
        "if_target_in_arc 0 63",
        f"  enter {OWN} 1 0",
        "else",
        "  if_target_in_arc 64 127",
        f"    enter {OWN} 2 0",
        "  else",
        f"    enter {OWN} 3 0",
    ]
    assert not translator.findings
    assert dict(translator.uses) == {((7, 13), "a"): 1, ((7, 13), "b"): 1, ((7, 13), "c"): 1}


@pytest.mark.parametrize(("pairs", "after"), [(["turn", "slam"], None), ("turn", "slam")])
def test_an_own_move_after_a_picker_is_a_combo_with_each_variant(pairs, after):
    ids = {("a", "slam"): 0, ("b", "slam"): 1, ("c", "slam"): 2}
    got, translator = translate(
        spec(pairs={"7,13": pairs}),
        slots=VARIANTS,
        picks={"turn": manifest.Move(pick=ARCS, after=after)},
        combos=ids,
        base_0=enter(7, 13),
    )
    assert [line.strip() for line in got if "enter" in line] == [
        f"enter {COMBO} {number} 0" for number in range(3)
    ]
    assert (
        sum(line.startswith("if_target_in_arc") or "if_target_in_arc" in line for line in got) == 2
    )
    assert not translator.findings
    assert dict(translator.uses) == {
        ((7, 13), "a"): 1,
        ((7, 13), "b"): 1,
        ((7, 13), "c"): 1,
        ((7, 13), "slam"): 3,
    }


def test_what_follows_a_turn_may_go_by_the_side():
    """The combo of a variant and a picker of the two halves plays either: both are used."""
    side = manifest.Move(pick=[(0, 127, "b"), (128, 255, "slam")])
    got, translator = translate(
        spec(pairs={"7,13": "turn"}),
        slots=VARIANTS,
        picks={"turn": manifest.Move(pick=[(0, 255, "a")], after="side"), "side": side},
        combos={("a", "side"): 7},
        base_0=enter(7, 13),
    )
    assert got == [f"enter {COMBO} 7 0"] and not translator.findings
    assert dict(translator.uses) == {((7, 13), name): 1 for name in ("a", "b", "slam")}


def test_what_follows_a_picker_with_no_combo_is_a_second_enter():
    ids = {("a", "slam"): 0}  # not every variant: no combo
    brain_spec = spec(pairs={"7,13": ["turn", "slam"], "2,3": ["turn", (1, 3)]})
    got, translator = translate(
        brain_spec, slots=VARIANTS, picks=TURN, combos=ids, base_0=f"{enter(7, 13)} {enter(2, 3)}"
    )
    enters = [line.strip() for line in got if "enter" in line]
    assert enters == [
        f"enter {OWN} 1 0",
        f"enter {OWN} 2 0",
        f"enter {OWN} 3 0",
        f"enter {OWN} 5 0",
        f"enter {OWN} 1 0",
        f"enter {OWN} 2 0",
        f"enter {OWN} 3 0",
        "enter 1 3 0",
    ]
    assert not translator.findings


def test_a_picker_with_a_variant_that_has_no_slot_is_an_error():
    got, translator = translate(
        spec(pairs={"7,13": "turn"}), slots={"a": 1, "b": 2}, picks=TURN, base_0=enter(7, 13)
    )
    assert (
        found(translator) == [("error", "P3_OWN_MISSING")] and "c" in translator.findings[0].message
    )


# ---- the posture

FREE = {number: script_vars.Var(number, script_vars.Kind.FREE, 0, ()) for number in (4, 5)}
STANDING = manifest.Posture(query=0, answers=[1, 0])
ASKS = blk("switch_query", 0, arms=[case(0, enter(2, 3)), case(1, enter(2, 4))])


def test_the_posture_is_a_variable_each_own_move_notes():
    got, translator = translate(
        spec(posture=STANDING, pairs=PAIRS | {"7,13": "slam"}),
        survey=FREE,
        slots=VARIANTS,
        stands={"slam": 1},
        base_0=f"{enter(7, 13)} {ASKS}",
    )
    assert got == [
        "set_var 4 1",
        f"enter {OWN} 5 0",
        "if_var 4 1",
        "  enter 1 2 0",
        "else",
        "  enter 1 3 0",
    ]
    assert found(translator) == [("info", "P3_POSTURE")]


def test_a_move_of_each_stance_is_a_test_of_it():
    posture = manifest.Posture(query=0, answers=[1, 0], instead={"slam": ["a"]})
    got, _ = translate(
        spec(posture=posture, pairs=PAIRS | {"7,13": "slam"}),
        survey=FREE,
        slots=VARIANTS,
        stands={"a": 1},
        base_0=f"{enter(7, 13)} {ASKS}",
    )
    assert got[:6] == [
        "if_var 4 1",
        "  set_var 4 1",
        f"  enter {OWN} {VARIANTS['a']} 0",
        "else",
        f"  enter {OWN} {VARIANTS['slam']} 0",
        "if_var 4 1",
    ]


def test_a_script_that_never_asks_notes_nothing():
    got, _ = translate(
        spec(posture=STANDING, pairs={"7,13": "slam"}),
        survey=FREE,
        slots=VARIANTS,
        stands={"slam": 1},
        base_0=enter(7, 13),
    )
    assert got == [f"enter {OWN} 5 0"]


def test_a_posture_with_no_free_variable_is_an_error():
    _, translator = translate(spec(posture=STANDING), survey={}, base_0=ASKS)
    assert ("error", "P3_POSTURE") in found(translator)


# ---- the call history


def prev(then: str, default: str) -> str:
    return blk("switch_prev_call", arms=[case(1, then), other(default)])


def test_history_leads_the_routine_that_reads_it():
    got, translator = translate(
        spec(history=2),
        base_0=opcode_hex("call", 1),
        call_1=prev(enter(2, 3), enter(2, 4)),
    )
    assert got == ["call @p3_call_1"] and not translator.findings
    assert lines(translator.routines["p3_call_1"]) == [
        "if_var 2 1",
        "  set_var 2 1",
        "  enter 1 2 0",
        "else",
        "  set_var 2 1",
        "  enter 1 3 0",
        "end return",
    ]


def test_history_is_noted_by_every_call():
    _, translator = translate(
        spec(history=2),
        base_0=f"{opcode_hex('call', 1)} {opcode_hex('call', 2)}",
        call_1=f"{opcode_hex('call', 2)} {enter(2, 3)}",
        call_2=prev(enter(2, 4), ""),
    )
    assert lines(translator.routines["p3_call_1"])[:2] == ["set_var 2 1", "if_var 2 1"]
    assert lines(translator.routines["p3_call_2"])[0] == "if_var 2 1"


def test_history_unused_notes_nothing():
    _, translator = translate(spec(history=2), base_0=opcode_hex("call", 1), call_1=enter(2, 3))
    assert lines(translator.routines["p3_call_1"]) == ["enter 1 2 0", "end return"]


def routine(**routines: str) -> list[str]:
    """The lines of `p3_call_1`, translated with the history in variable 2."""
    _, translator = translate(spec(history=2), base_0=opcode_hex("call", 1), **routines)
    return lines(translator.routines["p3_call_1"])


def history_found(**routines: str) -> list[tuple[str, str]]:
    return found(translate(spec(history=2), base_0=opcode_hex("call", 1), **routines)[1])


READ = prev(enter(2, 3), enter(2, 4))
IF_READ = [
    "if_var 2 1",
    "  set_var 2 1",
    "  enter 1 2 0",
    "else",
    "  set_var 2 1",
    "  enter 1 3 0",
]


def test_history_read_late_notes_in_the_arms_after_it():
    got = routine(call_1=f"{enter(2, 3)} {prev(enter(2, 3), '')}")
    assert got == [
        "enter 1 2 0",
        "if_var 2 1",
        "  set_var 2 1",
        "  enter 1 2 0",
        "else",
        "  set_var 2 1",
        "end return",
    ]
    assert not history_found(call_1=f"{enter(2, 3)} {prev(enter(2, 3), '')}")


def test_history_read_in_a_branch_notes_the_other_path_first():
    code = blk("if_enraged", head=f"{enter(2, 3)} {READ}", arms=[other(enter(2, 4))])
    want = ["if_enraged", "  enter 1 2 0", *(f"  {x}" for x in IF_READ)]
    assert routine(call_1=code) == [*want, "else", "  set_var 2 1", "  enter 1 3 0", "end return"]
    assert not history_found(call_1=code)


def test_history_read_in_a_branch_with_no_else_adds_one():
    got = routine(call_1=blk("if_enraged", head=READ))
    assert got == [
        "if_enraged",
        *(f"  {x}" for x in IF_READ),
        "else",
        "  set_var 2 1",
        "end return",
    ]


def indented(nodes: list[str]) -> list[str]:
    return [f"  {x}" for x in nodes]


def test_history_read_in_a_pick_notes_the_other_arms():
    random = blk("random", arms=[case(50, READ), case(50, enter(2, 3))])
    assert routine(call_1=random) == [
        "random",
        "branch 16",
        *indented(IF_READ),
        "branch 16",
        "  set_var 2 1",
        "  enter 1 2 0",
        "end return",
    ]
    ranges = blk("switch_range", arms=[case(0, READ), other(enter(2, 3))])
    assert routine(call_1=ranges) == [
        "switch_range",
        "bucket",
        *indented(IF_READ),
        "bucket",
        "  set_var 2 1",
        "  enter 1 2 0",
        "end return",
    ]
    assert not history_found(call_1=random) and not history_found(call_1=ranges)


def test_history_read_in_a_switch_without_a_default_adds_one():
    code = blk("switch_dist", arms=[case(5, READ)])
    want = ["switch_dist", "case 5", *indented(IF_READ), "default", "  set_var 2 1", "end return"]
    assert routine(call_1=code) == want and not history_found(call_1=code)


def test_history_read_nested_in_its_own_default():
    again = blk("switch_prev_call", arms=[case(2, enter(2, 4)), other(enter(7, 5))])
    code = blk("switch_prev_call", arms=[case(1, enter(2, 3)), other(again)])
    assert routine(call_1=code) == [
        "if_var 2 1",
        "  set_var 2 1",
        "  enter 1 2 0",
        "else",
        "  if_var 2 2",
        "    set_var 2 1",
        "    enter 1 3 0",
        "  else",
        "    set_var 2 1",
        "    enter 1 4 0",
        "end return",
    ]
    assert not history_found(call_1=code)


def test_history_read_after_code_in_its_own_default():
    again = blk("switch_prev_call", arms=[case(2, enter(2, 4)), other("")])
    code = blk("switch_prev_call", arms=[case(1, enter(2, 3)), other(f"{enter(7, 5)} {again}")])
    assert routine(call_1=code) == [
        "if_var 2 1",
        "  set_var 2 1",
        "  enter 1 2 0",
        "else",
        "  enter 1 4 0",
        "  if_var 2 2",
        "    set_var 2 1",
        "    enter 1 3 0",
        "  else",
        "    set_var 2 1",
        "end return",
    ]
    assert not history_found(call_1=code)


def test_history_read_after_a_call_warns():
    call = f"{opcode_hex('call', 2)} {READ}"
    got = routine(call_1=call, call_2=enter(2, 3))
    assert got[:2] == ["set_var 2 2", "enter 1 2 0"]
    assert history_found(call_1=call, call_2=enter(2, 3)) == [("warning", "P3_HISTORY")]


def test_history_read_twice_in_a_row_is_an_error():
    assert history_found(call_1=f"{READ} {READ}") == [("error", "P3_HISTORY")]


def test_history_of_an_inlined_read_is_the_calls_not_the_callers():
    call = f"{opcode_hex('call', 2)} {enter(2, 3)}"
    assert routine(call_1=call, call_2=READ) == [
        "set_var 2 1",
        "if_var 2 1",
        "  set_var 2 2",
        "  enter 1 2 0",
        "else",
        "  set_var 2 2",
        "  enter 1 3 0",
        "enter 1 2 0",
        "end return",
    ]
    assert not history_found(call_1=call, call_2=READ)


def test_history_reads_copied_into_buckets_stay_noted():
    ranges = blk("switch_range", arms=[case(1, enter(2, 3)), other(opcode_hex("call", 2))])
    inlined = [
        "if_var 2 1",
        "  set_var 2 2",
        "  enter 1 2 0",
        "else",
        "  set_var 2 2",
        "  enter 1 3 0",
    ]
    assert routine(call_1=ranges, call_2=READ) == [
        "set_var 2 1",
        "switch_range",
        "bucket",
        *indented(inlined),
        "bucket",
        "  enter 1 2 0",
        "bucket",
        *indented(inlined),
        "end return",
    ]


def test_a_late_read_builds():
    host_program = host()
    code = donor(base_0=opcode_hex("call", 1), call_1=f"{enter(2, 3)} {READ}")
    splice_result = splice.splice(code, host_program, spec(pairs=TWO, history=2))
    assert not splice_result.findings
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    mine = next(routine for routine in built.program.routines() if routine.name == "p3_call_1")
    assert lines(mine.body)[:2] == ["enter 1 2 0", "if_var 2 1"]


def test_history_read_in_a_pasted_routine():
    got, translator = translate(spec(history=2), base_0=prev(enter(2, 3), ""))
    assert got == [] and found(translator) == [("error", "P3_HISTORY")]


def test_history_needs_a_var():
    _, translator = translate(spec(), base_0=opcode_hex("call", 1), call_1=prev(enter(2, 3), ""))
    assert found(translator) == [("error", "P3_HISTORY")]
    assert lines(translator.routines["p3_call_1"]) == ["end return"]


def survey_of(*body: ir.Node) -> dict[int, script_vars.Var]:
    """The variables of a host script with `body` in its routine, no overlay."""
    host_program = host()
    host_program.routines()[1].body[:0] = body
    return script_vars.survey(host_program)


def reads(brain_spec: manifest.Brain, survey: dict[int, script_vars.Var] | None):
    return translate(brain_spec, survey, base_0=opcode_hex("call", 1), call_1=prev(enter(2, 3), ""))


def test_history_is_the_first_free_variable():
    _, translator = reads(spec(), survey_of())
    assert translator.var == 2 and found(translator) == [("info", "P3_HISTORY")]
    assert lines(translator.routines["p3_call_1"])[:2] == ["if_var 2 1", "  set_var 2 1"]
    assert "variable 2" in translator.findings[0].message


def test_history_skips_a_variable_the_host_uses():
    _, translator = reads(spec(), survey_of(edit.insn("set_var", 2, 1)))
    assert translator.var == 4 and found(translator) == [("info", "P3_HISTORY")]


def test_history_with_no_free_variable_is_an_error():
    used = [edit.insn("set_var", 2, 1), edit.insn("set_var", 4, 1)]
    _, translator = reads(spec(), survey_of(*used))
    assert translator.var is None and found(translator) == [("error", "P3_HISTORY")]
    assert "1 engine, 2 script" in translator.findings[0].message
    assert lines(translator.routines["p3_call_1"]) == ["end return"]


def test_history_named_and_free_is_quiet():
    _, translator = reads(spec(history=2), survey_of())
    assert translator.var == 2 and not translator.findings


@pytest.mark.parametrize(("var", "why"), [(1, "MONSTER_STEP"), (4, "1 script node names it")])
def test_history_named_but_not_free_is_a_warning(var, why):
    _, translator = reads(spec(history=var), survey_of(edit.insn("set_var", 4, 1)))
    assert translator.var == var and found(translator) == [("warning", "P3_HISTORY")]
    assert (
        f"brain.history {var} is not free" in translator.findings[0].message
        and why in translator.findings[0].message
    )


def test_history_unread_asks_nothing_of_the_host():
    _, translator = translate(spec(), survey_of(), base_0=enter(2, 3))
    assert translator.var is None and not translator.findings


def test_splice_takes_the_survey():
    splice_result = splice.splice(
        donor(base_0=opcode_hex("call", 1), call_1=prev(enter(2, 3), "")),
        host(),
        spec(pairs={"2,3": (1, 2)}),
        survey_of(),
    )
    assert [(finding.level, finding.code) for finding in splice_result.findings] == [
        ("info", "P3_HISTORY")
    ]
    assert any(
        node.opcode.name == "if_var" and node.args["var"] == 2
        for routine in splice_result.edits.routines.values()
        for node in ir.walk(routine)
        if isinstance(node, ir.Block)
    )


# ---- calls and pastes


def test_call_from_pasted_code_is_a_routine():
    got, translator = translate(
        base_0=opcode_hex("call", 1),
        call_1=f"{enter(2, 3)} {opcode_hex('call', 2)}",
        call_2=enter(2, 4),
    )
    assert got == ["call @p3_call_1"]
    assert translator.sources == {"p3_call_1": "call_1"}
    assert lines(translator.routines["p3_call_1"]) == ["enter 1 2 0", "enter 1 3 0", "end return"]


def test_a_routine_is_made_once():
    _, translator = translate(
        base_0=f"{opcode_hex('call', 1)} {opcode_hex('call', 1)}", call_1=enter(2, 3)
    )
    assert list(translator.routines) == ["p3_call_1"]


def test_call_to_an_empty_slot():
    got, translator = translate(base_0=opcode_hex("call", 3), call_1=enter(2, 3))
    assert got == [] and found(translator) == [("error", "P3_UNSUPPORTED")]


def test_call_cycle():
    _, translator = translate(base_0=opcode_hex("call", 1), call_1=opcode_hex("call", 1))
    assert ("error", "P3_UNSUPPORTED") in found(translator)


def test_tail_call_base_is_pasted():
    got, translator = translate(
        base_0=f"{enter(2, 3)} {opcode_hex('call_base', 1)}", base_1=enter(2, 4)
    )
    assert got == ["enter 1 2 0", "enter 1 3 0"] and not translator.findings


def test_tail_call_base_in_arms():
    arms = [other(opcode_hex("call_base", 2))]
    got, _ = translate(
        base_0=blk("if_enraged", head=opcode_hex("call_base", 1), arms=arms),
        base_1=enter(2, 3),
        base_2=enter(2, 4),
    )
    assert got == ["if_enraged", "  enter 1 2 0", "else", "  enter 1 3 0"]


def test_call_base_before_more_code():
    got, translator = translate(
        base_0=f"{opcode_hex('call_base', 1)} {enter(2, 3)}", base_1=enter(2, 4)
    )
    assert got == ["enter 1 2 0"] and found(translator) == [("error", "P3_UNSUPPORTED")]


def test_call_base_from_a_call():
    _, translator = translate(
        base_0=opcode_hex("call", 1), call_1=opcode_hex("call_base", 1), base_1=enter(2, 4)
    )
    assert found(translator) == [("error", "P3_UNSUPPORTED")]


def test_end_inside_a_routine():
    code = f"{blk('if_enraged', head=f'{enter(2, 3)} {END}')} {enter(2, 4)}"
    _, translator = translate(base_0=code)
    assert found(translator) == [("error", "P3_UNSUPPORTED")]


# ---- what has no counterpart


def test_host_ops():
    assert set(splice.HOST_OPS) <= set(p3ops.BY_NAME)
    got, translator = translate(base_0=opcode_hex("set_dest", 1, 2))
    assert got == [] and found(translator) == [("error", "P3_HOST_OP")]


def test_unsupported_op():
    got, translator = translate(base_0=opcode_hex("wait", 3))
    assert got == [] and found(translator) == [("error", "P3_UNSUPPORTED")]


def test_tables_name_real_ops():
    assert set(splice.OPS) <= set(p3ops.BY_NAME)
    assert set(splice.WHEN) <= set(splice.OPS)
    assert set(splice.MODES.values()) <= set(opcodes.BY_NAME)
    assert set(p3.TRANSFERS) <= set(splice.OPS)


def test_a_routine_too_long_for_the_games_scan_is_pasted():
    long = " ".join([enter(2, 3)] * walk.GUARD)
    routines = {"call_1": blk("if_enraged", head=opcode_hex("call", 2)), "call_2": long}
    got, translator = translate(base_0=opcode_hex("call", 1), **routines)
    assert translator.wide == {"call_1"} and list(translator.sources.values()) == ["call_2"]
    assert got == ["if_enraged", "  call @p3_call_2"]
    got, translator = translate(base_0=opcode_hex("call", 1), **routines | {"call_2": enter(2, 3)})
    assert not translator.wide and list(translator.sources.values()) == ["call_1"]


COMBAT = blk("switch_combat_mode", arms=[case(0, enter(2, 3)), case(1, opcode_hex("call_base", 2))])


@pytest.mark.parametrize(
    ("base_0", "want"),
    [
        (COMBAT, "base_2"),
        (blk("if_target_set", head=enter(2, 3), arms=[other(COMBAT)]), None),
        (blk("switch_species", arms=[case(22, enter(2, 3)), case(23, COMBAT)]), "base_2"),
        (blk("switch_species", arms=[case(22, COMBAT)]), None),
        (enter(2, 3), None),
    ],
)
def test_the_combat_routine(base_0, want):
    script = donor(base_0=base_0, base_2=enter(2, 4))
    assert defaults.combat_routine(script) == want


def test_the_pairs_a_translation_plays():
    code = blk("switch_query", 7, arms=[case(0, enter(2, 3)), case(1, enter(2, 4))])
    script = donor(base_0=f"{enter(7, 13)} {code}")
    asked = spec(pairs={}, queries={"7": 1})
    assert splice.played(script, asked, None) == {(7, 13), (2, 4)}
    assert splice.played(script, spec(entry="base_4"), None) == set()


def test_empty_blocks_are_dropped():
    nothing = opcode_hex("set_target", 0, 0, 0)
    arms = [case(50, nothing), case(50, nothing)]
    got, translator = translate(base_0=blk("random", arms=arms))
    assert got == [] and found(translator).count(("info", "P3_DROPPED")) == 3
    got, translator = translate(base_0=blk("if_enraged", head=nothing))
    assert got == []


def test_empty_then_keeps_the_else():
    got, _ = translate(base_0=blk("if_enraged", arms=[other(enter(2, 3))]))
    assert got == ["if_enraged", "else", "  enter 1 2 0"]


# ---- the edit set


def test_splice_replaces_the_body_after_the_prologue():
    donor_ = donor(base_0=f"{enter(2, 3)} {opcode_hex('call', 1)}", call_1=enter(2, 4))
    host_program = host()
    splice_result = splice.splice(donor_, host_program, spec(pairs=TWO))
    base_3 = next(routine for routine in host_program.routines() if routine.name == "base_3")
    assert [
        node_id for node_id, node_edit in splice_result.edits.nodes.items() if node_edit.delete
    ] == [base_3.body[1].id]
    assert splice_result.edits.inserts["u1"].anchor == Anchor("after", base_3.body[0].id)
    assert splice_result.edits.notes["u1"].startswith("MHP3rd 23 base_0 0x")
    assert splice_result.edits.notes["p3_call_1"].startswith("MHP3rd 23 call_1 0x")
    assert splice_result.routines == {"p3_call_1": "call_1"} and not splice_result.findings
    assert dict(splice_result.uses) == {((2, 3), (1, 2)): 1, ((2, 4), (1, 3)): 1}
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    out = lines(
        next(routine for routine in built.program.routines() if routine.name == "base_3").body
    )
    assert out == ["target_remembered", "enter 1 2 0", "call 3", *AGAIN, "end base"]


def test_splice_without_a_prologue_goes_into_the_routine():
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host(prologue=False), spec(pairs=TWO))
    assert splice_result.edits.inserts["u1"].anchor == Anchor("into", "base_3", 0)


@pytest.mark.parametrize(
    ("spec_kwargs", "text"),
    [
        ({"splice": "base_9"}, "no routine base_9"),
        ({"entry": "base_9"}, "no routine base_9"),
    ],
)
def test_splice_needs_both_routines(spec_kwargs, text):
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host(), spec(pairs=TWO, **spec_kwargs))
    assert [(finding.code, text in finding.message) for finding in splice_result.findings] == [
        ("P3_ROUTINE", True)
    ]
    assert splice_result.edits.is_empty()


@pytest.mark.parametrize(("row", "told"), [(76, True), (1, False)])
def test_splice_names_a_host_without_a_row(row, told):
    program = host()
    program.row = row
    [found] = splice.splice(donor(base_0=enter(2, 3)), program, spec(splice="", pairs=TWO)).findings
    assert (found.level, found.code) == ("error", "P3_ROUTINE")
    assert (hosts.missing(row) in found.message) is told


def test_splice_keeps_an_end():
    host_program = host()
    base_3 = next(routine for routine in host_program.routines() if routine.name == "base_3")
    base_3.body[-1] = edit.insn("goto", 0)
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host_program, spec(pairs=TWO))
    assert [finding.code for finding in splice_result.findings] == ["P3_ROUTINE"]


def test_splice_flags_manifest_entries_nothing_reads():
    brain_spec = spec(pairs=PAIRS | {"5,5": (1, 5)}, when={"if_enraged": True})
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host(), brain_spec)
    assert [(finding.level, finding.code) for finding in splice_result.findings] == [
        ("warning", "P3_PAIR_UNUSED"),
        ("warning", "P3_PAIR_UNUSED"),
        ("warning", "P3_PAIR_UNUSED"),
        ("warning", "P3_WHEN"),
    ]
    assert not [finding for finding in splice_result.findings if "2,3" in finding.message]


def test_a_pair_the_charge_table_names_is_not_unused():
    brain_spec = spec(pairs=PAIRS | {"5,5": (1, 5), "1,4": (1, 5)})
    splice_result = splice.splice(donor(base_0=enter(2, 3)), host(), brain_spec, named=[(1, 4)])
    unused = [
        finding.message.split()[0]
        for finding in splice_result.findings
        if finding.code == "P3_PAIR_UNUSED"
    ]
    assert "5,5" in unused and "1,4" not in unused
    plain = splice.splice(donor(base_0=enter(2, 3)), host(), brain_spec)
    assert "1,4" in [
        finding.message.split()[0] for finding in plain.findings if finding.code == "P3_PAIR_UNUSED"
    ]


def test_a_pair_whose_move_another_pair_plays_is_not_unused():
    brain_spec = spec(pairs=PAIRS | {"5,5": "own", "5,6": [(1, 2), "p3_5_5"]})
    splice_result = splice.splice(
        donor(base_0=enter(2, 3)), host(), brain_spec, slots={"p3_5_5": 0}
    )
    unused = [
        finding.message.split()[0]
        for finding in splice_result.findings
        if finding.code == "P3_PAIR_UNUSED"
    ]
    assert "5,5" not in unused and "5,6" in unused


def test_a_pair_whose_move_a_turn_goes_on_with_is_not_unused():
    splice_result = splice.splice(
        donor(base_0=enter(2, 3)),
        host(),
        spec(pairs=PAIRS | {"5,5": "own", "5,6": "own"}),
        slots={"turn": 0, "p3_5_5": 1, "p3_5_6": 2},
        combos={("turn", "p3_5_5"): 0},
    )
    said = " ".join(finding.message for finding in splice_result.findings)
    assert "5,5 is mapped" not in said and "5,6 is mapped" in said


def test_a_draw_after_a_draw_is_stepped():
    pick = blk("random", arms=[case(50, ""), case(50, enter(2, 3))])
    both = f"{pick} {blk('random', arms=[case(50, enter(2, 4)), case(50, enter(2, 3))])}"
    splice_result = splice.splice(donor(base_0=both), host(), spec(pairs=TWO))
    assert [node.opcode.name for node in splice_result.edits.inserts["u1"].nodes] == [
        "random",
        "rng_step2",
        "random",
        *AGAIN,
    ]


def test_the_inner_draws_of_a_split_random_are_not_stepped():
    arms = [case(7, enter(2, 3)) for _ in range(14)]
    splice_result = splice.splice(donor(base_0=blk("random", arms=arms)), host(), spec(pairs=TWO))
    outer, *_ = splice_result.edits.inserts["u1"].nodes
    inner = [arm.body for arm in outer.arms if arm.body]
    assert inner and all([node.opcode.name for node in body] == ["random"] for body in inner)
    built = build.Built.from_lift(host(), splice_result.edits)
    assert built.ok and not [
        finding for finding in built.findings if finding.code.endswith("_DRAW")
    ]


def test_a_random_first_in_an_arm_is_not_stepped_but_a_draw_after_a_draw_is():
    inner = blk("random", arms=[case(50, enter(2, 4)), case(50, enter(2, 3))])
    first = blk("random", arms=[case(50, inner), case(50, "")])
    later = blk("random", arms=[case(50, enter(2, 4)), case(50, enter(2, 3))])
    splice_result = splice.splice(donor(base_0=f"{first} {later}"), host(), spec(pairs=TWO))
    first_, step, later_, *_ = splice_result.edits.inserts["u1"].nodes
    assert step.opcode.name == "rng_step2" and later_.opcode.name == "random"
    assert [node.opcode.name for node in first_.arms[0].body] == ["random"]


def test_a_draw_after_a_yield_is_not_stepped():
    pick = blk("random", arms=[case(50, enter(2, 3)), case(50, enter(2, 3))])
    splice_result = splice.splice(donor(base_0=f"{pick} {pick}"), host(), spec(pairs=TWO))
    assert [node.opcode.name for node in splice_result.edits.inserts["u1"].nodes] == [
        "random",
        "random",
        *AGAIN,
    ]


@pytest.mark.parametrize("weight", [3, 97])
def test_a_pass_that_plays_nothing_takes_another_branch(weight):
    pick = blk("random", arms=[case(weight, ""), case(100 - weight, enter(2, 3))])
    splice_result = splice.splice(donor(base_0=pick), host(), spec(pairs=ONE))
    built = build.Built.from_lift(host(), splice_result.edits)
    assert built.ok and built.image is not None
    lists = machine.entries(built.program, built.program.headers()[0], built.image)
    step = opcodes.BY_NAME["rng_step2"].code
    for first in range(draw.DRAW):
        passes, counter = 0, first
        while True:  # the counter goes on into the next pass: only a move renews it
            run = machine.run(
                built.image.data.__getitem__,
                lists,
                lists[0, 3],
                answer=lambda _pc, _count: 0,
                draws=lambda _index: 0,
                first=counter,
            )
            if run.moves:
                break
            counter += sum(built.image.data[pc] == step for pc in run.path)
            passes += 1
            assert run.left == "base" and passes < draw.DRAW
        assert run.moves[0] == (1, 2)


def test_a_called_routine_steps_no_draw():
    splice_result = splice.splice(
        donor(base_0=enter(2, 3)), host(), spec(pairs=ONE, splice="call_0")
    )
    assert lines(splice_result.edits.inserts["u1"].nodes) == ["enter 1 2 0"]


# ---- the command


BRAIN = """
[brain]
donor = 23
splice = "base_3"
entry = "base_12"
"""


def test_cli_wants_a_brain_table(tmp_path, capsys):
    path = tmp_path / "m.toml"
    path.write_text(
        '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'
    )
    assert main(["splice", str(path)]) == 1
    assert "no [brain] table" in capsys.readouterr().err


# ---- with the games


def region_pairs(brain: p3.Brain) -> set[tuple[int, int]]:
    translator = splice.Translator(brain, manifest.Brain(23, "base_3", "base_12", history=2))
    translator.scan("base_12", "base_3")
    return translator.entered


@pytest.fixture(scope="module")
def brute(data: Data) -> tuple[p3.Brain, ir.Program]:
    return p3.lift(data.p3rd, 23, 0), build.lift_row(data.mhfu, 75, 75)


def brute_spec(brain: p3.Brain, distinct: bool = False) -> manifest.Brain:
    """Every pair of the region mapped to (1, 2), or each to a host pair of its own."""
    targets = {
        pair: (1, pair[0] * 32 + pair[1]) if distinct else (1, 2) for pair in region_pairs(brain)
    }
    when = {"if_target_state": True, "if_tired": False, "if_stamina_low": False}
    return manifest.Brain(
        23,
        "base_3",
        "base_12",
        history=2,
        pairs={
            f"{main_id},{splice_result}": target
            for (main_id, splice_result), target in targets.items()
        },
        when=when,
    )


def test_brute_into_em75(brute, data, tmp_path):
    brain, host_program = brute
    splice_result = splice.splice(brain, host_program, brute_spec(brain))
    assert not [finding for finding in splice_result.findings if finding.level == "error"], (
        splice_result.findings
    )
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    assert built.budget.worst is not None and built.budget.worst.count <= budget.LIMIT
    brain_file = brainfile.new(75)
    brain_file.put(splice_result.edits)
    path = brainfile.save(brain_file, tmp_path / "em75.toml")
    again = build.compile(brainfile.load(path), data.mhfu, 75, lift=host_program)
    assert again.id == built.id


def test_brute_routines_enter_what_the_donor_does(brute):
    brain, host_program = brute
    splice_result = splice.splice(brain, host_program, brute_spec(brain, distinct=True))
    assert splice_result.routines
    for label, name in splice_result.routines.items():
        got = [
            divmod(node.args["sub"], 32)
            for node in ir.walk(splice_result.edits.routines[label])
            if isinstance(node, ir.Insn) and node.opcode.name == "enter"
        ]
        assert got == entered_pairs(brain, brain.routines[name].body), name


def test_brute_with_fatigue(brute, data):
    brain, host_program = brute
    brain_spec = brute_spec(brain)
    brain_spec.fatigue = True
    del brain_spec.when["if_tired"], brain_spec.when["if_stamina_low"]
    base = splice.splice(brain, host_program, brute_spec(brain))
    splice_result = splice.splice(
        brain, host_program, brain_spec, overlay=data.mhfu.species_overlay(75)
    )
    assert not [finding for finding in splice_result.findings if finding.level == "error"], (
        splice_result.findings
    )
    assert "P3_WHEN_IGNORED" not in {finding.code for finding in splice_result.findings}
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    assert built.budget.worst is not None and built.budget.worst.count <= budget.LIMIT
    tired = [
        node
        for node in p3.walk(brain.routines["base_13"].body)
        if isinstance(node, p3.Block) and node.opcode.name == "if_tired"
    ]
    assert len(tired) == 1 and brain.routines["base_13"].body[1] is tired[0]
    gauge = [
        node
        for nodes in (insert.nodes for insert in splice_result.edits.inserts.values())
        for node in ir.walk(nodes)
        if isinstance(node, ir.Block) and node.opcode.name == "if_gauge_a_low"
    ]
    assert len(gauge) == 1
    assert not any(
        node.opcode.name == "if_gauge_a_low"
        for insert in base.edits.inserts.values()
        for node in ir.walk(insert.nodes)
        if isinstance(node, ir.Block)
    )
    assert set(splice_result.routines) - set(base.routines) == {"p3_call_24", "p3_call_37"}
    assert set(base.routines) <= set(splice_result.routines)


def test_brute_with_an_own_move(brute, data, tmp_path):
    brain, host_program = brute
    brain_spec = brute_spec(brain, distinct=True)
    brain_spec.pairs["7,13"] = "slam"
    splice_result = splice.splice(brain, host_program, brain_spec, slots={"slam": 5})
    assert not [finding for finding in splice_result.findings if finding.level == "error"], (
        splice_result.findings
    )
    assert splice_result.slots == {"slam": 5} and splice_result.uses[(7, 13), "slam"] == 2
    built = build.Built.from_lift(host_program, splice_result.edits)
    assert built.ok, built.findings
    found = set()
    for label, name in splice_result.routines.items():
        got = [
            (node.args["main"], node.args["sub"])
            for node in ir.walk(splice_result.edits.routines[label])
            if isinstance(node, ir.Insn) and node.opcode.name == "enter"
        ]
        want = [
            (OWN, 5) if pair == (7, 13) else (1, pair[0] * 32 + pair[1])
            for pair in entered_pairs(brain, brain.routines[name].body)
        ]
        assert got == want, name
        if (OWN, 5) in got:
            found.add(label)
    assert found == {"p3_call_33", "p3_call_36"}
    applied = {
        routine.name: lines(routine.body)
        for routine in built.program.routines()
        if routine.name in found
    }
    assert all("enter 16 5 0" in text for text in applied.values()) and len(applied) == 2
    brain_file = brainfile.new(75)
    brain_file.put(splice_result.edits)
    path = brainfile.save(brain_file, tmp_path / "em75.toml")
    assert build.compile(brainfile.load(path), data.mhfu, 75, lift=host_program).id == built.id


def test_brute_cli(brute, data, tmp_path, capsys):
    brain, _ = brute
    brain_spec = brute_spec(brain)
    pairs = "".join(
        f'"{key}" = [{target[0]}, {target[1]}]\n' for key, target in brain_spec.pairs.items()
    )
    when = "".join(f"{name} = {str(flag).lower()}\n" for name, flag in brain_spec.when.items())
    path = tmp_path / "m.toml"
    path.write_text(
        '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'
        + f"{BRAIN}[brain.pairs]\n{pairs}[brain.when]\n{when}"
    )
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    out = tmp_path / "em75.toml"
    assert main(["splice", str(path), "--source", "-o", str(out), *games]) == 0
    text = capsys.readouterr().out
    assert "routines added" in text and "routine p3_call_11" in text and out.is_file()
    assert "info base_3: the call history is script variable 2, the first free one" in text
    assert brainfile.load(out).edits(75) is not None
    bad = tmp_path / "bad.toml"
    bad.write_text(path.read_text().partition("[brain.when]")[0])
    out.unlink()
    assert main(["splice", str(bad), "-o", str(out), *games]) == 1
    assert "P3_UNDECIDED" in capsys.readouterr().out and not Path(out).exists()


def test_brute_cli_fatigue(brute, data, tmp_path, capsys):
    brain, _ = brute
    brain_spec = brute_spec(brain)
    pairs = "".join(
        f'"{key}" = [{target[0]}, {target[1]}]\n'
        for key, target in brain_spec.pairs.items()
        if key != "7,13"
    )
    when = "".join(f"{name} = {str(flag).lower()}\n" for name, flag in brain_spec.when.items())
    path = tmp_path / "m.toml"
    path.write_text(
        '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'
        + f'{BRAIN}fatigue = true\n[brain.pairs]\n{pairs}"7,13" = "own"\n[brain.when]\n{when}'
    )
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["splice", str(path), *games]) == 0
    text = capsys.readouterr().out
    assert "own moves; stamina 400 or 600 of 1000, tired 2250 frames" in text
    assert "1 own moves" in text and "P3_FATIGUE_SHARED" in text
    ignored = [line for line in text.splitlines() if line.startswith("warning base_3:")]
    assert sum(line.endswith("[P3_WHEN_IGNORED]") for line in ignored) == 2
    assert "error" not in text


def test_brute_cli_own_moves(brute, data, tmp_path, capsys):
    brain, _ = brute
    brain_spec = brute_spec(brain)
    pairs = "".join(
        f'"{key}" = [{target[0]}, {target[1]}]\n'
        for key, target in brain_spec.pairs.items()
        if key != "7,13"
    )
    when = "".join(f"{name} = {str(flag).lower()}\n" for name, flag in brain_spec.when.items())
    path = tmp_path / "m.toml"
    path.write_text(
        '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'
        + f'[moves.slam]\nanim = 40\n{BRAIN}[brain.pairs]\n{pairs}"7,13" = "slam"\n'
        + f"[brain.when]\n{when}"
    )
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    out = tmp_path / "em75.toml"
    assert main(["splice", str(path), "-o", str(out), *games]) == 0
    assert "pair 7,13 -> own slam (slot 0)  x2" in capsys.readouterr().out
    brain_file = brainfile.load(out)
    assert brain_file.pairs == {(OWN, 0): "slam"}
    built = build.compile(brain_file, data.mhfu, 75)
    assert built.ok and "enter 16 0 0" in [
        line for routine in built.program.routines() for line in lines(routine.body)
    ]
    derived = tmp_path / "derived.toml"
    derived.write_text(path.read_text().replace('"7,13" = "slam"', '"7,13" = "own"'))
    out.unlink()
    assert main(["splice", str(derived), "-o", str(out), *games]) == 0  # derived from the donor
    assert "pair 7,13 -> own p3_7_13 (slot 0)" in capsys.readouterr().out
    assert brainfile.load(out).pairs == {(OWN, 0): "p3_7_13"}


# ---- changes to the combat tables


def randoms(donor_brain: p3.Brain) -> list[p3.Block]:
    """The donor's randoms, in order."""
    nodes = [node for routine in donor_brain.routines.values() for node in p3.walk(routine.body)]
    return [node for node in nodes if isinstance(node, p3.Block) and node.opcode.name == "random"]


def at(located: p3.Block | p3.Arm) -> str:
    name = cells.address(23, located.pc)
    assert name is not None
    return name


def set_in(
    donor_brain: p3.Brain, slots: dict[str, int] | None = None, **spec_kwargs: object
) -> tuple[build.Built, splice.Spliced]:
    """The donor in the host with what `spec_kwargs` sets in its tables, built."""
    host_program = host()
    result = splice.splice(donor_brain, host_program, spec(**spec_kwargs), None, slots)
    return build.Built.from_lift(host_program, result.edits), result


def sums(built: build.Built) -> dict[int, int]:
    """Draws of 32 by the sub of the first `enter` they come to, over the splice's randoms."""
    nodes = next(one for one in built.program.routines() if one.name == "base_3").body
    return dict(sorted(Counter(taken(nodes, roll) or 0 for roll in range(draw.DRAW)).items()))


HALVES = [case(50, enter(2, 3)), case(50, enter(2, 4))]


def test_a_cell_goes_by_the_donors_address():
    lifted = donor(base_0=blk("random", arms=HALVES))
    (pick,) = randoms(lifted)
    built, result = set_in(lifted, pairs=TWO, cells={at(pick): {"said": "x", at(pick.arms[0]): 8}})
    assert sums(built) == {2: 8, 3: 24}
    assert not built.findings and not result.findings


def test_a_cell_holds_when_the_code_before_it_changes():
    first = blk("if_enraged", head=blk("random", arms=HALVES))
    lifted = donor(base_0=f"{first} {blk('random', arms=HALVES)}")
    _, pick = randoms(lifted)
    set_ = {at(pick): {at(pick.arms[0]): 8}}
    _, whole = set_in(lifted, pairs=TWO, cells=set_)
    lifted.routines["base_0"].body.pop(0)
    _, later = set_in(lifted, pairs=TWO, cells=set_)
    (one,), (other_,) = (result.edits.cells.items() for result in (whole, later))
    assert one[0] != other_[0] and list(one[1].shares.values()) == [8]
    assert sums(set_in(lifted, pairs=TWO, cells=set_)[0]) == {2: 8, 3: 24}


def test_a_choice_pasted_twice_changes_in_both_places():
    lifted = donor(
        base_0=f"{opcode_hex('call', 1)} {opcode_hex('call_base', 1)}",
        base_1=blk("random", arms=HALVES),
        call_1=blk("random", arms=HALVES),
    )
    picks = randoms(lifted)
    set_ = {at(pick): {at(pick.arms[1]): 4} for pick in picks}
    built, _ = set_in(lifted, pairs=TWO, cells=set_)
    assert len(built.applied.shares) == 2 and not built.findings


@pytest.mark.parametrize("weights", [[4] * 16 + [9] * 4, [10] * 2 + [5] * 11 + [25]])
def test_a_cell_of_a_split_choice(weights):
    arms = [case(weight, enter(2, index)) for index, weight in enumerate(weights)]
    lifted = donor(base_0=blk("random", arms=arms))
    (pick,) = randoms(lifted)
    pairs = {f"2,{index}": (1, index) for index in range(len(weights))}
    set_ = {at(pick.arms[index]): 6 for index in (1, len(weights) - 1)}
    built, _ = set_in(lifted, pairs=pairs, cells={at(pick): set_})
    got = sums(built)
    assert got[1] == got[len(weights) - 1] == 6 and not built.applied.findings


def test_a_combo_enters_own_moves_by_name():
    lifted = donor(base_0=blk("random", arms=HALVES))
    (pick,) = randoms(lifted)
    built, result = set_in(
        lifted,
        {"slam": 5, "bite": 2},
        pairs=TWO,
        combo={"mine": ["slam", "1,9", "set_var 1 7"], "idle": ["bite"]},
        cells={at(pick): {"mine": 16}},
    )
    steps = result.edits.combos["mine"]
    assert steps == (f"{OWN},5", "1,9", "set_var 1 7")
    assert cells.named(steps, result.moves) == ("slam", "1,9", "set_var 1 7")
    with pytest.raises(EditError, match="has no name for"):
        cells.named((f"{OWN},7",), result.moves)
    assert result.slots == {"slam": 5, "bite": 2}
    assert sums(built) == {2: 8, 3: 8, 5: 16}


def test_a_situation_goes_by_the_donors_address():
    lifted = donor(base_0=blk("random", arms=HALVES))
    (pick,) = randoms(lifted)
    choice, first = at(pick), at(pick.arms[0])
    table = {"hurt": {"of": choice, "when": "switch_hp 30"}}
    built, result = set_in(
        lifted,
        pairs=TWO,
        table=table,
        cells={f"hurt/{choice}": {f"hurt/{first}": 32}, choice: {first: 8}},
    )
    assert not built.findings and not result.findings
    nodes = [node for node in built.program.nodes() if isinstance(node, ir.Block)]
    (asks,) = [node for node in nodes if node.opcode.name == "switch_hp"]
    (hurt,), (calm,) = (arm.body for arm in asks.arms)
    assert draw.weights(hurt) == [32, 0] and draw.weights(calm) == [8, 24]
    assert (hurt.origin, calm.origin) == (f"hurt/{choice}", choice)


def test_every_block_has_a_name_a_port_file_can_say():
    lifted = donor(
        base_0=blk("if_enraged", head=blk("random", arms=HALVES))
        + blk("switch_dist", arms=[case(5, enter(2, 3))])
    )
    _, result = set_in(lifted, pairs=TWO)
    made = [node for insert in result.edits.inserts.values() for node in insert.nodes]
    found = [node for node in edit.everything(made) if isinstance(node, ir.Block)]
    assert [node.opcode.name for node in found] == ["if_enraged", "random", "switch_dist"]
    assert all(refs.is_native(node.origin or "") for node in found)


def test_what_is_gone_is_told_and_changes_nothing():
    lifted = donor(base_0=blk("random", arms=HALVES))
    (pick,) = randoms(lifted)
    built, result = set_in(
        lifted,
        pairs=TWO,
        combo={"mine": ["no_such_move"]},
        cells={at(pick): {"mine": 16}, "23:00000001": {"said": "far", at(pick.arms[0]): 4}},
    )
    assert sums(built) == {2: 16, 3: 16}
    gone = [finding for finding in (*result.findings, *built.findings)]
    assert {finding.code for finding in gone} == {"CELL_GONE"} and len(gone) == 3
    assert any("far" in finding.message for finding in gone)
