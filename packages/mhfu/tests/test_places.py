# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from types import SimpleNamespace

import pytest
from mhfu import addresses, files
from mhfu.memory import Image
from mhfu.places import Movement, Stop, Way

SPECIES = 13
BLOCK = int(addresses.SPECIES_TABLE) + 0x10000


def row(entries):
    """An AREA_PLACES list of (area, count, first)."""
    return b"".join(struct.pack("<hhI", *entry) for entry in (*entries, (-1, 0, 0)))


def synthetic(ways, *, roams=(97, 99), wall=350.0):
    """A game whose species 13 roams `roams` and has the list `ways` at 0x200 of its block."""
    table = bytearray(0x10000)
    at = SPECIES * addresses.SPECIES.stride
    struct.pack_into("<f", table, at + addresses.SPECIES.WALL + 4 * 4, wall)
    struct.pack_into("<I", table, at + addresses.SPECIES.MOVEMENT, BLOCK)
    head = struct.pack("<7I", *[BLOCK + 0x100] * 6, BLOCK + 0x200)
    spots = struct.pack("<6f", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    block = head.ljust(0x100, b"\0") + row((area, 2, BLOCK + 0x180) for area in roams)
    block = block.ljust(0x180, b"\0") + spots
    memory = Image(
        bytes(table) + block.ljust(0x200, b"\0") + ways.ljust(0x400, b"\0"), BLOCK - 0x10000
    )
    return SimpleNamespace(overlay=lambda _: memory, species_overlay=lambda _: memory)


def way_out(area, count, yaw=0x4000):
    return struct.pack("<hhI3fHH", area, count, BLOCK + 0x300, 4.0, 5.0, 6.0, yaw, 0)


def stop(x, radius=500.0, start=1, node=2):
    return struct.pack("<4fHH", x, 0.0, 0.0, radius, start, node)


def listed(way, *stops):
    """One way out of area 97 at 0x280 of the block, its stops at 0x300."""
    data = row([(97, 1, BLOCK + 0x280)]).ljust(0x80, b"\0") + way
    return data.ljust(0x100, b"\0") + b"".join(stops)


def test_a_species_ways_out():
    found = Movement.for_species(
        synthetic(listed(way_out(99, 2), stop(1.0), stop(2.0, start=0))), SPECIES
    )
    assert found is not None
    assert (found.address, found.wall, found.ways_at) == (BLOCK, 350.0, BLOCK + 0x200)
    spots = ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0))
    assert found.spots == {97: spots, 99: spots} and found.places == (BLOCK + 0x100,) * 6
    stops = (Stop((1.0, 0.0, 0.0), 500.0, 2), Stop((2.0, 0.0, 0.0), 500.0, 2, start=False))
    assert found.ways == (Way(97, 99, stops, (4.0, 5.0, 6.0), 0x4000),)


def test_a_count_past_the_stops_ends_at_the_last():
    found = Movement.for_species(
        synthetic(listed(way_out(99, 5), stop(1.0), stop(0.0, radius=0.0))), SPECIES
    )
    assert found is not None and [len(way.stops) for way in found.ways] == [1]


@pytest.mark.parametrize(
    "ways",
    [
        listed(way_out(99, 1), stop(1.0, radius=9000.0)),
        row([(0x7000, 1, BLOCK + 0x280)]),
        row([(97, 1, 0x1234)]),
    ],
    ids=["no stop", "no area", "no memory"],
)
def test_what_is_no_list_of_ways_is_none(ways):
    found = Movement.for_species(synthetic(ways), SPECIES)
    assert found is not None and found.ways == () and found.ways_at == 0


def test_a_block_that_is_not_there():
    gone = synthetic(b"")
    gone.overlay = lambda _: Image(bytes(0x10000), BLOCK - 0x10000)
    gone.species_overlay = gone.overlay
    assert Movement.for_species(gone, SPECIES) is None


def test_the_games_own(game):
    """Who flies out of an area has no ways; those of the others go from area to area of a map."""
    tigrex = Movement.for_species(game, 75)
    assert tigrex is not None and not tigrex.ways and tigrex.wall == 500
    assert len(tigrex.spots[97]) > 1
    walking = {}
    for species in range(1, files.SPECIES_ROWS):
        found = Movement.for_species(game, species)
        if found is not None and found.ways:
            walking[species] = found
            assert all({way.area, way.target} <= {*files.STAGES} for way in found.ways)
            assert all(stop.node < 8 for way in found.ways for stop in way.stops)
    assert len(walking) == 38
    assert walking[13].ways_at == walking[77].ways_at != walking[14].ways_at
