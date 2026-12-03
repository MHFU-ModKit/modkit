# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port build` and `mhfu-port inject`: a manifest's model PAC and its clips and moves
modules, to files or to the game."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import codec, inject

from .. import data, layout, lua_modules, manifest
from ..brain import own
from ..build import build
from .own import say

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "build", help="build a port's model PAC and its clips and moves modules"
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("-o", "--out", type=Path, help="default: the manifest's pac name, here")
    data.add_arguments(parser)
    parser.set_defaults(run=run_build)

    parser = sub.add_parser("inject", help="build a port and place it for the relocate inject")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--dir", type=Path, help="inject directory (default: the memory stick's)")
    parser.add_argument(
        "--lib", type=Path, help="where the Lua modules go (default: the stick's mods/lib)"
    )
    parser.add_argument(
        "--report", type=Path, help="write the port's facts (mhfu.inject.PortFacts) as JSON here"
    )
    data.add_arguments(parser)
    parser.set_defaults(run=run_inject)


def run_build(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = own.expanded(
        manifest.load(args.manifest), games, say
    )  # its jumps' lifted clips are built
    built = build(port_manifest, games)
    out: Path = args.out or Path(port_manifest.port.pac)
    written = lua_modules.write(port_manifest, built, out.parent, games, say)
    out.write_bytes(built.pac)
    print(f"wrote {out}, {_listed(written)}\n{built.summary.text()}")
    return 0


def run_inject(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = own.expanded(manifest.load(args.manifest), games, say)
    built = build(port_manifest, games)
    lib = args.lib or inject.memstick() / inject.MODS_SUBDIR / layout.LIB
    written = lua_modules.write(port_manifest, built, lib, games, say)
    host = port_manifest.port.host_frame
    path = inject.write_relocate_bytes(
        built.pac, host, args.dir, orig=games.mhfu.read(host), name=port_manifest.port.pac
    )
    if args.report is not None:
        port = port_manifest.port
        facts = inject.PortFacts(
            port.name,
            port.pac,
            port.host_species,
            list(port.replace),
            (lib / inject.port_module(port.name, "moves")).is_file(),
        )
        args.report.write_text(json.dumps(codec.encode(facts, defaults=True), indent=2) + "\n")
    print(f"wrote {path}, {_listed(written)}\n{built.summary.text()}")
    return 0


def _listed(written: list[Path]) -> str:
    return ", ".join(map(str, written)) or "the modules unchanged"
