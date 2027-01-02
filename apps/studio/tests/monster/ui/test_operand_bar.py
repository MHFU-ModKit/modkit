# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The operand bar over the same small script as the graph pane's tests, built by the real
workspace: what each kind of node offers, that an edit is one undo step, and that a refusal says
why and puts the control back."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mhfu.em.intel import SpeciesIntel
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import edit, ir
from mhfu_ai_script.build import Built
from mhfu_ai_script.testing import native, program_of
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.panels import operand_bar
from mhfu_studio.monster.panels.operand_bar import NO_FILE, NO_NODE, OperandBar
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import Clock
from mhfu_studio.ui import kit
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QSpinBox

from ..conftest import end, enter
from ..test_workspace_brain import settle
from .test_brain_graph import (  # noqa: F401  (`_isolated` is autouse here too)
    ROW,
    _isolated,
    big_id,
    built,
    call_id,
    hub_id,
    node_of,
    pick_id,
    rich,
)


class Bench:
    """A workspace over `rich()`, a studio and a bar that syncs as the window would."""

    def __init__(self, qtbot: Any, workspace: MonsterWorkspace, clock: Clock) -> None:
        self.workspace, self.clock = workspace, clock
        self.studio = Studio([workspace])
        self.bar = OperandBar(workspace, self.studio)
        self.studio.listen(self.bar.sync)
        qtbot.addWidget(self.bar)
        self.bar.resize(1300, 60)
        self.bar.show()
        qtbot.waitExposed(self.bar)
        self.program = rich()
        settle(workspace, clock)

    def show(self, ref: str | None) -> None:
        self.bar.show_node(ROW, ref)

    def settle(self) -> None:
        settle(self.workspace, self.clock)
        self.bar.sync()

    def combo(self, name: str) -> QComboBox:
        box = self.bar.fields[name]
        assert isinstance(box, QComboBox)
        return box

    def spin(self, name: str) -> QSpinBox:
        box = self.bar.fields[name]
        assert isinstance(box, QSpinBox)
        return box

    def pick(self, name: str, index: int) -> None:
        """The user picks entry `index` of a combo."""
        box = self.combo(name)
        box.setCurrentIndex(index)
        box.activated.emit(index)

    def undone(self) -> None:
        doc = self.workspace.species_doc
        assert doc is not None and doc.dirty
        self.studio.undo()
        assert not doc.dirty and not doc.can_undo()
        self.settle()


@pytest.fixture
def bench(
    qtbot: Any, tmp_path: Path, synthetic_pac: bytes, intel75: SpeciesIntel
) -> Iterator[Bench]:
    workspace, clock = built(tmp_path, synthetic_pac, intel75)
    yield Bench(qtbot, workspace, clock)
    workspace.close()


def switch_arm(program: ir.Program) -> str:
    switch = node_of(program, "base_1", lambda node: isinstance(node, ir.Block))
    block = program.item("base_1")
    assert isinstance(block, ir.Routine)
    return next(arm.id for node in ir.walk(block.body) if node.id == switch for arm in node.arms)  # type: ignore[union-attr]


# ---- an enter -------------------------------------------------------------------------------- #


def test_an_enter_offers_its_pair_with_the_names_the_intel_gives(bench: Bench) -> None:
    bench.show(hub_id(bench.program))
    labels = bench.workspace.brain_pairs()
    assert labels  # the intel names the pairs it knows
    box = bench.combo("pair")
    texts = [box.itemText(index) for index in range(box.count())]
    assert texts[0] == cat.pair_text(3, 0, labels)  # the current one first
    assert texts[1:] == [cat.pair_text(*pair, labels) for pair in sorted(labels) if pair != (3, 0)]
    assert all(
        labels[pair] in text
        for pair, text in zip(sorted(labels), texts[1:], strict=False)
        if labels[pair]
    )
    assert bench.bar.title.text() == "Move"
    assert (bench.spin("main").value(), bench.spin("sub").value()) == (3, 0)


def test_picking_a_pair_is_one_undo_step(bench: Bench) -> None:
    hub = hub_id(bench.program)
    bench.show(hub)
    box = bench.combo("pair")
    other = next(pair for pair in bench.workspace.brain_pairs() if pair != (3, 0))
    index = next(
        position
        for position, pair in enumerate(bench.workspace.brain_bar(ROW, hub).pairs)
        if pair.value == other
    )  # type: ignore[union-attr]
    bench.pick("pair", index)
    assert bench.studio.message == "Set move"
    bar = bench.workspace.brain_bar(ROW, hub)
    assert bar is not None and box.currentIndex() == index  # the pick stays while it builds
    bench.settle()
    new = bench.combo("pair")
    assert new.currentIndex() == 0 and new.itemText(0) == cat.pair_text(
        *other, bench.workspace.brain_pairs()
    )
    assert (bench.spin("main").value(), bench.spin("sub").value()) == other
    bench.undone()
    assert bench.combo("pair").itemText(0) == cat.pair_text(3, 0, bench.workspace.brain_pairs())


def test_the_numbers_set_any_pair(bench: Bench) -> None:
    hub = hub_id(bench.program)
    bench.show(hub)
    bench.spin("sub").setValue(9)
    assert bench.studio.message == "Set move"
    bench.settle()
    assert (bench.spin("main").value(), bench.spin("sub").value()) == (3, 9)
    assert bench.combo("pair").itemText(0) == cat.pair_text(3, 9, bench.workspace.brain_pairs())
    bench.undone()


# ---- a call, a case, an op ------------------------------------------------------------------- #


def test_a_call_offers_the_routines_of_its_list(bench: Bench) -> None:
    call = call_id(bench.program)
    bench.show(call)
    box = bench.combo("routine")
    assert [box.itemText(index) for index in range(box.count())] == ["0  call_0", "1  empty"]
    assert box.currentIndex() == 0
    bench.pick("routine", 1)
    assert bench.studio.message == "Set Routine"
    bench.settle()
    assert bench.combo("routine").currentText() == "1  empty"
    bench.undone()
    assert bench.combo("routine").currentText() == "0  call_0"


def test_a_case_value_is_a_number_or_a_name(bench: Bench) -> None:
    arm = switch_arm(bench.program)
    bench.show(arm)
    assert bench.bar.title.text().endswith("arm")
    box = bench.combo("section")
    assert box.currentText() == "0  st000" and box.findText("any area") >= 0
    box.lineEdit().setText("7")  # type: ignore[union-attr]
    box.lineEdit().editingFinished.emit()  # type: ignore[union-attr]
    bench.settle()
    assert bench.combo("section").currentText() == "7  st007"
    bar = bench.workspace.brain_bar(ROW, arm)
    assert bar is not None and bar.control("section").value == 7
    bench.undone()
    bench.pick("section", bench.combo("section").findText("any area"))
    bench.settle()
    assert bench.combo("section").currentText() == "any area"
    bench.undone()


def test_a_value_that_is_neither_is_refused_in_words(bench: Bench) -> None:
    bench.show(switch_arm(bench.program))
    box = bench.combo("section")
    for text in ("seven", "70000", "-1"):
        box.lineEdit().setText(text)  # type: ignore[union-attr]
        box.lineEdit().editingFinished.emit()  # type: ignore[union-attr]
        assert "is not a name or a number from 0 to 65535" in bench.bar.note.text()
        assert bench.combo("section").currentText() == "0  st000"  # put back
        box = bench.combo("section")
    doc = bench.workspace.species_doc
    assert doc is not None and not doc.dirty


def test_an_op_swaps_for_one_that_keeps_its_operands(bench: Bench) -> None:
    big = big_id(bench.program)
    bench.show(big)
    bar = bench.workspace.brain_bar(ROW, big)
    assert bar is not None and bar.swaps
    box = bench.combo("swap")
    assert box.count() == len(bar.swaps) + 1 and box.currentIndex() == 0
    assert box.itemData(1, 3) == bar.swaps[0].meaning  # the tip of each is what it means
    bench.pick("swap", 1)
    bench.settle()
    after = bench.workspace.brain_bar(ROW, big)
    assert after is not None and after.title == bar.swaps[0].title != bar.title
    assert bench.bar.title.text() == after.title
    bench.undone()


# ---- a pick ---------------------------------------------------------------------------------- #


def test_a_pick_shows_its_weights(bench: Bench) -> None:
    bench.show(pick_id(bench.program))
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]
    assert isinstance(bench.bar.fields["shares_back"], QPushButton)


def test_a_weight_moves_the_others_and_is_one_step(bench: Bench) -> None:
    pick = pick_id(bench.program)
    bench.show(pick)
    bench.bar.weights[0].setValue(16)
    assert bench.studio.message == "Set a share"
    assert [weight.value() for weight in bench.bar.weights] == [16, 16, 8]  # until it is built
    bench.settle()
    assert [weight.value() for weight in bench.bar.weights] == [16, 11, 5]
    box = bench.workspace.brain_view(ROW)
    assert box is not None
    bench.undone()
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]


def test_what_was_set_stays_until_it_goes_back(bench: Bench) -> None:
    bench.show(pick_id(bench.program))
    for at, draws in ((0, 16), (1, 10)):
        bench.bar.weights[at].setValue(draws)
        bench.settle()
    assert [weight.value() for weight in bench.bar.weights] == [16, 10, 6]
    bench.bar.weights[2].setValue(7)  # with the other two set, 6 is all there is
    assert "33 of 32" in bench.bar.note.text()
    bench.bar.fields["shares_back"].click()  # type: ignore[attr-defined]
    bench.settle()
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]


def test_a_pick_says_on_how_many_kinds_of_map_it_stands(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def said() -> list[str]:
        bench.show(pick_id(bench.program))
        return [
            one.text() for one in bench.bar.findChildren(QLabel) if "kinds of map" in one.text()
        ]

    assert said() == []
    monkeypatch.setattr(operand_bar.combat_edit, "on_other_maps", lambda program, pick: [1, 2])
    bench.bar._programs = operand_bar._Programs()
    bench.show(None)
    assert said() == ["and on 2 more kinds of map"]


def test_an_arm_of_a_pick_shows_the_picks_weights_too(bench: Bench) -> None:
    box = bench.workspace.brain_projection(ROW)
    assert box is not None
    pick = pick_id(bench.program)
    arm = next(
        port.arm
        for port in bench.workspace.brain_routine_graph(ROW, "base_0").nodes[pick].ports  # type: ignore[union-attr]
    )
    bench.show(arm)
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]
    assert "weight" not in bench.bar.fields  # one weight cannot move alone


def test_a_pick_inside_another_splits_its_part_of_the_draw() -> None:
    inner = edit.random([(4, [enter(1, 1)]), (28, [enter(1, 2)])])
    outer = edit.random([(8, [enter(1, 0)]), (24, [inner])])
    program = native(program_of({"base_0": [outer, end()]}, row=ROW))
    made = cast(Built, SimpleNamespace(program=program))
    whole, part = (operand_bar._Programs().pick(made, block.id) for block in (outer, inner))
    leaves = (inner.arms[0].id, inner.arms[1].id)
    assert whole == operand_bar.Pick(outer.id, (((outer.arms[0].id,), 8), (leaves, 24)))
    assert part is not None and part.column == outer.id
    assert [branches for branches, _ in part.arms] == [(leaf,) for leaf in leaves]
    assert sum(share for _, share in part.arms) == 24


# ---- refusal and the empty bar --------------------------------------------------------------- #


def test_a_refusal_says_why_and_puts_the_control_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = hub_id(bench.program)
    bench.show(hub)
    asked: list[str] = []

    def refuse(gesture: brain_edit.Gesture, row: int | None = None) -> bool:
        asked.append(gesture.label)
        bench.workspace.message = "Set move: not now"
        return False

    monkeypatch.setattr(bench.workspace, "edit_brain", refuse)
    bench.spin("sub").setValue(9)
    assert asked == ["Set move"]
    assert bench.spin("sub").value() == 0  # back to what the build says
    assert bench.bar.note.text() == "Set move: not now" and bench.bar.note.level == "warning"
    assert bench.studio.message == "Set move: not now"
    bench.show(hub)  # looking again clears it
    assert bench.bar.note.text() == "" and bench.bar.note.level is None


def test_a_gesture_the_model_refuses_leaves_the_file_alone(bench: Bench) -> None:
    pick = pick_id(bench.program)
    bench.show(pick)
    doc = bench.workspace.species_doc
    assert doc is not None
    bench.bar.weights[0].setValue(8)  # the weight it has: nothing to do
    assert not doc.dirty and bench.bar.note.text() == ""
    bench.bar._apply(brain_edit.set_share(pick, pick, ["75:00000001"], 4))
    assert not doc.dirty and "gone" in bench.bar.note.text()
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]


def test_a_refused_weight_leaves_the_spins_as_they_were(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.show(pick_id(bench.program))
    monkeypatch.setattr(bench.workspace, "edit_brain", lambda game, row=None: False)
    bench.bar.weights[0].setValue(16)
    assert [weight.value() for weight in bench.bar.weights] == [8, 16, 8]


def test_before_any_node_the_note_reads_the_workspace(bench: Bench) -> None:
    bench.bar.sync()  # the panel shows a scope (Follow's) before any node is picked
    assert bench.bar.note.text() == NO_NODE


def test_there_is_nothing_to_edit_without_a_node_or_a_file(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.show(None)
    assert bench.bar.note.text() == NO_NODE and bench.bar.fields == {}
    bench.show("not-a-node")
    assert bench.bar.note.text() == NO_NODE
    monkeypatch.setattr(bench.workspace, "brain_editable", lambda row: False)
    bench.show(hub_id(bench.program) + "x")
    assert bench.bar.note.text() == NO_FILE
    bench.show(hub_id(bench.program))
    assert "pair" in bench.bar.fields  # a bar the workspace gives is shown


# ---- sync ------------------------------------------------------------------------------------ #


def test_a_sync_that_changes_nothing_keeps_the_controls(bench: Bench) -> None:
    bench.show(hub_id(bench.program))
    box, spin = bench.bar.fields["pair"], bench.bar.fields["sub"]
    bench.bar.sync()
    bench.bar.sync()
    assert bench.bar.fields["pair"] is box and bench.bar.fields["sub"] is spin


def test_the_bar_follows_a_change_made_elsewhere(bench: Bench) -> None:
    hub = hub_id(bench.program)
    bench.show(hub)
    assert bench.workspace.edit_brain(brain_edit.set_pair(hub, 1, 4), ROW)
    bench.bar.sync()
    assert bench.bar.note.text() == "updating…"
    bench.settle()
    assert (bench.spin("main").value(), bench.spin("sub").value()) == (1, 4)
    assert bench.bar.note.text() == ""
    bench.workspace.species_doc.undo()  # type: ignore[union-attr]
    bench.workspace.refresh()
    bench.settle()
    assert (bench.spin("main").value(), bench.spin("sub").value()) == (3, 0)


def test_the_bar_goes_when_its_node_does(bench: Bench) -> None:
    call = call_id(bench.program)
    bench.show(call)
    assert "routine" in bench.bar.fields
    assert bench.workspace.edit_brain(brain_edit.delete(call), ROW)
    bench.settle()
    assert bench.bar.fields == {} and bench.bar.note.text() == NO_NODE


def test_every_control_has_a_tip(bench: Bench) -> None:
    program = bench.program
    for ref in (
        hub_id(program),
        call_id(program),
        pick_id(program),
        big_id(program),
        switch_arm(program),
    ):
        bench.show(ref)
        assert bench.bar.fields
        assert kit.audit(bench.bar) == [], ref
