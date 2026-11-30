# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Getting around a quest map: its exits, an area change on request, and walks planned over the
floor.

    plan = Map.live(s, Extracted.find())   # the map on screen, every stage's exits
    goto(s, point, plan)                   # one area change straight to the point
    walk(s, point, plan)                   # walked: exit to exit, on paths over the floor

An exit fires when the hunter's position is inside its trigger (INTERSECTING_EXIT, every frame
in EXIT_CHECK), walked in, knocked in or teleported in. The same change can be asked for: stop
at AREA_CHANGE_POLL, point MONSTER_MANAGER.EXIT at a STAGE_EXIT, set REQUESTS bit 0 and
HUNTER.EXITING. EXIT_CHECK rewrites EXIT every frame, so a write while the game runs is lost or
reaches the poll as 0 and crashes it. The record's target, landing and facing may be rewritten in
that stop: the area change copies them at once and the next stage's overlay replaces the record.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from mhfu import addresses, points
from mhfu.files import Extracted
from mhfu.points import Point
from mhfu.stage import (
    WALL_CHUNK,
    Exit,
    Floor,
    NotLoaded,
    StageOverlay,
    Triangle,
    map_manager,
    read_map_table,
)
from mhfu.structs import AreaChange, Hunter

from mhfu_live import area, boot, teleport
from mhfu_live import navigation as nav
from mhfu_live.navigation import GroundPoint
from mhfu_live.session import Session

__all__ = [
    "Climb",
    "Drop",
    "Gate",
    "Map",
    "NavGrid",
    "NoPath",
    "change_area",
    "faces",
    "goto",
    "ledges",
    "plan_walk",
    "terrain",
    "walk",
    "wall_climbs",
]

Vec3 = tuple[float, float, float]
Log = Callable[[str], None]

STEP = 100.0
"""Spacing of the walk planner's floor samples; the hunter is about 100 wide."""
RISE = 1.0
"""Climb per unit walked the planner allows (45 degrees); a drop is any height."""
LEVEL = 150.0
"""Floor heights closer than this under one sample are one level."""
HEADROOM = 900.0
"""A level with another this close above is under a tent, a rock or a crate: not walkable."""
STEEP = 0.7
"""A wall-chunk triangle with |normal y| under this stops the hunter."""
CLEARANCE = 75.0
"""Samples this close to a wall in x and z are not walked: every point of a sample's square is
within step / sqrt(2) of its centre."""
BODY = (40.0, 250.0)
"""A wall blocks a level whose floor plus this band it overlaps: a face that ends at the feet
is a ledge to step off."""
SEARCH = 250_000
"""Planner nodes expanded before it gives up."""
LEG = 1500.0
"""Longest straight leg of a planned path; a turning camera drifts on longer ones."""
REPLANS = 4
"""Walks re-planned around a spot that blocked the hunter, per stage."""
CLIMB_COST = 300.0
"""What a climb counts as in walked units, besides its height."""
CLIMB_MATERIALS = (9, 10)
"""Collision materials of a climbable wall: 10 roots and vines, 9 rock (`file-formats`)."""
VERTICAL = 0.34
"""A climbable triangle's |normal y| is under this; material 9 is also flat bulk floor."""
FOOT = 100.0
"""How far in front of a climbable wall its foot is."""
TOP = 150.0
"""How far behind a climbable wall's top edge the hunter stands after it."""
LEDGE = (120.0, 350.0)
"""A step this high is climbed onto (section 1's two: 200 and 300); lower is walked."""
LEDGE_SLACK = 100.0
"""A ledge's floor is this close to its wall's foot and top."""
LEDGE_EVERY = 300.0
"""Spacing of the climbs found along one ledge."""
LEDGE_WIDTH = 150.0
"""A face narrower than this is a corner, where a climb slides off."""
BUCKET = 500.0
"""Cell size of the spatial buckets that join wall triangles into faces."""
CLIMB_SPEED = 60.0
"""Units a second a climb gains, a little under the 75 measured on a section-2 root."""
CHANGE_COST = 1000.0
"""What an area change counts as in walked units: the load."""
CLIMB_TRIES = ((0.0, 0.0), (0.0, 60.0), (0.0, -60.0), (-12.0, 0.0), (12.0, 0.0))
"""(degrees turned, units shifted along the wall) per try: a grab is sensitive to where the
hunter meets the wall as well as to the angle."""
OVERRIDE = 250.0
"""A hand-set climb point replaces the climbs found this close to it."""
CLIMB_AT = 45.0
"""How close to its foot a climb starts."""
CLIMB_LIFT = 40.0
"""Height a climb must gain to count."""
CHANGE_TIMEOUT = 45.0
"""Seconds an area change may take: 25-33 s measured in the desert and forest at normal speed."""


class NoPath(LookupError):
    """The planner found no walk on the floor; a ledge needs a climb point."""


# --- exits ---


@dataclass(frozen=True)
class Gate:
    """One STAGE_EXIT of `stage`, as the engine tests it; `exit` is its record, at its live
    address (`exit.base`)."""

    stage: int
    exit: Exit

    @cached_property
    def end(self) -> Vec3 | None:
        """A capsule's far end (STAGE_EXIT.FLAG 1); None for the cylinder."""
        return self.exit.end if self.exit.flag == 1 else None

    @property
    def centre(self) -> GroundPoint:
        trigger_x, _, trigger_z = self.exit.trigger
        if self.end is None:
            return trigger_x, trigger_z
        return (trigger_x + self.end[0]) / 2, (trigger_z + self.end[2]) / 2

    def holds(self, x: float, y: float, z: float) -> bool:
        """The trigger test of INTERSECTING_EXIT; a capsule is measured in x and z."""
        trigger_x, trigger_y, trigger_z = self.exit.trigger
        radius = self.exit.radius
        if not trigger_y <= y < trigger_y + self.exit.height:
            return False
        if self.end is None:
            return (x - trigger_x) ** 2 + (z - trigger_z) ** 2 <= radius**2
        return (
            _segment_distance((x, z), (trigger_x, trigger_z), (self.end[0], self.end[2])) <= radius
        )

    def spot(self, floor: Floor, step: float = STEP) -> Vec3 | None:
        """A point on the floor inside the trigger, the nearest to its centre; None for none."""
        centre_x, centre_z = self.centre
        rings = int(self.exit.radius // step) + 1
        for ring in range(rings):
            radius = ring * step
            point_count = max(1, int(2 * math.pi * radius // step))
            for point_index in range(point_count):
                x, z = (
                    centre_x + radius * math.sin(2 * math.pi * point_index / point_count),
                    centre_z + radius * math.cos(2 * math.pi * point_index / point_count),
                )
                for y in floor.heights(x, z):
                    if self.holds(x, y, z):
                        return x, y, z
        return None


def _triangle_distance(point: GroundPoint, corners: Sequence[GroundPoint]) -> float:
    """From `point` to a triangle in x and z: 0 inside, else to its nearest edge."""
    (first_x, first_z), (second_x, second_z), (third_x, third_z) = corners
    point_x, point_z = point
    edge_sides = (
        (second_x - first_x) * (point_z - first_z) - (second_z - first_z) * (point_x - first_x),
        (third_x - second_x) * (point_z - second_z) - (third_z - second_z) * (point_x - second_x),
        (first_x - third_x) * (point_z - third_z) - (first_z - third_z) * (point_x - third_x),
    )
    if all(side >= 0 for side in edge_sides) or all(side <= 0 for side in edge_sides):
        return 0.0
    return min(
        _segment_distance(point, corners[index], corners[(index + 1) % 3]) for index in range(3)
    )


def _segments_cross(
    start: GroundPoint, end: GroundPoint, other_start: GroundPoint, other_end: GroundPoint
) -> bool:
    def side(origin: GroundPoint, first: GroundPoint, second: GroundPoint) -> float:
        return (first[0] - origin[0]) * (second[1] - origin[1]) - (first[1] - origin[1]) * (
            second[0] - origin[0]
        )

    return (
        side(start, end, other_start) * side(start, end, other_end) < 0
        and side(other_start, other_end, start) * side(other_start, other_end, end) < 0
    )


def _segment_distance(
    point: GroundPoint, segment_start: GroundPoint, segment_end: GroundPoint
) -> float:
    (point_x, point_z), (start_x, start_z), (end_x, end_z) = point, segment_start, segment_end
    delta_x, delta_z = end_x - start_x, end_z - start_z
    length = delta_x * delta_x + delta_z * delta_z
    fraction = (
        0.0
        if not length
        else max(
            0.0, min(1.0, ((point_x - start_x) * delta_x + (point_z - start_z) * delta_z) / length)
        )
    )
    return math.hypot(
        point_x - start_x - fraction * delta_x, point_z - start_z - fraction * delta_z
    )


@dataclass
class Map:
    """The stages of one map row and their exits, from the extracted stage overlays (which load
    at a fixed address, so a record's address is its live one)."""

    stages: tuple[int, ...]
    gates: dict[int, list[Gate]]
    game: Extracted | None = None
    _grids: dict[tuple[int, tuple[Point, ...]], NavGrid] = field(default_factory=dict)

    @classmethod
    def read(cls, game: Extracted, stages: Iterable[int]) -> Map:
        stages = tuple(stages)
        return cls(stages, {stage: _gates(game, stage) for stage in stages}, game)

    @classmethod
    def live(cls, session: Session, game: Extracted) -> Map:
        """The map row the session plays."""
        row = map_manager(session.mem).row
        return cls.read(game, read_map_table(game)[row])

    def path(self, start: int, goal: int, banned: Iterable[Gate] = ()) -> list[Gate]:
        """The exits from `start` to `goal`, fewest first, none of `banned`; [] when start is
        goal."""
        skip = set(banned)
        came: dict[int, Gate | None] = {start: None}
        todo = deque([start])
        while todo and goal not in came:
            stage = todo.popleft()
            for gate in self.gates.get(stage, []):
                if gate.exit.target not in came and gate not in skip:
                    came[gate.exit.target] = gate
                    todo.append(gate.exit.target)
        if goal not in came:
            raise NoPath(f"no exits lead from st{start:03d} to st{goal:03d}")
        out: list[Gate] = []
        while (step := came[goal]) is not None:
            out.append(step)
            goal = step.stage
        return out[::-1]

    def grid(self, stage: int, climbs: Sequence[Point] = ()) -> NavGrid:
        """The stage's walk planner from its file: floor, walls, its climbable walls and the
        climb points set on it (or on its twin); read once."""
        key = (stage, tuple(climbs))
        if key not in self._grids:
            if self.game is None:
                raise NoPath("planning across stages needs the extracted game")
            floor = Floor.from_file(self.game, stage)
            try:
                walls = list(Floor.from_file(self.game, stage, WALL_CHUNK).triangles())
            except NotLoaded:
                walls = []
            self._grids[key] = terrain(
                floor, walls, [climb for climb in climbs if self._is_on_stage(climb, stage)]
            )
        return self._grids[key]

    def _is_on_stage(self, point: Point, stage: int) -> bool:
        try:
            return self.local(point.stage) == stage
        except LookupError:
            return False

    def route(
        self,
        stage: int,
        position: Vec3,
        goal: Point,
        climbs: Sequence[Point] = (),
        banned: Iterable[Gate] = (),
    ) -> list[Gate]:
        """The exits to take from `position` on `stage` to `goal`, the walk and climbs shortest:
        Dijkstra over (stage, where the hunter enters it), each stage flooded from its file.
        [] when the goal is on `stage` and walkable; NoPath when no way leads there."""
        target = self.local(goal.stage)
        goal_x, goal_y, goal_z = goal.position

        def done(x: float, y: float, z: float) -> bool:
            return math.hypot(x - goal_x, z - goal_z) <= 2 * STEP and abs(y - goal_y) < LEVEL

        skip = set(banned)
        tie = itertools.count()
        todo: list[tuple[float, int, int | None, Vec3, tuple[Gate, ...]]] = [
            (0.0, next(tie), stage, position, ())
        ]
        seen: set[tuple[int, int, int]] = set()
        while todo:
            cost, _, current_stage, pos, path = heapq.heappop(todo)
            if current_stage is None:
                return list(path)
            key = (current_stage, int(pos[0] // STEP), int(pos[2] // STEP))
            if key in seen:
                continue
            seen.add(key)
            gates = [
                gate
                for gate in self.gates.get(current_stage, [])
                if gate not in skip and gate.exit.target in self.stages
            ]
            reach, here = self.grid(current_stage, climbs).flood(
                pos, gates, done if current_stage == target else None
            )
            if here is not None:
                heapq.heappush(todo, (cost + here, next(tie), None, pos, path))
            for gate, walked in reach.items():
                heapq.heappush(
                    todo,
                    (
                        cost + walked + CHANGE_COST,
                        next(tie),
                        gate.exit.target,
                        gate.exit.dest,
                        (*path, gate),
                    ),
                )
        raise NoPath(f"no walk or climb leads from st{stage:03d} to {goal.name} (st{target:03d})")

    def local(self, stage: int) -> int:
        """`stage` on this map: itself, or the stage of the same frame (`points.frame`: the
        other time of day)."""
        if stage in self.stages:
            return stage
        if self.game is not None:
            mine = points.frame(self.game, stage)
            for other_stage in self.stages:
                if mine and points.frame(self.game, other_stage) == mine:
                    return other_stage
        raise LookupError(f"st{stage:03d} is not on this map ({_names(self.stages)})")


def _gates(game: Extracted, stage: int) -> list[Gate]:
    return [Gate(stage, stage_exit) for stage_exit in StageOverlay.read(game, stage).exits()]


def _names(stages: Iterable[int]) -> str:
    return " ".join(f"st{stage:03d}" for stage in stages)


# --- an area change on request ---


def change_area(
    session: Session,
    gate: Gate,
    *,
    target: int | None = None,
    dest: Vec3 | None = None,
    yaw: int | None = None,
    timeout: float = CHANGE_TIMEOUT,
) -> int:
    """Leave the stage through `gate`, to its target and landing or to those given; returns
    AREA_INDEX in the new stage. The game stops once, at AREA_CHANGE_POLL."""
    start = session.game.area_index
    record = Exit(session.mem, gate.exit.base)
    original = session.mem.read(gate.exit.base, addresses.STAGE_EXIT.size)
    client = session.client
    try:
        with client.breakpoint(addresses.AREA_CHANGE_POLL) as hits:
            hits.next(timeout)
            if target is not None:
                record.target = target
            if dest is not None:
                record.dest = dest
            if yaw is not None:
                record.yaw = yaw
            changer = AreaChange(session.mem, addresses.MONSTER_MANAGER_SINGLETON)
            changer.exit = gate.exit.base
            changer.requests = changer.requests | 1
            Hunter(session.mem, addresses.PLAYER_ENTITY).exiting = 1
    finally:
        if client.status().stepping:
            client.resume()
    try:
        return area.wait_for_transition(session, start, timeout)
    except TimeoutError:
        if map_manager(session.mem).stage == gate.stage:
            session.mem.write(gate.exit.base, original)
        raise


def goto(session: Session, point: Point, plan: Map, log: Log | None = None) -> Vec3:
    """Put the hunter on the floor at `point`, changing area first if it is on another stage.

    One area change, through any exit of this stage, with the record's target and landing
    rewritten to the point; the floor under it is then found by a teleport.
    """
    say = log or (lambda _: None)
    here = map_manager(session.mem).stage
    stage = plan.local(point.stage)
    x, y, z = point.position
    if stage != here:
        gates = plan.gates.get(here)
        if not gates:
            raise NoPath(f"st{here:03d} has no exit to leave by")
        gate = next((candidate for candidate in gates if candidate.exit.target == stage), gates[0])
        landed = change_area(session, gate, target=stage, dest=point.position)
        say(f"st{here:03d} -> st{landed:03d}")
        if landed != stage:
            raise RuntimeError(f"asked for st{stage:03d}, landed in st{landed:03d}")
        session.wait(lambda: session.game.player.loaded, 10.0, "the hunter after the load")
    return teleport.teleport(session, x, z, near=y)


# --- walks planned over the floor ---

Node = tuple[int, int, int]


@dataclass(frozen=True)
class Climb:
    """A ledge or a climbable wall the planner may take: walk to `foot`, climb facing
    `heading` (degrees), and stand on the floor at `top`."""

    foot: Vec3
    heading: float
    top: Vec3
    kind: str = "point"
    """"wall" (climbable material), "ledge" (a short unmarked step) or "point" (hand-set)."""

    @property
    def height(self) -> float:
        return self.top[1] - self.foot[1]


@dataclass(frozen=True)
class Drop:
    """A cliff edge the walk steps off, from `edge` down to `foot`: one way."""

    edge: Vec3
    foot: Vec3


Step = Vec3 | Climb | Drop
"""A planned walk: floor points to walk to in turn, the climbs and the drops between them."""


@dataclass(frozen=True)
class Face:
    """One flat climbable wall: its outward normal in x and z (the side the hunter climbs
    from), its middle at the wall, its width along the wall and its height span."""

    normal: GroundPoint
    middle: GroundPoint
    width: float
    span: tuple[float, float]


def faces(walls: Iterable[Triangle]) -> list[Face]:
    """The climbable walls among `walls`: material 9 or 10 on near-vertical triangles, those of
    one plane and touching joined into one face."""
    return _faces(
        [
            triangle
            for triangle in walls
            if triangle.material in CLIMB_MATERIALS and _vertical(triangle)
        ]
    )


def ledges(floor: Floor, walls: Iterable[Triangle]) -> list[Climb]:
    """The steps a hunter climbs onto (`navigation.climb`): an unmarked near-vertical face
    between floor in front at its foot and floor behind at its top, a LEDGE above it. A climb
    every LEDGE_EVERY units along a face, LEDGE_EVERY / 2 in from its ends, square on to it;
    faces narrower than LEDGE_WIDTH (corners) none."""
    hi_rise = LEDGE[1]
    short = [
        triangle
        for triangle in walls
        if _vertical(triangle)
        and triangle.material not in CLIMB_MATERIALS
        and max(triangle.first_vertex[1], triangle.second_vertex[1], triangle.third_vertex[1])
        - min(triangle.first_vertex[1], triangle.second_vertex[1], triangle.third_vertex[1])
        <= hi_rise + LEVEL
    ]
    out: dict[tuple[int, int, int, int], Climb] = {}
    for face in _faces(short):
        if face.width < LEDGE_WIDTH:
            continue
        (normal_x, normal_z), (middle_x, middle_z), (bottom, top) = (
            face.normal,
            face.middle,
            face.span,
        )
        along = (normal_z, -normal_x)
        sample_count = max(1, int(face.width // LEDGE_EVERY))
        for sample in range(sample_count):
            off = (sample + 0.5) / sample_count * face.width - face.width / 2
            point_x, point_z = middle_x + off * along[0], middle_z + off * along[1]
            for side_x, side_z in ((normal_x, normal_z), (-normal_x, -normal_z)):
                climb = _ledge(floor, (point_x, point_z), (side_x, side_z), bottom, top)
                if climb is not None:
                    foot_x, _, foot_z = climb.foot
                    top_x, _, top_z = climb.top
                    key = (
                        int(foot_x // STEP),
                        int(foot_z // STEP),
                        int(top_x // STEP),
                        int(top_z // STEP),
                    )
                    out.setdefault(key, climb)
    return list(out.values())


def _ledge(
    floor: Floor, position: GroundPoint, out: GroundPoint, bottom: float, top: float
) -> Climb | None:
    """The climb up a face at `position` from the side `out` points to, if that side is a ledge."""
    (point_x, point_z), (side_x, side_z) = position, out
    foot_x, foot_z, top_x, top_z = (
        point_x + FOOT * side_x,
        point_z + FOOT * side_z,
        point_x - TOP * side_x,
        point_z - TOP * side_z,
    )
    feet = [y for y in floor.heights(foot_x, foot_z) if abs(y - bottom) < LEDGE_SLACK]
    tops = [y for y in floor.heights(top_x, top_z) if abs(y - top) < LEDGE_SLACK]
    if not feet or not tops or not LEDGE[0] < max(tops) - min(feet) <= LEDGE[1]:
        return None
    heading = math.degrees(math.atan2(-side_x, -side_z))
    return Climb((foot_x, min(feet), foot_z), heading, (top_x, max(tops), top_z), "ledge")


def _vertical(triangle: Triangle) -> bool:
    return abs(triangle.normal[1]) < VERTICAL


def _faces(tris: Sequence[Triangle]) -> list[Face]:
    """`tris` joined into flat faces: coplanar and touching (`_same_face`), transitively."""
    parent = list(range(len(tris)))

    def root(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    buckets: dict[tuple[int, int], list[int]] = {}
    for index, triangle in enumerate(tris):
        x_values = [
            vertex[0]
            for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
        ]
        z_values = [
            vertex[2]
            for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
        ]
        for bucket_x in range(int(min(x_values) // BUCKET), int(max(x_values) // BUCKET) + 1):
            for bucket_z in range(int(min(z_values) // BUCKET), int(max(z_values) // BUCKET) + 1):
                buckets.setdefault((bucket_x, bucket_z), []).append(index)
    for members in buckets.values():
        for position, index in enumerate(members):
            for other_index in members[position + 1 :]:
                if root(index) != root(other_index) and _same_face(tris[index], tris[other_index]):
                    parent[root(index)] = root(other_index)
    groups: dict[int, list[Triangle]] = {}
    for index, triangle in enumerate(tris):
        groups.setdefault(root(index), []).append(triangle)
    return [_face(group) for group in groups.values()]


def _face(group: Sequence[Triangle]) -> Face:
    normal_x = sum(triangle.normal[0] for triangle in group)
    normal_z = sum(triangle.normal[2] for triangle in group)
    length = math.hypot(normal_x, normal_z)
    normal = (normal_x / length, normal_z / length)
    along = (normal[1], -normal[0])
    verts = [
        vertex
        for triangle in group
        for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
    ]
    offsets = [vertex[0] * along[0] + vertex[2] * along[1] for vertex in verts]
    centre_x, centre_z = (
        sum(vertex[0] for vertex in verts) / len(verts),
        sum(vertex[2] for vertex in verts) / len(verts),
    )
    mid = (min(offsets) + max(offsets)) / 2 - (centre_x * along[0] + centre_z * along[1])
    middle = (centre_x + mid * along[0], centre_z + mid * along[1])
    span = (min(vertex[1] for vertex in verts), max(vertex[1] for vertex in verts))
    return Face(normal, middle, max(offsets) - min(offsets), span)


def _same_face(triangle: Triangle, other: Triangle) -> bool:
    """Coplanar (normals within ~10 degrees, the planes within 30 units) and touching."""
    dot = triangle.normal[0] * other.normal[0] + triangle.normal[2] * other.normal[2]
    if dot < 0.985:
        return False
    if (
        abs(
            sum(triangle.normal[axis] * other.first_vertex[axis] for axis in range(3))
            + triangle.plane_offset
        )
        > 30
    ):
        return False
    return any(
        math.dist(corner, other_corner) < 60
        for corner in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
        for other_corner in (other.first_vertex, other.second_vertex, other.third_vertex)
    )


def wall_climbs(floor: Floor, walls: Iterable[Triangle]) -> list[Climb]:
    """A climb per climbable face whose foot and top have floor: the foot FOOT in front at the
    lowest level the wall rises above, the top TOP behind at the highest level it reaches."""
    out = []
    for face in faces(walls):
        (normal_x, normal_z), (middle_x, middle_z), (low, high) = (
            face.normal,
            face.middle,
            face.span,
        )
        foot_x, foot_z = middle_x + FOOT * normal_x, middle_z + FOOT * normal_z
        feet = [y for y in floor.heights(foot_x, foot_z) if low - LEVEL * 2 <= y <= high - LEVEL]
        if not feet:
            continue
        foot = min(feet)
        top_x, top_z = middle_x - TOP * normal_x, middle_z - TOP * normal_z
        tops = [y for y in floor.heights(top_x, top_z) if foot + LEVEL < y <= high + LEVEL * 2]
        if not tops:
            continue
        heading = math.degrees(math.atan2(-normal_x, -normal_z))
        out.append(Climb((foot_x, foot, foot_z), heading, (top_x, max(tops), top_z), "wall"))
    return out


class NavGrid:
    """The walkable floor of one stage as samples every `step` units, levels kept apart.

    Two neighbouring samples connect when the higher is at most RISE per unit walked above the
    lower one, or lower by anything (a drop); a climb joins the foot of a ledge to its top.
    Samples near a wall, under a roof, in `avoid` (other exits' triggers) or in `blocked` (where
    a walk got stuck) are never entered.
    """

    def __init__(
        self,
        floor: Floor,
        walls: Iterable[Triangle] = (),
        step: float = STEP,
        rise: float = RISE,
        avoid: Iterable[Gate] = (),
    ) -> None:
        self.floor, self.step, self.rise = floor, step, rise
        self.avoid = list(avoid)
        cell_size_x, cell_size_z = floor.cell
        grid_size_x, grid_size_z = floor.grid
        self.size = (int(grid_size_x * cell_size_x // step), int(grid_size_z * cell_size_z // step))
        self.blocked: set[tuple[int, int]] = set()
        self.walls: dict[tuple[int, int], list[tuple[float, float]]] = {}
        self.lines: dict[
            tuple[int, int], list[tuple[GroundPoint, GroundPoint, tuple[float, float]]]
        ] = {}
        for triangle in walls:
            if abs(triangle.normal[1]) < STEEP:
                self._wall(triangle)
        self.climbs: dict[Node, list[tuple[Node, Climb]]] = {}
        self._raw: dict[tuple[int, int], list[float]] = {}
        self._levels: dict[tuple[int, int], list[float]] = {}

    def _wall(self, triangle: Triangle) -> None:
        corners = [
            (vertex[0], vertex[2])
            for vertex in (triangle.first_vertex, triangle.second_vertex, triangle.third_vertex)
        ]
        corner_heights = (
            triangle.first_vertex[1],
            triangle.second_vertex[1],
            triangle.third_vertex[1],
        )
        span = (min(corner_heights), max(corner_heights))
        low = [
            int((min(corner[axis] for corner in corners) - CLEARANCE) // self.step)
            for axis in (0, 1)
        ]
        high = [
            int((max(corner[axis] for corner in corners) + CLEARANCE) // self.step)
            for axis in (0, 1)
        ]
        for cell_x in range(low[0], high[0] + 1):
            for cell_z in range(low[1], high[1] + 1):
                if _triangle_distance(self.cell_centre(cell_x, cell_z), corners) <= CLEARANCE:
                    self.walls.setdefault((cell_x, cell_z), []).append(span)
        edges = [(corners[index], corners[(index + 1) % 3]) for index in range(3)]
        edge_start, edge_end = max(edges, key=lambda edge: math.dist(*edge))
        for cell_x in range(low[0], high[0] + 1):
            for cell_z in range(low[1], high[1] + 1):
                self.lines.setdefault((cell_x, cell_z), []).append((edge_start, edge_end, span))

    def crosses(self, start: GroundPoint, end: GroundPoint, y: float) -> bool:
        """The straight walk p -> q at floor height `y` runs into a wall."""
        cells = {
            (
                int((start[0] + (end[0] - start[0]) * step_index / 8) // self.step),
                int((start[1] + (end[1] - start[1]) * step_index / 8) // self.step),
            )
            for step_index in range(9)
        }
        return any(
            low < y + BODY[1]
            and high > y + BODY[0]
            and _segments_cross(start, end, edge_start, edge_end)
            for cell in cells
            for edge_start, edge_end, (low, high) in self.lines.get(cell, [])
        )

    def cell_centre(self, cell_x: int, cell_z: int) -> GroundPoint:
        """The ground point at the centre of cell (`cell_x`, `cell_z`)."""
        return (cell_x + 0.5) * self.step, (cell_z + 0.5) * self.step

    def raw(self, cell_x: int, cell_z: int) -> list[float]:
        """Floor heights of a sample, one per level."""
        key = (cell_x, cell_z)
        if key not in self._raw:
            x, z = self.cell_centre(cell_x, cell_z)
            out: list[float] = []
            for y in sorted(self.floor.heights(x, z)):
                if not out or y - out[-1] > LEVEL:
                    out.append(y)
                else:
                    out[-1] = y
            self._raw[key] = out
        return self._raw[key]

    def walled(self, cell: tuple[int, int], y: float) -> bool:
        return any(
            low < y + BODY[1] and high > y + BODY[0] for low, high in self.walls.get(cell, [])
        )

    def levels(self, cell_x: int, cell_z: int) -> list[float]:
        """The levels of a sample a hunter may stand on: none with floor above it within
        HEADROOM (a tent, a rock), none in an avoided trigger. One next to a wall (`walled`)
        is walked to only by dropping onto it."""
        key = (cell_x, cell_z)
        if key not in self._levels:
            x, z = self.cell_centre(cell_x, cell_z)
            raw = self.raw(cell_x, cell_z)
            self._levels[key] = [
                y
                for y in raw
                if not any(y + LEVEL < other_height < y + HEADROOM for other_height in raw)
                and not any(gate.holds(x, y, z) for gate in self.avoid)
            ]
        return self._levels[key]

    def open(self, cell: tuple[int, int]) -> list[tuple[int, float]]:
        """(index, height) of the cell's levels a walk may enter: not blocked, off the walls."""
        if cell in self.blocked:
            return []
        return [
            (level, y) for level, y in enumerate(self.levels(*cell)) if not self.walled(cell, y)
        ]

    def node(self, x: float, y: float, z: float, reach: int = 1) -> Node | None:
        """The walkable sample nearest (x, z) within `reach` samples, at the level nearest `y`."""
        cell_x, cell_z = int(x // self.step), int(z // self.step)
        found = []
        for offset_x in range(-reach, reach + 1):
            for offset_z in range(-reach, reach + 1):
                open_levels = self.open((cell_x + offset_x, cell_z + offset_z))
                if open_levels:
                    level, level_height = min(
                        open_levels, key=lambda candidate: abs(candidate[1] - y)
                    )
                    sample_x, sample_z = self.cell_centre(cell_x + offset_x, cell_z + offset_z)
                    found.append(
                        (
                            math.hypot(sample_x - x, sample_z - z) + abs(level_height - y),
                            (cell_x + offset_x, cell_z + offset_z, level),
                        )
                    )
        return min(found)[1] if found else None

    def height(self, node: Node) -> float:
        return self.levels(node[0], node[1])[node[2]]

    def point(self, node: Node) -> Vec3:
        x, z = self.cell_centre(node[0], node[1])
        return x, self.height(node), z

    def add_edge(self, climb: Climb) -> bool:
        """Join the samples at the climb's foot and top; False where either has none that
        reaches it without a wall between."""
        start, top = self._near(climb.foot), self._near(climb.top)
        if start is None or top is None:
            return False
        self.climbs.setdefault(start, []).append((top, climb))
        return True

    def _near(self, position: Vec3, reach: int = 2) -> Node | None:
        """The walkable sample nearest `position`, on its level, with no wall between them."""
        x, y, z = position
        cell_x, cell_z = int(x // self.step), int(z // self.step)
        found = []
        for offset_x in range(-reach, reach + 1):
            for offset_z in range(-reach, reach + 1):
                cell = (cell_x + offset_x, cell_z + offset_z)
                open_levels = self.open(cell)
                if not open_levels:
                    continue
                level, level_height = min(open_levels, key=lambda candidate: abs(candidate[1] - y))
                sample_x, sample_z = self.cell_centre(*cell)
                if abs(level_height - y) < LEVEL and not self.crosses(
                    (sample_x, sample_z), (x, z), level_height
                ):
                    found.append((math.hypot(sample_x - x, sample_z - z), (*cell, level)))
        return min(found)[1] if found else None

    def drop(self, climb: Climb) -> None:
        """Forget a climb that did not lift the hunter."""
        for node, edges in self.climbs.items():
            self.climbs[node] = [edge for edge in edges if edge[1] != climb]

    def add_climb(self, foot: Vec3, heading: float, reach: float = 600.0) -> Climb | None:
        """Join the foot of a ledge to the first floor higher up along `heading` degrees;
        None where either end has no walkable sample."""
        if self.node(*foot, reach=2) is None:
            return None
        heading_radians, foot_height = math.radians(heading), foot[1]
        distance = self.step / 2
        while distance <= reach:
            x, z = (
                foot[0] + distance * math.sin(heading_radians),
                foot[2] + distance * math.cos(heading_radians),
            )
            cell_x, cell_z = int(x // self.step), int(z // self.step)
            higher_levels = [y for y in self.levels(cell_x, cell_z) if y - foot_height > LEVEL / 2]
            if higher_levels:
                top_x, top_z = self.cell_centre(cell_x, cell_z)
                climb = Climb(foot, heading, (top_x, min(higher_levels), top_z))
                return climb if self.add_edge(climb) else None
            distance += self.step / 2
        return None

    def neighbours(self, node: Node) -> Iterable[tuple[Node, float]]:
        cell_x, cell_z, level = node
        y = self.height(node)
        for top, climb in self.climbs.get(node, []):
            yield top, CLIMB_COST + climb.height
        for offset_x in (-1, 0, 1):
            for offset_z in (-1, 0, 1):
                if not offset_x and not offset_z:
                    continue
                neighbour_x, neighbour_z = cell_x + offset_x, cell_z + offset_z
                if not (0 <= neighbour_x < self.size[0] and 0 <= neighbour_z < self.size[1]):
                    continue
                if (neighbour_x, neighbour_z) in self.blocked:
                    continue
                neighbour_levels = self.levels(neighbour_x, neighbour_z)
                if not neighbour_levels:
                    continue
                run = self.step * math.hypot(offset_x, offset_z)
                neighbour_level = min(
                    range(len(neighbour_levels)), key=lambda index: abs(neighbour_levels[index] - y)
                )
                rise = neighbour_levels[neighbour_level] - y
                if rise > self.rise * run:
                    continue
                if rise >= -LEDGE[0] and self.walled(
                    (neighbour_x, neighbour_z), neighbour_levels[neighbour_level]
                ):
                    continue  # a walk keeps off walls; a drop may land beside one
                yield (neighbour_x, neighbour_z, neighbour_level), run

    def flood(
        self,
        start: Vec3,
        gates: Sequence[Gate],
        goal: Callable[[float, float, float], bool] | None = None,
    ) -> tuple[dict[Gate, float], float | None]:
        """The walked cost from `start` into each of `gates` (a trigger ends a walk into it)
        and to the first sample `goal` accepts; a gate or goal out of reach is left out."""
        first = self.node(*start, reach=2)
        if first is None:
            return {}, None
        cost = {first: 0.0}
        todo = [(0.0, first)]
        reached: dict[Gate, float] = {}
        found: float | None = None
        expanded = 0
        while todo and expanded < SEARCH:
            walked, node = heapq.heappop(todo)
            if walked > cost[node]:
                continue
            expanded += 1
            x, y, z = self.point(node)
            inside = [gate for gate in gates if gate.holds(x, y, z)]
            for gate in inside:
                reached.setdefault(gate, walked)
            if found is None and goal is not None and goal(x, y, z):
                found = walked
            if len(reached) == len(gates) and (goal is None or found is not None):
                break
            if inside and node != first:
                continue
            for neighbour, run in self.neighbours(node):
                if walked + run < cost.get(neighbour, math.inf):
                    cost[neighbour] = walked + run
                    heapq.heappush(todo, (walked + run, neighbour))
        return reached, found

    def search(
        self, start: Vec3, done: Callable[[float, float, float], bool], toward: GroundPoint
    ) -> list[Node]:
        """A* from `start` to the first sample `done` accepts."""
        first = self.node(*start, reach=2)
        if first is None:
            raise NoPath(f"no floor under ({start[0]:.0f}, {start[2]:.0f})")
        toward_x, toward_z = toward

        def guess(node: Node) -> float:
            x, z = self.cell_centre(node[0], node[1])
            return math.hypot(toward_x - x, toward_z - z)

        came: dict[Node, Node | None] = {first: None}
        cost = {first: 0.0}
        todo = [(guess(first), 0.0, first)]
        while todo and len(came) < SEARCH:
            _, walked, node = heapq.heappop(todo)
            if walked > cost[node]:
                continue
            if done(*self.point(node)):
                out = []
                cursor: Node | None = node
                while cursor is not None:
                    out.append(cursor)
                    cursor = came[cursor]
                return out[::-1]
            for neighbour, run in self.neighbours(node):
                new_cost = walked + run
                if new_cost < cost.get(neighbour, math.inf):
                    cost[neighbour], came[neighbour] = new_cost, node
                    heapq.heappush(todo, (new_cost + guess(neighbour), new_cost, neighbour))
        where = f"({start[0]:.0f}, {start[2]:.0f})"
        raise NoPath(f"no walk on the floor from {where} to ({toward_x:.0f}, {toward_z:.0f})")

    def clear(self, start: Vec3, end: Vec3) -> bool:
        """A straight walk from p to q crosses only samples the search could step between."""
        sample_count = max(
            1, int(math.dist((start[0], start[2]), (end[0], end[2])) // (self.step / 2))
        )
        cell, y = (int(start[0] // self.step), int(start[2] // self.step)), start[1]
        for sample in range(1, sample_count + 1):
            x, z = (
                start[0] + (end[0] - start[0]) * sample / sample_count,
                start[2] + (end[2] - start[2]) * sample / sample_count,
            )
            nxt = (int(x // self.step), int(z // self.step))
            if nxt == cell:
                continue
            heights = self.levels(*nxt)
            if nxt in self.blocked or not heights:
                return False
            landing_height = min(heights, key=lambda height: abs(height - y))
            if landing_height - y > self.rise * self.step * math.dist(cell, nxt):
                return False
            if landing_height - y >= -LEDGE[0] and self.walled(nxt, landing_height):
                return False
            cell, y = nxt, landing_height
        return True

    def legs(self, path: Sequence[Vec3], longest: float = LEG) -> list[Vec3]:
        """`path` cut to the fewest straight legs `clear` allows, none longer than `longest`."""
        if len(path) < 2:
            return list(path)
        out, leg_start = [path[0]], 0
        while leg_start < len(path) - 1:
            leg_end = len(path) - 1
            while leg_end > leg_start + 1 and (
                math.dist(path[leg_start][::2], path[leg_end][::2]) > longest
                or not self.clear(path[leg_start], path[leg_end])
            ):
                leg_end -= 1
            out.append(path[leg_end])
            leg_start = leg_end
        return out

    def steps(self, nodes: Sequence[Node], start: Vec3, end: Vec3 | None) -> list[Step]:
        """A searched path as steps: straight legs from `start`, a climb at each climb edge, a
        drop where it steps down more than a ledge, the last leg to `end` (the last sample's
        floor without one)."""
        runs: list[list[Vec3]] = [[start]]
        out: list[Step] = []
        for from_node, to_node in zip(nodes, nodes[1:], strict=False):
            edge = next(
                (climb for top, climb in self.climbs.get(from_node, []) if top == to_node), None
            )
            if edge is not None:
                runs[-1].append(edge.foot)
                out += self.legs(runs[-1])[1:]
                out.append(edge)
                runs.append([self.point(to_node)])
            elif self.height(from_node) - self.height(to_node) > LEDGE[0]:
                runs[-1].append(self.point(from_node))
                out += self.legs(runs[-1])[1:]
                out.append(Drop(self.point(from_node), self.point(to_node)))
                runs.append([self.point(to_node)])
            else:
                runs[-1].append(self.point(to_node))
        if end is not None:
            runs[-1][-1:] = [end] if len(runs[-1]) > 1 else [runs[-1][0], end]
        return out + self.legs(runs[-1])[1:]

    def block(self, x: float, z: float, heading: float, reach: float = 150.0) -> None:
        """Mark the samples just ahead of a stuck walk, `heading` radians from (x, z), and their
        neighbours: the next plan must go round, not through the cell beside."""
        ahead_x, ahead_z = x + reach * math.sin(heading), z + reach * math.cos(heading)
        ahead_cell_x, ahead_cell_z = int(ahead_x // self.step), int(ahead_z // self.step)
        here = (int(x // self.step), int(z // self.step))
        for offset_x in (-1, 0, 1):
            for offset_z in (-1, 0, 1):
                if (ahead_cell_x + offset_x, ahead_cell_z + offset_z) != here:
                    self.blocked.add((ahead_cell_x + offset_x, ahead_cell_z + offset_z))


def collision(session: Session) -> tuple[Floor, list[Triangle]]:
    """The floor and the walls of the stage on screen, read in one stop of the CPU."""
    with session.client.paused():
        stage = map_manager(session.mem).stage
        floor = Floor.read(session.mem, stage)
        try:
            walls = list(Floor.read(session.mem, stage, chunk=WALL_CHUNK).triangles())
        except NotLoaded:
            walls = []
    return floor, walls


def terrain(
    floor: Floor,
    walls: Sequence[Triangle],
    climbs: Iterable[Point] = (),
    avoid: Iterable[Gate] = (),
) -> NavGrid:
    """A stage's walk planner: its floor and walls, its climbable walls and ledges as climbs,
    and the hand-set climb points, which replace a found climb within OVERRIDE of them."""
    grid = NavGrid(floor, walls, avoid=avoid)
    hand = [point.position for point in climbs if point.heading is not None]
    for climb in (*wall_climbs(floor, walls), *ledges(floor, walls)):
        if all(math.dist(climb.foot, hand_point) > OVERRIDE for hand_point in hand):
            grid.add_edge(climb)
    for point in climbs:
        if point.heading is not None:
            grid.add_climb(point.position, point.heading)
    return grid


def plan_walk(grid: NavGrid, start: Vec3, goal: Point | Gate) -> list[Step]:
    """The steps from `start` to `goal`: a point (to within two samples, then onto it) or into
    an exit's trigger."""
    if isinstance(goal, Gate):
        target = goal.spot(grid.floor, grid.step)
        if target is None:
            raise NoPath(f"no floor inside the exit to st{goal.exit.target:03d}")
        nodes = grid.search(start, goal.holds, (target[0], target[2]))
        return grid.steps(nodes, start, None)
    goal_x, goal_y, goal_z = goal.position

    def done(x: float, y: float, z: float) -> bool:
        return math.hypot(x - goal_x, z - goal_z) <= 2 * grid.step and abs(y - goal_y) < LEVEL

    return grid.steps(grid.search(start, done, (goal_x, goal_z)), start, goal.position)


def climb(
    session: Session, step: Climb, tries: Sequence[tuple[float, float]] = CLIMB_TRIES
) -> bool:
    """Climb from the foot, held as long as the height takes; each try starts from the foot
    (shifted along the wall) at a heading turned as `tries` says. At the game's own rate: a
    fast-forwarded climb missed its grab about half the time."""
    hold = 5.0 + max(step.height, 0.0) / CLIMB_SPEED
    heading_radians = math.radians(step.heading)
    with boot.own_speed(session):
        for turn, shift in tries:
            foot_x = step.foot[0] + shift * math.cos(heading_radians)
            foot_z = step.foot[2] - shift * math.sin(heading_radians)
            if nav.distance(nav.where(session), (foot_x, foot_z)) > CLIMB_AT:
                nav.walk_to(
                    session, foot_x, foot_z, tolerance=CLIMB_AT, timeout=10.0, slow_radius=400.0
                )
            before, after = nav.climb(session, step.heading + turn, hold=hold)
            if after.y - before.y >= CLIMB_LIFT:
                return True
    return False


def _walk_stage(
    session: Session,
    goal: Point | Gate,
    plan: Map,
    climbs: Sequence[Point],
    *,
    tolerance: float,
    timeout: float,
    say: Log,
) -> nav.Walk:
    """Plan and walk to `goal` on the stage on screen, re-planning around where it got stuck.

    For an exit the walk ends as the area starts to change.
    """
    stage = map_manager(session.mem).stage
    start_area = session.game.area_index
    leaves = isinstance(goal, Gate)
    floor, walls = collision(session)
    others = [gate for gate in plan.gates.get(stage, []) if gate != goal]
    grid = terrain(
        floor,
        walls,
        [climb_point for climb_point in climbs if plan._is_on_stage(climb_point, stage)],
        others,
    )

    def left() -> bool:
        return not area.in_area(session) or session.game.area_index != start_area

    until = left if leaves else None
    result = nav.Walk(False, nav.where(session), math.inf, 0.0, "unplanned")
    for attempt in range(REPLANS + 1):
        current_pose = nav.pose(session)
        steps = plan_walk(grid, (current_pose.x, current_pose.y, current_pose.z), goal)
        say(f"  st{stage:03d}:{' re-planned' if attempt else ''} " + _describe(steps))
        for run in _runs(steps):
            if isinstance(run, Climb):
                if not climb(session, run):
                    say(f"  no lift climbing at {_format_point(run.foot)}")
                    grid.drop(run)
                    break
                continue
            result = nav.walk_path(
                session,
                run,
                tolerance=tolerance,
                timeout=timeout,
                until=until,
                patience=10,
                max_detours=2,
            )
            if not result.reached or left():
                break
        else:
            if isinstance(goal, Gate) and not left():
                push_into(session, goal, until=left)
            if left() or not leaves:
                return result
        if left():
            return result
        x, z = result.position
        say(f"  {result.reason} at ({x:.0f}, {z:.0f}), {result.remaining:.0f} short")
        grid.block(x, z, nav.pose(session).yaw)
    return result


def _runs(steps: Sequence[Step]) -> list[list[GroundPoint] | Climb]:
    """Steps grouped as walk_path takes them: runs of points (a drop is walked off, to its
    foot), climbs between."""
    out: list[list[GroundPoint] | Climb] = []
    for step in steps:
        if isinstance(step, Climb):
            out.append(step)
            continue
        position = step.foot if isinstance(step, Drop) else step
        if out and isinstance(out[-1], list):
            out[-1].append((position[0], position[2]))
        else:
            out.append([(position[0], position[2])])
    return out


def _format_point(point: Vec3) -> str:
    return f"({point[0]:.0f},{point[2]:.0f})"


def _describe(steps: Sequence[Step]) -> str:
    def one(step: Step) -> str:
        if isinstance(step, Climb):
            return f"{step.kind} {step.heading:.0f} up {step.height:.0f}"
        if isinstance(step, Drop):
            return f"drop {step.edge[1] - step.foot[1]:.0f}"
        return _format_point(step)

    return " ".join(map(one, steps))


def push_into(
    session: Session, gate: Gate, until: Callable[[], object], seconds: float = 6.0
) -> None:
    """Walk at the trigger's floor spot until `until`: a walk counts as arrived short of it."""
    spot = gate.spot(collision(session)[0])
    if spot is not None:
        nav.walk_to(session, spot[0], spot[2], tolerance=20.0, timeout=seconds, until=until)


def walk(
    session: Session,
    point: Point,
    plan: Map,
    climbs: Sequence[Point] = (),
    *,
    tolerance: float = 80.0,
    timeout: float = 60.0,
    log: Log | None = None,
) -> nav.Walk:
    """Walk to `point`: exit to exit while it is on another stage, then to the point.

    The stages come from `Map.route` (each stage's file: floor, walls, climbable walls),
    re-planned at every landing; `climbs` are the hand-set ledges the planner may take too
    (points of kind "climb"). An exit the live walk cannot reach is dropped and another way
    tried. A climb point as the goal is climbed on arrival.
    """
    say = log or (lambda _: None)
    goal = plan.local(point.stage)
    banned: set[Gate] = set()
    while (here := map_manager(session.mem).stage) != goal:
        if plan.game is None:
            gate = plan.path(here, goal, banned)[0]
        else:
            current_pose = nav.pose(session)
            route = plan.route(
                here, (current_pose.x, current_pose.y, current_pose.z), point, climbs, banned
            )
            say(
                "route: "
                + " ".join(
                    f"st{route_gate.stage:03d}>st{route_gate.exit.target:03d}"
                    for route_gate in route
                )
            )
            gate = route[0]
        start = session.game.area_index
        say(f"st{here:03d} -> st{gate.exit.target:03d}")
        try:
            left = _walk_stage(
                session, gate, plan, climbs, tolerance=tolerance, timeout=timeout, say=say
            )
        except NoPath as error:
            say(f"  {error}: another way")
            banned.add(gate)
            continue
        if area.in_area(session) and session.game.area_index == start:
            say(f"  walked to the exit and stayed ({left.reason}): another way")
            banned.add(gate)
            continue
        area.wait_for_transition(session, start)
        session.wait(lambda: session.game.player.loaded, 10.0, "the hunter after the load")
    result = _walk_stage(
        session, point, plan, climbs, tolerance=tolerance, timeout=timeout, say=say
    )
    if result.reached and point.kind == "climb" and point.heading is not None:
        current_pose = nav.pose(session)
        lifted = climb(session, Climb(point.position, point.heading, point.position))
        say(
            f"  climbed {point.heading:.0f} deg from y {current_pose.y:.0f}: "
            f"{'up' if lifted else 'no lift'}"
        )
    return result
