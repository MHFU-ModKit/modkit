# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu import files, hitbox
from mhfu.cli import main
from mhfu.mips import Code, Gpr
from mhfu.overlay import TEXT
from mhfu.testing import LOAD
from modkit_testing.attack_tables import SET_OFFSETS, SETTER_WORDS, attack_table_overlay

DATA = LOAD + TEXT + 4 * SETTER_WORDS


def test_tables_from_the_setter_call():
    ovl = attack_table_overlay()
    (call,) = hitbox.setter_calls(ovl)
    assert Code(ovl, ovl.text).constant(call, Gpr.a3) == DATA
    (table,) = hitbox.tables(ovl)
    assert (table.handle, table.records, table.volume_table) == (DATA, DATA + 0x10, DATA + 0x80)
    assert [x.power for x in table.attacks] == [0, 50, 70]
    assert [volume.bones for volume in table.volumes] == [[3, 5], [0x7E]]
    capsule = table.volume_for(2)
    assert capsule is not None and not capsule.rigged and table.rigged
    assert hitbox.primary_table([table]) is table


def test_structural_fallback():
    ovl = attack_table_overlay(store=False, pointers=SET_OFFSETS * 2)
    (table,) = hitbox.tables(ovl)
    assert table.volume_table == DATA + 0x80 and len(table.volumes) == 4


def test_no_setter_call():
    ovl = attack_table_overlay()
    ovl.write_u32(ovl.text.start + 4, 0)
    assert hitbox.tables(ovl) == [] and hitbox.primary_table([]) is None


def test_id_offset():
    assert hitbox.id_offset(75, 75) == 0 and hitbox.id_offset(75, 88) == 70
    assert hitbox.id_offset(2, 3) is None


def test_every_overlay(game):
    for species in files.EM_SPECIES:
        tables = hitbox.tables(game.species_overlay(species))
        assert bool(tables) == (species not in (1, 33))
        assert all(table.volumes and table.attacks for table in tables)
    primary = hitbox.primary_table(hitbox.tables(game.species_overlay(75)))
    assert primary is not None and len(primary.attacks) == 107


def test_verify(game, capsys):
    assert main(["hitboxes", "--verify", "--data", str(game.root)]) == 0
    assert "all checks passed" in capsys.readouterr().out
