# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a port's moves leave it standing, on a rig whose clips hold a limb at an angle."""

import math

import pytest
from mhfu_port import continuity, manifest
from mhfu_port.brain import posture
from mhfu_port.testing import skeleton
from mhp_formats.anim import Channel, Clip, Keyframe, Track, quantize

TEXT = """schema = 2
[port]
name = "bear"
host_species = 75
pac = "bear.bin"
replace = [77]
[source]
model = 5354
[clips.up]
slot = 1
[clips.low]
slot = 5
[clips.sinks]
slot = 6
[clips.halfway]
slot = 7
[moves.stay]
clip = "up"
[moves.duck]
clip = "sinks"
[moves.duck_short]
clip = "sinks"
stop = 2
[moves.duck_after]
clip = "up"
after = "duck"
[moves.unsure]
clip = "halfway"
[brain]
donor = 43
splice = "base_3"
entry = "base_0"
"""
POSTURE = "[brain.posture]\nquery = 0\nrests = [[1, 1], [0, 5]]\n"


def bends(*angles: tuple[int, float]) -> Clip:
    """A limb's angle at each clip frame given."""
    keys = [Keyframe(quantize("rot", math.radians(angle)), frame) for frame, angle in angles]
    return Clip([Track(), Track(), Track([Channel(0x008, keys)]), Track()])


@pytest.fixture
def rested(monkeypatch: pytest.MonkeyPatch):
    clips = {
        1: bends((0, 0), (10, 0)),
        5: bends((0, 90), (10, 90)),
        6: bends((0, 0), (20, 90)),
        7: bends((0, 45), (10, 45)),
    }
    poses = continuity.Poses(clips, skeleton())
    monkeypatch.setattr(continuity, "donor_poses", lambda *_: poses)
    return lambda text: posture.rests(manifest.loads(text), None)


def test_a_move_ends_in_the_rest_its_last_clip_ends_nearest(rested):
    stands, _ = rested(TEXT + POSTURE)
    assert {name: stands[name] for name in ("stay", "duck", "duck_short", "duck_after")} == {
        "stay": 0,
        "duck": 1,
        "duck_short": 0,
        "duck_after": 1,
    }


def test_an_end_between_two_rests_is_named(rested):
    _, (doubt,) = rested(TEXT + POSTURE)
    assert (doubt.level, doubt.code) == ("warning", "P3_POSTURE") and "(unsure)" in doubt.message


def test_without_a_posture_nothing_is_noted(rested):
    assert rested(TEXT) == ({}, [])
