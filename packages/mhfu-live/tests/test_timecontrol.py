# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Time control against a fake game that runs one frame to the seam per resume."""

import struct
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu import addresses
from mhfu.testing import RAM_BASE, RAM_SIZE
from mhfu_live import Session, timecontrol
from mhfu_live.session import USEC_WRAP
from mhfu_live.timecontrol import Checkpoints, Frames, pin_rng, step
from ppsspp_debug.testing import FakePPSSPP, ThreadedFake

FRAME_USEC = 33_367
"""Two vblanks: one game frame of emulated time."""
STREAMS = f"<{addresses.RNG_STATE.count}H"


class Game(FakePPSSPP):
    """Each resume runs one frame up to FRAME_SEAM: `usec` moves on and every random stream
    steps as the game's generator does. A savestate keeps the clock, and writes a file."""

    def __init__(self, usec: int = 0) -> None:
        super().__init__(base=RAM_BASE, size=RAM_SIZE, patched=True)
        self.usec = usec
        self.frames = 0
        self.halted = False
        """No frame ends: a resume runs on and never reaches the seam."""
        self.saved: dict[str, tuple[int, int]] = {}
        """Per state path: the clock and the pc."""

    def streams(self) -> tuple[int, ...]:
        return struct.unpack_from(STREAMS, self.memory, addresses.RNG_STATE - self.base)

    async def _resume(self, websocket, msg):
        was_stepping = self.stepping
        await super()._resume(websocket, msg)
        if not was_stepping or self.halted:
            return
        self.usec += FRAME_USEC
        self.frames += 1
        stepped = [176 * (stream or 1) % 65363 for stream in self.streams()]
        struct.pack_into(STREAMS, self.memory, addresses.RNG_STATE - self.base, *stepped)
        await self.execute(addresses.FRAME_SEAM)

    async def _evaluate(self, websocket, msg):
        if msg["expression"] != "usec":  # wait_for_game's probe
            return await super()._evaluate(websocket, msg)
        await self._reply(websocket, msg, uintValue=self.usec % USEC_WRAP, floatValue="0")

    async def _save_state(self, websocket, msg):
        self.saved[msg["path"]] = (self.usec, self.pc)
        Path(msg["path"]).write_bytes(b"state")
        await super()._save_state(websocket, msg)

    async def _load_state(self, websocket, msg):
        self.usec, self.pc = self.saved[msg["path"]]
        await super()._load_state(websocket, msg)


class Clock:
    """A client with only `evaluate("usec")`, off a running total."""

    def __init__(self, usec: int) -> None:
        self.usec = usec

    def evaluate(self, expression: str) -> int:
        return self.usec % USEC_WRAP


@pytest.fixture
def game():
    with ThreadedFake(Game()) as served:
        yield served.fake


@pytest.fixture
def live(game):
    with Session.attach(game.port, timeout=5) as session:
        yield session


def sample(session: Session, frames: Frames, count: int) -> list[tuple[int, ...]]:
    """The streams after each of `count` frames."""
    series = []
    for _ in range(count):
        frames.step()
        series.append(struct.unpack(STREAMS, session.client.read(addresses.RNG_STATE, 6)))
    return series


def test_step_runs_whole_frames(game, live):
    step(live, 0)  # from wherever the pause landed, to the seam, uncounted
    assert game.frames == 1
    start = live.emulated()
    step(live, 30)
    assert game.frames == 31
    assert live.emulated() - start == pytest.approx(30 * FRAME_USEC / 1e6)
    status = live.client.status()
    assert status.stepping and status.pc == addresses.FRAME_SEAM
    assert not game.breakpoints


def test_steps_from_the_seam_count_every_frame(game, live):
    with Frames(live) as frames:
        frames.step(2)
        frames.step(3)
    assert game.frames == 1 + 5
    with Frames(live) as frames:
        assert frames.at_seam()
        frames.step(4)
    assert game.frames == 1 + 5 + 4


def test_a_state_loaded_off_the_seam_realigns(game, live, tmp_path):
    off_seam = tmp_path / "off.ppst"
    live.client.pause()
    live.client.save_state(off_seam)
    with Frames(live) as frames:
        frames.step(3)
        live.client.load_state(off_seam)
        assert not frames.at_seam()
        frames.step(2)
    assert game.frames == 1 + 3 + 1 + 2


def test_step_refuses_negative_frames(live):
    with Frames(live) as frames, pytest.raises(ValueError, match="0 or more"):
        frames.step(-1)


def test_step_outside_its_block_raises(live):
    frames = Frames(live)
    with pytest.raises(RuntimeError, match="only while open"):
        frames.step(1)


def test_step_gives_up_when_no_frame_ends(game, live):
    game.halted = True
    with Frames(live, timeout=0.2) as frames, pytest.raises(TimeoutError):
        frames.step(1)


def test_emulated_runs_on_through_the_wrap(game, live):
    game.usec = USEC_WRAP - 2 * FRAME_USEC
    step(live, 0)
    before = live.emulated()
    step(live, 3)
    assert game.usec > USEC_WRAP
    assert live.emulated() - before == pytest.approx(3 * FRAME_USEC / 1e6)


@given(st.lists(st.integers(-(USEC_WRAP // 2) + 1, USEC_WRAP // 2 - 1), max_size=20))
def test_emulated_follows_any_step_under_half_a_wrap(moves):
    clock = Clock(USEC_WRAP - 5)
    session = Session(clock)  # type: ignore[arg-type]
    start = session.emulated()
    for move in moves:
        clock.usec += move
        assert session.emulated() - start == pytest.approx((clock.usec - (USEC_WRAP - 5)) / 1e6)


def test_checkpoints_keep_the_newest(game, live, tmp_path):
    checkpoints = Checkpoints(live, tmp_path, every=1.0, keep=2)
    saved = []
    with Frames(live) as frames:
        for _ in range(100):
            frames.step()
            if checkpoint := checkpoints.tick():
                saved.append(checkpoint.time)
    assert len(saved) == 4  # frame 1, then every 30 frames (1.001 s)
    assert [checkpoint.time for checkpoint in checkpoints.saved] == saved[-2:]
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "checkpoint-0003.ppst",
        "checkpoint-0004.ppst",
    ]


def test_rewind_replays_the_series_after_a_checkpoint(game, live, tmp_path):
    checkpoints = Checkpoints(live, tmp_path, every=60.0)
    with Frames(live) as frames:
        frames.step(10)
        checkpoint = checkpoints.save()
        first = sample(live, frames, 45)
        later = checkpoints.save()
        assert checkpoints.rewind(1.0) == checkpoint
        assert live.emulated() == pytest.approx(checkpoint.time)
        again = sample(live, frames, 45)
    assert again == first
    assert checkpoints.saved == [checkpoint] and not later.path.exists()


def test_rewind_needs_a_checkpoint_far_enough_back(live, tmp_path):
    checkpoints = Checkpoints(live, tmp_path, every=1.0)
    with pytest.raises(LookupError, match="none saved"):
        checkpoints.rewind(0.0)
    step(live, 0)
    checkpoints.save()
    with pytest.raises(LookupError, match="oldest is at"):
        checkpoints.rewind(5.0)


def test_clear_deletes_every_checkpoint(live, tmp_path):
    checkpoints = Checkpoints(live, tmp_path, every=1.0)
    checkpoints.save()
    checkpoints.clear()
    assert not checkpoints.saved and not list(tmp_path.iterdir())


@pytest.mark.parametrize(("every", "keep"), [(0.0, 3), (1.0, 0)])
def test_checkpoints_refuse_bad_settings(live, tmp_path, every, keep):
    with pytest.raises(ValueError, match="every must be over 0"):
        Checkpoints(live, tmp_path, every=every, keep=keep)


def test_pin_rng_seeds_every_stream(game, live):
    pin_rng(live, 7)
    assert game.streams() == (7,) * addresses.RNG_STATE.count


def test_a_seed_decides_the_series(live):
    def run(seed: int) -> list[tuple[int, ...]]:
        with Frames(live) as frames:
            frames.step(0)
            pin_rng(live, seed)
            return sample(live, frames, 20)

    assert run(1) == run(1) != run(2)


@pytest.mark.parametrize("seed", [0, timecontrol.RNG_SEEDS + 1])
def test_pin_rng_refuses_a_seed_off_the_cycle(live, seed):
    with pytest.raises(ValueError, match="seed must be"):
        pin_rng(live, seed)
