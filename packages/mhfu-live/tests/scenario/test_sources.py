# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.scenario import model
from mhfu.structs import BigMonster
from mhfu.testing import RAM_BASE, RAM_SIZE
from mhfu_live import Session, hits, monster_events
from mhfu_live.scenario import sources
from ppsspp_debug.testing import FakePPSSPP, ThreadedFake

HEAD = """
schema = 1
name = "counted"
monster = [{ label = "giadrome", species = "Giadrome" }]
[start]
rank = 1
quest = "Giadrome"
"""
TAIL = """
[[expect]]
name = "x"
always = "t >= 0"
"""
MONSTER = addresses.RAM.start + 0x90_0000
PLAYER_HP = addresses.PLAYER_ENTITY + addresses.ENTITY.HP


def scenario(counts, build=""):
    body = HEAD.replace("[start]", build + "\n[start]" if build else "[start]")
    return model.loads(body + counts + TAIL)


@pytest.fixture
def served():
    emulator = ThreadedFake(FakePPSSPP(base=RAM_BASE, size=RAM_SIZE, patched=True))
    yield emulator
    emulator.close()


@pytest.fixture
def session(served):
    with Session.attach(served.fake.port, timeout=5) as live:
        yield live


def open_sources(session, spec, log=None):
    monsters = {"giadrome": BigMonster(session.mem, MONSTER)}
    return sources.Sources(session, spec, log, monsters)


def test_log_tail_reads_whole_lines_only(tmp_path):
    path = tmp_path / "framework.log"
    path.write_text("old\n")
    tail = sources.LogTail(path)
    assert tail.read() == []
    with path.open("a") as handle:
        handle.write("one\ntw")
    assert tail.read() == ["one"]
    with path.open("a") as handle:
        handle.write("o\nthree\n")
    assert tail.read() == ["two", "three"]
    path.write_text("fresh\n")
    assert tail.read() == ["fresh"]
    assert sources.LogTail(tmp_path / "none").read() == []
    assert sources.LogTail(None).read() == []


def test_a_count_and_its_control_share_one_instrument(session, tmp_path):
    spec = scenario(
        """
[[expect]]
name = "no fault"
max = 0
count = { log = "FAILED" }
control = { log = "ready", min = 1 }
[[expect]]
name = "ready"
min = 1
count = { log = "ready" }
"""
    )
    log = tmp_path / "framework.log"
    log.write_text("")
    with open_sources(session, spec, log) as live:
        with log.open("a") as handle:
            handle.write("[x] ready\n[x] ready\nFAILED once\n")
        live.poll()
        live.poll()
        assert live.counts() == {"log:FAILED": 1, "log:ready": 2}
        assert live.log_lines == ["[x] ready", "[x] ready", "FAILED once"]


def test_changes_counts_sampled_changes_and_skips_none(session):
    spec = scenario('\n[[expect]]\nname = "c"\nmin = 2\ncount = { changes = "player.health" }\n')
    with open_sources(session, spec) as live:
        for value in (5, 5, None, 6, 7, 7):
            live.observe({"player.health": value})
        assert live.counts() == {"changes:player.health": 2}


def test_executes_counts_a_log_only_breakpoint(session, served):
    spec = scenario(
        '\n[[expect]]\nname = "c"\nmin = 1\ncount = { executes = "AI_SCRIPT_DISPATCH" }\n'
    )
    with open_sources(session, spec) as live:
        assert int(addresses.AI_SCRIPT_DISPATCH) in served.fake.breakpoints
        for _ in range(3):
            served.run(served.fake.execute(int(addresses.AI_SCRIPT_DISPATCH)))
        live.poll()
        assert live.counts() == {"executes:AI_SCRIPT_DISPATCH": 3}
    assert not served.fake.breakpoints


def test_writes_counts_accesses_to_a_field_and_none_elsewhere(session, served):
    spec = scenario('\n[[expect]]\nname = "c"\nmin = 1\ncount = { writes = "player.health" }\n')
    with open_sources(session, spec) as live:
        served.run(served.fake.access(PLAYER_HP, pc=RAM_BASE))
        served.run(served.fake.access(PLAYER_HP + 0x40, pc=RAM_BASE))
        live.poll()
        assert live.counts() == {"writes:player.health": 1}


def test_hits_counts_drops_of_the_hunters_hp(session, served):
    spec = scenario('\n[[expect]]\nname = "c"\nmin = 1\ncount = { hits = "hunter" }\n')
    pc = int(addresses.APPLY_HP_DELTA)

    async def clock(websocket, msg):
        await served.fake._reply(websocket, msg, uintValue=1, floatValue="0")

    served.fake._table["cpu.evaluate"] = clock

    def words(delta):
        player = int(addresses.PLAYER_ENTITY)
        return " ".join(
            f"{word:08x}" for word in (1, 0, 0x100, player, delta & 0xFFFFFFFF, 0, 0, 0, 0, 0, 0, 0)
        )

    with open_sources(session, spec) as live:
        assert pc in served.fake.breakpoints
        for delta in (-30, 25, -5):
            served.run(served.fake.log(f"BKP PC={pc:08x}: {words(delta)}", "JIT"))
        live.poll()
        assert live.counts() == {"hits:hunter": 2}


def test_monster_events_are_none_until_the_ring_exists(session):
    spec = scenario(
        '\n[[expect]]\nname = "c"\nmin = 1\n'
        'count = { monster_events = "noticed", label = "giadrome" }\n',
        build="[build]\nbridge = true",
    )
    assert "noticed" in monster_events.KINDS
    with open_sources(session, spec) as live:
        live.poll()
        assert live.counts() == {"monster_events:noticed:giadrome": None}


CENSUS = """
[record]
census = "giadrome"
"""


def census_words(kind_args, pair=(0, 2)):
    """A census line: the clock (`1` is the window's start), $ra, the monster's pair and a0..a3."""
    return " ".join(
        f"{word & 0xFFFFFFFF:08x}"
        for word in (1, 0, pair[1] << 8 | pair[0], *kind_args, 0, 0, 0, 0, 0)
    )


def census_session(served, session):
    async def clock(websocket, msg):
        await served.fake._reply(websocket, msg, uintValue=1, floatValue="0")

    served.fake._table["cpu.evaluate"] = clock
    session.mem.write(
        MONSTER + addresses.ENTITY.VTABLE, addresses.TIGREX_VTABLE.to_bytes(4, "little")
    )


def test_a_census_arms_the_four_breakpoints_and_feeds_the_hits_count(session, served):
    census_session(served, session)
    spec = scenario(
        '\n[[expect]]\nname = "c"\nmin = 1\ncount = { hits = "hunter" }\n', build=CENSUS
    )
    target = hits.target(addresses.TIGREX_VTABLE)
    player = int(addresses.PLAYER_ENTITY)
    with open_sources(session, spec) as live:
        assert set(target.kinds) <= set(served.fake.breakpoints)
        lines = {
            hits.STATE: (MONSTER, 1, 4, 0),
            hits.SPAWN: (0, MONSTER, 6, 0),
            hits.NODE: (0, MONSTER, 6, 0x1234),
            hits.HP: (player, -30, 0, 0),
        }
        for kind, args in lines.items():
            pc = next(address for address, name in target.kinds.items() if name == kind)
            served.run(served.fake.log(f"BKP PC={pc:08x}: {census_words(args)}", "JIT"))
        live.poll()
        assert live.counts() == {"hits:hunter": 1}
        found = live.census()
    assert dict(found.fired) == dict.fromkeys(hits.KINDS, 1) and found.warnings == []
    assert (found.pairs[1, 4].entries, found.total("hits"), found.total("damage")) == (1, 1, 30)
    assert not served.fake.breakpoints


def test_a_census_that_cannot_read_the_species_is_absent_with_the_reason(session, served):
    census_session(served, session)
    session.mem.write(MONSTER + addresses.ENTITY.VTABLE, bytes(4))  # no known vtable
    spec = scenario('\n[[expect]]\nname = "c"\nmin = 1\ncount = { hits = "hunter" }\n', CENSUS)
    with open_sources(session, spec) as live:
        live.poll()
        assert live.census() is None and "not em75's" in live.census_warnings[0]
        assert live.counts() == {"hits:hunter": 0}
        assert int(addresses.APPLY_HP_DELTA) in served.fake.breakpoints, "hits still counted"
        assert int(addresses.SET_AI_STATE) not in served.fake.breakpoints


def test_without_a_census_the_record_has_no_census(session, served):
    census_session(served, session)
    spec = scenario('\n[[expect]]\nname = "c"\nmin = 1\ncount = { hits = "hunter" }\n')
    with open_sources(session, spec) as live:
        assert live.census() is None and live.census_warnings == []
