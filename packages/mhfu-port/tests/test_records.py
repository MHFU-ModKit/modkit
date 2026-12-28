# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port import records
from mhp_formats.anim import Clip, Track, channel_kind
from mhp_formats.detect import detect
from mhp_formats.p3rd.anim import Anim
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

# a hip (1) forking into a front (2..) and a rear (5..) branch
FORKED = [-1, 0, 1, 2, 3, 1, 5]


def test_record_to_bone():
    assert records.record_to_bone(4, 8, 1, {2, 4}) == {0: 1, 1: 3, 2: 5, 3: 6}
    assert records.record_to_bone(9, 5, 2, ()) == {0: 2, 1: 3, 2: 4}
    assert records.bone_to_record(3, 8, 0, {1}) == {0: 0, 2: 1, 3: 2}


def rig(*names: str, tip: int = 0) -> Skeleton:
    body = [Bone(index - 1, name=name.encode()) for index, name in enumerate(names)]
    return Skeleton(body + [Bone(-1, name=b"NULL_T")] * tip)


def test_driven():
    assert records.driven(rig("NULL", "COG", "OP-04", "BD-00", "OP-05", tip=1)) == [0, 1, 3]


def test_for_moveset():
    clips = [None, Clip(tracks=[Track()] * 3)]
    named = rig("NULL", "OP-00", "COG", "BD-00", tip=1)
    assert records.for_moveset(clips, named) == {0: 0, 2: 1, 3: 2}
    more = rig("NULL", "COG", "CL-00", "BD-00")
    with pytest.raises(records.Unmapped, match="3 records, the rig 4 bones"):
        records.for_moveset(clips, more)
    assert records.for_moveset(clips, more, skip=[2]) == {0: 0, 1: 1, 3: 2}


def test_fork():
    assert records.body_fork(FORKED) == 1
    assert records.body_fork([-1, 0, 1]) == 0
    assert records.loc_below_fork(FORKED, [0, 1]) == []
    assert records.loc_below_fork(FORKED, [1, 2, 6, -1]) == [2, 6]


@pytest.mark.parametrize(
    ("model", "records_", "driven"), [(5248, 43, 43), (5339, 37, 46), (5354, 31, 31)]
)
def test_donor(data, model, records_, driven):
    """Every record maps to a bone, the driven range is the donor's animated count, and every
    location record lands at or above the fork."""
    entries = Pac.from_bytes(data.p3rd.read(model)).entries
    skeleton = next(Skeleton.from_bytes(entry) for entry in entries if detect(entry) is Skeleton)
    clips = [clip for clip in Anim.from_bytes(data.p3rd.read(model + 2)).streams[0] if clip]
    assert {len(clip.tracks) for clip in clips} == {records_}
    bones = records.for_moveset(clips, skeleton)
    mapping = {record: bone for bone, record in bones.items()}
    assert len(mapping) == records_
    assert max(mapping.values()) + 1 == driven
    loc = {
        mapping[record]
        for clip in clips
        for record, track in enumerate(clip.tracks)
        if any((channel_kind(channel.bit) or ("",))[0] == "loc" for channel in track.channels)
    }
    assert loc
    assert records.loc_below_fork([bone.parent for bone in skeleton.bones], loc) == []
