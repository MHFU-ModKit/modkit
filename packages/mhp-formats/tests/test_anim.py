# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
import struct
from pathlib import Path

import pytest
from mhp_formats import FormatError
from mhp_formats.anim import (
    CHANNEL_BITS,
    EMPTY,
    AnimPack,
    Channel,
    Clip,
    Keyframe,
    Track,
    channel_kind,
    dequantize,
    quantize,
    read_keyframes,
    slot_offsets,
    write_keyframes,
)
from mhp_formats.fu.anim import CHANNEL_TAG, CLIP_TAG, TRACK_TAG
from mhp_formats.fu.anim import Anim as FuAnim
from mhp_formats.p3rd.anim import Anim as P3rdAnim
from mhp_formats.pac import Pac, walk


class _Word(AnimPack):
    """A clip that is just its loop word, to test the container alone."""

    @classmethod
    def _read_clip(cls, data, off):
        return Clip(loop=int.from_bytes(data[off : off + 4], "little")), off + 4

    @staticmethod
    def _write_clip(clip, out):
        out += clip.loop.to_bytes(4, "little")


def _words(data):
    return list(struct.unpack(f"<{len(data) // 4}I", data))


def test_units():
    assert dequantize("rot", 4096) == pytest.approx(math.pi / 2)
    assert dequantize("rot", -8192) == pytest.approx(-math.pi)
    assert dequantize("loc", 16) == 1.0
    assert dequantize("scl", 256) == dequantize("size", 16) == 1.0
    assert quantize("rot", math.pi / 4) == 2048
    assert quantize("loc", -2.5) == -40
    assert quantize("scl", 0.5) == 128


@pytest.mark.parametrize("kind", ["size", "rot", "loc", "scl"])
def test_quantize_inverts(kind):
    assert all(quantize(kind, dequantize(kind, raw)) == raw for raw in range(-0x8000, 0x8000))


@pytest.mark.parametrize(
    ("kind", "value", "raw"),
    [
        ("loc", 2047.9375, 0x7FFF),
        ("loc", 2047.96875, 0x7FFF),
        ("loc", 5000.0, 0x7FFF),
        ("loc", -2048.0, -0x8000),
        ("loc", -2048.03125, -0x8000),
        ("scl", -1e9, -0x8000),
        ("rot", 4 * math.pi, 0x7FFF),
        ("rot", -math.pi, -0x2000),
        ("loc", 0.03125, 0),
        ("loc", 0.09375, 2),
    ],
)
def test_quantize_edges(kind, value, raw):
    assert quantize(kind, value) == raw


def test_channel_kind():
    assert [channel_kind(1 << bit_index) for bit_index in range(12)] == list(CHANNEL_BITS.values())
    assert channel_kind(0x10) == ("rot", 1)
    assert channel_kind(0x100) == ("loc", 2)
    assert channel_kind(0x1) == ("size", 0)
    assert channel_kind(0x1000) is None
    assert channel_kind(0x18) is None


def test_mask():
    assert Track().mask == 0
    assert Track([Channel(0x8), Channel(0x40), Channel(0x100)]).mask == 0x148


def test_keyframes():
    keys = [Keyframe(-0x8000, 0, 1, -1), Keyframe(0x7FFF, 90)]
    data = write_keyframes(keys)
    assert data == struct.pack("<8h", -0x8000, 0, 1, -1, 0x7FFF, 90, 0, 0)
    assert read_keyframes(memoryview(data)) == keys
    assert write_keyframes([]) == b""
    with pytest.raises(ValueError):
        write_keyframes([Keyframe(0x8000, 0)])


def test_layout():
    shared, other = Clip(loop=7), Clip(loop=9)
    pack = _Word([[shared, None, shared], [], [None, other]], tail=b"pad")
    data = pack.to_bytes()
    words = _words(data[:-3])
    assert words[:8] == [3, 0x20, 0, 0x2C, 2, 0x2C, 0, 0x34]
    assert words[8:] == [0x34, EMPTY, 0x34, EMPTY, 0x38, 7, 9]
    assert data.endswith(b"pad")
    back = _Word.from_bytes(data)
    assert back == pack
    assert back.streams[0][0] is back.streams[0][2]


def test_slot_offsets():
    shared = Clip(loop=7)
    data = _Word([[shared, None, shared], [], [None, Clip(loop=9)]]).to_bytes()
    assert slot_offsets(data) == [[0x34, EMPTY, 0x34], [], [EMPTY, 0x38]]
    with pytest.raises(FormatError, match="^not an animation pack"):
        slot_offsets(b"")


def test_equal_clips_stay_apart():
    data = _Word([[Clip(loop=1), Clip(loop=1)]]).to_bytes()
    assert _words(data) == [2, 0x10, 0, 0x18, 0x18, 0x1C, 1, 1]


def test_empty_pack():
    pack = _Word([[None] * 4])
    assert _Word.from_bytes(pack.to_bytes()) == pack
    assert FuAnim.sniff(pack.to_bytes())
    assert P3rdAnim.sniff(pack.to_bytes())
    with pytest.raises(ValueError):
        _Word([]).to_bytes()


def _pack(*words):
    return struct.pack(f"<{len(words)}I", *words)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        _pack(1, 0x10, 0, 0x14),  # table runs past the data
        _pack(1, 0x10, 0, 0x18, EMPTY),  # end of tables is wrong
        _pack(1, 0x10, 1, 0x14, EMPTY),  # the word before it is not 0
        _pack(1, 0x0C, 0, 0x10),  # header size not a multiple of 8
        _pack(1, 0x18, 1, 0x20, 0, 0x20, EMPTY, EMPTY),  # second table does not follow the first
    ],
)
def test_rejects_header(data):
    assert not FuAnim.sniff(data)
    assert not P3rdAnim.sniff(data)
    with pytest.raises(FormatError, match="^not an animation pack: the header does not describe"):
        _Word.from_bytes(data)


def test_header_only():
    # 16 bytes are the shortest header: one stream of no clips
    data = _pack(0, 0x10, 0, 0x10)
    assert _Word.from_bytes(data).streams == [[]]
    assert FuAnim.sniff(data) and P3rdAnim.sniff(data)


@pytest.mark.parametrize(
    ("data", "match"),
    [
        (
            _pack(1, 0x10, 0, 0x14, 0x18, 5, 6),
            "^clip at 0x18, expected the next one at 0x14$",
        ),  # gap
        (
            _pack(2, 0x10, 0, 0x18, 0x1C, 0x18, 5, 6),
            "^clip at 0x1c, expected the next one at 0x18$",
        ),
        (_pack(1, 0x10, 0, 0x14, 0x40, 5), "^clip at 0x40, expected the next one at 0x14$"),
    ],
)
def test_rejects_placement(data, match):
    with pytest.raises(FormatError, match=match):
        _Word.from_bytes(data)


def _fu_clip():
    keys = [Keyframe(-0x8000, 0, 3, -3), Keyframe(0x7FFF, 40)]
    rot = Track([Channel(bit, keys) for bit in (8, 16, 32)])
    loc = Track([Channel(0x40, [Keyframe(5, 0)]), Channel(0x100)])
    return Clip([Track(), rot, loc], loop=1, loop_start=12.5)


def test_fu_clip_layout():
    data = FuAnim([[_fu_clip()]]).to_bytes()
    words = struct.unpack_from("<4If", data, 0x14)
    assert words == (CLIP_TAG, 3, len(data) - 0x14, 1, 12.5)
    assert struct.unpack_from("<3I", data, 0x28) == (TRACK_TAG, 0, 12)
    assert struct.unpack_from("<3I", data, 0x34) == (TRACK_TAG | 0x38, 3, 12 + 3 * 28)
    assert struct.unpack_from("<3I4h", data, 0x40) == (CHANNEL_TAG | 8, 2, 28, -0x8000, 0, 3, -3)
    assert struct.unpack_from("<3I", data, 0x94) == (TRACK_TAG | 0x140, 2, 12 + 20 + 12)
    assert struct.unpack_from("<3I", data, 0xB4) == (CHANNEL_TAG | 0x100, 0, 12)
    assert len(data) == 0xC0
    assert FuAnim.from_bytes(data) == FuAnim([[_fu_clip()]])


def test_fu_every_bit():
    clip = Clip(
        [
            Track(
                [
                    Channel(1 << bit_index, [Keyframe(bit_index, bit_index)])
                    for bit_index in range(12)
                ]
            )
        ]
    )
    data = FuAnim([[clip]]).to_bytes()
    assert FuAnim.from_bytes(data).streams[0][0] == clip
    assert struct.unpack_from("<I", data, 0x28)[0] == TRACK_TAG | 0xFFF


@pytest.mark.parametrize("counts", [[100, 100], [100, 100, 100, 100], [100, 105] * 3, [5] * 10])
def test_fu_streams(counts):
    clip = _fu_clip()
    pack = FuAnim(
        [
            [clip if slot % 3 == stream_index else None for slot in range(stream_size)]
            for stream_index, stream_size in enumerate(counts)
        ]
    )
    data = pack.to_bytes()
    hsize = 8 * (len(counts) + 1)
    assert struct.unpack_from("<2I", data, 0) == (counts[0], hsize)
    assert struct.unpack_from("<I", data, hsize - 4)[0] == hsize + 4 * sum(counts)
    assert struct.unpack_from("<I", data, hsize)[0] == hsize + 4 * sum(counts)
    assert struct.unpack_from("<I", data, hsize + 4)[0] == EMPTY
    back = FuAnim.from_bytes(data)
    assert back == pack
    assert len({id(clip) for stream in back.streams for clip in stream if clip}) == 1
    assert FuAnim.sniff(data)
    assert not P3rdAnim.sniff(data)


def _p3rd_clip(bones=3):
    tracks = [Track([Channel(0x40, [Keyframe(44, 0), Keyframe(50, 90)])])]
    tracks += [Track([Channel(bit, [Keyframe(-0x8000, 0, 1, 2)]) for bit in (0x20, 8)])] * (
        bones - 2
    )
    return Clip([Track(), *tracks], loop=1, loop_start=56.0)


def test_p3rd_clip_layout():
    data = P3rdAnim([[_p3rd_clip()]]).to_bytes()
    assert struct.unpack_from("<3If", data, 0x14) == (3, len(data) - 0x14, 1, 56.0)
    assert struct.unpack_from("<2H", data, 0x24) == (0, 4)  # an empty track
    assert struct.unpack_from("<2H2HI4h", data, 0x28) == (1, 28, 0x40, 2, 24, 44, 0, 0, 0)
    assert struct.unpack_from("<2H2HI", data, 0x44) == (2, 36, 0x20, 1, 16)
    assert len(data) == 0x68
    assert P3rdAnim.from_bytes(data) == P3rdAnim([[_p3rd_clip()]])
    assert P3rdAnim.sniff(data)
    assert not FuAnim.sniff(data)


def test_p3rd_channel_order_kept():
    clip = Clip([Track([Channel(bit, [Keyframe(bit, 0)]) for bit in (0x40, 8, 0x800, 1)])])
    assert P3rdAnim.from_bytes(P3rdAnim([[clip]]).to_bytes()).streams[0][0] == clip


def test_p3rd_slot_zero():
    # the first slot table starts right at the header's end; its slot 0 is a slot like any other
    pack = P3rdAnim([[_p3rd_clip(), None, None, _p3rd_clip(), None, _p3rd_clip()]])
    data = pack.to_bytes()
    assert struct.unpack_from("<5I", data) == (6, 0x10, 0, 0x28, 0x28)
    back = P3rdAnim.from_bytes(data)
    assert [slot for slot, clip in enumerate(back.streams[0]) if clip] == [0, 3, 5]


def test_p3rd_clip_sets():
    # MHP3rd's streams are separate clip sets, each over the whole rig: never one merged table
    idle, roar = _p3rd_clip(), _p3rd_clip(4)
    pack = P3rdAnim([[None, idle] + [None] * 5, [roar, None], []])
    data = pack.to_bytes()
    assert struct.unpack_from("<8I", data) == (7, 0x20, 2, 0x3C, 0, 0x44, 0, 0x44)
    back = P3rdAnim.from_bytes(data)
    assert [len(stream) for stream in back.streams] == [7, 2, 0]
    assert back.streams[0][1] == idle
    assert back.streams[1][0] == roar


FU_PACK = FuAnim([[_fu_clip()]]).to_bytes()
P3RD_PACK = P3rdAnim([[_p3rd_clip()]]).to_bytes()


def _poke(data, fmt, offset, *values):
    out = bytearray(data)
    struct.pack_into(fmt, out, offset, *values)
    return bytes(out)


@pytest.mark.parametrize(
    ("anim_type", "data", "match"),
    [
        (FuAnim, _poke(FU_PACK, "<I", 0x14, 0x80000001), "^clip: tag 0x80000001$"),
        (FuAnim, _poke(FU_PACK, "<I", 0x1C, 0x80), "^track at 0x94 runs past its clip$"),
        (
            FuAnim,
            _poke(FU_PACK, "<I", 0x1C, 0x1000),
            "^clip at 0x14: size 0x1000 runs past the data$",
        ),
        (
            FuAnim,
            _poke(FU_PACK, "<I", 0x34, TRACK_TAG | 0x30),
            "^track ending at 0x94, not 0x94, or bad tag$",
        ),
        (FuAnim, _poke(FU_PACK, "<I", 0x3C, 0x10), "^channel at 0x40: size 0x1c$"),  # track cuts it
        (FuAnim, _poke(FU_PACK, "<I", 0x40, 0x80130008), "^channel: tag 0x80130008$"),
        (
            FuAnim,
            _poke(FU_PACK, "<I", 0x48, 36),
            "^channel at 0x40: size 0x24$",
        ),  # not its keyframes
        (FuAnim, _poke(FU_PACK, "<I", 0x18, 9), "^clip at 0x14 runs past the data$"),  # 9 tracks
        (FuAnim, FU_PACK[:0x90], "^clip at 0x14: size 0xac runs past the data$"),  # truncated
        (P3rdAnim, _poke(P3RD_PACK, "<I", 0x14, 0xFFFFFFFF), "^clip at 0x14 runs past the data$"),
        (P3rdAnim, _poke(P3RD_PACK, "<I", 0x18, 0x1000), "^clip at 0x14: size 0x1000 runs past"),
        (P3rdAnim, _poke(P3RD_PACK, "<H", 0x26, 0), "^track ending at 0x28, not 0x24, or bad tag$"),
        (P3rdAnim, _poke(P3RD_PACK, "<H", 0x2A, 0x10), "^channel at 0x2c: size 0x18$"),
        (P3rdAnim, _poke(P3RD_PACK, "<I", 0x30, 16), "^channel at 0x2c: size 0x10$"),
        (P3rdAnim, P3RD_PACK[:0x40], "^clip at 0x14: size 0x54 runs past the data$"),
    ],
)
def test_rejects(anim_type, data, match):
    with pytest.raises(FormatError, match=match):
        anim_type.from_bytes(data)


@pytest.mark.parametrize(
    ("anim_type", "clip"),
    [
        (FuAnim, Clip([Track([Channel(0x1000)])])),
        (FuAnim, Clip([Track([Channel(8, [Keyframe(0, 0x8000)])])])),
        (P3rdAnim, Clip([Track([Channel(0x10000)])])),
        (P3rdAnim, Clip([Track([Channel(8, [Keyframe(0, 0)] * 0x10000)])])),
        (P3rdAnim, Clip([Track([Channel(8, [Keyframe(0, 0)] * 0x1000)] * 2)])),  # over 64 KiB
    ],
)
def test_unwritable(anim_type, clip):
    with pytest.raises(ValueError):
        anim_type([[clip]]).to_bytes()


def test_unwritable_bit():
    with pytest.raises(ValueError, match="^channel bit 0x1000 does not fit 12 bits$"):
        FuAnim([[Clip([Track([Channel(0x1000)])])]]).to_bytes()
    with pytest.raises(ValueError, match="^an animation pack has at least one stream$"):
        FuAnim([]).to_bytes()
    with pytest.raises(ValueError, match="^a keyframe does not fit s16: "):
        write_keyframes([Keyframe(0x8000, 0)])
    with pytest.raises(ValueError, match="^a section header does not fit its fields: "):
        FuAnim([[Clip([Track([Channel(8, [Keyframe(0, 0)])])], loop=1 << 40)]]).to_bytes()


def test_sniff_needs_a_first_clip():
    data = _pack(1, 0x10, 0, 0x14, 0x14)  # the header, and no clip where the table points
    assert not FuAnim.sniff(data) and not P3rdAnim.sniff(data)


def test_p3rd_sniff_first_clip():
    # the first clip's first word is its track count: under 0x10000
    assert P3rdAnim.sniff(_pack(1, 0x10, 0, 0x14, 0x14, 0xFFFF))
    assert not P3rdAnim.sniff(_pack(1, 0x10, 0, 0x14, 0x14, 0x10000))


def _blobs(data_dir: Path):
    for path in sorted(data_dir.glob("file_*")):
        yield from walk(path.read_bytes(), path.name)


def test_round_trip_mhfu(mhfu_data):
    checked = 0
    for name, data in _blobs(mhfu_data):
        if FuAnim.sniff(data):
            assert FuAnim.from_bytes(data).to_bytes() == data, name
            assert not P3rdAnim.sniff(data), name
            checked += 1
    assert checked >= 120


def test_tigrex(mhfu_data):
    pac = Pac.from_bytes(min(mhfu_data.glob("file_06185.*")).read_bytes())
    streams = FuAnim.from_bytes(pac.entries[3]).streams
    assert [sum(clip is not None for clip in stream) for stream in streams] == [62, 0, 64, 0, 62, 0]
    assert [{len(clip.tracks) for clip in stream if clip} for stream in streams[::2]] == [
        {31},
        {9},
        {5},
    ]
    # body, head and tail play a slot together: body and tail hold the same slots
    empty = [{slot for slot, clip in enumerate(stream) if clip is None} for stream in streams[::2]]
    assert empty[0] == empty[2]
    assert len(empty[0]) == 38
    assert empty[0] ^ empty[1] == {24, 25}


def test_round_trip_mhp3rd(mhp3rd_data):
    checked = slot_zero = 0
    for name, data in _blobs(mhp3rd_data):
        if P3rdAnim.sniff(data):
            pack = P3rdAnim.from_bytes(data)
            assert pack.to_bytes() == data, name
            assert not FuAnim.sniff(data), name
            checked += 1
            slot_zero += pack.streams[0][:1] != [None]
    assert checked >= 115
    # a reading that starts the first table one word late loses these clips
    assert slot_zero == 4


def _p3rd_pack(data_dir, number, entry=None):
    data = min(data_dir.glob(f"file_{number:05d}.*")).read_bytes()
    return P3rdAnim.from_bytes(data if entry is None else Pac.from_bytes(data).entries[entry])


def test_brute(mhp3rd_data):
    streams = _p3rd_pack(mhp3rd_data, 5250).streams
    assert [len(stream) for stream in streams] == [70, 20, 0]
    moveset = [slot for slot, clip in enumerate(streams[0]) if clip]
    assert (len(moveset), moveset[0], moveset[-1]) == (58, 1, 65)
    assert {len(clip.tracks) for stream in streams for clip in stream if clip} == {43}


def test_quest_packs(mhp3rd_data):
    pack = _p3rd_pack(mhp3rd_data, 4016, 3)
    assert [len(stream) for stream in pack.streams] == [53, 48]
    assert [sum(clip is not None for clip in stream) for stream in pack.streams] == [12, 27]
    clips = filter(None, pack.streams[0])
    assert (
        sum(
            len(channel.keyframes)
            for clip in clips
            for track in clip.tracks
            for channel in track.channels
        )
        > 500
    )
    pack = _p3rd_pack(mhp3rd_data, 4000, 3)
    assert [len(stream) for stream in pack.streams] == [5, 0]
    for clip in filter(None, pack.streams[0]):
        for channel in (channel for track in clip.tracks for channel in track.channels):
            frames = [key.frame for key in channel.keyframes]
            assert frames == sorted(set(frames))
