# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The port's half: MHFU with the framework and the port's moves, in the port's quest."""

from __future__ import annotations

import struct
from collections.abc import Sequence

import numpy as np
from mhfu import addresses, blocks, hitzone
from mhfu.entries import input_action
from mhfu.structs import Game, port_monsters
from ppsspp_debug.snapshot import Commands, Snapshot

from ..layout import Layout
from ..volumes import ALONG, AROUND, Bound, Floats
from .side import NODES, RETURN, Job, Rows, Side, flat, floats
from .track import Track

__all__ = ["Port"]

ENTITY = addresses.ENTITY
NODE_FIELDS = addresses.ATTACK_NODE
MOVE_STATE = addresses.MOVE_STATE
NODE_NEXT = 0x04
NODE = np.dtype(
    {
        "names": ["next", "owner", "state", "volumes", "places"],
        "formats": ["<u4", "<u4", "u1", "<u4", ("<f4", (2, 4))],
        "offsets": [
            NODE_NEXT,
            NODE_FIELDS.OWNER,
            NODE_FIELDS.STATE,
            NODE_FIELDS.VOLUME_SET,
            NODE_FIELDS.POSITION,
        ],
        "itemsize": NODE_FIELDS.POSITION + 0x20,
    }
)
JOINER, SPAN, OWN = hitzone.MARKER_BONES
MARKERS = {OWN: AROUND, SPAN: ALONG}
PLAYING = 2
"""MOVE_STATE.STATE while the move player plays a move and its chain."""
FOUND = 0x2402_0001
"""li v0, 1"""
ON_FLOOR = {
    addresses.GROUND_QUERY: (0xAD0A_0000, 0xAD2A_0000, FOUND),  # sw t2, 0(t0); sw t2, 0(t1)
    addresses.FLOOR_HEIGHT: (0x448A_0000,),  # mtc1 t2, f0
    addresses.FLOOR_BELOW: (0xACAA_0000, FOUND),  # sw t2, 0(a1)
}
"""What asks for the floor, and how it answers one at $t2."""
STALE = "inject it, start the game anew and take a new snapshot"


def _drawn(rows: Rows) -> Floats:
    """The clip frame each AI frame poses: where a move starts its clip, else the cursor the AI
    frame before left, as the engine poses first and then steps it."""
    before = np.roll(rows["phase"].astype(float), 1)
    return np.where(rows["frames"] == 0, rows["start"], before)


class Port(Side):
    """The port on `host_species` in an MHFU snapshot, as large as the donor. `joints` are the
    compared bones' images, the root's first; `placed` says which donor clip an entry holds."""

    positions = (ENTITY.TRANSLATION, ENTITY.POSITION, 0x210)
    matrix = (ENTITY.JOINTS, addresses.JOINT.step, addresses.JOINT.WORLD)
    node = (NODE_NEXT, NODE_FIELDS.OWNER)

    def __init__(
        self,
        snapshot: Snapshot,
        host_species: int,
        joints: Sequence[int],
        rig: int,
        placed: Layout,
        size: float,
    ) -> None:
        self.host_species, self.compared = host_species, joints
        self.placed, self.size = placed, size
        self.row = np.dtype(
            [
                ("input", "<u2"),
                ("phase", "<f4"),
                ("slot", "<u4"),
                ("state", "u1"),
                ("frames", "<u4"),
                ("start", "<u2"),
                ("joints", "<f4", (rig, 4, 4)),
                ("first", "<u4"),
                ("nodes", NODE, NODES),
            ]
        )
        super().__init__(snapshot, rig)

    def _find(self) -> tuple[int, int]:
        monsters = Game(self.memory).monsters().values()
        found = [one.base for one in port_monsters(monsters, self.host_species)]
        registry, player = blocks.own_registry(self.memory), blocks.move_player(self.memory)
        if not found:
            raise ValueError(f"{self.snapshot.folder}: no MHFU monster {self.host_species}")
        if registry is None or player is None:
            raise ValueError(f"{self.snapshot.folder}: the framework is not loaded")
        self.world = self.memory.u32(addresses.COLLISION_WORLD_PTR)
        self.tag = registry.base + addresses.EM_MOVES.TAG_SLOT
        self.player = player.base
        return found[0], self.world + addresses.COLLISION_WORLD.LIST_HEAD

    def check(self, stamp: int, animation: bytes) -> None:
        """ValueError unless the game ran the build whose moves module is `stamp`
        (`moves.build_of`), which the port's Lua object holds, and whose clips are `animation`."""
        pack = self.memory.u32(self.entity + ENTITY.ACTION_TABLE)
        held = struct.pack("<I", stamp) in self.snapshot.ram.read_bytes()
        if not held or self.memory.read(pack, len(animation)) != animation:
            raise ValueError(f"{self.snapshot.folder}: holds another build of the port: {STALE}")

    def _ready(self, commands: Commands) -> Commands:
        for function, code in ON_FLOOR.items():
            commands.write(function, flat(self.place[1], *code))
        return commands.write(addresses.WALL_COLLIDE, RETURN)

    def _start(self, commands: Commands, job: Job) -> None:
        target = self._target(job.situation)
        self._put(commands, self.entity, self.place)
        for one in (addresses.PLAYER_ENTITY, addresses.COMPANION_ENTITY):
            self._put(commands, one, target)
        commands.write(self.entity + ENTITY.YAW, bytes(2))
        commands.write(self.entity + ENTITY.PURSUIT, floats(*target))
        commands.write(self.entity + ENTITY.RENDER_SCALE, floats(*[self.size] * 3))
        for one in (ENTITY.SIZE_RADIUS, ENTITY.SIZE_SCALE):
            commands.write(self.entity + one, floats(self.size))
        commands.call(addresses.ENTER_ACTION, self.entity, *job.enter, 1)

    def _step(self, commands: Commands) -> None:
        commands.call(addresses.ATTACK_TIMERS, self.world)
        commands.call(addresses.OBJ_TICK, self.entity)
        commands.call(addresses.ATTACK_UPDATE, self.world)
        commands.read(self.entity + ENTITY.ANIM_INPUT, 2)
        commands.read(self.entity + ENTITY.CLIP_BLOCKS + addresses.CLIP_BLOCK.PHASE, 4)
        commands.read(self.tag, 4).read(self.player + MOVE_STATE.STATE, 1)
        commands.read(self.player + MOVE_STATE.FRAMES, 4)
        commands.read(self.player + MOVE_STATE.MOVE + addresses.MOVE.START, 2)
        self._joints(commands)
        self._nodes(commands)

    def _track(self, rows: Rows, job: Job) -> Track:
        playing = np.isin(rows["slot"], list(job.slots)) & (rows["state"] == PLAYING)
        if not playing.any():
            raise ValueError(f"the port does not play {job.pair}")
        start = int(np.argmax(playing))
        stops = np.flatnonzero(~playing[start:])
        rows = rows[start:]
        entries = [input_action(int(value), 0) for value in rows["input"]]
        cuts = [self.placed.cuts.get(entry, (0, 0))[0] for entry in entries]
        ends = [self.placed.frames.get(entry, np.inf) for entry in entries]
        end = int(stops[0]) if len(stops) else len(rows)
        hits, launches = self._attacks(rows, self.size, end)
        return Track(
            clip=np.array([self.placed.entries.get(entry, -1) for entry in entries]),
            phase=np.minimum(_drawn(rows), ends) + cuts,
            joints=self._moved(rows, self.compared),
            hits=hits,
            end=end,
            launches=launches,
        )

    def _volumes(self, address: int) -> tuple[Bound, ...]:
        found = hitzone.walk_set(self.memory, address)
        return tuple(
            Bound(
                MARKERS.get(volume.bone, volume.bone),
                volume.offset,
                volume.bone,
                volume.far if volume.capsule else volume.offset,
                volume.radius,
            )
            for volume in (found.volumes if found else ())
            if volume.bone != JOINER
        )
