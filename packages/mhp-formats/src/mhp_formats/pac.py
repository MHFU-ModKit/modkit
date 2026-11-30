# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""PAC, the container both games pack everything into: a count, an `(offset, size)` table and the
entries, each aligned. Monster models, stages and the collision inside a stage are all PACs."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Self

from construct import Array, Int32ul, Struct, this

from ._base import FormatError

__all__ = ["Pac", "walk"]

_HEADER = Struct("count" / Int32ul, "table" / Array(this.count, Array(2, Int32ul)))
_ALIGNS = (16, 8, 4)
_MAX_ENTRIES = 256


def _align_up(value: int, align: int) -> int:
    return -(-value // align) * align


@dataclass
class Pac:
    """An empty entry is `b""` and sits in the table as `(0, 0)`."""

    entries: list[bytes] = field(default_factory=list)
    align: int = 16
    tail: bytes = b""
    """Bytes after the last entry, up to the end of the file (a monster PAC pads to 0x800)."""

    @staticmethod
    def sniff(data: bytes) -> bool:
        """A table of only empty entries parses but does not sniff: too many files start so."""
        table = _layout(data)
        return table is not None and any(size for _, size in table)

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        table = _layout(data)
        if table is None:
            raise FormatError("not a PAC: the table does not describe the file")
        entries = [data[off : off + size] for off, size in table]
        end = max((off + size for off, size in table if size), default=4 + 8 * len(table))
        for align in _ALIGNS:
            pac = cls(entries, align, data[end:])
            if pac.to_bytes() == data:
                return pac
        raise FormatError("PAC entries are not laid out at any alignment the games use")

    def to_bytes(self) -> bytes:
        table = self.table()
        out = bytearray(_align_up(4 + 8 * len(table), self.align))
        for (off, _), entry in zip(table, self.entries, strict=True):
            if entry:
                out += bytes(off - len(out)) + entry
        out[: 4 + 8 * len(table)] = _HEADER.build({"count": len(table), "table": table})
        return bytes(out) + self.tail

    def table(self) -> list[tuple[int, int]]:
        """The `(offset, size)` of each entry where `to_bytes` puts it."""
        cursor = _align_up(4 + 8 * len(self.entries), self.align)
        out = []
        for entry in self.entries:
            if not entry:
                out.append((0, 0))
                continue
            cursor = _align_up(cursor, self.align)
            out.append((cursor, len(entry)))
            cursor += len(entry)
        return out


def walk(data: bytes, name: str = "") -> Iterator[tuple[str, bytes]]:
    """`(name, blob)` of `data` and, depth first, of every entry of the PACs nested in it.

    An entry is named `<parent>[<index>]`; blobs that are not PACs are leaves."""
    yield name, data
    if Pac.sniff(data):
        for index, entry in enumerate(Pac.from_bytes(data).entries):
            yield from walk(entry, f"{name}[{index}]")


def _layout(data: bytes) -> list[tuple[int, int]] | None:
    if len(data) < 12:
        return None
    count = int.from_bytes(data[:4], "little")
    head = 4 + 8 * count
    if not 0 < count <= _MAX_ENTRIES or head > len(data):
        return None
    table = [(int(off), int(size)) for off, size in _HEADER.parse(data).table]
    cursor = head
    for off, size in table:
        if not size:
            if off:
                return None
            continue
        pad = data[cursor:off]
        if off < cursor or off + size > len(data) or len(pad) >= _ALIGNS[0] or any(pad):
            return None
        cursor = off + size
    return table
