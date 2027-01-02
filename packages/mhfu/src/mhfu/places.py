# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where the game's big monsters go: the areas a species roams and its ways out of them on foot,
from the MOVEMENT block its species row leads to.

    movement = Movement.for_species(game, 13)
    movement.ways[0].stops[0].position     # where it leaves the first area
"""

from __future__ import annotations

import struct
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from . import addresses, files
from .files import Extracted
from .memory import Memory, Space, Unmapped
from .structs import Species
from .views import View, f32, ptr, ptrs, s16, u16, vec3

__all__ = ["Movement", "Stop", "Way"]

Vector = tuple[float, float, float]
ROAMED = 1
"""The one of MOVEMENT.PLACES with an entry for every area the species roams."""
_SPOT = struct.Struct("<3f")
END = -1
MAX_AREAS = len(files.STAGES)
MAX_RADIUS = 5000.0
"""More than any stop of the game's."""


class _Movement(View):
    struct = addresses.MOVEMENT
    places = ptrs(addresses.MOVEMENT.PLACES)
    ways_out = ptr(addresses.MOVEMENT.WAYS_OUT)


class _AreaPlaces(View):
    struct = addresses.AREA_PLACES
    area = s16(addresses.AREA_PLACES.AREA)
    count = s16(addresses.AREA_PLACES.COUNT)
    first = ptr(addresses.AREA_PLACES.FIRST)


class _WayOut(View):
    struct = addresses.WAY_OUT
    area = s16(addresses.WAY_OUT.AREA)
    count = s16(addresses.WAY_OUT.COUNT)
    first = ptr(addresses.WAY_OUT.FIRST)
    arrive = vec3(addresses.WAY_OUT.ARRIVE)
    yaw = u16(addresses.WAY_OUT.YAW)


class _WayStop(View):
    struct = addresses.WAY_STOP
    position = vec3(addresses.WAY_STOP.POSITION)
    radius = f32(addresses.WAY_STOP.RADIUS)
    start = u16(addresses.WAY_STOP.START)
    node = u16(addresses.WAY_STOP.NODE)


@dataclass(frozen=True)
class Stop:
    """A place on a way out, and how near is there."""

    position: Vector
    radius: float
    node: int = 0
    """The entry of the script's node list that walks there."""
    start: bool = True
    """The monster may begin the way here."""


@dataclass(frozen=True)
class Way:
    """A way out of `area` on foot, and where the monster then stands in `target`. Each stop leads
    to the one before it, the first out of the area."""

    area: int
    target: int
    stops: tuple[Stop, ...]
    arrive: Vector
    yaw: int


@dataclass(frozen=True)
class Movement:
    """What a species' MOVEMENT block leads to."""

    address: int
    places: tuple[int, ...]
    """The addresses of its place lists, without that of its ways out."""
    spots: Mapping[int, tuple[Vector, ...]]
    """The areas it roams, each with the places it goes to there."""
    wall: float
    """How near a wall lets its root."""
    ways_at: int = 0
    """The address of its ways out, 0 for a species that flies from area to area."""
    ways: tuple[Way, ...] = ()

    @classmethod
    def for_species(cls, game: Extracted, species: int) -> Movement | None:
        """The species' own; None without a block, or with one in another species' overlay."""
        task = game.overlay(files.GAME_TASK)
        own = [game.species_overlay(species)] if species in files.EM_SPECIES else []
        memory = Space([task, *own])
        row = Species.for_species(task, species)
        block = _Movement(memory, row.movement)
        try:
            places, ways_at = block.places, block.ways_out
            spots = {
                entry.area: tuple(
                    memory.unpack(_SPOT, entry.first + index * _SPOT.size)
                    for index in range(entry.count)
                )
                for entry in _areas(memory, places[ROAMED])
            }
        except Unmapped:
            return None
        ways = _ways(memory, ways_at)
        return cls(block.base, places, spots, row.wall[-1], ways_at if ways else 0, ways)


def _areas(memory: Memory, address: int) -> list[_AreaPlaces]:
    out: list[_AreaPlaces] = []
    while (entry := _AreaPlaces(memory, address)).area != END and len(out) < MAX_AREAS:
        out.append(entry)
        address += addresses.AREA_PLACES.step
    return out


def _stops(memory: Memory, way: _WayOut) -> Iterator[Stop]:
    """The stops of `way`; one of the game's counts three more than it has."""
    for index in range(way.count):
        stop = _WayStop(memory, way.first + index * addresses.WAY_STOP.step)
        if stop.start > 1 or not 0 < stop.radius < MAX_RADIUS:
            return
        yield Stop(stop.position, stop.radius, stop.node, bool(stop.start))


def _ways(memory: Memory, address: int) -> tuple[Way, ...]:
    """The ways out at `address`; none when what lies there is no list of them: the block of a
    species without them ends before the pointer."""
    out = []
    try:
        for entry in _areas(memory, address):
            if entry.area not in files.STAGES:
                return ()
            for index in range(entry.count):
                way = _WayOut(memory, entry.first + index * addresses.WAY_OUT.step)
                stops = tuple(_stops(memory, way))
                if not stops:
                    return ()
                if way.area != END:
                    out.append(Way(entry.area, way.area, stops, way.arrive, way.yaw))
    except Unmapped:
        return ()
    return tuple(out)
