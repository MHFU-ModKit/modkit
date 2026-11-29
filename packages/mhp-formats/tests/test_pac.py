# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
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
    with pytest.raises(FormatError):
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
