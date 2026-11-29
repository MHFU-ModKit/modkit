# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import asyncio
import math

import pytest
from mhfu import addresses, points
from mhfu.points import Point
from mhfu.stage import Triangle
from mhfu.structs import Screen
from mhfu.testing import stage_exit
from mhfu_live import route, teleport

RECORD = addresses.RAM.start + 0x92_0000  # a STAGE_EXIT in `fake`
MAP_MANAGER = addresses.RAM.start + 0x91_0000


class Ground:
    """A floor of `height(x, z)` levels over a 4000-unit square."""

    cell, grid = (500, 500), (8, 8)

    def __init__(self, height=lambda x, z: [0.0]):
        self.height = height

    def heights(self, x, z):
        return list(self.height(x, z)) if 0 <= x < 4000 and 0 <= z < 4000 else []


def gate(stage=1, target=2, trigger=(3500.0, -100.0, 2000.0), radius=300.0, end=None, dest=None):
    record = stage_exit(
        target, trigger, radius, 1000.0, dest or (10.0, 0.0, 20.0), at=RECORD, end=end
    )
    return route.Gate(stage, record)


def wall(x, z_start, z_end, top=500.0):
    """A wall in the plane x = `x` from z0 to z1."""
    vertices = ((x, 0.0, z_start), (x, 0.0, z_end), (x, top, z_start))
    return Triangle(0, 0, 0, *vertices, (1.0, 0.0, 0.0), -x, 0)


def walked(steps):
    return [step for step in steps if not isinstance(step, route.Climb | route.Drop)]


def test_gate_holds_a_cylinder_and_a_capsule():
    default_gate = gate()
    assert default_gate.holds(3500, 0, 2250) and not default_gate.holds(3500, 0, 2350)
    assert not default_gate.holds(3500, 950, 2000)  # above the cylinder
    end_gate = gate(end=(3500.0, 0.0, 3000.0))
    assert end_gate.holds(3700, 0, 2800) and not end_gate.holds(3900, 0, 2800)
    assert end_gate.centre == (3500.0, 2500.0)


def test_gate_spot_finds_floor_inside():
    default_gate = gate()
    assert default_gate.spot(Ground()) == (3500.0, 0.0, 2000.0)
    hole = Ground(lambda x, z: [] if math.dist((x, z), (3500, 2000)) < 150 else [0.0])
    x, _, z = default_gate.spot(hole)
    assert 150 <= math.dist((x, z), (3500, 2000)) <= 300
    assert default_gate.spot(Ground(lambda x, z: [2000.0])) is None  # floor above the trigger


def test_map_path_and_bans():
    a12, a13, a24, a34 = gate(1, 2), gate(1, 3), gate(2, 4), gate(3, 4)
    plan = route.Map((1, 2, 3, 4), {1: [a12, a13], 2: [a24], 3: [a34], 4: []})
    assert plan.path(1, 4) == [a12, a24]
    assert plan.path(1, 4, banned=[a24]) == [a13, a34]
    assert plan.path(1, 1) == []
    with pytest.raises(route.NoPath):
        plan.path(1, 4, banned=[a24, a34])


def test_map_local_finds_the_twin(monkeypatch):
    frames = {97: ("snow",), 106: ("snow",), 50: ("desert",)}
    monkeypatch.setattr(points, "frame", lambda game, stage: frames[stage])
    plan = route.Map((97,), {97: [gate(97, 100)]}, game=object())
    assert plan.local(97) == 97
    assert plan.local(106) == 97  # the other time of day
    with pytest.raises(LookupError):
        plan.local(50)


def test_plan_goes_round_a_wall():
    grid = route.NavGrid(Ground(), [wall(2000.0, 0.0, 3000.0)])
    steps = route.plan_walk(grid, (1000.0, 0.0, 1000.0), Point("p", 1, (3000.0, 0.0, 1000.0)))
    assert steps[-1] == (3000.0, 0.0, 1000.0)
    assert max(z for _, _, z in walked(steps)) > 3000
    path = [(1000.0, 0.0, 1000.0), *walked(steps)]
    assert all(
        grid.clear(cell_from, cell_to) for cell_from, cell_to in zip(path, path[1:], strict=False)
    )


def test_plan_into_an_exit_avoids_the_others():
    other = gate(target=3, trigger=(2000.0, -100.0, 2000.0), radius=600.0)
    grid = route.NavGrid(Ground(), avoid=[other])
    steps = route.plan_walk(grid, (500.0, 0.0, 2000.0), gate())
    x, y, z = steps[-1]
    assert gate().holds(x, y, z)
    assert all(not other.holds(*step) for step in walked(steps))


def test_a_ledge_needs_a_climb():
    ledge = Ground(lambda x, z: [0.0] if x < 2000 else [300.0])
    grid = route.NavGrid(ledge)
    goal = Point("top", 1, (3000.0, 300.0, 1000.0))
    with pytest.raises(route.NoPath):
        route.plan_walk(grid, (1000.0, 0.0, 1000.0), goal)
    climb = grid.add_climb((1950.0, 0.0, 1000.0), 90.0)
    assert climb is not None and climb.top[1] == 300.0
    steps = route.plan_walk(grid, (1000.0, 0.0, 1000.0), goal)
    index = steps.index(climb)
    assert steps[index - 1] == (1950.0, 0.0, 1000.0) and steps[-1] == goal.position


def test_a_drop_is_walked():
    ledge = Ground(lambda x, z: [0.0] if x < 2000 else [300.0])
    steps = route.plan_walk(
        route.NavGrid(ledge), (3000.0, 300.0, 1000.0), Point("low", 1, (1000.0, 0.0, 1000.0))
    )
    assert steps[-1] == (1000.0, 0.0, 1000.0)
    (drop,) = [step for step in steps if isinstance(step, route.Drop)]
    assert drop.edge[1] - drop.foot[1] == 300
    assert route._runs(steps) == [
        [(step.foot[0], step.foot[2]) if step is drop else (step[0], step[2]) for step in steps]
    ]


def test_a_roof_is_not_walked_under():
    tent = Ground(lambda x, z: [0.0, 500.0] if 1500 < x < 2500 and z < 3000 else [0.0])
    grid = route.NavGrid(tent)
    assert grid.levels(40, 20) == [] and grid.levels(10, 20) == [0.0]
    steps = route.plan_walk(grid, (1000.0, 0.0, 1000.0), Point("p", 1, (3000.0, 0.0, 1000.0)))
    assert max(z for _, _, z in walked(steps)) >= 3000


@pytest.fixture
def area_change(fake, monkeypatch):
    """A game in stage 1 whose area changes when the request is taken at AREA_CHANGE_POLL."""
    fake.poke("I", addresses.MAP_MANAGER_PTR, MAP_MANAGER)
    fake.poke("H", MAP_MANAGER + addresses.MAP_MANAGER.STAGE, 1)
    fake.poke("H", addresses.AREA_INDEX, 1)
    fake.poke("B", addresses.SCREEN_STATE, Screen.IN_AREA)
    fake.poke("I", addresses.PLAYER_ENTITY + addresses.ENTITY.VTABLE, addresses.PLAYER_QUEST_VTABLE)
    fake.poke("H", RECORD + addresses.STAGE_EXIT.TARGET, 2)
    add, resume = fake._table["cpu.breakpoint.add"], fake._table["cpu.resume"]

    async def add_breakpoint(websocket, msg):
        await add(websocket, msg)
        if msg["address"] == addresses.AREA_CHANGE_POLL:
            stop = fake.execute(msg["address"])
            asyncio.get_running_loop().call_later(0.05, asyncio.ensure_future, stop)

    async def resume_(websocket, msg):
        await resume(websocket, msg)
        manager = addresses.MONSTER_MANAGER_SINGLETON
        (requests,) = fake.peek("I", manager + addresses.MONSTER_MANAGER.REQUESTS)
        (exit_,) = fake.peek("I", manager + addresses.MONSTER_MANAGER.EXIT)
        (exiting,) = fake.peek("B", addresses.PLAYER_ENTITY + addresses.HUNTER.EXITING)
        if requests & 1 and exit_ and exiting:
            (target,) = fake.peek("H", exit_ + addresses.STAGE_EXIT.TARGET)
            fake.poke("H", addresses.AREA_INDEX, target)
            fake.poke("H", MAP_MANAGER + addresses.MAP_MANAGER.STAGE, target)
            fake.poke("I", manager + addresses.MONSTER_MANAGER.REQUESTS, 0)

    monkeypatch.setitem(fake._table, "cpu.breakpoint.add", add_breakpoint)
    monkeypatch.setitem(fake._table, "cpu.resume", resume_)
    return fake


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_change_area(live_session, area_change):
    assert route.change_area(live_session, gate(), target=3, dest=(1.0, 2.0, 3.0), yaw=0x4000) == 3
    assert area_change.peek("H", RECORD + addresses.STAGE_EXIT.TARGET) == (3,)
    assert area_change.peek("3f", RECORD + addresses.STAGE_EXIT.DEST) == (1.0, 2.0, 3.0)
    assert area_change.peek("H", RECORD + addresses.STAGE_EXIT.YAW) == (0x4000,)
    assert not area_change.stepping and not area_change.breakpoints


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_goto_another_stage(live_session, area_change, monkeypatch):
    landed = []

    def fake_teleport(live_session, x, z, near=None):
        landed.append((x, z))
        return x, near, z

    monkeypatch.setattr(teleport, "teleport", fake_teleport)
    plan = route.Map((1, 2), {1: [gate()], 2: []})
    assert route.goto(live_session, Point("p", 2, (100.0, 5.0, 200.0)), plan) == (100.0, 5.0, 200.0)
    assert area_change.peek("H", RECORD + addresses.STAGE_EXIT.TARGET) == (2,)
    assert landed == [(100.0, 200.0)]


def test_goto_this_stage_teleports(live_session, fake, monkeypatch):
    fake.poke("I", addresses.MAP_MANAGER_PTR, MAP_MANAGER)
    fake.poke("H", MAP_MANAGER + addresses.MAP_MANAGER.STAGE, 1)
    monkeypatch.setattr(teleport, "teleport", lambda _, x, z, near=None: (x, near, z))
    monkeypatch.setattr(
        route, "change_area", lambda *addresses, **kwargs: pytest.fail("changed area")
    )
    plan = route.Map((1,), {1: [gate()]})
    assert route.goto(live_session, Point("p", 1, (1.0, 2.0, 3.0)), plan) == (1.0, 2.0, 3.0)


def quad(x, z_start, z_end, y_start, y_end, normal_x=-1.0, material=0):
    """Two triangles of a wall in the plane x = `x`, its normal along x."""
    first_corner, second_corner, third_corner, fourth_corner = (
        (x, y_start, z_start),
        (x, y_start, z_end),
        (x, y_end, z_end),
        (x, y_end, z_start),
    )
    normal = (normal_x, 0.0, 0.0)
    return [
        Triangle(
            0, material, 0, first_corner, second_corner, third_corner, normal, -normal_x * x, 0
        ),
        Triangle(
            0, material, 0, first_corner, third_corner, fourth_corner, normal, -normal_x * x, 0
        ),
    ]


def cliff(height):
    """Floor 0 west of x = 2000, `height` east of it."""
    return Ground(lambda x, z: [0.0] if x < 2000 else [height])


def test_climbable_wall_is_a_climb():
    walls = quad(2000.0, 900.0, 1100.0, -50.0, 900.0, material=10)
    (face,) = route.faces(walls)
    assert face.normal == pytest.approx((-1.0, 0.0)) and face.middle == pytest.approx((2000, 1000))
    (climb,) = route.wall_climbs(cliff(900.0), walls)
    assert climb.foot == pytest.approx((1900.0, 0.0, 1000.0)) and climb.heading == pytest.approx(90)
    assert climb.top == pytest.approx((2150.0, 900.0, 1000.0)) and climb.height == 900
    assert climb.kind == "wall"
    assert route.wall_climbs(cliff(900.0), quad(2000.0, 900.0, 1100.0, -50.0, 900.0)) == []


def test_ledge_is_a_climb_and_a_tall_wall_is_not():
    found = route.ledges(cliff(250.0), quad(2000.0, 0.0, 600.0, 0.0, 250.0))
    assert found and all(
        climb.heading == pytest.approx(90) and climb.kind == "ledge" for climb in found
    )
    assert {round(climb.top[1]) for climb in found} == {250}
    assert route.ledges(cliff(900.0), quad(2000.0, 0.0, 600.0, 0.0, 900.0)) == []
    assert route.ledges(cliff(60.0), quad(2000.0, 0.0, 600.0, 0.0, 60.0)) == []  # walked


def test_terrain_climbs_the_cliff():
    walls = quad(2000.0, 0.0, 4000.0, -50.0, 900.0)
    walls += quad(2000.0, 900.0, 1100.0, -50.0, 900.0, material=10)
    grid = route.terrain(cliff(900.0), walls)
    steps = route.plan_walk(grid, (1000.0, 0.0, 1000.0), Point("top", 1, (3000.0, 900.0, 1000.0)))
    (climb,) = [step for step in steps if isinstance(step, route.Climb)]
    assert climb.heading == pytest.approx(90) and steps[-1] == (3000.0, 900.0, 1000.0)


def test_flood_reaches_exits_and_the_goal():
    low, high = gate(target=2, trigger=(500.0, -100.0, 500.0)), gate(target=3)
    grid = route.NavGrid(cliff(900.0))
    reach, found = grid.flood((1000.0, 0.0, 1000.0), [low, high], lambda x, y, z: x < 300)
    assert set(reach) == {low} and found is not None  # high is up the cliff
    assert reach[low] == pytest.approx(math.dist((1050, 1050), (750, 750)), abs=200)


def test_route_takes_the_climb_not_the_fewest_exits():
    """1 -> 2 is up an unclimbable cliff; 1 -> 3 -> 2 walks round. The route goes round."""
    gate_up = gate(1, 2, trigger=(3500.0, 800.0, 2000.0))
    via = gate(1, 3, trigger=(500.0, -100.0, 500.0))
    gate_on = gate(3, 2, trigger=(500.0, -100.0, 500.0), dest=(3000.0, 900.0, 3000.0))
    plan = route.Map((1, 2, 3), {1: [gate_up, via], 2: [], 3: [gate_on]}, game=None)
    plan._grids = {(1, ()): route.NavGrid(cliff(900.0)), (2, ()): route.NavGrid(cliff(900.0))}
    plan._grids[(3, ())] = route.NavGrid(Ground())
    goal = Point("g", 2, (3500.0, 900.0, 3500.0))
    assert plan.route(1, (1000.0, 0.0, 1000.0), goal) == [via, gate_on]
    with pytest.raises(route.NoPath):
        plan.route(1, (1000.0, 0.0, 1000.0), goal, banned=[via])


def test_a_climb_starts_on_its_side_of_a_fence():
    """A ledge whose foot is behind a fence cannot be reached from the far side of it."""
    fence = quad(1500.0, 0.0, 4000.0, 0.0, 200.0, normal_x=1.0)
    grid = route.NavGrid(cliff(250.0), fence)
    assert grid.crosses((1400.0, 1000.0), (1600.0, 1000.0), 0.0)
    assert not grid.crosses((1600.0, 1000.0), (1900.0, 1000.0), 0.0)
    assert not grid.crosses((1400.0, 1000.0), (1600.0, 1000.0), 300.0)  # above it
    ledge = route.Climb((1900.0, 0.0, 1000.0), 90.0, (2150.0, 250.0, 1000.0))
    assert grid.add_edge(ledge)
    (start,) = grid.climbs
    assert 1500 < grid.cell_centre(start[0], start[1])[0] < 2000


def test_a_climb_point_replaces_the_found_climb_beside_it():
    walls = quad(2000.0, 0.0, 600.0, 0.0, 250.0)
    found = route.terrain(cliff(250.0), walls)
    assert any(
        climb.heading == pytest.approx(90)
        for cell_entry in found.climbs.values()
        for _, climb in cell_entry
    )
    point = Point("ledge", 1, (1900.0, 0.0, 300.0), "climb", 75.0)
    grid = route.terrain(cliff(250.0), walls, [point])
    headings = {
        round(climb.heading) for cell_entry in grid.climbs.values() for _, climb in cell_entry
    }
    assert headings == {75}


def test_a_drop_lands_at_the_foot_of_its_cliff():
    """The cliff face walls the samples at its foot; a walk keeps off them, a drop may not."""
    face = quad(2000.0, 0.0, 4000.0, 0.0, 900.0, normal_x=-1.0)
    grid = route.NavGrid(cliff(900.0), face)
    top, foot = grid.node(2150.0, 900.0, 1000.0), (19, 10)
    assert top is not None and grid.walled(foot, 0.0)
    assert any(cell[:2] == foot for cell, _ in grid.neighbours((20, 10, 0)))  # off the edge
    assert not any(cell[:2] == foot for cell, _ in grid.neighbours((18, 10, 0)))  # along the foot
