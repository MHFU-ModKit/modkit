# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework's directories on the PPSSPP memory stick, the files for its live model
injection in the inject directory, and its AI script containers in the brain directory.

The framework PRX polls that directory; it overwrites a loaded file's raw buffer with
`file_<id>.bin`, or relocates a grown file (`file_<id>_grown.bin`) into extra RAM, once the
buffer matches the pristine `file_<id>.bin.orig`. The bytes come finished from a builder;
nothing here builds or checks them.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ppsspp_debug import Lane

__all__ = [
    "BRAIN_SUBDIR",
    "INJECT_SUBDIR",
    "LANE_ENV",
    "LIB",
    "MEMSTICK_ENV",
    "MEMSTICK_ROOTS",
    "MODS_SUBDIR",
    "ORIG",
    "PortFacts",
    "brain_filename",
    "brain_module",
    "brain_path",
    "debugger_port",
    "default_brain_dir",
    "default_inject_dir",
    "default_mods_dir",
    "detect",
    "file_id_from_name",
    "inject_filename",
    "lane",
    "memstick",
    "orig_filename",
    "port_module",
    "relocate_filename",
    "write_file",
    "write_inject_bytes",
    "write_relocate_bytes",
]

MEMSTICK_ROOTS = (
    "~/.config/ppsspp/PSP",
    "~/Documents/PPSSPP/PSP",
    "~/Library/Application Support/PPSSPP/PSP",
)
"""PPSSPP memory-stick roots, most likely first; the PRX sees them as ms0:/PSP."""
MEMSTICK_ENV = "MHFU_MEMSTICK"
"""Names the memory stick's PSP folder, over `MEMSTICK_ROOTS`."""
LANE_ENV = "MHFU_LANE"
"""Numbers the hidden PPSSPP (`ppsspp_debug.Lane`) this process works in; its stick wins."""
MS0 = "ms0:/PSP"
"""The memory stick's PSP folder as the PRX opens it."""
INJECT_SUBDIR = "PLUGINS/mhfu_framework/inject"
MODS_SUBDIR = "PLUGINS/mhfu_framework/mods"
"""Where the framework loads Lua mods from; `require` reads its `lib/`."""
BRAIN_SUBDIR = "PLUGINS/mhfu_framework/brain"
"""Where the framework loads AI script containers from, a `brain_filename` per species row."""
LIB = "lib"
"""Where `require` finds a library, under `MODS_SUBDIR`."""
ORIG = ".orig"

_NAME = re.compile(r"file_(\d{4,6})\b")


@dataclass(frozen=True)
class PortFacts:
    """What a port manifest says that riding it needs: `mhfu-port inject --report` writes it
    (through `mhfu.codec`) and the scenario runner reads it back."""

    name: str
    pac: str
    """The built model PAC's file name in the inject directory."""
    host_species: int
    replace: list[int] = field(default_factory=list)
    moves: bool = False
    """The port has a moves module (`port_module(name, "moves")`): the rider keeps its brain."""


def port_module(port: str, kind: str) -> str:
    """A port's generated library in `LIB`: its `clips`, `moves`, `turns` or `hit` tables."""
    return f"{port}_{kind}.lua"


def _brain(row: int) -> str:
    return f"brain_row_{row:02d}"


def brain_filename(row: int) -> str:
    """Species row `row`'s container in `BRAIN_SUBDIR`."""
    return f"{_brain(row)}.mhai"


def brain_path(row: int) -> str:
    """Species row `row`'s container as the PRX opens it, the path `mhfu.brain_install` takes."""
    return f"{MS0}/{BRAIN_SUBDIR}/{brain_filename(row)}"


def brain_module(row: int) -> str:
    """The Lua mod in `MODS_SUBDIR` that installs species row `row`'s container."""
    return f"{_brain(row)}.lua"


def detect() -> Path | None:
    """The first of `MEMSTICK_ROOTS` that exists."""
    for root in MEMSTICK_ROOTS:
        base = Path(root).expanduser()
        if base.is_dir():
            return base
    return None


def lane(env: Mapping[str, str] | None = None) -> Lane | None:
    """The lane `$MHFU_LANE` numbers, if any. ppsspp_debug loads only then: the Blender add-on
    imports this module without the native wheels it needs."""
    value = (os.environ if env is None else env).get(LANE_ENV)
    if not value:
        return None
    from ppsspp_debug import Lane

    return Lane(int(value))


def debugger_port(port: int | None = None, env: Mapping[str, str] | None = None) -> int | None:
    """Where to connect a debugger: `port` if given, else the debugger of `$MHFU_LANE`'s lane
    (the one it listens on, else its configured port), else None: the PPSSPP on this machine.
    A lane is never left to the machine-wide search, which skips lanes."""
    if port is not None:
        return port
    owned = lane(env)
    if owned is None:
        return None
    listening = owned.debuggers()
    return listening[0] if listening else owned.port


def memstick(root: str | os.PathLike[str] | None = None) -> Path:
    """`root`, else the stick of `lane()`, else `$MHFU_MEMSTICK`, else `detect`; a folder holding
    `PSP` means that one."""
    if root is None and (lane_number := lane()) is not None:
        root = lane_number.stick
    given = root if root is not None else os.environ.get(MEMSTICK_ENV)
    if not given:
        found = detect()
        if found is None:
            raise FileNotFoundError(f"no PPSSPP memory stick in {', '.join(MEMSTICK_ROOTS)}")
        return found
    base = Path(given).expanduser()
    if (base / "PSP").is_dir():
        base = base / "PSP"
    if not base.is_dir():
        raise FileNotFoundError(f"no memory stick at {base}")
    return base


def default_inject_dir(create: bool = True, root: str | os.PathLike[str] | None = None) -> str:
    """The inject directory on the memory stick (`memstick(root)`), created unless `create` is
    off."""
    folder = memstick(root) / INJECT_SUBDIR
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


def default_mods_dir(root: str | os.PathLike[str] | None = None) -> Path:
    """The framework's Lua mods directory on the memory stick (`memstick(root)`);
    FileNotFoundError without one."""
    folder = memstick(root) / MODS_SUBDIR
    if not folder.is_dir():
        raise FileNotFoundError(f"no framework mods directory at {folder}")
    return folder


def default_brain_dir(create: bool = True, root: str | os.PathLike[str] | None = None) -> Path:
    """The brain directory on the memory stick (`memstick(root)`), created unless `create` is
    off."""
    folder = memstick(root) / BRAIN_SUBDIR
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def file_id_from_name(name: str | os.PathLike[str]) -> int:
    """The file id in a `file_NNNNN.bin` name or path."""
    match = _NAME.search(Path(name).name)
    if not match:
        raise ValueError(f"no file id in {str(name)!r}")
    return int(match[1])


def inject_filename(file_id: int) -> str:
    return f"file_{file_id:05d}.bin"


def orig_filename(file_id: int) -> str:
    """The pristine copy the PRX matches a loaded buffer against."""
    return inject_filename(file_id) + ORIG


def relocate_filename(file_id: int) -> str:
    """The grown file the relocate path loads into extra RAM."""
    return f"file_{file_id:05d}_grown.bin"


def _atomic_write(dst: Path, data: bytes) -> None:
    """Write through a temp file, so the polling PRX never sees half a file."""
    tmp = dst.with_name(dst.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, dst)


def write_file(directory: str | os.PathLike[str], name: str, data: bytes) -> Path:
    """`data` as `directory/name`, through a temp file: a poller never reads half of it."""
    dst = Path(directory) / name
    _atomic_write(dst, data)
    return dst


def _place(
    name: str,
    data: bytes,
    file_id: int,
    inject_dir: str | os.PathLike[str] | None,
    orig: bytes | None,
) -> str:
    folder = Path(inject_dir if inject_dir is not None else default_inject_dir())
    folder.mkdir(parents=True, exist_ok=True)
    if orig is not None:
        _atomic_write(folder / orig_filename(file_id), orig)
    dst = folder / name
    _atomic_write(dst, data)
    return str(dst)


def write_inject_bytes(
    data: bytes,
    file_id: int,
    inject_dir: str | os.PathLike[str] | None = None,
    orig: bytes | None = None,
    name: str | None = None,
) -> str:
    """Place `data` as file `file_id`'s replacement and return its path. `orig`, the pristine
    file the engine loads, goes first as the `.orig` sibling the PRX matches the buffer on;
    `name` replaces the file name, for a Lua mod that names its file itself."""
    return _place(name or inject_filename(file_id), data, file_id, inject_dir, orig)


def write_relocate_bytes(
    grown: bytes,
    file_id: int,
    inject_dir: str | os.PathLike[str] | None = None,
    orig: bytes | None = None,
    name: str | None = None,
) -> str:
    """Place a file larger than the one the engine loaded, for the relocate path, and return
    its path; `orig` and `name` as for `write_inject_bytes`."""
    return _place(name or relocate_filename(file_id), grown, file_id, inject_dir, orig)
