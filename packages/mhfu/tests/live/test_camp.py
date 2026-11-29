# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.live import camp
from mhfu.live import navigation as nav


@pytest.fixture
def moves(monkeypatch, fake):
    """Walks and pushes, recorded."""
    log = []
    monkeypatch.setattr(nav, "walk_to", lambda _, x, z, **kwargs: log.append((x, z)))
    monkeypatch.setattr(nav, "push", lambda _, heading, seconds, **kwargs: log.append(heading))
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_QUEST)
    return log


def box(fake, opens_on=1):
    """The supply box's grid opens on circle press `opens_on` and closes on the next circle."""

    def press(button):
        if button != "circle":
            return
        press_count = fake.presses.count("circle")
        grid = addresses.SCENE_SUPPLY_BOX if press_count == opens_on else addresses.SCENE_QUEST
        fake.poke("I", addresses.SCENE_OBJECT, grid)

    fake.on_press.append(press)


def test_open_box_sweeps_along_the_face(live_session, fake, moves):
    box(fake, opens_on=3)
    assert camp.open_box(live_session)
    x, z = camp.SNOWY_MOUNTAINS.stand
    assert moves == [(x, z), 0.0, (x + 40, z), 0.0, (x - 40, z), 0.0]


def test_open_box_gives_up(live_session, fake, moves):
    assert not camp.open_box(live_session, attempts=2)
    assert fake.presses == ["circle", "circle"]


def test_take_map(live_session, fake, moves):
    box(fake)
    assert camp.take_map(live_session)
    assert fake.presses == ["circle", "cross", "circle"]
    assert not camp.is_open(live_session)
