# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A column split at a distance on the Table page, and the editor that asks where."""

from __future__ import annotations

import math
from typing import Any

import pytest
from mhfu_ai_script import edit
from mhfu_ai_script.combat_model import Column
from mhfu_ai_script.testing import program_of
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import KEY, CombatPage
from mhfu_studio.monster.panels.distance_editor import DistanceEditor, room
from mhfu_studio.monster.workspace import MonsterWorkspace

from .test_brain_situations import make, show, situations
from .test_brain_table import (  # noqa: F401 (fixtures)
    CLOSE,
    NEAR,
    Typing,
    cells,
    column,
    end,
    enter,
    enter_share,
    entries,
    fight_ws,
    heads,
    port_page,
    port_ws,
    saved,
    typing,
    typing_on,
)


@pytest.mark.parametrize(
    ("low", "high", "where"),
    [
        (0, 450, (100, 400)),
        (450, 1000, (500, 900)),
        (1000, 1100, ()),
        (5000, math.inf, (5100, 25500)),
        (0, -1, ()),
        (30000, math.inf, ()),
    ],
)
def test_where_a_column_has_room(low: float, high: float, where: tuple[int, ...]) -> None:
    found = room(low, high)
    assert (found[0], found[-1]) == where if where else not found


@pytest.fixture
def asking(qtbot: Any) -> DistanceEditor:
    editor = DistanceEditor()
    qtbot.addWidget(editor)
    editor.start("near <1000", room(450, 1000), [("1:00000010", "touch <450")])
    return editor


def test_it_asks_where_and_what_it_starts_as(qtbot: Any, asking: DistanceEditor) -> None:
    assert "500 to 900" in asking.about.text()
    for typed, taken in ((100, 500), (2000, 900)):
        asking.distance.setValue(typed)
        assert asking.distance.value() == taken
    asking.distance.setValue(700)
    with qtbot.waitSignal(asking.saved) as got:
        asking.save.click()
    assert got.args == ["switch_dist 7", ""]
    asking.distance.setValue(849)
    assert asking.distance.value() == 800
    asking.part.setCurrentIndex(1)
    asking.like.setCurrentIndex(1)
    with qtbot.waitSignal(asking.saved) as got:
        asking.save.click()
    assert got.args == ["not switch_dist 8", "1:00000010"]
    asking.start("far", room(0, 300), [])
    assert (asking.distance.value(), asking.like.currentData()) == (200, "")


def split(page: CombatPage, at: int, far: int, like: int = 0) -> None:
    page.table.setCurrentCell(0, at)
    page.split_column.click()
    assert page.distance.isVisible()
    page.distance.distance.setValue(far)
    page.distance.like.setCurrentIndex(like)
    page.distance.save.click()


def test_a_column_becomes_two_and_one_again(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    before = heads(page)
    assert not page.split_column.isEnabled() and not page.join_column.isVisible()
    split(page, CLOSE, 300)
    assert page.distance.isHidden() and situations(typing) == {"split 1": "switch_dist 3"}
    qtbot.waitUntil(lambda: len(heads(page)) == len(before) + 1)
    assert [column(page, at) for at in (CLOSE, NEAR)] == [["50%", "50%"]] * 2
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert column(page, NEAR) == ["50%", "50%"], "the other part stays"
    for at in (CLOSE, NEAR, NEAR + 1):
        page.table.setCurrentCell(0, at)
        assert page.join_column.isVisible() == (at <= NEAR)
    page.table.setCurrentCell(0, NEAR)
    page.join_column.click()
    qtbot.waitUntil(lambda: heads(page) == before)
    assert column(page, CLOSE) == ["50%", "50%"]
    assert situations(typing) == {} and saved(typing) == {}


def by_combo(page: CombatPage, at: int) -> dict[str, str]:
    return {line[0]: line[at] for line in cells(page)}


def test_a_part_of_a_part_goes_alone(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    count = len(heads(page))
    for more, far in ((1, 300), (2, 200)):
        split(page, CLOSE, far)
        qtbot.waitUntil(lambda more=more: len(heads(page)) == count + more)
    assert situations(typing) == {"split 1": "switch_dist 3", "split 2": "switch_dist 2"}
    page.table.setCurrentCell(0, CLOSE)
    page.join_column.click()
    qtbot.waitUntil(lambda: len(heads(page)) == count + 1)
    assert situations(typing) == {"split 1": "switch_dist 3"}


def test_only_a_choice_has_room(typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    assert page._room(Column((), "75:00000010"))
    assert not page._room(Column(())) and not page._room(Column((), "75:00000010", elsewhere=True))


def test_a_part_starts_as_another_column(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    enter_share(qtbot, page, 0, NEAR, "25")
    qtbot.waitUntil(lambda: column(page, NEAR) == ["25%", "75%"])
    count, first, second = len(heads(page)), by_combo(page, CLOSE), by_combo(page, NEAR)
    split(page, CLOSE, 300, like=1)
    qtbot.waitUntil(lambda: len(heads(page)) == count + 1)
    shown = [by_combo(page, at) for at in (CLOSE, NEAR, NEAR + 1)]
    assert shown == [second, first, second] and first != second


def test_a_table_goes_back_with_its_splits(qtbot: Any, typing: BrainPanel) -> None:  # noqa: F811
    page = typing.combat
    before = heads(page)
    make(page, "hurt", "switch_hp")
    qtbot.waitUntil(lambda: page.drop_situation.isVisible())
    split(page, CLOSE, 300)
    qtbot.waitUntil(lambda: len(heads(page)) == len(before) + 1)
    assert page.undo_table.isEnabled()
    page.undo_table.click()
    qtbot.waitUntil(lambda: heads(page) == before)
    assert situations(typing) == {"hurt": "switch_hp 30"} and not page.undo_table.isEnabled()


def test_a_draw_alone_gets_columns(qtbot: Any, typing_on: Typing) -> None:  # noqa: F811
    draws, other = (edit.random([(16, [enter(1, 1)]), (16, [enter(1, 2)])]) for _ in range(2))
    panel = typing_on(
        program_of(
            {
                "base_0": [edit.if_("if_enraged", then=[other, end()]), draws, end()],
                "base_1": [enter(2, 1), end()],
            },
            row=75,
        )
    )
    page = panel.combat
    show(page, entries(page)[1].data(0, KEY))
    title = page.title.text()
    split(page, 1, 900)
    qtbot.waitUntil(lambda: heads(page) == ["", "<900", ">900"])
    assert page.title.text() == title and not page.drop_situation.isVisible()
    page.undo_table.click()
    qtbot.waitUntil(lambda: heads(page) == ["", "chance"])
    assert [line[1] for line in cells(page)] == ["50%", "50%"] and situations(panel) == {}


def test_a_port_keeps_its_splits(
    qtbot: Any,
    port_ws: MonsterWorkspace,  # noqa: F811
) -> None:
    page = port_page(qtbot, port_ws).combat
    before = heads(page)
    split(page, CLOSE, 300)
    assert page.distance.isHidden(), page.distance.why.text()
    qtbot.waitUntil(lambda: len(heads(page)) == len(before) + 1)
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    ((name, one),) = port_ws.manifest.brain.table.items()
    assert (name, one["when"], one["of"][:3]) == ("split 1", "switch_dist 3", "43:")
    enter_share(qtbot, page, 0, CLOSE, "25")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert [key[:11] for key in port_ws.manifest.brain.cells] == ["split 1/43:"]
    page.join_column.click()
    qtbot.waitUntil(lambda: heads(page) == before)
    assert port_ws.manifest.brain.table == {} and port_ws.manifest.brain.cells == {}
