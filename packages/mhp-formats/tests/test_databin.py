# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
import sys

import pytest
from mhp_formats import FormatError
from mhp_formats.databin import BLOCK, DataBin, Game, decrypt, encrypt


def _raw(words: list[int], blocks: int) -> bytes:
    toc = struct.pack(f"<{len(words)}I", *words)
    return toc + bytes(blocks * BLOCK - len(toc))


def test_layout():
    data_bin = DataBin([b"a" * 10, b"", b"b" * 3000], {0: 10, 2: 3000}, toc_fill=b"\xaa" * 8)
    data = data_bin.to_bytes()
    assert len(data) == 4 * BLOCK
    assert struct.unpack("<8I", data[:32]) == (1, 2, 2, 4, 0, 10, 2, 3000)
    assert data[32:48] == b"\xaa" * 8 + bytes(8)
    assert data[BLOCK : 2 * BLOCK] == b"a" * 10 + bytes(BLOCK - 10)
    assert data[2 * BLOCK :] == b"b" * 3000 + bytes(1096)
    back = DataBin.from_bytes(data)
    assert back.files == [data[BLOCK : 2 * BLOCK], b"", data[2 * BLOCK :]]
    assert back.sizes == {0: 10, 2: 3000}
    assert back.to_bytes() == data
    assert DataBin.sniff(data)


def test_empty():
    data = DataBin().to_bytes()
    assert data == _raw([1], 1)
    assert DataBin.from_bytes(data) == DataBin(toc_fill=bytes(BLOCK - 4))


def test_toc_grows():
    data_bin = DataBin(
        [b"x"] * 600, {index: 1 for index in range(0, 600, 2)}, toc_fill=b"\xaa" * 4000
    )
    data = data_bin.to_bytes()
    assert struct.unpack("<2I", data[:8]) == (3, 4)
    assert data[3 * BLOCK - 4 : 3 * BLOCK] == b"\xaa" * 4
    assert DataBin.from_bytes(data).to_bytes() == data


@pytest.mark.parametrize(("files", "fill"), [(301, b""), (300, b"\x01\0\0\0")])
def test_toc_fills_its_block(files, fill):
    # the size records run to the table's last word, or to one short of it
    sizes = {file_id: 1 for file_id in range(105)}
    data = DataBin([b"x"] * files, sizes, toc_fill=fill).to_bytes()
    assert struct.unpack("<I", data[:4]) == (1,) and data[BLOCK : BLOCK + 1] == b"x"
    back = DataBin.from_bytes(data)
    assert back.sizes == sizes and back.toc_fill == fill
    assert back.to_bytes() == data


def test_replace():
    data_bin = DataBin([b"a" * BLOCK, b"b" * 5, b"c" * BLOCK], {1: 5})
    data_bin.replace(1, b"B" * (BLOCK + 1))
    data_bin.replace(2, b"C")
    data = data_bin.to_bytes()
    assert struct.unpack("<6I", data[:24]) == (1, 2, 4, 5, 1, BLOCK + 1)
    assert data_bin.sizes == {1: BLOCK + 1}
    assert data[4 * BLOCK :] == b"C" + bytes(BLOCK - 1)


@pytest.mark.parametrize(
    ("data_bin", "match"),
    [
        (DataBin([b"a", b""]), "^DATA.BIN cannot end on an empty file: its table would lose it$"),
        (DataBin([b"a"], {0: BLOCK + 1}), "last block"),
        (DataBin([b"a" * 3000], {0: 100}), "last block"),
        (DataBin([b"a" * 3000], {0: BLOCK}), "last block"),  # the first block's end
        (DataBin([b"a"], {1: 1}), "does not exist"),
    ],
)
def test_rejects_write(data_bin, match):
    with pytest.raises(ValueError, match=match):
        data_bin.to_bytes()


@pytest.mark.parametrize(
    ("words", "sizes"), [([0, 5000], {}), ([1, 5, 0, 5], {1: 5}), ([0, 1, 0, 1], {0: 1})]
)
def test_records_end(words, sizes):
    # the size records have no count: they stop at one that does not fit, the rest is fill
    data = _raw([1, 2, 3, *words], 1) + b"f" * 2 * BLOCK
    data_bin = DataBin.from_bytes(data)
    assert data_bin.sizes == sizes
    assert data_bin.toc_fill.startswith(struct.pack("<2I", *words[-2:]))
    assert data_bin.to_bytes() == data


@pytest.mark.parametrize(
    "data",
    [
        b"",
        bytes(BLOCK),
        _raw([1], 1) + b"x",
        _raw([3], 2),
        _raw([1, 5], 2),
        _raw([2, 1, 3], 3),
        _raw([2], 2),
    ],
)
def test_rejects(data):
    assert not DataBin.sniff(data)
    with pytest.raises(
        FormatError, match="^not a decrypted DATA.BIN: its table does not describe the file$"
    ):
        DataBin.from_bytes(data)


# a file each game stores unencrypted, and one it encrypts
@pytest.mark.parametrize(
    ("game", "plain", "secret"), [(Game.MHFU, 42, 41), (Game.MHP2G, 22, 21), (Game.MHP3RD, 17, 16)]
)
def test_cipher(game, plain, secret):
    data = DataBin([bytes([index]) * BLOCK for index in range(64)], {3: BLOCK}).to_bytes()
    sealed = encrypt(data, game)
    assert len(sealed) == len(data)
    assert decrypt(sealed, game) == data

    def block(blob: bytes, file_id: int) -> bytes:
        return blob[(file_id + 1) * BLOCK : (file_id + 2) * BLOCK]

    assert block(sealed, plain) == block(data, plain)
    assert block(sealed, secret) != block(data, secret)
    assert sealed[:BLOCK] != data[:BLOCK]


def test_cipher_rejects():
    for data in (b"", bytes(BLOCK + 4), bytes(BLOCK)):
        with pytest.raises(
            FormatError, match="^not a DATA.BIN: its table does not describe the file$"
        ):
            encrypt(data, Game.MHFU)
    with pytest.raises(FormatError, match="not a DATA.BIN"):
        decrypt(encrypt(_raw([1], 1), Game.MHFU)[:BLOCK] + bytes(BLOCK), Game.MHFU)


def test_without_iso_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "mhef", None)
    monkeypatch.setitem(sys.modules, "mhef.psp", None)
    with pytest.raises(ImportError, match=r"mhp-formats\[iso\]"):
        decrypt(DataBin().to_bytes(), Game.MHFU)


def test_empty_first_file_has_no_size_record():
    """Zero fill after the table is (id 0, size 0): it must not read as a record."""
    data_bin = DataBin([b"", bytes(BLOCK)], toc_fill=bytes(BLOCK - 12))
    raw = data_bin.to_bytes()
    assert DataBin.from_bytes(raw) == data_bin
    with pytest.raises(ValueError, match="not in its last block"):
        DataBin([b"", bytes(BLOCK)], {0: 0}).to_bytes()
