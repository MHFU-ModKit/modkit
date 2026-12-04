# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.scenario import Context, Expression, ExpressionError, Scope, metric_scope
from mhfu.scenario.expr import problems
from mhfu.structs import BigMonster, EmMoves, FrameworkStatus, MoveState
from simpleeval import AttributeDoesNotExist, NameNotDefined

CONTEXT = Context(frozenset({"tigrex"}), True, (("ticks", "value"), ("notice", "number")))
MONSTER = addresses.RAM.start + 0x90_0000
PLAYER = addresses.PLAYER_ENTITY


@pytest.mark.parametrize(
    "text",
    [
        "t > 5 and player.health >= 1",
        "dist(player, tigrex) < 1500",
        "abs(tigrex.health - 10) < min(3, 4)",
        f"u16('AREA_INDEX') == 3 or u8({int(addresses.SCREEN_STATE)}) == 1",
        "framework.beats['lua_host'] > 0",
        "framework.events['quest_entered'] == 0",
        "game.player.health > 0",
        "player.position[0] in (1.0, 2.0)",
        "1 if quest.timer else 2",
        "-t < 0",
        "metric.ticks.delta > 3 and metric.notice < 4",
        "tigrex.clearance < 10 and tigrex.clip_player[1] >= 0 and tigrex.mesh_mask[1] == 0",
        "tigrex.flags & 0x4000 != 0 and tigrex.severed",
        "moves.end_counts['clip'] + moves.started + own.plays > own.tag_slot",
    ],
)
def test_accepts(text):
    assert problems(text, CONTEXT) == []


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("player.mem", "not a field"),
        ("tigrex._x", "not a field"),
        ("player.nothing", "not a field of Player"),
        ("boss.health", "unknown name"),
        ("open('x')", "may be called"),
        ("player.mem.read(0, 1)", "may be called"),
        ("(1).real", "computed value"),
        ("dist(player)", "takes 2 to 2"),
        ("u8('NOT_A_KEY')", "no such key"),
        ("framework.beats['nope']", "no such name"),
        ("lambda: 1", "Lambda is not allowed"),
        ("[x for x in (1,)]", "ListComp is not allowed"),
        ("t.real", "no attributes"),
        ("metric.ticks", "needs one of"),
        ("metric.ticks.bogus", "needs one of"),
        ("metric.notice.delta", "plain number"),
        ("metric.nothing", "no such metric"),
        ("1 +", "syntax"),
        ("abs(x=1)", "takes 1 to 1"),
    ],
)
def test_rejects(text, part):
    found = problems(text, CONTEXT)
    assert part in " ".join(found)
    with pytest.raises(ExpressionError):
        Expression(text, CONTEXT)


def test_context_limits_names():
    assert problems("framework.ticks > 0", Context(framework=False))
    assert all(problems(f"{name}.magic", Context(framework=False)) for name in ("moves", "own"))
    assert "only an at_end" in problems("metric.x.n", Context())[0]


def scope(ram, **extra):
    status = FrameworkStatus(ram, MONSTER + 0x1000)
    status.ticks = 120
    ram.write_u32(MONSTER + 0x1000 + addresses.FW_STATUS.BEATS + 4 * 3, 9)
    return Scope(ram, 2.5, {"tigrex": BigMonster(ram, MONSTER)}, status, **extra)


def test_evaluates(ram):
    hunter, tigrex = BigMonster(ram, PLAYER), BigMonster(ram, MONSTER)
    hunter.health, hunter.position = 100, (0.0, 0.0, 0.0)
    hunter.translation = (0.0, 0.0, 0.0)
    tigrex.translation = (300.0, 5.0, 400.0)
    ram.write_u16(addresses.AREA_INDEX, 7)
    ram.write_u32(addresses.SCREEN_STATE & ~3, 0)
    values = scope(ram)

    def value(text):
        return Expression(text, CONTEXT).evaluate(values)

    assert value("dist(player, tigrex)") == 500.0
    assert value("dist(player, (0.0, 12.0))") == 12.0
    assert value("dist(player, (3.0, 9.0, 4.0))") == 5.0
    assert value("t * 2") == 5.0
    assert value("u16('AREA_INDEX')") == value(f"u16({int(addresses.AREA_INDEX)})") == 7
    assert value("framework.ticks") == 120
    assert value("framework.beats['lua_host']") == 9
    assert value("game.area_index == 7 and player.health == 100")
    scoped = scope(ram, metric=metric_scope({"ticks": {"delta": 120, "n": 4}, "notice": 1.5}))
    assert Expression("metric.ticks.delta + metric.notice", CONTEXT).evaluate(scoped) == 121.5


def test_a_gone_monster_raises(ram):
    with pytest.raises(NameNotDefined):
        Expression("tigrex.health", CONTEXT).evaluate(Scope(ram))


def test_repr():
    assert repr(Expression("t > 1", CONTEXT)) == "Expression('t > 1')"


def test_the_move_and_own_views_are_bound_when_the_scope_has_them(ram):
    moves, own = MoveState(ram, MONSTER + 0x2000), EmMoves(ram, MONSTER + 0x3000)
    moves.started, own.tag_slot = 4, 7
    values = Scope(ram, moves=moves, own=own)
    assert Expression("moves.started * 10 + own.tag_slot", CONTEXT).evaluate(values) == 47
    with pytest.raises(AttributeDoesNotExist):  # a block the bridge has not published
        Expression("moves.started", CONTEXT).evaluate(Scope(ram))
