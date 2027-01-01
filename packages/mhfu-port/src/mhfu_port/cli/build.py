# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port build` and `mhfu-port inject`: a manifest's model PAC and its clips and moves
modules, to files or to the game."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import codec, inject
from mhfu_ai_script import brainfile

from .. import data, donors, install, layout, lua_modules, manifest
from ..brain.report import brain_file, compile_brain, place_port, splice_report
from ..build import Built, build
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

    parser = sub.add_parser("inject", help="build a port and place it for the framework to serve")
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--dir",
        type=Path,
        help="inject directory (default: the memory stick's); the brain goes to brain/ beside it",
    )
    parser.add_argument(
        "--lib",
        type=Path,
        help="where the Lua modules go (default: the stick's mods/lib); the mod goes beside it",
    )
    parser.add_argument(
        "--report", type=Path, help="write the port's facts (mhfu.inject.PortFacts) as JSON here"
    )
    parser.add_argument(
        "--brain",
        type=Path,
        help="write the spliced [brain] here as a brain file (as `splice -o`), when the manifest "
        "has one; it holds code translated from the game: keep it out of a repo",
    )
    data.add_arguments(parser)
    install.add_arguments(parser)
    parser.set_defaults(run=run_inject)


def run_build(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = manifest.load(args.manifest)
    prepared = donors.of_port(port_manifest).prepared(port_manifest, games, say)
    built = build(prepared.manifest, games)
    out: Path = args.out or Path(port_manifest.port.pac)
    written = lua_modules.write(prepared, built, out.parent, games, say)
    out.write_bytes(built.pac)
    print(_said(out, written, built))
    return 0


def run_inject(args: argparse.Namespace) -> int:
    games = data.from_arguments(args)
    port_manifest = manifest.load(args.manifest)
    lib = args.lib or inject.memstick() / inject.MODS_SUBDIR / layout.LIB
    again = f"mhfu-port inject {args.manifest} --replace NAME"
    games.ready(port_manifest.source.game)
    choice = install.choice(args, port_manifest.port, lib.parent, again, games.mhfu)
    prepared = donors.of_port(port_manifest).prepared(port_manifest, games, say)
    port_manifest = prepared.manifest
    built = build(port_manifest, games)
    report, brain = None, None
    if port_manifest.brain is not None:
        report = splice_report(port_manifest, games)
        brain = compile_brain(report, port_manifest, games.mhfu)
    container = None if brain is None else brain.container
    made = lua_modules.texts(prepared, built, games, say, container)
    # everything is made: nothing above writes, so a failure leaves the stick as it was
    shipped = None if brain is None else (brain, _brain_dir(args.dir))
    written = place_port(shipped, port_manifest, made, lib)
    path = inject.write_inject_bytes(
        built.pac, port_manifest.port.host_frame, args.dir, name=port_manifest.port.pac
    )
    print(_said(Path(path), written, built))
    install.place(choice, lib)  # before the two files nobody plays
    if args.report is not None:
        port = port_manifest.port
        facts = inject.PortFacts(
            port.name,
            port.pac,
            port.host_species,
            (lib / inject.port_module(port.name, "moves")).is_file(),
        )
        args.report.write_text(codec.to_json(facts), encoding="utf-8")
    if report is not None and args.brain is not None:
        print(f"wrote {brainfile.save(brain_file(report, port_manifest), args.brain)}")
    return 0


def _brain_dir(inject_dir: Path | None) -> Path:
    """The brain directory beside the inject directory given, else the stick's."""
    if inject_dir is None:
        return inject.default_brain_dir()
    return inject_dir.resolve().parent / Path(inject.BRAIN_SUBDIR).name


def _said(pac: Path, written: list[Path], built: Built) -> str:
    modules = ", ".join(map(str, written)) or "the modules unchanged"
    return "\n".join([f"wrote {pac}, {modules}", *built.notes, built.summary.text()])
