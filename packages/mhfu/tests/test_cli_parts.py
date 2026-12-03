# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from collections.abc import Mapping
from pathlib import Path

import pytest
from mhfu import addresses, files, hitzone, inject
from mhfu.cli import main
from mhfu.em import intel
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import (
    LOAD,
    em_files,
    overlay_image,
    run_command,
    write_game,
)
from modkit_testing.attack_tables import SETTER_WORDS, TABLE_AT, attack_table_overlay

TEXT_SIZE = 0x28
DATA = LOAD + TEXT + TEXT_SIZE
assert TEXT_SIZE == 4 * SETTER_WORDS
GRIDS = 2
EXTRA_SPECIES = 76
"""A species id with no overlay of its own, whose hit volumes are em75's."""


def record(
    bone: int,
    row: int = 0,
    part: int = 0,
    shape: int = 0,
    radius: float = 90.0,
    at: float = 1.0,
    flags: int = 0,
) -> bytes:
    return struct.pack("<4HIf6f", bone, shape, row, part, flags, radius, at, at, at, 4, 5, 6)


SENTINEL = struct.pack("<H", hitzone.SENTINEL_BONE).ljust(hitzone.STRIDE, b"\0")
HURTBOX_AT = 0x28


def overlay(data: bytes, text: bytes = bytes(TEXT_SIZE)) -> Overlay:
    return overlay_image("em75.ovl", text, data)


def hitzone_overlay() -> Overlay:
    """Data: five hurtbox records, rows and parts in range, and a sentinel."""
    hurtbox = b"".join(record(bone, row=bone % 7, part=bone % 8) for bone in range(1, 6))
    data = bytearray(0x200)
    data[HURTBOX_AT : HURTBOX_AT + len(hurtbox) + 0x28] = hurtbox + SENTINEL
    return overlay(bytes(data))


def game_task(
    rows: tuple[int, ...], broken_grid: bool = False, set_at: Mapping[int, int] | None = None
) -> Overlay:
    """A species table in which each of `rows` points at em75's hurtbox set (or at the data
    offset `set_at` gives it) and at grids."""
    table = addresses.SPECIES_TABLE
    size = 0x90 * 0x1D0
    data = bytearray(size)
    for species in rows:
        row = species * addresses.SPECIES.stride
        grids = 0x60 * 0x1D0 + species * 0x100
        states = grids + GRIDS * 0x48
        own = (set_at or {}).get(species, HURTBOX_AT)
        struct.pack_into("<I", data, row + addresses.SPECIES.HURTBOX_SET, DATA + own)
        struct.pack_into("<I", data, row + addresses.SPECIES.HITZONE_STATES, table + states)
        for grid in range(GRIDS):
            percent = bytes(
                (10 * line + column + grid) % 200 for line in range(7) for column in range(10)
            )
            data[grids + grid * 0x48 : grids + grid * 0x48 + 70] = percent
            struct.pack_into("<I", data, states + 4 * grid, table + grids + grid * 0x48)
        if broken_grid and species == 75:
            data[grids + 0x46] = 9
    return overlay_image("game_task.ovl", bytes(0x10), bytes(data), load=table - TEXT - 0x10)


def game_dir(tmp_path: Path, task: Overlay | None, ems: Overlay | None) -> str:
    """Every em species file is `ems`; file GAME_TASK is `task`."""
    found = {} if task is None else {files.GAME_TASK: task}
    return write_game(tmp_path, found | (em_files(ems) if ems else {}))


@pytest.fixture
def zones(tmp_path):
    return game_dir(tmp_path, game_task((*files.EM_SPECIES, EXTRA_SPECIES)), hitzone_overlay())


def test_hitzones_summary(capsys, zones):
    code, out, _ = run_command(capsys, "hitzones", "--data", zones)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em   hurtbox sets  own set          recs  grids"
    assert len(lines) == 1 + len(files.EM_SPECIES)
    rows = {line.split()[0]: line.split()[1:] for line in lines[1:]}
    assert rows["em75"] == ["1", f"0x{DATA + HURTBOX_AT:08X}", "5", str(GRIDS)]


def test_hitzones_summary_without_a_row(capsys, tmp_path):
    only_one = game_dir(tmp_path, game_task((75,)), hitzone_overlay())
    lines = run_command(capsys, "hitzones", "--data", only_one)[1].splitlines()
    rows = {line.split()[0]: line.split()[1:] for line in lines[1:]}
    assert rows["em1"] == ["1", "-", "0"]
    assert rows["em75"] == ["1", f"0x{DATA + HURTBOX_AT:08X}", "5", "2"]


def test_hitzones_one_species(capsys, zones):
    code, out, _ = run_command(capsys, "hitzones", "75", "--data", zones)
    lines = out.splitlines()
    assert code == 0
    assert lines[0] == f"species 75 in em75.ovl; walks 0x{DATA + HURTBOX_AT:08X}"
    assert f"  0x{DATA + HURTBOX_AT:08X}  hurtbox    5 recs (0 capsule)  bones  5" in out
    assert "<- species 1\n" in out
    assert f"\n{GRIDS} grid(s) at 0x" in out
    state_one = out.split("  -- state 1")[1].splitlines()
    assert state_one[3].split() == ["2", "21", "22", "23", "24", "25", "26", "27", "28", "29", "30"]
    header = next(line for line in lines if line.strip().startswith("row"))
    assert header.split() == ["row", *hitzone.COLUMNS]


def test_hitzones_borrowed_set_resolves_the_owner(capsys, zones):
    code, out, _ = run_command(capsys, "hitzones", str(EXTRA_SPECIES), "--data", zones)
    assert code == 0 and out.startswith(f"species {EXTRA_SPECIES} in em75.ovl; walks 0x")


def test_hitzones_unknown_species(capsys, zones):
    code, _, err = run_command(capsys, "hitzones", "9", "--data", zones)
    assert code == 1 and "no big-monster overlay holds species 9's hit volumes" in err


def test_hitzones_without_grids(capsys, tmp_path):
    task = game_task((75,))
    data = bytearray(task.file)
    states_at = TEXT + 0x10 + 75 * addresses.SPECIES.stride + addresses.SPECIES.HITZONE_STATES
    data[states_at : states_at + 4] = bytes(4)
    game = game_dir(tmp_path, Overlay(bytes(data)), hitzone_overlay())
    assert run_command(capsys, "hitzones", "75", "--data", game)[1].endswith("no hitzone grids\n")


def test_hitzones_verify_passes(capsys, zones):
    code, out, _ = run_command(capsys, "hitzones", "--verify", "--data", zones)
    assert code == 0 and out.splitlines()[-1] == "all checks passed"
    assert f"  em75  1 hurtbox set(s)  own 0x{DATA + HURTBOX_AT:08X}   5 recs  ok" in out
    species = len(files.EM_SPECIES) + 1
    assert f"  {species} species, {species * GRIDS} grids, pads zero" in out


def test_hitzones_verify_flags_a_species_without_a_set(capsys, tmp_path):
    game = game_dir(tmp_path, game_task((75,)), hitzone_overlay())
    code, out, _ = run_command(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "  em1   1 hurtbox set(s)  own NONE (not found by shape)  FAILED" in out
    assert out.splitlines()[-1] == f"{len(files.EM_SPECIES) - 1} problem(s)"


def test_hitzones_verify_flags_a_pad_byte(capsys, tmp_path):
    game = game_dir(tmp_path, game_task(files.EM_SPECIES, broken_grid=True), hitzone_overlay())
    code, out, _ = run_command(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "pads NOT ZERO" in out and out.splitlines()[-1] == "1 problem(s)"


def test_hitzone_verify_flags_an_out_of_range_row(capsys, tmp_path):
    bad = overlay(
        bytes(HURTBOX_AT) + record(1, row=hitzone.MAX_ROW + 1) * 3 + SENTINEL + bytes(0x80)
    )
    game = game_dir(tmp_path, game_task(files.EM_SPECIES), bad)
    code, out, _ = run_command(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "FAILED" in out


# --- hitboxes ---


@pytest.fixture
def boxes(tmp_path):
    return game_dir(tmp_path, None, attack_table_overlay(kind=3))


def test_hitboxes_summary(capsys, boxes):
    code, out, _ = run_command(capsys, "hitboxes", "--data", boxes)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em   tables  attacks  sets  volumes"
    assert lines[1].split() == ["em1", "1", "3", "2", "3"]
    assert len(lines) == 1 + len(files.EM_SPECIES)


def test_hitboxes_one_species(capsys, boxes):
    code, out, _ = run_command(capsys, "hitboxes", "75", "--data", boxes)
    lines = out.splitlines()
    assert code == 0
    assert lines[0] == (
        f"handle 0x{DATA:08X}  records 0x{DATA + 0x10:08X} x3"
        f"  volumes 0x{DATA + TABLE_AT:08X} x2  (primary)"
    )
    assert lines[1:] == [
        "  [  1] power= 50 vol= 0 elem=0x00 kind=3 ang=  0 tag=0x00  -> bone3 r=90, bone5 r=90",
        "  [  2] power= 70 vol= 1 elem=0x00 kind=3 ang=  0 tag=0x00  -> bone126/cap r=90",
    ]


def test_hitboxes_without_a_setter_call(capsys, tmp_path):
    game = game_dir(tmp_path, None, attack_table_overlay(setter=False, kind=3))
    code, out, _ = run_command(capsys, "hitboxes", "75", "--data", game)
    assert code == 0 and out == "em75.ovl: no attack table, the overlay never calls the setter\n"


def test_hitboxes_verify_passes(capsys, boxes):
    code, out, _ = run_command(capsys, "hitboxes", "--verify", "--data", boxes)
    assert code == 0 and out.splitlines()[-1] == "all checks passed"
    assert "  em75  1 table(s)    3 attacks   2 sets  ok" in out


def test_hitboxes_verify_reports_a_missing_setter(capsys, tmp_path):
    game = game_dir(tmp_path, None, attack_table_overlay(setter=False, kind=3))
    code, out, _ = run_command(capsys, "hitboxes", "--verify", "--data", game)
    assert code == 0 and "  em75  0 table(s)    0 attacks   0 sets  no setter call" in out


# --- inject ---


def test_inject_places_the_file_and_its_original(capsys, tmp_path):
    pac, orig, out_dir = tmp_path / "new.pac", tmp_path / "orig.pac", tmp_path / "inject"
    pac.write_bytes(b"new" * 4)
    orig.write_bytes(b"old" * 8)
    code, out, _ = run_command(
        capsys, "inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out_dir)
    )
    assert code == 0
    placed = out_dir / inject.inject_filename(6185)
    assert placed.read_bytes() == b"new" * 4
    assert (out_dir / (inject.inject_filename(6185) + inject.ORIG)).read_bytes() == b"old" * 8
    assert out.startswith(str(placed)) and inject.ORIG in out


def test_inject_refuses_a_larger_file_without_relocate(capsys, tmp_path):
    pac, orig, out_dir = tmp_path / "new.pac", tmp_path / "orig.pac", tmp_path / "inject"
    pac.write_bytes(bytes(100))
    orig.write_bytes(bytes(50))
    code, _, err = run_command(
        capsys, "inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out_dir)
    )
    assert code == 1 and "(100 > 50 bytes): use --relocate" in err and not out_dir.exists()
    code, _, _ = run_command(
        capsys, "inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out_dir), "--relocate"
    )
    assert code == 0 and (out_dir / inject.relocate_filename(6185)).read_bytes() == bytes(100)
    assert not (out_dir / inject.inject_filename(6185)).exists()


def test_inject_reads_the_original_from_the_game(capsys, tmp_path):
    game = write_game(tmp_path / "game", {6185: b"pristine"})
    pac = tmp_path / "new.pac"
    pac.write_bytes(b"mine")
    out_dir = tmp_path / "inject"
    argv = ["inject", "6185", str(pac), "--dir", str(out_dir), "--data", game]
    assert main(argv) == 0
    assert (out_dir / (inject.inject_filename(6185) + inject.ORIG)).read_bytes() == b"pristine"


# --- the parts block of the species document ---

SET_BONES_AT, SET_ROW_ONLY_AT = 0x28, 0x400
SET_UNKNOWN_AT = SET_BONES_AT + 6 * hitzone.STRIDE
SET_VOLUME_AT = SET_UNKNOWN_AT + 4 * hitzone.STRIDE
CAPSULE_FLAGS = 0x101


def parts_overlay() -> Overlay:
    """Back to back: a hurtbox set with a capsule, a set no hit could use and an attack volume
    set; then, apart, a two-record set only a species row names."""
    hurtbox = (
        record(1, row=1, part=1)
        + record(2, row=2, part=2, shape=hitzone.CAPSULE, radius=65.5, at=2.5, flags=CAPSULE_FLAGS)
        + b"".join(record(bone, row=bone % 7, part=bone % 8) for bone in (3, 4, 5))
        + hitzone.SENTINEL
    )
    unknown = record(5, row=1, part=1) * 3 + hitzone.SENTINEL
    volume = b"".join(record(bone, at=0.0) for bone in (4, 9, 12)) + hitzone.SENTINEL
    row_only = record(6, row=1, part=1) + record(7, row=2, part=0x0B) + hitzone.SENTINEL
    data = bytearray(0x500)
    for at, blob in (
        (SET_BONES_AT, hurtbox + unknown + volume),
        (SET_ROW_ONLY_AT, row_only),
    ):
        data[at : at + len(blob)] = blob
    return overlay(bytes(data))


def parts_doc(species_rows: Mapping[int, int], species: int = 75) -> dict:
    task = game_task(tuple(species_rows), set_at=species_rows)
    return intel.parts(task, parts_overlay(), species, "game_task.ovl")


def test_parts_sets():
    doc = parts_doc({75: SET_ROW_ONLY_AT, 76: SET_BONES_AT})
    assert doc["present"] is True and doc["source"] == "mhfu.hitzone"
    assert [(row["va"], row["kind"], row["count"]) for row in doc["sets"]] == [
        (f"0x{DATA + SET_BONES_AT:08X}", "hurtbox", 5),
        (f"0x{DATA + SET_VOLUME_AT:08X}", "volume", 3),
        (f"0x{DATA + SET_ROW_ONLY_AT:08X}", "hurtbox", 2),
    ]
    bones_set, volume_set, row_only_set = doc["sets"]
    assert (bones_set["bones"], bones_set["parts"], bones_set["rows"]) == ([1, 2, 3, 4, 5],) * 3
    assert bones_set["species"] == [76] and volume_set["species"] == []
    assert row_only_set["species"] == [75] and row_only_set["bones"] == [6, 7]
    assert row_only_set["parts"] == [1, 3]  # the damage deposit keeps the low three bits
    assert [sphere["part"] for sphere in row_only_set["spheres"]] == [1, 3]
    assert volume_set["bones"] == [4, 9, 12] and volume_set["parts"] == [0]
    assert doc["unclassified_runs"] == 1


def test_parts_spheres():
    doc = parts_doc({75: SET_ROW_ONLY_AT})
    plain, capsule = doc["sets"][0]["spheres"][:2]
    assert plain == {
        "bone": 1,
        "shape": "sphere",
        "hitzone_row": 1,
        "part": 1,
        "radius": 90.0,
        "a": [1.0, 1.0, 1.0],
    }
    assert capsule == {
        "bone": 2,
        "shape": "capsule",
        "hitzone_row": 2,
        "part": 2,
        "radius": 65.5,
        "a": [2.5, 2.5, 2.5],
        "b": [4.0, 5.0, 6.0],
        "flags": "0x101",
    }
    assert [set_doc["spheres"][0]["bone"] for set_doc in doc["sets"]] == [1, 4, 6]


def test_parts_active_set():
    doc = parts_doc({75: SET_ROW_ONLY_AT})
    assert doc["active_set"] == f"0x{DATA + SET_ROW_ONLY_AT:08X}" and doc["active_capacity"] == 2
    field = addresses.SPECIES_TABLE + 75 * addresses.SPECIES.stride + addresses.SPECIES.HURTBOX_SET
    assert doc["sphere_table_field"] == f"0x{field:08X}"
    other = parts_doc({75: SET_BONES_AT, 76: SET_ROW_ONLY_AT}, species=76)
    assert other["active_set"] == f"0x{DATA + SET_ROW_ONLY_AT:08X}"
    assert other["sphere_table_field"] == f"0x{field + addresses.SPECIES.stride:08X}"
    assert other["sets"][-1]["species"] == [76]
    assert len([row for row in other["sets"] if row["kind"] == "hurtbox"]) == 2


def test_parts_row_only_set():
    doc = parts_doc({75: SET_BONES_AT})
    assert [row["va"] for row in doc["sets"]].count(f"0x{DATA + SET_BONES_AT:08X}") == 1
    assert doc["active_capacity"] == 5 and doc["sets"][0]["species"] == [75]


def test_parts_without_a_set_of_its_own():
    task = game_task((75,), set_at={75: 0x10})
    doc = intel.parts(task, parts_overlay(), 75, "game_task.ovl")
    assert doc["active_set"] is None and doc["active_capacity"] is None
    assert len(doc["sets"]) == 2 and doc["sets"][0]["species"] == []


def test_parts_grid():
    grid = parts_doc({75: SET_BONES_AT})["grid"]
    row_address = addresses.SPECIES_TABLE + 75 * addresses.SPECIES.stride
    assert grid["present"] is True and grid["file"] == "game_task.ovl"
    assert grid["species_row"] == f"0x{row_address:08X}" and grid["state_table"].startswith("0x")
    assert grid["columns"] == list(hitzone.COLUMNS)
    assert grid["column_provenance"] == hitzone.COLUMN_PROVENANCE
    assert grid["element_bits"] == {
        "fire": "0x10",
        "water": "0x20",
        "dragon": "0x80",
        "thunder": "0x40",
        "ice": "0x100",
    }
    assert len(grid["states"]) == GRIDS and "SHARED" in grid["note"]
    assert grid["states"][0]["rows"][2] == [20 + column for column in range(10)]
    assert grid["states"][1]["rows"][0] == [1 + column for column in range(10)]
    assert grid["states"][0]["va"] != grid["states"][1]["va"]


def test_parts_without_a_grid():
    task = game_task((75,), set_at={75: SET_BONES_AT})
    states_at = TEXT + 0x10 + 75 * addresses.SPECIES.stride + addresses.SPECIES.HITZONE_STATES
    cut = bytearray(task.file)
    cut[states_at : states_at + 4] = bytes(4)
    states_field = addresses.SPECIES.HITZONE_STATES
    doc = intel.parts(Overlay(bytes(cut)), parts_overlay(), 75, "game_task.ovl")
    assert doc["grid"] == {
        "present": False,
        "reason": f"species 75 has no hitzone state table at row+0x{states_field:X}",
    }
    assert doc["present"] is True and doc["sets"]
