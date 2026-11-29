# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from pathlib import Path

import pytest
from mhfu import addresses, files, hitzone, inject
from mhfu.cli import main
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm

LOAD = 0x0010_0000
TEXT_SIZE = 0x28
DATA = LOAD + TEXT + TEXT_SIZE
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
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, LOAD, len(text), len(data), 0, 0, 0)
    return Overlay((header + b"em75.ovl").ljust(TEXT, b"\0") + text + data)


def hitzone_overlay() -> Overlay:
    """Data: five hurtbox records, rows and parts in range, and a sentinel."""
    hurtbox = b"".join(record(bone, row=bone % 7, part=bone % 8) for bone in range(1, 6))
    data = bytearray(0x200)
    data[HURTBOX_AT : HURTBOX_AT + len(hurtbox) + 0x28] = hurtbox + SENTINEL
    return overlay(bytes(data))


def game_task(rows: tuple[int, ...], broken_grid: bool = False) -> Overlay:
    """A species table in which each of `rows` points at em75's hurtbox set and at grids."""
    table = addresses.SPECIES_TABLE
    size = 0x90 * 0x1D0
    data = bytearray(size)
    for species in rows:
        row = species * addresses.SPECIES.stride
        grids = 0x60 * 0x1D0 + species * 0x100
        states = grids + GRIDS * 0x48
        struct.pack_into("<I", data, row + addresses.SPECIES.HURTBOX_SET, DATA + HURTBOX_AT)
        struct.pack_into("<I", data, row + addresses.SPECIES.HITZONE_STATES, table + states)
        for grid in range(GRIDS):
            percent = bytes(
                (10 * line + column + grid) % 200 for line in range(7) for column in range(10)
            )
            data[grids + grid * 0x48 : grids + grid * 0x48 + 70] = percent
            struct.pack_into("<I", data, states + 4 * grid, table + grids + grid * 0x48)
        if broken_grid and species == 75:
            data[grids + 0x46] = 9
    load = table - TEXT - 0x10
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, load, 0x10, len(data), 0, 0, 0)
    return Overlay((header + b"game_task.ovl").ljust(TEXT, b"\0") + bytes(0x10) + bytes(data))


def game_dir(tmp_path: Path, task: Overlay | None, ems: Overlay | None) -> str:
    """Every em species file is `ems`; file GAME_TASK is `task`."""
    folder = tmp_path / "data_files"
    folder.mkdir()
    if task is not None:
        (folder / f"file_{files.GAME_TASK:05d}.bin").write_bytes(task.file)
    for species in files.EM_SPECIES if ems else ():
        (folder / f"file_{files.em_overlay(species):05d}.bin").write_bytes(ems.file)
    return str(tmp_path)


def run(capsys, *argv):
    code = main([*argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def zones(tmp_path):
    return game_dir(tmp_path, game_task((*files.EM_SPECIES, EXTRA_SPECIES)), hitzone_overlay())


def test_hitzones_summary(capsys, zones):
    code, out, _ = run(capsys, "hitzones", "--data", zones)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em   hurtbox sets  own set          recs  grids"
    assert len(lines) == 1 + len(files.EM_SPECIES)
    rows = {line.split()[0]: line.split()[1:] for line in lines[1:]}
    assert rows["em75"] == ["1", f"0x{DATA + HURTBOX_AT:08X}", "5", str(GRIDS)]


def test_hitzones_summary_without_a_row(capsys, tmp_path):
    only_one = game_dir(tmp_path, game_task((75,)), hitzone_overlay())
    lines = run(capsys, "hitzones", "--data", only_one)[1].splitlines()
    rows = {line.split()[0]: line.split()[1:] for line in lines[1:]}
    assert rows["em1"] == ["1", "-", "0"]
    assert rows["em75"] == ["1", f"0x{DATA + HURTBOX_AT:08X}", "5", "2"]


def test_hitzones_one_species(capsys, zones):
    code, out, _ = run(capsys, "hitzones", "75", "--data", zones)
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
    code, out, _ = run(capsys, "hitzones", str(EXTRA_SPECIES), "--data", zones)
    assert code == 0 and out.startswith(f"species {EXTRA_SPECIES} in em75.ovl; walks 0x")


def test_hitzones_unknown_species(capsys, zones):
    code, _, err = run(capsys, "hitzones", "9", "--data", zones)
    assert code == 1 and "no big-monster overlay holds species 9's hit volumes" in err


def test_hitzones_without_grids(capsys, tmp_path):
    task = game_task((75,))
    data = bytearray(task.file)
    states_at = TEXT + 0x10 + 75 * addresses.SPECIES.stride + addresses.SPECIES.HITZONE_STATES
    data[states_at : states_at + 4] = bytes(4)
    game = game_dir(tmp_path, Overlay(bytes(data)), hitzone_overlay())
    assert run(capsys, "hitzones", "75", "--data", game)[1].endswith("no hitzone grids\n")


def test_hitzones_verify_passes(capsys, zones):
    code, out, _ = run(capsys, "hitzones", "--verify", "--data", zones)
    assert code == 0 and out.splitlines()[-1] == "all checks passed"
    assert f"  em75  1 hurtbox set(s)  own 0x{DATA + HURTBOX_AT:08X}   5 recs  ok" in out
    species = len(files.EM_SPECIES) + 1
    assert f"  {species} species, {species * GRIDS} grids, pads zero" in out


def test_hitzones_verify_flags_a_species_without_a_set(capsys, tmp_path):
    game = game_dir(tmp_path, game_task((75,)), hitzone_overlay())
    code, out, _ = run(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "  em1   1 hurtbox set(s)  own NONE (not found by shape)  FAILED" in out
    assert out.splitlines()[-1] == f"{len(files.EM_SPECIES) - 1} problem(s)"


def test_hitzones_verify_flags_a_pad_byte(capsys, tmp_path):
    game = game_dir(tmp_path, game_task(files.EM_SPECIES, broken_grid=True), hitzone_overlay())
    code, out, _ = run(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "pads NOT ZERO" in out and out.splitlines()[-1] == "1 problem(s)"


def test_hitzone_verify_flags_an_out_of_range_row(capsys, tmp_path):
    bad = overlay(
        bytes(HURTBOX_AT) + record(1, row=hitzone.MAX_ROW + 1) * 3 + SENTINEL + bytes(0x80)
    )
    game = game_dir(tmp_path, game_task(files.EM_SPECIES), bad)
    code, out, _ = run(capsys, "hitzones", "--verify", "--data", game)
    assert code == 1 and "FAILED" in out


# --- hitboxes ---

TABLE_AT = 0x80


def hitbox_overlay(store: bool = True, call: bool = True) -> Overlay:
    """One setter call passing the handle at DATA; attack records 1 and 2 use volume sets 0
    and 1, set 1 holding a capsule."""
    table = DATA + TABLE_AT
    code = [
        asm.lui("a3", asm.hi(DATA)),
        asm.jal(addresses.ATTACK_TABLE_SETTER) if call else asm.NOP,
        asm.addiu("a3", "a3", asm.lo(DATA)),
        asm.lui("t0", asm.hi(table)),
        asm.addiu("t0", "t0", asm.lo(table)),
        asm.addu("t0", "t0", "t1"),
        asm.lw("v0", 0, "t0"),
        asm.sw("v0", addresses.ATTACK_NODE.VOLUME_SET, "s0") if store else asm.NOP,
        asm.RET,
        asm.NOP,
    ]
    data = bytearray(0x200)
    struct.pack_into("<I", data, 0, DATA + 0x10)
    attack = addresses.ATTACK_RECORD
    for offset, power, volume in ((0x28, 50, 0), (0x40, 70, 1)):
        data[offset + attack.POWER] = power
        data[offset + attack.VOLUME_SET] = volume
        data[offset + attack.KIND] = 3
    data[0x58] = 1  # a nonzero lead ends the table
    struct.pack_into("<2I", data, TABLE_AT, DATA + 0x100, DATA + 0x180)
    for offset, bone, shape in ((0x100, 3, 0), (0x128, 5, 0), (0x180, 0x7E, 1)):
        data[offset : offset + hitzone.STRIDE] = record(bone, shape=shape, radius=90.0)
    for offset in (0x150, 0x1A8):
        struct.pack_into("<H", data, offset, hitzone.SENTINEL_BONE)
    text = struct.pack(f"<{len(code)}I", *code)
    return overlay(bytes(data), text)


@pytest.fixture
def boxes(tmp_path):
    return game_dir(tmp_path, None, hitbox_overlay())


def test_hitboxes_summary(capsys, boxes):
    code, out, _ = run(capsys, "hitboxes", "--data", boxes)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em   tables  attacks  sets  volumes"
    assert lines[1].split() == ["em1", "1", "3", "2", "3"]
    assert len(lines) == 1 + len(files.EM_SPECIES)


def test_hitboxes_one_species(capsys, boxes):
    code, out, _ = run(capsys, "hitboxes", "75", "--data", boxes)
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
    game = game_dir(tmp_path, None, hitbox_overlay(call=False))
    code, out, _ = run(capsys, "hitboxes", "75", "--data", game)
    assert code == 0 and out == "em75.ovl: no attack table, the overlay never calls the setter\n"


def test_hitboxes_verify_passes(capsys, boxes):
    code, out, _ = run(capsys, "hitboxes", "--verify", "--data", boxes)
    assert code == 0 and out.splitlines()[-1] == "all checks passed"
    assert "  em75  1 table(s)    3 attacks   2 sets  ok" in out


def test_hitboxes_verify_reports_a_missing_setter(capsys, tmp_path):
    game = game_dir(tmp_path, None, hitbox_overlay(call=False))
    code, out, _ = run(capsys, "hitboxes", "--verify", "--data", game)
    assert code == 0 and "  em75  0 table(s)    0 attacks   0 sets  no setter call" in out


# --- inject ---


def test_inject_places_the_file_and_its_original(capsys, tmp_path):
    pac, orig, out_dir = tmp_path / "new.pac", tmp_path / "orig.pac", tmp_path / "inject"
    pac.write_bytes(b"new" * 4)
    orig.write_bytes(b"old" * 8)
    code, out, _ = run(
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
    code, _, err = run(
        capsys, "inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out_dir)
    )
    assert code == 1 and "(100 > 50 bytes): use --relocate" in err and not out_dir.exists()
    code, _, _ = run(
        capsys, "inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out_dir), "--relocate"
    )
    assert code == 0 and (out_dir / inject.relocate_filename(6185)).read_bytes() == bytes(100)
    assert not (out_dir / inject.inject_filename(6185)).exists()


def test_inject_reads_the_original_from_the_game(capsys, tmp_path):
    folder = tmp_path / "game" / "data_files"
    folder.mkdir(parents=True)
    (folder / "file_06185.bin").write_bytes(b"pristine")
    pac = tmp_path / "new.pac"
    pac.write_bytes(b"mine")
    out_dir = tmp_path / "inject"
    argv = ["inject", "6185", str(pac), "--dir", str(out_dir), "--data", str(tmp_path / "game")]
    assert main(argv) == 0
    assert (out_dir / (inject.inject_filename(6185) + inject.ORIG)).read_bytes() == b"pristine"
