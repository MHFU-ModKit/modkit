# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import dataclass
from typing import Any

from mhfu_studio.shell.gpu import ground_quad, upload_texture


@dataclass
class Swatch:
    width: int = 2
    height: int = 2
    rgba: bytes = bytes([255, 0, 0, 255]) * 4


def test_upload_texture(gl_context: Any) -> None:
    tex = upload_texture(gl_context, Swatch())
    assert tex.size == (2, 2)
    assert tex.read() == Swatch().rgba
    assert tex.repeat_x and tex.repeat_y
    tex.release()


def test_ground_quad_covers_the_square() -> None:
    quad = ground_quad(3.0)
    assert len(quad) == 6
    assert {(x, z) for x, _, z in quad} == {(-3, -3), (3, -3), (3, 3), (-3, 3)}
    assert {y for _, y, _ in quad} == {0}
