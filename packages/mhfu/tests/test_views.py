# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.memory import Image
from mhfu.structs import Entity, Game
from mhfu.views import View, u8, u16, u32

BASE = 0x0900_0000  # noaddr: an arbitrary entity base


def test_fields_read_and_write():
    mem = Image(bytes(0x800), BASE)
    entity = Entity(mem, BASE)
    entity.health = 1234
    entity.position = (1.0, 2.0, 3.0)
    assert mem.u16(BASE + addresses.ENTITY.HP) == 1234
    assert entity.position == (1.0, 2.0, 3.0)
    assert Entity.health.address(entity) == BASE + addresses.ENTITY.HP


def test_absolute_view():
    mem = Image(bytes(0x10), addresses.SCREEN_STATE)
    mem.write_u8(addresses.SCREEN_STATE, 17)
    assert Game(mem).screen_state == 17


def test_type_must_match_the_table():
    with pytest.raises(TypeError, match="u16"):
        u32(addresses.ENTITY.HP)


# Python 3.11 wraps an error in __set_name__ in a RuntimeError
WRONG_OWNER = (TypeError, RuntimeError)


def test_field_must_belong_to_the_struct():
    with pytest.raises(WRONG_OWNER):

        class Wrong(View):  # noqa: F841
            struct = addresses.QUEST
            health = u16(addresses.ENTITY.HP)

    with pytest.raises(WRONG_OWNER):

        class Absolute(View):  # noqa: F841
            health = u16(addresses.ENTITY.HP)

    with pytest.raises(WRONG_OWNER):

        class Relative(View):  # noqa: F841
            struct = addresses.ENTITY
            screen = u8(addresses.SCREEN_STATE)
