# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `duplicates` command: pylint's duplicate-code check over the sources, then the tests."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence

from modkit_ci import git

#: a test module or a conftest; tests are compared with tests only
TESTS = re.compile(r"(^|/)(tests?/|conftest\.py$)")


def split(paths: Sequence[str]) -> tuple[list[str], list[str]]:
    """`paths` as (sources, tests)."""
    tests = [path for path in paths if TESTS.search(path)]
    return [path for path in paths if not TESTS.search(path)], tests


def check(paths: Sequence[str]) -> int:
    """pylint's exit code for duplicate-code over `paths`; `[tool.pylint.similarities]` sets
    the thresholds."""
    if not paths:
        return 0
    command = [sys.executable, "-m", "pylint", "--disable=all", "--enable=duplicate-code"]
    return subprocess.run([*command, "--score=n", *paths], cwd=git.root(), check=False).returncode


def _cmd(args: argparse.Namespace) -> int:
    return max(check(group) for group in split(git.tracked("*.py")))


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `duplicates` command."""
    parser = sub.add_parser("duplicates", help="fail on a block of Python code copied elsewhere")
    parser.set_defaults(func=_cmd)
