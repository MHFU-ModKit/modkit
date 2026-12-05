# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The out-dir guard: what a run writes never lands in a repository by accident."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

IGNORED: Final = 0
NOT_IGNORED: Final = 1
"""`git check-ignore`'s exit statuses; any other is an error, outside a work tree as in one git
cannot read."""


def outside_repos(out: Path) -> Path:
    """`out` made, refused when it lies in a git work tree that does not ignore it, or under a
    `.git` that git cannot answer for (a worktree mounted without its repository, a repository
    of another owner)."""
    out = out.expanduser().resolve()
    anchor = next(parent for parent in [out, *out.parents] if parent.is_dir())
    asked = subprocess.run(
        ["git", "-C", str(anchor), "check-ignore", "-q", str(out / "probe")],
        capture_output=True,
        text=True,
        check=False,
    )
    if asked.returncode == NOT_IGNORED:
        raise ValueError(f"{out} is inside a git work tree that does not ignore it")
    if asked.returncode != IGNORED:
        above = [anchor, *anchor.parents]
        repo = next((parent for parent in above if (parent / ".git").exists()), None)
        if repo is not None:
            raise ValueError(
                f"{out} is under {repo}, and git cannot say it is ignored: {asked.stderr.strip()}"
            )
    out.mkdir(parents=True, exist_ok=True)
    return out
