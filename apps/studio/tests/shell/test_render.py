# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import contextlib
from typing import Any

import moderngl
import numpy as np
import pytest
from mhfu_studio.harness import selftest
from mhfu_studio.shell.camera import Mat
from mhfu_studio.shell.context import standalone
from mhfu_studio.shell.lines import Lines, tinted
from mhfu_studio.shell.shaders import LINE_FS, LINE_VS, line_program, program, uniform
from mhfu_studio.shell.target import Target, write_png
from mhfu_studio.shell.viewport import Viewport, depth_write_off

RED = (1.0, 0.0, 0.0, 1.0)
BLUE = (0.0, 0.0, 1.0, 1.0)


class Upper(Viewport):
    """A red triangle over the upper half of clip space."""

    def __init__(self, ctx: moderngl.Context, samples: int = 0) -> None:
        super().__init__(ctx, (64, 32), samples)
        self.tri = Lines(ctx, ctx.TRIANGLES)
        self.tri.set([(-1, 0.1, 0), (1, 0.1, 0), (0, 1, 0)], RED)

    def draw_scene(self, mvp: Mat) -> None:
        self.tri.render(np.eye(4))

    def release(self) -> None:
        self.tri.release()
        super().release()


@pytest.mark.parametrize("samples", [0, 4])
def test_read_is_upright(gl_context: Any, samples: int) -> None:
    with Upper(gl_context, samples) as viewport:
        viewport.draw()
        img = viewport.target.read()
    assert img.shape == (32, 64, 4)
    assert img[2, 32, 0] == 255 and img[29, 32, 0] < 40


def test_draw_restores_the_bound_framebuffer(gl_context: Any) -> None:
    other = Target(gl_context, (8, 8), 0)
    with Upper(gl_context) as viewport:
        other.use()
        bound = gl_context.fbo
        viewport.draw()
        assert gl_context.fbo is bound
        assert gl_context.viewport == (0, 0, 8, 8)
    other.release()


def test_resize_and_release(gl_context: Any) -> None:
    target = Target(gl_context, (0, 0), 64)
    assert target.size == (1, 1) and target.samples <= 64
    assert target.resize((10, 4)) and not target.resize((10, 4))
    target.release()
    with pytest.raises(RuntimeError):
        _ = target.texture


def test_lines(gl_context: Any) -> None:
    lines = Lines(gl_context)
    with pytest.raises(ValueError):
        lines.set(np.zeros((3, 3)), np.zeros((2, 4)))
    lines.set(*tinted(np.zeros((4, 3)), RED))
    assert lines.count == 4
    lines.clear()
    lines.render(np.eye(4))
    lines.release()


def test_program_cache(gl_context: Any) -> None:
    assert line_program(gl_context) is program(gl_context, LINE_VS, LINE_FS)
    with pytest.raises(KeyError):
        uniform(line_program(gl_context), "u_nothing")
    with pytest.raises(RuntimeError, match="compile"):
        program(gl_context, LINE_VS, "#version 330 core\nvoid main() { nope; }")


def centre(target: Target) -> tuple[int, ...]:
    height, width = (size // 2 for size in target.read().shape[:2])
    return tuple(int(value) for value in target.read()[height, width, :3])


def test_depth_write_off_lets_what_is_behind_show(gl_context: Any) -> None:
    """A near layer drawn first hides a far one only while depth is written."""
    near, far = (Lines(gl_context, gl_context.TRIANGLES) for _ in range(2))
    corners = np.array([[-1.0, -1.0], [3.0, -1.0], [-1.0, 3.0]])
    for layer, depth, colour in ((near, 0.0, RED), (far, 0.5, BLUE)):
        layer.set(*tinted(np.column_stack([corners, np.full(3, depth)]), colour))
    target = Target(gl_context, (8, 8), 0)
    gl_context.enable(gl_context.DEPTH_TEST)
    seen = []
    for writes in (contextlib.nullcontext(), depth_write_off(gl_context)):
        target.use()
        target.clear((0.0, 0.0, 0.0, 1.0))
        with writes:
            near.render(np.eye(4))
        far.render(np.eye(4))
        seen.append(centre(target))
    assert seen == [(255, 0, 0), (0, 0, 255)]
    for resource in (near, far, target):
        resource.release()


def test_selftest_draws(gl_context: Any, tmp_path: Any) -> None:
    shots = selftest.render(gl_context, (160, 120), 4)
    background = np.round(np.array(shots.clear[:3]) * 255)
    for name, img in shots.images.items():
        drawn = (np.abs(img[:, :, :3] - background).max(axis=2) > 12).mean()
        assert 0.05 < drawn < 0.9, name
    assert not np.array_equal(shots.images["front"], shots.images["top"])
    assert write_png(tmp_path / "a" / "b.png", shots.images["top"]).stat().st_size > 100


def test_standalone_hands_the_context_back(gl_context: Any) -> None:
    with standalone() as other:
        assert other is not gl_context
    with Upper(gl_context) as viewport:
        viewport.draw()
        assert viewport.target.read()[2, 32, 0] == 255
