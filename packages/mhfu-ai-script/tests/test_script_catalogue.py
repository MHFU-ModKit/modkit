# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import inspect
import re
import string
from collections import Counter

import mhfu_ai_script as script
import pytest
from mhfu import addresses
from mhfu.files import EM_SPECIES
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import edit, ir, lift
from mhfu_ai_script.catalogue import Confidence, Kind
from mhfu_ai_script.opcodes import (
    BY_NAME,
    END_KINDS,
    FIRST_DEEP,
    OPCODES,
    SLOTS,
    Opcode,
    Shape,
    operands,
    slot,
)
from mhfu_ai_script.testing import opcode_nodes

NAMES = [operand.name for operand in OPCODES.values()]


def layout_names(opcode: Opcode) -> set[str]:
    if opcode.shape is Shape.PLAIN:
        return {
            operand.name
            for lay in (opcode.args, *opcode.sub_layouts.values())
            for operand in operands(lay)
        }
    return {operand.name for operand in (*opcode.opener, *operands(opcode.label))}


def insn(name: str, *args: ir.Value) -> ir.Insn:
    return edit.insn(name, *args)


# ---- the table


def test_every_opcode():
    assert sorted(cat.ENTRIES) == sorted(NAMES)
    assert [entry.opcode for entry in cat.entries()] == list(OPCODES.values())
    assert cat.entry(BY_NAME["enter"]) is cat.entry("enter")


@pytest.mark.parametrize("name", NAMES)
def test_operand_names(name):
    entry = cat.entry(name)
    assert {operand.name for operand in entry.operands} == layout_names(entry.opcode)
    assert len(entry.operands) == len({operand.name for operand in entry.operands})


def test_no_layout():
    for cls in (cat.Entry, cat.OperandInfo, cat.EndKind, cat.Field):
        names = {operand.name for operand in dataclasses.fields(cls)}
        assert not names & {"args", "layout", "length", "lengths", "size"}, cls
    assert not re.search(r"\.lengths\b|length_of|\.size\b", inspect.getsource(cat))
    nodes = opcode_nodes(BY_NAME["set_target"])
    assert [[operand.name for operand in cat.operands(node)] for node in nodes] == [
        ["kind", "a", "b"],
        ["kind", "a", "section"],
    ]


@pytest.mark.parametrize("name", NAMES)
def test_wording(name):
    entry = cat.entry(name)
    assert (
        entry.title and entry.group and entry.meaning and isinstance(entry.confidence, Confidence)
    )
    for operand in entry.operands:
        assert operand.label and operand.meaning
        assert (operand.fmt is cat.Fmt.WORD) == (operand.words is not None)
    slots = {field_name for _, field_name, *_ in string.Formatter().parse(entry.text) if field_name}
    pair = {"pair"} if {"main", "sub"} <= layout_names(entry.opcode) else set()
    assert slots <= layout_names(entry.opcode) | pair, name
    assert bool(entry.case) == (
        entry.opcode.shape is Shape.SWITCH and entry.opcode.name != "switch_zone_relation"
    )
    for node in opcode_nodes(entry.opcode):
        assert cat.kind_of(node) is entry.kind and cat.confidence(node) in Confidence
        assert cat.summary(node) and "{" not in cat.summary(node)
        assert cat.title(node)
        for operand_field in cat.operands(node):
            assert operand_field.text and operand_field.label and operand_field.meaning
        if isinstance(node, ir.Block):
            node_ports = cat.ports(node)
            assert len(node_ports.arms) == len(node.arms) and all(node_ports.arms)
            for arm in node.arms:
                assert [operand.name for operand in cat.arm_operands(node, arm)] == [
                    operand.name for operand in operands(node.opcode.layout(arm.sub))
                ]


def test_kinds():
    names_by_kind: dict[Kind, set[str]] = {kind_member: set() for kind_member in Kind}
    for entry in cat.entries():
        names_by_kind[entry.kind].add(entry.name)
    assert names_by_kind[Kind.MOVE] == {"enter"}
    assert names_by_kind[Kind.PICK] == {"random", "random_shifted"}
    assert names_by_kind[Kind.CALL] == {
        "call_deep",
        "call_ret",
        "call",
        "walk",
        "call_spot",
        "route_run",
    }
    assert names_by_kind[Kind.JUMP] == {"goto", "goto_base"}
    assert names_by_kind[Kind.END] == {"end"}
    assert names_by_kind[Kind.REPEAT] == {"repeat"}
    assert names_by_kind[Kind.VAR] == {"set_var", "reset_var", "clear_counters"}
    assert names_by_kind[Kind.TARGET] >= {
        "set_target",
        "target_remembered",
        "pick_target",
        "pick_target_role",
    }
    assert all(
        name == "set_target" or name.startswith(("target_", "pick_target"))
        for name in names_by_kind[Kind.TARGET]
    )
    shapes = {
        Kind.CONDITION: {Shape.IF_ELSE},
        Kind.SWITCH: {Shape.SWITCH, Shape.BUCKET, Shape.ZONE},
    }
    for kind, want in shapes.items():
        assert {BY_NAME[name].shape for name in names_by_kind[kind]} == want
    assert {name for name in NAMES if BY_NAME[name].shape in {Shape.IF_ELSE, Shape.SWITCH}} <= (
        names_by_kind[Kind.CONDITION] | names_by_kind[Kind.SWITCH]
    )
    assert cat.kind_of(BY_NAME["enter"]) is Kind.MOVE
    assert cat.kind_of(insn("rng_step")) is Kind.OPERATION and names_by_kind[Kind.OPERATION] >= {
        "rng_step",
        "wait",
        "face",
    }
    assert [entry.name for entry in cat.entries(Kind.JUMP)] == ["goto_base", "goto"]


def test_pickers():
    for kind in (Kind.CONDITION, Kind.SWITCH):
        titles = [entry.title for entry in cat.entries(kind)]
        assert len(titles) == len(set(titles)), kind
    assert len(cat.entries(Kind.CONDITION)) == sum(
        opcode.shape is Shape.IF_ELSE for opcode in OPCODES.values()
    )
    assert {entry.group for entry in cat.entries(Kind.CONDITION)} >= {
        "Hunter",
        "Distance",
        "Angle",
        "State",
    }


def test_confidence():
    assert cat.entry("if_aware").confidence is Confidence.HIGH
    assert cat.entry("if_goal_elsewhere").confidence is Confidence.MEDIUM
    assert cat.entry("if_hunter_special").confidence is Confidence.LOW
    assert Confidence.LOW < Confidence.MEDIUM < Confidence.HIGH
    assert Confidence.MEDIUM.label == "medium"
    assert cat.confidence(insn("end", 0)) is Confidence.HIGH
    assert cat.confidence(insn("end", 0xFE)) is Confidence.LOW
    assert cat.confidence(insn("end", 0x77)) is Confidence.HIGH


# ---- operands


def test_values():
    def text(node, name):
        return next(operand.text for operand in cat.operands(node) if operand.name == name)

    assert text(edit.if_("if_dist_flat", 5, then=[]), "dist") == "500 units"
    assert text(insn("face", 64), "yaw") == "90 deg (64/256)"
    assert text(insn("call_spot", 0xFFFF, 10), "section") == "any area"
    assert text(insn("call_spot", 40, 10), "radius") == "100 units"
    assert text(insn("set_target", 3, 0, 112), "section") == "st112"
    assert text(insn("set_target", 3, 0, 99), "section") == "Snowy area 1"
    assert text(insn("set_target", 3, 0, 112), "kind") == "3 (area)"
    assert text(insn("set_target", 6, 0, 1), "kind") == "6"
    assert text(insn("set_combat", 0), "on") == "0 (leave)"
    assert text(insn("refill_gauge_a", 0), "apply") == "apply"
    assert text(insn("refill_gauge_a", 1), "apply") == "no-op"
    assert text(edit.if_("if_off_facing", 30, then=[]), "deg") == "30 deg"
    assert text(insn("end", 0xFC), "kind") == "Notice done"
    assert text(insn("end", 0x77), "kind") == "Ignored (119)"
    assert text(insn("call_deep", 3, 7), "routine") == "deep3[7]"
    assert text(insn("call", 2), "routine") == "call[2]"
    assert text(insn("goto", 4), "routine") == "base[4]"
    assert text(insn("walk", 1, 3, 5, 0, 1), "stages") == "walk[5]"
    assert text(insn("route_arm", 2, 4, 0, 0), "list") == "stages[2]"
    assert text(insn("call", ir.Sym("spin")), "routine") == "@spin"
    assert text(insn("pick_target_role", 0x30), "mask") == "0x30"


def test_value_says():
    def said(node, name):
        field = next(field for field in cat.operands(node) if field.name == name)
        return field.text, field.says

    assert said(edit.if_("if_dist_flat", 5, then=[]), "dist") == ("500 units", True)
    assert said(insn("face", 64), "yaw") == ("90 deg (64/256)", True)
    assert said(insn("call_spot", 40, 10), "radius") == ("100 units", True)
    assert said(insn("call_spot", 0xFFFF, 10), "section") == ("any area", True)
    assert said(insn("set_target", 3, 0, 99), "section") == ("Snowy area 1", True)
    assert said(insn("set_target", 3, 0, 112), "kind") == ("3 (area)", True)
    assert said(insn("set_target", 6, 0, 1), "kind") == ("6", False)
    assert said(insn("pick_target_role", 0x30), "mask") == ("0x30", False)
    assert said(insn("refill_gauge_a", 0), "apply") == ("apply", True)
    assert said(insn("refill_gauge_a", 1), "apply") == ("no-op", True)
    assert said(edit.if_("if_off_facing", 30, then=[]), "deg") == ("30 deg", True)
    assert said(insn("end", 0xFC), "kind") == ("Notice done", True)
    assert said(insn("end", 0x77), "kind") == ("Ignored (119)", True)
    assert said(insn("call", ir.Sym("spin")), "routine") == ("@spin", False)
    assert said(insn("call", 2), "routine") == ("call[2]", False)
    assert said(insn("set_var", 10, 1), "var")[1] is True
    assert said(insn("set_var", 0, 1), "var")[1] is True
    assert said(insn("set_var", 1, 1), "var")[1] is False
    assert said(insn("set_var", 11, 1), "var")[1] is False


@pytest.mark.parametrize(
    ("weight", "text"), [(0, "never"), (16, "16/32"), (254, "254/32"), (255, "always")]
)
def test_weight_text(weight, text):
    block = edit.random([(16, []), (16, [])])
    block.arms[0].args["weight"] = weight
    (field,) = cat.arm_operands(block, block.arms[0])
    assert (field.text, field.says) == (text, True)


def test_summary():
    pairs = cat.Words({(3, 27): "Roar"})
    assert cat.summary(insn("enter", 3, 27, 0)) == "Move (3, 27)"
    assert cat.summary(insn("enter", 3, 27, 0), pairs) == "Move (3, 27) Roar"
    assert cat.summary(insn("enter", 2, 1, 0), pairs) == "Move (2, 1)"
    assert cat.summary(insn("enter", addresses.OWN_MOVE_MAIN, 3, 0)) == "Move (own 3)"
    assert cat.summary(insn("enter", ir.Sym("a"), ir.Sym("b"), 0)) == "Move (@a, @b)"
    assert cat.summary(insn("set_var", 4, 1)) == "var 4 = 1"
    assert cat.summary(insn("call_deep", 3, 7)) == "Call deep3[7]"
    assert cat.summary(insn("end", 0)) == "End: Restart"
    assert cat.summary(insn("set_target", 3, 0, 112)) == (
        "Set target: Kind 3 (area), A 0, Area st112"
    )
    assert cat.summary(insn("clear_counters")) == "Clear counters"
    block = edit.if_("if_in_pair", 0, 18, then=[])
    assert cat.summary(block, pairs) == "Own move is (0, 18)"
    assert cat.summary(edit.if_("if_dist_flat", 5, then=[])) == "Within 500 units (flat)"


# ---- blocks


def test_if_ports():
    both = edit.if_("if_aware", then=[insn("wait", 1)], else_=[])
    assert cat.ports(both) == cat.Ports("then", ("else",))
    assert cat.ports(edit.if_("if_aware", then=[])) == cat.Ports("then", ())
    assert cat.ports(edit.repeat(3, [])) == cat.Ports("body", ())
    assert cat.summary(edit.repeat(3, [])) == "Repeat 3 times"


def test_switch_ports():
    health_switch = edit.switch("switch_hp", cases=[(50, []), (75, [])], default=[])
    assert cat.ports(health_switch) == cat.Ports(
        None, ("HP below 50 %", "HP below 75 %", "otherwise")
    )
    sec = edit.switch("switch_section", cases=[(98, []), (0xFFFF, [])])
    assert cat.ports(sec).arms == ("Snowy base camp", "any area")
    dist = edit.switch("switch_dist", cases=[(10, [])])
    assert cat.ports(dist).arms == ("within 1000 units",)
    yaw = edit.switch("switch_yaw", cases=[(64, [])])
    assert cat.ports(yaw).arms == ("up to 90 deg (64/256)",)
    assert cat.title(health_switch) == "HP percent" and cat.kind_of(health_switch) is Kind.SWITCH


def test_bucket_and_zone_ports():
    bucket = edit.switch("switch_range", cases=[([],), ([],), ([],)])
    assert cat.ports(bucket).arms == ("range 1", "range 2", "beyond")
    words = cat.Words(ranges={1: "melee", 5: "out"}, limits=((450.0, -1.0, 2700.0, 5000.0),) * 2)
    assert cat.ports(bucket, words).arms == ("melee \u2264 450", "skipped", "out beyond -1")[:2] + (
        "out beyond",
    )
    zone = edit.switch("switch_zone_relation", cases=[([],), ([],), ([],)])
    assert cat.ports(zone).arms == ("relation 1", "relation 2", "relation 3")


@pytest.mark.parametrize(
    ("weights", "want"),
    [
        ([8, 24], (8, 24)),
        ([8, 8], (8, 24)),
        ([16, 16], (16, 16)),
        ([0, 32], (0, 32)),
        ([0, 255], (0, 32)),
        ([8, 255, 8], (8, 24, 0)),
        ([255], (32,)),
        ([40, 0], (32, 0)),
    ],
)
def test_shares(weights, want):
    assert cat.shares(weights) == want
    assert sum(want) == 32


def test_pick_ports():
    body = [insn("wait", 1)]
    pick = edit.random([(8, body), (8, body), (16, body)])
    assert cat.chance(pick) is None and cat.title(pick) == "Pick one"
    assert cat.ports(pick).arms == ("8/32", "8/32", "16/32")
    random_node = edit.random([(8, body)])
    assert cat.chance(random_node) == cat.Chance(0, 8)
    assert cat.title(random_node) == "Chance 8/32"
    assert cat.ports(random_node) == cat.Ports(None, ("8/32", "otherwise"))
    lead = ir.Block(
        BY_NAME["random"], {}, [], [ir.Arm(1, {"weight": 24}, []), ir.Arm(1, {"weight": 8}, body)]
    )
    assert cat.chance(lead) == cat.Chance(1, 8)
    assert cat.ports(lead).arms == ("otherwise", "8/32")
    shifted = edit.random([(5, body)], shift=5)
    assert cat.chance(shifted) == cat.Chance(0, 5) and cat.title(shifted) == "Chance 5/32"
    both = edit.random([(16, body), (16, body)])
    assert cat.chance(both) is None
    empty = edit.random([(16, [])])
    assert cat.chance(empty) is None
    never = edit.random([(0, body), (32, [])])
    assert cat.ports(never).arms == ("never", "otherwise")
    assert (
        cat.confidence(random_node) is Confidence.HIGH
        and cat.confidence(shifted) is Confidence.MEDIUM
    )


def test_steps_draw():
    assert cat.steps_draw(insn("rng_step")) and cat.steps_draw(insn("rng_step2"))
    assert not cat.steps_draw(insn("wait", 1)) and not cat.steps_draw(edit.random([(8, [])]))
    assert cat.title(insn("rng_step2")) == "Step the draw"


# ---- the header


def test_end_kinds():
    assert set(cat.END_KIND_INFO) == set(END_KINDS)
    for code, kind_info in cat.END_KIND_INFO.items():
        assert (
            kind_info.code == code
            and kind_info.name == END_KINDS[code]
            and kind_info.title
            and kind_info.meaning
        )
        if kind_info.name.startswith("int_0x"):
            assert kind_info.closes == int(kind_info.name[4:], 16)
    assert cat.end_kind(0xFC).closes == 0x20 and cat.end_kind(0xF7).closes == 0
    assert cat.end_kind(0x77).title == "Ignored (119)" and cat.end_kind(0x77).name == "119"
    assert {kind_info.closes for kind_info in cat.END_KIND_INFO.values()} - {0} == set(
        cat.INTERRUPTS
    )


def test_interrupts():
    assert list(cat.INTERRUPTS) == [0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x02]
    assert {interrupt.list_name for interrupt in cat.INTERRUPTS.values()} == {
        slot_entry.name for slot_entry in SLOTS if slot_entry.interrupt
    }
    for bit, interrupt in cat.INTERRUPTS.items():
        assert (
            interrupt.bit == bit
            and slot(
                next(
                    field
                    for field, slot_entry in enumerate(SLOTS)
                    if slot_entry.name == interrupt.list_name
                )
            ).interrupt
            == bit
        )
        assert interrupt.title and interrupt.entry and interrupt.meaning
        end = cat.end_of(bit)
        assert end is not None and end.closes == bit
    assert (
        cat.interrupt(0x20).entry == "On notice"
        and cat.interrupt(0x20).confidence is Confidence.HIGH
    )
    assert (
        cat.interrupt(0x08).entry == "On enrage"
        and cat.interrupt(0x08).confidence is Confidence.HIGH
    )
    assert cat.interrupt(0x10).confidence is Confidence.LOW
    assert cat.interrupt(0x02).confidence is Confidence.LOW
    assert cat.interrupt(0x40).confidence is Confidence.LOW
    assert "empty" in cat.interrupt(0x04).meaning
    assert cat.end_of(0x20).name == "notice"  # type: ignore[union-attr]
    assert cat.end_of(0x01) is None


def test_lists():
    for field, slot_entry in enumerate(SLOTS):
        info = cat.list_info(field)
        assert info.name == slot_entry.name and cat.list_info(slot_entry.name) == info
        assert info.group and info.title and info.meaning
        assert info.group in cat.GROUPS
        assert (info.group == "Events") == bool(slot_entry.interrupt)
        assert (info.group == "Data") == (slot_entry.kind == "data")
    assert cat.list_info("base").title == "Base routines"
    assert cat.list_info("base").group == "Decisions"
    assert cat.list_info("ret").title == "Calls with return"
    assert cat.list_info("loop").group == "Loops"
    assert cat.list_info("walk").group == "Routes"
    assert cat.list_info("int_0x20").title == "On notice"
    deep = cat.list_info(FIRST_DEEP + 3)
    assert (deep.name, deep.group, deep.title) == ("deep3", "Deep calls", "Deep calls 3")
    assert cat.list_info("deep3") == deep
    assert deep.group in cat.GROUPS


def test_entry_points():
    pts = {
        entry_point.title: (entry_point.list_name, entry_point.index)
        for entry_point in cat.ENTRY_POINTS
    }
    assert pts["Top"] == ("base", 0)
    assert pts["On notice"] == ("int_0x20", 0) and pts["On enrage"] == ("int_0x08", 0)
    assert len(cat.ENTRY_POINTS) == 1 + len(cat.INTERRUPTS)
    top = cat.entry_point("base", 0)
    assert top is not None and top.title == "Top" and top.confidence is Confidence.HIGH
    assert cat.entry_point("base", 1) is None and cat.entry_point("call", 0) is None
    notice = cat.entry_point("int_0x20", 0)
    assert notice is not None and notice.title == "On notice"


# ---- the game


@pytest.fixture(scope="module")
def progs(game):
    """Every species row of every overlay, lifted."""
    out: dict[int, ir.Program] = {}
    for species in EM_SPECIES:
        out.update(lift.lift_all(script.Scripts(game, species)))
    return out


def test_game_nodes(progs):
    assert len(progs) == 42
    used: Counter[Kind] = Counter()
    for program in progs.values():
        for routine in program.routines():
            todo = list(routine.body)
            while todo:
                node = todo.pop()
                used[cat.kind_of(node)] += 1
                assert cat.title(node) and cat.confidence(node) in Confidence
                assert cat.summary(node) and "{" not in cat.summary(node)
                for operand in cat.operands(node):
                    assert operand.text
                if isinstance(node, ir.Block):
                    node_ports = cat.ports(node)
                    assert len(node_ports.arms) == len(node.arms) and all(node_ports.arms)
                    assert (node_ports.head is not None) == (
                        node.opcode.shape in {Shape.IF_ELSE, Shape.REPEAT}
                    )
                    for arm in node.arms:
                        assert all(operand.text for operand in cat.arm_operands(node, arm))
                        todo += arm.body
                    todo += node.head
    assert used.keys() == set(Kind)
    assert used[Kind.MOVE] > 0 and used[Kind.PICK] > 0 and used[Kind.END] > 0


def test_game_ops(progs):
    ops = {
        node.opcode.name
        for program in progs.values()
        for node in program.nodes()
        if isinstance(node, ir.Insn | ir.Block)
    }
    assert ops <= set(cat.ENTRIES) and len(ops) > 100
    for program in progs.values():
        for node in program.nodes():
            if isinstance(node, ir.Block) and node.opcode.shape is Shape.RANDOM:
                weights = [arm.args["weight"] for arm in node.arms]
                assert cat.shares(weights) == tuple(weights) and cat.chance(node) is None
    for program in progs.values():
        for header in program.headers():
            for field in range(len(header.fields)):
                assert cat.list_info(field).group


# ---- words


def test_words():
    words = cat.Words(vars={4: "in_hunt_area"}, maps={141: (3,), 149: (3,), 99: (11, 12)})
    assert [words.var(variable) for variable in (4, 3, 0, 10)] == [
        "in_hunt_area",
        "var 3",
        "every variable",
        "the destination",
    ]
    assert (
        words.area(141) == "st141"
        and words.area(99) == "Snowy area 1"
        and words.area(0xFFFF) == "any area"
    )
    assert (
        words.where([141, 149]) == "Map 3"
        and words.where([141, 99]) == ""
        and words.where([7]) == ""
    )
    assert cat.summary(insn("set_var", 4, 1), words) == "in_hunt_area = 1"
    assert cat.summary(edit.if_("if_var", 4, 1, then=[]), words) == "in_hunt_area is 1"
    sec = edit.switch("switch_section", cases=[(141, []), (149, [])])
    assert cat.summary(sec, words) == "Own area: Map 3"
    maps = edit.switch("switch_area", cases=[(11, []), (3, [])])
    assert cat.ports(maps).arms == ("Snowy Mountains (day)", "Map 3")


def test_gloss():
    words = cat.Words(vars={4: "in_hunt_area"}, maps={141: (3,)}, limits=((450.0,) * 4,) * 2)
    assert cat.gloss(insn("set_var", 4, 1), words) == "in_hunt_area = 1"
    assert cat.gloss(insn("set_var", 3, 1), words) == ""  # the line says it all
    assert cat.gloss(insn("wait", 30), words) == ""
    assert cat.gloss(insn("enter", 3, 0, 0), words) == ""  # what it plays is the caller's
    assert cat.gloss(insn("end", 2), words) == "Return from deep call"
    assert cat.gloss(insn("end", 1), words) == ""  # `end return` says it
    sec = edit.switch("switch_section", cases=[(141, [])], default=[])
    assert cat.gloss(sec, words) == "Map 3"
    assert [cat.gloss(arm, words, sec) for arm in sec.arms] == ["st141", ""]
    bucket = edit.switch("switch_range", cases=[([],), ([],)])
    assert [cat.gloss(arm, words, bucket) for arm in bucket.arms] == ["≤ 450", "beyond 450"]
    pick = ir.Block(
        BY_NAME["random"], {}, [], [ir.Arm(1, {"weight": weight}, []) for weight in (8, 255)]
    )
    assert [cat.gloss(arm, words, pick) for arm in pick.arms] == ["", "24/32"]  # 255 takes the rest


def test_hint():
    def routine(*body):
        return ir.Routine("r", list(body))

    words = cat.Words(maps={141: (3,)})
    assert cat.hint(routine(insn("end", 1))) == "does nothing"
    assert cat.hint(routine(insn("enter", 3, 0, 0), insn("end", 1))) == "plays (3, 0)"
    sec = edit.switch("switch_section", cases=[(141, [insn("enter", 0, 1, 0)])])
    assert cat.hint(routine(sec, insn("end", 1)), words) == "by own area in Map 3 · plays (0, 1)"
    pick = edit.random([(16, [insn("enter", 0, 1, 0)]), (16, [insn("enter", 0, 2, 0)])])
    assert cat.hint(routine(pick)) == "picks 1 of 2 · plays (0, 1), (0, 2)"
    walk = insn("walk", 1, 3, 5, 0, 1)
    assert cat.hint(routine(walk, insn("end", 2))) == "walks a route"
    latch = edit.if_("if_latch", then=[insn("enter", 0, 1, 0)])
    assert cat.hint(routine(latch)) == "if Latch set · plays (0, 1)"
    assert cat.hint(routine(*[insn("enter", 0, sub, 0) for sub in (1, 2, 3)])) == "plays 3 moves"
    assert cat.hint(routine(edit.repeat(3, [insn("wait", 1)]))) == "repeat 3 times"
    assert cat.hint(routine(insn("nop"), insn("nop2"), insn("end", 1))) == "does nothing"
    assert cat.hint(routine(insn("nop"), insn("wait", 30))) == "Wait 30"  # no block, no move
    assert cat.hint(routine(edit.switch("switch_species", cases=[(1, [])]))) == "by species"
    assert cat.hint(routine(insn("walk", 1, 3, 5, 0, 1), insn("enter", 0, 1, 0))) == "plays (0, 1)"
