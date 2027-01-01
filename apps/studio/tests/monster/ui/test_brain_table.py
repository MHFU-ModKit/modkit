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
from mhfu_ai_script import combat, combat_edit, combat_text, edit, editset, ir
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.editset import EditSet
from mhfu_ai_script.testing import native, program_of
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.panels.brain import BrainPanel
from mhfu_studio.monster.panels.brain_table import KEY, CombatPage, moves_of
from mhfu_studio.monster.panels.share_table import steps_of
from mhfu_studio.monster.workspace import MonsterWorkspace, PortBrain
from mhfu_studio.ui import kit, theme
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QTreeWidgetItem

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


# ---- typing into it ---------------------------------------------------------------------------- #


CLOSE, NEAR = 1, 2
"""The table's columns that are a draw."""


@pytest.fixture
def typing(qtbot: Any, edit_ws: MonsterWorkspace) -> BrainPanel:
    """The page on a brain file, with the first table shown."""
    edit_ws.decode_brain = lambda game, row: native(fighting(row))
    edit_ws.clock = time.monotonic
    panel = opened(qtbot, edit_ws)
    qtbot.waitUntil(lambda: panel.combat._closed == "")
    return panel


def column(page: CombatPage, at: int) -> list[str]:
    """Of the two rows that are combos; the third is a distance with none."""
    return [line[at] for line in cells(page)[:2]]


def enter_share(
    qtbot: Any, page: CombatPage, row: int, at: int, text: str, last: Qt.Key = Qt.Key.Key_Return
) -> None:
    """Typed into the cell, and Return."""
    page.table.setCurrentCell(row, at)
    qtbot.keyClicks(page.table, text[:1])
    editor = page.table.findChild(QLineEdit)
    assert editor is not None
    qtbot.keyClicks(editor, text[1:])
    qtbot.keyClick(editor, last)
    qtbot.waitUntil(lambda: page.table.findChild(QLineEdit) is None)


def saved(panel: BrainPanel) -> dict[str, ColumnEdit]:
    doc = panel.workspace.species_doc
    assert doc is not None
    edit_set = doc.brainfile.edits(75)
    return {} if edit_set is None else edit_set.cells


def test_a_typed_share_moves_the_others(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    assert column(page, CLOSE) == ["50%", "50%"]
    enter_share(qtbot, page, 0, CLOSE, "26")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    here, other = page.table.cell(0, CLOSE), page.table.cell(1, CLOSE)
    assert here is not None and other is not None
    assert (here.state, here.was) == ("set", "was 50%")
    assert (other.state, other.was, other.most) == ("moved", "was 50%", 24)
    ((_, edited),) = saved(typing).items()
    assert list(edited.shares.values()) == [8]
    assert edited.said == f"{page.title.text()} > {heads(page)[CLOSE]}"
    assert page.table.currentColumn() == CLOSE and "set by you" in page.cell.text()
    assert page.sheets.currentItem().text(1) == "1"
    assert typing.workspace.species_doc is not None
    typing.workspace.species_doc.undo()
    typing.sync()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert saved(typing) == {}


def test_keys_step_a_share_and_give_it_back(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    page.table.setCurrentCell(1, CLOSE)
    for key in "++-":
        qtbot.keyClicks(page.table, key)
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["47%", "53%"])
    qtbot.keyClick(page.table, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert saved(typing) == {}


def test_an_empty_cell_takes_a_copy_of_its_combo(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    row = next(at for at, line in enumerate(cells(page)) if line[NEAR] == "100%")
    enter_share(qtbot, page, 1 - row, NEAR, "25")
    qtbot.waitUntil(lambda: column(page, NEAR)[row] == "75%")
    assert column(page, NEAR)[1 - row] == "25%"


def test_more_than_fits_is_not_typed(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    enter_share(qtbot, page, 1, CLOSE, "30", Qt.Key.Key_Escape)
    assert "At most 25% fits: the others you set here take 75%" in page.cell.text()
    assert [list(one.shares.values()) for one in saved(typing).values()] == [[24]]


def test_a_refused_share_puts_the_table_back(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    enter_share(qtbot, page, 0, CLOSE, "75")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    enter_share(qtbot, page, 1, CLOSE, "12")
    assert column(page, CLOSE) == ["75%", "25%"]
    assert "no combo is left to take the other 4 of 32" in page.cell.text()


def test_a_table_goes_back_to_the_game(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    first, second = entries(page)[:2]
    assert not page.undo_table.isEnabled() and not page.undo_all.isEnabled()
    for name in (first.text(0), second.text(0)):
        item = next(one for one in entries(page) if one.text(0) == name)
        page.sheets.setCurrentItem(item)
        enter_share(qtbot, page, 0, CLOSE, "75")
        qtbot.waitUntil(lambda: column(page, CLOSE) == ["75%", "25%"])
    page.undo_table.click()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert len(saved(typing)) == 1 and not page.undo_table.isEnabled()
    page.undo_all.click()
    qtbot.waitUntil(lambda: not page.undo_all.isEnabled())
    assert saved(typing) == {}


def test_what_fits_no_more_is_told_and_removed(qtbot: Any, typing: BrainPanel) -> None:
    page = typing.combat
    edit_set = EditSet.from_lift(native(fighting()))
    edit_set.cells["75:00000001"] = ColumnEdit({"75:00000002": 4}, "calm > far")
    typing.workspace.species_doc.edit(lambda brain_file: brain_file.put(edit_set))
    typing.sync()
    qtbot.waitUntil(page.misfit_bar.isVisible)
    assert "calm > far: the choice is gone" in page.misfits.text()
    page.table.setCurrentCell(0, CLOSE)
    assert kit.audit(typing) == []
    page.drop_misfits.click()
    qtbot.waitUntil(lambda: not page.misfit_bar.isVisible())
    assert saved(typing) == {}


def test_without_a_brain_file_the_table_is_read(qtbot: Any, fight_ws: MonsterWorkspace) -> None:
    page = opened(qtbot, fight_ws).combat
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "4")
    assert page.table.findChild(QLineEdit) is None
    assert "cannot be set" in page.cell.text()
    assert not page.hint.isVisible() and not page.undo_all.isVisible()


@pytest.mark.parametrize(
    ("percent", "draws"), [(0, 0), (1, 1), (3, 1), (40, 13), (50, 16), (99, 32)]
)
def test_a_percentage_in_draws(percent: int, draws: int) -> None:
    assert steps_of(percent) == draws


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


def spliced(manifest: Any, games: Any) -> PortBrain:
    """As the porter does: the donor's addresses on the choices, and the manifest's cells in it."""
    program = native(fighting())
    nodes = {node.id: f"43:{number:08X}" for number, node in enumerate(program.nodes())}
    for node in program.nodes():
        node.origin, node.pc = nodes[node.id], None  # pasted code is at no address
    ids = {origin: node for node, origin in nodes.items()}
    edit_set = EditSet.from_lift(program)
    for pick, changed in combat_edit.columns(manifest.brain.cells).items():
        shares = {ids.get(key, key): share for key, share in changed.shares.items()}
        edit_set.cells[ids.get(pick, pick)] = ColumnEdit(shares, changed.said)
    got = editset.apply(program, edit_set)
    misfits = tuple(finding.message for finding in got.findings)
    return PortBrain(got.program, changes=got.shares, misfits=misfits)


def test_a_port_keeps_its_shares_by_the_donors_addresses(
    qtbot: Any, port_ws: MonsterWorkspace
) -> None:
    port_ws.splice_brain = spliced
    panel = opened(qtbot, port_ws)
    page = panel.combat
    page.switch.click()
    qtbot.waitUntil(lambda: page.whose.text() == "This is the port's brain" and sheets_shown(page))
    enter_share(qtbot, page, 0, CLOSE, "25")
    assert page.whose.text() != "This is the Tigrex's own brain"  # the last one stays meanwhile
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["25%", "75%"])
    assert port_ws.manifest is not None and port_ws.manifest.brain is not None
    ((pick, changed),) = port_ws.manifest.brain.cells.items()
    said, *shares = changed.items()
    assert pick.startswith("43:") and [key[:3] for key, _ in shares] == ["43:"]
    assert said[1] and [share for _, share in shares] == [8]
    page.table.setCurrentCell(0, CLOSE)
    qtbot.keyClicks(page.table, "+")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["28%", "72%"])
    enter_share(qtbot, page, 0, CLOSE, "97")
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["97%", "3%"])
    page.table.setCurrentCell(1, CLOSE)
    qtbot.keyClicks(page.table, "++")
    qtbot.waitUntil(lambda: "adds up to 33 of 32" in page.cell.text())
    assert column(page, CLOSE) == ["97%", "3%"]
    page.undo_all.click()
    qtbot.waitUntil(lambda: column(page, CLOSE) == ["50%", "50%"])
    assert port_ws.manifest.brain.cells == {}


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
