# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a port stands after each of its own moves, for a donor whose script asks (`Brain.posture`):
the rest whose first pose the move's last clip ends nearest (`continuity`)."""

from __future__ import annotations

from mhfu.findings import Finding
from mhfu_ai_script.check import finding_at

from .. import continuity, sequence
from ..data import Data
from ..manifest import Clip, Manifest, Move

__all__ = ["rests"]


def rests(port_manifest: Manifest, data: Data) -> tuple[dict[str, int], list[Finding]]:
    """Per played own move the index in `Posture.rests` it ends in, and a warning for each clip end
    about as near to another rest; empty without a `[brain.posture]`."""
    brain_spec = port_manifest.brain
    if brain_spec is None or brain_spec.posture is None:
        return {}, []
    stands = [(clip, 0.0) for _, clip in brain_spec.posture.rests]
    poses = continuity.donor_poses(port_manifest, data)
    ends: dict[tuple[int, float], list[str]] = {}
    for name, move in port_manifest.moves.items():
        last = port_manifest.moves[sequence.chain(port_manifest, name)[-1]]
        if move.played and last.clip is not None:
            ends.setdefault(_end(port_manifest.clips[last.clip], last, poses), []).append(name)
    out: dict[str, int] = {}
    found = []
    for (clip, frame), names in ends.items():
        apart = [poses.apart((clip, frame), stand) for stand in stands]
        nearest, second = sorted(apart)[:2]
        out |= dict.fromkeys(names, apart.index(nearest))
        if second - nearest < continuity.GOOD:
            text = (
                f"clip {clip} ends at {frame:g} between two rests ({nearest:.0f} and {second:.0f} "
                f"degrees off): it is taken for clip {stands[apart.index(nearest)][0]}"
            )
            found.append(finding_at("warning", "P3_POSTURE", f"{text} ({', '.join(names)})"))
    return out, found


def _end(clip: Clip, move: Move, poses: continuity.Poses) -> tuple[int, float]:
    """The donor clip and its frame `move` leaves `clip` at."""
    start, frames = clip.cut or (0, poses.curves[clip.id].last_frame)
    return clip.id, float(start + (move.stop or frames))
