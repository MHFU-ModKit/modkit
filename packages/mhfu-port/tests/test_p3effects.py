# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port import p3effects
from mhfu_port.testing import effect_package
from mhp_formats import Pac


def test_an_emitter():
    once, left = p3effects.emitters(effect_package(), 0)
    assert (once.order, once.count) == (0, 1)
    assert (left.every, left.count, left.life, left.model, left.mesh) == (6, 0, 12, 6, 3)
    assert (left.start, left.end) == pytest.approx((2.0, 3.0))
    assert (left.alpha, left.color) == (200, (10, 20, 30))
    assert (left.glows, left.rides, left.faces) == (True, False, True)


@pytest.mark.parametrize(
    ("flags", "shown"), [(0x1001, (100, False)), (0x2001, (100, True)), (0x4001, (200, True))]
)
def test_how_strong_a_blend_is(flags, shown):
    _, left = p3effects.emitters(effect_package(flags=flags), 0)
    assert (left.alpha, left.glows) == shown


def test_a_trail_never_stops():
    left = p3effects.trail(effect_package(), [7, 0])
    assert left is not None and left.count == 0
    assert p3effects.trail(effect_package(count=1), [0]) is None
    assert p3effects.trail(effect_package(every=2048), [0]) is None
    assert p3effects.trail(b"", [0]) is None


@pytest.mark.parametrize(
    ("model", "flags", "shown"), [(6, 0, True), (0, 1, True), (0, 0, False), (5, 1, False)]
)
def test_a_trail_of_a_model_that_is_known(model, flags, shown):
    package = effect_package(model=model, flags=flags)
    assert (p3effects.trail(package, [0]) is not None) == shown


@pytest.mark.parametrize(
    ("file", "effect", "left"),
    [
        (5354, 0, (5, 10, p3effects.OWN, 3, False, False, False)),
        (5359, 0, (6, 11, p3effects.COMMON, 32, True, False, True)),
        (5339, 17, (6, 6, p3effects.OWN, 16, True, True, False)),
    ],
)
def test_what_donors_leave_behind(p3rd, file, effect, left):
    package = Pac.from_bytes(p3rd.read(file)).entries[p3effects.PACKAGE]
    got = p3effects.trail(package, [effect])
    assert got is not None
    assert (got.every, got.life, got.model, got.mesh, got.glows, got.rides, got.faces) == left
