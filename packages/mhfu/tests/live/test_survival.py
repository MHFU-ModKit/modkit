# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import time

from mhfu import addresses as a
from mhfu.live import survival

TIGREX, POPO = a.RAM.start + 0x90_0000, a.RAM.start + 0x90_2000  # heap addresses in `fake`
FAR_POPO = a.RAM.start + 0x90_4000
AREA = 106


def spawn(fake):
    registry = [0] * 21
    registry[3], registry[9] = POPO, TIGREX  # sparse: a null before the big monster
    fake.poke("21I", a.ENTITY_REGISTRY, *registry)
    fake.poke("I", TIGREX + a.ENTITY.VTABLE, a.TIGREX_VTABLE)
    fake.poke("B", TIGREX + a.ENTITY.SPECIES, 0x4B)
    fake.poke("f", TIGREX + a.ENTITY.ENGAGE, 1.0)
    fake.poke("I", POPO + a.ENTITY.VTABLE, a.POPO_VTABLE)
    fake.poke("f", a.SPECIES_TABLE + 0x4B * a.SPECIES.stride + a.SPECIES.SIGHT_RADIUS, 5000.0)


def test_big_monsters(live_session, fake):
    spawn(fake)
    assert [monster.base for monster in survival.big_monsters(live_session)] == [TIGREX]


def test_levers(live_session, fake):
    spawn(fake)
    survival.hold_timer(live_session)
    survival.top_up_hp(live_session, 150)
    survival.calm(live_session, survival.big_monsters(live_session))
    assert fake.peek("I", a.QUEST_SINGLETON + a.QUEST.TIMER) == (survival.FULL_TIMER,)
    assert fake.peek("I", a.QUEST_TIMER_MIRROR) == (survival.FULL_TIMER,)
    assert fake.peek("2H", a.PLAYER_ENTITY + a.ENTITY.HP_CAP) == (150, 0)
    assert fake.peek("H", a.PLAYER_ENTITY + a.ENTITY.HP) == (150,)
    assert fake.peek("f", TIGREX + a.ENTITY.ENGAGE) == (0.0,)
    assert live_session.game.species(0x4B).sight_radius == 0.0


def test_cull(live_session, fake):
    spawn(fake)
    fake.poke("21I", a.ENTITY_REGISTRY, *[0, 0, 0, POPO, FAR_POPO, 0, 0, 0, 0, TIGREX] + [0] * 11)
    fake.poke("H", a.AREA_INDEX, AREA)
    for entity_address, section in ((POPO, AREA), (FAR_POPO, AREA + 1), (TIGREX, AREA)):
        fake.poke("H", entity_address + a.ENTITY.SECTION, section)
        fake.poke("H", entity_address + a.ENTITY.HP, 120)
    assert survival.cull(live_session) == 1 and survival.cull(live_session) == 0
    healths = [
        fake.peek("H", entity_address + a.ENTITY.HP)[0]
        for entity_address in (POPO, FAR_POPO, TIGREX)
    ]
    assert healths == [0, 120, 120], "the one in the player's section, never the big one"
    with survival.Guard(live_session, tick=0.01, calm_monsters=False, cull_small=True) as guard:
        fake.poke("H", POPO + a.ENTITY.HP, 50)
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
    assert fake.peek("H", a.PLAYER_ENTITY + a.ENTITY.HP) == (100,)
    assert fake.peek("f", TIGREX + a.ENTITY.ENGAGE) == (0.0,)
    assert guard.report() == (
        f"guard: hp pinned at 100 ({guard.hp_writes} writes), clock held, 1 big monster(s) calmed"
    )
    assert lines == [f"guard: big monsters ['{hex(TIGREX)}']"]
