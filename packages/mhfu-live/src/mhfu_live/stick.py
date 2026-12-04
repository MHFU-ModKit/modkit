# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's directory on a memory stick, written in one place.

    files = read_tree(staged)                  # relative path -> bytes, as `stick.install` takes
    manifest = install(stick, files)           # the stick now holds exactly `files`
    installed(stick) == manifest               # what the stick holds, path -> sha256

Paths are relative to `PLUGINS/mhfu_framework` and use `/`. The managed files are the PRX, its
`plugin.ini`, and what is under `mods`, `brain` and `inject`; `framework.log`, overlays and
anything else there are left alone. A file the build does not hold is moved to `mods.off/<utc>/`,
never deleted. A file's modification time derives from its content, so one that is unchanged keeps
its time and a state loaded from before the write sees no change for the hot reload to act on.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Collection, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from mhfu import checkout, inject

__all__ = [
    "FRAMEWORK_DIR",
    "MANAGED_DIRS",
    "MODS_DIR",
    "OFF_DIR",
    "PLUGIN_INI",
    "framework_dir",
    "install",
    "installed",
    "manifest",
    "mtime_of",
    "read_tree",
    "retire",
]

FRAMEWORK_DIR: Final = str(PurePosixPath(inject.MODS_SUBDIR).parent)
"""The plugin's directory on the stick, `PLUGINS/mhfu_framework`."""
PLUGIN_INI: Final = "plugin.ini"
MODS_DIR: Final = PurePosixPath(inject.MODS_SUBDIR).name
"""The Lua mods' directory; its `inject.LIB` holds the libraries."""
MANAGED_DIRS: Final = tuple(
    PurePosixPath(subdir).name
    for subdir in (inject.MODS_SUBDIR, inject.BRAIN_SUBDIR, inject.INJECT_SUBDIR)
)
"""The directories of the plugin's whose every file belongs to the build."""
OFF_DIR: Final = "mods.off"
"""Where a file the build does not hold goes, under `FRAMEWORK_DIR`, in a folder per install."""
MANAGED_FILES: Final = (checkout.PRX_NAME, PLUGIN_INI)
MTIME_BASE: Final = 1_000_000_000
MTIME_SPAN: Final = 1_000_000_000
"""Content-derived modification times fall in MTIME_BASE up to MTIME_BASE + MTIME_SPAN seconds."""


def framework_dir(stick: str | os.PathLike[str]) -> Path:
    """The plugin's directory on `stick` (a PSP folder)."""
    return Path(stick) / FRAMEWORK_DIR


def _managed(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    return relative in MANAGED_FILES or (len(parts) > 1 and parts[0] in MANAGED_DIRS)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def mtime_of(digest: str) -> int:
    """The modification time (epoch seconds) a file with this sha256 gets."""
    return MTIME_BASE + int(digest[:8], 16) % MTIME_SPAN


def manifest(files: Mapping[str, bytes]) -> dict[str, str]:
    """Path -> sha256 of `files`, in path order."""
    return {path: _digest(files[path]) for path in sorted(files)}


def read_tree(directory: str | os.PathLike[str]) -> dict[str, bytes]:
    """The managed files under `directory`, laid out as the plugin's directory is."""
    top = Path(directory)
    found = {path.relative_to(top).as_posix(): path for path in sorted(top.rglob("*"))}
    return {
        relative: path.read_bytes()
        for relative, path in found.items()
        if path.is_file() and _managed(relative)
    }


def installed(stick: str | os.PathLike[str]) -> dict[str, str]:
    """Path -> sha256 of the managed files on `stick`."""
    top = framework_dir(stick)
    return manifest(read_tree(top)) if top.is_dir() else {}


def retire(
    stick: str | os.PathLike[str], paths: Collection[str], stamp: str | None = None
) -> list[Path]:
    """Move `paths` (relative to the plugin's directory) to `mods.off/<stamp>/`; where they went.

    `stamp` is the UTC time by default; an absent path is skipped.
    """
    top = framework_dir(stick)
    stamp = stamp or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    moved = []
    for relative in sorted(paths):
        source = top / relative
        if not source.is_file():
            continue
        target = top / OFF_DIR / stamp / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        moved.append(target)
    return moved


def install(
    stick: str | os.PathLike[str], files: Mapping[str, bytes], *, exclusive: bool = True
) -> dict[str, str]:
    """Write `files` to the plugin's directory on `stick`; the manifest of what it holds then.

    A file whose bytes are unchanged is not rewritten. With `exclusive`, every other managed
    file on the stick is moved to `mods.off/<utc>/` first, so the stick holds exactly `files`.
    """
    for relative in files:
        if not _managed(relative):
            raise ValueError(f"{relative}: not a file of the plugin's directory the build owns")
    top = framework_dir(stick)
    top.mkdir(parents=True, exist_ok=True)
    held = manifest(files)
    if exclusive:
        retire(stick, set(installed(stick)) - set(files))
    for relative, data in files.items():
        target = top / relative
        if not (target.is_file() and _digest(target.read_bytes()) == held[relative]):
            target.parent.mkdir(parents=True, exist_ok=True)
            inject.write_file(target.parent, target.name, data)
        want = mtime_of(held[relative])
        if int(target.stat().st_mtime) != want:
            os.utime(target, (want, want))
    return held
