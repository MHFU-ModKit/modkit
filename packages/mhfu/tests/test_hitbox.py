# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

from mhfu import addresses, files, hitbox, hitzone
from mhfu.cli import main
from mhfu.mips import Code, Gpr
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm

LOAD = 0x0010_0000
TEXT_SIZE = 0x28
DATA = LOAD + TEXT + TEXT_SIZE


def setter_overlay(store: bool, pointers: list[int]) -> Overlay:
    """One setter call passing the handle at DATA; with `store`, an entry of the volume table
    is stored at the node's VOLUME_SET right after it."""
    volume_table = DATA + 0x80
    code = [
        asm.lui("a3", asm.hi(DATA)),
        asm.jal(addresses.ATTACK_TABLE_SETTER),
        asm.addiu("a3", "a3", asm.lo(DATA)),
    ]
    table_entry = [
        asm.lui("t0", asm.hi(volume_table)),
        asm.addiu("t0", "t0", asm.lo(volume_table)),
        asm.addu("t0", "t0", "t1"),
        asm.lw("v0", 0, "t0"),
    ]
    code += (
        [*table_entry, asm.sw("v0", addresses.ATTACK_NODE.VOLUME_SET, "s0")] if store else [0] * 5
    )
    code += [asm.RET, asm.NOP]
    data = bytearray(0x200)
    struct.pack_into("<I", data, 0, DATA + 0x10)
    data[0x28 + addresses.ATTACK_RECORD.POWER] = 50
    data[0x40 + addresses.ATTACK_RECORD.POWER] = 70
    data[0x40 + addresses.ATTACK_RECORD.VOLUME_SET] = 1
    data[0x58] = 1  # a nonzero lead ends the table
    struct.pack_into(f"<{len(pointers)}I", data, 0x80, *pointers)
    for offset, bone, shape in ((0x100, 3, 0), (0x128, 5, 0), (0x180, 0x7E, 1)):
        data[offset : offset + hitzone.STRIDE] = struct.pack(
            "<4HIf6f", bone, shape, shape, 0, 0, 90, *[0] * 6
        )
    for offset in (0x150, 0x1A8):
        struct.pack_into("<H", data, offset, hitzone.SENTINEL_BONE)
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, TEXT_SIZE, len(data), 0, 0, 0)
    return Overlay(
        (header + b"em75.ovl").ljust(TEXT, b"\0") + struct.pack(f"<{len(code)}I", *code) + data
    )


SETS = [DATA + 0x100, DATA + 0x180]


def test_tables_from_the_setter_call():
    ovl = setter_overlay(True, SETS)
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
    ovl = setter_overlay(False, SETS * 2)
    (table,) = hitbox.tables(ovl)
    assert table.volume_table == DATA + 0x80 and len(table.volumes) == 4


def test_no_setter_call():
    ovl = setter_overlay(True, SETS)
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
