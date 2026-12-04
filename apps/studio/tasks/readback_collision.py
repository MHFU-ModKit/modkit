# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`readback_collision.py STAGE LANE`: exit 0 when the last collision push reads back from the
running game of lane LANE with a climbable material (9 or 10) on a triangle it wrote."""

from __future__ import annotations

import json
import sys

from mhfu.memory import Live
from mhfu_map_edit import live
from mhp_formats.fu.stage import TRI_SIZE
from ppsspp_debug import Lane

CLIMB = (9, 10)
MATERIAL_AT = 1
"""The material is the second byte of a triangle's first word."""


def main(stage: int, lane: int) -> int:
    """Reads each triangle the last push wrote of `stage`; says what it found."""
    writes = json.loads(live.undo_path(stage).read_text(encoding="utf-8"))["undo"]
    triangles = [(addr, bytes.fromhex(new)) for addr, _, new in writes if len(new) == 2 * TRI_SIZE]
    with live.connect(Lane(lane).debuggers()[0]) as client:
        mem = Live(client)
        materials = [mem.read(addr, TRI_SIZE)[MATERIAL_AT] for addr, _ in triangles]
        held = [mem.read(addr, TRI_SIZE) == data for addr, data in triangles]
    print(f"st{stage:03d}: {len(triangles)} triangles written, materials {materials}")
    return 0 if triangles and all(held) and any(each in CLIMB for each in materials) else 1


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
