# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every Qt test: no question blocks, and the GL context comes back (root conftest)."""

from typing import Any

import numpy as np
import pytest
from mhfu_port.testing import model_pac
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.skeleton import project
from mhfu_studio.monster.workspace import MonsterWorkspace
from PySide6.QtGui import QImage


@pytest.fixture(autouse=True)
def _ui_setup(asked: list[Any], gl_back: None) -> None:
    """No question blocks; the GL context comes back after the test's windows close."""


@pytest.fixture
def port() -> MonsterWorkspace:
    """The synthetic port, no viewport yet."""
    workspace = MonsterWorkspace()
    workspace.load(Scene.from_bytes(model_pac(), "t"))
    return workspace


def joints(workspace: MonsterWorkspace, size: tuple[int, int]) -> list[tuple[int, int, int]]:
    """Each joint on a `size` view: its index and pixel."""
    viewport = workspace.viewport
    assert viewport is not None and viewport.skeleton is not None
    points, ok = project(viewport.camera, viewport.skeleton.positions, size)
    return [
        (int(index), round(points[index][0]), round(points[index][1]))
        for index in np.flatnonzero(ok)
    ]


def assert_drawn(img: QImage, workspace: MonsterWorkspace) -> None:
    """Every joint on screen has a pixel near it that is not the background."""
    background = img.pixel(img.width() // 2, 2)
    found = joints(workspace, (img.width(), img.height()))
    assert found
    for index, x, y in found:
        near = {img.pixel(x + step_x, y + step_y) for step_x in (-1, 0, 1) for step_y in (-1, 0, 1)}
        assert near != {background}, f"joint {index} at {x},{y} is not drawn"
