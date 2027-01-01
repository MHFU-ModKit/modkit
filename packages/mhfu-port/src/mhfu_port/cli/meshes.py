# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port meshes`: what a donor's model is made of, before it has a port file."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from .. import data, donors
from ..manifest import Source

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    """Adds `mhfu-port meshes`."""
    parser = sub.add_parser(
        "meshes", help="list a donor's meshes, as [build] glow numbers them: it needs no port file"
    )
    parser.add_argument("model", type=int, help="the number [source] model takes")
    parser.add_argument("--game", choices=donors.GAMES, default=Source.game)
    data.add_arguments(parser)
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    source = Source(args.model, args.game)
    monster = donors.named(args.game).read(source, data.from_arguments(args))
    for index, (triangle_count, textures) in enumerate(monster.meshes()):
        print(f"mesh {index}: {triangle_count} triangles, textures {textures}")
    return 0
