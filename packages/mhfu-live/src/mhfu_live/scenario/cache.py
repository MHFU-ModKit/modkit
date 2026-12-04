# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The states a scenario's start is cached in: the key, the sidecar, the cap.

    name = key(manifest, scenario.start, save_digest(stick), identity, "local")
    write_sidecar(state_dir, Sidecar(name, scenario.name, prx_sha256, "alive"))
    prune(state_dir, CAP_BYTES)           # the least recently used go first

A state is a PPSSPP savestate (`<key>.ppst`) with a JSON sidecar (`<key>.json`). The key covers
every byte on the stick's plugin directory, the start's keys, the save, the emulator build and the
launcher kind; a state carries the PRX build it was saved with, so the sidecar records the PRX's
sha256 and a load whose build differs is refused.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from mhfu import addresses, codec
from mhfu.points import Point
from mhfu.scenario.model import Start

from mhfu_live.session import Launcher

__all__ = [
    "CAP_BYTES",
    "STATE_SUFFIX",
    "Entry",
    "Sidecar",
    "emulator_identity",
    "entries",
    "key",
    "prune",
    "read_sidecar",
    "save_digest",
    "sidecar_path",
    "state_dir",
    "state_path",
    "touch",
    "write_sidecar",
]

CAP_BYTES: Final = 2 * 1024**3
STATE_SUFFIX: Final = ".ppst"
SIDECAR_SUFFIX: Final = ".json"
CACHE_ENV: Final = "MODKIT_CACHE"


@dataclass(frozen=True)
class Sidecar:
    """What a cached state was saved with."""

    key: str
    scenario: str
    prx_sha256: str | None
    framework: Literal["alive", "dead", "none"]
    """"dead": a load of this state ran no framework; the start never loads it again."""
    reason: str = ""
    ready_seconds: float = 0.0
    """Wall seconds the cold boot took."""


@dataclass(frozen=True)
class Entry:
    """A state on disk."""

    key: str
    path: Path
    size: int
    """The state's and its sidecar's bytes."""
    used: float
    """Epoch seconds of the last use."""


def cache_root() -> Path:
    """`~/.cache/modkit/scenarios`, or under `$MODKIT_CACHE`."""
    base = os.environ.get(CACHE_ENV)
    return (Path(base) if base else Path("~/.cache/modkit").expanduser()) / "scenarios"


def state_dir(launcher: Launcher) -> Path:
    """Where this launcher's states live as this process sees it: one folder for the lanes, the
    stick's `PPSSPP_STATE/modkit` for docker (the container reads it under its mount)."""
    if launcher.docker:
        return launcher.stick() / "PPSSPP_STATE" / "modkit"
    return cache_root() / "states"


def state_path(directory: Path, name: str) -> Path:
    """The savestate of key `name` in `directory`."""
    return directory / f"{name}{STATE_SUFFIX}"


def sidecar_path(directory: Path, name: str) -> Path:
    """The sidecar of key `name` in `directory`."""
    return directory / f"{name}{SIDECAR_SUFFIX}"


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")) if root.is_dir() else []:
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def save_digest(stick: Path) -> str:
    """sha256 over the stick's SAVEDATA: a state holds the save it was made with."""
    return _tree_digest(stick / "SAVEDATA")


def emulator_identity(launcher: Launcher) -> tuple[str, str]:
    """(commit, patch stamp) of the local PPSSPP build `ppsspp/build.sh` made; empty for docker
    and for a binary built elsewhere."""
    if launcher.docker:
        return "", ""
    for parent in Path(launcher.binary()).resolve().parents:
        stamp, head = parent / "patches.stamp", parent / "src" / ".git" / "HEAD"
        if stamp.is_file() and head.is_file():
            return head.read_text().strip(), stamp.read_text().strip()
    return "", ""


def key(
    manifest: Mapping[str, str],
    start: Start,
    save_sha256: str,
    emulator: tuple[str, str],
    launcher_kind: str,
    point: Point | None = None,
) -> str:
    """The sha256 a start is cached under; `point` is the one the start takes the hunter to."""
    document = {
        "manifest": dict(sorted(manifest.items())),
        "start": codec.encode(start, defaults=True),
        "save": save_sha256,
        "emulator": list(emulator),
        "launcher": launcher_kind,
        "game": addresses.GAME_ID,
        "point": None if point is None else [point.stage, list(point.position)],
    }
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()


def write_sidecar(directory: Path, sidecar: Sidecar) -> Path:
    """Write `sidecar` next to its state; its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = sidecar_path(directory, sidecar.key)
    path.write_text(codec.to_json(sidecar), encoding="utf-8")
    return path


def read_sidecar(directory: Path, name: str) -> Sidecar | None:
    """The sidecar of key `name`; None when there is none or it does not read."""
    path = sidecar_path(directory, name)
    if not path.is_file():
        return None
    found: list[str] = []
    sidecar = codec.from_json(Sidecar, path.read_text(encoding="utf-8"), "sidecar", found)
    return None if found else sidecar


def touch(directory: Path, name: str) -> None:
    """Mark a state used now, so `prune` keeps it longest."""
    for path in (state_path(directory, name), sidecar_path(directory, name)):
        if path.exists():
            os.utime(path)


def entries(directory: Path) -> list[Entry]:
    """The states in `directory`, least recently used first."""
    found = []
    for path in sorted(directory.glob(f"*{STATE_SUFFIX}")) if directory.is_dir() else []:
        side = sidecar_path(directory, path.stem)
        sizes = path.stat().st_size + (side.stat().st_size if side.exists() else 0)
        found.append(Entry(path.stem, path, sizes, path.stat().st_mtime))
    return sorted(found, key=lambda entry: entry.used)


def prune(directory: Path, cap: int = CAP_BYTES) -> list[Entry]:
    """Delete the least recently used states until the rest fit in `cap` bytes; what went."""
    held = entries(directory)
    total = sum(entry.size for entry in held)
    gone = []
    for entry in held:
        if total <= cap:
            break
        entry.path.unlink(missing_ok=True)
        sidecar_path(directory, entry.key).unlink(missing_ok=True)
        total -= entry.size
        gone.append(entry)
    return gone
