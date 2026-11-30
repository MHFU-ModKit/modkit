# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""MWo3 overlays, the game's loadable code modules (game_task, game_sub, em*, stage*), each
mapped at the address it loads to."""

from __future__ import annotations

import struct
from pathlib import Path

from .memory import Image

__all__ = ["HEADER", "MAGIC", "Overlay", "TEXT"]

HEADER = struct.Struct("<4sIIIIIII")
"""magic, id, load, text size, data size, bss size, ctor start, ctor end; the name follows at 32."""
MAGIC = b"MWo3"
TEXT = 0x40
"""The text section follows the 64-byte header; its first 64 bytes are zero, so the first
instruction is at 0x80. Data and the ctor list follow text directly."""


class Overlay(Image):
    """An overlay as the game holds it: header at `load`, text at `load + TEXT`, then data and a
    zeroed bss. The file's tail past its data is disc padding; `file` keeps the raw bytes."""

    def __init__(self, data: bytes, name: str = "") -> None:
        if not self.sniff(data):
            raise ValueError(f"{name or 'data'} is not an MWo3 overlay")
        (_, self.id, load, text_size, data_size, bss_size, ctor_start, ctor_end) = (
            HEADER.unpack_from(data)
        )
        self.load = load
        self.text = range(load + TEXT, load + TEXT + text_size)
        self.initialised = range(self.text.stop, self.text.stop + data_size)
        self.bss = range(self.initialised.stop, self.initialised.stop + bss_size)
        self.ctors = range(ctor_start, ctor_end)
        self.file = bytes(data)
        held = data[: self.initialised.stop - load].ljust(self.bss.stop - load, b"\0")
        super().__init__(held, load, data[32:64].split(b"\0", 1)[0].decode("ascii") or name)

    @staticmethod
    def sniff(data: bytes) -> bool:
        return len(data) >= TEXT and data[:4] == MAGIC

    @classmethod
    def from_path(cls, path: str | Path) -> Overlay:
        path = Path(path)
        return cls(path.read_bytes(), path.name)

    @property
    def species(self) -> int | None:
        """The monster species of an `emNN.ovl`, else None."""
        stem = self.name.removesuffix(".ovl")
        return int(stem[2:]) if stem.startswith("em") and stem[2:].isdigit() else None
