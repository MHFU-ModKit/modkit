# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu script`: a big monster's AI script, disassembled from its overlay.

    mhfu script 75                  # every routine of map type 0's header
    mhfu script 75 --variant 5      # another map type's
    mhfu script 75 --routine ADDR   # one routine, flow-followed from its address
    mhfu script 75 --stats          # counts by kind and opcode, enter pairs, conditions
    mhfu script 75 --vars           # which script variables are free to use, and who keeps the rest
    mhfu script 75 --json           # the same as data
    mhfu script 75 --row 76         # a sibling species the overlay serves
    mhfu script 75 --source -o F    # the species row as source text, to a file
    mhfu script 75 --check F        # F edited: parse, resolve and vet it, a line per finding
    mhfu script 75 --build F -o OUT # the same, then the image to OUT: --base ADDR, --map MAP
    mhfu script 75 --doc F          # a brain file's edits to the row: findings, id, worst run
    mhfu script 75 --doc F --source # the program they build, as source text
    mhfu script 75 --doc F --vars   # the same survey of that program
    mhfu script --all               # one coverage line per big-monster overlay

The coverage line counts routines, instructions, opcodes the game has no case for and routines
that do not end cleanly; the exit status is 1 if any is not zero, or for --check and --build if a
finding is an error, which also stops --build.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.cli import arguments
from mhfu.files import EM_SPECIES, Extracted, em_label
from mhfu.findings import Finding

import mhfu_ai_script as script
from mhfu_ai_script import (
    brainfile,
    build,
    combat,
    combat_edit,
    combat_model,
    combat_text,
    gamewords,
)
from mhfu_ai_script.check import node_of
from mhfu_ai_script.parse import ParseError
from mhfu_ai_script.vars import Var

__all__ = ["register", "report", "vet"]

if TYPE_CHECKING:
    from mhfu.cli import Subparsers


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("script", help="a big monster's AI script, disassembled")
    parser.add_argument("species", nargs="?", type=arguments.species, help="em overlay (em75, 75)")
    parser.add_argument("--variant", type=int, default=0, help="map type, 0 to 16 (default 0)")
    parser.add_argument(
        "--row", type=int, help="species row of a sibling the overlay serves (em75: 76)"
    )
    parser.add_argument(
        "--routine", type=arguments.address, metavar="ADDR", help="only this routine"
    )
    parser.add_argument("--stats", action="store_true", help="counts instead of the listing")
    parser.add_argument(
        "--vars", action="store_true", help="the script variables: free, or who keeps each"
    )
    parser.add_argument("--json", action="store_true", help="data instead of text")
    parser.add_argument(
        "--table",
        nargs="?",
        const="fight",
        choices=("fight", "all"),
        help="the fight as combat sheets; all: every group",
    )
    parser.add_argument(
        "--source",
        action="store_true",
        help="the row as source text (a game listing: keep it out of repos)",
    )
    parser.add_argument("--check", type=Path, metavar="FILE", help="vet the edited source FILE")
    parser.add_argument(
        "--build", type=Path, metavar="FILE", help="assemble the edited source to -o"
    )
    parser.add_argument(
        "--doc", type=Path, metavar="FILE", help="vet the edits of the brain file FILE"
    )
    parser.add_argument(
        "--base", type=arguments.address, metavar="ADDR", help="--build: place it at ADDR"
    )
    parser.add_argument(
        "--map", type=Path, metavar="MAP", help="--build: write where things landed"
    )
    parser.add_argument("-o", "--out", type=Path, metavar="FILE", help="write the output to FILE")
    parser.add_argument("--all", action="store_true", help="one coverage line per overlay")
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    game = Extracted.find(args.data)
    if args.all:
        return coverage(game, args.json)
    if args.table:
        return table(game, args)
    if args.doc:
        return from_doc(game, args)
    if args.species is None:
        raise ValueError("name an em overlay (75, em75), or pass --all")
    scripts = script.Scripts(game, args.species)
    if args.check or args.build:
        return edited(scripts, args)
    if args.vars:
        emit(
            vars_text(
                script.vars.survey(script.lift.lift(scripts, args.row), scripts.ovl), args.json
            ),
            args.out,
        )
        return 0
    if args.source:
        lines = script.source.render(script.lift.lift(scripts, args.row))
        emit("\n".join(line.text for line in lines), args.out)
        return 0
    listing = scripts.disassemble(args.variant, args.row)
    only: list[int] | None = None
    if args.routine is not None:
        only = [args.routine]
        if args.routine not in listing.routines:
            listing = replace(
                listing, routines={args.routine: script.decode(scripts.read, args.routine)}
            )
    if args.stats:
        stats = listing.stats(only)
        emit(json.dumps(stats.as_dict(), indent=1) if args.json else stats_text(stats), args.out)
    elif args.json:
        emit(json.dumps(listing.to_dict(only), indent=1), args.out)
    else:
        emit(listing.text(only), args.out)
    return 0


def table(game: Extracted, args: argparse.Namespace) -> int:
    """A row's combat sheets, the game's or a brain file's."""
    for other in ("all", "stats", "vars", "source", "check", "build", "routine"):
        if getattr(args, other) not in (None, False):
            raise ValueError(f"--table and --{other} are exclusive")
    brain_file = None if args.doc is None else brainfile.load(args.doc)
    species = args.species if brain_file is None else brain_file.overlay
    if species is None:
        raise ValueError("name an em overlay (75, em75), or pass --doc")
    if args.species not in (None, species):
        raise ValueError(f"{args.doc} is em{species}'s, not em{args.species}'s")
    row = species if args.row is None else args.row
    names: dict[str, str] = {}
    changes: combat_text.Changes = {}
    misfits: list[str] = []
    if brain_file is None:
        program = script.lift.lift(script.Scripts(game, species), args.row)
    else:
        built = build.compile(brain_file, game, row)
        errors = [finding for finding in built.findings if finding.level == "error"]
        if not report(errors):
            return 1
        program, changes = built.program, built.applied.shares
        misfits = [
            f"left out: {finding.message}"
            for finding in built.findings
            if finding.code in (combat_edit.GONE, combat_edit.FULL)
        ]
        if edits := brain_file.edits(row):
            names = edits.names
    headers = program.headers()
    header = next((item for item in headers if args.variant in item.variants), None)
    others = sorted({kind for item in headers for kind in item.variants})
    if header is None and others:
        raise ValueError(f"no map type {args.variant}; there is {', '.join(map(str, others))}")
    model = combat.read(program, header)
    if args.json:
        emit(json.dumps(combat_model.to_data(model), indent=1), args.out)
        return 0
    words = gamewords.read(
        game, row, None if brain_file is None else brain_file.pairs, names, brain_file
    )
    width = shutil.get_terminal_size().columns if args.out is None and sys.stdout.isatty() else None
    everything = args.table == "all"
    text = combat_text.render(
        model, program, words, everything=everything, width=width, changes=changes
    )
    if header is not None and (rest := [kind for kind in others if kind not in header.variants]):
        here = ", ".join(map(str, header.variants))
        maps = f"Map type {here}; other maps: --variant {', '.join(map(str, rest))}"
        text = f"{maps}\n\n{text}"
    if misfits:
        text = "\n".join([*misfits, "", text])
    emit(text, args.out)
    return 0


def edited(scripts: script.Scripts, args: argparse.Namespace) -> int:
    """Parse the edited source against the row it came from, resolve and check it; `--build`
    then writes the image, unless a finding is an error."""
    if args.check and args.build:
        raise ValueError("--check and --build are exclusive: --build checks first")
    if args.build and args.out is None:
        raise ValueError("--build needs -o OUT")
    prog = vet(args.check or args.build, script.lift.lift(scripts, args.row))
    if prog is None:
        return 1
    if args.build:
        img = script.asm.assemble(prog, args.base)
        args.out.write_bytes(img.data)
        if args.map is not None:
            args.map.write_text(json.dumps(image_map(img), indent=1) + "\n")
        print(f"{args.out}: {len(img.data)} bytes")
    return 0


def report(findings: Iterable[Finding]) -> bool:
    """A line printed per finding; whether none is an error."""
    ok = True
    for finding in findings:
        node = node_of(finding)
        print(f"{finding} (node {node})" if node else finding)
        ok &= finding.level != "error"
    return ok


def vet(path: Path, like: script.ir.Program) -> script.ir.Program | None:
    """The edited source at `path` parsed against `like` and resolved, a line printed per
    finding; None when a finding is an error."""
    try:
        prog = script.edit.resolve(script.parse.parse(path.read_text(), like=like))
    except ParseError as error:
        raise ValueError(f"{path}: {error}") from error
    return prog if report(script.check.check(prog)) else None


def from_doc(game: Extracted, args: argparse.Namespace) -> int:
    """Build the row a brain file edits: the findings, then the container id and the worst run,
    or with `--source` the program as text."""
    brain_file = brainfile.load(args.doc)
    if args.species not in (None, brain_file.overlay):
        raise ValueError(f"{args.doc} is em{brain_file.overlay}'s, not em{args.species}'s")
    built = build.compile(brain_file, game, brain_file.overlay if args.row is None else args.row)
    if not report(built.findings):
        return 1
    if args.vars:
        emit(
            vars_text(
                script.vars.survey(built.program, game.species_overlay(brain_file.overlay)),
                args.json,
            ),
            args.out,
        )
    elif args.source:
        emit("\n".join(line.text for line in script.source.render(built.program)), args.out)
    else:
        worst = built.budget.worst
        run_text = "" if worst is None else f", worst run {worst.count} of {script.budget.LIMIT}"
        print(f"row {built.row} id {built.id:08X}{run_text}")
    return 0


def vars_text(variables: Mapping[int, Var], as_json: bool) -> str:
    """A line per script variable: number, kind, uses, why."""
    if as_json:
        rows = [
            {
                "var": variable.number,
                "kind": variable.kind,
                "uses": variable.uses,
                "why": variable.why,
            }
            for variable in variables.values()
        ]
        return json.dumps(rows, indent=1)
    return "\n".join(
        f"var {variable.number}  {variable.kind:<7}  uses {variable.uses:<3}  "
        f"{'; '.join(variable.why)}".rstrip()
        for variable in variables.values()
    )


def image_map(img: script.asm.Image) -> dict[str, object]:
    """Where an image put things, for a tool that patches a running game."""
    return {
        "base": img.base,
        "size": len(img.data),
        "relocs": img.relocs,
        "headers": {f"0x{address:08X}": offset for address, offset in img.headers.items()},
        "origin": {f"0x{pc:08X}": offset for pc, offset in img.origin.items()},
        "items": {name: list(span) for name, span in img.items.items()},
        "closes": img.closes,
    }


def emit(text: str, out: Path | None) -> None:
    if out is None:
        print(text)
    else:
        out.write_text(text + "\n")


def stats_text(stats: script.Stats) -> str:
    def counts(rows: dict[str, int]) -> str:
        return ", ".join(
            f"{kind} {count}" for kind, count in sorted(rows.items(), key=lambda entry: -entry[1])
        )

    ops = {script.OPCODES[opcode].name: count for opcode, count in stats.by_op.items()}
    tests = {script.OPCODES[opcode].name: count for opcode, count in stats.conditions.items()}
    pairs = " ".join(
        f"{main_id},{sub_id}:{count}" for (main_id, sub_id), count in stats.enters.items()
    )
    return "\n".join(
        [
            f"{stats.routines} routines, {stats.instructions} instructions, {stats.unknown} "
            "unknown opcodes, "
            f"{stats.unterminated} unterminated",
            f"kinds: {counts(dict(stats.by_kind))}",
            f"opcodes: {counts(ops)}",
            f"conditions: {counts(tests)}",
            f"enter pairs (main,sub:uses): {pairs}",
        ]
    )


def coverage(game: Extracted, as_json: bool) -> int:
    rows = []
    for em_id in EM_SPECIES:
        scripts = script.Scripts(game, em_id)
        listings = scripts.listings()
        merged = script.merge(listings.values())
        rows.append(
            {
                "species": em_id,
                "headers": len(listings),
                "routines": merged.routines,
                "instructions": merged.instructions,
                "unknown": merged.unknown,
                "unterminated": merged.unterminated,
                "unresolved": sum(len(x.unresolved) for x in listings.values()),
            }
        )
    if as_json:
        print(json.dumps(rows, indent=1))
    else:
        for row in rows:
            print(
                f"{em_label(row['species'])}  headers {row['headers']}  "
                f"routines {row['routines']:3d}  instructions {row['instructions']:6d}  "
                f"unknown {row['unknown']}  "
                f"unterminated {row['unterminated']}  unresolved calls {row['unresolved']}"
            )
    return int(any(row["unknown"] or row["unterminated"] for row in rows))
