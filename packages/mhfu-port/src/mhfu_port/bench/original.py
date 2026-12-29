# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The donor's half: its own monster in MHP3rd."""

from __future__ import annotations

import struct
from collections.abc import Sequence

import numpy as np
from ppsspp_debug.snapshot import Commands, Snapshot

from .. import p3hits
from ..p3moveset import RESTS, SPECIES, Stance
from ..p3species import GLOBAL_540
from ..volumes import ALONG, AROUND, Bound
from .side import NODES, RETURN, Job, Rows, Side, flat, floats
from .track import Track

__all__ = ["Original"]

MONSTERS_ENTITIES = 0x250
"""Where the block at `p3hits.GLOBALS` keeps the monsters' entities."""
MONSTERS_COUNT = 4
WORLD = 0x09DAB1C0  # noaddr: MHP3rd, pointer to the collision world
WORLD_HEAD = 0x502C
HUNTER = 0x09BB7A8C  # noaddr: MHP3rd, pointer to the hunter's entity
TARGET_COPY = 0x09B48640  # noaddr: MHP3rd, the target's place again, its chest
CHEST = 190.0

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
BRAIN = 0x09C6FA10  # noaddr: MHP3rd, a frame of the script that picks the next pair
MOVE = 0x0889F99C  # noaddr: MHP3rd, a frame of the monster's handler
POSE = 0x0889FA48  # noaddr: MHP3rd, then its travel and pose
ATTACKS = 0x09D2FA28  # noaddr: MHP3rd, (world, pass) runs that pass's attacks
SWEEP = 0x09D2FBEC  # noaddr: MHP3rd, (world) deletes the ended ones
STAGE_HIT = 0x09C18630  # noaddr: MHP3rd, (stage, from, to, out, ...) what of it is between them
ON_FLOOR = (
    0x448A_0000,  # mtc1 t2, f0
    0xC4C1_0004,  # lwc1 f1, 4(a2)
    0x4600_083E,  # c.le.s f1, f0
    0x8CC8_0000,  # lw t0, 0(a2)
    0x4500_0008,  # bc1f to the end
    0x0000_1021,  # move v0, zero
    0x8CC9_0008,  # lw t1, 8(a2)
    0xACE8_0000,  # sw t0, 0(a3)
    0xACEA_0004,  # sw t2, 4(a3)
    0xACE9_0008,  # sw t1, 8(a3)
    0x8FAB_0000,  # lw t3, 0(sp)
    0x2402_0001,  # li v0, 1
    0xA160_0000,  # sb zero, 0(t3): the floor, no wall
)
"""`STAGE_HIT` for a floor at $t2 and nothing else."""
NODE_NEXT = 0x04
NODE = np.dtype(
    {
        "names": ["next", "owner", "state", "volumes", "places"],
        "formats": ["<u4", "<u4", "u1", "<u4", ("<f4", (2, 4))],
        "offsets": [NODE_NEXT, 0x14, 0x18, 0x58, 0x60],
        "itemsize": 0x80,
    }
)
MARKERS = {1000: AROUND, 1001: ALONG}
"""The bones that are none."""


class Original(Side):
    """The donor `species` in an MHP3rd snapshot; `bones` are compared, the root first. `stance` is
    what its script's question goes by, None for one that asks none."""

    positions = POSITIONS
    matrix = (JOINTS, 0x280, 0xD0)
    node = (NODE_NEXT, 0x14)

    def __init__(
        self,
        snapshot: Snapshot,
        species: int,
        bones: Sequence[int],
        rig: int,
        stance: Stance | None = None,
    ) -> None:
        self.species, self.compared, self.stance = species, bones, stance
        self.row = np.dtype(
            [
                ("pair", "u1", 2),
                ("clip", "<u2"),
                ("cursor", "<f4"),
                ("joints", "<f4", (rig, 4, 4)),
                ("first", "<u4"),
                ("nodes", NODE, NODES),
            ]
        )
        super().__init__(snapshot, rig)
        self.hunter = self.memory.u32(HUNTER)
        self.size = self.memory.f32(self.entity + SIZE)

    def _find(self) -> tuple[int, int]:
        first = self.memory.u32(p3hits.GLOBALS) + MONSTERS_ENTITIES
        entities = [self.memory.u32(first + 4 * index) for index in range(MONSTERS_COUNT)]
        found = [one for one in entities if one and self.memory.u8(one + SPECIES) == self.species]
        if not found:
            raise ValueError(f"{self.snapshot.folder}: no MHP3rd monster {self.species}")
        self.world = self.memory.u32(WORLD)
        return found[0], self.world + WORLD_HEAD

    def _ready(self, commands: Commands) -> Commands:
        for function in (WALL_STEP, FLOOR_QUERY, BRAIN):
            commands.write(function, RETURN)
        commands.write(STAGE_HIT, flat(self.place[1], *ON_FLOOR))
        word = self.memory.u32(p3hits.GLOBALS) + p3hits.GLOBAL_WORD
        return commands.write(word, struct.pack("<H", GLOBAL_540))

    def _start(self, commands: Commands, job: Job) -> None:
        target = self._target(job.situation)
        self._put(commands, self.entity, self.place)
        self._put(commands, self.hunter, target)
        commands.write(self.entity + YAW, bytes(2)).write(self.entity + TARGET, floats(*target))
        commands.write(TARGET_COPY, floats(target[0], target[1] + CHEST, target[2]))
        if self.stance is not None:
            (offset, width), values = self.stance
            value = list(values.values())[job.situation.stance]
            commands.write(self.entity + offset, value.to_bytes(width, "little"))
        commands.call(ACT_SET, self.entity, *job.pair, 0)

    def _step(self, commands: Commands) -> None:
        commands.call(MOVE, self.entity).call(ATTACKS, self.world, 1)
        commands.call(POSE, self.entity).call(ATTACKS, self.world, 0)
        commands.read(self.entity + PAIR, 4).read(self.entity + CURSOR, 4)
        self._joints(commands)
        self._nodes(commands)
        commands.call(SWEEP, self.world)

    def _track(self, rows: Rows, job: Job) -> Track:
        pairs = [(int(main), int(sub)) for main, sub in rows["pair"]]
        left = (frame for frame, pair in enumerate(pairs) if frame and pair in RESTS)
        end = next(left, len(rows))
        hits, launches = self._attacks(rows, self.size, end)
        return Track(
            clip=rows["clip"].astype(int),
            phase=rows["cursor"].astype(float),
            joints=self._moved(rows, self.compared),
            hits=hits,
            end=end,
            launches=launches,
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
