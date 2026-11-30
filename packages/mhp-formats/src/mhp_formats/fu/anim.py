# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MHFU's animation pack. Every level is a section `u32 tag, u32 count, u32 size` (size includes
the header): clip `0x80000002, tracks, size, u32 loop, f32 loop_start`; track
`0x80000000 | mask, channels, size`; channel `0x80120000 | bit, keyframes, size`.

The in-game packs of the big monsters have 6 streams, the rest 2, 4 or 10; the encoding is the same.
"""

import struct

from .._base import FormatError
from ..anim import AnimPack, sniff_pack

__all__ = ["Anim", "CHANNEL_TAG", "CLIP_TAG", "TRACK_TAG"]

CLIP_TAG = 0x80000002
TRACK_TAG = 0x80000000
CHANNEL_TAG = 0x80120000


class Anim(AnimPack):
    _clip_struct = struct.Struct("<4If")
    _track_struct = _channel_struct = struct.Struct("<3I")

    @staticmethod
    def sniff(data: bytes) -> bool:
        return sniff_pack(data, lambda word: word == CLIP_TAG)

    @classmethod
    def _read_clip_header(cls, values: tuple[int | float, ...]) -> tuple[int, int, int, float]:
        tag, count, size, loop, loop_start = values
        if tag != CLIP_TAG:
            raise FormatError(f"clip: tag {tag:#x}")
        return int(count), int(size), int(loop), float(loop_start)

    @classmethod
    def _read_track_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        tag, channels, size = values
        return channels, size, tag

    @classmethod
    def _read_channel_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        tag, keys, size = values
        if tag & ~0xFFF != CHANNEL_TAG:
            raise FormatError(f"channel: tag {tag:#x}")
        return tag & 0xFFF, keys, size

    @classmethod
    def _track_tag_matches(cls, tag: int, mask: int) -> bool:
        return tag == TRACK_TAG | mask

    @classmethod
    def _write_clip_header(
        cls, tracks: int, size: int, loop: int, loop_start: float
    ) -> tuple[int | float, ...]:
        return CLIP_TAG, tracks, size, loop, loop_start

    @classmethod
    def _write_track_header(cls, mask: int, channels: int, size: int) -> tuple[int, ...]:
        return TRACK_TAG | mask, channels, size

    @classmethod
    def _write_channel_header(cls, bit: int, keyframes: int, size: int) -> tuple[int, ...]:
        if bit & ~0xFFF:
            raise ValueError(f"channel bit {bit:#x} does not fit 12 bits")
        return CHANNEL_TAG | bit, keyframes, size
