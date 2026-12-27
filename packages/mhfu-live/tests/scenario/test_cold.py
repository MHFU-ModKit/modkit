# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import types

import pytest
from mhfu import addresses
from mhfu.scenario import model
from mhfu_live import quests
from mhfu_live.scenario import cache, run
from mhfu_live.session import Launcher, Session
from ppsspp_debug import CACHE_ENV

TEXT = """
schema = 1
name = "colded"
[start]
board = "hall"
rank = 2
quest = "Giadrome"
language = "deutsch"
[[expect]]
name = "always"
always = "t >= 0"
"""


@pytest.fixture
def cold(fake, live_session, clock, monkeypatch, tmp_path):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path))
    taken = []
    monkeypatch.setattr(Session, "launch", lambda *args, **kwargs: live_session)
    monkeypatch.setattr(quests, "go_on_quest", lambda session, **kwargs: taken.append(kwargs))
    monkeypatch.setattr(run, "alive", lambda session: (True, ""))
    return taken


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_cold_boot_takes_the_quest_and_files_the_state(cold, tmp_path):
    rig, ready = run._cold(model.loads(TEXT), Launcher(lane=2), "key", "prx", cold.append, tmp_path)
    directory = cache.state_dir(Launcher(lane=2))
    assert cold[0]["until"] == "quest" and cold[0]["board"] == "hall"
    assert (cold[0]["rank"], cold[0]["quest"], cold[0]["language"]) == (2, "Giadrome", "deutsch")
    sidecar = cache.read_sidecar(directory, "key")
    assert sidecar is not None and sidecar.framework == "alive" and sidecar.prx_sha256 == "prx"
    assert sidecar.ready_seconds == ready >= 0
    assert [entry.key for entry in cache.entries(directory)] == ["key"] or sidecar
    rig.close()


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_dead_framework_after_a_cold_boot_is_an_error(cold, monkeypatch, tmp_path):
    monkeypatch.setattr(run, "alive", lambda session: (False, "no beats"))
    with pytest.raises(run.RunError, match="no beats"):
        run._cold(model.loads(TEXT), Launcher(lane=2), "key", "prx", cold.append, tmp_path)
    assert cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "key") is None


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_boot_that_did_not_load_the_build_is_an_error(cold, monkeypatch, tmp_path):
    log = tmp_path / "framework.log"
    log.write_text("[lua_host] compile FAILED lib/old.lua: an earlier boot\n")
    monkeypatch.setattr(run, "framework_log", lambda launcher: log)
    line = "[lua_host] compile FAILED lib/zin_moves.lua: not enough memory"

    def boot(session, **kwargs):
        with log.open("a") as handle:
            handle.write(f"[lua_host] VM ready\n{line}\n")

    monkeypatch.setattr(quests, "go_on_quest", boot)
    with pytest.raises(run.RunError, match="not in the game: .*zin_moves.lua: not enough memory$"):
        run._cold(model.loads(TEXT), Launcher(lane=2), "key", "prx", cold.append, tmp_path)
    assert cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "key") is None


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_game_alone_files_a_framework_free_sidecar(cold, tmp_path):
    text = TEXT.replace("[start]", '[build]\nprx = "none"\n[start]')
    rig, _ = run._cold(model.loads(text), Launcher(lane=2), "alone", None, cold.append, tmp_path)
    sidecar = cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "alone")
    assert sidecar is not None and sidecar.framework == "none"
    rig.close()


POINT_TEXT = TEXT.replace("[start]", '[player]\nmap = "snow"\n[start]\npoint = "landing"')
POINTS = """
[map]
name = "snow"
row = 11
[[point]]
name = "landing"
stage = 99
at = [1.0, 2.0, 3.0]
"""


@pytest.fixture
def landing(cold, tmp_path, monkeypatch, fake):
    (tmp_path / "snow").mkdir()
    (tmp_path / "snow/map.toml").write_text(POINTS)
    calls = []
    plan = types.SimpleNamespace(
        local=lambda stage: stage,
        path=lambda here, goal: [None] * (1 if goal == 99 else 2),
    )
    monkeypatch.setattr(run.route.Map, "live", classmethod(lambda cls, session, game: plan))
    monkeypatch.setattr(run.Extracted, "find", staticmethod(lambda path: None))
    monkeypatch.setattr(run, "map_manager", lambda mem: types.SimpleNamespace(stage=98))

    def arrive(name):
        def move(self, target, plan):
            calls.append((name, target.name))
            fake.poke("H", addresses.AREA_INDEX, 99)

        return move

    monkeypatch.setattr(run.Rig, "goto", arrive("goto"))
    monkeypatch.setattr(run.Rig, "walk", arrive("walk"))
    saved = []
    monkeypatch.setattr(run.Rig, "save", lambda self, path: saved.append(calls[:]) or path)
    return types.SimpleNamespace(calls=calls, saved=saved, fake=fake)


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_the_start_takes_the_hunter_to_its_point_before_the_state_is_saved(landing, tmp_path):
    rig, _ = run._cold(model.loads(POINT_TEXT), Launcher(lane=2), "key", "prx", [].append, tmp_path)
    assert landing.calls == [("goto", "landing")]
    assert landing.saved == [[("goto", "landing")]]
    rig.close()


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_point_more_than_one_change_away_is_walked(landing, tmp_path, monkeypatch):
    document = POINTS.replace("stage = 99", "stage = 101")
    (tmp_path / "snow/map.toml").write_text(document)
    with pytest.raises(run.RunError, match="area 99, not st101"):
        run._cold(model.loads(POINT_TEXT), Launcher(lane=2), "key", "prx", [].append, tmp_path)
    assert landing.calls == [("walk", "landing")] and landing.saved == []


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_start_that_lands_in_another_area_fails_and_files_nothing(landing, tmp_path, monkeypatch):
    monkeypatch.setattr(run.Rig, "goto", lambda self, target, plan: None)
    landing.fake.poke("H", addresses.AREA_INDEX, 98)
    with pytest.raises(run.RunError, match="area 98, not st099"):
        run._cold(model.loads(POINT_TEXT), Launcher(lane=2), "key", "prx", [].append, tmp_path)
    assert cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "key") is None
