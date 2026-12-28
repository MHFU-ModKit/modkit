# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import addresses, files, hitbox
from mhfu.em import attacks
from mhfu.memory import Image
from mhfu.mips import Code
from modkit_testing import mips as asm

BASE = 0x0010_0000
MOVESET = addresses.ATTACK_SPAWNERS + 0x100
SHARED = addresses.ATTACK_SPAWNERS + 0x200
PROLOGUE = asm.addiu("sp", "sp", -0x10)


def call(target, attack_id):
    return [asm.jal(target), asm.li("a2", attack_id)]


def build(*words):
    blob = struct.pack(f"<{len(words)}I", *words)
    return Code(Image(blob, BASE), range(BASE, BASE + 4 * len(words)))


def test_spawner():
    code = build(
        PROLOGUE,  # 0
        *call(MOVESET, 1),
        *call(MOVESET, 2),
        *call(SHARED, 34),
        asm.RET,
        asm.NOP,
        PROLOGUE,  # 9
        *call(MOVESET, 2),
        *call(MOVESET, 5),
        asm.jal(MOVESET),  # 14 a computed id
        asm.addiu("a2", "s0", 4),
        asm.j(SHARED),  # 16 a tail call
        asm.li("a2", 34),
    )
    family = attacks.family(code)
    assert list(family) == [MOVESET, SHARED]
    main = attacks.spawner(code)
    assert main == family[MOVESET] and main.ids == [1, 2, 5] and main.literal == 4
    assert [site.function for site in main.sites] == [BASE] * 2 + [BASE + 36] * 3
    assert [site.function for site in attacks.extras(code, main)] == [SHARED]
    assert family[SHARED].ids == [34] and not family[SHARED].moveset
    assert attacks.by_handler(code) == {BASE: [1, 2], BASE + 36: [2, 5]}


def test_setter_calls_of_the_node_class():
    vtable, init = 0x1000, BASE + 4 * 13
    code = build(
        PROLOGUE,  # 0 the spawner
        asm.jal(BASE + 4 * 6),
        asm.NOP,
        asm.RET,
        asm.NOP,
        asm.NOP,
        PROLOGUE,  # 6 the constructor
        asm.lui("v0", asm.hi(vtable)),
        asm.addiu("v0", "v0", asm.lo(vtable)),
        asm.sw("v0", 0, "a0"),
        asm.RET,
        asm.NOP,
        asm.NOP,
        PROLOGUE,  # 13 INIT
        asm.jal(addresses.ATTACK_TABLE_SETTER),
        asm.li("a3", 0x44),
        asm.RET,
        asm.NOP,
        PROLOGUE,  # 18 another class
        asm.jal(addresses.ATTACK_TABLE_SETTER),
        asm.li("a3", 0x55),
        asm.RET,
        asm.NOP,
    )
    vtables = bytearray(0x40)
    struct.pack_into("<I", vtables, addresses.ATTACK_NODE_VTABLE.INIT, init)
    assert attacks._setter_calls(code, Image(bytes(vtables), vtable), BASE) == [init + 4]


def test_fit():
    table = hitbox.AttackTable(Image(b"", 0), 0, 0, None, [None] * 5)
    spawner = attacks.Spawner(MOVESET, [attacks.Site(0, 4, 0)])
    assert attacks.fit(spawner, table) == "consistent"
    assert attacks.fit(attacks.Spawner(MOVESET, [attacks.Site(0, 5, 0)]), table) == (
        "ids_exceed_table"
    )
    assert attacks.fit(attacks.Spawner(addresses.TIGREX_ATTACK_SPAWN), table) == "measured"
    assert attacks.fit(spawner, None) == "no_table"
    assert attacks.fit(None, table) == "no_spawner"


def test_game(game):
    for species in files.EM_SPECIES:
        ovl = game.species_overlay(species)
        spawner = attacks.spawner(Code(ovl, ovl.text))
        assert spawner is not None and spawner.function in attacks.SPAWNERS
        assert (spawner.function == addresses.TIGREX_ATTACK_SPAWN) == (species == 75)
        fit = attacks.fit(spawner, hitbox.primary_table(attacks.tables(game, species)))
        assert fit == ("measured" if species == 75 else "consistent")


@pytest.mark.parametrize(
    ("species", "handle", "count"),
    [(1, 0x09BF_D698, 55), (33, 0x09BF_DC40, 25)],  # noaddr: tables no code names
)
def test_game_task_tables(game, species, handle, count):
    (table,) = attacks.tables(game, species)
    assert (table.handle, len(table.attacks)) == (handle, count)
    assert all(table.volume_for(attack.index) for attack in table.attacks if attack.power)
