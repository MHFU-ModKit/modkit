# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu shell`: the interactive debug shell on the running game."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu_live.session import Session
from mhfu_live.shell import Shell

if TYPE_CHECKING:
    from mhfu.cli import Subparsers

__all__ = ["register"]


def register(sub: Subparsers) -> None:
    parser = sub.add_parser("shell", help="interactive debug shell on the running game")
    parser.add_argument(
        "--port", type=int, help="debugger port (default: the PPSSPP on this machine)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="debugger host")
    parser.add_argument(
        "--data", type=Path, help="extracted game, for hitbox (default: $MHFU_DATA)"
    )
    parser.set_defaults(run=run)


def run(args: argparse.Namespace) -> int:
    try:
        session = Session.attach(args.port, args.host)
    except (OSError, RuntimeError, TimeoutError) as error:
        print(f"mhfu shell: {error}", file=sys.stderr)
        return 1
    shell = Shell(session, data=args.data)
    try:
        shell.loop()
    finally:
        shell.session.close()  # `connect` may have replaced the first session
    return 0
