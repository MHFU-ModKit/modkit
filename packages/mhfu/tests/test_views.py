# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses
from mhfu.memory import Image
from mhfu.structs import Entity, Game
from mhfu.views import View, layout, u8, u8s, u16, u16s, u32, vec3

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


def test_arrays_read_their_count():
    mem = Image(bytes(0x800), BASE)

    class Slots(View):
        struct = addresses.ENTITY
        inputs = u16s(addresses.ENTITY.ANIM_INPUT)

    slots = Slots(mem, BASE)
    slots.inputs = (1, 2, 3)
    assert slots.inputs == (1, 2, 3)
    assert mem.u16(BASE + addresses.ENTITY.ANIM_INPUT + 4) == 3
    assert Slots.inputs.format.size == 6 and Slots.inputs.multi


def test_array_type_table():
    with pytest.raises(TypeError, match=r"ANIM_INPUT is u16\[3\] in addresses.toml, not u8\[N\]"):
        u8s(addresses.ENTITY.ANIM_INPUT)
    with pytest.raises(TypeError, match=r"HP is u16 in addresses.toml, not u16\[N\]"):
        u16s(addresses.ENTITY.HP)
    with pytest.raises(TypeError, match=r"ANIM_INPUT is u16\[3\] in addresses.toml, not u16$"):
        u16(addresses.ENTITY.ANIM_INPUT)


def test_vector_value():
    value = vec3(addresses.ENTITY.POSITION)
    assert value.multi and value.format.size == 12 and not u16(addresses.ENTITY.HP).multi


@pytest.mark.parametrize(
    ("declared", "fmt", "size"),
    [
        ("u8", "<B", 1),
        ("s16", "<h", 2),
        ("f32", "<f", 4),
        ("ptr", "<I", 4),
        ("vec3", "<3f", 12),
        ("u16[3]", "<HHH", 6),
        ("s8[2]", "<bb", 2),
    ],
)
def test_layout_packs_a_declared_type(declared, fmt, size):
    packing = layout(declared)
    assert packing is not None and packing.format == fmt and packing.size == size


@pytest.mark.parametrize("declared", ["bytes", "ENTITY", "NOPE[4]", "u8[x]"])
def test_layout_none(declared):
    assert layout(declared) is None
