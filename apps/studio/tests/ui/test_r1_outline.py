# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 clusters A and J: a target copied off `tree --outline` resolves, a menu lists its entries,
and the window reads as its title shows."""

from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from ui_driver.outline import outline, walk
from ui_driver.qt.local import LocalDriver
from ui_driver.qt.tree import resolve

from .test_names import show_everything

Make = Callable[..., Window]


def drive(window: Window, tmp_path: Path) -> LocalDriver:
    """A driver of `window`, as `studio --agent` serves it."""
    return LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path)


@pytest.fixture
def window(make_window: Make) -> Window:
    """The real window over both workspaces, the map in front."""
    return make_window(MapWorkspace(), MonsterWorkspace(), native=False)


@pytest.mark.parametrize("everything", [False, True])
def test_an_outline_line_starts_with_its_target(
    window: Window, tmp_path: Path, everything: bool
) -> None:
    """author_port-02, wall_climbable-01, wall_climbable_live-05: a copied line resolves."""
    show_everything(window)
    window.studio.show_start(True)  # its tiles too
    window.sync()
    with drive(window, tmp_path) as driver:
        nodes = driver.call("tree", all=everything).result
        walked = driver.backend.walk()
    rows = outline(nodes).splitlines()
    assert len(rows) > 40
    for node, row in zip(walk(nodes), rows, strict=True):
        assert resolve(walked, row.split()[0]).ref == node["ref"], row


def test_a_menu_lists_its_entries(window: Window, tmp_path: Path) -> None:
    """wall_climbable-02, wall_climbable_live-04: View lists Panels, Panels its panels."""
    with drive(window, tmp_path) as driver:
        view = driver.call("items", target="studio/menu_view").result["rows"]
        panels = next(row["target"] for row in view if row["text"] == "Panels")
        assert panels == "studio/menu_panels"
        rows = driver.call("items", target=panels).result["rows"]
        collision = next(row for row in rows if row["text"] == "Collision")
        assert collision["target"] == "studio/menu_panels/panel.collision"
        assert "selected" not in collision  # unticked: the panel is closed
        driver.call("click", target=collision["target"])
        dock = driver.call("tree", root="studio/map/Collision", depth=0).result[0]
    assert dock["state"]["visible"]


def test_the_window_reads_as_its_title_shows(make_window: Make, tmp_path: Path) -> None:
    """author_port-08, push_brain_live-08: no raw `[*]`; a star while unsaved."""
    with drive(make_window(), tmp_path) as driver:
        assert driver.call("tree", depth=0).result[0]["text"] == "no document - MHFU Studio"
        driver.call("click", target="studio/map/Items/add")
        assert driver.call("tree", depth=0).result[0]["text"] == "untitled map* - MHFU Studio"
