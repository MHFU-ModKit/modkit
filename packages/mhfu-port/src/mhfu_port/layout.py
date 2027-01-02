# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where each source clip of a port goes: the executor entry (the a1 that plays it) the manifest
gives it, else the one the packer picks.

The packer alone puts every clip whose id is under the host's capacity in the entry of its own id
(entry 100 + s plays slot s of streams 1, 3 and 5) and the rest, by id, in the free entries:
first those the host fills, which its own brain asks for, then the others from 0 up. No whole
clip goes to an entry the host plays on some body parts only (the Tigrex's 24 and 25), where it
would move one part. A manifest clip with a `slot` pins MHP3rd clip `source` (default: `slot`)
in that entry; the clip the packer had there takes the entry the pin freed, so a pin moves only
the clips it touches. A manifest clip without one only names its clip. One with a `start` pins
only those frames of its source, so a source can fill several entries; its pins free its packer
entry once, and the other clips they displace go to free entries. A clip with a `lift` is a copy
of its source for a jump (`brain.own` makes them): it takes the entry its `slot` names and displaces
nothing, its source keeping its own; `spare` lists the entries that can take one. What fills the
entries left over is `motion.build`'s.

The entries the host walks with (`hosts.HostRow.walk` and `limp`) are the ones the packer fills by
what a clip does: each with the donor's that goes forward at the pace nearest the host's own, in
exchange for the one it would hold (`laid`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

from mhfu import inject
from mhfu.entries import ENTRY_BANK, PART_STREAMS
from mhp_formats.anim import AnimPack, Clip

from . import donors, hosts, manifest
from .fk import entry_slot, part_clip
from .model import clip_key
from .motion import cut, filled
from .travel import KEY_STEP, Turn, pace

__all__ = [
    "LIB",
    "Layout",
    "LayoutError",
    "authored",
    "capacity",
    "clips",
    "for_manifest",
    "holder",
    "ids_of",
    "laid",
    "lua",
    "module_name",
    "moved",
    "name_clip",
    "names",
    "partial",
    "pin",
    "pinned",
    "place",
    "plan",
    "played",
    "source_of",
    "spare",
    "turns_lua",
    "turns_module_name",
    "where",
]

LIB = inject.LIB


class LayoutError(manifest.ManifestError):
    """A manifest clip that cannot go where it says."""


@dataclass(frozen=True)
class Layout:
    entries: dict[int, int]
    """Executor entry -> the donor's clip id."""
    placed: frozenset[int] = frozenset()
    """The entries the manifest names."""
    capacity: int = ENTRY_BANK
    partial: frozenset[int] = frozenset()
    """Entries the host plays on some body parts only."""
    unplaced: tuple[int, ...] = ()
    """Clips no entry was left for."""
    turns: dict[int, Turn] = field(default_factory=dict)
    """Entry -> what YAW turns while it plays; the build sets it."""
    frames: dict[int, int] = field(default_factory=dict)
    """Entry -> its clip's frames; `donors.Monster.layout` sets it."""
    cuts: dict[int, tuple[int, int]] = field(default_factory=dict)
    """Entry -> `(start, frames)` of the source it holds; an entry not here holds all of it."""
    lifts: dict[int, tuple[float, ...]] = field(default_factory=dict)
    """Entry -> the height over rest its cut's joint 0 gains at each of its clip frames."""
    ids: dict[int, int] = field(init=False, repr=False, compare=False)
    """The donor's clip id -> executor entry; a cut source's first cut."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "ids", ids_of(self.entries, self.cuts))

    def entry(self, clip: manifest.Clip) -> int | None:
        """Clip `clip`'s entry here: a cut's pin, else its source's; None where it holds neither."""
        entry = where(clip, self.ids)
        return entry if entry is not None and self.entries.get(entry) == clip.id else None


def capacity(host: AnimPack, species: int, rows: int | None = None) -> int:
    """The executor entries the host plays: `rows` (default its row's `entries`; without a row one
    bank, or up to the last entry its pack fills), within its pack's slots."""
    if rows is None:
        known = hosts.HOSTS.get(species)
        if known is None:
            rows = max(ENTRY_BANK, max(filled(host), default=-1) + 1)
        else:
            rows = known.entries
    return min(rows, _addressable(host))


def action(species: int, entry: int) -> int:
    """The action id the executor takes to play `entry` on the host, and the entry it plays: the
    rows that differ are swapped in pairs."""
    known = hosts.HOSTS.get(species)
    return entry if known is None else known.plays.get(entry, entry)


def _addressable(host: AnimPack) -> int:
    """Entries every part of the host can hold: each one's streams have a slot for it."""
    parts = _parts(host)
    position = 0
    while position < PART_STREAMS * ENTRY_BANK:
        for part in parts:
            stream_index, slot = entry_slot(part, position)
            if stream_index >= len(host.streams) or slot >= len(host.streams[stream_index]):
                return position
        position += 1
    return position


def _parts(host: AnimPack) -> list[int]:
    """The body parts the host animates: those with a clip in their first stream."""
    count = (len(host.streams) + PART_STREAMS - 1) // PART_STREAMS
    return [
        part
        for part in range(count)
        if any(clip is not None for clip in host.streams[PART_STREAMS * part])
    ]


def partial(host: AnimPack, entries: int) -> frozenset[int]:
    """Entries under `entries` that the host plays on some of its parts but not all."""
    parts = _parts(host)
    out = set()
    for entry in range(entries):
        held = sum(part_clip(host, part, entry) is not None for part in parts)
        if 0 < held < len(parts):
            out.add(entry)
    return frozenset(out)


def plan(
    clips: Mapping[str, manifest.Clip], ids: Collection[int], host: AnimPack, species: int
) -> Layout:
    """The layout of the donor's clips `ids` on `host`: the packer's, with the manifest's
    `clips` pinned. Raises `LayoutError` for a manifest clip the donor or the host cannot take."""
    cap = capacity(host, species)
    part = partial(host, cap)
    pins: dict[int, int] = {}
    beside: set[int] = set()
    cuts: dict[int, tuple[int, int]] = {}
    copies: dict[int, tuple[str, manifest.Clip]] = {}
    for name, clip in sorted(clips.items()):
        where = f"clips.{name}"
        if clip.id not in ids:
            raise LayoutError(f"{where}: the donor has no clip {clip.id}")
        if clip.slot is None:
            continue
        if not 0 <= clip.slot < cap:
            raise LayoutError(f"{where}: entry {clip.slot} is past the host's {cap}")
        if clip.slot in part:
            raise LayoutError(f"{where}: the host plays entry {clip.slot} on some body parts only")
        if clip.lift is not None:
            copies[clip.slot] = name, clip
            continue
        pins[clip.slot] = clip.id
        if clip.cut is not None:
            cuts[clip.slot] = clip.cut
        if clip.copy:
            beside.add(clip.slot)
    asked = set(filled(host))
    packed, left = _pack(ids, cap, part, asked)
    home = {cid: entry for entry, cid in packed.items()}
    pinned = {cid for entry, cid in pins.items() if entry not in beside}
    entries = dict(pins)
    entries.update(
        (entry, cid) for entry, cid in packed.items() if entry not in pins and cid not in pinned
    )
    for entry, (name, _) in copies.items():
        if entry in entries:
            raise LayoutError(f"clips.{name}: entry {entry} holds clip {entries[entry]}")
    displaced = []
    for entry in sorted(pins):
        cid = packed.get(entry)
        if cid is None or cid in pinned:
            continue
        freed = None if entry in beside else _freed(entry, pins, home)
        if freed is None or freed in entries or freed in copies:
            displaced.append(cid)
        else:
            entries[freed] = cid
    free = iter(_free(entries.keys() | part | copies.keys(), cap, asked))
    unplaced: list[int] = []
    for cid in [*displaced, *(clip for clip in left if clip not in pinned)]:
        target = next(free, None)
        if target is None:
            unplaced.append(cid)
        else:
            entries[target] = cid
    lifts = {}
    for entry, (_, clip) in copies.items():
        entries[entry] = clip.id
        if clip.cut is not None:
            cuts[entry] = clip.cut
        assert clip.lift is not None
        lifts[entry] = tuple(clip.lift)
    placed = dict(sorted(entries.items()))
    return Layout(
        placed,
        frozenset([*pins, *copies]),
        cap,
        part,
        tuple(unplaced),
        cuts=cuts,
        lifts=lifts,
    )


def laid(
    clips: Mapping[str, manifest.Clip], donor: Mapping[int, Clip], host: AnimPack, species: int
) -> Layout:
    """`plan` of the clips of `donor`, by id, with one that walks in each entry the host walks
    with; what the manifest places stays."""
    placed = plan(clips, donor, host, species)
    known = hosts.HOSTS.get(species)
    entries, kept = placed.entries, set(placed.placed)
    for walk in (known.walk, known.limp) if known else ():
        theirs = None if walk is None else part_clip(host, 0, walk)
        wanted = 0.0 if theirs is None else pace(theirs)
        if walk is None or wanted <= 0 or walk in kept:
            continue
        paces = {entry: pace(donor[cid]) for entry, cid in entries.items() if entry not in kept}
        walks = [entry for entry, found in paces.items() if found > 0]
        if not walks:
            break
        best = min(walks, key=lambda entry: (abs(math.log(paces[entry] / wanted)), entry))
        swapped = {best: entries[walk]} if walk in entries else {}
        entries = {**entries, **swapped, walk: entries[best]}
        kept.add(walk)
    return replace(placed, entries=dict(sorted(entries.items())))


def spare(
    clips: Mapping[str, manifest.Clip], ids: Collection[int], host: AnimPack, species: int
) -> list[int]:
    """The entries `clips` leave free for a lifted copy to take, those the host does not fill
    first (its own brain asks for those): the layout of `clips` without their copies, less every
    entry it holds."""
    kept = {clip_name: clip for clip_name, clip in clips.items() if clip.lift is None}
    held = plan(kept, ids, host, species)
    asked = set(filled(host))
    taken = held.entries.keys() | held.partial
    free = [entry for entry in range(held.capacity) if entry not in taken]
    return sorted(free, key=lambda entry: (entry in asked, entry))


def _free(taken: Collection[int], cap: int, asked: Collection[int]) -> list[int]:
    """Entries under `cap` not `taken`, those the host fills first."""
    return sorted(
        (entry for entry in range(cap) if entry not in taken),
        key=lambda entry: (entry not in asked, entry),
    )


def _pack(
    ids: Collection[int], cap: int, part: Collection[int], asked: Collection[int]
) -> tuple[dict[int, int], list[int]]:
    """The packer with no manifest: entry -> id, and the ids no entry is left for."""
    entries = {cid: cid for cid in sorted(ids) if cid < cap and cid not in part}
    free = iter(_free(entries.keys() | set(part), cap, asked))
    left: list[int] = []
    for cid in sorted(set(ids) - set(entries.values())):
        target = next(free, None)
        if target is None:
            left.append(cid)
        else:
            entries[target] = cid
    return entries, left


def _freed(entry: int, pins: Mapping[int, int], home: Mapping[int, int]) -> int | None:
    """The entry the chain of pins ending at `entry` frees: the packer's entry of the clip pinned
    there, followed back while another pin took it; None where the chain starts at a clip the
    packer had no entry for, or loops through a source pinned twice."""
    seen = set()
    while entry not in seen:
        seen.add(entry)
        src = home.get(pins[entry])
        if src is None or src not in pins:
            return src
        entry = src
    return None


def pinned(port_manifest: manifest.Manifest) -> Layout:
    """The manifest's pins alone: all that is known of a layout without the donor and host."""
    pins = {clip.slot: clip for clip in port_manifest.clips.values() if clip.slot is not None}
    cuts = {entry: clip.cut for entry, clip in pins.items() if clip.cut is not None}
    lifts = {entry: tuple(clip.lift) for entry, clip in pins.items() if clip.lift is not None}
    known = hosts.HOSTS.get(port_manifest.port.host_species)
    most = PART_STREAMS * ENTRY_BANK if known is None else known.entries
    entries = {entry: clip.id for entry, clip in pins.items()}
    return Layout(entries, capacity=most, cuts=cuts, lifts=lifts)


def ids_of(
    entries: Mapping[int, int], cuts: Mapping[int, tuple[int, int]] | None = None
) -> dict[int, int]:
    """The donor's clip id -> executor entry for `entries` (entry -> id). A clip in several entries
    (a derived jump rides its own) is known by the whole one before a cut, the first cut before a
    later, and the lowest entry among equals: the one resolution of every name and report."""
    held = cuts or {}
    last_first = sorted(entries, key=lambda entry: (held.get(entry, (0, 0)), entry), reverse=True)
    return {entries[entry]: entry for entry in last_first}


def where(clip: manifest.Clip, ids: Mapping[int, int]) -> int | None:
    """Clip `clip`'s entry: a cut's pin, else what a layout's `ids` say, else its pin."""
    return clip.slot if clip.start is not None else ids.get(clip.id, clip.slot)


def played(placed: Layout, donor: Mapping[int, Clip], entry: int) -> Clip | None:
    """The donor clip entry `entry` plays: `donor`'s by id, cut where `placed` cuts it; None where
    the donor lacks it. Raises `LayoutError` for a cut past the clip."""
    cid = placed.entries.get(entry)
    whole = None if cid is None else donor.get(cid)
    if whole is None or entry not in placed.cuts:
        return whole
    try:
        return cut(whole, *placed.cuts[entry])
    except ValueError as err:
        raise LayoutError(f"entry {entry}, clip {cid}: {err}") from None


def clips(placed: Layout, donor: Mapping[int, Clip]) -> dict[int, Clip]:
    """Entry -> the clip it `played`, for every entry whose clip the donor has."""
    return {
        entry: clip
        for entry in placed.entries
        if (clip := played(placed, donor, entry)) is not None
    }


def holder(port_manifest: manifest.Manifest, cid: int) -> str | None:
    """The name of the manifest clip that names donor clip `cid`, its copies apart."""
    return next(
        (
            clip_name
            for clip_name, clip in port_manifest.clips.items()
            if clip.id == cid and not clip.beside
        ),
        None,
    )


def name_clip(port_manifest: manifest.Manifest, name: str, cid: int) -> None:
    """Names donor clip `cid` `clips.<name>`, renaming the clip that already names it and
    keeping its pin; a new name pins nothing. Raises `ManifestError` for a name another clip
    has."""
    held = holder(port_manifest, cid)
    if name in port_manifest.clips and name != held:
        raise manifest.ManifestError(
            f"clips.{name} already names clip {port_manifest.clips[name].id}"
        )
    if held is None:
        port_manifest.clips[name] = manifest.Clip(source=cid)
    elif held != name:
        port_manifest.rename_clip(held, name)


def pin(port_manifest: manifest.Manifest, name: str, cid: int, entry: int) -> None:
    """Places donor clip `cid` in `entry` as `clips.<name>` (`name_clip`, then the pin)."""
    name_clip(port_manifest, name, cid)
    clip = port_manifest.clips[name]
    clip.slot, clip.source = entry, None if cid == entry else cid


def place(port_manifest: manifest.Manifest, now: Layout, cid: int, entry: int, name: str) -> None:
    """`pin`s `cid` in `entry`. A clip pinned there swaps into `cid`'s entry in `now`; one the
    packer put there takes the entry the pin frees."""
    there = now.entries.get(entry)
    held = None if there is None or there == cid else holder(port_manifest, there)
    if there is not None and held is not None and port_manifest.clips[held].slot is not None:
        back = now.ids.get(cid)
        if back is None:
            raise LayoutError(f"entry {entry} holds clips.{held}, and clip {cid} has no entry")
        pin(port_manifest, held, there, back)
    pin(port_manifest, name, cid, entry)


def moved(before: Layout, after: Layout) -> dict[int, tuple[int | None, int | None]]:
    """Clip id -> (entry before, entry after), for the clips whose entry changed."""
    ids = before.ids.keys() | after.ids.keys() | set(before.unplaced) | set(after.unplaced)
    out = {cid: (before.ids.get(cid), after.ids.get(cid)) for cid in sorted(ids)}
    return {
        cid: before_after for cid, before_after in out.items() if before_after[0] != before_after[1]
    }


def for_manifest(
    port_manifest: manifest.Manifest, ids: Mapping[int, Clip], host: AnimPack
) -> Layout:
    """The layout of the manifest's clips over `host`; `ids` are the donor's clips by id."""
    return laid(port_manifest.clips, ids, host, port_manifest.port.host_species)


def names(port_manifest: manifest.Manifest, layout: Layout) -> dict[int, str]:
    """Entry -> the clip's name: the manifest's, else `clip_key(entry)` where no clip has it."""
    given = {
        entry: clip_name
        for clip_name, clip in port_manifest.clips.items()
        if (entry := layout.entry(clip)) is not None
    }
    taken = set(given.values())
    out = {}
    for entry in layout.entries:
        name = given.get(entry, clip_key(entry))
        if entry in given or name not in taken:
            out[entry] = name
    return out


def module_name(port_manifest: manifest.Manifest) -> str:
    """The Lua module `mhfu_port`'s `P.define` requires for the port's clips."""
    return inject.port_module(port_manifest.port.name, "clips")


def authored(port_manifest: manifest.Manifest, placed: Layout) -> dict[int, float]:
    """Entry -> the manifest's `turn` of the clip it holds."""
    out = {}
    for clip in port_manifest.clips.values():
        entry = placed.entry(clip)
        if clip.turn is not None and entry is not None:
            out[entry] = clip.turn
    return out


def turns_module_name(port_manifest: manifest.Manifest) -> str:
    """The Lua module with the port's turn curves, which no mod needs: moves carry their own."""
    return inject.port_module(port_manifest.port.name, "turns")


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def source_of(port_manifest: manifest.Manifest) -> str:
    """The manifest as a generated module's header names it."""
    return (
        f"ports/{port_manifest.path.name}"
        if port_manifest.path is not None
        else f"the {port_manifest.port.name} manifest"
    )


def lua(port_manifest: manifest.Manifest, layout: Layout) -> str:
    """The module: each clip's name -> its executor entry, and the donor's id it holds."""
    named = names(port_manifest, layout)
    game = donors.game(port_manifest.source.game)
    out = [
        f"-- {module_name(port_manifest)}, GENERATED by mhfu-port from {source_of(port_manifest)}: "
        f"{len(layout.entries)}"
        " clips of",
        f"-- {game.files(port_manifest.source)} by executor entry. Do not edit: rebuild. "
        "mhfu_port's",
        "-- P.define reads it as the port's clips (name -> entry).",
        "return {",
    ]
    for entry, cid in layout.entries.items():
        name = named.get(entry)
        if name is None:
            continue
        key = name if _IDENT.fullmatch(name) else f'["{name}"]'
        played_by = action(port_manifest.port.host_species, entry)
        out.append(f"  {key} = {played_by},  -- {game.name} {cid}{_frames(layout.cuts.get(entry))}")
    return "\n".join([*out, "}", ""])


def _frames(cut: tuple[int, int] | None) -> str:
    return "" if cut is None else f", frames {cut[0]}..{cut[0] + cut[1]}"


def turns_lua(port_manifest: manifest.Manifest, layout: Layout) -> str:
    """The turns module: entry -> YAW while it plays. `mhfu move play --curve` reads it."""
    return "\n".join(
        [
            f"-- {turns_module_name(port_manifest)}, GENERATED by mhfu-port from "
            f"{source_of(port_manifest)}: entry -> YAW"
            " while it plays,",
            f"-- 4 hex digits (0x10000 a turn) every {KEY_STEP} clip frames, the last at its end."
            " Do not edit: rebuild.",
            "return {",
            *(
                f'  [{action(port_manifest.port.host_species, entry)}] = "{turn.lua()}",'
                for entry, turn in sorted(layout.turns.items())
            ),
            "}",
            "",
        ]
    )
