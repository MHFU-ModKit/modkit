# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's hit tables as the game takes them: `plan` turns the manifest and the host species'
intel into byte writes, and two routes apply them as given.

The plan owns where every record goes and what is refused: the hurtboxes over the set the host
species walks, then a sentinel, at most that set's record count; the grid over the species'
state blocks; each hitbox set over the host's set of that index, at most its count; each attack
record's named levers, one byte each. Every write carries guards, bytes the game must already
hold (the pointer that leads to the table, the host set's own sentinel) that no write changes:
another or a relocated overlay fails them, and then nothing is written.

A port with a `[brain]` is planned from `expanded`: the manifest with the spare attack records
its own moves play (`mhfu_port.brain.own`), which are never saved.

The routes: `<name>_hit.lua` on the memory stick, which the framework's `mhfu_port.lua` applies
once the port is live in-area and re-applies after a reload (`export`, `ship`), and `push`,
which writes through the debugger and reads back. The module is regenerated, never edited, and
carries a content id the log names.
"""

from __future__ import annotations

import hashlib
import shutil
import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from mhfu import addresses, hitzone
from mhfu.em.intel import SpeciesIntel
from mhfu.writes import Plan, Write
from mhfu_port import manifest
from mhfu_port.brain import own
from mhfu_port.data import Data
from mhfu_port.manifest import Hitbox, Hurtbox, Manifest, ManifestError

from mhfu_studio.shell import places

LIBRARY = "mhfu_port.lua"
"""The library the module requires; a stale copy on the memory stick does not know the plan,
so `deploy` keeps it in step."""
LIB_SUBDIR = "lib"
"""Where `require` finds it, under the mods directory."""
SHAPE_ID = {"sphere": 0, "capsule": 1}
LEVERS = {
    "power": addresses.ATTACK_RECORD.POWER,
    "element": addresses.ATTACK_RECORD.ELEMENT,
    "volume": addresses.ATTACK_RECORD.VOLUME_SET,
    "kind": addresses.ATTACK_RECORD.KIND,
    "active": addresses.ATTACK_RECORD.UNKNOWN_01,
}
"""The attack record bytes a manifest may set; `active` is the byte the struct leaves unnamed at
+0x01, which counts the frames the node is active (measured)."""
WORD = 4
"""Bytes per group in the module's hex."""


def library() -> Path:
    """The checkout's `framework/lua/lib/mhfu_port.lua`."""
    path = Path(__file__).resolve().parents[5] / "framework" / "lua" / "lib" / LIBRARY
    if not path.is_file():
        raise FileNotFoundError(f"no {LIBRARY} beside this studio: pass --library")
    return path


def _pack(volume: Hurtbox | Hitbox, row: int, part: int) -> bytes:
    """A sphere ships zeros for its far end."""
    off = volume.offset or [0.0, 0.0, 0.0]
    far = (volume.far or [0.0, 0.0, 0.0]) if volume.is_capsule else [0.0, 0.0, 0.0]
    shape = SHAPE_ID[volume.shape]
    return hitzone.pack(
        volume.bone, shape, row, part, volume.flags, volume.radius, _vector3(off), _vector3(far)
    )


def _vector3(values: list[float]) -> tuple[float, float, float]:
    return float(values[0]), float(values[1]), float(values[2])


def volume(hurtbox: Hurtbox) -> bytes:
    """A hurtbox's record."""
    return _pack(hurtbox, hurtbox.hitzone_row or 0, hurtbox.part or 0)


def attack_volume(hitbox: Hitbox) -> bytes:
    """An attack volume's record: row and part zero."""
    return _pack(hitbox, 0, 0)


def _u32(value: int) -> bytes:
    return struct.pack("<I", value)


@dataclass(frozen=True)
class AttackTables:
    """Where the host overlay keeps its attack data."""

    handle_va: int
    """The overlay's word that holds `records_va`."""
    records_va: int
    record_count: int
    volumes_va: int
    """The set-pointer table, one u32 per set."""
    sets: Mapping[int, tuple[int, int]] = field(default_factory=dict)
    """Set -> (its address, its record count: what fits in place)."""

    @property
    def set_count(self) -> int:
        return len(self.sets)


@dataclass(frozen=True)
class Host:
    """Where the host species keeps its hit data: static addresses from its intel."""

    species: int
    hurtboxes: int | None = None
    """The set the species walks."""
    capacity: int | None = None
    grid_table: int | None = None
    grids: tuple[int, ...] = ()
    attacks: AttackTables | None = None

    @property
    def row(self) -> int:
        return int(addresses.SPECIES_TABLE + self.species * addresses.SPECIES.stride)

    @property
    def label(self) -> str:
        return f"host em{self.species:02d}"


def host(intel: SpeciesIntel | None) -> Host | None:
    """What `plan` needs from `intel`; None without intel."""
    if intel is None:
        return None
    parts_intel, tables = intel.parts, None
    table = intel.attacks.primary if intel.attacks.present else None
    if table is not None and table.volume_table_va is not None:
        sets = {
            attack_set.index: (attack_set.address, attack_set.capacity) for attack_set in table.sets
        }
        tables = AttackTables(
            table.handle_va, table.records_va, len(table.attacks), table.volume_table_va, sets
        )
    return Host(
        intel.host_species,
        parts_intel.active_set_va if parts_intel.present else None,
        parts_intel.capacity if parts_intel.present else None,
        parts_intel.state_table if parts_intel.has_grid else None,
        tuple(state.address for state in parts_intel.states),
        tables,
    )


def sets_of(port_manifest: Manifest) -> dict[int, list[Hitbox]]:
    """The hitboxes by set, in file order within a set."""
    out: dict[int, list[Hitbox]] = {}
    for hitbox in port_manifest.hitboxes:
        out.setdefault(hitbox.set, []).append(hitbox)
    return dict(sorted(out.items()))


def content_id(port_manifest: Manifest) -> str:
    """Eight hex digits over the tables."""
    digest = hashlib.sha1()
    for hurtbox in port_manifest.hurtboxes:
        digest.update(volume(hurtbox))
    for zone in port_manifest.hitzones:
        for row in zone.rows:
            digest.update(bytes(x & 0xFF for x in row))
    for set_index, vols in sets_of(port_manifest).items():
        digest.update(b"set%d:" % set_index)
        for hitbox in vols:
            digest.update(attack_volume(hitbox))
    for attack in port_manifest.attacks:
        more = (
            ""
            if attack.kind is None and attack.active is None
            else f",{attack.kind},{attack.active}"
        )
        digest.update(
            f"atk{attack.id}:{attack.power},{attack.element},{attack.volume}{more};".encode()
        )
    return digest.hexdigest()[:8]


def has_tables(port_manifest: Manifest) -> bool:
    """`port_manifest` authors something the plan writes."""
    return bool(
        port_manifest.hurtboxes
        or port_manifest.hitzones
        or port_manifest.hitboxes
        or port_manifest.attacks
    )


def derives(port_manifest: Manifest) -> bool:
    """`port_manifest`'s `[brain]` has own moves to derive (one the manifest defines itself is not),
    whose spare attack records `expanded` adds."""
    return port_manifest.brain is not None and any(
        manifest.own_name(pair) not in port_manifest.moves
        for pair in own.pairs(port_manifest.brain)
    )


def expanded(
    port_manifest: Manifest,
    games: Callable[[], Data],
    source: str = "",
    report: own.Report | None = None,
) -> tuple[Manifest, str]:
    """`port_manifest` as the plan takes it, and the source line for the module's header. A port
    with a `[brain]` gets the spare attack records and volumes its own moves play, derived from
    `games()` (read only then); `ManifestError` where the derivation fails. Any other
    `port_manifest` is returned as it is."""
    if not derives(port_manifest):
        return port_manifest, source
    out = own.expanded(port_manifest, games(), report)
    return out, (source or source_of(port_manifest)) + " + the donor's spare attack records"


def module_name(port_manifest: Manifest) -> str:
    return f"{port_manifest.port.name}_hit.lua"


def source_of(port_manifest: Manifest) -> str:
    """The manifest as the module's header names it."""
    name = (
        port_manifest.path.name
        if port_manifest.path is not None
        else f"{port_manifest.port.name}.toml"
    )
    return f"ports/{name}"


def check(port_manifest: Manifest, host: Host | None, source: str = "") -> None:
    """Raises `ManifestError` with why `port_manifest` cannot be written over `host`."""
    source = source or source_of(port_manifest)
    name = f"host em{port_manifest.port.host_species:02d}"
    if not has_tables(port_manifest):
        raise ManifestError(f"{source} authors no hurtbox, hitzone, hitbox or attack to ship")
    attacks = host.attacks if host is not None else None
    if (port_manifest.hitboxes or port_manifest.attacks) and attacks is None:
        raise ManifestError(
            f"{source} authors hitboxes or attacks but the host's attack table addresses are "
            f"unknown: build the {name} intel so the runtime knows where to write"
        )
    if port_manifest.hurtboxes and (
        host is None or host.hurtboxes is None or host.capacity is None
    ):
        raise ManifestError(
            f"{source} authors hurtboxes but the set {name} walks is unknown: build its intel"
        )
    if port_manifest.hitzones and (host is None or host.grid_table is None or not host.grids):
        raise ManifestError(f"{source} authors a hitzone grid but {name} has none known")
    if attacks is None:
        return
    for hitbox in port_manifest.hitboxes:
        if hitbox.set not in attacks.sets:
            raise ManifestError(
                f"{source}: hitbox set {hitbox.set}, {name} has {attacks.set_count} volume set(s) "
                f"(0..{attacks.set_count - 1})"
            )
    for attack in port_manifest.attacks:
        if not 0 <= attack.id < attacks.record_count:
            raise ManifestError(
                f"{source}: attack id {attack.id}, {name} has {attacks.record_count} record(s)"
            )
        if attack.volume is not None and attack.volume not in attacks.sets:
            raise ManifestError(
                f"{source}: attack id {attack.id} volume {attack.volume}, {name} has "
                f"{attacks.set_count} set(s)"
            )


def _set(
    what: str, address: int, rows: list[tuple[bytes, str]], cap: int, pointer: int, notes: list[str]
) -> Write:
    """A volume set written in place: at most `cap` records, then a sentinel; guarded by the
    pointer that leads to it and the host set's own sentinel, which stays where it is."""
    if len(rows) > cap:
        notes.append(
            f"{what}: {len(rows)} volume(s), the host's set holds {cap}: the rest left out"
        )
    pieces = (*rows[:cap], (hitzone.SENTINEL, "end of set"))
    guards = ((pointer, _u32(address)), (address + cap * hitzone.STRIDE, hitzone.SENTINEL[:2]))
    return Write(what, address, pieces, guards)


def _hit_label(hitbox: Hitbox) -> str:
    return hitbox.label or (
        "node-space" if hitbox.is_node_space else "marker" if hitbox.is_marker else ""
    )


def plan(port_manifest: Manifest, host: Host | None, source: str = "") -> Plan:
    """Every write `port_manifest` makes over `host`, in game order; `ManifestError` when it
    cannot."""
    check(port_manifest, host, source)
    assert host is not None  # check refuses a table without its host
    writes: list[Write] = []
    notes: list[str] = []
    if port_manifest.hurtboxes:
        assert host.hurtboxes is not None and host.capacity is not None
        rows = [
            (volume(hurtbox), hurtbox.label or ("marker" if hurtbox.is_marker else ""))
            for hurtbox in port_manifest.hurtboxes
        ]
        pointer = host.row + addresses.SPECIES.HURTBOX_SET
        writes.append(_set("hurtboxes", host.hurtboxes, rows, host.capacity, pointer, notes))
    if port_manifest.hitzones:
        assert host.grid_table is not None
        count = min(len(port_manifest.hitzones), len(host.grids))
        if len(port_manifest.hitzones) != len(host.grids):
            notes.append(
                f"grid: {len(port_manifest.hitzones)} state(s), {host.label} has "
                f"{len(host.grids)}: {count} written"
            )
        table = ((host.row + addresses.SPECIES.HITZONE_STATES, _u32(host.grid_table)),)
        for state_index, zone in enumerate(port_manifest.hitzones[:count]):
            pieces = tuple(
                (bytes(row), zone.name if row_index == 0 else "")
                for row_index, row in enumerate(zone.rows)
            )
            entry = (host.grid_table + 4 * state_index, _u32(host.grids[state_index]))
            writes.append(
                Write(f"grid state {state_index}", host.grids[state_index], pieces, (*table, entry))
            )
    attacks = host.attacks
    if attacks is not None:
        for set_index, vols in sets_of(port_manifest).items():
            address, cap = attacks.sets[set_index]
            rows = [(attack_volume(hitbox), _hit_label(hitbox)) for hitbox in vols]
            writes.append(
                _set(
                    f"attack set {set_index}",
                    address,
                    rows,
                    cap,
                    attacks.volumes_va + 4 * set_index,
                    notes,
                )
            )
        handle = ((attacks.handle_va, _u32(attacks.records_va)),)
        for attack in port_manifest.attacks:
            record = attacks.records_va + attack.id * addresses.ATTACK_RECORD.step
            for lever, off in LEVERS.items():
                value = getattr(attack, lever)
                if value is not None:
                    piece = ((bytes([value]), attack.label),)
                    writes.append(Write(f"attack {attack.id} {lever}", record + off, piece, handle))
    return Plan(tuple(writes), tuple(notes))


# --- the module ---


def _hex(data: bytes) -> str:
    return " ".join(
        data[offset : offset + WORD].hex().upper() for offset in range(0, len(data), WORD)
    )


def _lua_str(state: str) -> str:
    return '"' + state.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _note(label: str) -> str:
    return f"  -- {' '.join(label.split())}" if label.strip() else ""


def lua_hit_module(port_manifest: Manifest, host: Host | None, source: str = "") -> str:
    """The module's text: `plan` as data for `P.hit()`."""
    name = port_manifest.port.name
    source = source or source_of(port_manifest)
    module_plan = plan(port_manifest, host, source)
    mod = f"{name}_hit"
    out = [
        f"-- {mod}.lua, GENERATED by `studio port hit` from {source}",
        f"-- ({len(port_manifest.hurtboxes)} volume(s), {len(port_manifest.hitzones)} grid "
        f"state(s), {len(sets_of(port_manifest))} "
        f"attack set(s), {len(port_manifest.attacks)} attack record(s), id "
        f"{content_id(port_manifest)}). Do not edit: "
        "re-export.",
        "-- The studio computed every write from the host's tables "
        f"(em{port_manifest.port.host_species:02d})."
        " mhfu_port.lua's",
        "-- P.hit() puts each `data` at `at` once every `guard` reads back as given, and writes",
        "-- nothing while one does not (another overlay, or a relocated one).",
        *(f"-- {note}" for note in module_plan.notes),
        "",
        'local port = require("mhfu_port")',
        "",
        f'port.mod("{mod}", function(P)',
        f'  P.hit("{name}", {{',
        f"    species = {port_manifest.port.host_species},",
        f'    id = "{content_id(port_manifest)}",',
    ]
    if module_plan.notes:
        out.append(f"    notes = {{ {', '.join(_lua_str(note) for note in module_plan.notes)} }},")
    out.append("    writes = {")
    for write in module_plan.writes:
        guard = ", ".join(
            f'{{ 0x{address:08X}, "{_hex(data)}" }}' for address, data in write.guards
        )
        out.append(
            f"      {{ what = {_lua_str(write.what)}, at = 0x{write.address:08X}, "
            f"guard = {{ {guard} }},"
        )
        out.append("        data = {")
        out += [f'          "{_hex(data)}",{_note(label)}' for data, label in write.pieces]
        out.append("        } },")
    return "\n".join([*out, "    },", "  })", "end)", ""])


def export(port_manifest: Manifest, out: Path | None, host: Host | None, source: str = "") -> Path:
    """Write the module to `out`, by default `module_name` here."""
    path = out or Path(module_name(port_manifest))
    text = lua_hit_module(port_manifest, host, source)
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
    """Copy `source` to `mods/lib/` when they differ, and drop a copy left in `mods/` itself,
    where it would run as a mod; the destination when it copied."""
    (mods_dir / LIBRARY).unlink(missing_ok=True)
    dst = mods_dir / LIB_SUBDIR / LIBRARY
    if dst.is_file() and dst.read_bytes() == source.read_bytes():
        return None
    dst.parent.mkdir(exist_ok=True)
    shutil.copyfile(source, dst)
    return dst


def deploy(
    path: Path, mods_dir: Path | None = None, library_path: Path | None = None
) -> Deployment:
    """Copy the module beside the other mods on the memory stick, and the library when the
    memory stick's is behind. A running game hot-reloads both."""
    mods = mods_dir if mods_dir is not None else places.mods_dir()
    if not mods.is_dir():
        raise FileNotFoundError(f"no mods directory at {mods}")
    lib = library_path or library()
    dst = mods / path.name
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
) -> Deployment:
    """`port_manifest` as it is now, exported to `out` and deployed: the one way a module reaches
    the memory stick."""
    return deploy(export(port_manifest, out, host, source), mods_dir, library_path)
