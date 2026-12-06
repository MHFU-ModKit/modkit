# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""One test per method against plain widgets, through the local driver."""

from pathlib import Path

import pytest
from PySide6.QtCore import qCritical, qWarning
from PySide6.QtGui import QImage, QKeySequence
from PySide6.QtWidgets import QDialog
from ui_driver.outline import outline, walk
from ui_driver.protocol import PROTOCOL, DriverError
from ui_driver.qt.local import LocalDriver, ModalOpened
from ui_driver.qt.testing import Plain


def test_hello(driver: LocalDriver) -> None:
    got = driver.call("hello", protocol=PROTOCOL).result
    assert got["protocol"] == PROTOCOL and got["app"] == "plain" and got["platform"] == "offscreen"
    assert "click" in got["methods"]


def test_state(driver: LocalDriver, plain: Plain) -> None:
    got = driver.call("state").result
    assert got["message"] == "ready" and got["busy"] == [] and got["modal"] is None


def test_tree(driver: LocalDriver) -> None:
    nodes = driver.call("tree").result
    text = outline(nodes)
    assert text.splitlines()[0] == 'plain [window] "Plain"'
    assert '    plain/panel/apply [button] "Apply"' in text
    assert '    plain/panel/off [button] "Off" disabled' in text
    assert "gone" not in text  # hidden
    assert '    plain/panel/kind [choice] "alpha" 3 rows, current "alpha"' in text
    assert '    plain/panel/count [number] "0" = 0 (0..50)' in text
    paths = {node["path"] for node in walk(nodes)}
    assert {"plain/panel/apply", "plain/menu_file", "plain/panel/rows"} <= paths
    assert "plain/menu_file/save" not in paths  # a closed menu shows its count only
    assert "plain/panel/canvas/search_menu" not in paths


@pytest.mark.parametrize("everything", [False, True])
def test_an_outline_line_starts_with_its_target(driver: LocalDriver, everything: bool) -> None:
    nodes = driver.call("tree", all=everything).result
    for node, row in zip(walk(nodes), outline(nodes).splitlines(), strict=True):
        named = driver.call("tree", root=row.split()[0], depth=0, all=True).result
        assert named[0]["ref"] == node["ref"], row


def test_a_window_reads_as_its_title_shows(driver: LocalDriver, plain: Plain) -> None:
    plain.window.setWindowTitle("a.toml[*] - Plain")
    assert driver.call("tree", depth=0).result[0]["text"] == "a.toml - Plain"
    plain.window.setWindowModified(True)
    assert driver.call("tree", depth=0).result[0]["text"] == "a.toml* - Plain"


def test_tree_all_and_root(driver: LocalDriver) -> None:
    everything = {node["path"] for node in walk(driver.call("tree", all=True).result)}
    assert {
        "plain/panel/gone",
        "plain/menu_file/save",
        "plain/menu_file/menu_recent/first",
        "plain/panel/canvas/search_menu/search",  # a closed context menu's own control
        "plain/notes/close",  # a dialog's path goes on through its window
    } <= everything
    root = driver.call("tree", root="plain/menu_file", all=True, depth=1).result[0]
    assert [child["text"] for child in root["children"]] == ["Save", "Recent"]
    assert root["children"][1]["children"] == []


def test_a_menu_bar_overflow_is_no_menu_of_its_own(driver: LocalDriver, plain: Plain) -> None:
    plain.window.menuBar().resize(10, 20)  # File no longer fits: Qt files it under ">>"
    listed = [node["path"] for node in walk(driver.call("tree", all=True).result)]
    assert listed.count("plain/menu_file") == 1


def test_find(driver: LocalDriver) -> None:
    found = driver.call("find", text="row").result
    assert [node["path"] for node in found] == ["plain/panel/rows"]
    assert driver.call("find", role="check").result[0]["text"] == "Snap"
    assert driver.call("find", name="gone").result == []
    assert driver.call("find", name="gone", all=True).result[0]["state"]["visible"] is False


def test_items(driver: LocalDriver) -> None:
    rows = driver.call("items", target="plain/panel/rows", start=3, count=5).result
    assert rows["count"] == 5 and [row["index"] for row in rows["rows"]] == [3, 4]
    tree = driver.call("items", target="plain/panel/outline").result
    assert [(row["text"], row.get("depth", 0)) for row in tree["rows"]] == [
        ("top", 0),
        ("inner", 1),
        ("bottom", 0),
    ]
    grid = driver.call("items", target="plain/panel/grid").result
    assert grid["rows"][1]["columns"] == ["1.0", "1.1"]
    canvas = driver.call("items", target="plain/panel/canvas").result
    assert [row["text"] for row in canvas["rows"]] == ["left", "right"]


def test_a_menu_lists_its_entries(driver: LocalDriver, plain: Plain) -> None:
    rows = driver.call("items", target="plain/menu_file").result["rows"]
    assert [(row["text"], row["target"]) for row in rows] == [
        ("Save", "plain/menu_file/save"),
        ("Recent", "plain/menu_file/menu_recent"),
    ]
    first = driver.call("items", target=rows[1]["target"]).result["rows"][0]
    driver.call("click", target=first["target"])
    assert plain.window.log == ["recent first"]


def test_click(driver: LocalDriver, plain: Plain) -> None:
    reply = driver.call("click", target="plain/panel/apply")
    assert plain.window.log == ["apply"]
    assert reply.result["target"]["path"] == "plain/panel/apply"
    assert reply.idle is not None and reply.idle["ok"]
    driver.call("click", target="plain/panel/snap")
    assert plain.window.check.isChecked()
    driver.call("click", target={"role": "button", "text": "Tile label"})
    assert plain.window.log[-1] == "tile"
    driver.call("click", target="plain/panel/rows", item="row 2", double=True)
    assert plain.window.log[-1] == "open row 2"


def test_click_waits_for_a_timer(driver: LocalDriver, plain: Plain) -> None:
    reply = driver.call("click", target="plain/panel/later")
    assert plain.window.log == ["late"] and reply.idle is not None and reply.idle["ms"] >= 150


def test_click_a_menu_action(driver: LocalDriver, plain: Plain) -> None:
    driver.call("click", target="plain/menu_file/save")
    driver.call("click", target="plain/menu_file/menu_recent/first")
    assert plain.window.log == ["save", "recent first"]


def test_right_click_opens_a_context_menu(driver: LocalDriver, plain: Plain) -> None:
    reply = driver.call("click", target="plain/panel/rows", item=1, button="right")
    assert reply.events is not None and reply.events["popup"] is not None
    driver.call("click", target={"role": "action", "text": "Remove"})
    assert plain.window.log == ["remove"]


def test_non_ascii_text_is_typed_as_key_events(driver: LocalDriver, plain: Plain) -> None:
    driver.call("type", target="plain/panel/note", text="Zinogre \u00e4 \u00e9", replace=True)
    assert plain.window.field.text() == "Zinogre \u00e4 \u00e9"


def test_type(driver: LocalDriver, plain: Plain) -> None:
    driver.call("type", target="plain/panel/note", text="hello", submit=True)
    assert plain.window.log == ["note hello"]
    driver.call("type", target="plain/panel/note", text="bye", replace=True)
    assert plain.window.field.text() == "bye"
    driver.call("type", target="plain/panel/count", text="12", replace=True, submit=True)
    assert plain.window.number.value() == 12


def test_key(driver: LocalDriver, plain: Plain) -> None:
    driver.call("key", target="plain/panel/note", keys="Ctrl+S")
    assert plain.window.log == ["save"]
    driver.call("key", keys="Ctrl+S")  # to the focused control
    native = QKeySequence("Ctrl+S").toString(QKeySequence.SequenceFormat.NativeText)
    driver.call("key", keys=native)  # as Help > Keyboard shortcuts writes it
    assert plain.window.log == ["save", "save", "save"]
    with pytest.raises(DriverError, match="bad_params"):
        driver.call("key", keys="Ctrl+Nothing")


def test_select(driver: LocalDriver, plain: Plain) -> None:
    driver.call("select", target="plain/panel/kind", item="gamma")
    assert plain.window.choice.currentText() == "gamma"
    driver.call("select", target="plain/panel/kind", item=0)
    assert plain.window.choice.currentText() == "alpha"
    driver.call("select", target="plain/panel/rows", item="row 3")
    assert plain.window.rows.currentRow() == 3
    driver.call("select", target="plain/panel/tabs", item="Two")
    assert plain.window.tabs.currentIndex() == 1
    driver.call("select", target="plain/panel/grid", item=[1, 1])
    assert plain.window.grid.currentRow() == 1


def test_drag(driver: LocalDriver, plain: Plain) -> None:
    slider = plain.window.slider
    ends = {"from": [2, 5], "to": [slider.width() - 2, 5]}
    driver.call("drag", target="plain/panel/level", **ends)
    assert slider.value() == 100


def test_scroll(driver: LocalDriver, plain: Plain) -> None:
    driver.call("scroll", target="plain/panel/count", delta=120)
    assert plain.window.number.value() == 1


def test_shot(driver: LocalDriver, tmp_path: Path) -> None:
    path = Path(driver.call("shot", target="plain/panel/apply").result)
    assert path.parent == tmp_path / "shots" and path.name.endswith("apply.png")
    assert not QImage(str(path)).isNull()
    window = QImage(driver.call("shot", target="window").result)
    assert window.width() > 300
    assert not QImage(driver.call("shot", target="screen").result).isNull()


def test_wait(driver: LocalDriver, plain: Plain) -> None:
    assert driver.call("wait").result["idle"]["ok"]
    plain.window.slow_until = 1e18  # never idle
    with pytest.raises(DriverError) as error:
        driver.call("wait", timeout=0.1)
    assert error.value.code == "timeout" and error.value.data["busy"] == ["slow job"]
    plain.window.slow_until = 0.0
    held = {"target": "plain/panel/snap", "state": {"checked": False}}
    assert driver.call("wait", **{"for": held}, timeout=0.5).result["ms"] >= 0
    never = {"target": "plain/panel/snap", "state": {"checked": True}}
    with pytest.raises(DriverError, match="timeout"):
        driver.call("wait", **{"for": never}, timeout=0.1)


def test_reset(driver: LocalDriver, plain: Plain) -> None:
    first = plain.window
    driver.call("reset", args=["--quiet"])
    assert plain.resets == 1 and plain.window is not first and plain.window.isVisible()
    assert plain.reset_args == ["--quiet"]
    with pytest.raises(DriverError, match="bad_params"):
        driver.call("reset", args="--quiet")


def test_quit_closes_the_windows(driver: LocalDriver, plain: Plain) -> None:
    driver.call("quit")
    assert not plain.window.isVisible()


def test_slow_job_holds_the_reply(driver: LocalDriver) -> None:
    reply = driver.call("click", target="plain/panel/slow")
    assert reply.idle is not None and reply.idle["ok"] and reply.idle["ms"] >= 300
    short = driver.call("click", target="plain/panel/slow", timeout=0.05)
    assert short.idle is not None and not short.idle["ok"] and short.idle["busy"] == ["slow job"]


@pytest.mark.qt_no_exception_capture
def test_an_exception_is_an_event(driver: LocalDriver, plain: Plain) -> None:
    reply = driver.call("click", target="plain/panel/fail")
    assert reply.events is not None
    errors = reply.events["errors"]
    assert errors[0]["source"] == "exception" and "the fail button" in errors[0]["message"]


def test_changed_and_message(driver: LocalDriver, plain: Plain) -> None:
    plain.window.apply.clicked.connect(lambda: plain.window.status.setText("applied"))
    reply = driver.call("click", target="plain/panel/apply")
    assert reply.events is not None
    assert reply.events["message"] == "applied" and "plain/panel/status" in reply.events["changed"]


def test_a_modal_is_rejected_and_said(driver: LocalDriver, plain: Plain) -> None:
    with pytest.raises(ModalOpened) as opened:
        driver.call("click", target="plain/panel/ask")
    assert opened.value.title in ("Sure?", "Apply it?") and plain.window.answers == ["no"]


def test_a_modal_is_said_by_its_title_as_shown(driver: LocalDriver, plain: Plain) -> None:
    dialog = QDialog(plain.window)
    dialog.setWindowTitle("a.toml[*]")
    plain.window.apply.clicked.connect(dialog.open)
    with pytest.raises(ModalOpened) as opened:
        driver.call("click", target="plain/panel/apply")
    assert opened.value.title == "a.toml"


def test_a_widget_pending_deletion_is_gone(driver: LocalDriver, plain: Plain) -> None:
    plain.window.apply.deleteLater()
    paths = {node["path"] for node in walk(driver.call("tree", all=True).result)}
    assert "plain/panel/apply" not in paths and "plain/panel/off" in paths


@pytest.mark.parametrize(
    ("method", "params", "code"),
    [
        ("click", {"target": "plain/panel/gone"}, "hidden"),
        ("click", {"target": "plain/panel/off"}, "disabled"),
        ("click", {"target": "plain/panel/status"}, "not_interactive"),
        ("click", {"target": "plain/panel/twin"}, "ambiguous"),
        ("click", {"target": "plain/panel/nothing"}, "not_found"),
        ("click", {}, "bad_params"),
        ("click", {"target": "plain/panel/apply", "item": 0}, "not_interactive"),
        ("click", {"target": "plain/panel/rows", "item": "row 9"}, "not_found"),
        ("type", {"target": "plain/panel/note"}, "bad_params"),
        ("type", {"target": "plain/panel/apply", "text": "x"}, "not_interactive"),
        ("type", {"target": "plain/panel/kind", "text": "x"}, "not_interactive"),
        ("key", {"target": "plain/panel/note"}, "bad_params"),
        ("key", {"target": "plain/menu_file/save", "keys": "A"}, "not_interactive"),
        ("select", {"target": "plain/panel/kind"}, "bad_params"),
        ("drag", {"target": "plain/panel/level", "from": [1, 1]}, "bad_params"),
        (
            "drag",
            {"target": "plain/menu_file/save", "from": [1, 1], "to": [2, 2]},
            "not_interactive",
        ),
        ("scroll", {"target": "plain/menu_file/save", "delta": 120}, "not_interactive"),
        ("tree", {"depth": "x"}, "bad_params"),
        ("wait", {"for": {"target": "plain/panel/snap", "state": 1}}, "bad_params"),
        ("wait", {"for": {"state": {}}}, "bad_params"),
    ],
)
def test_what_a_user_could_not_do_is_refused(
    driver: LocalDriver, method: str, params: dict[str, object], code: str
) -> None:
    with pytest.raises(DriverError) as refused:
        driver.call(method, params)
    assert refused.value.code == code


def test_a_menu_opens_and_a_click_outside_closes_it(driver: LocalDriver, plain: Plain) -> None:
    opened = driver.call("click", target="plain/menu_file")
    assert opened.events is not None and opened.events["popup"] is not None
    screen = QImage(driver.call("shot", target="screen").result)
    assert screen.size() == plain.window.size()
    closed = driver.call("click", target="plain/panel/apply")
    assert closed.events is not None and closed.events["popup"] is None
    assert plain.window.log == ["apply"]


def test_drag_between_canvas_items(driver: LocalDriver) -> None:
    ends = {"from": {"item": "left"}, "to": {"item": "right"}}
    assert driver.call("drag", target="plain/panel/canvas", **ends).idle == {
        "ok": True,
        "ms": pytest.approx(0, abs=200),
        "busy": [],
    }


def test_qt_messages_and_caught_failures_are_events(driver: LocalDriver, plain: Plain) -> None:
    def broken() -> None:
        plain.caught += 1
        plain.window.status.setText("apply: broken")
        qWarning("a warning")
        qCritical("a critical")

    plain.window.apply.clicked.connect(broken)
    events = driver.call("click", target="plain/panel/apply").events
    assert events is not None
    assert events["errors"][0] == {"source": "app", "count": 1, "message": "apply: broken"}
    assert any(error["message"] == "a critical" for error in events["errors"])
    assert any("a warning" in str(warning) for warning in events["warnings"])


def test_a_pick_that_deletes_its_combo_is_no_error(driver: LocalDriver, plain: Plain) -> None:
    choice = plain.window.choice
    choice.currentIndexChanged.connect(lambda: choice.deleteLater())
    reply = driver.call("select", target="plain/panel/kind", item="gamma")
    assert (reply.events or {}).get("errors") == []
