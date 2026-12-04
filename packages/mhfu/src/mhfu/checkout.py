# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where things are in a modkit checkout; each lookup raises FileNotFoundError outside one."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

__all__ = [
    "MARKER",
    "PRX_NAME",
    "Path",
    "brains",
    "cli_bridge",
    "framework_prx",
    "port_runtime",
    "ports",
    "root",
]

MARKER: Final = "release-please-config.json"
"""The file that marks a checkout's root."""
PRX_NAME: Final = "mhfu_framework.prx"
"""The framework's file name, built and deployed."""


def root() -> Path | None:
    """The first parent of this file that holds `MARKER`; None for an install."""
    return next(
        (parent for parent in Path(__file__).resolve().parents if (parent / MARKER).is_file()), None
    )


def path(relative: str) -> Path:
    """`relative` under the checkout's root."""
    top = root()
    if top is None:
        raise FileNotFoundError(f"{relative}: this is an install, not a modkit checkout")
    return top / relative


def port_runtime() -> Path:
    """The framework's `mhfu_port.lua`."""
    return path("framework/modules/port-runtime/lib/mhfu_port.lua")


def cli_bridge() -> Path:
    """The debug bridge's `cli_bridge.lua`."""
    return path("framework/lua/tools/cli_bridge.lua")


def framework_prx() -> Path:
    """What `make -C framework` builds."""
    return path(f"framework/build/{PRX_NAME}")


def ports() -> Path:
    """The port manifests' folder."""
    return path("ports")


def brains() -> Path:
    """The brain files' folder."""
    return path("brains")


def outside_repos(out: Path) -> Path:
    """`out` made, refused when it lies in a git work tree that does not ignore it, so no
    screenshot or state lands in a repository by accident."""
    out = out.expanduser().resolve()
    anchor = next(parent for parent in [out, *out.parents] if parent.is_dir())
    inside = subprocess.run(
        ["git", "-C", str(anchor), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        ignored = subprocess.run(
            ["git", "-C", str(anchor), "check-ignore", "-q", str(out / "result.json")],
            capture_output=True,
            check=False,
        )
        if ignored.returncode != 0:
            raise ValueError(f"{out} is inside a git work tree that does not ignore it")
    out.mkdir(parents=True, exist_ok=True)
    return out
