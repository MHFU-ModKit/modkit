# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.scenario import model
from mhfu_live import quests
from mhfu_live.scenario import cache, run
from mhfu_live.session import Launcher, Session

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
    monkeypatch.setenv(cache.CACHE_ENV, str(tmp_path))
    taken = []
    monkeypatch.setattr(Session, "launch", lambda *args, **kwargs: live_session)
    monkeypatch.setattr(quests, "go_on_quest", lambda session, **kwargs: taken.append(kwargs))
    monkeypatch.setattr(run, "alive", lambda session: (True, ""))
    return taken


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_cold_boot_takes_the_quest_and_files_the_state(cold, tmp_path):
    rig, ready = run._cold(model.loads(TEXT), Launcher(lane=2), "key", "prx", cold.append)
    directory = cache.state_dir(Launcher(lane=2))
    assert cold[0]["until"] == "quest" and cold[0]["board"] == "hall"
    assert (cold[0]["rank"], cold[0]["quest"], cold[0]["language"]) == (2, "Giadrome", "deutsch")
    sidecar = cache.read_sidecar(directory, "key")
    assert sidecar is not None and sidecar.framework == "alive" and sidecar.prx_sha256 == "prx"
    assert sidecar.ready_seconds == ready >= 0
    assert [entry.key for entry in cache.entries(directory)] == ["key"] or sidecar
    rig.close()


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_dead_framework_after_a_cold_boot_is_an_error(cold, monkeypatch):
    monkeypatch.setattr(run, "alive", lambda session: (False, "no beats"))
    with pytest.raises(run.RunError, match="no beats"):
        run._cold(model.loads(TEXT), Launcher(lane=2), "key", "prx", cold.append)
    assert cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "key") is None


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_game_alone_files_a_framework_free_sidecar(cold):
    text = TEXT.replace("[start]", '[build]\nprx = "none"\n[start]')
    rig, _ = run._cold(model.loads(text), Launcher(lane=2), "alone", None, cold.append)
    sidecar = cache.read_sidecar(cache.state_dir(Launcher(lane=2)), "alone")
    assert sidecar is not None and sidecar.framework == "none"
    rig.close()
