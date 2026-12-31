# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic overlays and extracted-game directories for tests, with no game data.

root = write_game(tmp_path, {files.em_overlay(75): overlay_image("em75.ovl", text, data)})
code, out, err = run_command(capsys, "moveset", "75", "--data", root)
"""

from __future__ import annotations

import ctypes
import struct
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any

from . import addresses, files
from .cli import main
from .memory import Image, Space
from .overlay import HEADER, MAGIC, TEXT, Overlay
from .points import Vec3
from .stage import NO_SLOT, Exit

__all__ = [
    "CENSUS_LOG",
    "CountedStops",
    "Counting",
    "LOAD",
    "RAM_BASE",
    "RAM_SIZE",
    "bare_overlay",
    "em_files",
    "hit_block",
    "overlay_image",
    "run_command",
    "stage_exit",
    "stage_overlay",
    "struct_type",
    "words_text",
    "write_game",
]

RAM_BASE = addresses.RAM.start + 0x80_0000
"""Start of user memory; the kernel partition below it is never read."""
RAM_SIZE = 0x180_0000
LOAD = 0x0010_0000
"""Where the synthetic overlays load unless told otherwise (every em overlay shares one)."""
RETURN_AND_NOP = struct.pack("<2I", 0x03E0_0008, 0)
"""`jr ra; nop`: the text of an overlay with nothing in it."""
CENSUS_LOG = """\
[lua] loaded mod brute_dmg.lua
[state] main=0 sub=1 (a1=5) t=10 d=1
[brute] t=10 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=500
[brute] t=11 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=510
[state] main=2 sub=2 (a1=7) t=30 d=2
[brute] t=31 sec=100/100 SAME out=2 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=700
[state] main=0 sub=1 (a1=6) t=31 d=3
[state] main=4 sub=15 (a1=9) t=200 d=4
[state] main=0 sub=1 (a1=5) t=201 d=5
"""
"""A framework log of state transitions and brute samples, for the census parser."""


class Counting(Space):
    """A memory that records every read it is asked for, as (address, size)."""

    def __init__(self, images: list[Image]) -> None:
        super().__init__(images)
        self.reads: list[tuple[int, int]] = []

    def read(self, address: int, size: int) -> bytes:
        """Noted, then read."""
        self.reads.append((address, size))
        return super().read(address, size)

    def unpack(self, fmt: struct.Struct, address: int) -> tuple[Any, ...]:
        """Noted as one read; a Space unpacks without `read`, Live does not."""
        self.reads.append((address, fmt.size))
        return super().unpack(fmt, address)


class CountedStops(Space):
    """Memory that counts how often its use would stop a running game: per request, or once for
    a `paused` block."""

    stops, still = 0, False

    def image(self, address: int) -> Image:
        """Every read and write asks for its image: one stop each unless `paused`."""
        self.stops += not self.still
        return super().image(address)

    @contextmanager
    def paused(self) -> Iterator[None]:
        """One stop for the whole block; a nested one adds none."""
        self.stops += not self.still
        before, self.still = self.still, True
        try:
            yield
        finally:
            self.still = before


def overlay_image(
    name: str,
    text: bytes,
    data: bytes = b"",
    *,
    load: int = LOAD,
    bss: int = 0,
    overlay_id: int = 1,
    ctors: tuple[int, int] = (0, 0),
    tail: bytes = b"",
) -> Overlay:
    """An MWo3 overlay `name` of `text`, `data` and `tail` (disc padding), loaded at `load`.

    `bss` bytes of bss; `ctors` is the ctor list's (start, end) address.
    """
    header = HEADER.pack(MAGIC, overlay_id, load, len(text), len(data), bss, *ctors)
    return Overlay((header + name.encode()).ljust(TEXT, b"\0") + text + data + tail, name)


def words_text(words: Sequence[int], *, lead: int = 0) -> bytes:
    """`words` as little-endian code, after `lead` zero bytes (0x40 for an overlay's text)."""
    return bytes(lead) + struct.pack(f"<{len(words)}I", *words)


def bare_overlay(name: str, load: int = LOAD) -> Overlay:
    """An overlay whose only code is a return."""
    return overlay_image(name, RETURN_AND_NOP, load=load)


def stage_exit(
    target: int = 0,
    trigger: Vec3 = (0.0, 0.0, 0.0),
    radius: float = 0.0,
    height: float = 0.0,
    dest: Vec3 = (0.0, 0.0, 0.0),
    yaw: int = 0,
    *,
    at: int = 0,
    end: Vec3 | None = None,
) -> Exit:
    """A STAGE_EXIT record at address `at`; `end` makes it a capsule."""
    stage_exit = Exit(Image(bytes(addresses.STAGE_EXIT.size or 0), at), at)
    stage_exit.target, stage_exit.trigger, stage_exit.radius = target, trigger, radius
    stage_exit.height, stage_exit.dest, stage_exit.yaw = height, dest, yaw
    if end is not None:
        stage_exit.flag, stage_exit.end = 1, end
    return stage_exit


def stage_overlay(
    name: str = "stage001.ovl",
    *,
    exits: Sequence[Exit] = (),
    spheres: Sequence[bytes] = (),
    surfaces: Sequence[int] = (0x1, 0x80),
    wall_classes: Sequence[int] = (0, 0, 0),
    load: int = LOAD,
    tail: bytes = b"",
) -> Overlay:
    """A stage overlay with a parameter object: its only code is the getter returning it, 0x40
    into the data; `surfaces` end the data, so the table reads on into the bss."""
    fields = addresses.STAGE_PARAMS
    params_at, exits_at, spheres_at, surfaces_at = 0x40, 0x100, 0x180, 0x1E0
    data_start = load + TEXT + 0x20
    params = data_start + params_at
    high, low = (params + 0x8000) >> 16, params & 0xFFFF
    # lui v0, high; jr ra; addiu v0, v0, low
    text = words_text([0x3C02_0000 | high, 0x03E0_0008, 0x2442_0000 | low, *[0] * 5])
    data = bytearray(0x200)
    for field, value in (
        (fields.SURFACES, data_start + surfaces_at),
        (fields.SPHERES, data_start + spheres_at),
        (fields.EXITS, data_start + exits_at),
    ):
        struct.pack_into("<I", data, params_at + field, value)
    struct.pack_into(f"<{len(wall_classes)}I", data, params_at + fields.WALL_CLASSES, *wall_classes)
    struct.pack_into("<10H", data, params_at + fields.SLOTS, 1, 2, 3, *[NO_SLOT] * 7)
    data[params_at + fields.EXIT_COUNT] = len(exits)
    data[params_at + fields.SPHERE_COUNT] = len(spheres)
    records = b"".join(record.mem.read(record.base, addresses.STAGE_EXIT.step) for record in exits)
    for start, block in (
        (exits_at, records),
        (spheres_at, b"".join(spheres)),
        (surfaces_at, words_text(surfaces)),
    ):
        data[start : start + len(block)] = block
    return overlay_image(name, text, bytes(data), load=load, bss=0x40, tail=tail)


def em_files(overlay: Overlay, species: Iterable[int] = files.EM_SPECIES) -> dict[int, Overlay]:
    """`overlay` as the overlay file of each of `species`, for `write_game`."""
    return {files.em_overlay(number): overlay for number in species}


def write_game(root: Path, overlays: Mapping[int, Overlay | bytes]) -> str:
    """Write each file id's overlay or raw bytes under `root/data_files`, and return `root`."""
    game = files.Extracted(root)
    for file_id, content in overlays.items():
        path = game.path(file_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.file if isinstance(content, Overlay) else content)
    return str(root)


def run_command(capsys: Any, *argv: str) -> tuple[int, str, str]:
    """Run `mhfu <argv>`, returning its exit code, stdout and stderr (`capsys` is pytest's)."""
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


_CTYPES: dict[str, Any] = {
    "B": ctypes.c_uint8,
    "b": ctypes.c_int8,
    "H": ctypes.c_uint16,
    "h": ctypes.c_int16,
    "I": ctypes.c_uint32,
    "i": ctypes.c_int32,
    "f": ctypes.c_float,
}
"""The ctypes type of each `struct` format character addresses.BASE_TYPE_FORMATS uses."""


@cache
def struct_type(name: str, anonymous: tuple[str, ...] = ()) -> type[ctypes.Structure]:
    """The ctypes layout of the addresses.toml struct `name`, fields lower-cased.

    The offsets and size are the file's own (rendered into C by `render_c`), checked here; a
    struct whose fields overlap (ENTITY) has no layout and raises ValueError.
    A nested struct is a field of its own type; those named in `anonymous` (lower-case)
    expose their fields on the outer struct instead.
    """
    struct_entry = addresses.table().structs[name]
    members: list[tuple[str, Any]] = []
    end = 0
    for field in sorted(struct_entry.fields.values(), key=int):
        base = field.type.partition("[")[0]
        if base in addresses.BASE_TYPE_FORMATS:
            element = addresses.BASE_TYPE_FORMATS[base]
            kind = _CTYPES[element[-1]]
            if element[:-1]:
                kind = kind * int(element[:-1])
        else:
            kind = struct_type(base)
        if field.count:
            kind = kind * field.count
        if int(field) < end:
            raise ValueError(f"struct {name}: {field.name} overlaps the field before it")
        if int(field) > end:
            members.append((f"_pad{end:X}", ctypes.c_uint8 * (int(field) - end)))
        members.append((field.name.lower(), kind))
        end = int(field) + ctypes.sizeof(kind)
    if struct_entry.size and struct_entry.size > end:
        members.append((f"_pad{end:X}", ctypes.c_uint8 * (struct_entry.size - end)))
    layout: type[ctypes.Structure] = type(
        name.title().replace("_", ""),
        (ctypes.Structure,),
        {"_fields_": members, "_anonymous_": tuple(anonymous)},
    )
    wrong = [
        field.name
        for field in struct_entry.fields.values()
        if getattr(layout, field.name.lower()).offset != int(field)
    ]
    if wrong or (struct_entry.size and ctypes.sizeof(layout) != struct_entry.size):
        raise ValueError(f"struct {name} does not lay out as ctypes does: {wrong or 'size'}")
    return layout


def hit_block(
    port: str,
    base: int,
    number: int = addresses.OWN_SPECIES,
    body: bytes = b"",
    attacks: int = 0,
    sets: int = 0,
    hurtboxes: int = 0,
) -> list[tuple[int, bytes]]:
    """(address, bytes) of `port`'s HIT_BLOCK at `base` with `body` behind it, and of the row of
    `number` whose hurtbox pointer leads `hurtboxes` bytes into the body."""
    header = addresses.HIT_BLOCK
    head = bytearray(header.step)
    size = header.step + len(body) + addresses.HIT_VOLUME.step
    struct.pack_into("<II", head, header.CANARY, addresses.BLOCK_CANARY, size)
    head[header.NAME : header.NAME + len(port)] = port.encode()
    struct.pack_into("<HH", head, header.ATTACKS, attacks, sets)
    row = addresses.SPECIES_TABLE + number * addresses.SPECIES.stride
    pointer = struct.pack("<I", base + header.step + hurtboxes)
    return [(base, bytes(head) + body), (row + addresses.SPECIES.HURTBOX_SET, pointer)]
