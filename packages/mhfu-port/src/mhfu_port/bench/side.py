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
from .track import Track

__all__ = ["BUSY", "RETURN", "Job", "Rows", "Side", "floats"]

RETURN = struct.pack("<2I", 0x03E0_0008, 0)
"""`jr ra; nop`: written over a function, it does nothing."""
BUSY = "the monster is attacking in the snapshot: take one while it stands"
MATRIX = 0x40
ACTIVE = 2
"""An attack's state while it can hit; before that it waits, after it has ended."""
MAX_LIST = 64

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


class Side(ABC):
    """A monster in `snapshot`; `row` is what `_step` reads each frame."""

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

    def _hits(self, rows: Rows, size: float) -> tuple[Floats, ...]:
        """Per frame the volumes of the monster's active attacks, from where it stood."""
        if rows["nodes"][:, -1]["owner"].any():
            raise ValueError("more attacks at once than the bench reads")
        out = []
        origin = np.array([*self.place, *self.place, 0.0])
        nodes = rows["nodes"]
        active = (nodes["owner"] == self.entity) & (nodes["state"] == ACTIVE)
        for row, running in zip(rows, active, strict=True):
            placed = [
                place(
                    self.volumes(int(node["volumes"])), row["joints"], size, node["places"][:, :3]
                )
                for node in row["nodes"][running]
            ]
            out.append(np.concatenate([np.empty((0, len(origin))), *placed]) - origin)
        return tuple(out)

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
