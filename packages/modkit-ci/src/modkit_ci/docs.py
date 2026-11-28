# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The documentation site build (stub)."""

from __future__ import annotations

import argparse
from pathlib import Path


def build(root: Path, out: Path, zip_path: Path | None = None) -> int:
    """Build the site under `out`; 1 on a build error or an undocumented Lua function."""
    raise NotImplementedError


def _cmd(args: argparse.Namespace) -> int:
    raise NotImplementedError


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `docs` command."""
    parser = sub.add_parser("docs", help="build the documentation site")
    parser.add_argument("action", choices=["build"])
    parser.add_argument("--out", default="build/docs")
    parser.add_argument("--zip")
    parser.set_defaults(func=_cmd)
