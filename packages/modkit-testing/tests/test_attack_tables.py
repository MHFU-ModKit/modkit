# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import hitbox
from mhfu.mips import Code
from mhfu.overlay import TEXT
from mhfu.testing import LOAD
from modkit_testing import mips as asm
from modkit_testing.attack_tables import HANDLE_AT, SETTER_WORDS, attack_table_overlay


@pytest.mark.parametrize("setter", [True, False])
def test_setter_option_decides_the_call(setter):
    ovl = attack_table_overlay(setter=setter)
    calls = hitbox.setter_calls(Code(ovl, ovl.text))
    assert len(calls) == (1 if setter else 0)


def test_kind_marks_both_records():
    (table,) = hitbox.tables(attack_table_overlay(kind=3))
    assert [attack.kind for attack in table.attacks] == [0, 3, 3]


def test_extra_code_follows_the_setter_block_and_moves_the_data():
    extra = [asm.li("t0", 5), asm.RET, asm.NOP]
    overlay = attack_table_overlay(extra_code=extra)
    words = struct.unpack_from(f"<{len(extra)}I", overlay.file, TEXT + 4 * SETTER_WORDS)
    (table,) = hitbox.tables(overlay)
    assert list(words) == extra
    assert table.handle == LOAD + TEXT + 4 * (SETTER_WORDS + len(extra)) + HANDLE_AT
