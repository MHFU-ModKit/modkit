# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable, Hashable, Sequence
from pathlib import Path
from typing import Any

import pytest
from mhfu_studio.shell import places, settings
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import FakeDocument
from mhfu_studio.shell.workspace import Choice, Shelf, Step, Warmup
from mhfu_studio.ui import dialogs, kit, steps
from mhfu_studio.ui.start import StartPage
from mhfu_studio.ui.testing import FakeWorkspace
from mhfu_studio.ui.window import Window
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QLabel, QPushButton

Make = Callable[..., Window]


class Fresh(FakeWorkspace):
    """Nothing to show until "a" is chosen; two steps, the first done once a document is open."""

    def __init__(self, name: str = "map", suffix: str = ".toml") -> None:
        super().__init__(name, suffix)
        self.warm: Warmup | None = None

    def shown(self) -> Hashable | None:
        return None if self.doc is None else self.doc.path

    def start(self) -> Sequence[Shelf]:
        area = Choice("Area A", "Loads area A", key="a", detail="st001", group="Map one")
        return (Shelf("Pick", (area,), "More in the Areas panel", ("Open…", "Opens a file")),)

    def choose(self, key: str) -> None:
        self.doc = FakeDocument(Path(key))

    def warmup(self, path: Path) -> Warmup | None:
        return self.warm

    def next_steps(self) -> Sequence[Step]:
        if self.doc is None:
            return ()
        return (Step("Pick it", bool(self.doc.history.value)), Step("Send", key="Ctrl+Return"))


@pytest.fixture
def none(monkeypatch: pytest.MonkeyPatch) -> None:
    for place in places.PLACES:
        monkeypatch.delenv(place.env, raising=False)
    monkeypatch.setattr(places.inject, "MEMSTICK_ROOTS", ())


def page(window: Window) -> StartPage:
    window.sync()
    assert window.stage.currentWidget() is window.start_page
    return window.start_page


def test_places_are_saved_settings(
    make_window: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    window = make_window(show=False)
    (tmp_path / "g" / "data_files").mkdir(parents=True)
    assert window.studio.remember(places.MHFU, tmp_path / "g")
    assert window.settings.value("places/mhfu") == str(tmp_path / "g")
    assert places.find(places.MHFU).source == "saved"
    settings.store.put("places/mhfu", None)
    assert window.settings.value("places/mhfu") is None


def test_shows_in_the_views_place(make_window: Make, none: None) -> None:
    window = make_window(Fresh(), FakeWorkspace("monster"))
    start_page = page(window)
    assert kit.missing_tips(start_page) == [] and set(start_page.choose) == {
        "mhfu",
        "mhp3rd",
        "memstick",
    }
    text = [label.text() for label in start_page.findChildren(QLabel)]
    assert "No MHFU extraction found" in text
    assert "Maps and monsters need the MHFU extraction." in text
    assert [tile.label.text() for tile in start_page.tiles] == ["Area A"] and "Map one" in text
    assert not start_page.busy.isVisibleTo(start_page)  # nothing opens
    window.studio.switch("monster")
    window.sync()
    assert window.stage.currentWidget() is window.view  # a workspace that always has a view


def test_choose_a_folder(
    make_window: Make,
    none: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asked: list[Any],
) -> None:
    window = make_window(Fresh())
    start_page = page(window)
    (tmp_path / "g" / "data_files").mkdir(parents=True)
    monkeypatch.setattr(dialogs, "ask_folder", lambda parent, place: tmp_path / "g")
    start_page.choose["mhfu"].click()
    assert window.settings.value("places/mhfu") == str(tmp_path / "g") and asked == []
    start_page = page(window)
    labels = [label.text() for label in start_page.findChildren(QLabel)]
    assert any(text.endswith("/g (chosen)") for text in labels)
    monkeypatch.setattr(dialogs, "ask_folder", lambda parent, place: tmp_path / "nope")
    start_page.choose["mhp3rd"].click()
    assert asked and asked[-1][0] == "Not used" and window.settings.value("places/mhp3rd") is None


def test_pick_back_and_recent(make_window: Make, none: None, tmp_path: Path) -> None:
    window = make_window(Fresh())
    page(window).tiles[0].click()
    window.sync()
    assert window.stage.currentWidget() is window.view and window.studio.active.document is not None
    window.start_action.trigger()
    back = [
        button
        for button in page(window).findChildren(QPushButton)
        if button.text().startswith("Back to")
    ]
    assert len(back) == 1
    back[0].click()
    window.sync()
    assert window.stage.currentWidget() is window.view
    doc = tmp_path / "d" / "x.toml"
    doc.parent.mkdir()
    doc.write_text("a")
    assert window.studio.open(doc)
    window.start_action.trigger()
    assert [tile.label.text() for tile in page(window).tiles] == ["Area A", "d/x.toml"]


def test_waits_for_the_warmup(make_window: Make, none: None, tmp_path: Path) -> None:
    workspace = Fresh()
    gate: list[bool] = []
    workspace.warm = Warmup("Warming it up", lambda: gate)
    window = make_window(workspace)
    doc = tmp_path / "x.toml"
    doc.write_text("a")
    assert not window.studio.open_later(doc)
    start_page = page(window)
    assert start_page.busy.isVisibleTo(start_page) and window.studio.opening is not None
    window.studio.wait()
    window.sync()
    assert window.stage.currentWidget() is window.view and workspace.document is not None


def test_next_steps(make_window: Make, none: None, qtbot: Any) -> None:
    workspace = Fresh()
    window = make_window(workspace, FakeWorkspace("monster"))
    assert not window.steps.isVisibleTo(window)
    window.studio.choose(Choice("A", "", key="a"))
    window.sync()
    assert window.steps.isVisibleTo(window) and kit.missing_tips(window.steps) == []
    texts = [label.text() for label in window.steps.labels]
    assert texts[0] == "1 Pick it" and texts[1].startswith("2 Send (")
    assert window.steps.labels[0].property("role") == "next"
    workspace.add_item()
    window.sync()
    done = window.steps.labels[0]
    assert done.text().startswith(steps.TICK) and done.toolTip() == "Done: Pick it"  # or a tick
    assert window.steps.labels[1].property("role") == "next"
    window.steps.close_button.click()
    window.sync()
    assert not window.steps.isVisibleTo(window) and not window.steps_action.isChecked()
    assert window.settings.value("steps/map") == "hidden"
    window.steps_action.trigger()
    window.sync()
    assert window.steps.isVisibleTo(window) and window.settings.value("steps/map") is None
    qtbot.keyClick(window.view, Qt.Key.Key_Escape)  # the view keeps its keys


def test_done_steps_shrink_when_narrow(qtbot: Any) -> None:
    workspace = Fresh()
    workspace.choose("a")
    workspace.add_item()
    step_list = steps.Steps(Studio([workspace]))
    qtbot.addWidget(step_list)
    step_list.sync(False)
    step_list.resize(1000, 40)
    step_list.show()
    qtbot.waitExposed(step_list)
    wide = step_list.sizeHint().width()
    assert (
        step_list.labels[0].text() == f"{steps.TICK} Pick it"
        and step_list.minimumSizeHint().width() < 200
    )
    step_list.resize(wide - 1, 40)
    assert step_list.labels[0].text() == steps.TICK and step_list.labels[1].text().startswith(
        "2 Send"
    )
    step_list.resize(1000, 40)
    assert step_list.labels[0].text() == f"{steps.TICK} Pick it"


def test_a_later_run_comes_back(make_window: Make, none: None, tmp_path: Path) -> None:
    ini = QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat)
    ini.setValue("last/map", "choose:a")
    ini.sync()
    window = make_window(Fresh())  # its settings are that file
    assert window.studio.active.document is not None
    assert window.stage.currentWidget() is window.view
