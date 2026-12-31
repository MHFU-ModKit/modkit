# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import files, hitbox
from mhfu.cli import main
from mhfu.mips import Code, Gpr
from mhfu.overlay import TEXT
from mhfu.testing import LOAD
from modkit_testing.attack_tables import (
    HANDLE_AT,
    SET_OFFSETS,
    SETTER_WORDS,
    TABLE_AT,
    attack_table_overlay,
)

DATA = LOAD + TEXT + 4 * SETTER_WORDS
SECOND_RUN = 0x1D8


def test_tables_from_the_setter_call():
    ovl = attack_table_overlay()
    code = Code(ovl, ovl.text)
    (call,) = hitbox.setter_calls(code)
    assert code.constant(call, Gpr.a3) == DATA + HANDLE_AT
    (table,) = hitbox.tables(ovl)
    assert (table.handle, table.records, table.volume_table) == (
        DATA + HANDLE_AT,
        DATA + 0x10,
        DATA + TABLE_AT,
    )
    assert [x.power for x in table.attacks] == [0, 50, 70]
    assert [volume.bones for volume in table.volumes] == [[3, 5], [0x7E]]
    capsule = table.volume_for(2)
    assert capsule is not None and not capsule.rigged and table.rigged
    assert hitbox.primary_table([table]) is table


def test_structural_fallback():
    ovl = attack_table_overlay(store=False, pointers=SET_OFFSETS * 2)
    (table,) = hitbox.tables(ovl)
    assert table.volume_table == DATA + 0x80 and len(table.volumes) == 4


def pointer_runs(first: int, second: int):
    """The overlay with a run of `first` set pointers at TABLE_AT and one of `second` further on."""
    ovl = attack_table_overlay(store=False, pointers=(SET_OFFSETS * 4)[:first])
    for index in range(second):
        ovl.write_u32(DATA + SECOND_RUN + 4 * index, DATA + SET_OFFSETS[index % 2])
    return ovl


@pytest.mark.parametrize(
    ("first", "second", "table"),
    [
        (3, 3, None),
        (4, 0, TABLE_AT),
        (4, 3, TABLE_AT),
        (3, 4, SECOND_RUN),
        (4, 5, SECOND_RUN),
        (6, 5, TABLE_AT),
        (5, 5, TABLE_AT),
    ],
)
def test_longest_pointer_run(first, second, table):
    found = hitbox.find_volume_table(pointer_runs(first, second))
    assert found == (None if table is None else DATA + table)


def test_no_setter_call():
    ovl = attack_table_overlay()
    ovl.write_u32(ovl.text.start + 4, 0)
    assert hitbox.tables(ovl) == [] and hitbox.primary_table([]) is None


def test_id_offset():
    assert hitbox.id_offset(75, 75) == 0 and hitbox.id_offset(75, 88) == 70
    assert hitbox.id_offset(2, 3) is None


def test_the_records_and_sets_of_a_shared_table():
    assert hitbox.own_ids(75, 107) == range(33) and hitbox.own_ids(2, 40) == range(40)
    asked = [0, 1, 2] * 11 + [3, 4, 1]
    assert hitbox.spare_sets(75, asked, 6) == {3, 4, 5}
    assert hitbox.spare_sets(2, asked, 6) == {5}
    assert hitbox.spare_sets(75, asked, 15) == {*range(3, 15)} - {12, 13}, "the code's own"


def test_records_run_on_over_free_neighbours():
    near = 3 * hitbox.STRIDE
    places = {0: (0, 2), 1: (near, 2), 2: (2 * near, 2), 3: (9 * near, 9)}
    free = {1, 2, 3}
    assert hitbox.covered(places, free, 0, 2) == (0,)
    assert hitbox.covered(places, free, 0, 5) == (0, 1) and hitbox.room(places, (0, 1)) == 5
    assert hitbox.covered(places, free, 0, 8) == (0, 1, 2)
    assert hitbox.covered(places, free, 0, 9) == (), "3 lies apart"
    assert hitbox.covered(places, {2}, 0, 3) == (), "1 is in use"


def test_every_overlay(game):
    for species in files.EM_SPECIES:
        tables = hitbox.tables(game.species_overlay(species))
        assert bool(tables) == (species not in (1, 33))
        assert all(
            table.volumes and len(table.attacks) * hitbox.RECORD == table.handle - table.records
            for table in tables
        )
    primary = hitbox.primary_table(hitbox.tables(game.species_overlay(75)))
    assert primary is not None and len(primary.attacks) == 107


def test_verify(game, capsys):
    assert main(["hitboxes", "--verify", "--data", str(game.root)]) == 0
    assert "all checks passed" in capsys.readouterr().out
