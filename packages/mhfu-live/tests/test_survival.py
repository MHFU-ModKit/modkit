# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import time

from mhfu import addresses
from mhfu_live import survival

TIGREX, POPO = (
    addresses.RAM.start + 0x90_0000,
    addresses.RAM.start + 0x90_2000,
)  # heap addresses in `fake`
FAR_POPO = addresses.RAM.start + 0x90_4000
AREA = 106


def spawn(fake):
    registry = [0] * 21
    registry[3], registry[9] = POPO, TIGREX  # sparse: a null before the big monster
    fake.poke("21I", addresses.ENTITY_REGISTRY, *registry)
    fake.poke("I", TIGREX + addresses.ENTITY.VTABLE, addresses.TIGREX_VTABLE)
    fake.poke("B", TIGREX + addresses.ENTITY.SPECIES, 0x4B)
    fake.poke("f", TIGREX + addresses.ENTITY.ENGAGE, 1.0)
    fake.poke("I", POPO + addresses.ENTITY.VTABLE, addresses.POPO_VTABLE)
    fake.poke(
        "f",
        addresses.SPECIES_TABLE + 0x4B * addresses.SPECIES.stride + addresses.SPECIES.SIGHT_RADIUS,
        5000.0,
    )


def test_big_monsters(live_session, fake):
    spawn(fake)
    assert [monster.base for monster in survival.big_monsters(live_session)] == [TIGREX]


def test_levers(live_session, fake):
    spawn(fake)
    survival.hold_timer(live_session)
    survival.top_up_hp(live_session, 150)
    survival.calm(live_session, survival.big_monsters(live_session))
    assert fake.peek("I", addresses.QUEST_SINGLETON + addresses.QUEST.TIMER) == (
        survival.FULL_TIMER,
    )
    assert fake.peek("I", addresses.QUEST_TIMER_MIRROR) == (survival.FULL_TIMER,)
    assert fake.peek("2H", addresses.PLAYER_ENTITY + addresses.ENTITY.HP_CAP) == (150, 0)
    assert fake.peek("H", addresses.PLAYER_ENTITY + addresses.ENTITY.HP) == (150,)
    assert fake.peek("f", TIGREX + addresses.ENTITY.ENGAGE) == (0.0,)
    assert live_session.game.species(0x4B).sight_radii == (1.0, 1.0)


def test_cull(live_session, fake):
    spawn(fake)
    fake.poke(
        "21I", addresses.ENTITY_REGISTRY, *[0, 0, 0, POPO, FAR_POPO, 0, 0, 0, 0, TIGREX] + [0] * 11
    )
    fake.poke("H", addresses.AREA_INDEX, AREA)
    for entity_address, section in ((POPO, AREA), (FAR_POPO, AREA + 1), (TIGREX, AREA)):
        fake.poke("H", entity_address + addresses.ENTITY.SECTION, section)
        fake.poke("H", entity_address + addresses.ENTITY.HP, 120)
    assert survival.cull(live_session) == 1 and survival.cull(live_session) == 0
    healths = [
        fake.peek("H", entity_address + addresses.ENTITY.HP)[0]
        for entity_address in (POPO, FAR_POPO, TIGREX)
    ]
    assert healths == [0, 120, 120], "the one in the player's section, never the big one"
    with survival.Guard(live_session, tick=0.01, calm_monsters=False, cull_small=True) as guard:
        fake.poke("H", POPO + addresses.ENTITY.HP, 50)
        deadline = time.monotonic() + 5
        while guard.culled < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
    assert guard.culled == 1 and "1 small monster(s) culled" in guard.report()


def test_guard(live_session, fake):
    spawn(fake)
    lines = []
    with survival.Guard(live_session, tick=0.01, log=lines.append) as guard:
        deadline = time.monotonic() + 5
        while guard.hp_writes < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
    assert guard.hp_writes >= 3
    assert fake.peek("H", addresses.PLAYER_ENTITY + addresses.ENTITY.HP) == (100,)
    assert fake.peek("f", TIGREX + addresses.ENTITY.ENGAGE) == (0.0,)
    assert guard.report() == (
        f"guard: hp pinned at 100 ({guard.hp_writes} writes), clock held, 1 big monster(s) calmed"
    )
    assert lines == [f"guard: big monsters ['{hex(TIGREX)}']"]


def test_sharpness_is_topped_up_to_its_ceiling(live_session, fake):
    fake.poke("H", addresses.SHARPNESS_MAX, 400)
    fake.poke("H", addresses.SHARPNESS, 12)
    survival.top_up_sharpness(live_session)
    assert fake.peek("H", addresses.SHARPNESS) == (400,)
    fake.poke("H", addresses.SHARPNESS, 12)
    with survival.Guard(live_session, tick=0.01, health=None, sharpness=True) as guard:
        deadline = time.monotonic() + 5
        while fake.peek("H", addresses.SHARPNESS) != (400,) and time.monotonic() < deadline:
            time.sleep(0.01)
    assert fake.peek("H", addresses.SHARPNESS) == (400,)
    assert "sharpness held" in guard.report()


def test_once_is_one_pass_on_the_callers_clock(live_session, fake):
    spawn(fake)
    timer = addresses.QUEST_SINGLETON + addresses.QUEST.TIMER
    guard = survival.Guard(live_session, calm_monsters=False)
    guard.once(0.0)
    assert fake.peek("I", timer) == (survival.FULL_TIMER,) and guard.hp_writes == 1
    fake.poke("I", timer, 5)
    guard.once(guard.timer_every - 1)
    assert fake.peek("I", timer) == (5,) and guard.hp_writes == 2
    guard.once(guard.timer_every)
    assert fake.peek("I", timer) == (survival.FULL_TIMER,)
