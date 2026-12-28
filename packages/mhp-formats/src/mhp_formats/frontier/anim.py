# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Frontier's animation pack: MHFU's, streams and slots included, with more key forms. A channel
is `0x80000000 | form << 16 | bit, keyframes, size`; the clip's tag is 0x80000001 where its
channels hold floats, else MHFU's 0x80000002.
"""

import struct
from collections.abc import Iterable
from dataclasses import dataclass, field

from .. import fu
from .._base import FormatError
from ..anim import Channel, Clip, Keyframe, Track, channel_kind, quantize, sniff_pack
from ..fu.anim import CLIP_TAG

__all__ = ["Anim", "FLOAT_CLIP_TAG", "WideChannel", "narrow"]

FLOAT_CLIP_TAG = 0x80000001
_FLOAT_EASED = 0x22
_WIDE = {
    0x11: struct.Struct("<hH"),
    0x13: struct.Struct("<6h"),
    _FLOAT_EASED: struct.Struct("<4f"),
    0x23: struct.Struct("<5f"),
}
"""Key form -> its layout; 0x12 is MHFU's. 0x22 is a `Keyframe` in floats, a rotation in radians;
what the words of the others mean is not established."""
_FLOATS = (_FLOAT_EASED, 0x23)


@dataclass
class WideChannel(Channel):
    """A channel whose keys are not MHFU's: `keys` holds them, `keyframes` stays empty."""

    form: int = _FLOAT_EASED
    keys: list[tuple[float, ...]] = field(default_factory=list)


class Anim(fu.Anim):
    """A monster's clips; channels in other keys than MHFU's are `WideChannel`s."""

    @staticmethod
    def sniff(data: bytes) -> bool:
        """Whether `data` is a pack of either clip tag, MHFU's own included."""
        return sniff_pack(data, lambda word: word in (CLIP_TAG, FLOAT_CLIP_TAG))

    @classmethod
    def _read_clip_header(cls, values: tuple[int | float, ...]) -> tuple[int, int, int, float]:
        tag = CLIP_TAG if values[0] == FLOAT_CLIP_TAG else values[0]
        return super()._read_clip_header((tag, *values[1:]))

    @classmethod
    def _read_channel(cls, data: memoryview, cursor: int, end: int) -> tuple[Channel, int]:
        tag, count, size = cls._channel_struct.unpack_from(data, cursor)
        layout = _WIDE.get(tag >> 16 & 0x7FFF)
        if layout is None:
            return super()._read_channel(data, cursor, end)
        start = cursor + cls._channel_struct.size
        if start + count * layout.size != cursor + size or cursor + size > end:
            raise FormatError(f"channel at {cursor:#x}: size {size:#x}")
        keys = list(layout.iter_unpack(data[start : cursor + size]))
        return WideChannel(tag & 0xFFF, form=tag >> 16 & 0x7FFF, keys=keys), cursor + size

    @classmethod
    def _write_channel(cls, channel: Channel) -> bytes:
        if not isinstance(channel, WideChannel):
            return super()._write_channel(channel)
        layout = _WIDE[channel.form]
        body = b"".join(layout.pack(*key) for key in channel.keys)
        tag = 0x80000000 | channel.form << 16 | channel.bit
        size = cls._channel_struct.size + len(body)
        return cls._channel_struct.pack(tag, len(channel.keys), size) + body

    @classmethod
    def _write_clip(cls, clip: Clip, out: bytearray) -> None:
        start = len(out)
        super()._write_clip(clip, out)
        if any(channel.form in _FLOATS for channel in _wide(clip)):
            out[start : start + 4] = FLOAT_CLIP_TAG.to_bytes(4, "little")


def narrow(clip: Clip) -> Clip | None:
    """`clip` in MHFU's keys, itself where it has no others; None where a key's form has no known
    meaning."""
    forms = {channel.form for channel in _wide(clip)}
    if not forms:
        return clip
    if forms != {_FLOAT_EASED}:
        return None
    tracks = [Track([_narrowed(channel) for channel in track.channels]) for track in clip.tracks]
    return Clip(tracks, clip.loop, clip.loop_start)


def _wide(clip: Clip) -> Iterable[WideChannel]:
    return (
        channel
        for track in clip.tracks
        for channel in track.channels
        if isinstance(channel, WideChannel)
    )


def _narrowed(channel: Channel) -> Channel:
    if not isinstance(channel, WideChannel):
        return channel
    named = channel_kind(channel.bit)
    if named is None:
        raise FormatError(f"channel bit {channel.bit:#x} has no unit")
    kind, _ = named
    return Channel(
        channel.bit,
        [
            Keyframe(
                quantize(kind, value), round(frame), quantize(kind, ease_in), quantize(kind, out)
            )
            for value, frame, ease_in, out in channel.keys
        ],
    )
