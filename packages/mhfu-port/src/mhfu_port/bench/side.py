# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""One game's half of the bench: a monster in a snapshot, put in a situation and made to move.

A replay works on the snapshot's own idle monster and target with the walls gone and a flat floor,
so nothing but the move is between a start and where it ends.
"""

from __future__ import annotations

import math
import struct
from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cache

import numpy as np
from mhfu import addresses
from mhfu.memory import Image
from numpy.typing import NDArray
from ppsspp_debug.snapshot import Commands, Snapshot, replay

from ..manifest import Pair
from ..volumes import Bound, Floats, Point, place
from .rules import Situation
from .track import Launch, Track

__all__ = ["BUSY", "NODES", "RETURN", "Job", "Rows", "Side", "flat", "floats"]

RETURN = struct.pack("<2I", 0x03E0_0008, 0)
"""`jr ra; nop`: written over a function, it does nothing."""
BUSY = "the monster is attacking in the snapshot: take one while it stands"
MATRIX = 0x40
ENDED, ACTIVE = 0, 2
"""An attack's state once it is over and while it can hit; between them it waits."""
MAX_LIST = 64
NODES = 16
"""The attacks a frame is read for."""
STILL = 0.01
"""Units a place moves at most by rounding."""

Rows = NDArray[np.void]
"""What a replay read, a record an AI frame."""


@dataclass(frozen=True)
class Job:
    """One donor pair from one situation, and what the port plays for it."""

    pair: Pair
    situation: Situation
    enter: Pair
    """The own move or combo the port enters."""
    slots: frozenset[int]
    """The own moves it plays by then."""


def floats(*values: float) -> bytes:
    """`values` as the games store them."""
    return struct.pack(f"<{len(values)}f", *values)


def flat(height: float, *then: int) -> bytes:
    """A function that does `then` with `height` in $t2, to answer for a flat floor."""
    [word] = struct.unpack("<I", floats(height))
    load = (0x3C0A_0000 | word >> 16, 0x354A_0000 | word & 0xFFFF)  # lui, ori t2
    return struct.pack(f"<{len(then) + 2}I", *load, *then) + RETURN


def _flies(places: Floats) -> bool:
    """`places` are an attack's own and its other by the frame. What flies moves, and its other is
    where it was or where it is; one on the monster stands or has another point of the body."""
    before, now, other = places[:-1, 0], places[1:, 0], places[1:, 1]
    moved = _apart(before, now)
    itself = ~(_apart(other, before) & _apart(other, now))
    return bool(moved.any() and itself[moved].all())


def _over(nodes: Sequence[np.void], now: np.void) -> bool:
    """`now` is no longer the attack of `nodes`, which has hit, has ended and stands elsewhere."""
    if not nodes or nodes[-1]["state"] != ENDED:
        return False
    hit = any(node["state"] == ACTIVE for node in nodes)
    return hit and bool(_apart(nodes[-1]["places"][0, :3], now["places"][0, :3]))


def _apart(left: Floats, right: Floats) -> NDArray[np.bool_]:
    return np.asarray(np.linalg.norm(left - right, axis=-1) > STILL)


class Side(ABC):
    """A monster in `snapshot`; `row` is what `_step` reads each frame, `_nodes` its last."""

    row: np.dtype[np.void]
    positions: tuple[int, ...]
    """Where an entity keeps its place."""
    matrix: tuple[int, int, int]
    """The entity's joint array pointer, a joint's size, its world matrix."""
    node: tuple[int, int]
    """In the attack list: a node's link to the next, its owner."""

    def __init__(self, snapshot: Snapshot, bones: int) -> None:
        self.snapshot = snapshot
        self.memory = Image.from_file(snapshot.ram, addresses.RAM.start)
        self.bones = bones
        self.entity, self.head = self._find()
        self.place = self.memory.vec3(self.entity + self.positions[1])
        self.volumes = cache(self._volumes)
        if self.entity in self._owners():
            raise ValueError(f"{snapshot.folder}: {BUSY}")

    def _owners(self) -> Iterator[int]:
        link, owner = self.node
        at = self.memory.u32(self.head)
        for _ in range(MAX_LIST):
            if not at:
                return
            yield self.memory.u32(at + owner)
            at = self.memory.u32(at + link)

    def tracks(self, jobs: Sequence[Job], frames: int) -> list[Track]:
        """What the monster does in each of `jobs`."""
        commands = self._ready(Commands()).keep()
        for job in jobs:
            self._start(commands.restore(), job)
            self._step(commands)
            # the first frame still carries it by the clip the snapshot caught it in
            self._put(commands, self.entity, self.place)
            for _ in range(frames - 1):
                self._step(commands)
        output = replay(self.snapshot, commands).output
        rows = np.frombuffer(output, self.row).reshape(len(jobs), frames)
        return [self._track(played, job) for played, job in zip(rows, jobs, strict=True)]

    def _target(self, situation: Situation) -> Point:
        turn = math.radians(situation.bearing)
        x, y, z = self.place
        return (
            x + situation.distance * math.sin(turn),
            y,
            z + situation.distance * math.cos(turn),
        )

    def _put(self, commands: Commands, entity: int, at: Point) -> None:
        for offset in self.positions:
            commands.write(entity + offset, floats(*at))

    def _joints(self, commands: Commands) -> None:
        array, stride, matrix = self.matrix
        commands.gather(self.entity + array, matrix, MATRIX, self.bones, stride)

    def _moved(self, rows: Rows, bones: Sequence[int]) -> Floats:
        """Where `bones` are, from where the monster stood."""
        return np.asarray(rows["joints"][:, bones, 3, :3] - np.array(self.place), float)

    def _nodes(self, commands: Commands) -> None:
        """Read the row's `first`, the address of the newest attack, and `nodes`."""
        commands.read(self.head, 4)
        commands.chain(self.head, self.node[0], NODES, self.row["nodes"].base.itemsize)

    def _attacks(
        self, rows: Rows, size: float, end: int
    ) -> tuple[tuple[Floats, ...], tuple[Launch, ...]]:
        """The volumes of the active attacks the monster begins before the frame `end`, from where
        it stood: per frame those on it, and by itself each that flies."""
        hits = [np.empty((0, 7)) for _ in rows]
        launches = []
        for life in self._lives(rows):
            if life[0][0] >= end:  # the next move's, on bones a port may not have
                continue
            nodes = np.array([rows["nodes"][frame, spot] for frame, spot in life])
            volumes = {
                frame: self._hit(rows[frame], node, size)
                for (frame, _), node in zip(life, nodes, strict=True)
                if node["state"] == ACTIVE
            }
            if volumes and _flies(nodes[nodes["state"] == ACTIVE]["places"][..., :3]):
                path = nodes[nodes["state"] != ENDED]["places"][:, 0, :3] - np.array(self.place)
                start, waits = life[0][0], min(volumes) - life[0][0]
                sent = Launch(start, np.asarray(path, float), tuple(volumes.values()), waits=waits)
                launches.append(sent)
                continue
            for frame, found in volumes.items():
                hits[frame] = np.concatenate([hits[frame], found])
        return tuple(hits), tuple(sorted(launches, key=lambda one: one.start))

    def _lives(self, rows: Rows) -> list[list[tuple[int, int]]]:
        """Each of the monster's attacks as the frames it is there and its place in their lists:
        one is the same as long as its address is taken, and not by the next."""
        nodes = rows["nodes"]
        if nodes[:, -1]["owner"].any():
            raise ValueError("more attacks at once than the bench reads")
        held = np.column_stack([rows["first"], nodes["next"][:, :-1]])
        running: dict[int, list[tuple[int, int]]] = {}
        lives = []
        for frame, mine in enumerate(nodes["owner"] == self.entity):
            there = {int(held[frame, spot]): int(spot) for spot in np.flatnonzero(mine)}
            lives += [running.pop(gone) for gone in running.keys() - there.keys()]
            for address, spot in there.items():
                life = running.setdefault(address, [])
                if _over([nodes[at] for at in life], nodes[frame, spot]):
                    lives.append(life)
                    running[address] = life = []
                life.append((frame, spot))
        return sorted([*lives, *running.values()])

    def _hit(self, row: np.void, node: np.void, size: float) -> Floats:
        bounds = self.volumes(int(node["volumes"]))
        found = place(bounds, row["joints"], size, node["places"][:, :3])
        return np.asarray(found - np.array([*self.place, *self.place, 0.0]), float)

    @abstractmethod
    def _find(self) -> tuple[int, int]:
        """The monster's entity and where the list of running attacks starts."""

    @abstractmethod
    def _ready(self, commands: Commands) -> Commands:
        """What holds for every job: the world made plain."""

    @abstractmethod
    def _start(self, commands: Commands, job: Job) -> None:
        """Put monster and target in place and enter the move."""

    @abstractmethod
    def _step(self, commands: Commands) -> None:
        """One AI frame in the game's order, then a `row`."""

    @abstractmethod
    def _track(self, rows: Rows, job: Job) -> Track: ...

    @abstractmethod
    def _volumes(self, address: int) -> tuple[Bound, ...]:
        """The volume set at `address`."""
