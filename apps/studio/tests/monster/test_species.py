# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import json
from pathlib import Path

import pytest
from mhfu import files
from mhfu.em import intel
from mhfu.files import Extracted
from mhfu.testing import write_game
from mhfu_studio.monster import species


def test_root(tmp_path):
    (tmp_path / "em75.json").write_text(json.dumps({"host_species": 75, "pairs": []}))
    (tmp_path / "emx.json").write_text("{}")
    assert species.available(tmp_path) == [75]
    assert species.find(75, tmp_path).host_species == 75 and species.find(7, tmp_path) is None
    assert [host.species for host in species.survey(tmp_path)] == [75]


def test_of_model_file(tmp_path):
    assert species.of_model_file(tmp_path / f"file_{files.monster_pac(75):05d}.bin") == 75
    assert species.of_model_file(Path("file_06111.pac")) == 1
    for name in (
        "file_06110.bin",
        "file_06200.bin",
        "t.bin",
        "file_x.bin",
        "tigrex_file_06185.bin",
    ):
        assert species.of_model_file(Path(name)) is None


def test_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    game = tmp_path / "game"
    write_game(game, {files.em_overlay(75): b"one"})
    ovl = Extracted(game).path(files.em_overlay(75))
    builds = []

    def build(game_data, species):
        builds.append(species)
        sha1 = hashlib.sha1(ovl.read_bytes()).hexdigest()
        overlay = {"sha1": sha1}
        return {"schema": intel.SCHEMA, "host_species": species, "overlay": overlay, "pairs": []}

    monkeypatch.setattr(intel, "build", build)
    assert species.find(75, data=game).host_species == 75 and builds == [75]
    assert (species.cache_dir() / "em75.json").is_file()
    assert species.find(75, data=game) is not None and builds == [75]
    ovl.write_bytes(b"two")
    species.find(75, data=game)
    assert builds == [75, 75]
    path = species.cache_dir() / "em75.json"
    old = json.loads(path.read_text())
    path.write_text(json.dumps(old | {"schema": "mhfu.species_intel/1"}))
    assert species.find(75, data=game) is not None and builds == [75, 75, 75]
    assert species.find(76, data=game) is None
    monkeypatch.delenv("MHFU_DATA", raising=False)
    assert species.find(75) is None


def test_load_says_why(tmp_path, monkeypatch):
    with pytest.raises(LookupError, match="has no em07.json: write it with `mhfu intel`"):
        species.load(7, tmp_path)
    with pytest.raises(LookupError, match="em99 has no overlay"):
        species.load(99)
    monkeypatch.delenv("MHFU_DATA", raising=False)
    with pytest.raises(LookupError, match="there is none .no MHFU extraction found"):
        species.load(75)
