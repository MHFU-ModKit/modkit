# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct
from pathlib import Path

import pytest
from mhfu import addresses, files, hitzone
from mhfu.cli import main
from mhfu.em import events
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm

LOAD = 0x0010_0000
PROLOGUE = asm.addiu("sp", "sp", -0x10)
SPAWN = addresses.ATTACK_SPAWNERS
TABLE_AT = 0x80
CODE_WORDS = 31
DATA = LOAD + TEXT + 4 * CODE_WORDS
FIRST_HANDLER = LOAD + TEXT + 4 * 10


def species_code() -> list[int]:
    """Words of the overlay: the table's setter call, a handler spawning effects 40 and 41 (the
    second on a computed bone) and the three attacks 0 to 2, and one spawning a computed id."""
    return [
        asm.lui("a3", asm.hi(DATA)),  # 0: the setter call the attack table is found by
        asm.jal(addresses.ATTACK_TABLE_SETTER),
        asm.addiu("a3", "a3", asm.lo(DATA)),
        asm.lui("t0", asm.hi(DATA + TABLE_AT)),
        asm.addiu("t0", "t0", asm.lo(DATA + TABLE_AT)),
        asm.addu("t0", "t0", "t1"),
        asm.lw("v0", 0, "t0"),
        asm.sw("v0", addresses.ATTACK_NODE.VOLUME_SET, "s0"),
        asm.RET,
        asm.NOP,
        PROLOGUE,  # 10: the first handler
        asm.li("t0", 5),
        asm.jal(addresses.EFFECT_SPAWN),
        asm.li("a1", 40),
        asm.lbu("t0", 0x20, "a0"),
        asm.jal(addresses.EFFECT_SPAWN),
        asm.li("a1", 41),
        asm.jal(SPAWN),
        asm.li("a2", 0),
        asm.jal(SPAWN),
        asm.li("a2", 1),
        asm.jal(SPAWN),
        asm.li("a2", 2),
        asm.RET,
        asm.NOP,
        PROLOGUE,  # 25: a handler with a computed id
        asm.lbu("a1", 0x10, "a0"),
        asm.jal(addresses.EFFECT_SPAWN),
        asm.li("t0", 7),
        asm.RET,
        asm.NOP,
    ]


def species_overlay() -> Overlay:
    """An overlay with the code above and an attack table of three records over two volume sets."""
    data = bytearray(0x200)
    struct.pack_into("<I", data, 0, DATA + 0x10)
    attack = addresses.ATTACK_RECORD
    for offset, power, volume in ((0x28, 50, 0), (0x40, 70, 1)):
        data[offset + attack.POWER] = power
        data[offset + attack.VOLUME_SET] = volume
    data[0x58] = 1  # a nonzero lead ends the table
    struct.pack_into("<2I", data, TABLE_AT, DATA + 0x100, DATA + 0x180)
    for offset, bone in ((0x100, 3), (0x128, 5), (0x180, 6), (0x1A8, 7)):
        data[offset : offset + hitzone.STRIDE] = struct.pack(
            "<4HIf6f", bone, 0, 0, 0, 0, 90.0, 0, 0, 0, 0, 0, 0
        )
    for offset in (0x150, 0x1D0):
        struct.pack_into("<H", data, offset, hitzone.SENTINEL_BONE)
    assert len(species_code()) == CODE_WORDS
    text = struct.pack(f"<{CODE_WORDS}I", *species_code())
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, len(text), len(data), 0, 0, 0)
    return Overlay((header + b"em75.ovl").ljust(TEXT, b"\0") + text + bytes(data))


def game_dir(tmp_path: Path, species: tuple[int, ...] = (75,)) -> str:
    folder = tmp_path / "data_files"
    folder.mkdir()
    for number in species:
        path = folder / f"file_{files.em_overlay(number):05d}.bin"
        path.write_bytes(species_overlay().file)
    return str(tmp_path)


def run(capsys, *argv) -> tuple[int, str]:
    code = main([*argv])
    return code, capsys.readouterr().out


@pytest.fixture
def data(tmp_path):
    return game_dir(tmp_path)


@pytest.mark.parametrize("name", ["75", "em75", "em75.ovl"])
def test_species_spelling(name, data, capsys):
    assert run(capsys, "effects", name, "--data", data)[0] == 0


@pytest.mark.parametrize("name", ["3", "em3", "x"])
def test_unknown_species_is_a_usage_error(name, data, capsys):
    with pytest.raises(SystemExit):
        main(["effects", name, "--data", data])
    assert "not one of the em overlays" in capsys.readouterr().err


def test_effects_per_handler(data, capsys):
    code, out = run(capsys, "effects", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0
    assert lines[0].startswith("em75  3 spawn site(s), 2 with a literal id, 1 computed; wrappers")
    assert f"  fn 0x{FIRST_HANDLER:08X}   2  40@b5 41@b?" in lines


def test_effects_census_lists_the_species_sharing_an_id(tmp_path, capsys):
    both = game_dir(tmp_path, (1, 75))
    out = run(capsys, "effects", "--census", "1", "75", "--data", both)[1].splitlines()
    assert "em01   2 id(s): 40 41" in out and "em75   2 id(s): 40 41" in out
    assert "  40  2 species  em01:1 em75:1" in out


def test_attacks_per_handler(data, capsys):
    code, out = run(capsys, "attacks", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0
    assert lines[0].endswith("3 site(s), 3 literal; table 3 records -> consistent")
    assert lines[1].startswith(f"  fn 0x{FIRST_HANDLER:08X}  id 0 (power 0, set 0")
    assert "id 1 (power 50, set 0: b3 r90, b5 r90)" in lines[1]
    assert "id 2 (power 70, set 1: b6 r90, b7 r90)" in lines[1]


def test_attacks_census_is_one_line_per_species(data, capsys):
    out = run(capsys, "attacks", "--census", "75", "--data", data)[1]
    assert out.split() == [
        "em75",
        f"0x{SPAWN:08X}",
        "3",
        "site(s)",
        "3",
        "literal",
        "ids",
        "0..2",
        "records",
        "3",
        "consistent",
    ]


def test_attacks_without_a_spawner(tmp_path, capsys):
    text = struct.pack("<2I", asm.RET, asm.NOP)
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, len(text), 0, 0, 0, 0)
    bare = Overlay((header + b"em75.ovl").ljust(TEXT, b"\0") + text)
    folder = tmp_path / "data_files"
    folder.mkdir()
    (folder / f"file_{files.em_overlay(75):05d}.bin").write_bytes(bare.file)
    assert run(capsys, "attacks", "75", "--data", str(tmp_path)) == (
        0,
        "em75  no attack spawner\n\n",
    )
    census = run(capsys, "attacks", "--census", "75", "--data", str(tmp_path))[1].split()
    assert census[:3] == ["em75", "-", "0"] and census[-1] == "no_spawner"


# --- census ---

LOG = """\
[lua] loaded mod brute_dmg.lua
[state] main=0 sub=1 (a1=5) t=10 d=1
[brute] t=10 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=500
[brute] t=11 sec=100/100 SAME out=1 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=510
[state] main=2 sub=2 (a1=7) t=30 d=2
[brute] t=31 sec=100/100 SAME out=2 in=0 bc0=1 eng=1.0 node=0x0 hp=2400 d=700
[state] main=0 sub=1 (a1=6) t=31 d=3
[state] main=4 sub=15 (a1=9) t=200 d=4
[state] main=0 sub=1 (a1=5) t=201 d=5
"""


def test_census_rows_name_the_verdict(tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(LOG)
    code, out = run(capsys, "census", "--log", str(log), "--min-samples", "1")
    rows = out.splitlines()[1:]
    assert code == 0
    assert rows[0].split() == ["(0,", "1)", "20.0", "1", "10", "holds,", "still", "a1", "[5]"]
    assert [row.split()[:2] for row in rows[1:]] == [["(4,", "15)"], ["(2,", "2)"]]
    assert all("short: bounces out" in row for row in rows[1:])


def test_census_state_rows_include_pairs_never_entered(tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(LOG)
    out = run(capsys, "census", "--log", str(log), "--state", "9,9", "--top", "0")[1]
    assert out.splitlines()[-1].split()[:2] == ["(9,", "9)"] and "never entered" in out


def test_census_without_a_log(tmp_path, capsys):
    assert main(["census", "--log", str(tmp_path / "missing.log")]) == 1
    assert "no log at" in capsys.readouterr().err


# --- abi ---


def test_abi_inventory_lists_overlays_only(tmp_path, capsys):
    data = game_dir(tmp_path)
    (tmp_path / "data_files" / "file_00001.bin").write_bytes(b"not an overlay" * 8)
    code, out = run(capsys, "abi", "inventory", "--data", data)
    lines = out.splitlines()
    assert code == 0 and len(lines) == 2 and lines[1].endswith("em75.ovl")
    assert lines[1].split()[:5] == [
        f"file_{files.em_overlay(75):05d}.bin",
        "1",
        f"0x{LOAD:08X}",
        "124",
        "512",
    ]
    only_em = run(capsys, "abi", "inventory", "--em", "--data", data)[1].splitlines()
    assert len(only_em) == 2


def test_abi_inventory_skips_non_species_with_em_only(tmp_path, capsys):
    data = game_dir(tmp_path)
    other = species_overlay().file.replace(b"em75.ovl", b"stage1.ovl")
    (tmp_path / "data_files" / "file_00002.bin").write_bytes(other)
    assert len(run(capsys, "abi", "inventory", "--data", data)[1].splitlines()) == 3
    assert len(run(capsys, "abi", "inventory", "--em", "--data", data)[1].splitlines()) == 2


# --- a whole game: BOOT.BIN, game_task and game_sub besides the species ---

EBOOT = 0x0020_0000
SLOT_OWN = 3
"""The entity vtable slot the species overlay overrides."""


def boot_elf(data_words: list[int]) -> bytes:
    """A plain ELF with one PT_LOAD at EBOOT holding a two-word .text and the given .data."""
    text, data = (
        struct.pack("<2I", asm.RET, asm.NOP),
        struct.pack(f"<{len(data_words)}I", *data_words),
    )
    names = b"\0.text\0.data\0.shstrtab\0"
    text_at = 52 + 32
    data_at = text_at + len(text)
    names_at = data_at + len(data)
    sections_at = names_at + len(names)
    header = struct.pack(
        "<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01\x01" + bytes(9), 2, 8, 1, EBOOT, 52, sections_at, 0,
        52, 32, 1, 40, 4, 3,
    )  # fmt: skip
    segment = struct.pack("<8I", 1, text_at, EBOOT, EBOOT, len(text + data), len(text + data), 7, 4)
    sections = (
        bytes(40)
        + struct.pack("<10I", 1, 1, 6, EBOOT, text_at, len(text), 0, 0, 4, 0)
        + struct.pack("<10I", 7, 1, 3, EBOOT + len(text), data_at, len(data), 0, 0, 4, 0)
        + struct.pack("<10I", 13, 3, 0, 0, names_at, len(names), 0, 0, 1, 0)
    )
    return header + segment + text + data + names + sections


def entity_vtable() -> list[int]:
    """A zero pair, then slots: game_task's spawn function everywhere but SLOT_OWN and the
    animation events slot."""
    slots = [addresses.EFFECT_SPAWN] * 61
    slots[SLOT_OWN] = slots[events.SLOT] = FIRST_HANDLER
    return [0, 0, *slots, 0xFFFF_FFFF]


def whole_game(tmp_path: Path) -> str:
    """Species 75 is the synthetic overlay, every other species a stub; one entity vtable."""
    data = game_dir(tmp_path, (75,))
    folder = tmp_path / "data_files"
    stub = struct.pack("<2I", asm.RET, asm.NOP)

    def write(file_id: int, name: str, load: int, text: bytes) -> None:
        header = struct.pack("<4sIIIIIII", b"MWo3", 1, load, len(text), 0, 0, 0, 0)
        built = (header + name.encode()).ljust(TEXT, b"\0") + text
        (folder / f"file_{file_id:05d}.bin").write_bytes(built)

    for number in files.EM_SPECIES:
        if number != 75:
            write(files.em_overlay(number), f"em{number:02d}.ovl", LOAD, stub)
    task_text = struct.pack("<2I", PROLOGUE, asm.RET)
    write(files.GAME_TASK, "game_task.ovl", addresses.EFFECT_SPAWN - TEXT, task_text)
    write(files.GAME_SUB, "game_sub.ovl", 0x0030_0000, stub)
    (tmp_path / "PSP_GAME" / "SYSDIR").mkdir(parents=True)
    (tmp_path / "PSP_GAME" / "SYSDIR" / "BOOT.BIN").write_bytes(boot_elf(entity_vtable()))
    return data


@pytest.fixture
def whole(tmp_path):
    return whole_game(tmp_path)


def test_abi_vtables_names_the_owner_and_its_overrides(whole, capsys):
    code, out = run(capsys, "abi", "vtables", "--data", whole)
    rows = out.splitlines()
    assert code == 0 and rows[0].split() == [
        "vtable",
        "species",
        "ptrs",
        "score",
        "2nd",
        "overrides",
    ]
    assert rows[1].split() == [
        f"0x{EBOOT + 8:08X}",
        "em75",
        "2",
        "100%",
        "0%",
        f"{SLOT_OWN},{events.SLOT}",
    ]


def test_abi_interface_lists_what_the_species_overrides(whole, capsys):
    code, out = run(capsys, "abi", "interface", "--data", whole)
    assert code == 0 and "mandatory: 2 slot(s)" in out and "optional: 0 slot(s)" in out
    assert f"  {SLOT_OWN:3d} vt+0x014  1/1  em75 0x{FIRST_HANDLER:08X}" in out
    assert out.splitlines()[-1] == "base: 59 slot(s) no species overrides"


def test_intel_prints_the_document(whole, capsys):
    code, out = run(capsys, "intel", "75", "--stdout", "--data", whole)
    doc = json.loads(out)
    assert code == 0 and doc["host_species"] == 75 and doc["generated_by"] == "mhfu intel"
    assert doc["overlay"]["name"] == "em75.ovl" and doc["pairs"] == []
    assert doc["census"]["present"] is False and "no census log given" in doc["census"]["reason"]
    assert doc["attacks"]["present"] is True
    assert doc["static"]["effect_sites"] == 3 and doc["static"]["effect_sites_computed"] == 1


def test_intel_writes_one_file_and_a_summary(whole, tmp_path, capsys):
    out_dir = tmp_path / "species"
    code, out = run(capsys, "intel", "75", "--out", str(out_dir), "--data", whole)
    written = out_dir / "em75.json"
    assert code == 0 and json.loads(written.read_text())["host_species"] == 75
    assert out.splitlines()[0].startswith("em75.ovl  species 75  0 pair(s), 0 with a handler")
    assert out.splitlines()[-1].startswith(f"  -> {written} (")
    assert run(capsys, "intel", "75", "-q", "--out", str(out_dir), "--data", whole)[1] == ""


def test_intel_attaches_the_census_of_a_single_species(whole, tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(LOG)
    out = run(capsys, "intel", "75", "--stdout", "--log", str(log), "--data", whole)[1]
    census = json.loads(out)["census"]
    assert census["present"] is True and census["observed_pairs"] == 3
    other = run(capsys, "intel", "75", "--stdout", "--log", str(log), "--census-species", "1",
                "--data", whole)[1]  # fmt: skip
    reason = json.loads(other)["census"]["reason"]
    assert reason == f"the census in {log} was taken from species 1, not 75"


def test_intel_without_a_census_names_the_reason(whole, tmp_path, capsys):
    out = run(
        capsys, "intel", "75", "--stdout", "--log", str(tmp_path / "none.log"), "--data", whole
    )
    assert "no log at" in json.loads(out[1])["census"]["reason"]
