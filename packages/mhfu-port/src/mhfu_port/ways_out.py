# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The ways by which a port leaves an area on foot, on a host that flies: those of the species that
walk there, of the one most the port's size. An area none of them walks from, or to, is left and
entered by the map's own exits. What the port's script walks by (`brain.leave`) and its block holds
(`hit_tables`).

    ways = find(game, 75, {97}, 150.0)
    ways.toward(97)     # the areas by their distance from it, the farthest first: {area: the next}
"""

from __future__ import annotations

import dataclasses
import math
import struct
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import compress

import numpy as np
from mhfu import addresses, files, stage
from mhfu.files import Extracted
from mhfu.places import Movement, Stop, Way

from . import hit_tables
from .ground import Ground, Vector

__all__ = ["NODE", "Ways", "find"]

NODE = 0
"""The entry of the script's node list that walks to every stop."""
SPECIES = range(1, files.SPECIES_ROWS)


@dataclass(frozen=True)
class Ways:
    """A host's ways out on foot, and the block that leads the game to them."""

    ways: tuple[Way, ...]
    places: tuple[int, ...] = ()
    """The host's other place lists, which the port keeps."""
    held: int = 0
    """What the host's species row holds."""

    def toward(self, target: int) -> list[dict[int, int]]:
        """Every area with a way to `target`, by the number of areas to go, the greatest first, each
        with the area it goes to next."""
        out: list[dict[int, int]] = []
        seen, last = {target}, {target}
        while last:
            found: dict[int, int] = {}
            for way in self.ways:
                if way.target in last and way.area not in seen:
                    found.setdefault(way.area, way.target)
            seen |= set(found)
            last = set(found)
            out.insert(0, found)
        return out[1:]

    def block(self, past: float = 0.0) -> hit_tables.Movement:
        """The MOVEMENT block for a port's own (`hit_tables`), each stop `past` wider: how far past
        one its moves come to a stand, where the game asks whether it has arrived. An area's way
        with the most stops comes first: for all but 15 species the game holds the stop of every
        way to the number the first one has."""
        by_area: dict[int, list[Way]] = {}
        for way in self.ways:
            by_area.setdefault(way.area, []).append(way)
        areas_at = addresses.MOVEMENT.step
        ways_at = areas_at + addresses.AREA_PLACES.step * (len(by_area) + 1)
        stops_at = ways_at + addresses.WAY_OUT.step * len(self.ways)
        words = [int(addresses.MOVEMENT.WAYS_OUT)]
        areas, ways, stops = bytearray(), bytearray(), bytearray()
        for area, found in sorted(by_area.items()):
            words.append(areas_at + len(areas) + addresses.AREA_PLACES.FIRST)
            areas += struct.pack("<hhI", area, len(found), ways_at + len(ways))
            for way in sorted(found, key=lambda way: -len(way.stops)):
                words.append(ways_at + len(ways) + addresses.WAY_OUT.FIRST)
                ways += struct.pack(
                    "<hhI3fHH",
                    way.target,
                    len(way.stops),
                    stops_at + len(stops),
                    *way.arrive,
                    way.yaw,
                    0,
                )
                for stop in way.stops:
                    stops += struct.pack(
                        "<4fHH", *stop.position, stop.radius + past, stop.start, stop.node
                    )
        areas += struct.pack("<hhI", -1, 0, 0)
        head = struct.pack(f"<{len(self.places)}II", *self.places, areas_at)
        return hit_tables.Movement(head + areas + ways + stops, tuple(words), self.held)


def find(game: Extracted, species: int, areas: Collection[int], wall: float) -> Ways | None:
    """The ways of a port on `species` that walls hold off by `wall`, on every map with one of
    `areas`; None for a host whose areas are not known."""
    host = Movement.for_species(game, species)
    if host is None:
        return None
    movements = [found for one in SPECIES if (found := Movement.for_species(game, one)) is not None]
    walked = _walked(movements, wall)
    ways: list[Way] = []
    for row in stage.read_map_table(game):
        roamed = host.spots.keys() & set(row)
        if not roamed & set(areas):
            continue
        exits = {area: list(stage.StageOverlay.read(game, area).exits()) for area in row}
        lonely = roamed - {target for area, target in walked if area in roamed}
        grounds, entries = {}, {}
        for area in sorted(roamed):
            into = [way for found in exits.values() for way in found if way.target == area]
            places = [place for one in movements for place in one.spots.get(area, ())]
            grounds[area] = Ground.for_area(game, area, [*places, *(way.dest for way in into)])
            entries[area] = list(compress(into, _open(grounds[area], [way.dest for way in into])))
        for area, ground in grounds.items():
            known = [walked[area, target] for target in sorted(roamed) if (area, target) in walked]
            mapped = _exits(exits, area, entries, ground)
            for way in known + [way for way in mapped if not known or way.target in lonely]:
                ways.append(_wider(_led(way, ground), wall))
    return Ways(tuple(ways), host.places, host.address)


def _led(way: Way, ground: Ground) -> Way:
    """`way` with more stops, so that a monster sees one from every place in the area it can walk
    from: one that sees none goes straight for the last."""

    def hidden(stops: Sequence[Stop]) -> np.ndarray:
        seen = ground.sees(ground.places, [stop.position for stop in stops if stop.start])
        none: np.ndarray = np.all(~seen, axis=1)
        return none

    stops, radius = list(way.stops), min(stop.radius for stop in way.stops)
    while len(stops) > 1 and (hidden(stops[:-1]) == hidden(stops)).all():
        stops.pop()
    needed = len(stops)
    between = ground.walks(ground.places, ground.places)
    while (unseen := hidden(stops)).any():
        gains = between[unseen].sum(axis=0)
        routes = ground.route(stops[-1].position, ground.places)
        best = max(routes, key=lambda place: (gains[place], -len(routes[place])), default=None)
        if best is None or not gains[best]:
            break
        stops += [Stop(ground.places[place], radius) for place in routes[best]]
    return dataclasses.replace(way, stops=tuple(stops)) if len(stops) > needed else way


def _wider(way: Way, more: float) -> Way:
    """`way` for a script with one routine for it, each stop `more` units wider."""
    stops = (dataclasses.replace(stop, radius=stop.radius + more, node=NODE) for stop in way.stops)
    return dataclasses.replace(way, stops=tuple(stops))


def _walked(movements: Iterable[Movement], wall: float) -> dict[tuple[int, int], Way]:
    """Each way another species walks, that of the one most the port's size where several do; its
    stops as near as a monster no wall holds off comes."""
    lists: dict[int, Movement] = {}
    for found in movements:
        known = lists.get(found.ways_at)
        if found.ways and (known is None or found.wall < known.wall):
            lists[found.ways_at] = found
    out: dict[tuple[int, int], Way] = {}
    for movement in sorted(lists.values(), key=lambda one: (abs(one.wall - wall), -one.wall)):
        for way in movement.ways:
            if any(way.arrive):  # a few lists leave out where a way comes in
                out.setdefault((way.area, way.target), _wider(way, -min(movement.wall, wall)))
    return out


def _open(ground: Ground, ends: Sequence[Vector]) -> list[bool]:
    """Which of `ends` a monster walks to from most of the area: the others lie on a ledge only a
    hunter climbs."""
    reach = [len(ground.route(end, ground.places)) for end in ends]
    return [2 * places >= max(reach) for places in reach]


def _exits(
    exits: Mapping[int, Sequence[stage.Exit]],
    area: int,
    entries: Mapping[int, Sequence[stage.Exit]],
    ground: Ground,
) -> list[Way]:
    """The map's ways from `area` to those of `entries`, the areas the host roams, straight or
    through others: out by the first exit that is open, in by the open one nearest to where the
    last one leads."""
    first = [(way, way, _before(exits, area, way)) for way in exits[area]]
    todo = list(compress(first, _open(ground, [before for *_, before in first])))
    out: list[Way] = []
    seen = {area}
    for way, leaves, before in todo:
        if way.target in seen or way.target not in exits:
            continue
        seen.add(way.target)
        if way.target in entries:
            dest = way.dest
            into = min(entries[way.target], key=lambda one: math.dist(one.dest, dest))
            stops = (Stop(leaves.trigger, leaves.radius), Stop(before, leaves.radius))
            out.append(Way(area, way.target, stops, into.dest, into.yaw))
        else:
            todo += [(onward, leaves, before) for onward in exits[way.target]]
    return out


def _before(exits: Mapping[int, Sequence[stage.Exit]], area: int, way: stage.Exit) -> Vector:
    """The place before an exit of `area`: where who comes back by it stands."""
    backs = [back.dest for back in exits.get(way.target, ()) if back.target == area]
    return min(backs, key=lambda place: math.dist(place, way.trigger), default=way.trigger)
