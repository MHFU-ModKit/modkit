# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The API check orchestrator (stub)."""

from __future__ import annotations

import argparse


def _cmd(args: argparse.Namespace) -> int:
    raise NotImplementedError


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `api` command."""
    parser = sub.add_parser("api", help="fail on an unmarked break or a doc finding")
    parser.add_argument("--base", required=True)
    parser.set_defaults(func=_cmd)
