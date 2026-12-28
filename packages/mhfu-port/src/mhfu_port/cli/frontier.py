# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port frontier`: a Frontier monster's model and clips as an MHFU model PAC."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.files import Extracted, monster_pac
from mhp_formats.pac import Pac

from .. import frontier

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    """Add `frontier`."""
    parser = sub.add_parser(
        "frontier", help="a Frontier monster's model and clips as an MHFU model PAC"
    )
    parser.add_argument("folder", type=Path, help="one emNNN.pac, unpacked by ReFrontier")
    parser.add_argument(
        "--host", type=int, metavar="SPECIES", help="the species whose PAC it goes into"
    )
    parser.add_argument(
        "--glow", type=int, nargs="+", default=[], metavar="MESH", help="draw these additively"
    )
    parser.add_argument("-o", "--out", type=Path, help="without it, only list the meshes")
    parser.add_argument("--data", type=Path, help="extracted MHFU (default: $MHFU_DATA)")
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    monster = frontier.read(args.folder)
    if args.out is None:
        materials, images = monster.model.materials(), monster.model.textures()
        for index, mesh in enumerate(monster.model.meshes()):
            slots = {materials[material] for material in mesh.triangles}
            worn = sorted({images[slot] for slot in slots if slot is not None})
            triangle_count = sum(map(len, mesh.triangles.values()))
            print(f"mesh {index}: {triangle_count} triangles, textures {worn}")
        return 0
    if args.host is None:
        raise ValueError("--out needs --host")
    frame = Pac.from_bytes(Extracted.find(args.data).read(monster_pac(args.host)))
    converted = frontier.convert(monster, frame, args.glow)
    pac = converted.pac.to_bytes()
    args.out.write_bytes(pac)
    for clip in converted.left_out:
        print(f"left out: {clip}")
    for host_slots in converted.filled:
        print(f"the host's clip: {host_slots}")
    if converted.parks:
        print("another rig than the host's: its empty slots stay empty, and a move of the host")
        print("that plays one never ends")
    print(f"wrote {args.out}: {len(pac)} bytes, {converted.clips} clips")
    return 0
