# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu-port travel`: how far each executor entry of a port or a monster PAC moves it."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from mhfu import monster_frames
from mhp_formats import fu
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

from .. import data, layout, manifest, motion, travel
from ..build import authored, build
from ..model import ANIMATION, SKELETON

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]

MOVES = 50.0
"""Units under which an entry counts as standing, without --all."""
TURNS = 20.0
"""Degrees under which it counts as facing where it did."""


def register(sub: Subparsers) -> None:
    parser = sub.add_parser(
        "travel", help="how far each executor entry moves the monster in the game"
    )
    parser.add_argument("port", type=Path, help="a manifest (built here) or a model PAC")
    parser.add_argument("clips", nargs="*", help="entries or clip names (default: those that move)")
    parser.add_argument("--all", action="store_true", help="every filled entry, standing ones too")
    parser.add_argument("--carry", action="store_true", help="a PAC as `travel.carry` leaves it")
    parser.add_argument(
        "--scale", type=float, default=1.0, help="the monster's size (ENTITY+0x220)"
    )
    parser.add_argument(
        "--speed", type=float, default=travel.SPEED, help="clip frames per AI frame"
    )
    parser.add_argument(
        "--against", type=Path, help="`mhfu observe path --csv` of the game: measured travel"
    )
    data.add_arguments(parser)
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    pac, names, authored = _open(args)
    entries = Pac.from_bytes(pac).entries
    skeleton = Skeleton.from_bytes(entries[SKELETON])
    anim = fu.Anim.from_bytes(entries[ANIMATION])
    if args.carry:
        anim = travel.carry(anim, skeleton)
    turns = travel.turns(anim, skeleton, authored)
    if args.against:
        return _against(anim, skeleton, args.against, names)
    by_name = {name: entry for entry, name in names.items()}
    for clip in args.clips:
        if not clip.isdigit() and clip not in by_name:
            raise ValueError(f"no clip named {clip}")
    wanted = [int(clip) if clip.isdigit() else by_name[clip] for clip in args.clips] or None
    rows = travel.measure(anim, skeleton, wanted)
    if wanted is None and not args.all:
        rows = [row for row in rows if _moves(row, turns.get(row.entry))]
    scale = args.scale
    print(
        f"root joint {travel.root(skeleton)}; units x{scale:g}, z forward; seconds at "
        f"{args.speed:g};"
        " degrees: the body's turn left in the clip, the turn carried out of it, the manifest's,"
        " what YAW turns"
    )
    print(
        f"{'entry':>5} {'clip':34} {'frames':>6} loop {'x':>6} {'z':>6} {'dist':>6}"
        f" {'drawn x':>7} {'drawn z':>7} {'body':>5} {'data':>5} {'given':>5} {'yaw':>5}"
        f" {'s':>5}"
    )
    for row in rows:
        loop = "yes" if row.loop else "no"
        turn = turns.get(row.entry)
        given = turn.authored if turn is not None else None
        print(
            f"{row.entry:5d} {names.get(row.entry, ''):34.34} {row.frames:6d} {loop:4}"
            f" {row.carried[0] * scale:6.0f} {row.carried[1] * scale:6.0f} "
            f"{row.distance * scale:6.0f}"
            f" {row.drawn[0] * scale:7.0f} {row.drawn[1] * scale:7.0f} {_deg(row.turn):5.0f}"
            f" {_deg(turn.data if turn else 0):5.0f} {'-' if given is None else f'{given:.0f}':>5}"
            f" {_deg(turn.total if turn else 0):5.0f} {row.seconds(args.speed):5.2f}"
        )
    lost = [row.entry for row in rows if MOVES <= math.hypot(*row.drawn) > row.distance]
    if lost:
        print(
            f"{len(lost)} entries keep travel on joint 0, which the engine draws and drops: "
            "rebuild with the travel carried (--carry previews it)"
        )
    return 0


def _deg(yaw: float) -> float:
    return yaw * 360 / travel.TURN


def _moves(row: travel.Travel, turn: travel.Turn | None) -> bool:
    turned = max(abs(_deg(row.turn)), abs(_deg(turn.total)) if turn else 0.0)
    return max(row.distance, abs(row.drawn[0]), abs(row.drawn[1])) >= MOVES or turned >= TURNS


def _against(anim: fu.Anim, skeleton: Skeleton, csv: Path, names: dict[int, str]) -> int:
    """Each clip played in the game against its root path, up to its first wall."""
    filled = set(motion.filled(anim))
    print(f"{'entry':>5} {'clip':34} {'from':>6} {'to':>6} {'game':>6} {'expect':>6} ratio  wall")
    for leg in monster_frames.legs(monster_frames.read_frames(csv)):
        hit = leg.wall
        frames = leg.frames if hit is None else leg.frames[: leg.frames.index(hit)]
        if len(frames) < 2 or leg.entry not in filled:
            continue
        want = sum(_step(anim, skeleton, leg.entry, frame) for frame in frames[:-1])
        got = monster_frames.Leg(leg.entry, tuple(frames)).path
        ratio = f"{got / want:5.3f}" if want >= MOVES else "    -"
        wall = f"{hit.walls:#010x} class {2 if hit.stuck else 1} at {hit.clip:g}" if hit else "-"
        print(
            f"{leg.entry:5d} {names.get(leg.entry, ''):34.34} {frames[0].clip:6.1f} "
            f"{frames[-1].clip:6.1f}"
            f" {got:6.0f} {want:6.0f} {ratio}  {wall}"
        )
    return 0


def _step(anim: fu.Anim, skeleton: Skeleton, entry: int, frame: monster_frames.Frame) -> float:
    """What the next frame adds to the position: the root's move over the speed's span up to
    the cursor, from 0 while the cursor is under the speed (ROOT_MOTION)."""
    span_start = frame.clip - frame.speed
    start_point, end_point = travel.path(
        anim, skeleton, entry, [span_start, frame.clip] if span_start >= 0 else [0.0, frame.speed]
    )
    return frame.scale * float(np.hypot(*(end_point - start_point)))


def _open(args: argparse.Namespace) -> tuple[bytes, dict[int, str], dict[int, float]]:
    """The PAC, entry -> clip name and entry -> authored turn: a manifest is built, a PAC
    read."""
    if args.port.suffix != ".toml":
        return args.port.read_bytes(), {}, {}
    port_manifest = manifest.load(args.port)
    built = build(port_manifest, data.from_arguments(args))
    return (
        built.pac,
        layout.names(port_manifest, built.layout),
        authored(port_manifest, built.layout),
    )
