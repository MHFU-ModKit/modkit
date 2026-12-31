# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port frontier`: a Frontier monster's model and clips as an MHFU model PAC, and with a port
file the modules of its moves and hits."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import inject
from mhfu.files import Extracted, monster_pac
from mhp_formats.pac import Pac

from .. import frontier, frontier_port, install, manifest, projectiles
from ..brain.frontier import find
from .splice import compile_brain, frontier_report, place_port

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
    parser.add_argument(
        "--port",
        type=Path,
        metavar="TOML",
        help="its port file, for the host, the glow and the modules, written beside --out",
    )
    parser.add_argument(
        "--client", type=Path, help="Frontier's PC client, unpacked (default: in $MHFZ_DATA)"
    )
    parser.add_argument(
        "--enemies", type=Path, help="its mhfemd.bin, unpacked by ReFrontier, for --port"
    )
    parser.add_argument("--data", type=Path, help="extracted MHFU (default: $MHFU_DATA)")
    install.add_arguments(parser)
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    monster = frontier.read(args.folder)
    if args.out is None:
        if args.replace or args.no_mod:
            raise ValueError("--replace and --no-mod go with --out")
        materials, images = monster.model.materials(), monster.model.textures()
        for index, mesh in enumerate(monster.model.meshes()):
            slots = {materials[material] for material in mesh.triangles}
            worn = sorted({images[slot] for slot in slots if slot is not None})
            triangle_count = sum(map(len, mesh.triangles.values()))
            print(f"mesh {index}: {triangle_count} triangles, textures {worn}")
        return 0
    port = None if args.port is None else manifest.load(args.port)
    if port is not None and (args.host is not None or args.glow):
        raise ValueError("--port says the host and the glow: no --host or --glow beside it")
    host = args.host if port is None else port.port.host_species
    if host is None:
        raise ValueError("--out needs --port or --host")
    if port is None and (args.replace or args.no_mod):
        raise ValueError("--replace and --no-mod go with --port")
    again = "run this mhfu-port frontier command with --replace NAME"
    game = Extracted.find(args.data)
    choice = None
    if port is not None:
        choice = install.choice(args, port.port, args.out.parent, again, game)
    frame = Pac.from_bytes(game.read(monster_pac(host)))
    glow = args.glow if port is None else port.build.glow or []
    effect_meshes = {} if port is None else port.effect_meshes
    sizes = {} if port is None else projectiles.drawn(port)
    flying = {} if port is None else projectiles.flying(port)
    converted = frontier.convert(monster, frame, glow, effect_meshes, sizes, flying)
    if port is not None:
        if args.enemies is None:
            raise ValueError("--port needs --enemies")
        client = find(args.client)
    pac = converted.pac.to_bytes()
    brain, made = None, {}
    if port is not None:
        if port.brain is not None:
            brain = compile_brain(frontier_report(port, game, client), port, game)
        container = None if brain is None else brain.container
        made = frontier_port.texts(port, converted, game, client, args.enemies, container)
    # everything is made: the model last
    if port is not None:
        shipped = None if brain is None else (brain, args.out.parent)
        for path in place_port(shipped, port, made, args.out.parent):
            print(f"wrote {path}")
    args.out.write_bytes(pac)
    for clip in converted.left_out:
        print(f"left out: {clip}")
    for host_slots in converted.filled:
        print(f"the host's clip: {host_slots}")
    if converted.parks:
        print("another rig than the host's: its empty slots stay empty, and a move of the host")
        print("that plays one never ends")
    print(f"wrote {args.out}: {len(pac)} bytes, {converted.clips} clips")
    if port is not None:
        install.place(choice, args.out.parent)
        mod = "" if choice is None else f"{inject.port_mod_name(port.port.name)} in mods/, "
        print(
            f"on the stick: {mod}the other .lua files in mods/lib/, the .mhai in brain/ and the "
            f"PAC in inject/ as {port.port.pac}"
        )
    return 0
