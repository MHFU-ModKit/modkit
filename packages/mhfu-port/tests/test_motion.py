# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import hashlib
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from mhfu_port import layout, motion
from mhfu_port.data import Data
from mhfu_port.fk import entry_of, rig_clip
from mhfu_port.model import ANIMATION, SKELETON
from mhp_formats import fu, p3rd
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

ROT = (0x008, 0x010, 0x020)
LOC_Y = 0x080
LOC_Z = 0x100
SCALE = (0x200, 0x400, 0x800)
BODY = (0, 2, 4)


def track(*bits: int, value: int = 1, frames: tuple[int, ...] = (0, 10)) -> Track:
    return Track([Channel(bit, [Keyframe(value, frame) for frame in frames]) for bit in bits])


def clip(track_count: int, frames: tuple[int, ...] = (0, 10), loop_start: float = 0.0) -> Clip:
    """`track_count` tracks, track `i` keyed at value `i` so it can be followed."""
    return Clip(
        [track(*ROT, value=index, frames=frames) for index in range(track_count)], 1, loop_start
    )


def host(slots: dict[int, set[int]], count: int = 8) -> fu.Anim:
    """Six streams of `count` slots; `slots` fills a stream's slots with a placeholder."""
    streams: list[list[Clip | None]] = [[None] * count for _ in range(6)]
    for stream_index, filled in slots.items():
        for slot in filled:
            streams[stream_index][slot] = Clip()
    return fu.Anim(streams)


def whole(anim: fu.Anim, parts: Sequence[int], slot: int = 0) -> Clip:
    """The slot's clip over a rig whose parts have these widths."""
    skeleton = Skeleton(
        [Bone(stream=stream) for stream, width in enumerate(parts) for _ in range(width)]
    )
    out = rig_clip(anim, slot, skeleton)
    assert out is not None
    return out


def one(source_clip: Clip) -> tuple[dict[int, Clip], dict[int, int]]:
    """`source_clip` as clip 7, in entry 0."""
    return {7: source_clip}, {0: 7}


def test_split():
    out = motion.build(*one(clip(4)), host({stream_index: {0} for stream_index in BODY}), [2, 1, 1])
    assert [len(stream[0].tracks) if stream[0] else None for stream in out.streams] == [
        2,
        None,
        1,
        None,
        1,
        None,
    ]
    assert whole(out, [2, 1, 1]) == Clip(clip(4).tracks, 1, 0.0)


def test_map_and_rest():
    donor = clip(3, frames=(0, 7, 40))
    out = motion.build(
        *one(donor),
        host({stream_index: {0} for stream_index in BODY}),
        [2, 2, 1],
        {1: 2, 2: 0, 3: None},
    )
    tracks = whole(out, [2, 2, 1]).tracks
    assert [track.channels[0].keyframes[0].value for track in tracks] == [0, 2, 0, 0, 0]
    assert tracks[1] == donor.tracks[2] and tracks[2] == donor.tracks[0]
    assert tracks[0] == tracks[3] == tracks[4] == motion.rest(40)
    assert tracks[4].mask == sum(ROT)


def test_positional_pads():
    tracks = whole(motion.build(*one(clip(2)), host({0: {0}}), [3]), [3]).tracks
    assert tracks[2] == motion.rest(10)


def test_rest_span_without_keys():
    empty = Clip([Track()])
    tracks = whole(motion.build(*one(empty), host({0: {0}}), [2]), [2]).tracks
    assert tracks == [Track(), motion.rest(2)]


def test_channels():
    donor = Clip(
        [Track([Channel(bit, [Keyframe(0, 5)]) for bit in (0x100, *SCALE, 0x040, 0x008, 0x001)])]
    )
    tracks = whole(motion.build(*one(donor), host({0: {0}}), [1]), [1]).tracks
    assert [channel.bit for channel in tracks[0].channels] == [0x001, 0x008, 0x040, 0x100]


def test_entries():
    first_clip, second_clip = clip(1, frames=(0, 4)), clip(1, frames=(0, 6))
    out = motion.build(
        {1: first_clip, 205: second_clip}, {3: 1, 102: 205, 5: 1}, host({0: {0, 2, 3}}), [1]
    )
    stream, odd = out.streams[0], out.streams[1]
    assert (
        stream[3] is stream[5] and stream[3] is not None and stream[3].tracks == first_clip.tracks
    )
    assert odd[2] is not None and odd[2].tracks == second_clip.tracks
    assert [index for index, slot_clip in enumerate(stream) if slot_clip] == [3, 5] and sum(
        slot_clip is not None for slot_clip in odd
    ) == 1
    assert motion.filled(out) == [3, 5, 102]


def test_keep_host():
    host_info = host({0: {0, 2}, 2: {0, 2}})
    out = motion.build(*one(clip(2)), host_info, [1, 1], keep_host=True)
    assert (
        out.streams[0][2] is host_info.streams[0][2]
        and out.streams[2][2] is host_info.streams[2][2]
    )
    assert out.streams[0][0] is not host_info.streams[0][0]
    empty = motion.build(*one(clip(2)), host_info, [1, 1])
    assert empty.streams[0][2] is None


def test_host_slot_counts():
    streams: list[list[Clip | None]] = [[Clip()] * 3, [], [None] * 5]
    out = motion.build(*one(clip(1)), fu.Anim(streams), [1])
    assert [len(stream) for stream in out.streams] == [3, 0, 5]


def test_loop_start():
    out = motion.build(
        *one(clip(2, loop_start=12.5)),
        host({stream_index: {0} for stream_index in BODY}),
        [1, 1, 0],
    )
    assert [stream[0].loop_start for stream in out.streams if stream[0]] == [12.5, 12.5]
    assert all(stream[0] is None for stream in out.streams[4:])
    again = fu.Anim.from_bytes(out.to_bytes())
    assert whole(again, [1, 1]) == Clip(clip(2).tracks, 1, 12.5)


def test_errors():
    with pytest.raises(ValueError, match="part 2 plays stream 4"):
        motion.build(*one(clip(3)), host({0: {0}, 2: {0}}), [1, 1, 1])
    with pytest.raises(ValueError, match="stream 6"):
        motion.build(
            *one(clip(4)), host({stream_index: {0} for stream_index in BODY}), [1, 1, 1, 1]
        )
    with pytest.raises(ValueError, match="places no clip"):
        motion.build({7: clip(1)}, {}, host({0: {0}}), [1])
    with pytest.raises(ValueError, match="entry 3: the donor has no clip 8"):
        motion.build({7: clip(1)}, {3: 8}, host({0: {0}}), [1])
    with pytest.raises(ValueError, match="entry 9: stream 0 has 8 slots"):
        motion.build({7: clip(1)}, {9: 7}, host({0: {0}}), [1])
    with pytest.raises(ValueError, match="entry 200 is past"):
        motion.build({7: clip(1)}, {200: 7}, host({0: {0}}), [1])


def eased() -> Clip:
    """A rotation over three eased keys, a held one, and an empty one; loops from 12."""
    keys = [Keyframe(0, 0, 0, 30), Keyframe(100, 10, 5, 5), Keyframe(-40, 20, 0, 0)]
    held = Channel(ROT[1], [Keyframe(7, 5)])
    return Clip([Track([Channel(ROT[0], keys), held, Channel(ROT[2], [])])], 1, 12.0)


def test_cut_follows_the_curve():
    src = eased()
    got = motion.cut(src, 4, 12)
    assert motion.frames(got) == 12 and (got.loop, got.loop_start) == (0, 0.0)
    for source_channel, built_channel in zip(
        src.tracks[0].channels, got.tracks[0].channels, strict=True
    ):
        for frame in np.linspace(0, 12, 49) if source_channel.keyframes else ():
            assert (
                abs(
                    motion.value_at(built_channel.keyframes, frame)
                    - motion.value_at(source_channel.keyframes, frame + 4)
                )
                < 1
            )
    assert got.tracks[0].channels[2].keyframes == []


def test_cuts_meet():
    src = eased()
    head, rest = motion.cut(src, 0, 4), motion.cut(src, 4, 16)
    for head_channel, rest_channel in zip(
        head.tracks[0].channels, rest.tracks[0].channels, strict=True
    ):
        if head_channel.keyframes:
            assert head_channel.keyframes[-1]._replace(frame=0) == rest_channel.keyframes[0]
    assert (rest.loop, rest.loop_start) == (1, 8.0)
    whole = motion.cut(src, 0, 20).tracks[0].channels[0]
    assert whole == src.tracks[0].channels[0]


@pytest.mark.parametrize("length", [21, 22, 26, 30, 35, 41])
def test_a_cut_goes_on_round_the_loop(length):
    src = eased()
    turn = src.tracks[0].channels[0]
    way = Channel(LOC_Z, [Keyframe(0, 0, 10, 10), Keyframe(200, 20, 10, 10)])
    src.tracks[0].channels.append(way)
    got = motion.cut(src, 4, length - 4)
    assert (motion.frames(got), got.loop) == (length - 4, 0)
    turned, _, _, went = (channel.keyframes for channel in got.tracks[0].channels)
    cursor, rounds = 4, 0
    for shown in range(0, length - 3, motion.KEY_STEP):
        far = rounds * (200 - 120)
        assert motion.value_at(went, shown) == pytest.approx(10 * cursor + far, abs=1)
        assert motion.value_at(turned, shown) == pytest.approx(
            motion.value_at(turn.keyframes, cursor), abs=1
        )
        cursor += motion.KEY_STEP
        if cursor > 20:
            cursor, rounds = 12, rounds + 1


@pytest.mark.parametrize(("start", "length"), [(-1, 4), (0, 0), (20, 4), (10, 11)])
def test_cut_refuses(start, length):
    with pytest.raises(ValueError, match="not within the clip's 20"):
        motion.cut(dataclasses.replace(eased(), loop=0), start, length)


def test_moveset():
    first_clip, second_clip = clip(1), clip(2)
    blob = p3rd.Anim([[None, first_clip], [], [second_clip]]).to_bytes()
    got = motion.moveset(blob)
    assert sorted(got) == [1, 200] and got[200].tracks == second_clip.tracks
    with pytest.raises(ValueError, match="slot 100 of stream 0"):
        motion.clip_id(0, 100)


def test_pelvis():
    def body(heights: list[int]) -> Clip:
        return Clip([track(LOC_Y, value=height) if height else track(*ROT) for height in heights])

    clips = [None, body([0, 50, 300]), body([0, 40, 310])]
    assert motion.pelvis(clips) == 2
    assert motion.pelvis(clips, {1: 1, 2: 2}, [-1, 0, 1]) == 1
    assert motion.pelvis(clips, {2: 1}, [-1, 0]) == 2
    assert motion.pelvis([body([0, 0])]) is None


def test_lift():
    donor = Clip([track(*ROT), track(0x040, LOC_Y, value=100), track(LOC_Y, value=0x7FF0)])
    lifted = motion.lift({0: donor, 2: donor}, 2.5, 1)
    assert lifted[0] is lifted[2] and sorted(lifted) == [0, 2]
    moved = lifted[0].tracks[1].channels
    assert [keyframe.value for keyframe in moved[1].keyframes] == [140, 140]
    assert moved[0] == donor.tracks[1].channels[0]
    assert donor.tracks[1].channels[1].keyframes[0].value == 100
    top = motion.lift({0: donor}, 2.5, 2)[0]
    assert top.tracks[2].channels[0].keyframes[0].value == 0x7FFF
    assert motion.lift({0: donor}, 1.0, 9) == {0: donor}


def _host(data: Data) -> fu.Anim:
    return fu.Anim.from_bytes(Pac.from_bytes(data.mhfu.read(6185)).entries[3])


@pytest.mark.parametrize(
    ("anim", "split", "count", "odd", "digest"),
    [
        (5250, [31, 9, 4], 77, 19, "07e5af6ecd71cbe9"),
        (5341, [33, 6, 7], 102, 20, "7ff5026c6aae378c"),
    ],
)
def test_donor(data, anim, split, count, odd, digest):
    """Every donor clip in an entry of its own, whole-rig, and no host clip left over."""
    host_info = _host(data)
    clips = motion.moveset(data.p3rd.read(anim))
    placed = layout.plan({}, clips, host_info, 75).entries
    out = motion.build(clips, placed, host_info, split)
    blob = out.to_bytes()
    assert len(clips) == len(placed) == count and sorted(placed.values()) == sorted(clips)
    for stream_index, width in enumerate(width for width in split for _ in (0, 1)):
        stored = [
            stored_clip for stored_clip in out.streams[stream_index] if stored_clip is not None
        ]
        assert len(stored) == (odd if stream_index % 2 else count - odd)
        assert len({id(stored_clip) for stored_clip in stored}) == len(stored)
        assert {len(stored_clip.tracks) for stored_clip in stored} <= {width}
        assert not any(
            channel.bit in SCALE
            for stored_clip in stored
            for track in stored_clip.tracks
            for channel in track.channels
        )
    again = fu.Anim.from_bytes(blob)
    skeleton = Skeleton(
        [Bone(stream=stream) for stream, width in enumerate(split) for _ in range(width)]
    )
    assert motion.filled(again) == sorted(placed)
    flat = [rig_clip(again, entry, skeleton) for entry in placed]
    assert all(
        stored_clip is not None and len(stored_clip.tracks) == sum(split) for stored_clip in flat
    )
    assert hashlib.sha256(blob).hexdigest()[:16] == digest


def test_zinogre_lift(data):
    clips = motion.moveset(data.p3rd.read(5341))
    track = motion.pelvis(clips.values())
    assert track is not None
    lifted = motion.lift(clips, 165.3, track)
    assert sorted(lifted) == sorted(clips)
    for key, source_clip in clips.items():
        lifted_clip = lifted[key]
        for source_channel, lifted_channel in zip(
            source_clip.tracks[track].channels, lifted_clip.tracks[track].channels, strict=True
        ):
            step = 2645 if source_channel.bit == LOC_Y else 0
            moved = {
                lifted_key.value - source_key.value
                for source_key, lifted_key in zip(
                    source_channel.keyframes, lifted_channel.keyframes, strict=True
                )
            }
            assert moved == {step}


def anim_of(*parts: list[Clip | None], odd: Clip | None = None) -> fu.Anim:
    """Part k's slots in stream 2k; `odd` fills stream 1's slot 2."""
    streams: list[list[Clip | None]] = [[None] * 3 for _ in range(6)]
    for stream, slots in enumerate(parts):
        streams[2 * stream] = list(slots)
    streams[1][2] = odd
    return fu.Anim(streams)


def ids(anim: fu.Anim) -> dict[int, list[int]]:
    """Per executor entry, the clip object of each stream of its bank."""
    out: dict[int, list[int]] = {}
    for stream_index, stream in enumerate(anim.streams):
        for index, slot_clip in enumerate(stream):
            out.setdefault(entry_of(stream_index, index), []).append(id(slot_clip))
    return out


PARTS = [0, 0, 1, 2, 0]
"""Joint -> part; part 0's joints are not one run."""
RIG = Skeleton([Bone(stream=stream) for stream in PARTS])


@pytest.fixture
def pack() -> fu.Anim:
    """Slot 0 on every part, each with its own loop; slot 1 shares part 0's clip and lacks part
    1; part 0's clip carries a track past its joints; slot 2 plays an odd stream only."""
    body = Clip([track(*ROT, value=value) for value in (0, 1, 4, 99)], 1, 5.0)
    head = Clip([track(*ROT, value=2)], 0, 0.0)
    tail = [Clip([track(*ROT, value=3)], 1, 2.0), Clip([track(LOC_Y, value=7)], 1, 2.0)]
    return anim_of([body, body, None], [head, None, None], tail[:2] + [None], odd=Clip())


def test_split_deals_parts():
    whole = Clip([track(*ROT, value=value) for value in range(5)], 1, 3.0)
    parts = motion.split(whole, PARTS)
    assert [
        [track.channels[0].keyframes[0].value for track in part_clip.tracks]
        for part_clip in parts.values()
    ] == [
        [0, 1, 4],
        [2],
        [3],
    ]
    assert {(part_clip.loop, part_clip.loop_start) for part_clip in parts.values()} == {(1, 3.0)}
    with pytest.raises(ValueError, match="4 tracks for 5 joints"):
        motion.split(Clip(whole.tracks[:4]), PARTS)


def test_put_round_trip(pack):
    blob = pack.to_bytes()
    for slot in (0, 1, 102):
        whole = rig_clip(pack, slot, RIG)
        assert whole is not None
        out = motion.put(pack, slot, whole, RIG)
        assert out.to_bytes() == blob and out is not pack
        assert ids(out) == ids(pack)
    assert rig_clip(pack, 2, RIG) is None


def test_put_edit(pack):
    body = pack.streams[0][0]
    whole = rig_clip(pack, 1, RIG)
    assert whole is not None and whole.loop_start == 5.0
    whole.tracks[4] = track(LOC_Y, value=50)
    out = motion.put(pack, 1, whole, RIG)
    assert out.streams[0][0] is body and out.streams[4][1] is pack.streams[4][1]
    edited = out.streams[0][1]
    assert edited is not None and edited is not body
    assert edited.tracks[2] == whole.tracks[4] and edited.tracks[3] is body.tracks[3]
    assert rig_clip(out, 1, RIG) == whole
    assert len(out.to_bytes()) > len(pack.to_bytes()), "the shared clip now has two copies"


def test_put_loop(pack):
    whole = rig_clip(pack, 0, RIG)
    assert whole is not None
    whole.loop, whole.loop_start = 0, 9.0
    out = motion.put(pack, 0, whole, RIG)
    assert {
        (first_clip.loop, first_clip.loop_start)
        for stream in out.streams[::2]
        if (first_clip := stream[0])
    } == {(0, 9.0)}
    assert out.streams[0][1] is pack.streams[0][1]


def test_put_copy_keeps_objects(pack):
    whole = rig_clip(pack, 0, RIG)
    assert whole is not None
    copy = Clip(
        [Track(list(track.channels)) for track in whole.tracks], whole.loop, whole.loop_start
    )
    assert ids(motion.put(pack, 0, copy, RIG)) == ids(pack)


def test_put_rests_an_emptied_track(pack):
    whole = rig_clip(pack, 0, RIG)
    assert whole is not None
    whole.tracks[0] = whole.tracks[2] = Track()
    out = motion.put(pack, 0, whole, RIG)
    body, head = out.streams[0][0], out.streams[2][0]
    assert body is not None and head is not None
    assert body.tracks[0] == motion.rest(10) and head.tracks[0] == motion.rest(10)
    assert body.tracks[1] == whole.tracks[1]
    held = motion.put(pack, 1, Clip([Track()] * 5, 1, 5.0), RIG).streams[0][1]
    assert held is not None and held.tracks[0] == motion.rest(2), "an empty clip spans 2 frames"


def test_put_refuses(pack):
    whole = rig_clip(pack, 1, RIG)
    assert whole is not None
    whole.tracks[2] = track(*ROT)
    with pytest.raises(ValueError, match=r"joints \[2\] are keyed, but their part does not play"):
        motion.put(pack, 1, whole, RIG)
    wide = Skeleton([*RIG.bones, Bone(stream=1)])
    keyed = Clip([*([Track()] * 5), track(*ROT)])
    with pytest.raises(ValueError, match="joint 5 is keyed, but its part's clip has 1 tracks"):
        motion.put(pack, 0, keyed, wide)


def _monster(path: Path) -> tuple[Skeleton, bytes] | None:
    try:
        entries = Pac.from_bytes(path.read_bytes()).entries
    except ValueError:
        return None
    if len(entries) <= ANIMATION or not Skeleton.sniff(entries[SKELETON]):
        return None
    if not fu.Anim.sniff(entries[ANIMATION]):
        return None
    return Skeleton.from_bytes(entries[SKELETON]), entries[ANIMATION]


def test_put_every_monster(mhfu_data):
    """Every slot of every model PAC with an in-game anim reads and writes back unchanged, through
    a copy as an editor hands it back: each part keeps its own clip object, so the pack's bytes
    come out the same."""
    pacs = slots = 0
    for path in sorted(mhfu_data.glob("file_*.bin")):
        found = _monster(path)
        if found is None:
            continue
        skeleton, raw = found
        pack = out = fu.Anim.from_bytes(raw)
        for slot in motion.filled(pack):
            whole = rig_clip(pack, slot, skeleton)
            if whole is None:
                continue
            copy = Clip(
                [Track(list(track.channels)) for track in whole.tracks],
                whole.loop,
                whole.loop_start,
            )
            out = motion.put(out, slot, copy, skeleton)
            assert ids(out)[slot] == ids(pack)[slot]
            slots += 1
        assert out.to_bytes() == raw, path.name
        pacs += 1
    assert (pacs, slots) == (101, 5014)
