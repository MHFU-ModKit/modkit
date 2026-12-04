# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.structs import Screen
from mhfu_live import boot
from mhfu_live.area import VILLAGE


def load_player(fake) -> None:
    vtable = addresses.PLAYER_ENTITY + addresses.ENTITY.VTABLE
    fake.poke("I", vtable, addresses.PLAYER_ENTITY_VTABLE)


class Boot:
    """A cold boot: logos for a few reads, the language menu, title, main menu, save, village."""

    def __init__(self, fake, logo_reads: int = 5) -> None:
        self.fake, self.logo_reads = fake, logo_reads
        self.set(screen=Screen.BOOT, scene=0)
        fake.on_read.append(self.read)
        fake.on_press.append(self.press)

    def set(self, screen=None, scene=None):
        if screen is not None:
            self.fake.poke("B", addresses.SCREEN_STATE, screen)
        if scene is not None:
            self.fake.poke("I", addresses.SCENE_OBJECT, scene)

    def get(self, fmt, address):
        return self.fake.peek(fmt, address)[0]

    def read(self, address):
        if address == addresses.SCENE_OBJECT and self.get("I", addresses.SCENE_OBJECT) in (
            0,
            addresses.SCENE_ROAM,
        ):
            self.logo_reads -= 1
            if self.logo_reads < 0:
                self.set(scene=addresses.SCENE_LANGUAGE_MENU)

    def press(self, button):
        screen, scene = self.get("B", addresses.SCREEN_STATE), self.get("I", addresses.SCENE_OBJECT)
        if scene == addresses.SCENE_LANGUAGE_MENU and button in ("up", "down"):
            row = self.get("B", addresses.LANGUAGE_CURSOR) + (1 if button == "down" else -1)
            self.fake.poke("B", addresses.LANGUAGE_CURSOR, row % 5)
        elif scene == addresses.SCENE_LANGUAGE_MENU and button == "cross":
            self.set(screen=Screen.TITLE, scene=0)
        elif screen == Screen.TITLE and button == "start":
            self.set(screen=Screen.MENU, scene=addresses.SCENE_MAIN_MENU)  # it opens on Continue
        elif button == "cross":
            after = {
                addresses.SCENE_MAIN_MENU: addresses.SCENE_CHAR_SELECT,
                addresses.SCENE_CHAR_SELECT: addresses.SCENE_YES_NO,
                addresses.SCENE_YES_NO: addresses.SCENE_MESSAGE_BOX,
            }
            if scene in after:
                self.set(scene=after[scene])
            elif scene == addresses.SCENE_MESSAGE_BOX:
                self.set(screen=Screen.BOOT, scene=addresses.SCENE_VILLAGE)
                self.fake.poke("B", addresses.MAP_SUBSECTION, VILLAGE)
                load_player(self.fake)


def test_cold_boot_to_the_village(live_session, fake):
    Boot(fake)
    boot.to_village(live_session, "deutsch")
    assert live_session.game.language_cursor == boot.LANGUAGES.index("deutsch")
    assert live_session.game.scene == addresses.SCENE_VILLAGE
    assert fake.presses == ["down", "down", "cross", "start"] + ["cross"] * 4


def test_logos_that_flash_a_village_scene(live_session, fake):
    Boot(fake)
    fake.poke(
        "I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM
    )  # the logos reuse village scene ids
    boot.to_village(live_session, "english")
    assert live_session.game.scene == addresses.SCENE_VILLAGE


def test_a_menu_that_flashes_free_roam_is_not_the_village(live_session, fake):
    fake.poke("B", addresses.SCREEN_STATE, Screen.MENU)
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_ROAM)  # the character list, a frame
    fake.poke("B", addresses.MAP_SUBSECTION, VILLAGE)  # the save's area, not loaded yet
    fake.on_press.append(lambda _: load_player(fake))
    boot.to_village(live_session, "english")
    assert fake.presses == ["cross"]


def test_main_menu_is_a_no_op_on_the_main_menu(live_session, fake):
    fake.poke("B", addresses.SCREEN_STATE, Screen.MENU)
    boot.boot_to_main_menu(live_session)
    assert fake.presses == []


def test_past_the_title_in_the_village(live_session, fake):
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_VILLAGE)
    load_player(fake)
    assert not boot.boot_to_title(live_session)
    with pytest.raises(RuntimeError, match="past the title"):
        boot.boot_to_main_menu(live_session)
    assert fake.presses == []


def test_unknown_language(live_session):
    with pytest.raises(ValueError, match="one of"):
        boot.select_language(live_session, "german")


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_fast_forward(live_session, fake):
    speeds = []
    fake.on_press.append(lambda _: speeds.append(fake.fast_forward))
    Boot(fake)
    with boot.fast_forward(live_session) as fast:
        assert fast and boot.is_fast(live_session)
        boot.to_village(live_session, "deutsch")
    assert not boot.is_fast(live_session)
    assert speeds == [True] * 3 + [False] + [True] * 4  # the title at the game's own rate


def test_stock_ppsspp_runs_at_its_own_rate(live_session):
    with boot.fast_forward(live_session) as fast:
        assert not fast and not boot.is_fast(live_session)
