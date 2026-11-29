# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import itertools

import pytest
from mhfu import addresses
from mhfu.live import navigation as nav
from mhfu.live import village
from mhfu.structs import Screen

PLAYER_AT = addresses.PLAYER_ENTITY + addresses.ENTITY.TRANSLATION
TEXT = addresses.RAM.start + 0x90_0000  # a free spot for dialogue lines
OTHER_NPC = addresses.NPC_HEAP + 0x1_0000


def npc(fake, base, x, z, talkable=0):
    fake.poke("I", base + addresses.ENTITY.VTABLE, addresses.NPC_VTABLE)
    fake.poke("3f", base + addresses.ENTITY.TRANSLATION, x, 0.0, z)
    fake.poke("f", base + addresses.ENTITY.TRANSLATION_W, 1.0)
    fake.poke("B", base + addresses.ENTITY.TALKABLE, talkable)


def say(fake, line, scene=addresses.SCENE_DIALOG):
    raw = line.encode() + b"\0"
    fake.poke(f"{len(raw)}s", TEXT, raw)
    fake.poke("I", addresses.DIALOG_TEXT, TEXT)
    fake.poke("I", addresses.SCENE_OBJECT, scene)


@pytest.fixture
def walks(monkeypatch, fake):
    """Walks teleport the player to their end and are recorded."""
    log = []

    def walk_to(live_session, x, z, **kwargs):
        log.append((x, z))
        fake.poke("3f", PLAYER_AT, x, 0.0, z)
        return nav.Walk(True, (x, z), 0.0, 0.0, "arrived")

    def walk_path(live_session, points, **kwargs):
        return [walk_to(live_session, x, z) for x, z in points][-1]

    monkeypatch.setattr(nav, "walk_to", walk_to)
    monkeypatch.setattr(nav, "walk_path", walk_path)
    monkeypatch.setattr(nav, "face", lambda _, x, z, **kwargs: True)
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_VILLAGE)
    return log


def test_scan_npcs(live_session, fake):
    npc(fake, OTHER_NPC, 1.0, 2.0)
    npc(fake, addresses.NPC_ELDER, 10394.0, 8487.0)
    fake.poke("I", addresses.NPC_HEAP + 0x100, addresses.NPC_VTABLE)  # w is 0: not a live transform
    fake.poke("I", addresses.NPC_HEAP + 0x202, addresses.NPC_VTABLE)  # misaligned
    found = village.scan_npcs(live_session)
    assert [found_npc.base for found_npc in found] == [OTHER_NPC, addresses.NPC_ELDER]
    assert found[1].ground_point == (10394.0, 8487.0)
    assert village.nearest_npc(live_session, 0.0, 0.0).base == OTHER_NPC
    assert village.nearest_npc(live_session, 0.0, 0.0, within=1.0) is None


def test_move_npc(live_session, fake):
    npc(fake, addresses.NPC_ELDER, 0.0, 0.0)
    village.move_npc(live_session, addresses.NPC_ELDER, 1.0, 2.0, 3.0)
    assert fake.peek("3f", addresses.NPC_ELDER + addresses.ENTITY.POSITION) == (1.0, 2.0, 3.0)
    assert fake.peek("3f", addresses.NPC_ELDER + addresses.ENTITY.TRANSLATION) == (1.0, 2.0, 3.0)


def test_talk_to(live_session, fake, walks):
    npc(fake, addresses.NPC_ELDER, 10394.0, 8487.0, talkable=1)
    fake.on_press.append(lambda button: button == "cross" and say(fake, "What level of Quest?"))
    assert village.talk_to(live_session, addresses.NPC_ELDER) == "What level of Quest?"
    assert fake.presses == ["cross"]
    assert walks == [(10394.0, 8487.0)]


def test_talk_circles_until_the_flag_lights(live_session, fake, walks):
    npc(fake, addresses.NPC_ELDER, 0.0, 0.0)
    fake.on_read.append(
        lambda addr: (
            len(walks) == 3 and fake.poke("B", addresses.NPC_ELDER + addresses.ENTITY.TALKABLE, 1)
        )
    )
    fake.on_press.append(lambda _: say(fake, "Hello"))
    assert village.talk_to(live_session, addresses.NPC_ELDER) == "Hello"
    assert fake.presses == ["cross"]
    assert [round(nav.distance(point, (0.0, 0.0))) for point in walks[1:]] == [150, 150]


def test_talk_to_nobody(live_session, fake, walks):
    assert village.talk_to(live_session, addresses.NPC_ELDER) is None
    assert fake.presses == [] and walks == []


def test_open_npc_menu(live_session, fake, walks):
    npc(fake, addresses.NPC_ELDER, 0.0, 0.0, talkable=1)
    menu = addresses.NPC_MENU_STATE

    def press(button):
        if len(fake.presses) == 1:
            say(fake, "Welcome!")
        else:
            fake.poke("I", menu + addresses.NPC_MENU.PARTNER, addresses.NPC_ELDER)
            fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_SHOP_MENU)

    fake.on_press.append(press)
    assert village.open_npc_menu(live_session, addresses.NPC_ELDER) == "Welcome!"
    assert fake.presses == ["cross", "cross"]


def test_open_npc_menu_without_a_list(live_session, fake, walks):
    npc(fake, addresses.NPC_ELDER, 0.0, 0.0, talkable=1)
    fake.poke(
        "I", addresses.NPC_MENU_STATE + addresses.NPC_MENU.PARTNER, OTHER_NPC
    )  # a stale partner
    fake.on_press.append(
        lambda _: say(
            fake,
            "Nice day.",
            addresses.SCENE_DIALOG if len(fake.presses) == 1 else addresses.SCENE_VILLAGE,
        )
    )
    assert village.open_npc_menu(live_session, addresses.NPC_ELDER) is None


def at_exit(fake, walks):
    """The exit's prompt pair flickers while the player stands at the exit."""
    flicker = itertools.cycle([addresses.SCENE_PROMPT, addresses.SCENE_PROMPT_ALT])

    def read(addr):
        if addr == addresses.SCENE_OBJECT and walks and walks[-1] == village.EXIT_XZ:
            fake.poke("I", addresses.SCENE_OBJECT, next(flicker))

    fake.on_read.append(read)


def test_depart(live_session, fake, walks, clock):
    at_exit(fake, walks)
    fake.poke("B", addresses.SCREEN_STATE, Screen.CONTRACT)

    def press(button):
        if fake.presses == ["square", "square"]:  # the first press is lost
            fake.poke("B", addresses.SCREEN_STATE, Screen.IN_AREA)
            fake.poke("H", addresses.AREA_INDEX, 98)

    fake.on_press.append(press)
    start = clock.now
    assert village.depart(live_session) == 98
    assert fake.presses == ["square", "square"]
    assert walks == list(village.EXIT_ROUTE)
    assert clock.now - start < village.TOOK_WINDOW + 3  # the lost press cost its window only


def test_depart_without_a_contract(live_session, fake, walks):
    with pytest.raises(TimeoutError, match="under contract"):
        village.depart(live_session, attempts=2)
    assert fake.presses == []
    assert len(walks) == len(village.EXIT_ROUTE) + 2  # a nudge per attempt
