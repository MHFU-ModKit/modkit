# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The seam between a port and the game its donor is from."""

import argparse
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu import checkout
from mhfu.data_folders import VARIABLES
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.build import EditSet, lift_row
from mhfu_ai_script.check import finding_at
from mhfu_port import build, data, donors, folders, games, layout, lua_modules, manifest
from mhfu_port.brain import charge, fatigue, p3, splice
from mhfu_port.brain.splice import Spliced
from mhfu_port.testing import skeleton
from mhp_formats.anim import Clip, Track

PORTS = {"mhp3rd": "lagombi", "frontier": "frontier/espinas"}
"""The smallest port of each game with a `[brain]`."""


def test_every_game_has_a_port_here():
    assert set(PORTS) == set(donors.GAMES)
    named = {manifest.load(path).source.game for path in checkout.ports().rglob("*.toml")}
    assert named == set(donors.GAMES)
    every = (folders.MHFU, *donors.folders())
    for one in ("key", "env", "option", "name"):
        assert len({getattr(folder, one) for folder in every}) == len(every), one
    assert {folder.key for folder in every} == VARIABLES.keys()


@pytest.fixture(params=sorted(PORTS))
def port(request):
    return manifest.load(checkout.ports() / f"{PORTS[request.param]}.toml")


@pytest.fixture
def files(request, port):
    needed = (folders.MHFU, *donors.game(port.source.game).folders)
    return data.Data.find(
        {folder.env: request.getfixturevalue(folder.env.lower()) for folder in needed}
    )


def test_a_game_answers_all_of_it(port, files, mhfu_data):  # named here: the longer timeout
    donor, said = donors.of_port(port), []
    files.ready(port.source.game)
    derived, findings = donor.derived(port, files)
    prepared = donor.prepared(port, files, said.append)
    assert donor.derives(port) or (prepared.brought is None and prepared.manifest == port)
    assert len(said) >= len(findings)
    assert prepared.manifest.moves.keys() == derived.manifest.moves.keys()

    monster, host = donor.read(port.source, files), build.host(port, files)
    clips, rig, record_of = monster.moveset(port.build)
    assert set(record_of) <= set(range(len(rig.bones)))
    assert all(count and textures for count, textures in monster.meshes())
    made, placed = build.build(prepared.manifest, files), monster.layout(prepared.manifest, host)
    assert (placed.entries, placed.capacity) == (made.layout.entries, made.layout.capacity)
    assert placed.frames == made.layout.frames
    number = min(clips)
    shown = monster.clip(port, host, number)
    assert len(shown.tracks) == len(made.rig.skeleton.bones)

    row = port.port.host_species
    graft = donor.graft(derived.manifest, files, lift_row(files.mhfu, row, row))
    assert isinstance(graft.spliced, Spliced) and graft.spliced.routines
    tables = donor.tables(prepared.manifest, files, made)
    assert (tables.fatigue is None) == (graft.stamina is None)
    texts = lua_modules.texts(prepared, made, files)
    assert (layout.turns_module_name(port) in texts) == bool(made.layout.turns)


def test_what_the_tables_find_is_the_splices_to_say(monkeypatch):
    tiring, powered = (finding_at("error", "TEST", text) for text in ("tiring", "powered"))
    monkeypatch.setattr(fatigue, "table", lambda *_: (None, [tiring]))
    monkeypatch.setattr(charge, "table", lambda *_: (None, [powered]))
    for module, name in ((p3, "lift"), (script_vars, "survey"), (splice, "splice")):
        monkeypatch.setattr(module, name, lambda *_: None)
    files = SimpleNamespace(mhfu=SimpleNamespace(species_overlay=lambda row: None), p3rd=None)
    port = manifest.load(checkout.ports() / "lagombi.toml")
    assert donors.of_port(port).graft(port, files, None).findings == [tiring, powered]


class ThirdMonster(donors.Monster):
    """Two joints and a clip."""

    clips = {0: Clip([Track(), Track()])}

    def moveset(self, build_spec):
        return donors.Moveset(self.clips, skeleton(), {0: 0, 1: 1})

    def meshes(self):
        return [(1, [0])]

    def layout(self, port_manifest, host):
        return layout.Layout({0: 0}, capacity=1, frames={0: 0})

    def fitted(self, port_manifest, host):
        raise NotImplementedError("read")

    def clip(self, port_manifest, host, number):
        return self.clips[number]


class ThirdDonor(donors.Donor):
    def read(self, source, games):
        assert games.folder(THIRD).name == "third"
        return ThirdMonster()

    def derives(self, port_manifest):
        return False

    def derived(self, port_manifest, games):
        return port_manifest, []

    def prepared(self, port_manifest, games, report=None):
        return donors.Prepared(port_manifest)

    def graft(self, port_manifest, games, host):
        return donors.Grafted(Spliced(EditSet(), [], {}))

    def tables(self, port_manifest, games, built, report=None):
        return donors.Tables()


THIRD = folders.Folder("third", "third game", "--third-data", "", "", Path)


@pytest.fixture
def third(monkeypatch):
    """A game more, as its package would be."""

    def check(port_manifest):
        manifest.behaviour.need(port_manifest.brain is None, "brain", "has none")

    game = donors.Game("Third", (THIRD,), lambda source: f"file {source.model}", check)
    package = f"{games.__name__}.third"
    monkeypatch.setitem(sys.modules, package, SimpleNamespace(GAME=game))
    monkeypatch.setitem(sys.modules, f"{package}.donor", SimpleNamespace(DONOR=ThirdDonor()))
    monkeypatch.setattr(donors, "GAMES", (*donors.GAMES, "third"))
    monkeypatch.setitem(VARIABLES, "third", "THIRD_DATA")
    return game


HEAD = '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 7\ngame = "third"\n'


def test_a_game_more_is_a_package_more(third, tmp_path, monkeypatch, capsys):
    port = manifest.loads(HEAD)
    with pytest.raises(manifest.ManifestError, match="brain: has none"):
        manifest.loads(HEAD + '[brain]\ndonor = 1\nsplice = "base_0"\n')
    (tmp_path / "data_files").mkdir()
    parser = argparse.ArgumentParser()
    data.add_arguments(parser)
    args = parser.parse_args(["--data", str(tmp_path), "--third-data", str(tmp_path / "third")])
    games = data.from_arguments(args)
    games.ready("third")
    text = layout.lua(port, donors.of_port(port).read(port.source, games).layout(port, None))
    assert "-- file 7 by executor entry" in text
    named = manifest.loads(HEAD + "[clips.idle]\nsource = 0\n")
    assert "idle = 0,  -- Third 0" in layout.lua(named, ThirdMonster().layout(named, None))
    monkeypatch.setattr(build, "host", lambda port, games: None)
    with pytest.raises(NotImplementedError, match="read"):
        build.build(port, games)


def test_no_such_game():
    with pytest.raises(manifest.ManifestError, match="'third' is not one of mhp3rd, frontier"):
        manifest.loads(HEAD)
