# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's hit tables from the studio onto the memory stick: `mhfu_port.hit_tables` plans them and
writes the module, as `mhfu-port inject` does, and `ship` puts it where the port's other modules
are. The framework's `mhfu_port.lua` applies it once the port is live in-area and re-applies it
after a reload; `push` is the way past the stick.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mhfu import checkout, inject
from mhfu_port import donors, hit_tables, layout
from mhfu_port.brain.own import Report
from mhfu_port.data import Data
from mhfu_port.donors import Prepared
from mhfu_port.hit_tables import Brought, Host
from mhfu_port.manifest import Manifest

from mhfu_studio.shell import places

LIBRARY = "mhfu_port.lua"
"""The library that applies the module; a stale copy on the memory stick does not know its form,
so `deploy` keeps it in step."""
LIB_SUBDIR = "lib"
"""Where `require` finds both, under the mods directory."""


def library() -> Path:
    """The checkout's `framework/modules/port-runtime/lib/mhfu_port.lua`."""
    path = checkout.port_runtime()
    if not path.is_file():
        raise FileNotFoundError(f"no {LIBRARY} beside this studio: pass --library")
    return path


def derives(port_manifest: Manifest) -> bool:
    """`expanded` reads the games, for what the donor hits with beside `port_manifest`'s own
    tables."""
    return donors.of_port(port_manifest).derives(port_manifest)


def expanded(
    port_manifest: Manifest,
    games: Callable[[], Data],
    source: str = "",
    report: Report | None = None,
) -> tuple[Prepared, str]:
    """`port_manifest` as the plan takes it, and the source line for the module's header. One that
    `derives` gets the attack records and volumes its own moves play from `games()` (read only
    then); `ManifestError` where that fails."""
    if not derives(port_manifest):
        return Prepared(port_manifest), source
    out = donors.of_port(port_manifest).prepared(port_manifest, games(), report)
    if out.brought is None and out.manifest.attacks == port_manifest.attacks:
        return out, source
    return out, (source or layout.source_of(port_manifest)) + " + the donor's spare attack records"


def host_for(prepared: Prepared, host: Host | None, games: Callable[[], Data]) -> Host | None:
    """`host`, or the game's own with the action rows that a donor's go behind."""
    if prepared.brought is None:
        return host
    return hit_tables.host_in(games().mhfu, prepared.manifest.port.host_species)


def export(
    port_manifest: Manifest,
    out: Path | None,
    host: Host | None,
    source: str = "",
    brought: Brought | None = None,
    container: bytes | None = None,
) -> Path:
    """Write the module to `out`, by default `hit_tables.module_name` here; `ManifestError` for a
    port with neither tables nor a `[brain]`."""
    if brought is None and port_manifest.brain is None:
        hit_tables.check(port_manifest, host, source)
    path = out or Path(hit_tables.module_name(port_manifest))
    text = hit_tables.lua(port_manifest, host, source, brought, container)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(frozen=True)
class Deployment:
    """What `deploy` copied; `library` None when the memory stick's was already in step."""

    module: Path
    library: Path | None = None

    def describe(self) -> str:
        lib = "" if self.library is None else f" + {LIB_SUBDIR}/{self.library.name} (was stale)"
        return self.module.name + lib


def sync_library(mods_dir: Path, source: Path) -> Path | None:
    """`inject.sync_library` into `mods/lib/`; a copy left in `mods/` itself, where it would run
    as a mod, goes."""
    (mods_dir / LIBRARY).unlink(missing_ok=True)
    return inject.sync_library(mods_dir / LIB_SUBDIR, source)


def deploy(
    path: Path, mods_dir: Path | None = None, library_path: Path | None = None
) -> Deployment:
    """Copy the module to the port's others on the memory stick, and the library when the memory
    stick's is behind; a copy in `mods/` itself, an older studio's, goes. A running game
    hot-reloads both."""
    mods = mods_dir if mods_dir is not None else places.mods_dir()
    if not mods.is_dir():
        raise FileNotFoundError(f"no mods directory at {mods}")
    lib = library_path or library()
    (mods / path.name).unlink(missing_ok=True)
    dst = mods / LIB_SUBDIR / path.name
    dst.parent.mkdir(exist_ok=True)
    shutil.copyfile(path, dst)
    return Deployment(dst, sync_library(mods, lib))


def cache_dir() -> Path:
    """Where the studio exports a module on its way to the memory stick."""
    from mhfu_studio.monster.species import cache_root

    return cache_root() / "hit"


def ship(
    port_manifest: Manifest,
    out: Path,
    host: Host | None,
    *,
    mods_dir: Path | None = None,
    library_path: Path | None = None,
    source: str = "",
    brought: Brought | None = None,
) -> Deployment:
    """`port_manifest` as it is now, exported to `out` and deployed: the one way a module reaches
    the memory stick."""
    mods = mods_dir if mods_dir is not None else places.mods_dir()
    container = hit_tables.shipped(mods, port_manifest.port.name)  # as `inject` left it
    module = export(port_manifest, out, host, source, brought, container)
    done = deploy(module, mods, library_path)
    refresh_mod(port_manifest, mods)
    return done


def refresh_mod(port_manifest: Manifest, mods: Path) -> None:
    """The port's generated mod in `mods`, if it has one, as `port_manifest` is now."""
    port = port_manifest.port
    inject.refresh_port_mod(mods, port.name, port.pac, port.host_species)
