# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Animation packs of both games: streams of slot tables, each slot a clip or empty, each clip one
keyframe track per bone. Only the clip encoding differs between the games; it lives in
`mhp_formats.fu.anim` and `mhp_formats.p3rd.anim`.

MHFU splits one rig across its streams (a big monster's body, head and tail play the same slot
together); MHP3rd's streams are separate clip sets over the whole rig.
"""

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from itertools import chain
from typing import ClassVar, Literal, NamedTuple, Self

from construct import Array, Int32ul

from ._base import FormatError

__all__ = [
    "AnimPack",
    "CHANNEL_BITS",
    "Channel",
    "Clip",
    "EMPTY",
    "Keyframe",
    "Kind",
    "Stream",
    "Track",
    "channel_kind",
    "dequantize",
    "quantize",
    "read_keyframes",
    "slot_offsets",
    "sniff_pack",
    "write_keyframes",
]

EMPTY = 0xFFFFFFFF
"""A slot without a clip."""

Kind = Literal["size", "rot", "loc", "scl"]

CHANNEL_BITS: dict[int, tuple[Kind, int]] = {
    0x001: ("size", 0),
    0x002: ("size", 1),
    0x004: ("size", 2),
    0x008: ("rot", 0),
    0x010: ("rot", 1),
    0x020: ("rot", 2),
    0x040: ("loc", 0),
    0x080: ("loc", 1),
    0x100: ("loc", 2),
    0x200: ("scl", 0),
    0x400: ("scl", 1),
    0x800: ("scl", 2),
}
"""Channel bit -> (kind, axis). `size` and `scl` both scale the joint: MHFU plays `size` and
crashes on `scl`, which MHP3rd adds."""

_STEP: dict[Kind, float] = {"size": 1 / 16, "rot": math.pi / 8192, "loc": 1 / 16, "scl": 1 / 256}
"""What one raw unit is worth: 4096 = 90 degrees, 16 = 1.0 of a size or location, 256 = 1.0 of a
`scl`."""

_MAX_HEADER = 0x800


class Keyframe(NamedTuple):
    """Raw s16 words; `value` goes through `dequantize`."""

    value: int
    frame: int
    ease_in: int = 0
    ease_out: int = 0


@dataclass
class Channel:
    """One animated component of a bone."""

    bit: int
    keyframes: list[Keyframe] = field(default_factory=list)


@dataclass
class Track:
    """The channels of one bone."""

    channels: list[Channel] = field(default_factory=list)

    @property
    def mask(self) -> int:
        mask = 0
        for channel in self.channels:
            mask |= channel.bit
        return mask


@dataclass
class Clip:
    tracks: list[Track] = field(default_factory=list)
    loop: int = 0
    loop_start: float = 0.0


Stream = list[Clip | None]


def channel_kind(bit: int) -> tuple[Kind, int] | None:
    """`(kind, axis)` of a channel bit, None for the bits nobody has named."""
    return CHANNEL_BITS.get(bit)


def dequantize(kind: Kind, raw: int) -> float:
    """Rotation comes out in radians."""
    return raw * _STEP[kind]


def quantize(kind: Kind, value: float) -> int:
    """Rounds to nearest and clamps to s16."""
    return max(-0x8000, min(0x7FFF, round(value / _STEP[kind])))


# Keyframes and the section headers around them are packed with `struct`, not construct: a pack
# holds up to ~200k keyframes, and construct parses one 8-byte keyframe in ~4 us against ~0.1 us.
_KEY = struct.Struct("<4h")
_to_keyframe = partial(tuple.__new__, Keyframe)


def read_keyframes(view: memoryview) -> list[Keyframe]:
    return list(map(_to_keyframe, _KEY.iter_unpack(view)))


def write_keyframes(keyframes: list[Keyframe]) -> bytes:
    try:
        return struct.pack(f"<{4 * len(keyframes)}h", *chain.from_iterable(keyframes))
    except struct.error as error:
        raise ValueError(f"a keyframe does not fit s16: {error}") from None


@dataclass
class AnimPack:
    """Header: N x (u32 slot count, u32 table offset), u32 0, u32 end of the tables; then the
    tables, then the clips back to back in the order the slots first use them. Slots holding the
    same `Clip` object share one copy in the file."""

    streams: list[Stream] = field(default_factory=list)
    tail: bytes = b""
    """Bytes after the last clip (a standalone pack pads to 0x800)."""

    # A format names its three section headers and translates them to and from the common fields;
    # the clip, track and channel walk is shared.
    _clip_struct: ClassVar[struct.Struct]
    _track_struct: ClassVar[struct.Struct]
    _channel_struct: ClassVar[struct.Struct]

    @classmethod
    def _read_clip_header(cls, values: tuple[int | float, ...]) -> tuple[int, int, int, float]:
        """`(tracks, size, loop, loop_start)`; raises FormatError for a header that is not one."""
        raise NotImplementedError

    @classmethod
    def _read_track_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        """`(channels, size, tag)`; the tag is what `_track_tag_matches` gets back."""
        raise NotImplementedError

    @classmethod
    def _read_channel_header(cls, values: tuple[int, ...]) -> tuple[int, int, int]:
        """`(bit, keyframes, size)`; raises FormatError for a header that is not one."""
        raise NotImplementedError

    @classmethod
    def _track_tag_matches(cls, tag: int, mask: int) -> bool:
        return True

    @classmethod
    def _write_clip_header(
        cls, tracks: int, size: int, loop: int, loop_start: float
    ) -> tuple[int | float, ...]:
        raise NotImplementedError

    @classmethod
    def _write_track_header(cls, mask: int, channels: int, size: int) -> tuple[int, ...]:
        raise NotImplementedError

    @classmethod
    def _write_channel_header(cls, bit: int, keyframes: int, size: int) -> tuple[int, ...]:
        raise NotImplementedError

    @classmethod
    def _read_clip(cls, data: memoryview, off: int) -> tuple[Clip, int]:
        """The clip at `off` and where it ends."""
        count, size, loop, loop_start = cls._read_clip_header(
            cls._clip_struct.unpack_from(data, off)
        )
        end = off + size
        if end > len(data):
            raise FormatError(f"clip at {off:#x}: size {size:#x} runs past the data")
        tracks = []
        cursor = off + cls._clip_struct.size
        for _ in range(count):
            channels, size, tag = cls._read_track_header(
                cls._track_struct.unpack_from(data, cursor)
            )
            track_end = cursor + size
            if track_end > end:
                raise FormatError(f"track at {cursor:#x} runs past its clip")
            cursor += cls._track_struct.size
            track = Track()
            for _ in range(channels):
                channel, cursor = cls._read_channel(data, cursor, track_end)
                track.channels.append(channel)
            if cursor != track_end or not cls._track_tag_matches(tag, track.mask):
                raise FormatError(f"track ending at {cursor:#x}, not {track_end:#x}, or bad tag")
            tracks.append(track)
        if cursor != end:
            raise FormatError(f"clip at {off:#x} ends at {cursor:#x}, not {end:#x}")
        return Clip(tracks, loop, loop_start), end

    @classmethod
    def _read_channel(cls, data: memoryview, cursor: int, end: int) -> tuple[Channel, int]:
        """The channel at `cursor`, within a track that ends at `end`, and where it ends."""
        bit, keys, size = cls._read_channel_header(cls._channel_struct.unpack_from(data, cursor))
        start = cursor + cls._channel_struct.size
        if cursor + size != start + 8 * keys or cursor + size > end:
            raise FormatError(f"channel at {cursor:#x}: size {size:#x}")
        return Channel(bit, read_keyframes(data[start : cursor + size])), cursor + size

    @classmethod
    def _write_channel(cls, channel: Channel) -> bytes:
        keys = len(channel.keyframes)
        size = cls._channel_struct.size + 8 * keys
        header = cls._channel_struct.pack(*cls._write_channel_header(channel.bit, keys, size))
        return header + write_keyframes(channel.keyframes)

    @classmethod
    def _write_clip(cls, clip: Clip, out: bytearray) -> None:
        start = len(out)
        out += bytes(cls._clip_struct.size)
        try:
            for track in clip.tracks:
                track_start = len(out)
                out += bytes(cls._track_struct.size)
                for channel in track.channels:
                    out += cls._write_channel(channel)
                size = len(out) - track_start
                cls._track_struct.pack_into(
                    out,
                    track_start,
                    *cls._write_track_header(track.mask, len(track.channels), size),
                )
            size = len(out) - start
            header = cls._write_clip_header(len(clip.tracks), size, clip.loop, clip.loop_start)
            cls._clip_struct.pack_into(out, start, *header)
        except struct.error as error:
            raise ValueError(f"a section header does not fit its fields: {error}") from None

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        tables, cursor = _checked_layout(data)
        view = memoryview(data)
        clips: dict[int, Clip] = {}
        streams: list[Stream] = []
        for table in tables:
            stream: Stream = []
            for off in table:
                clip = clips.get(off)
                if clip is None and off != EMPTY:
                    if off != cursor:
                        raise FormatError(f"clip at {off:#x}, expected the next one at {cursor:#x}")
                    try:
                        clip, cursor = cls._read_clip(view, off)
                    except struct.error as error:
                        raise FormatError(f"clip at {off:#x} runs past the data") from error
                    clips[off] = clip
                stream.append(clip)
            streams.append(stream)
        return cls(streams, data[cursor:])

    def to_bytes(self) -> bytes:
        if not self.streams:
            raise ValueError("an animation pack has at least one stream")
        header = []
        run = 8 * (len(self.streams) + 1)
        for stream in self.streams:
            header += [len(stream), run]
            run += 4 * len(stream)
        header += [0, run]
        out = bytearray(run)
        placed: dict[int, int] = {}
        for stream in self.streams:
            for clip in stream:
                if clip is not None and id(clip) not in placed:
                    placed[id(clip)] = len(out)
                    self._write_clip(clip, out)
        for stream in self.streams:
            header += [EMPTY if clip is None else placed[id(clip)] for clip in stream]
        out[:run] = Array(len(header), Int32ul).build(header)
        return bytes(out) + self.tail


def slot_offsets(data: bytes) -> list[list[int]]:
    """Each stream's slot table: where a slot's clip starts in the pack, EMPTY without one."""
    return _checked_layout(data)[0]


def sniff_pack(data: bytes, is_clip: Callable[[int], bool]) -> bool:
    """A pack header whose first clip starts with a word `is_clip` accepts."""
    layout = _layout(data)
    if layout is None:
        return False
    tables, start = layout
    if all(off == EMPTY for table in tables for off in table):
        return True
    return len(data) >= start + 4 and is_clip(int.from_bytes(data[start : start + 4], "little"))


def _checked_layout(data: bytes) -> tuple[list[list[int]], int]:
    layout = _layout(data)
    if layout is None:
        raise FormatError("not an animation pack: the header does not describe its tables")
    return layout


def _layout(data: bytes) -> tuple[list[list[int]], int] | None:
    """The slot tables and where the clips start, or None if the header does not chain."""
    if len(data) < 16:
        return None
    hsize = int.from_bytes(data[4:8], "little")
    if not 16 <= hsize <= min(len(data), _MAX_HEADER) or hsize % 8:
        return None
    words = Array(hsize // 4, Int32ul).parse(data)
    run = hsize
    for word_index in range(0, hsize // 4 - 2, 2):
        if words[word_index + 1] != run:
            return None
        run += 4 * words[word_index]
    if words[-2] != 0 or words[-1] != run or run > len(data):
        return None
    flat = Array((run - hsize) // 4, Int32ul).parse(data[hsize:run])
    tables = []
    for word_index in range(0, hsize // 4 - 2, 2):
        start = (words[word_index + 1] - hsize) // 4
        tables.append(list(flat[start : start + words[word_index]]))
    return tables, run
