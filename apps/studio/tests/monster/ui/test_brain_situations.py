# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Tables of their own for a situation on the Table page, and the editor that makes them."""

from __future__ import annotations

from typing import Any

import pytest
from mhfu_ai_script import combat, edit
from mhfu_ai_script.opcodes import BY_NAME, Shape, operands
from mhfu_ai_script.testing import program_of
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import KEY, CombatPage
from mhfu_studio.monster.panels.situation_editor import CONDITIONS, TIRED, SituationEditor
from mhfu_studio.monster.workspace import MonsterWorkspace

from .test_brain_table import (  # noqa: F401 (fixtures)
    CLOSE,
    Typing,
    column,
    end,
    enter,
    enter_share,
    entries,
    fight_ws,
    port_page,
    port_ws,
    saved,
    typing,
    typing_on,
)


@pytest.fixture
def asking(qtbot: Any) -> SituationEditor:
    editor = SituationEditor()
    qtbot.addWidget(editor)
    editor.start("hurt", tired=False)
    editor.show()
    return editor


def pick(editor: SituationEditor, opcode: str) -> None:
    index = editor.when.findData(opcode)
    editor.when.setCurrentIndex(index)
    editor.when.activated.emit(index)


def test_a_test_asks_for_its_numbers(qtbot: Any, asking: SituationEditor) -> None:
    assert not any(number.isVisible() for number in asking.numbers)
    pick(asking, "switch_hp")
    assert [number.isVisible() for number in asking.numbers] == [True, False]
    with qtbot.waitSignal(asking.saved) as got:
        asking.save.click()
    assert got.args == ["hurt", "switch_hp 30"]
    pick(asking, "if_var")
    asking.numbers[1].setValue(7)
    with qtbot.waitSignal(asking.saved) as got:
        asking.save.click()
    assert got.args == ["hurt", "if_var 1 7"]


def test_a_number_stays_in_what_it_can_be(asking: SituationEditor) -> None:
    for one in CONDITIONS:
        pick(asking, one.opcode)
        for number, field in zip(one.values, asking.numbers, strict=False):
            field.setValue(-1)
            assert field.value() == number.low
            field.setValue(1000)
            assert field.value() == number.high


@pytest.mark.parametrize("when", ["if_var 3 7", "switch_hp 20", "if_latch", "switch_state 4"])
def test_a_situation_is_shown_as_it_is(qtbot: Any, asking: SituationEditor, when: str) -> None:
    asking.start("hurt", when, tired=False)
    with qtbot.waitSignal(asking.saved) as got:
        asking.save.click()
    assert got.args == ["hurt", when]
    asking.start("other", tired=False)
    assert asking.when.findData(when) == -1


def test_tired_is_for_a_monster_that_tires(asking: SituationEditor) -> None:
    assert asking.when.findData(TIRED.opcode) == -1
    asking.start("slow", tired=True)
    assert asking.when.findData(TIRED.opcode) == len(CONDITIONS)


@pytest.mark.parametrize("one", [*CONDITIONS, TIRED], ids=lambda one: one.opcode)
def test_every_test_offered_is_one(one: Any) -> None:
    assert one.opcode not in combat.WHERE
    opcode = BY_NAME[one.opcode]
    asks = opcode.opener if opcode.shape is Shape.IF_ELSE else operands(opcode.layout(1))
    assert len(asks) == len(one.values)


def titled(page: CombatPage) -> list[str]:
    return [entry.text(0) for entry in entries(page)]


def show(page: CombatPage, sheet: str | None) -> None:
    page.sheets.setCurrentItem(next(one for one in entries(page) if one.data(0, KEY) == sheet))


def situations(panel: BrainPanel, *, port: bool = False) -> dict[str, str]:
    held = panel.workspace.table_situations(75, port=port)
    return {name: one.when for name, one in held.items()}


def make(page: CombatPage, name: str, opcode: str) -> None:
    page.new_situation.click()
    pick(page.situation, opcode)
    page.situation.name.setText(name)
    page.situation.save.click()


def test_a_situation_is_a_table_to_type_in(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    first, before = page._sheet, titled(page)
    assert not page.drop_situation.isVisible()
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    page.new_situation.click()
    assert page.situation.isVisible() and page.situation.name.text() == "situation 1"
    page.situation.cancel.click()
    assert page.situation.isHidden() and situations(typing) == {}
    make(page, "hurt", "switch_hp")
    assert page.situation.isHidden() and situations(typing) == {"hurt": "switch_hp 30"}
    qtbot.waitUntil(lambda: len(titled(page)) == len(before) + 1)
    assert page.sheets.currentItem().text(0).startswith("hurt: ")
    assert column(page, CLOSE) == ["75%", "25%"], "it starts as what is shown"
    assert page.drop_situation.isVisible()
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    show(page, first)
    assert column(page, CLOSE) == ["75%", "25%"], "the table it is from stays"


def test_a_situation_is_changed_in_place(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    before = len(titled(page))
    assert not page.change_situation.isVisible()
    make(page, "hurt", "switch_hp")
    qtbot.waitUntil(lambda: len(titled(page)) == before + 1)
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    page.change_situation.click()
    assert page.situation.name.text() == "hurt" and page.situation.numbers[0].value() == 30
    page.situation.numbers[0].setValue(20)
    page.situation.name.setText("nearly dead")
    page.situation.save.click()
    assert situations(typing) == {"nearly dead": "switch_hp 20"}
    qtbot.waitUntil(lambda: page.sheets.currentItem().text(0).startswith("nearly dead: "))
    assert column(page, CLOSE) == ["25%", "75%"] and len(titled(page)) == before + 1
    make(page, "late", "if_quest_flag")
    assert situations(typing).keys() == {"nearly dead", "late"}, "the next one is new again"


def test_the_one_changed_stays_shown(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    first, before = page._sheet, len(titled(page))
    for number, (name, opcode) in enumerate([("hurt", "switch_hp"), ("late", "if_quest_flag")], 1):
        show(page, first)
        make(page, name, opcode)
        qtbot.waitUntil(lambda number=number: len(titled(page)) == before + number)
    page.change_situation.click()
    page.situation.name.setText("later")
    page.situation.save.click()
    qtbot.waitUntil(lambda: any(text.startswith("later: ") for text in titled(page)))
    assert page.sheets.currentItem().text(0).startswith("later: ")


def test_removing_one_takes_what_is_set_in_it(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    first, before = page._sheet, titled(page)
    make(page, "hurt", "switch_hp")
    qtbot.waitUntil(lambda: len(titled(page)) == len(before) + 1)
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    page.drop_situation.click()
    qtbot.waitUntil(lambda: titled(page) == before)
    assert page.sheets.currentItem().text(0) == before[0]
    assert situations(typing) == {} and saved(typing) == {}
    make(page, "hurt", "switch_hp")
    qtbot.waitUntil(lambda: len(titled(page)) == len(before) + 1)
    show(page, first)
    assert page.undo_all.isEnabled()
    page.undo_all.click()
    qtbot.waitUntil(lambda: titled(page) == before)
    assert situations(typing) == {} and not page.undo_all.isEnabled()


def test_what_makes_no_situation_is_said(qtbot: Any, typing_on: Typing) -> None:  # noqa: F811
    draws = edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])])
    asks = edit.if_("if_enraged", then=[draws])
    panel = typing_on(program_of({"base_0": [asks, end()]}, row=75))
    page = panel.combat
    make(page, "angry", "if_enraged")
    assert page.situation.isVisible() and "one never plays" in page.situation.why.text()
    page.situation.name.setText("1:00000010")
    pick(page.situation, "switch_hp")
    page.situation.save.click()
    assert "no name" in page.situation.why.text() and situations(panel) == {}
    page.situation.name.setText("hurt")
    page.situation.save.click()
    qtbot.waitUntil(lambda: len(titled(page)) == 2)
    make(page, "hurt", "if_quest_flag")
    assert "called hurt already" in page.situation.why.text()


def test_the_script_page_leaves_the_copy_alone(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    make(page, "hurt", "switch_hp")
    qtbot.waitUntil(lambda: page.drop_situation.isVisible())
    assert page._model is not None
    branch = page._model.rows[0].cells[CLOSE].weights[0].node
    gesture = brain_edit.set_operands(branch, {"weight": 4})
    assert not typing.workspace.edit_brain(gesture, 75)
    assert "change it there" in typing.workspace.message


def test_a_port_keeps_its_situations(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    panel = port_page(qtbot, port_ws)
    page = panel.combat
    before = len(titled(page))
    make(page, "hurt", "switch_hp")
    assert page.situation.isHidden(), page.situation.why.text()
    qtbot.waitUntil(lambda: len(titled(page)) > before)
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    ((name, one),) = port_ws.manifest.brain.table.items()
    assert (name, one["when"], one["of"][:3]) == ("hurt", "switch_hp 30", "43:")
    assert page.sheets.currentItem().text(0).startswith("hurt: ")
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert [key[:8] for key in port_ws.manifest.brain.cells] == ["hurt/43:"]
    page.drop_situation.click()
    qtbot.waitUntil(lambda: len(titled(page)) == before)
    assert port_ws.manifest.brain.table == {} and port_ws.manifest.brain.cells == {}


def test_situations_are_checked_while_a_splice_runs(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    page = port_page(qtbot, port_ws).combat
    assert page._model is not None
    table, held = page._model.id, port_ws.manifest
    assert held is not None and held.brain is not None

    def add(name: str, when: str) -> bool:
        return port_ws.edit_tables(brain_edit.add_situation(name, table, when), 75, port=True)

    assert add("hurt", "switch_hp 30") and port_ws.splicing()
    pick = page._model.columns[CLOSE - 1].pick
    arm = page._model.rows[0].cells[CLOSE - 1].weights[0].node
    share = brain_edit.set_share(f"hurt/{table}", f"hurt/{pick}", [f"hurt/{arm}"], 30)
    assert port_ws.edit_tables(share, 75, port=True), port_ws.message
    assert not add("worse", "switch_hp 20") and "one never plays" in port_ws.message
    assert add("half", "switch_hp 50") and port_ws.splicing()
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    assert [*port_ws.manifest.brain.table] == ["hurt", "half"]


def test_a_port_s_situation_that_is_gone(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    gone = {"hurt": {"of": "43:00FFFFFF", "when": "if_enraged"}}
    assert isinstance(port_ws.doc, PortDocument)
    port_ws.doc.edit(lambda manifest: setattr(manifest.brain, "table", gone))
    page = port_page(qtbot, port_ws).combat
    qtbot.waitUntil(page.misfit_bar.isVisible)
    assert "hurt: the table is gone" in page.misfits.text()
    page.drop_misfits.click()
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    assert port_ws.manifest.brain.table == {}
