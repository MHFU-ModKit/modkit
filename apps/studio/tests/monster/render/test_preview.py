# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A move in miniature: its clips once each in turn, the body inside the picture, the camera
following it."""

from collections.abc import Callable
from typing import Any

import numpy as np
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.preview import MovePreview

Lit = Callable[[Any, Any], int]
STEP = 1 / 30


def test_each_clip_once_in_turn(gl_context: Any, rig: Scene) -> None:
    preview = MovePreview(gl_context, (80, 60))
    try:
        preview.show(rig, [rig.clip(1), rig.clip(2)])
        seen = [preview.clip_index]
        for _ in range(120):
            preview.advance(STEP)
            if preview.clip_index != seen[-1]:
                seen.append(preview.clip_index)
        assert seen[:4] == [0, 1, 0, 1], "the looping walk plays once too"
    finally:
        preview.release()


def test_the_body_fills_the_picture_and_stays_in_it(gl_context: Any, rig: Scene) -> None:
    preview = MovePreview(gl_context, (160, 110))
    try:
        preview.viewport.show_ground = False
        preview.show(rig, [rig.clip(1), rig.clip(2)])
        background = np.round(np.asarray(preview.viewport.background[:3]) * 255)
        for _ in range(60):
            preview.advance(STEP)
            body_pixels = (
                np.abs(preview.picture()[..., :3].astype(int) - background).max(axis=2) > 12
            ).nonzero()
            y_values, x_values = body_pixels
            assert (
                y_values.min() > 0
                and x_values.min() > 0
                and y_values.max() < 109
                and x_values.max() < 159
            )
            assert (
                max(
                    (x_values.max() - x_values.min()) / 160, (y_values.max() - y_values.min()) / 110
                )
                > 0.5
            )
    finally:
        preview.release()


def test_the_camera_follows_the_walk(gl_context: Any, rig: Scene, lit: Lit) -> None:
    preview = MovePreview(gl_context, (160, 110))
    try:
        preview.show(rig, [rig.clip(1)])
        start, first = preview.viewport.camera.target.copy(), preview.picture()
        for _ in range(8):
            preview.advance(STEP)
        moved = preview.viewport.camera.target - start
        assert moved[2] > 50 and abs(moved[1]) < 1e-9, "along +Z, at one height"
        assert lit(first, preview.viewport.background) > 0 and not np.array_equal(
            first, preview.picture()
        )
    finally:
        preview.release()
