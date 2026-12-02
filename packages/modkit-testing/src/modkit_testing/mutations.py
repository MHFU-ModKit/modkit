# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Malformed input for a reader's properties: a valid file's bytes, edited."""

from hypothesis import strategies as st

_UINT32 = st.integers(0, 0xFFFFFFFF)
_SPECIAL_WORDS = (0, 1, 2, 0x7F, 0xFF, 0x100, 0x7FFF, 0xFFFF, 0x10000, 0x7FFFFFFF, 0xFFFFFFFF)


@st.composite
def byte_mutations(draw: st.DrawFn, data: bytes) -> bytes:
    """`data` after one to three edits: a bit flipped, a cut, an extension, or a 2 or 4 byte
    word overwritten (with a boundary value, a size near the length, or anything)."""
    out = bytearray(data)
    for _ in range(draw(st.integers(1, 3))):
        kind = draw(st.sampled_from(["flip", "cut", "grow", "word", "half"]))
        size = len(out)
        if kind == "grow" or not size:
            out += draw(st.binary(min_size=1, max_size=16))
        elif kind == "cut":
            del out[draw(st.integers(0, size - 1)) :]
        elif kind == "flip":
            out[draw(st.integers(0, size - 1))] ^= 1 << draw(st.integers(0, 7))
        else:
            width = 4 if kind == "word" else 2
            if size < width:
                continue
            at = draw(st.integers(0, (size - width) // width)) * width
            if draw(st.booleans()):
                at = draw(st.integers(0, size - width))
            value = draw(st.sampled_from([*_SPECIAL_WORDS, size, size + 1, size - 1]) | _UINT32)
            out[at : at + width] = (value % (1 << 8 * width)).to_bytes(width, "little")
    return bytes(out)
