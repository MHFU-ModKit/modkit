# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import math

import pytest
from mhfu import addresses
from mhfu_live import navigation as nav

PLAYER_AT = addresses.PLAYER_ENTITY + addresses.ENTITY.TRANSLATION


def stick(fake):
    """The last stick position sent."""
    for msg in reversed(fake.received):
        if msg["event"] == "input.analog.send":
            return msg["x"], msg["y"]
    return 0.0, 0.0


class World:
    """The player walks along the stick at `speed` units/s under a camera at `yaw` radians;
    `blocked(x, z)` walls off ground. Time is the test clock, so walks advance on sleeps."""

    def __init__(
        self, live_session, fake, clock, x=0.0, z=0.0, yaw=0.0, speed=140.0, blocked=None, dead=0.0
    ):
        self.fake, self.clock = fake, clock
        self.speed, self.dead = speed, dead
        self.blocked = blocked or (lambda x, z: False)
        self.then, self.stick = clock.now, (0.0, 0.0)
        self.look(yaw)
        self.place(x, z)
        fake.on_read.append(lambda address: address == PLAYER_AT and self.advance())
        send = live_session.client.analog

        def analog(x, y):
            self.advance()
            self.stick = (x, y)
            send(x, y)

        live_session.client.analog = analog

    def look(self, yaw):
        self.fake.poke("3f", addresses.CAM_VIEW_EYE, 0.0, 0.0, 0.0)
        self.fake.poke("3f", addresses.CAM_LOOK_AT, math.sin(yaw), 0.0, math.cos(yaw))
        self.yaw = yaw

    def place(self, x, z, heading=None):
        self.x, self.z = x, z
        self.fake.poke("3f", PLAYER_AT, x, 0.0, z)
        if heading is not None:
            rotation = addresses.PLAYER_ENTITY + addresses.ENTITY.ROTATION
            self.fake.poke("f", rotation + 8 * 4, math.sin(heading))
            self.fake.poke("f", rotation + 10 * 4, math.cos(heading))

    def advance(self):
        delta_time, self.then = self.clock.now - self.then, self.clock.now
        magnitude = math.hypot(*self.stick)
        if magnitude <= self.dead:
            return
        heading = self.yaw - math.atan2(*self.stick)
        step = self.speed * magnitude * delta_time
        x, z = self.x + step * math.sin(heading), self.z + step * math.cos(heading)
        if self.blocked(x, z):
            x, z = self.x, self.z
        self.place(x, z, heading)


@pytest.mark.parametrize("yaw", [0.0, 1.0, -2.5])
def test_stick_solve(yaw):
    for octant in range(8):
        angle = octant * math.pi / 4 - math.pi
        stick_x, stick_y = nav.stick_for(angle, yaw)
        walked = yaw - math.atan2(stick_x, stick_y)
        assert math.isclose(math.cos(walked), math.cos(angle), abs_tol=1e-9)
        assert math.isclose(math.sin(walked), math.sin(angle), abs_tol=1e-9)


def test_walk_arrives_under_a_turned_camera(live_session, fake, clock):
    World(live_session, fake, clock, yaw=1.0)
    walk = nav.walk_to(live_session, 1000.0, 500.0)
    assert walk.reached and walk.reason == "arrived"
    assert nav.distance(nav.where(live_session), (1000.0, 500.0)) <= 60.0
    assert stick(fake) == (0.0, 0.0)


def test_walk_follows_a_camera_that_turns(live_session, fake, clock):
    world = World(live_session, fake, clock)
    fake.on_read.append(lambda addr: clock.now > 2 and world.yaw == 0 and world.look(2.0))
    assert nav.walk_to(live_session, 0.0, 1500.0).reached


def test_walk_blocked(live_session, fake, clock):
    World(live_session, fake, clock, blocked=lambda x, z: x > 300)
    walk = nav.walk_to(live_session, 1000.0, 0.0)
    assert (walk.reached, walk.reason, walk.detours) == (False, "blocked", 4)
    assert walk.remaining > 600
    assert stick(fake) == (0.0, 0.0)


def test_walk_timeout(live_session, fake, clock):
    World(live_session, fake, clock, speed=10.0)
    walk = nav.walk_to(live_session, 5000.0, 0.0, timeout=5.0)
    assert walk.reason == "timeout" and not walk.reached


def test_path_releases_a_failed_leg(live_session, fake, clock):
    World(live_session, fake, clock, blocked=lambda x, z: x > 300)
    walk = nav.walk_path(live_session, [(1000.0, 0.0), (1000.0, 1000.0)])
    assert walk.reason == "blocked"
    assert stick(fake) == (0.0, 0.0)


def test_face(live_session, fake, clock):
    World(live_session, fake, clock).place(0.0, 0.0, heading=0.0)
    assert nav.face(live_session, 1000.0, 0.0)
    assert abs(math.degrees(nav.pose(live_session).yaw) - 90) <= 25
    assert stick(fake) == (0.0, 0.0)


def test_creep_stops_on_until(live_session, fake, clock):
    World(live_session, fake, clock)
    assert nav.creep_to(live_session, 500.0, 0.0, until=lambda session: nav.where(session)[0] > 200)
    assert stick(fake) == (0.0, 0.0)


def test_creep_gives_up_wedged(live_session, fake, clock):
    World(live_session, fake, clock, blocked=lambda x, z: x > 100)
    start = clock.now
    assert not nav.creep_to(live_session, 500.0, 0.0, until=lambda _: False)
    assert clock.now - start < 5


def test_push_holds_a_heading(live_session, fake, clock):
    World(live_session, fake, clock, yaw=0.7)
    pushed = nav.push(live_session, -90.0, 2.0)
    assert pushed.x < -200 and abs(pushed.z) < 1
    assert stick(fake) == (0.0, 0.0)


def test_climb_grabs_with_circle(live_session, fake, clock):
    World(live_session, fake, clock)
    before, after = nav.climb(live_session, 0.0, hold=1.0)
    assert fake.presses == ["circle"]
    assert after.z > before.z
    assert stick(fake) == (0.0, 0.0)


def test_detour_is_a_distance_under_fast_forward(live_session, fake, clock):
    world = World(live_session, fake, clock, speed=1400.0, blocked=lambda x, z: x > 300)
    widest = []
    fake.on_read.append(lambda addr: widest.append(abs(world.z)))
    nav.walk_to(live_session, 1000.0, 0.0, max_detours=1)
    assert 0 < max(widest) < nav.DETOUR_DISTANCE + 0.12 * 1400


def test_path_stops_on_until(live_session, fake, clock):
    World(live_session, fake, clock)
    walk = nav.walk_path(
        live_session, [(1000.0, 0.0), (1000.0, 1000.0)], until=lambda: clock.now > 3
    )
    assert walk.reason == "until" and walk.position[1] < 1
    assert stick(fake) == (0.0, 0.0)


def test_walk_arrives_past_the_dead_zone(live_session, fake, clock):
    World(
        live_session, fake, clock, dead=0.5
    )  # a quest hunter does not move on a stick of 0.5 or less
    walk = nav.walk_to(live_session, 1000.0, 0.0)
    assert walk.reached and walk.remaining <= 60.0


def test_climb_stops_holding_on_top(live_session, fake, clock):
    grabbed = []
    fake.on_press.append(grabbed.append)
    world = World(
        live_session, fake, clock, speed=1400.0, blocked=lambda x, z: z > 100 and not grabbed
    )
    original_place = world.place

    def place(x, z, heading=None):  # fast-forwarded, onto a ledge 200 up past z = 100
        original_place(x, z, heading)
        fake.poke("f", PLAYER_AT + 4, 200.0 if z > 100 else 0.0)

    world.place = place
    start = clock.now
    before, after = nav.climb(live_session, 0.0, hold=5.0)
    assert grabbed == ["circle"] and after.y - before.y == 200
    assert after.z < 1000 and clock.now - start < 3


def test_wait_for_room(live_session, clock):
    inside = [False]
    assert not nav.wait_for_room(live_session, lambda: inside[0], True, 2.0)
    inside[0] = True
    assert nav.wait_for_room(live_session, lambda: inside[0], True, 5.0)
    assert not nav.wait_for_room(live_session, lambda: inside[0], False, 2.0)
