# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`slots` and `labels`: what each executor entry of a built port plays."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from mhfu.em.moveset import Moveset
from mhfu.files import monster_pac
from mhp_formats import Clip, fu

from .. import data, layout, manifest, motion, p3files, slots

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register", "run_labels", "run_slots"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "slots",
        help="each host entry's (main, sub) pairs, lengths and donor clip in a port, as CSV",
    )
    parser.add_argument("port", type=Path, nargs="?", help="a built model PAC")
    _common(parser)
    parser.set_defaults(run=run_slots)

    labels_parser = sub.add_parser(
        "labels", help="which hand labels describe a donor clip, per build, as CSV"
    )
    labels_parser.add_argument("labels", type=Path, help="`N -> text` lines, N the a1 forced")
    labels_parser.add_argument(
        "ports", type=Path, nargs="+", help="the builds the labels may come from"
    )
    _common(labels_parser)
    labels_parser.set_defaults(run=run_labels)


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--manifest", type=Path, help="the port's: host, donor and clip names")
    parser.add_argument("--host", type=int, metavar="SPECIES", help="the MHFU host")
    parser.add_argument("--donor", type=int, metavar="FILE", help="MHP3rd moveset file")
    parser.add_argument("-o", "--out", type=Path, help="CSV file (default: stdout)")
    data.add_arguments(parser)


def _resolve(args: argparse.Namespace) -> manifest.Manifest | None:
    """Fill `--host` and `--donor` from the manifest where not given; the manifest."""
    port_manifest = manifest.load(args.manifest) if args.manifest else None
    if port_manifest is not None:
        args.host = port_manifest.port.host_species if args.host is None else args.host
        args.donor = p3files.files(port_manifest.source).anim if args.donor is None else args.donor
    if args.host is None:
        raise ValueError("give --host or --manifest")
    return port_manifest


def _layout(
    port_manifest: manifest.Manifest | None, donor: Mapping[int, Clip], host: fu.Anim, species: int
) -> layout.Layout:
    """The manifest's layout of the donor's clips, else the packer's alone."""
    clips = port_manifest.clips if port_manifest is not None else {}
    return layout.laid(clips, donor, host, species)


def run_slots(args: argparse.Namespace) -> int:
    port_manifest = _resolve(args)
    game_data = data.from_arguments(args)
    host = slots.anim_of(game_data.mhfu.read(monster_pac(args.host)))
    drivers = slots.driven(Moveset(game_data.mhfu.species_overlay(args.host)), args.host)
    port = slots.anim_of(args.port.read_bytes()) if args.port else None
    donor = motion.moveset(game_data.p3rd.read(args.donor)) if args.donor is not None else None
    placed = _layout(port_manifest, donor, host, args.host) if donor is not None else None
    ids = placed.ids if placed is not None else {}
    named = sorted(port_manifest.clips.items()) if port_manifest is not None else []
    names = {slot: name for name, clip in named if (slot := layout.where(clip, ids)) is not None}
    rows = slots.catalog(host, drivers, port, donor, placed, names)
    with _output(args.out) as out:
        slots.write_catalog(rows, out)

    driven = [row for row in rows if row.pairs]
    silent = [row.slot for row in driven if not row.host_streams]
    say(f"{len(rows)} slots, {len(driven)} driven by a (main, sub) pair")
    if silent:
        say(f"  {len(silent)} driven slots have no host clip, so their pairs cannot animate:")
        say(f"    {_ids(silent)}")
    size = slots.slot_count(host)
    past = [a1 for a1 in drivers if a1 >= size]
    if past:
        say(f"  {len(past)} driven ids name no slot of the {size}: {_ids(past)}")
    if port is not None:
        most = max((row.shared for row in rows), default=0)
        say(f"  {sum(row.shared > 1 for row in rows)} port slots share their clip (at most {most})")
    held = [row.source for row in rows if row.source is not None]
    if held:
        counts = {
            kind: sum(source.match == kind for source in held)
            for kind in ("same", "fill", "unknown")
        }
        say(
            f"  port: {counts['same']} own donor clip, {counts['fill']} the fill, "
            f"{counts['unknown']} unknown"
        )
        if not counts["same"]:
            say(
                f"  no port entry holds the clip its layout puts there from donor file "
                f"{args.donor}: is that the moveset the port was built from?"
            )
    return 0


def run_labels(args: argparse.Namespace) -> int:
    port_manifest = _resolve(args)
    if args.donor is None:
        raise ValueError("give --donor or --manifest")
    game_data = data.from_arguments(args)
    labels = slots.read_labels(args.labels.read_text())
    builds = {}
    for path in args.ports:
        if path.stem in builds:
            raise ValueError(f"two builds named {path.stem}")
        builds[path.stem] = slots.anim_of(path.read_bytes())
    donor = motion.moveset(game_data.p3rd.read(args.donor))
    host = slots.anim_of(game_data.mhfu.read(monster_pac(args.host)))
    drivers = slots.driven(Moveset(game_data.mhfu.species_overlay(args.host)), args.host)
    rows = slots.verdicts(
        labels, builds, donor, _layout(port_manifest, donor, host, args.host), drivers
    )
    with _output(args.out) as out:
        slots.write_verdicts(rows, list(builds), out)

    say(f"{len(rows)} labels over {len(builds)} builds")
    for name in builds:
        say(f"  {name}: {sum(name in row.transfers for row in rows)} hold their own donor clip")
    if len(builds) > 1:
        say(f"  {sum(len(row.transfers) == len(builds) for row in rows)} under every build")
    return 0


@contextmanager
def _output(path: Path | None) -> Iterator[TextIO]:
    if path is None:
        yield sys.stdout
        return
    with path.open("w", newline="") as handle:
        yield handle


def say(line: str) -> None:
    print(line, file=sys.stderr)


def _ids(ids: list[int]) -> str:
    return " ".join(map(str, ids))
