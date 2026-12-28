# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""byte_mutations reaches every kind of edit, and only those."""

from collections.abc import Callable

import pytest
from hypothesis import find, given, settings
from hypothesis import strategies as st
from modkit_testing.mutations import byte_mutations

DATA = bytes(range(32))


def _one_bit(out: bytes) -> bool:
    return (
        len(out) == len(DATA)
        and sum((got ^ was).bit_count() for got, was in zip(out, DATA, strict=True)) == 1
    )


@pytest.mark.parametrize(
    "edit",
    [
        lambda out: len(out) < len(DATA),
        lambda out: len(out) > len(DATA),
        _one_bit,
        lambda out: len(out) == len(DATA) and out.startswith(b"\xff\xff\xff\xff"),
        lambda out: len(out) == len(DATA) and (len(DATA) + 1).to_bytes(4, "little") in out,
        lambda out: len(out) == len(DATA) and out[1:3] == b"\x7f\x00",
    ],
    ids=["cut", "grow", "flip", "boundary_word", "size_word", "unaligned"],
)
def test_reaches(edit: Callable[[bytes], bool]) -> None:
    # a search: far more examples than the rarest edit needs (modkit_testing.gui.ci_settings)
    find(
        byte_mutations(DATA),
        edit,
        settings=settings(max_examples=20_000, derandomize=True, database=None),
    )


@given(st.binary(max_size=40), st.data())
def test_three_edits_at_most(data: bytes, drawn: st.DataObject) -> None:
    assert len(drawn.draw(byte_mutations(data))) <= len(data) + 3 * 16
