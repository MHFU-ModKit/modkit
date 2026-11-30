# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MHP3rd's animation pack: MHFU's nesting with compact headers and no tags. Clip
`u32 tracks, u32 size, u32 loop, f32 loop_start`; track `u16 channels, u16 size`; channel
`u16 bit, u16 keyframes, u32 size`. Sizes include the header.

A monster's moveset is its own `emNNN` file; stream 0 is the main clip set.
"""

import struct

from ..anim import AnimPack, sniff_pack

__all__ = ["Anim"]


class Anim(AnimPack):
    _clip_struct = struct.Struct("<3If")
    _track_struct = struct.Struct("<2H")
    _channel_struct = struct.Struct("<2HI")

    @staticmethod
    def sniff(data: bytes) -> bool:
        return sniff_pack(data, lambda word: word < 0x10000)

    @classmethod
    def _read_clip_header(cls, values: tuple[int | float, ...]) -> tuple[int, int, int, float]:
        count, size, loop, loop_start = values
        return int(count), int(size), int(loop), float(loop_start)

    @classmethod
    def _read_track_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        channels, size = values
        return channels, size, 0

    @classmethod
    def _read_channel_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        bit, keys, size = values
        return bit, keys, size

    @classmethod
    def _write_clip_header(
        cls, tracks: int, size: int, loop: int, loop_start: float
    ) -> tuple[int | float, ...]:
        return tracks, size, loop, loop_start

    @classmethod
    def _write_track_header(cls, mask: int, channels: int, size: int) -> tuple[int, ...]:
        return channels, size

    @classmethod
    def _write_channel_header(cls, bit: int, keyframes: int, size: int) -> tuple[int, ...]:
        return bit, keyframes, size
