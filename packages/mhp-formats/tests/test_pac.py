# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from pathlib import Path

import pytest
from mhp_formats import FormatError
from mhp_formats.pac import Pac, walk


def test_layout():
    pac = Pac([b"abc", b"", b"defgh"], align=16, tail=b"\0\0")
    data = pac.to_bytes()
    assert data[:4] == (3).to_bytes(4, "little")
    assert Pac.from_bytes(data) == pac
    assert data.index(b"abc") == 32
    assert data.index(b"defgh") == 48
    assert data.endswith(b"defgh\0\0")
    assert pac.table() == [(32, 3), (0, 0), (48, 5)]


def test_nested_alignment():
    pac = Pac([b"abcde", b"fg"], align=4)
    data = pac.to_bytes()
    assert data.index(b"fg") == 28
    assert Pac.from_bytes(data) == pac


def test_walk_names_nested_entries():
    inner = Pac([b"xy", b"", b"zzz"]).to_bytes()
    outer = Pac([b"abc", inner]).to_bytes()
    assert list(walk(outer, "f")) == [
        ("f", outer),
        ("f[0]", b"abc"),
        ("f[1]", inner),
        ("f[1][0]", b"xy"),
        ("f[1][1]", b""),
        ("f[1][2]", b"zzz"),
    ]


def test_walk_leaf():
    assert list(walk(b"plain")) == [("", b"plain")]


@pytest.mark.parametrize("data", [b"", b"\xff" * 16])
def test_rejects(data):
    assert not Pac.sniff(data)
    with pytest.raises(FormatError, match="^not a PAC: the table does not describe the file$"):
        Pac.from_bytes(data)


def test_rejects_past_an_empty_entry():
    # an empty entry does not end the check: the one after it runs past the data
    data = struct.pack("<5I", 2, 0, 0, 100, 50)
    assert not Pac.sniff(data)
    with pytest.raises(FormatError, match="^not a PAC: the table does not describe the file$"):
        Pac.from_bytes(data + bytes(20))


def test_rejects_alignment():
    # entries start 3 and 4 bytes past where any of the games' alignments puts them
    data = struct.pack("<5I", 2, 23, 3, 30, 2) + bytes(3) + b"abc" + bytes(4) + b"de"
    assert Pac.sniff(data)
    with pytest.raises(
        FormatError, match="^PAC entries are not laid out at any alignment the games use$"
    ):
        Pac.from_bytes(data)


def test_only_empty_entries():
    data = (6).to_bytes(4, "little") + bytes(48) + b"slack"
    assert not Pac.sniff(data)
    assert Pac.from_bytes(data) == Pac([b""] * 6, 4, b"slack")


def _round_trip(data_dir: Path) -> int:
    checked = 0
    for path in sorted(data_dir.glob("file_*")):
        data = path.read_bytes()
        if Pac.sniff(data):
            assert Pac.from_bytes(data).to_bytes() == data, path.name
            checked += 1
    return checked


def test_round_trip_mhfu(mhfu_data):
    assert _round_trip(mhfu_data) > 1000


def test_round_trip_mhp3rd(mhp3rd_data):
    assert _round_trip(mhp3rd_data) > 1000


def parses(data):
    try:
        Pac.from_bytes(data)
    except FormatError:
        return False
    return True


def test_empty_table_no_sniff():
    data = _raw([(0, 0), (0, 0)], 20)
    assert parses(data) and not Pac.sniff(data)
    assert Pac.sniff(_raw([(20, 1)], 21))


def _raw(entries, size, cursor_pad=b""):
    """A table of (offset, size) as the file holds it, then `size` bytes in all."""
    head = struct.pack("<I", len(entries)) + b"".join(
        struct.pack("<2I", *entry) for entry in entries
    )
    return (head + cursor_pad).ljust(size, b"\0")


def test_pac_sniff():
    good = Pac([b"abc", b"", b"defgh"]).to_bytes()
    assert parses(good)
    assert parses(_raw([(12, 1)], 13)) and not parses(_raw([(12, 1)], 12))  # one byte of file
    assert parses(_raw([(0, 0)], 12))  # the shortest table that fits
    assert not parses(good[:11])


def test_pac_entry_count():
    def table(count):
        head = struct.pack("<I", count) + bytes(8 * count)
        return head.ljust(len(head) + 32, b"\0")

    assert parses(table(1)) and parses(table(256))
    assert not parses(table(0)) and not parses(table(257))


def test_pac_table_fits():
    assert parses(struct.pack("<I", 1) + bytes(8))  # a table and nothing after it
    assert not parses(struct.pack("<I", 2) + bytes(8))


@pytest.mark.parametrize(
    "entries",
    [
        [(16, 4), (0, 1)],  # an empty entry with an offset
        [(20, 4), (16, 4)],  # out of order
        [(16, 99)],  # past the end
        [(32, 4)],  # a gap of 16 or more before the data
        [(1, 1)],  # inside the table
    ],
)
def test_pac_bad_entry(entries):
    assert not parses(_raw(entries, 64))


def test_pac_gap():
    assert Pac.sniff(_raw([(12 + 15, 4)], 64))
    assert not Pac.sniff(_raw([(12 + 16, 4)], 64))
    padded = bytearray(_raw([(12 + 4, 4)], 64))
    padded[12] = 1  # a byte in the gap
    assert not Pac.sniff(bytes(padded))
    assert Pac.sniff(_raw([(12, 52)], 64))  # data to the very end
    assert not Pac.sniff(_raw([(12, 53)], 64))
