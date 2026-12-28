# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The donor's half: its own monster in MHP3rd."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from ppsspp_debug.snapshot import Commands, Snapshot

from .. import p3hits
from ..volumes import ALONG, AROUND, Bound, Floats
from .side import RETURN, Job, Rows, Side, floats
from .track import Track

__all__ = ["Original"]

MONSTERS = 0x09DA9600  # noaddr: MHP3rd, pointer to the block with the monsters' entities
MONSTERS_ENTITIES = 0x250
MONSTERS_COUNT = 4
WORLD = 0x09DAB1C0  # noaddr: MHP3rd, pointer to the collision world
WORLD_HEAD = 0x502C
HUNTER = 0x09BB7A8C  # noaddr: MHP3rd, pointer to the hunter's entity
TARGET_COPY = 0x09B48640  # noaddr: MHP3rd, the target's place again, its chest
CHEST = 190.0

SPECIES = 0x62
POSITIONS = (0x40, 0x80, 0x90)
YAW = 0x74
SIZE = 0xA0
PAIR = 0x18C
TARGET = 0x4C0
CURSOR = 0xE04
JOINTS = 0xE58

ACT_SET = 0x09C97A90  # noaddr: MHP3rd, (entity, main, sub, mode)
WALL_STEP = 0x09C8429C  # noaddr: MHP3rd, keeps an entity out of the walls
FLOOR_QUERY = 0x09C98AC8  # noaddr: MHP3rd, without it a monster keeps its floor
MOVE = 0x0889F99C  # noaddr: MHP3rd, a frame of the monster's handler
POSE = 0x0889FA48  # noaddr: MHP3rd, then its travel and pose
ATTACKS = 0x09D2FA28  # noaddr: MHP3rd, (world, pass) runs that pass's attacks
SWEEP = 0x09D2FBEC  # noaddr: MHP3rd, (world) deletes the ended ones
NODES = 16
NODE_NEXT = 0x04
NODE = np.dtype(
    {
        "names": ["owner", "state", "volumes", "places"],
        "formats": ["<u4", "u1", "<u4", ("<f4", (2, 4))],
        "offsets": [0x14, 0x18, 0x58, 0x60],
        "itemsize": 0x80,
    }
)
MARKERS = {1000: AROUND, 1001: ALONG}
"""The bones that are none."""
STEP = 2.0
"""Clip frames a clip plays an AI frame unless a handler says otherwise."""
CUT = 4.0
"""A cursor that moves on by as much or more has changed clips."""


def _steps(clip: NDArray[np.int64], cursor: Floats) -> Floats:
    """How far on from its cursor each frame poses: a step the cursor takes only after. One that
    halts or ends a clip takes the step of the clip's next frame that moves on, else its last."""
    moved = np.append(np.diff(cursor), 0.0)
    steps = np.where((moved > 0) & (moved < CUT), moved, np.nan)
    for order in (range(len(clip) - 2, -1, -1), range(1, len(clip))):
        for frame in order:
            other = frame + (1 if order.step < 0 else -1)
            if np.isnan(steps[frame]) and clip[other] == clip[frame]:
                steps[frame] = steps[other]
    return np.nan_to_num(steps, nan=STEP)


class Original(Side):
    """The donor `species` in an MHP3rd snapshot; `bones` are compared, the root first."""

    positions = POSITIONS
    matrix = (JOINTS, 0x280, 0xD0)
    node = (NODE_NEXT, 0x14)

    def __init__(self, snapshot: Snapshot, species: int, bones: Sequence[int], rig: int) -> None:
        self.species, self.compared = species, bones
        self.row = np.dtype(
            [
                ("pair", "u1", 2),
                ("clip", "<u2"),
                ("cursor", "<f4"),
                ("joints", "<f4", (rig, 4, 4)),
                ("nodes", NODE, NODES),
            ]
        )
        super().__init__(snapshot, rig)
        self.hunter = self.memory.u32(HUNTER)
        self.size = self.memory.f32(self.entity + SIZE)

    def _find(self) -> tuple[int, int]:
        first = self.memory.u32(MONSTERS) + MONSTERS_ENTITIES
        entities = [self.memory.u32(first + 4 * index) for index in range(MONSTERS_COUNT)]
        found = [one for one in entities if one and self.memory.u8(one + SPECIES) == self.species]
        if not found:
            raise ValueError(f"{self.snapshot.folder}: no MHP3rd monster {self.species}")
        self.world = self.memory.u32(WORLD)
        return found[0], self.world + WORLD_HEAD

    def _ready(self, commands: Commands) -> Commands:
        return commands.write(WALL_STEP, RETURN).write(FLOOR_QUERY, RETURN)

    def _start(self, commands: Commands, job: Job) -> None:
        target = self._target(job.situation)
        self._put(commands, self.entity, self.place)
        self._put(commands, self.hunter, target)
        commands.write(self.entity + YAW, bytes(2)).write(self.entity + TARGET, floats(*target))
        commands.write(TARGET_COPY, floats(target[0], target[1] + CHEST, target[2]))
        commands.call(ACT_SET, self.entity, *job.pair, 0)

    def _step(self, commands: Commands) -> None:
        commands.call(MOVE, self.entity).call(ATTACKS, self.world, 1)
        commands.call(POSE, self.entity).call(ATTACKS, self.world, 0)
        commands.read(self.entity + PAIR, 4).read(self.entity + CURSOR, 4)
        self._joints(commands)
        commands.chain(self.head, NODE_NEXT, NODES, NODE.itemsize)
        commands.call(SWEEP, self.world)

    def _track(self, rows: Rows, job: Job) -> Track:
        clip, cursor = rows["clip"].astype(int), rows["cursor"].astype(float)
        pairs = [(int(main), int(sub)) for main, sub in rows["pair"]]
        left = (frame for frame, pair in enumerate(pairs) if frame and pair not in job.follows)
        return Track(
            clip=clip,
            phase=cursor + _steps(clip, cursor),
            joints=self._moved(rows, self.compared),
            hits=self._hits(rows, self.size),
            end=next(left, len(rows)),
        )

    def _volumes(self, address: int) -> tuple[Bound, ...]:
        return tuple(
            Bound(
                MARKERS.get(one.bone, one.bone),
                one.offset,
                one.bone2 if one.shape == "capsule2" else one.bone,
                one.offset if one.shape == "sphere" else one.far,
                one.radius,
            )
            for one in p3hits.volume_set(self.memory, address)
        )
