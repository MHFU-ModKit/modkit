# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from types import SimpleNamespace

import numpy as np
import pytest
from mhfu import addresses, stage
from mhfu.memory import Image
from mhfu.places import Movement, Stop, Way
from mhfu.testing import stage_exit
from mhfu_port import ways_out
from mhfu_port.ground import Ground

AT = int(addresses.RAM.start) + 0x400000
HELD = int(addresses.RAM.start) + 0x1500000


def way(area, target, *stops, yaw=7):
    return Way(area, target, stops or (Stop((1.0, 2.0, 3.0), 600.0),), (4.0, 5.0, 6.0), yaw)


def test_toward_goes_the_fewest_areas():
    ways = ways_out.Ways(
        (way(1, 2), way(2, 1), way(2, 3), way(3, 2), way(3, 4), way(1, 4), way(4, 3))
    )
    assert ways.toward(3) == [{1: 2}, {2: 3, 4: 3}]
    assert ways.toward(4) == [{2: 1}, {1: 4, 3: 4}], "the first of two as short"
    assert ways.toward(9) == []


def test_the_block_reads_back_as_the_game_reads_it():
    """Its words lead into it from wherever it lies, the host's own places among them."""
    stops = Stop((1.0, 0.0, 0.0), 700.0), Stop((2.0, 0.0, 0.0), 650.0, start=False)
    ways = (way(97, 96), way(97, 99, yaw=0xC000), way(99, 97, *stops), way(99, 96))
    block = ways_out.Ways(ways, tuple(range(AT, AT + 6 * 8, 8)), HELD).block()
    assert block.holds == HELD
    lists = b"\xff" * 48
    memory = Image(lists + block.at(AT + len(lists)), AT)
    row = 75 * addresses.SPECIES.stride
    table = Image(bytes(row + addresses.SPECIES.stride), int(addresses.SPECIES_TABLE))
    table.write_u32(table.base + row + addresses.SPECIES.MOVEMENT, AT + len(lists))
    game = SimpleNamespace(overlay=lambda _: table, species_overlay=lambda _: memory)
    found = Movement.for_species(game, 75)
    assert found is not None and found.ways == ways
    assert found.places == tuple(range(AT, AT + 6 * 8, 8))


def test_a_stop_is_wider_by_how_far_past_it_the_moves_end():
    one, wider = (ways_out.Ways((way(1, 2),)).block(past).data for past in (0.0, 511.0))
    radius = len(one) - addresses.WAY_STOP.step + addresses.WAY_STOP.RADIUS
    assert struct.unpack_from("<f", one, radius) == (600.0,)
    assert struct.unpack_from("<f", wider, radius) == (1111.0,)


def no_walls(places=()):
    return Ground(tuple(places), np.zeros((0, 3, 3)), np.zeros((0, 3)), np.zeros(0))


@pytest.fixture
def map_of_four(monkeypatch):
    """Areas 1 to 4 in a row; the host roams all but 3, others walk from 1 to 2 and back."""
    exits = {
        1: [stage_exit(2, (1, 0, 0), 300, dest=(9, 9, 9))],
        2: [stage_exit(1, (2, 0, 0), 300), stage_exit(3, (3, 0, 0), 400, dest=(8, 8, 8))],
        3: [stage_exit(2, (4, 0, 0), 300), stage_exit(4, (5, 9, 0), 300, dest=(50, 900, 0))],
        4: [
            stage_exit(3, (60, 900, 0), 300),
            stage_exit(3, (6, 0, 0), 300),
            stage_exit(99, (7, 0, 0), 300),
        ],
    }
    exits[3] += [stage_exit(4, (5, 0, 0), 300, dest=(7, 7, 7), yaw=5)]
    host = Movement(HELD, (1, 2, 3, 4, 5, 6), {1: (), 2: (), 4: ()}, 500.0)
    ways = (way(1, 2, Stop((0, 0, 0), 300.0, 4)), way(2, 1, Stop((0, 0, 0), 300.0, 4)))
    small = Movement(0, (), {1: (), 2: ()}, 150.0, 0x100, ways)
    wide = Movement(0, (), {1: (), 2: ()}, 200.0, 0x100, ways)
    nowhere = Way(1, 2, (Stop((0, 0, 0), 300.0),), (0.0, 0.0, 0.0), 0)
    alike = Movement(0, (), {1: (), 2: ()}, 400.0, 0x200, (nowhere,))
    movements = {75: host, 1: small, 2: wide, 3: alike}
    monkeypatch.setattr(ways_out.Movement, "for_species", lambda _, species: movements.get(species))
    monkeypatch.setattr(stage, "read_map_table", lambda _: [(1, 2, 3, 4), (50, 51)])
    monkeypatch.setattr(
        stage.StageOverlay, "read", lambda _, area: SimpleNamespace(exits=lambda: exits[area])
    )
    monkeypatch.setattr(
        ways_out.Ground, "for_area", lambda _game, _area, places: no_walls([(300, 0, 0), *places])
    )
    return ways_out.find(None, 75, {4}, 400.0)


def test_ways_of_a_map(map_of_four):
    """What another monster walks to a place, as much wider as the port is; an area none walks from,
    or to, goes by the first exit that is no climb, through areas the host does not roam too."""
    ways = {(way.area, way.target): way for way in map_of_four.ways}
    assert sorted(ways) == [(1, 2), (2, 1), (2, 4), (4, 2)]
    assert ways[2, 4].stops[0].position == (3, 0, 0)
    assert (ways[2, 4].arrive, ways[2, 4].yaw) == ((7, 7, 7), 5), "not on the ledge"
    (walked,) = ways[1, 2].stops
    assert (walked.radius, walked.node) == (300 - 150 + 400, 0)
    trigger, before = ways[4, 2].stops
    assert (trigger.position, trigger.radius) == ((6, 0, 0), 700)
    assert before.position == (7, 7, 7), "where who comes back by it stands"
    assert ways[4, 2].arrive == (0, 0, 0) and ways[1, 2].arrive == (4, 5, 6)
    assert map_of_four.places == (1, 2, 3, 4, 5, 6) and map_of_four.held == HELD


def test_a_hidden_place_gets_a_stop_it_sees():
    """Round the wall to the way's end, which loses a stop it needs no more; a way with nothing
    hidden, or nothing to add, stays the game's."""
    corners = np.array([[(0, -999, 0), (0, 999, 0), (0, 999, 1000)], [(0, -999, 0)] * 3])
    corners[1, 1:] = (0, 999, 1000), (0, -999, 1000)
    walls = (corners.astype(float), np.array([[1.0, 0, 0]] * 2), np.zeros(2))
    hidden, beside = (-500.0, 0.0, 500.0), (0.0, 0.0, 1200.0)
    stops = (Stop((900.0, 0.0, 0.0), 500.0), Stop((500.0, 0.0, 500.0), 400.0))
    one = way(1, 2, *stops, Stop((800.0, 0.0, 100.0), 600.0))
    led = ways_out._led(one, Ground((hidden, beside), *walls))
    assert led.stops == (stops[0], Stop(beside, 400.0))
    for places in ((beside,), (hidden,), (beside, (-500.0, -900.0, 500.0))):
        assert ways_out._led(one, Ground(places, *walls)) is one


def test_a_map_nobody_asks_for_has_no_ways(map_of_four):
    assert ways_out.find(None, 75, {50}, 400.0).ways == ()
    assert ways_out.find(None, 9, {4}, 400.0) is None


def test_the_way_with_the_most_stops_comes_first():
    """Else the game ends the longer way at the stops of the first."""
    short, long = way(96, 94), way(96, 97, Stop((1.0, 0.0, 0.0), 1.0), Stop((2.0, 0.0, 0.0), 1.0))
    assert ways_out.Ways((short, long)).block() == ways_out.Ways((long, short)).block()
    head_and_areas = 4 + 2 * 8
    first = struct.unpack_from("<h", ways_out.Ways((short, long)).block().data, head_and_areas)
    assert first == (97,)


def test_every_area_the_tigrex_roams_has_a_way_out(data):
    """To every other on its map, the Snowy Mountains' 94 it rests in among them, which no walking
    monster goes to."""
    found = ways_out.find(data.mhfu, 75, {97, 113, 142, 222}, 150.0)
    assert found is not None
    reached = {way.area: set() for way in found.ways}
    for target in reached:
        for away in found.toward(target):
            for area in away:
                reached[area].add(target)
    roams = Movement.for_species(data.mhfu, 75).spots.keys()
    for row in stage.read_map_table(data.mhfu):
        for area in (areas := roams & set(row) & reached.keys()):
            assert reached[area] >= areas - {area}
    assert len(reached) == 21 and {way.target for way in found.ways} & {94, 99} == {94, 99}
    assert len(found.block().data) < 6000 and all(any(way.arrive) for way in found.ways)


def test_the_ways_off_the_high_areas_stay_on_the_floor(data):
    found = ways_out.find(data.mhfu, 75, {97}, 150.0)
    ways = {(way.area, way.target): way for way in found.ways if way.area in (94, 99)}
    assert sorted(ways) == [(94, 99), (94, 100), (99, 94), (99, 96)]
    into = {(way.area, way.target) for way in found.ways if way.target in (94, 99)} - ways.keys()
    assert into == {(96, 94), (96, 99), (100, 94), (100, 99)}, "97 is not next to them"
    assert all(len(way.stops) == 3 for way in ways.values())
    assert all(abs(stop.position[1]) <= 100 for way in ways.values() for stop in way.stops)
    assert all(abs(way.arrive[1]) <= 100 for way in found.ways if way.target in (94, 99))
