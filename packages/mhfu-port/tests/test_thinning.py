# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from itertools import accumulate

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from mhfu import checkout
from mhfu_port import build, fk, manifest, motion, thinning
from mhfu_port.model import ANIMATION, SKELETON
from mhp_formats import fu
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

SIZE_X, ROT_X, LOC_X = 0x001, 0x008, 0x040
S16 = st.integers(-0x8000, 0x7FFF)
SMALL = st.integers(-30, 30)
WORDS = st.one_of(SMALL, S16)
PORTS = checkout.ports()
DRIFT = 3.0
"""World units a joint of a thinned clip may sit from where the full clip puts it: not visible."""


@st.composite
def rough(draw: st.DrawFn) -> list[Keyframe]:
    frames = accumulate(draw(st.lists(st.integers(1, 12), min_size=1, max_size=20)), initial=0)
    return [Keyframe(draw(WORDS), frame, draw(WORDS), draw(WORDS)) for frame in frames]


@st.composite
def smooth(draw: st.DrawFn) -> list[Keyframe]:
    """A wave keyed densely, as donors key: most of its keys can go."""
    height, length, step = (
        draw(st.integers(1, 9000)),
        draw(st.integers(12, 90)),
        draw(st.integers(1, 3)),
    )
    phase = 2 * np.pi * np.arange(0, 60, step) / length
    slopes = np.rint(height * 2 * np.pi / length * np.cos(phase)).astype(int)
    values = np.rint(height * np.sin(phase)).astype(int)
    return [
        Keyframe(int(value), index * step, int(slope), int(slope))
        for index, (value, slope) in enumerate(zip(values, slopes, strict=True))
    ]


def only(keys: list[Keyframe], bit: int = ROT_X) -> fu.Anim:
    return fu.Anim([[Clip([Track([Channel(bit, keys)])])]])


def thinned(keys: list[Keyframe], bit: int = ROT_X) -> list[Keyframe]:
    clip = thinning.thin(only(keys, bit)).streams[0][0]
    assert clip is not None
    return clip.tracks[0].channels[0].keyframes


def line(length: int) -> list[Keyframe]:
    return [Keyframe(10 * frame, frame, 10, 10) for frame in range(length)]


@settings(deadline=None, max_examples=200)
@given(keys=st.one_of(rough(), smooth()))
@example(keys=line(30))
@example(keys=[Keyframe(-0x8000, 0, 0, 0x7FFF), Keyframe(0x7FFF, 1, -0x8000, 0), Keyframe(0, 2)])
def test_the_curve_stays(keys):
    out = thinned(keys)
    times = np.arange(keys[-1].frame * 4 + 1) / 4
    assert np.abs(motion.values_at(out, times) - motion.values_at(keys, times)).max() < (
        thinning.TOLERANCE + 1e-5
    )
    assert len(out) <= len(keys)
    assert (out[0].value, out[0].frame) == (keys[0].value, keys[0].frame)
    assert out[-1].frame == keys[-1].frame and out[-1].value == keys[-1].value
    assert (out[0].ease_in, out[-1].ease_out) == (keys[0].ease_in, keys[-1].ease_out)
    assert thinned(keys) == out


def test_a_wave_loses_keys():
    keys = [
        Keyframe(round(1000 * np.sin(frame / 10)), frame, *[round(100 * np.cos(frame / 10))] * 2)
        for frame in range(61)
    ]
    assert len(thinned(keys)) < 20


def test_a_line_keeps_its_ends():
    assert [key.frame for key in thinned(line(30))] == [0, 29]


@pytest.mark.parametrize(
    "keys",
    [
        [Keyframe(3, 0)],
        [Keyframe(3, 0), Keyframe(9, 4)],
        [Keyframe(0, 0), Keyframe(0, 5), Keyframe(0, 5), Keyframe(0, 9)],
        [Keyframe(0, 0), Keyframe(9, 8), Keyframe(9, 4), Keyframe(0, 12)],
    ],
)
def test_left_alone(keys):
    assert thinned(keys) == keys


def test_a_size_is_not_approximated():
    keys = [Keyframe(16, 0), Keyframe(17, 5), Keyframe(16, 10)]
    assert thinned(keys, SIZE_X) == keys
    assert thinned(keys, LOC_X) == [keys[0], keys[-1]]


def test_a_constant_keeps_one_key_and_the_clip_its_length():
    still = [Keyframe(5, frame) for frame in (0, 10, 40)]
    moving = [Keyframe(0, 0), Keyframe(100, 20)]

    def tracks(*channel_keys: list[Keyframe]) -> list[list[Keyframe]]:
        anim = fu.Anim([[Clip([Track([Channel(ROT_X, keys)]) for keys in channel_keys], 1, 4.0)]])
        clip = thinning.thin(anim).streams[0][0]
        assert clip is not None and (clip.loop, clip.loop_start) == (1, 4.0)
        assert motion.frames(clip) == motion.frames(anim.streams[0][0])
        return [track.channels[0].keyframes for track in clip.tracks]

    assert tracks(still, still, moving) == [[still[0], still[-1]], [still[0]], moving]
    longer = [Keyframe(0, 0), Keyframe(100, 40)]
    assert tracks(still, longer) == [[still[0]], longer]


def test_shared_stays_shared_and_kept_stays_as_it_is():
    mine, theirs = (Clip([Track([Channel(ROT_X, line(9))])]) for _ in range(2))
    out = thinning.thin(fu.Anim([[mine, mine, theirs, None]]), keep=fu.Anim([[theirs]]))
    first, second, third, empty = out.streams[0]
    assert first is second and first is not mine and third is theirs and empty is None
    assert len(mine.tracks[0].channels[0].keyframes) == 9


@pytest.mark.parametrize("name", ["brute_tigrex", "zinogre"])
def test_a_port_moves_as_before(data, monkeypatch, name):
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    after = Pac.from_bytes(build.build(port_manifest, data).pac)
    monkeypatch.setattr(build.thinning, "thin", lambda anim, keep=None: anim)
    before = Pac.from_bytes(build.build(port_manifest, data).pac)
    skeleton = Skeleton.from_bytes(before.entries[SKELETON])
    rig = fk.Rig.from_skeleton(skeleton)
    old = fu.Anim.from_bytes(before.entries[ANIMATION])
    new = fu.Anim.from_bytes(after.entries[ANIMATION])
    assert len(after.entries[ANIMATION]) < len(before.entries[ANIMATION])
    assert motion.filled(new) == motion.filled(old)
    for entry in motion.filled(old):
        full, few = fk.rig_clip(old, entry, skeleton), fk.rig_clip(new, entry, skeleton)
        if full is None:
            continue
        assert few is not None and motion.frames(few) == motion.frames(full)
        times = np.arange(motion.frames(full) * 4 + 1) / 4
        was = rig.world(*fk.Curves(full, rig).pose(times))[..., :3, 3]
        now = rig.world(*fk.Curves(few, rig).pose(times))[..., :3, 3]
        assert np.linalg.norm(was - now, axis=-1).max() <= DRIFT, entry
