# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace

from mhfu.monster_frames import Frame, legs, read_frames, write_frames

START = Frame(0.0, 1, 2, 100.0, 5.0, 0.0, 0x4000, 0, 0, 0.0, 2.0, 20, 0.9)


def frame(offset: float, z: float, clip: float, entry: int = 20, **fields) -> Frame:
    return replace(START, time=offset, z=z, clip=clip, entry=entry, **fields)


FRAMES = [
    frame(0, 0, 0),
    frame(1, 30, 2),
    frame(2, 70, 4),
    frame(3, 70, 0),
    frame(4, 70, 2, entry=21, walls=1),
]


def test_legs_cut_on_entry_and_restart():
    found = legs(FRAMES)
    assert [(leg.entry, len(leg.frames)) for leg in found] == [(20, 3), (20, 1), (21, 1)]


def test_leg_path_turn_and_first_wall():
    first, _, last = legs(FRAMES)
    assert first.path == 70.0 and first.turn == 0 and first.wall is None
    assert last.wall is FRAMES[-1]
    turned = legs(
        [START, replace(START, time=1.0, yaw=0x3000), replace(START, time=2.0, yaw=0x7FFF)]
    )
    assert turned[0].turn == 0x7FFF - 0x4000


def test_frames_round_trip_through_csv(tmp_path):
    path = tmp_path / "frames.csv"
    write_frames(FRAMES, path)
    assert path.read_text().splitlines()[0].startswith("t,main,sub")
    assert read_frames(path) == FRAMES
