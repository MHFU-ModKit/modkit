# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port build` and `mhfu-port inject`: a manifest's model PAC and its clips and moves
modules, to files or to the game."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import inject

from .. import data, layout, manifest, moves
from ..brain import charge, fatigue, own
from ..build import Built, build
from .own import say

if TYPE_CHECKING:
    from . import Subparsers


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
    data.add_arguments(parser)
    parser.set_defaults(run=run_inject)


def run_build(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = own.expanded(
        manifest.load(args.manifest), games, say
    )  # its jumps' lifted clips are built
    built = build(port_manifest, games)
    out: Path = args.out or Path(port_manifest.port.pac)
    written = modules(port_manifest, built, out.parent, games, say)
    out.write_bytes(built.pac)
    print(f"wrote {out}, {_listed(written)}\n{built.summary.text()}")
    return 0


def run_inject(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = own.expanded(manifest.load(args.manifest), games, say)
    built = build(port_manifest, games)
    lib = args.lib or inject.memstick() / inject.MODS_SUBDIR / layout.LIB
    written = modules(port_manifest, built, lib, games, say)
    host = port_manifest.port.host_frame
    path = inject.write_relocate_bytes(
        built.pac, host, args.dir, orig=games.mhfu.read(host), name=port_manifest.port.pac
    )
    print(f"wrote {path}, {_listed(written)}\n{built.summary.text()}")
    return 0


def _listed(written: list[Path]) -> str:
    return ", ".join(map(str, written)) or "the modules unchanged"


def modules(
    port_manifest: manifest.Manifest,
    built: Built,
    where: Path,
    games: data.Data,
    report: own.Report | None = None,
) -> list[Path]:
    """Write the port's clips, turns and moves modules into `where`, each whole and only when it
    changed, since the game re-runs a module that changed on disk; those written. `built` is of
    `port_manifest` as `own.expanded` leaves it: a build of the manifest before it lacks the lifted
    copies of jumps the moves play. The moves module carries the own moves `[brain.pairs]` derive (a
    no-op on an expanded `port_manifest`) and, with `[brain] fatigue` and `charge`, the stamina and
    charge tables (`fatigue.table`, `charge.table`), each finding of which goes to `report`. Raises
    `ManifestError` for a move the moves module cannot carry, before any is written."""
    port_manifest = own.expanded(port_manifest, games, report)
    stamina = fatigue.expanded(port_manifest, games, report)
    charging = charge.expanded(port_manifest, games, report)
    known = moves.records(games.mhfu, port_manifest.port.host_species)
    texts = {
        layout.module_name(port_manifest): layout.lua(port_manifest, built.layout),
        layout.turns_module_name(port_manifest): layout.turns_lua(port_manifest, built.layout),
        moves.module_name(port_manifest): moves.lua(
            port_manifest,
            built.layout,
            known,
            built.tip,
            None if stamina is None else stamina.module(),
            None if charging is None else charging.module(),
        ),
    }
    where.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in texts.items():
        path = where / name
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        out.append(path)
    return out
