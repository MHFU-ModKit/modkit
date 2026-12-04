# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from typing import Any

import pytest
from mhfu_studio.ui import kit, theme
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


def test_a_control_needs_a_tip(qapp: object) -> None:
    with pytest.raises(ValueError, match="tip"):
        kit.button("Go", name="go", tip=" ", on=lambda: None)


def test_audit_names_the_gaps(qapp: object) -> None:
    root = QWidget()
    root.setObjectName("root")
    lay = QVBoxLayout(root)
    bare = QPushButton("bare")
    for widget in (
        bare,
        kit.number(tip="how far", name="far"),
        kit.choice([("a", "A")], tip="which", on=print, name="which"),
        kit.number(tip="again", name="far"),
    ):
        lay.addWidget(widget)
    lay.addWidget(kit.Vec3(tip="by", name="by"))
    lay.addWidget(kit.Segmented([("a", "A"), ("b", "B")], tip="mode", on=print, name="mode"))
    assert sorted((gap.kind, gap.widget is bare) for gap in kit.audit(root)) == [
        ("duplicate_path", False),
        ("name", True),
        ("tip", True),
    ]


def test_a_name_is_lower_case(qapp: object) -> None:
    for bad in ("Go", "go now", "9go", "go.", ""):
        with pytest.raises(ValueError, match="lower_case"):
            kit.button("Go", name=bad, tip="go", on=print)
    assert kit.button("Go", name="tile.zinogre", tip="go", on=print).accessibleName() == ""
    assert kit.icon_button("ph.x", name="show_log", tip="log", on=print).accessibleName() == (
        "show log"
    )


def test_a_tip_is_said_once(qapp: object) -> None:
    form = kit.Form()
    name = form.row("Far", kit.number(tip="how far", name="far"))
    vec3 = kit.Vec3(tip="by", name="vec3")
    seg = kit.Segmented(
        [("a", "A"), ("b", "B")], tip="mode", on=print, tips={"b": "only b"}, name="seg"
    )
    assert name.toolTip() == "" and vec3.toolTip() == "by"
    assert [box.toolTip() for box in vec3.boxes] == ["", "", ""]
    assert [button.toolTip() for button in seg.buttons.values()] == ["", "only b"]


def test_segmented_reports_clicks_not_sets(qtbot: Any) -> None:
    got: list[str] = []
    seg = kit.Segmented([("a", "A"), ("b", "B")], tip="mode", on=got.append, name="seg")
    qtbot.addWidget(seg)
    seg.set("b")
    assert seg.value == "b" and not got
    qtbot.mouseClick(seg.buttons["a"], Qt.MouseButton.LeftButton)
    assert got == ["a"] and seg.value == "a"


def test_segments_fit_bold(qtbot: Any) -> None:
    theme.apply(theme.theme("Ember", True))
    seg = kit.Segmented(
        [("a", "Base monster (read only)"), ("b", "Yours")], tip="m", on=print, name="seg"
    )
    qtbot.addWidget(seg)
    seg.show()
    for button in seg.buttons.values():
        plain = QToolButton(seg)
        plain.setText(button.text())
        plain.ensurePolished()
        bold = QFont(button.font())
        bold.setWeight(QFont.Weight.DemiBold)
        more = QFontMetrics(bold).horizontalAdvance(
            button.text()
        ) - button.fontMetrics().horizontalAdvance(button.text())
        assert more > 0 and button.width() >= plain.sizeHint().width() + more


def test_items_rebuild_on_change_only(qtbot: Any) -> None:
    items = kit.Items(tip="things", empty="none", name="items")
    qtbot.addWidget(items)
    assert items.set_items([]) and items.count() == 1
    rows = [kit.Item("one", 1), kit.Item("two", 2, level="error")]
    assert items.set_items(rows) and not items.set_items(list(rows))
    got: list[object] = []
    items.picked.connect(got.append)
    items.itemClicked.emit(items.item(1))
    assert got == [2]


def test_vec3_resets(qtbot: Any) -> None:
    vec3 = kit.Vec3((1.0, 2.0, 3.0), tip="by", name="vec3")
    qtbot.addWidget(vec3)
    vec3.set([4, 5, 6])
    assert vec3.value() == [4.0, 5.0, 6.0]
    vec3.reset()
    assert vec3.value() == [1.0, 2.0, 3.0]


def test_table_picks_row_data(qtbot: Any) -> None:
    table = kit.Table(["name", "size"], tip="rows", name="table")
    qtbot.addWidget(table)
    table.set_rows([("a", "1"), ("b", "2")], data=["A", "B"])
    got: list[object] = []
    table.picked.connect(got.append)
    table.cellClicked.emit(1, 0)
    assert got == ["B"] and not table.set_rows([("a", "1"), ("b", "2")], data=["A", "B"])


def test_refill_rebuilds_on_change_only(qtbot: Any) -> None:
    got: list[str] = []
    box = kit.choice([("a", "A")], tip="which", on=got.append, name="box")
    qtbot.addWidget(box)
    assert kit.refill(box, [("a", "A"), ("b", "B")], current="b")
    assert not kit.refill(box, [("a", "A"), ("b", "B")]) and box.currentData() == "b" and not got


def test_put_is_quiet(qtbot: Any) -> None:
    got: list[object] = []
    boxes = [
        kit.number(tip="n", decimals=1, on=got.append, name="n"),
        kit.integer(tip="i", on=got.append, name="i_box"),
        kit.check("c", tip="c", on=got.append, name="c_box"),
        kit.choice([("a", "A"), ("b", "B")], tip="ch", on=got.append, name="ch"),
        kit.Segmented([("a", "A"), ("b", "B")], tip="s", on=got.append, name="s_row"),
        kit.Vec3(tip="v", on=got.append, name="v_box"),
    ]
    for widget, value in zip(boxes, (2.5, 3, True, "b", "b", (1, 2, 3)), strict=True):
        qtbot.addWidget(widget)
        kit.put(widget, value)
    assert not got and boxes[0].value() == 2.5 and boxes[3].currentData() == "b"
    assert boxes[5].value() == [1.0, 2.0, 3.0]


def test_vec3_fits_a_dock(qtbot: Any) -> None:
    vec3 = kit.Vec3(tip="by", decimals=1, name="vec3")
    qtbot.addWidget(vec3)
    assert vec3.minimumSizeHint().width() <= 3 * kit.MIN_FIELD + 16


def test_table_carries_swatch_tip_level(qtbot: Any) -> None:
    table = kit.Table(["slot", "name"], tip="rows", swatch_column=1, name="table")
    qtbot.addWidget(table)
    table.set_rows(
        [("1", "walk"), ("2", "run")],
        colors=[(1.0, 0.0, 0.0), None],
        tips=["first", ""],
        levels=["error", None],
    )
    assert table.item(0, 1).icon().isNull() is False and table.item(0, 0).icon().isNull()
    assert table.item(1, 1).icon().isNull() and table.item(0, 0).toolTip() == "first"
    assert table.item(0, 0).foreground().color() == theme.level("error")
    assert not table.set_rows(
        [("1", "walk"), ("2", "run")],
        colors=[(1.0, 0.0, 0.0), None],
        tips=["first", ""],
        levels=["error", None],
    )
    assert table.set_rows([("1", "walk"), ("2", "run")], levels=["warning", None])


def test_table_levels_follow_the_theme(qtbot: Any) -> None:
    theme.apply(theme.theme("Ember", True))
    table = kit.Table(["a"], tip="rows", name="table")
    qtbot.addWidget(table)
    table.set_rows([("x",)], levels=["warning"])
    theme.apply(theme.theme("Moss", False))
    assert table.item(0, 0).foreground().color() == theme.level("warning")
    theme.apply(theme.theme("Ember", True))


def test_table_header_aligns_left(qtbot: Any) -> None:
    table = kit.Table(["a"], tip="rows", name="table")
    qtbot.addWidget(table)
    assert table.horizontalHeader().defaultAlignment() & Qt.AlignmentFlag.AlignLeft


def test_fit_caps_rows(qtbot: Any) -> None:
    table = kit.Table(["a"], tip="rows", name="table")
    qtbot.addWidget(table)
    table.set_rows([(str(row),) for row in range(20)])
    table.fit(3)
    three = table.height()
    table.fit(6)
    assert table.height() > three
    table.set_rows([("x",)])
    table.fit(6)
    assert table.height() < three


def test_grid_edits(qtbot: Any) -> None:
    grid = kit.Grid(["a", "b"], tip="values", high=100, name="grid")
    qtbot.addWidget(grid)
    got: list[tuple[int, int, int]] = []
    grid.edited.connect(lambda row, column, value: got.append((row, column, value)))
    assert grid.set_cells([["1", "2"]], editable=[True, False], tips=["row"])
    assert not grid.set_cells([["1", "2"]], editable=[True, False], tips=["row"])
    assert not grid.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable
    grid.item(0, 0).setText("0x10")
    grid.item(0, 0).setText("500")
    assert got == [(0, 0, 16)]
    assert grid.set_cells([["1", "2"]], editable=[True, False], tips=["row"])  # the old value back


def test_swatch(qtbot: Any) -> None:
    swatch = kit.Swatch(tip="its colour")
    qtbot.addWidget(swatch)
    assert swatch.isHidden()
    swatch.set((0.2, 0.4, 0.6, 0.5))
    assert not swatch.isHidden() and not swatch.pixmap().isNull()
    assert (
        kit.swatch_icon((0.2, 0.4, 0.6)).pixmap(kit.SWATCH).toImage().pixelColor(1, 1).alpha()
        == 255
    )


def test_pages_show_one(qtbot: Any) -> None:
    page, empty = QWidget(), kit.Empty("Nothing", "Open something")
    tall = QWidget()
    tall.setMinimumHeight(300)
    QVBoxLayout(page).addWidget(tall)
    pages = kit.Pages(page, empty)
    qtbot.addWidget(pages)
    assert pages.currentWidget() is page and pages.minimumSizeHint().height() >= 300
    pages.show_page(False)
    assert pages.currentWidget() is empty and pages.minimumSizeHint().height() < 300
    pages.show_page(True)
    assert pages.currentWidget() is page and pages.minimumSizeHint().height() >= 300


def test_hidden_page_takes_no_height(qtbot: Any) -> None:
    page = QWidget()
    QVBoxLayout(page).addWidget(kit.label("words that wrap " * 200))
    pages = kit.Pages(page, kit.Empty("Nothing", "Open something"))
    panel = kit.Panel()
    panel.body.addWidget(pages)
    qtbot.addWidget(panel)
    panel.resize(300, 300)
    panel.show()
    bar = panel.findChild(QScrollArea).verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0)
    pages.show_page(False)
    qtbot.waitUntil(lambda: bar.maximum() == 0)
    pages.show_page(True)
    qtbot.waitUntil(lambda: bar.maximum() > 0)


def test_numbers_use_a_point(qtbot: Any) -> None:
    number_box = kit.number(tip="n", value=9.0, decimals=1, name="number_box")
    qtbot.addWidget(number_box)
    assert number_box.text() == "9.0"


def test_alert_recolours(qtbot: Any) -> None:
    theme.apply(theme.theme("Ember", True))
    alert = kit.Alert("careful")
    qtbot.addWidget(alert)
    alert.show()
    assert alert.palette().color(alert.foregroundRole()) == theme.level("warning")
    alert.set_level("error")
    assert alert.level == "error" and alert.palette().color(alert.foregroundRole()) == theme.level(
        "error"
    )
    theme.apply(theme.theme("Moss", False))
    assert alert.palette().color(alert.foregroundRole()) == theme.level("error")
    alert.set_level(None)
    assert alert.palette().color(alert.foregroundRole()).name() == theme.current().text


def test_elided_takes_the_spare_room_and_never_widens_its_row(qtbot: Any) -> None:
    long = "the game runs another build of these rules: Play in game sends them " * 3
    label, button = (
        kit.Elided(long, None, role="muted"),
        kit.button("Go", name="go", tip="go", on=print),
    )
    row = kit.row(button, label, grow=label)
    qtbot.addWidget(row)
    row.resize(500, 30)
    row.show()
    qtbot.waitExposed(row)
    assert label.width() == row.width() - button.width() - 6
    assert row.minimumSizeHint().width() < label.fontMetrics().horizontalAdvance(long) / 4
    row.resize(120, 30)
    assert row.layout().geometry().width() == 120 and label.width() < 120  # type: ignore[union-attr]
    assert label.text() == long, "the whole text stays for its tip"


def test_wheel_needs_focus(qtbot: Any) -> None:
    panel = kit.Panel()
    slider = kit.Slider(0.0, 1.0, 0.5, tip="s", name="slider")
    choice = kit.choice([("a", "A"), ("b", "B")], tip="c", on=print, name="choice")
    for widget in (
        kit.number(tip="n", name="n"),
        kit.integer(tip="i", name="i_box"),
        choice,
        slider,
    ):
        panel.body.addWidget(widget)
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is panel)

    def roll(wheel_target: Any) -> tuple[bool, Any]:
        """Whether `wheel_target` took a wheel step down, and its value after."""
        wheel_point = QPointF(5, 5)
        event = QWheelEvent(
            wheel_point,
            wheel_target.mapToGlobal(wheel_point),
            QPoint(),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(wheel_target, event)
        return (
            event.isAccepted(),
            wheel_target.currentIndex() if wheel_target is choice else wheel_target.value(),
        )

    for wheel_target in [*panel.findChildren(QAbstractSpinBox), choice, slider.slider]:
        took, before = roll(wheel_target)
        assert not took, f"{type(wheel_target).__name__}: an ignored wheel goes on to the panel"
        assert roll(wheel_target)[1] == before
        wheel_target.setFocus()
        assert roll(wheel_target)[1] != before, type(wheel_target).__name__


def test_more_opens(qtbot: Any) -> None:
    more = kit.More(tip="expert controls", name="more")
    qtbot.addWidget(more)
    more.body.addWidget(kit.button("x", name="x", tip="x", on=lambda: None))
    more.show()
    assert not more.inner.isVisible() and kit.audit(more) == []
    qtbot.mouseClick(more.toggle, Qt.MouseButton.LeftButton)
    assert more.inner.isVisible()


def test_open_more_is_not_filled(qtbot: Any) -> None:
    theme.apply(theme.theme("Ember", True))
    more = kit.More(tip="expert controls", name="more")
    qtbot.addWidget(more)
    more.show()
    more.set_open(True)
    img = more.toggle.grab().toImage()
    accent = QColor(theme.current().accent)
    pixel_colours = {
        img.pixelColor(x, y).rgb() for x in range(img.width()) for y in range(img.height())
    }
    assert more.toggle.isChecked() and accent.rgb() not in pixel_colours
