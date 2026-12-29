# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a monster did in one move, a row an AI frame, in the same terms for both games."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from ..volumes import Floats

__all__ = ["Launch", "Track"]


@dataclass(frozen=True, eq=False)
class Launch:
    """Something the monster sent off that hits on its own way, in the terms of its `Track`."""

    start: int
    """The frame it is first there."""
    path: Floats
    """(frames, 3): where it is from then on."""
    waits: int = field(default=0, kw_only=True)
    """How many frames it does not hit yet: MHFU has it at the bone in them, wherever it starts."""
    hits: tuple[Floats, ...]
    """Its volumes, `Track.hits` rows, in each frame it can hit."""


@dataclass(frozen=True, eq=False)
class Track:
    """One move from one situation, in world units from where the monster stood, facing +z."""

    clip: NDArray[np.int64]
    """The donor clip whose pose a frame shows; -1 for none of the donor's."""
    phase: Floats
    """The frame of that clip."""
    joints: Floats
    """(frames, joints, 3): the donor's bones in one order for both games, the root first."""
    hits: tuple[Floats, ...]
    """Per frame, the volumes on the monster that hit, as `mhfu_port.volumes` rows."""
    end: int
    """The first frame that is no longer the move."""
    launches: tuple[Launch, ...] = ()
    """In the order they start."""

    def __len__(self) -> int:
        """The frames watched."""
        return len(self.clip)
