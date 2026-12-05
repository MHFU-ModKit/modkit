# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The out-dir guard: what a run writes never lands in a repository by accident."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

NOT_IGNORED: Final = 1
"""`git check-ignore`'s exit status for a path a work tree does not ignore (outside one: 128)."""


def outside_repos(out: Path) -> Path:
    """`out` made, refused when it lies in a git work tree that does not ignore it."""
    out = out.expanduser().resolve()
    anchor = next(parent for parent in [out, *out.parents] if parent.is_dir())
    asked = subprocess.run(
        ["git", "-C", str(anchor), "check-ignore", "-q", str(out / "probe")],
        capture_output=True,
        check=False,
    )
    if asked.returncode == NOT_IGNORED:
        raise ValueError(f"{out} is inside a git work tree that does not ignore it")
    out.mkdir(parents=True, exist_ok=True)
    return out
