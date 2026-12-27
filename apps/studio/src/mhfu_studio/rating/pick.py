# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The clips of a rated port a person rates to check the judges: four played most in the live
runs, four judged lowest, four at random.

    card, picks = pick_port(Path("ports/zinogre.toml"), Path("workspace/ratings"))
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mhfu_live.scenario.run import built_port
from mhfu_port import manifest as manifest_module
from mhfu_port.rating.model import ClipScore, Scorecard, load_scorecard

from mhfu_studio.rating import live, rate

__all__ = ["PER_REASON", "Pick", "pick", "pick_port"]

PER_REASON = 4
Reason = Literal["played", "lowest", "random"]


@dataclass(frozen=True)
class Pick:
    """A picked clip and why."""

    clip: ClipScore
    reason: Reason


def pick(card: Scorecard, played: Mapping[int, int]) -> list[Pick]:
    """`PER_REASON` clips for each reason, none twice; `played` is the samples per slot. Equal
    scores go by the lower silhouette IoU; the random ones are the same for the same build."""
    render = next(part for part in card.parts if part.name == "render")
    left = [clip for clip in render.clips if clip.slot is not None and clip.score is not None]
    picks: list[Pick] = []

    def take(reason: Reason, order: Iterable[ClipScore]) -> None:
        for clip in list(order)[:PER_REASON]:
            left.remove(clip)
            picks.append(Pick(clip, reason))

    seen = [clip for clip in left if played.get(clip.slot or 0)]
    take("played", sorted(seen, key=lambda clip: -played[clip.slot or 0]))
    take(
        "lowest", sorted(left, key=lambda clip: (clip.score, 1.0 if clip.iou is None else clip.iou))
    )
    take("random", random.Random(card.build.id).sample(left, min(PER_REASON, len(left))))
    return picks


def pick_port(manifest_path: Path, out: Path) -> tuple[Scorecard, list[Pick]]:
    """The card of the port as it is built now, filed under `out`, and its picks."""
    port = rate.filed(manifest_path, manifest_module.load(manifest_path), out, built_port)
    card = load_scorecard(port.directory / rate.CARD)
    fights = live.runs_under(port.directory / rate.LIVE_DIR / Path(live.FIGHTS).stem)
    return card, pick(card, live.played(list(fights.values()), port.pac))
