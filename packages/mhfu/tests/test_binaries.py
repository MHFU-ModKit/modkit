# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import files, mips
from mhfu.data_folders import VARIABLES
from mhfu.overlay import TEXT, Overlay
from mhfu.testing import bare_overlay, em_files, overlay_image, write_game


def test_overlay_maps_at_its_load_address():
    text = bytes(64) + struct.pack("<I", 0x03E00008)
    ovl = overlay_image("em75.ovl", text, load=0x100000, bss=16, overlay_id=7)
    assert ovl.name == "em75.ovl" and ovl.species == 75
    assert ovl.text == range(0x100000 + TEXT, 0x100000 + TEXT + len(text))
    assert ovl.u32(ovl.text.stop - 4) == 0x03E00008
    (ins,) = mips.instructions(ovl, ovl.text.stop - 4, ovl.text.stop)
    assert ins.isReturn() and ins.vram == ovl.text.stop - 4


def test_not_an_overlay():
    with pytest.raises(ValueError):
        Overlay(b"\0" * 0x100)


def test_file_ids():
    assert files.em_overlay(75) == 6108
    assert files.monster_pac(75) == 6185
    assert files.engine_id(files.GAME_TASK) == 71


def test_pac_species():
    assert files.pac_species(files.monster_pac(75)) == 75
    ids = range(1, files.SPECIES_ROWS)
    assert all(files.pac_species(files.monster_pac(species)) == species for species in ids)
    last = files.monster_pac(files.SPECIES_ROWS - 1)
    assert [
        files.pac_species(file_number) for file_number in (files.MONSTER_PAC, last + 1, 0, 5808)
    ] == [None] * 4


def test_extracted_game(game):
    task = game.overlay(files.GAME_TASK)
    assert task.name == "game_task.ovl"
    for species in files.EM_SPECIES:  # the ctor list follows text and data directly
        overlay = game.species_overlay(species)
        assert overlay.ctors.start == overlay.initialised.stop
        assert overlay.read(overlay.text.start, 64) == bytes(64)
        assert overlay.species == species
    eboot = game.eboot()
    assert eboot.entry in eboot.text
    first = next(mips.instructions(eboot, eboot.text.start, eboot.text.start + 4))
    assert first.isValid()


def test_find_root(tmp_path):
    (tmp_path / "data_files").mkdir()
    assert files.Extracted.find(tmp_path).root == tmp_path
    assert files.Extracted.find(tmp_path / "data_files").root == tmp_path
    assert files.Extracted.find(str(tmp_path)).root == tmp_path
    with pytest.raises(FileNotFoundError, match="has no data_files"):
        files.Extracted.find(tmp_path.parent)


def test_find_reads_the_named_variable(tmp_path, monkeypatch):
    (tmp_path / "data_files").mkdir()
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monkeypatch.setenv("OTHER_DATA", str(tmp_path))
    assert files.Extracted.find(env="OTHER_DATA").root == tmp_path
    with pytest.raises(FileNotFoundError, match="set MHFU_DATA"):
        files.Extracted.find()
    monkeypatch.setenv(VARIABLES["mhfu"], str(tmp_path))
    assert files.Extracted.find().root == tmp_path
    monkeypatch.setenv("MHFU_DATA", "")
    with pytest.raises(FileNotFoundError, match="no extracted game"):
        files.Extracted.find()


def test_code_names_every_module(tmp_path, monkeypatch):
    monkeypatch.setattr(files.Extracted, "eboot", lambda self: "the eboot")
    built = {
        files.GAME_TASK: bare_overlay("game_task.ovl"),
        files.GAME_SUB: bare_overlay("game_sub.ovl"),
    }
    for species in files.EM_SPECIES:
        built |= em_files(bare_overlay(f"em{species:02d}.ovl"), [species])
    root = write_game(tmp_path, built)
    boot = tmp_path / "PSP_GAME" / "SYSDIR" / "BOOT.BIN"
    boot.parent.mkdir(parents=True)
    boot.write_bytes(b"\x7fELF")
    game = files.Extracted.find(root)
    modules = game.code()
    assert list(modules) == [
        "eboot",
        "game_task",
        "game_sub",
        *map(files.em_label, files.EM_SPECIES),
    ]
    assert modules["eboot"] == "the eboot"
    assert modules["game_task"].file == built[files.GAME_TASK].file
    assert modules["game_sub"].file == built[files.GAME_SUB].file
    assert all(
        modules[files.em_label(species)].file == built[files.em_overlay(species)].file
        for species in files.EM_SPECIES
    )
    boot.write_bytes(b"\x7felf")
    with pytest.raises(FileNotFoundError, match="is not an ELF.*pspdecrypt"):
        game.code()
    boot.write_bytes(b"\x7fELF")


def test_code_release(tmp_path, monkeypatch):
    monkeypatch.setattr(files.Extracted, "eboot", lambda self: "the eboot")
    release = files.Release(game_task=1, game_sub=2, em_first=100)
    built = {1: bare_overlay("game_task.ovl"), 2: bare_overlay("game_sub.ovl")}
    built |= {
        release.species_file(species): bare_overlay(f"em{species:02d}.ovl")
        for species in files.EM_SPECIES
    }
    root = write_game(tmp_path, built)
    (tmp_path / "PSP_GAME" / "SYSDIR").mkdir(parents=True)
    (tmp_path / "PSP_GAME" / "SYSDIR" / "BOOT.BIN").write_bytes(b"\x7fELF")
    modules = files.Extracted.find(root).code(release)
    assert modules["game_task"].name == "game_task.ovl" and modules["em75"].name == "em75.ovl"
    assert modules["game_sub"].name == "game_sub.ovl" and modules["em01"].name == "em01.ovl"
