# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The documentation site build (stub)."""

from __future__ import annotations

import argparse


def _cmd(args: argparse.Namespace) -> int:
    raise NotImplementedError


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `docs` command."""
    parser = sub.add_parser("docs", help="build the documentation site")
    parser.add_argument("action", choices=["build"])
    parser.add_argument("--out", default="build/docs")
    parser.add_argument("--zip")
    parser.set_defaults(func=_cmd)
