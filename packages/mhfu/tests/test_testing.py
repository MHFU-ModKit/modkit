# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import ctypes

import pytest
from mhfu import addresses
from mhfu.testing import struct_type

LAID_OUT = ("MOVE", "MOVE_STATE", "STEER_STATE", "STEER_SPEC", "TRAVEL_SAMPLE", "EM_OP", "EM_OWN")


@pytest.mark.parametrize("name", LAID_OUT)
def test_every_struct_lays_out_as_the_file_says(name):
    layout = struct_type(name)
    struct = addresses.table().structs[name]
    assert all(
        getattr(layout, field.name.lower()).offset == int(field) for field in struct.fields.values()
    )
    assert not struct.size or ctypes.sizeof(layout) == struct.size


def test_a_nested_struct_is_a_field_or_flat_when_anonymous():
    nested, flat = struct_type("STEER_SPEC"), struct_type("STEER_SPEC", ("steer",))
    assert nested.steer.offset == addresses.STEER_SPEC.STEER
    assert flat.win_from.offset == addresses.STEER_SPEC.STEER + addresses.STEER_PARAMS.WIN_FROM


def test_an_array_of_structs_has_the_files_count():
    attacks = struct_type("MOVE").attacks
    assert attacks.size == ctypes.sizeof(struct_type("MOVE_ATTACK")) * 4


def test_overlapping_fields_have_no_layout():
    with pytest.raises(ValueError, match="overlaps"):
        struct_type("ENTITY")
