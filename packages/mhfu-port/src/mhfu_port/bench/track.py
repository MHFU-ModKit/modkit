# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a monster did in one move, a row an AI frame, in the same terms for both games."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from ..volumes import Floats

__all__ = ["Track"]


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
    """Per frame, the volumes that hit, as `mhfu_port.volumes` rows."""
    end: int
    """The first frame that is no longer the move."""

    def __len__(self) -> int:
        """The frames watched."""
        return len(self.clip)
