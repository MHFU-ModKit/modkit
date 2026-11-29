# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A map workspace on a viewport and a Studio over it."""

from collections.abc import Iterator
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio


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
