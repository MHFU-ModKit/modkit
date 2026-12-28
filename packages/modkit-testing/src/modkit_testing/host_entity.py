# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A host-built monster-ai engine as a Python object: the fake game's memory, its entity, the
clips that advance, and the host calls log. Tests subclass `HostEntity` for their own frame."""

import ctypes
import struct

from mhfu import addresses

BASE = 0x09000000  # the host engines' memory; noaddr
ENT = BASE + 0x1000
HUNTER_SIZE = 0x300
CLIP_BLOCKS = 3
CALL_FIELDS = 5
CALL_CAPACITY = 64

Call = tuple[str, int, int, int, int]


def bind_host(lib: ctypes.CDLL) -> None:
    """The restypes and argtypes every host engine's shared calls need."""
    lib.host_mem.restype = ctypes.c_void_p
    lib.host_hunter.restype = ctypes.c_void_p
    lib.host_break_row.argtypes = [
        ctypes.c_int,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint8,
        ctypes.c_uint16,
    ]


def clip_steps(frames: float, speed: float) -> int:
    """The AI frames from the one that starts a clip of `frames` to the one that finds it over."""
    return int(frames // speed) + 1


class HostEntity:
    """The entity at ENT in the host's memory, and the hunter."""

    def __init__(self, lib: ctypes.CDLL, size: int = 0x4000) -> None:
        self.lib = lib
        self.mem = (ctypes.c_uint8 * size).from_address(lib.host_mem())
        self.hunter = (ctypes.c_uint8 * HUNTER_SIZE).from_address(lib.host_hunter())

    def poke(self, off: int, fmt: str, *values: float) -> None:
        struct.pack_into("<" + fmt, self.mem, ENT - BASE + off, *values)

    def peek(self, off: int, fmt: str) -> tuple[float, ...]:
        return struct.unpack_from("<" + fmt, self.mem, ENT - BASE + off)

    @property
    def pair(self) -> tuple[int, int]:
        main, sub = self.peek(addresses.ENTITY.MAIN_STATE, "BB")
        return int(main), int(sub)

    @pair.setter
    def pair(self, pair: tuple[int, int]) -> None:
        self.poke(addresses.ENTITY.MAIN_STATE, "BB", *pair)

    def hunter_at(self, x: float, z: float) -> None:
        struct.pack_into("<fff", self.hunter, addresses.ENTITY.POSITION, x, 0.0, z)

    def advance_clips(self, speed: float) -> None:
        """Each playing clip advances at `speed`, held while its blend counts down, and stops
        at its end."""
        assert addresses.CLIP_BLOCK.size
        for index in range(CLIP_BLOCKS):
            block = int(addresses.ENTITY.CLIP_BLOCKS) + index * addresses.CLIP_BLOCK.size
            self.poke(
                block + addresses.CLIP_BLOCK.SPEED, "f", speed
            )  # MONSTER_STEP writes it every frame
            (phase,) = self.peek(block + addresses.CLIP_BLOCK.PHASE, "f")
            (end,) = self.peek(block + addresses.CLIP_BLOCK.END, "f")
            if int(self.peek(block + addresses.CLIP_BLOCK.FLAGS, "H")[0]) & 1:
                (left,) = self.peek(block + addresses.CLIP_BLOCK.BLEND, "i")
                if left:
                    self.poke(block + addresses.CLIP_BLOCK.BLEND, "i", left - 1)
                    if left > 1:
                        continue
                self.poke(block + addresses.CLIP_BLOCK.PHASE, "f", min(phase + speed, end))
                if phase + speed > end:
                    self.poke(block + addresses.CLIP_BLOCK.FLAGS, "H", 0)

    def calls(self) -> list[Call]:
        """The engine calls since the last read, as (letter, 4 arguments)."""
        out = (ctypes.c_uint32 * (CALL_CAPACITY * CALL_FIELDS))()
        count = self.lib.host_calls(out)
        calls = []
        for index in range(count):
            letter, *args = out[CALL_FIELDS * index : CALL_FIELDS * (index + 1)]
            calls.append((chr(letter), args[0], args[1], args[2], args[3]))
        return calls

    def entered(self) -> list[tuple[int, int]]:
        """The (main, sub) pairs the engine entered."""
        return [(call[2], call[3]) for call in self.calls() if call[0] == "E"]

    def flinch_part(self, part: int, count: int) -> None:
        """A flinch of `part` that took its flinch count to `count`."""
        self.poke(
            addresses.ENTITY.FLINCH_PARTS
            + part * addresses.FLINCH_PART.size
            + addresses.FLINCH_PART.COUNT,
            "B",
            count,
        )
        self.poke(addresses.ENTITY.FLINCH_MASK, "B", 1 << part)

    def frames_calls(self, frames: int) -> list[list[Call]]:
        """The calls of each of `frames` AI frames."""
        out = []
        for _ in range(frames):
            self.frame()
            out.append(self.calls())
        return out

    def frame(self) -> object:
        raise NotImplementedError
