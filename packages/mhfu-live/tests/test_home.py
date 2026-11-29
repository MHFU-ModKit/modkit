# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import itertools

import pytest
from mhfu import addresses
from mhfu_live import home, travel
from mhfu_live import navigation as nav

PLAYER_AT = addresses.PLAYER_ENTITY + addresses.ENTITY.TRANSLATION


def place_player(fake, x, z):
    fake.poke("3f", PLAYER_AT, x, 0.0, z)


class Walks(list):
    """Where walks and creeps went; a creep toward a point in `misses` stops short."""

    def __init__(self):
        super().__init__()
        self.misses = set()


@pytest.fixture
def walks(monkeypatch, fake):
    """Walks teleport the player."""
    log = Walks()

    def walk_to(live_session, x, z, **kwargs):
        log.append((x, z))
        place_player(fake, x, z)
        return nav.Walk(True, (x, z), 0.0, 0.0, "arrived")

    def creep_to(live_session, x, z, **kwargs):
        if (x, z) in log.misses:
            return False
        walk_to(live_session, x, z)
        return True

    monkeypatch.setattr(nav, "walk_to", walk_to)
    monkeypatch.setattr(
        nav,
        "walk_path",
        lambda session, points, **kwargs: [walk_to(session, *point) for point in points],
    )
    monkeypatch.setattr(nav, "creep_to", creep_to)
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM)
    place_player(fake, *home.ROOM_CENTRE)
    return log


def test_in_home(live_session, fake):
    place_player(fake, *home.ROOM_CENTRE)
    assert home.in_home(live_session)
    place_player(fake, *home.DOOR_XZ)
    assert not home.in_home(live_session)


def test_enter_and_leave(live_session, fake, walks):
    place_player(fake, 11157.0, 12273.0)
    fake.on_press.append(lambda _: place_player(fake, *home.ROOM_CENTRE))
    assert home.enter(live_session)
    fake.on_press[:] = [lambda _: place_player(fake, *home.DOOR_XZ)]
    assert home.leave(live_session)
    assert fake.presses == ["square", "square"]


def test_stand_at_tries_the_next_approach(live_session, fake, walks):
    exit_ = home.FIXTURES["exit"]
    walks.misses.add(exit_.creep[0])
    assert home.stand_at(live_session, "exit")
    assert walks == [home.ROOM_CENTRE, *exit_.walk, exit_.creep[1]]


def test_stand_at_misses(live_session, fake, walks):
    walks.misses.update(home.FIXTURES["bed"].creep)
    assert not home.stand_at(live_session, "bed")
    with pytest.raises(KeyError, match="bed"):
        home.stand_at(live_session, "sofa")


def test_open_and_close_the_item_box(live_session, fake, walks):
    fake.on_press.append(
        lambda button: fake.poke(
            "I",
            addresses.SCENE_OBJECT,
            addresses.SCENE_ITEM_BOX_MENU if button == "square" else addresses.SCENE_PROMPT,
        )
    )
    assert home.open_item_box(live_session)
    assert home.close_menu(live_session)
    assert fake.presses == ["square", "circle"]


def test_at_save_point(live_session, fake, walks):
    place_player(fake, *home.FIXTURES["bed"].zone)
    assert not home.at_save_point(live_session)
    flicker = itertools.cycle([addresses.SCENE_ROAM, addresses.SCENE_PROMPT + 0x40])
    fake.on_read.append(
        lambda addr: (
            addr == addresses.SCENE_OBJECT and fake.poke("I", addresses.SCENE_OBJECT, next(flicker))
        )
    )
    assert home.at_save_point(live_session)
    assert fake.presses == []


def test_travel_to(live_session, fake, walks, monkeypatch):
    monkeypatch.setattr(travel, "travel_to", lambda _, dest: dest == "farm")
    assert home.travel_to(live_session, "farm")
    place_player(fake, *home.DOOR_XZ)
    with pytest.raises(home.NotInHome):
        home.travel_to(live_session, "farm")
