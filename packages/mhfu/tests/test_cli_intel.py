# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct
from pathlib import Path

import pytest
from mhfu import addresses, files, hitbox, hitzone
from mhfu.cli import main
from mhfu.em import events, intel
from mhfu.mips import Code
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import (
    CENSUS_LOG,
    LOAD,
    bare_overlay,
    em_files,
    overlay_image,
    run_command,
    write_game,
)
from modkit_testing import mips as asm
from modkit_testing.attack_tables import HANDLE_AT, SETTER_WORDS, attack_table_overlay

PROLOGUE = asm.addiu("sp", "sp", -0x10)
SPAWN = addresses.ATTACK_SPAWNERS
FIRST_HANDLER = LOAD + TEXT + 4 * SETTER_WORDS


def species_code() -> list[int]:
    """Words of the overlay: a handler spawning effects 40 and 41 (the second on a computed bone)
    and the attacks 0 to 2, and one spawning a computed id."""
    return [
        PROLOGUE,  # the first handler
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
        PROLOGUE,  # a handler with a computed id
        asm.lbu("a1", 0x10, "a0"),
        asm.jal(addresses.EFFECT_SPAWN),
        asm.li("t0", 7),
        asm.RET,
        asm.NOP,
    ]


def species_overlay() -> Overlay:
    """The shared attack-table overlay with the handlers above after its setter block."""
    return attack_table_overlay(extra_code=species_code())


def game_dir(tmp_path: Path, species: tuple[int, ...] = (75,)) -> str:
    return write_game(tmp_path, em_files(species_overlay(), species))


@pytest.fixture
def data(tmp_path):
    return game_dir(tmp_path)


@pytest.mark.parametrize("name", ["75", "em75", "em75.ovl"])
def test_species_spelling(name, data, capsys):
    assert run_command(capsys, "effects", name, "--data", data)[0] == 0


@pytest.mark.parametrize("name", ["3", "em3", "x"])
def test_unknown_species_is_a_usage_error(name, data, capsys):
    with pytest.raises(SystemExit):
        main(["effects", name, "--data", data])
    assert "not one of the em overlays" in capsys.readouterr().err


def test_effects_per_handler(data, capsys):
    code, out, _ = run_command(capsys, "effects", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0
    assert lines[0].startswith("em75  3 spawn site(s), 2 with a literal id, 1 computed; wrappers")
    assert f"  fn 0x{FIRST_HANDLER:08X}   2  40@b5 41@b?" in lines


def test_effects_census_lists_the_species_sharing_an_id(tmp_path, capsys):
    both = game_dir(tmp_path, (1, 75))
    out = run_command(capsys, "effects", "--census", "1", "75", "--data", both)[1].splitlines()
    assert "em01   2 id(s): 40 41" in out and "em75   2 id(s): 40 41" in out
    assert "  40  2 species  em01:1 em75:1" in out


def test_attacks_per_handler(data, capsys):
    code, out, _ = run_command(capsys, "attacks", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0
    assert lines[0].endswith("3 site(s), 3 literal; table 3 records -> consistent")
    assert lines[1].startswith(f"  fn 0x{FIRST_HANDLER:08X}  id 0 (power 0, set 0")
    assert "id 1 (power 50, set 0: b3 r90, b5 r90)" in lines[1]
    assert "id 2 (power 70, set 1: b126 r90)" in lines[1]


def test_attacks_census_is_one_line_per_species(data, capsys):
    out = run_command(capsys, "attacks", "--census", "75", "--data", data)[1]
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
    write_game(tmp_path, em_files(bare_overlay("em75.ovl"), [75]))
    assert run_command(capsys, "attacks", "75", "--data", str(tmp_path)) == (
        0,
        "em75  no attack spawner\n\n",
        "",
    )
    census = run_command(capsys, "attacks", "--census", "75", "--data", str(tmp_path))[1].split()
    assert census[:3] == ["em75", "-", "0"] and census[-1] == "no_spawner"


# --- census ---


def test_census_rows_name_the_verdict(tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(CENSUS_LOG)
    code, out, _ = run_command(capsys, "census", "--log", str(log), "--min-samples", "1")
    rows = out.splitlines()[1:]
    assert code == 0
    assert rows[0].split() == ["(0,", "1)", "20.0", "1", "10", "holds,", "still", "a1", "[5]"]
    assert [row.split()[:2] for row in rows[1:]] == [["(4,", "15)"], ["(2,", "2)"]]
    assert all("short: bounces out" in row for row in rows[1:])


def test_census_state_rows_include_pairs_never_entered(tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(CENSUS_LOG)
    out = run_command(capsys, "census", "--log", str(log), "--state", "9,9", "--top", "0")[1]
    assert out.splitlines()[-1].split()[:2] == ["(9,", "9)"] and "never entered" in out


def test_census_without_a_log(tmp_path, capsys):
    assert main(["census", "--log", str(tmp_path / "missing.log")]) == 1
    assert "no log at" in capsys.readouterr().err


# --- abi ---


def test_abi_inventory_lists_overlays_only(tmp_path, capsys):
    data = game_dir(tmp_path)
    write_game(tmp_path, {1: b"not an overlay" * 8})
    code, out, _ = run_command(capsys, "abi", "inventory", "--data", data)
    lines = out.splitlines()
    assert code == 0 and len(lines) == 2 and lines[1].endswith("em75.ovl")
    assert lines[1].split()[:5] == [
        f"file_{files.em_overlay(75):05d}.bin",
        "1",
        f"0x{LOAD:08X}",
        str(4 * (SETTER_WORDS + len(species_code()))),
        "512",
    ]
    only_em = run_command(capsys, "abi", "inventory", "--em", "--data", data)[1].splitlines()
    assert len(only_em) == 2


def test_abi_inventory_skips_non_species_with_em_only(tmp_path, capsys):
    data = game_dir(tmp_path)
    other = species_overlay().file.replace(b"em75.ovl", b"stage1.ovl")
    write_game(tmp_path, {2: other})
    assert len(run_command(capsys, "abi", "inventory", "--data", data)[1].splitlines()) == 3
    assert len(run_command(capsys, "abi", "inventory", "--em", "--data", data)[1].splitlines()) == 2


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
    built = {
        files.em_overlay(number): bare_overlay(f"em{number:02d}.ovl")
        for number in files.EM_SPECIES
        if number != 75
    }
    built[files.em_overlay(75)] = species_overlay()
    task_text = struct.pack("<2I", PROLOGUE, asm.RET)
    built[files.GAME_TASK] = overlay_image(
        "game_task.ovl", task_text, load=addresses.EFFECT_SPAWN - TEXT
    )
    built[files.GAME_SUB] = bare_overlay("game_sub.ovl", 0x0030_0000)
    data = write_game(tmp_path, built)
    (tmp_path / "PSP_GAME" / "SYSDIR").mkdir(parents=True)
    (tmp_path / "PSP_GAME" / "SYSDIR" / "BOOT.BIN").write_bytes(boot_elf(entity_vtable()))
    return data


@pytest.fixture
def whole(tmp_path):
    return whole_game(tmp_path)


def test_abi_vtables_names_the_owner_and_its_overrides(whole, capsys):
    code, out, _ = run_command(capsys, "abi", "vtables", "--data", whole)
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
    code, out, _ = run_command(capsys, "abi", "interface", "--data", whole)
    assert code == 0 and "mandatory: 2 slot(s)" in out and "optional: 0 slot(s)" in out
    assert f"  {SLOT_OWN:3d} vt+0x014  1/1  em75 0x{FIRST_HANDLER:08X}" in out
    assert out.splitlines()[-1] == "base: 59 slot(s) no species overrides"


def test_intel_prints_the_document(whole, capsys):
    code, out, _ = run_command(capsys, "intel", "75", "--stdout", "--data", whole)
    doc = json.loads(out)
    assert code == 0 and doc["host_species"] == 75 and doc["generated_by"] == "mhfu intel"
    assert doc["overlay"]["name"] == "em75.ovl" and doc["pairs"] == []
    assert doc["census"]["present"] is False and "no census log given" in doc["census"]["reason"]
    assert doc["attacks"]["present"] is True
    assert doc["static"]["effect_sites"] == 3 and doc["static"]["effect_sites_computed"] == 1


def test_intel_writes_one_file_and_a_summary(whole, tmp_path, capsys):
    out_dir = tmp_path / "species"
    code, out, _ = run_command(capsys, "intel", "75", "--out", str(out_dir), "--data", whole)
    written = out_dir / "em75.json"
    assert code == 0 and json.loads(written.read_text())["host_species"] == 75
    assert out.splitlines()[0].startswith("em75.ovl  species 75  0 pair(s), 0 with a handler")
    assert out.splitlines()[-1].startswith(f"  -> {written} (")
    assert run_command(capsys, "intel", "75", "-q", "--out", str(out_dir), "--data", whole)[1] == ""


def test_intel_attaches_the_census_of_a_single_species(whole, tmp_path, capsys):
    log = tmp_path / "framework.log"
    log.write_text(CENSUS_LOG)
    out = run_command(capsys, "intel", "75", "--stdout", "--log", str(log), "--data", whole)[1]
    census = json.loads(out)["census"]
    assert census["present"] is True and census["observed_pairs"] == 3
    argv = ["intel", "75", "--stdout", "--log", str(log), "--census-species", "1", "--data", whole]
    other = run_command(capsys, *argv)[1]
    reason = json.loads(other)["census"]["reason"]
    assert reason == f"the census in {log} was taken from species 1, not 75"


def test_intel_without_a_census_names_the_reason(whole, tmp_path, capsys):
    out = run_command(
        capsys, "intel", "75", "--stdout", "--log", str(tmp_path / "none.log"), "--data", whole
    )
    assert "no log at" in json.loads(out[1])["census"]["reason"]


# --- the attacks block of the species document ---

RECORD_VALUES = {
    "UNKNOWN_01": 9,
    "POWER": 60,
    "KIND": 3,
    "FAMILY": 0x10,
    "ANGLE": 200,
    "TAG": 0x27,
    "ELEMENT": 0x21,
    "VOLUME_SET": 1,
}
FIRST_RECORD_AT = 0x28


def attacks_doc(record_values=None, volumes=None, extra_code=None):
    """`intel.attacks` of the shared overlay with record 1's fields and volume records set.

    `volumes` maps a data offset to a volume record's bytes."""
    ovl = attack_table_overlay(extra_code=species_code() if extra_code is None else extra_code)
    data_at = TEXT + len(ovl.text)
    image = bytearray(ovl.file)
    for name, value in (record_values or {}).items():
        image[data_at + FIRST_RECORD_AT + getattr(addresses.ATTACK_RECORD, name)] = value
    if record_values:
        half = data_at + FIRST_RECORD_AT + addresses.ATTACK_RECORD.HALF_0C
        image[half : half + 2] = struct.pack("<H", 0x1234)
        word = data_at + FIRST_RECORD_AT + addresses.ATTACK_RECORD.VALUE_14
        image[word : word + 4] = struct.pack("<I", 25)
    for at, blob in (volumes or {}).items():
        image[data_at + at : data_at + at + len(blob)] = blob
    patched = Overlay(bytes(image), ovl.name)
    code = Code(patched, patched.text)
    return intel.attacks(hitbox.tables(patched), code, 75, intel.Credit.from_code(code))


def test_attacks_header():
    doc = attacks_doc()
    assert doc["present"] is True and doc["source"] == "mhfu.hitbox + mhfu.em.attacks"
    assert doc["setter"] == f"0x{addresses.ATTACK_TABLE_SETTER:08X}"
    assert doc["spawner"] == f"0x{SPAWN:08X}"
    assert (doc["spawner_sites"], doc["spawner_literal_sites"]) == (3, 3)
    assert doc["join"] == "consistent" and doc["join_provenance"].startswith("inferred:")
    assert doc["extra_spawners"] == []
    assert doc["id_offsets"] == {"75": 0, "76": 33, "88": 70}
    assert doc["field_provenance"] == {
        name: field.doc for name, field in intel.RECORD_FIELDS.items()
    }
    assert set(intel.RECORD_FIELDS) == set(doc["field_provenance"])
    assert (doc["attack_sites"], doc["attack_sites_uncredited"]) == (3, 3)
    assert len(doc["tables"]) == 1


def test_attacks_other_species():
    ovl = species_overlay()
    code = Code(ovl, ovl.text)
    other = intel.attacks(hitbox.tables(ovl), code, 76, intel.Credit.from_code(code))
    assert other["id_offsets"] == {"76": 0}
    handler = FIRST_HANDLER
    credit = intel.Credit.from_code(code)
    assert credit.attacks_of(handler) == ([0, 1, 2], 3, 0) and credit.attacks_credited


def test_attacks_table_block():
    (table,) = attacks_doc()["tables"]
    data_at = LOAD + TEXT + 4 * (SETTER_WORDS + len(species_code()))
    assert table["handle"] == f"0x{data_at + HANDLE_AT:08X}"
    assert table["records"] == f"0x{data_at + 0x10:08X}"
    assert table["volume_table"] == f"0x{data_at + 0x80:08X}"
    assert (table["n_records"], table["n_sets"], table["primary"], table["rigged"]) == (
        3,
        2,
        True,
        True,
    )
    first, second = table["sets"]
    assert (first["index"], first["va"], first["count"]) == (0, f"0x{data_at + 0x100:08X}", 2)
    assert first["bones"] == [3, 5] and first["rigged"] is True
    assert (second["index"], second["count"], second["bones"], second["rigged"]) == (
        1,
        1,
        [],
        False,
    )
    assert [record["id"] for record in table["attacks"]] == [0, 1, 2]


def test_attacks_record_fields():
    (table,) = attacks_doc(RECORD_VALUES)["tables"]
    record = table["attacks"][0]
    assert record["id"] == 0 and record["va"] == table["records"]
    # record 0 is the lead row at the table start; record 1 holds the patched values
    patched = table["attacks"][1]
    assert patched == {
        "id": 1,
        "va": f"0x{int(table['records'], 16) + 0x18:08X}",
        "power": 60,
        "element": "0x21",
        "volume": 1,
        "kind": 3,
        "flags": "0x10",
        "angle": 200,
        "tag": "0x27",
        "u16_0c": 0x1234,
        "value_14": 25,
        "raw": patched["raw"],
    }
    assert len(patched["raw"]) == 2 * 0x18 and patched["raw"][4:6] == "3c"


def test_attack_volume_fields():
    volumes = {
        0x100: hitzone.pack(3, hitzone.SPHERE, 0, 0, 0x12, 55.5, (1.5, 2.5, 3.5)),
        0x128: hitzone.pack(5, hitzone.SPHERE, 2, 4, 0, 90.0, (0.0, 0.0, 0.0)),
        0x180: hitzone.pack(0x7E, hitzone.CAPSULE, 1, 0, 0, 90.0, (1.0, 2.0, 3.0), (4.0, 5.0, 6.0)),
    }
    first, second = attacks_doc(volumes=volumes)["tables"][0]["sets"]
    assert first["spheres"][0] == {
        "bone": 3,
        "shape": "sphere",
        "radius": 55.5,
        "a": [1.5, 2.5, 3.5],
        "flags": "0x12",
    }
    assert first["spheres"][1] == {
        "bone": 5,
        "shape": "sphere",
        "radius": 90.0,
        "a": [0.0, 0.0, 0.0],
        "row_part": [2, 4],
    }
    assert second["spheres"] == [
        {
            "bone": 0x7E,
            "shape": "capsule",
            "radius": 90.0,
            "a": [1.0, 2.0, 3.0],
            "b": [4.0, 5.0, 6.0],
            "row_part": [1, 0],
        }
    ]
    assert not any("hitzone_row" in sphere or "part" in sphere for sphere in first["spheres"])


def test_attacks_rounds_to_four_digits():
    volumes = {
        0x100: hitzone.pack(3, hitzone.SPHERE, 0, 0, 0, 1.23456789, (0.00004, 0.0, 3000.12345))
    }
    sphere = attacks_doc(volumes=volumes)["tables"][0]["sets"][0]["spheres"][0]
    assert sphere["radius"] == 1.2346 and sphere["a"] == [0.0, 0.0, 3000.1235]


def test_attacks_without_a_setter_call():
    ovl = attack_table_overlay(setter=False, extra_code=species_code())
    code = Code(ovl, ovl.text)
    doc = intel.attacks(hitbox.tables(ovl), code, 75, intel.Credit.from_code(code))
    assert doc["present"] is False and doc["spawner"] == f"0x{SPAWN:08X}"
    assert doc["reason"].startswith("neither the overlay nor")
    bare = bare_overlay("em75.ovl")
    code = Code(bare, bare.text)
    doc = intel.attacks(hitbox.tables(bare), code, 75, intel.Credit.from_code(code))
    assert doc["spawner"] is None and doc["present"] is False


def test_attacks_uncredited_sites():
    ovl = species_overlay()
    code = Code(ovl, ovl.text)
    credit = intel.Credit.from_code(code)
    credit.attacks_credited.add(credit.attacks[0].site)
    doc = intel.attacks(hitbox.tables(ovl), code, 75, credit)
    assert doc["attack_sites"] == 3 and doc["attack_sites_uncredited"] == 2


def spawn_calls(target, ids):
    """A function calling the attack spawner `target` once per literal id."""
    calls = [word for attack_id in ids for word in (asm.jal(target), asm.li("a2", attack_id))]
    return [PROLOGUE, *calls, asm.RET, asm.NOP]


def test_traced_spawner():
    code = spawn_calls(addresses.TIGREX_ATTACK_SPAWN, [0, 1, 2]) + spawn_calls(SPAWN, [7])
    doc = attacks_doc(extra_code=code)
    assert doc["spawner"] == f"0x{addresses.TIGREX_ATTACK_SPAWN:08X}" and doc["join"] == "measured"
    assert doc["join_provenance"].startswith("measured: traced in the running game")
    assert doc["extra_spawners"] == [{"fn": f"0x{SPAWN:08X}", "sites": 1, "ids": [7]}]
    assert (doc["spawner_sites"], doc["spawner_literal_sites"]) == (3, 3)
