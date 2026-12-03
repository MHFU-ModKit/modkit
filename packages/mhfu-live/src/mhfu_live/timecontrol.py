# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Time control over the debugger: whole game frames, checkpoints to rewind to, and the game's
random streams. Times are emulated seconds (`Session.emulated`).

    with Frames(session) as frames:      # stops at FRAME_SEAM, between two frames
        pin_rng(session, 7)
        for _ in range(150):
            frames.step(6)               # 0.2 s; reads and writes here land frame-exactly
            ...
    session.client.resume()

A state already holds the random streams as saved, and PPSSPP replays it the same way every
time; what varies between runs is when the harness's writes and presses land, so stepping, not
the seed, makes a run repeat. The seed varies a run on purpose.
"""

from __future__ import annotations

import os
import struct
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from mhfu import addresses
from ppsspp_debug import Hit, SyncStream

from mhfu_live.session import Session

__all__ = ["RNG_SEEDS", "STEP_TIMEOUT", "Checkpoint", "Checkpoints", "Frames", "pin_rng", "step"]

STEP_TIMEOUT = 5.0
"""Wall seconds one game frame may take before a step gives up."""
RNG_SEEDS = 65362
"""Seeds `pin_rng` takes, 1..RNG_SEEDS: the generator's states (it works modulo 65363)."""


class Frames:
    """A stopping breakpoint at FRAME_SEAM while open; `step` runs whole game frames.

    Opening stops the CPU, so no frame passes between the open and the first step, and while
    open only `step` runs it; a state loaded meanwhile is fine. Closing leaves the CPU where it
    is, stopped at the seam after a step.
    """

    def __init__(self, session: Session, *, timeout: float = STEP_TIMEOUT) -> None:
        self.session = session
        self.timeout = timeout
        self._stack = ExitStack()
        self._hits: SyncStream[Hit] | None = None

    def __enter__(self) -> Frames:
        self.session.client.pause()
        self._hits = self._stack.enter_context(self.session.client.breakpoint(addresses.FRAME_SEAM))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._hits = None
        self._stack.close()

    def at_seam(self) -> bool:
        """Stopped at the seam, so the next step counts from a frame's start."""
        status = self.session.client.status()
        return status.stepping and status.pc == addresses.FRAME_SEAM

    def step(self, frames: int = 1) -> None:
        """Run `frames` frames and stop at the seam; off the seam, first run to it, uncounted."""
        if frames < 0:
            raise ValueError(f"frames must be 0 or more, not {frames}")
        if self._hits is None:
            raise RuntimeError("Frames steps only while open")
        for _ in range(frames + (not self.at_seam())):
            self.session.client.resume()
            self._hits.next(timeout=self.timeout)


def step(session: Session, frames: int) -> None:
    """Run `frames` game frames and leave the CPU stopped at the seam (see `Frames`)."""
    with Frames(session) as stepper:
        stepper.step(frames)


@dataclass(frozen=True)
class Checkpoint:
    """A savestate and the emulated second it was saved at."""

    time: float
    path: Path


class Checkpoints:
    """Savestates in `directory` every `every` emulated seconds, the newest `keep` of them.

    `directory` must be the same place for this process and the emulator (a lane, not docker).
    Call `tick` from the run's loop, at seam stops for a frame-exact run.
    """

    def __init__(
        self, session: Session, directory: str | os.PathLike[str], *, every: float, keep: int = 3
    ) -> None:
        if every <= 0 or keep < 1:
            raise ValueError(f"every must be over 0 and keep at least 1, not {every} and {keep}")
        self.session = session
        self.directory = Path(directory)
        self.every = every
        self.keep = keep
        self.saved: list[Checkpoint] = []
        """Oldest first."""
        self._count = 0

    def tick(self) -> Checkpoint | None:
        """Save one when `every` seconds have passed since the last; the one saved."""
        now = self.session.emulated()
        if self.saved and now - self.saved[-1].time < self.every:
            return None
        return self.save(now)

    def save(self, now: float | None = None) -> Checkpoint:
        """Save one now; the oldest past `keep` is deleted."""
        now = self.session.emulated() if now is None else now
        self.directory.mkdir(parents=True, exist_ok=True)
        self._count += 1
        checkpoint = Checkpoint(now, self.directory / f"checkpoint-{self._count:04d}.ppst")
        self.session.client.save_state(checkpoint.path)
        self.saved.append(checkpoint)
        while len(self.saved) > self.keep:
            self.saved.pop(0).path.unlink(missing_ok=True)
        return checkpoint

    def rewind(self, seconds: float) -> Checkpoint:
        """Load the newest checkpoint at least `seconds` back; the newer ones are deleted."""
        target = self.session.emulated() - seconds
        earlier = [checkpoint for checkpoint in self.saved if checkpoint.time <= target]
        if not earlier:
            raise LookupError(f"no checkpoint {seconds:g} s back; the oldest is {self._oldest()}")
        checkpoint = earlier[-1]
        self.session.client.load_state(checkpoint.path)
        self.session.emulated()  # the clock goes back with the load
        for later in self.saved[len(earlier) :]:
            later.path.unlink(missing_ok=True)
        del self.saved[len(earlier) :]
        return checkpoint

    def clear(self) -> None:
        """Delete every checkpoint."""
        for checkpoint in self.saved:
            checkpoint.path.unlink(missing_ok=True)
        self.saved.clear()

    def _oldest(self) -> str:
        return f"at {self.saved[0].time:.3f} s" if self.saved else "none saved"


def pin_rng(session: Session, seed: int) -> None:
    """Set every random stream (RNG_STATE) to `seed`; from a seam stop, the next frame draws it."""
    if not 1 <= seed <= RNG_SEEDS:
        raise ValueError(f"seed must be 1..{RNG_SEEDS}, not {seed}")
    count = addresses.RNG_STATE.count or 1
    session.client.write(addresses.RNG_STATE, struct.pack(f"<{count}H", *[seed] * count))
