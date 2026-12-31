# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain tab's Table page over a faked decode, a faked splice, and the real em75 and em01."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import pytest
from mhfu.cli import main
from mhfu_ai_script import combat, combat_text, edit, ir
from mhfu_ai_script.testing import program_of
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import KEY, CombatPage, moves_of
from mhfu_studio.monster.workspace import MonsterWorkspace, PortBrain
from mhfu_studio.ui import kit, theme
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem

from ..conftest import PORT
from .test_brain import make, real  # noqa: F401 (a fixture)


def enter(main_id: int, sub: int) -> ir.Insn:
    return edit.insn("enter", main_id, sub, 0)


def end() -> ir.Insn:
    return edit.insn("end", 0)


def fight() -> ir.Block:
    close = edit.random([(16, [enter(1, 1), enter(3, 0)]), (16, [enter(1, 2)])])
    near = edit.random([(32, [enter(1, 2)]), (0, [enter(1, 1), enter(3, 0)])])
    return edit.switch("switch_range", cases=[([close],), ([near],), ([],), ([],), ([],)])


def fighting(row: int = 75) -> ir.Program:
    """A base routine with a sheet for enraged and one for calm, and a special case."""
    enraged = edit.if_("if_enraged", then=[fight()], else_=[fight(), enter(2, 2)])
    routines = {"base_0": [enraged, end()], "base_1": [enter(2, 1), end()]}
    lists = {"base": ["base_0", "base_1"]}
    return program_of(routines, {"h0": lists}, row=row)


@pytest.fixture
def fight_ws(brain_ws: MonsterWorkspace) -> MonsterWorkspace:
    brain_ws.decode_brain = lambda game, row: fighting(row)
    brain_ws.browse_brain(75)
    return brain_ws


def opened(qtbot: Any, workspace: MonsterWorkspace) -> BrainPanel:
    """The panel once its sheets show."""
    panel = make(qtbot, workspace, page="table")
    qtbot.waitUntil(lambda: sheets_shown(panel.combat), timeout=60000)
    return panel


def sheets_shown(page: CombatPage) -> bool:
    return page.pages.currentWidget() is not page.empty and page.sheets.currentItem() is not None


def entries(page: CombatPage) -> list[QTreeWidgetItem]:
    out = []
    for index in range(page.sheets.topLevelItemCount()):
        group = page.sheets.topLevelItem(index)
        assert group is not None
        out += [group.child(child) for child in range(group.childCount())]
    return out


def cells(page: CombatPage) -> list[list[str]]:
    table = page.table
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def heads(page: CombatPage) -> list[str]:
    return [
        page.table.horizontalHeaderItem(column).text() for column in range(page.table.columnCount())
    ]


def test_the_table_is_the_first_page(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    assert panel.view_choice.value == "table"
    assert panel.content.currentWidget() is panel.combat
    assert not panel.tree.isVisible()
    current = panel.combat.sheets.currentItem()
    assert current is entries(panel.combat)[0]
    group = current.parent()
    assert group is not None and group.text(0).startswith("Fight")


def test_the_page_says_what_the_command_says(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    program = fighting()
    model = combat.read(program)
    words = fight_ws.brain_words(75)
    found = combat_text.groups(model, program)
    page = panel.combat
    listed = [item.text(0) for item in entries(page)]
    titles = []
    for group in found:
        titles += combat_text.titles(group, words)[1]
        if group.specials:
            titles.append(f"Special cases ({len(group.specials)})")
    assert listed == titles
    common, _ = combat_text.titles(found[0], words)
    names = combat_text.sheet_names(found, words)
    for index, sheet in enumerate(found[0].sheets):
        page.sheets.setCurrentItem(entries(page)[index])
        said = combat_text.sheet_table(sheet, common, names, words)
        assert heads(page) == ["", *said.heads]
        assert cells(page) == [
            [row.label, *["" if cell.kind == "none" else cell.text for cell in row.cells]]
            for row in said.parts[0].rows
        ]
        assert page.notes.text() == "\n".join(said.notes)


def test_numbers_are_right_aligned_and_nought_is_muted(
    qtbot: Any, fight_ws: MonsterWorkspace
) -> None:
    table = opened(qtbot, fight_ws).combat.table
    zeros = [
        table.item(row, column)
        for row in range(table.rowCount())
        for column in range(1, table.columnCount())
        if table.item(row, column).text() == "0%"
    ]
    assert zeros
    assert all(item.foreground().color() == theme.text(muted=True) for item in zeros)
    assert table.item(0, 1).textAlignment() & Qt.AlignmentFlag.AlignRight
    assert not table.item(0, 0).textAlignment() & Qt.AlignmentFlag.AlignRight


def test_special_cases_are_a_list(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    special = next(item for item in entries(page) if item.text(0).startswith("Special"))
    page.sheets.setCurrentItem(special)
    assert heads(page) == ["When", "Plays", "Routine"]
    assert ["calm", "move 2-2", "base_0"] in cells(page)
    page.table.selectRow(0)
    assert page.detail.isVisible()


def test_the_sheet_picked_stays(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    page = panel.combat
    page.sheets.setCurrentItem(entries(page)[1])
    page.table.selectRow(1)
    picked, shown = entries(page)[1].data(0, KEY), page.text.toPlainText()
    before = page._sheets
    fight_ws._combats.clear()  # as a new build would
    panel._pull()
    qtbot.waitUntil(lambda: page._sheets is not before and sheets_shown(page))
    assert page.sheets.currentItem().data(0, KEY) == picked
    assert page.text.toPlainText() == shown


def test_a_row_says_its_detail(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    page.table.selectRow(0)
    said = page.text.toPlainText()
    assert "16/32" in said and "Ways in:" in said
    assert [page.moves.item(row).text() for row in range(page.moves.count())]
    assert "move 1-" in page.moves.item(0).text()


def test_a_move_is_listed_once() -> None:
    program = fighting()
    model = combat.read(program)
    row = model.sheets[0].rows[0]
    assert len(list(moves_of(row.combo.steps))) == len(set(moves_of(row.combo.steps)))


def test_show_in_script_lands_on_the_line(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    page = panel.combat
    page.table.selectRow(0)
    node = page._picked.node
    page.show_button.click()
    assert panel.view_choice.value == "script"
    assert panel.content.currentWidget() is panel.main
    view = panel.model.view
    assert panel.tree.row() == view.row_for(node, "base_0")
    assert panel.tree.row() is not None


@pytest.mark.parametrize("ask", ["find", "follow"])
def test_asking_for_a_line_opens_the_script(
    qtbot: Any, fight_ws: MonsterWorkspace, ask: str
) -> None:
    panel = opened(qtbot, fight_ws)
    if ask == "find":
        panel._look()
    else:
        panel.following.setChecked(True)
    assert panel.view_choice.value == "script" and panel.tree.isVisible()


def test_typing_in_find_opens_the_script(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    qtbot.keyClicks(panel.query, "enter")
    assert panel.view_choice.value == "script"


def test_the_choice_of_page_lasts(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    panel.view_choice.buttons["script"].click()
    assert panel.tree.isVisible()
    assert make(qtbot, fight_ws, page=None).view_choice.value == "script"


def test_every_control_is_named(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    panel = opened(qtbot, fight_ws)
    panel.combat.table.selectRow(0)
    assert kit.audit(panel) == []
    assert panel.studio.errors == []


# ---- a port ------------------------------------------------------------------------------------ #


@pytest.fixture
def port_ws(fight_ws: MonsterWorkspace, tmp_path: Path) -> MonsterWorkspace:
    path = tmp_path / "port.toml"
    path.write_text(PORT + "\n[brain]\ndonor = 43\n", encoding="utf-8")
    fight_ws.doc = PortDocument.open(path)
    fight_ws.brain_pick = None
    return fight_ws


def test_no_splice_unasked(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    asked: list[object] = []
    port_ws.splice_brain = lambda manifest, games: asked.append(manifest) or PortBrain()
    page = opened(qtbot, port_ws).combat
    assert page.bar.isVisible() and page.switch.isVisible()
    assert page.whose.text() == "This is the Tigrex's own brain"
    assert asked == []


def test_the_port_s_brain_on_request(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    program = fighting()
    program.routines()[1].body[0].args["sub"] = 9
    port_ws.splice_brain = lambda manifest, games: PortBrain(program)
    panel = opened(qtbot, port_ws)
    page = panel.combat
    base = page._sheets
    page.switch.click()
    qtbot.waitUntil(lambda: page._sheets is not base and sheets_shown(page))
    assert page._sheets.program is program
    assert page.whose.text() == "This is the port's brain"
    page.table.selectRow(0)
    assert not page.show_button.isEnabled()
    page.switch.click()
    qtbot.waitUntil(lambda: page.whose.text().endswith("own brain"))
    qtbot.waitUntil(lambda: page._sheets is not None and page._sheets.program is not program)


def test_a_splice_says_its_errors(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    port_ws.splice_brain = lambda manifest, games: PortBrain(errors=("error: no routine",))
    page = opened(qtbot, port_ws).combat
    page.switch.click()
    qtbot.waitUntil(page.failed.isVisible)
    assert page.failed.text() == "error: no routine"
    assert sheets_shown(page)


def test_a_changed_manifest_drops_the_splice(qtbot: Any, port_ws: MonsterWorkspace) -> None:
    port_ws.splice_brain = lambda manifest, games: PortBrain(fighting())
    panel = opened(qtbot, port_ws)
    panel.combat.switch.click()
    qtbot.waitUntil(lambda: port_ws.port_brain() is not None)
    path = port_ws.doc.path
    port_ws.doc = PortDocument.open(path)
    assert port_ws.port_brain() is None
    panel.sync()
    qtbot.waitUntil(lambda: panel.combat.whose.text().endswith("own brain"))


# ---- the game's own --------------------------------------------------------------------------- #


def printed(line: str) -> tuple[str, ...]:
    return tuple(re.split(r"\s{2,}", line.strip()))


@pytest.mark.parametrize("row", [75, 1])
def test_real_sheets_are_the_command_s(
    qtbot: Any,
    real: MonsterWorkspace,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    row: int,
) -> None:
    real.browse_brain(row)
    panel = make(qtbot, real, page="table")
    start = time.perf_counter()
    page = panel.combat
    qtbot.waitUntil(lambda: sheets_shown(page), timeout=30000)
    took = time.perf_counter() - start
    out = tmp_path / "table.txt"
    data = str(real.extracted().root)
    assert main(["script", str(row), "--table", "all", "--out", str(out), "--data", data]) == 0
    lines = {printed(line) for line in out.read_text().splitlines() if line.strip()}
    text = out.read_text()
    count = 0
    for item in entries(page):
        page.sheets.setCurrentItem(item)
        if item.text(0).startswith("Special"):
            for when, plays, routine in cells(page):
                assert f"  {when}: {plays} ({routine})" in text
            continue
        count += 1
        assert item.text(0) in {line[0] for line in lines}
        for index in range(max(page.coming.count(), 1)):
            page.coming.setCurrentIndex(index)
            page._fill(index)
            for row_cells in cells(page):
                assert tuple(value or "-" for value in row_cells) in lines
    assert count
    with capsys.disabled():
        print(f"em{row:02d}: {count} sheets, {took:.2f} s after the script showed")
    assert took < 1.0
