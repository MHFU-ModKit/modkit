# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A map workspace on a viewport and a Studio over it."""

from collections.abc import Callable, Iterator
from typing import Any, TypeVar

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.atlas import Atlas
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui import kit
from PySide6.QtWidgets import QPushButton

Panel = TypeVar("Panel", bound=kit.Panel)


def shown(
    qtbot: Any,
    panel_class: Callable[[MapWorkspace, Studio], Panel],
    workspace: MapWorkspace,
    studio: Studio,
) -> Panel:
    """A synced `panel_class` the test closes with its window."""
    panel = panel_class(workspace, studio)
    qtbot.addWidget(panel)
    panel.sync()
    return panel


def click_button(panel: kit.Panel, text: str) -> None:
    """Clicks the button `text` as the window would: synced before and after."""
    panel.sync()
    push_button = next(
        push_button for push_button in panel.findChildren(QPushButton) if push_button.text() == text
    )
    assert push_button.isEnabled(), text
    push_button.click()
    panel.sync()


@pytest.fixture(autouse=True)
def _ui_setup(asked: list[Any], gl_back: None) -> None:
    """No question blocks; the GL context comes back after the test's windows close."""


@pytest.fixture
def workspace(gl_context: Any, game: Extracted, atlas: Atlas) -> Iterator[MapWorkspace]:
    map_workspace = MapWorkspace(game, atlas)
    map_workspace.setup(gl_context)
    assert map_workspace.viewport is not None
    map_workspace.viewport.resize((320, 200))
    yield map_workspace
    map_workspace.close()


@pytest.fixture
def studio(workspace: MapWorkspace) -> Studio:
    return Studio([workspace])
