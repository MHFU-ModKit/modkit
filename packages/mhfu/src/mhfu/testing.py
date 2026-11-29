# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic overlays and extracted-game directories for tests, with no game data.

root = write_game(tmp_path, {files.em_overlay(75): overlay_image("em75.ovl", text, data)})
code, out, err = run_command(capsys, "moveset", "75", "--data", root)
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from . import addresses, files
from .cli import main
from .overlay import HEADER, MAGIC, TEXT, Overlay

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


def bare_overlay(name: str, load: int = LOAD) -> Overlay:
    """An overlay whose only code is a return."""
    return overlay_image(name, RETURN_AND_NOP, load=load)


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
