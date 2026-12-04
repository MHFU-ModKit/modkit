# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`studio open`: the window, and what `studio` alone runs."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from functools import partial
from pathlib import Path

from mhfu_studio.cli import Groups
from mhfu_studio.harness.flags import size


def register(groups: Groups) -> None:
    """Adds `studio open`; Qt itself is imported only when it runs."""
    open_parser = groups.top.add_parser("open", help="open the window (the default command)")
    open_parser.add_argument("path", nargs="?", type=Path, help="a document; picks its workspace")
    open_parser.add_argument("--workspace", help="start in this workspace")
    open_parser.add_argument(
        "--size", type=size, metavar="WxH", help="default: the size it was closed at"
    )
    open_parser.add_argument(
        "--agent",
        type=Path,
        metavar="DIR",
        help="offscreen, driven by `ui-driver` through session directory DIR (outside any repo)",
    )
    open_parser.set_defaults(run=_run)


def _run(args: argparse.Namespace) -> int:
    start: Callable[[], int]
    try:  # each through sys.modules, which the tests' stubs replace
        if args.agent is not None:
            from mhfu_studio.ui.agent import main as serve

            start = partial(serve, args.agent, args)
        else:
            from mhfu_studio.ui.app import main

            start = partial(main, path=args.path, workspace=args.workspace, size=args.size)
    except ImportError as error:
        raise ValueError(
            f"the window cannot load ({error}). It needs PySide6 and, on Linux, Qt's system"
            " libraries (libxkbcommon, libEGL, fontconfig)."
        ) from None
    return start()
