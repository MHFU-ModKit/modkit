# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 cluster C: a picked collision triangle shows its class and surface buttons in Selection, and
is outlined in the view (wall_climbable -03, -06, -07; wall_climbable_live -01, -07, -08)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.edit import COLLISION, CollisionSelection
from mhfu_map_edit.fixtures import atlas, game
from mhfu_map_edit.scene import CLASS_NAMES, CLIMB, WALL
from mhfu_studio.map.panels.selection import SelectionPanel
from mhfu_studio.map.render.overlays import CLASS_COLORS
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.overlay import Recorder
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from PySide6.QtWidgets import QDockWidget
from ui_driver.qt.local import LocalDriver

__all__ = ["atlas", "game"]

Make = Callable[..., Window]
WALL_TRIANGLE = (0, 1)


@pytest.fixture(autouse=True)
def _no_game_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monkeypatch.delenv("MHP3RD_DATA", raising=False)


def picked_window(make_window: Make, game: Extracted, atlas: Atlas) -> tuple[Window, MapWorkspace]:
    """A window on a loaded area with the wall triangle picked in Pick: Collision."""
    maps = MapWorkspace(game, atlas)
    maps.load_stage(139, row=0)
    window = make_window(maps, native=False)
    for dock in window.findChildren(QDockWidget):
        if dock.objectName().startswith("map/"):
            dock.show()
    maps.tools.set_kind(COLLISION)
    maps.tools.select_collision(CollisionSelection([WALL_TRIANGLE]))
    window.sync()
    return window, maps


def white(maps: MapWorkspace) -> int:
    """How many pixels of the drawn view are white."""
    assert maps.viewport is not None
    maps.viewport.draw()
    return int((maps.viewport.target.read()[:, :, :3].min(axis=2) > 250).sum())


def text_of(driver: LocalDriver, target: str) -> str:
    return str(driver.raw("tree", {"root": target}))


def test_the_selection_dock_offers_the_surface(
    make_window: Make, game: Extracted, atlas: Atlas, tmp_path: Path
) -> None:
    window, maps = picked_window(make_window, game, atlas)
    assert maps.scene is not None
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path) as driver:
        shown = text_of(driver, "studio/map/Selection")
        assert "climb10" in shown and "climb9" in shown and "unclimb" in shown
        assert "wall" in shown and "vines" in shown and "rock" in shown
        driver.raw("click", {"target": "studio/map/Selection/climb10"})
    assert WALL_TRIANGLE in maps.scene.climbable()
    window.sync()
    (panel,) = window.findChildren(SelectionPanel)
    assert panel.what.text() == "2 collision triangles: climbable"  # the whole flat wall


def test_the_pick_is_outlined_and_keeps_its_class_colour(
    gl_context: Any, game: Extracted, atlas: Atlas
) -> None:
    maps = MapWorkspace(game, atlas)
    maps.setup(gl_context)
    maps.tools.set_kind(COLLISION)
    white_unpicked = white(maps)
    maps.tools.select_collision(CollisionSelection([WALL_TRIANGLE]))
    assert maps.viewport is not None and maps.viewport.collision is not None
    overlay = maps.viewport.collision
    assert white(maps) > white_unpicked + 20, "the outline shows, scenery in front or not"
    assert maps.session is not None
    maps.perform("climb", maps.session.set_climbable, [WALL_TRIANGLE], True, 10)
    maps.sync_renderer()
    chunk, tri = WALL_TRIANGLE
    data = np.frombuffer(overlay._fill[chunk][0].read(), "f4").reshape(-1, 7)
    colour = data[tri * 3, 3:6]
    assert (colour >= np.array(CLASS_COLORS[CLIMB], "f4") - 1e-6).all()
    assert colour[2] < 1.0  # the climbable colour, brighter, not the flat white of old
    maps.tools.select_collision(CollisionSelection([]))
    assert white(maps) == white_unpicked
    maps.close()


def test_the_view_names_the_collision_colours(
    gl_context: Any, game: Extracted, atlas: Atlas
) -> None:
    maps = MapWorkspace(game, atlas)
    viewport = maps.setup(gl_context)
    maps.load_stage(139, row=0)

    def legend() -> set[str]:
        overlay = Recorder()
        maps.paint(overlay)
        return set(overlay.texts()) & set(CLASS_NAMES.values())

    assert not legend()
    maps.tools.set_kind(COLLISION)
    assert {"floor", "wall"} <= legend()
    assert viewport.collision is not None
    viewport.collision.set_class(WALL, False)
    assert "wall" not in legend()
    maps.close()
