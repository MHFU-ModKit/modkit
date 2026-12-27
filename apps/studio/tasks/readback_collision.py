# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`readback_collision.py STAGE LANE`: exit 0 when the last collision push reads back from the
running game of lane LANE with a climbable surface on a triangle it wrote."""

from __future__ import annotations

import json
import sys

from mhfu.files import Extracted
from mhfu.memory import Live
from mhfu.stage import StageOverlay, StageParams
from mhfu_map_edit import live
from mhp_formats.fu.stage import TRI_SIZE
from ppsspp_debug import Lane


def params_of(mem: Live, stage: int) -> StageParams:
    """The stage overlay's parameter object in the running game."""
    params = StageOverlay.read(Extracted.find(), stage).params
    if params is None:
        raise ValueError(f"st{stage:03d}'s overlay has no parameter object")
    return StageParams(mem, params.base)


def main(stage: int, lane: int) -> int:
    """Reads each triangle the last push wrote of `stage`; says what it found."""
    writes = json.loads(live.undo_path(stage).read_text(encoding="utf-8"))["undo"]
    triangles = [(addr, bytes.fromhex(new)) for addr, _, new in writes if len(new) == 2 * TRI_SIZE]
    with live.connect(Lane(lane).debuggers()[0]) as client:
        mem = Live(client)
        surfaces = [mem.u8(addr) for addr, _ in triangles]
        climbing = params_of(mem, stage).climb_ids()
        held = [mem.read(addr, TRI_SIZE) == data for addr, data in triangles]
    print(
        f"st{stage:03d}: {len(triangles)} triangles written, surfaces {surfaces},"
        f" climbing {climbing}"
    )
    return 0 if triangles and all(held) and set(surfaces) & set(climbing) else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
