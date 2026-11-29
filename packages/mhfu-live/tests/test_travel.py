# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu_live import travel

PLAYER_AT = addresses.PLAYER_ENTITY + addresses.ENTITY.TRANSLATION
HALL = (4322.0, 5698.0)


class Menu:
    """The destination list at the house exit: triangle opens it, cross on a row that is not
    greyed goes there. `scene` is the value it shows; the first `swallow` crosses are lost."""

    def __init__(self, fake, scene=addresses.SCENE_TRAVEL_MENU, greyed=(), swallow=0):
        self.fake, self.scene, self.greyed, self.swallow = fake, scene, greyed, swallow
        self.open, self.row, self.went = False, 0, None
        fake.poke(
            "I", addresses.PLAYER_ENTITY + addresses.ENTITY.VTABLE, addresses.PLAYER_ENTITY_VTABLE
        )
        fake.poke("3f", PLAYER_AT, 2360.0, 0.0, 1200.0)
        fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM)
        fake.on_press.append(self.press)

    def show(self, open):
        self.open = open
        self.fake.poke("I", addresses.SCENE_OBJECT, self.scene if open else addresses.SCENE_ROAM)

    def press(self, button):
        if button == "triangle" and not self.open:
            self.row = 0
            self.show(True)
        elif not self.open:
            return
        elif button in ("up", "down"):
            self.row = (self.row + (1 if button == "down" else -1)) % len(travel.DESTINATIONS)
        elif button == "circle":
            self.show(False)
        elif button == "cross" and self.swallow:
            self.swallow -= 1
        elif button == "cross" and self.row not in self.greyed:
            self.went = travel.DESTINATIONS[self.row]
            self.show(False)
            self.fake.poke("3f", PLAYER_AT, HALL[0], 0.0, HALL[1])
        self.fake.poke("B", addresses.TRAVEL_CURSOR, self.row)


def test_travel_to(live_session, fake):
    menu = Menu(fake)
    assert travel.travel_to(live_session, "hall_offline")
    assert menu.went == "hall_offline"
    assert fake.presses == ["down", "triangle", "down", "down", "down", "cross", "down"]


def test_greyed_row(live_session, fake):
    Menu(fake, greyed={0})
    with pytest.raises(travel.DestinationUnavailable, match="house"):
        travel.travel_to(live_session, "house")
    assert fake.presses == ["down", "triangle"] + ["cross"] * 3 + ["circle", "down"]


def test_a_lost_cross_goes_to_the_right_row(live_session, fake):
    menu = Menu(fake, scene=addresses.SCENE_PROMPT + 0x100, swallow=1)  # a pool value this visit
    assert travel.travel_to(live_session, "farm")
    assert menu.went == "farm"


def test_no_menu_out_of_a_zone(live_session, fake):
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM)
    with pytest.raises(RuntimeError, match="exit zone"):
        travel.travel_to(live_session, "farm")


def test_no_arrival(live_session, fake):
    menu = Menu(fake)
    fake.on_press.append(lambda _: menu.went and fake.poke("3f", PLAYER_AT, 2360.0, 0.0, 1200.0))
    assert not travel.travel_to(live_session, "farm", timeout=5)


class Stand:
    """A stand step that counts its calls and reports `result`."""

    def __init__(self, result):
        self.calls, self.result = 0, result

    def __call__(self):
        self.calls += 1
        return self.result


def test_travel_from_zone_retries_a_short_stop(live_session, monkeypatch):
    attempts = []

    def travel_to(_, dest):
        attempts.append(dest)
        if len(attempts) < 3:
            raise RuntimeError("short")
        return True

    monkeypatch.setattr(travel, "travel_to", travel_to)
    stand = Stand(True)
    assert travel.travel_from_zone(live_session, "farm", stand, RuntimeError("zone"))
    assert stand.calls == 3


def test_travel_from_zone_gives_up_after_its_attempts(live_session, monkeypatch):
    def stops_short(_, dest):
        raise TimeoutError("short")

    monkeypatch.setattr(travel, "travel_to", stops_short)
    stand = Stand(True)
    with pytest.raises(TimeoutError, match="short"):
        travel.travel_from_zone(live_session, "farm", stand, RuntimeError("zone"), attempts=2)
    assert stand.calls == 2


def test_travel_from_zone_raises_the_unreached_error(live_session):
    stand = Stand(False)
    with pytest.raises(RuntimeError, match="zone"):
        travel.travel_from_zone(live_session, "farm", stand, RuntimeError("zone"))
    assert stand.calls == 3
