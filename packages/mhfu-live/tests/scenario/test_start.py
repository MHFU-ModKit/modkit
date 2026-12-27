# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace

import pytest
from mhfu.scenario import model
from mhfu_live.scenario import cache, run
from mhfu_live.session import Launcher
from ppsspp_debug import CACHE_ENV

TEXT = """
schema = 1
name = "started"
[start]
rank = 1
quest = "Giadrome"
[[expect]]
name = "always"
always = "t >= 0"
"""
KEY, PRX = "k" * 64, "p" * 64


class FakeRig:
    opened: list = []

    def __init__(self, label):
        self.label = label
        self.closed = False
        self.session = SimpleNamespace()

    @classmethod
    def open(cls, launcher, *, state):
        cls.opened.append(state)
        return cls("state")

    def close(self):
        self.closed = True


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path))
    FakeRig.opened = []
    colds = []
    monkeypatch.setattr(run, "Rig", FakeRig)
    monkeypatch.setattr(run, "_cold", lambda *args: colds.append(args) or (FakeRig("cold"), 61.0))
    monkeypatch.setattr(run, "alive", lambda session: (True, ""))
    directory = cache.state_dir(Launcher(lane=2))
    directory.mkdir(parents=True)
    return SimpleNamespace(colds=colds, directory=directory)


def begin(world, text=TEXT, **kwargs):
    kwargs = {"cold": False, "root": world.directory, "prx": PRX} | kwargs
    return run.start(model.loads(text), Launcher(lane=2), KEY, kwargs.pop("prx"), **kwargs)


def cached(world, framework="alive", prx=PRX, reason=""):
    cache.state_path(world.directory, KEY).write_bytes(b"state")
    cache.write_sidecar(world.directory, cache.Sidecar(KEY, "started", prx, framework, reason))


def test_no_cached_state_boots_cold(world):
    started = begin(world)
    assert (started.mode, started.fallback, started.ready_seconds) == (
        "cold",
        "no cached state",
        61.0,
    )
    assert len(world.colds) == 1


def test_a_live_cached_state_is_loaded(world):
    cached(world)
    started = begin(world)
    assert (started.mode, started.fallback) == ("state", None)
    assert [state.name for state in FakeRig.opened] == [f"{KEY}.ppst"]
    assert world.colds == []


def test_cold_forces_a_boot_over_a_cached_state(world):
    cached(world)
    assert begin(world, cold=True).fallback == "forced cold boot"


@pytest.mark.parametrize(
    ("sidecar", "why"),
    [
        ({"prx": "z" * 64}, "another PRX"),
        ({"framework": "dead", "reason": "no beats"}, "does not survive a load: no beats"),
    ],
)
def test_a_state_that_disagrees_is_refused(world, sidecar, why):
    cached(world, **sidecar)
    started = begin(world)
    assert started.mode == "cold" and why in (started.fallback or "")
    assert FakeRig.opened == []


def test_a_state_without_a_sidecar_is_refused(world):
    cache.state_path(world.directory, KEY).write_bytes(b"state")
    assert "no sidecar" in (begin(world).fallback or "")


def test_a_framework_dead_after_the_load_is_recorded_and_falls_back(world, monkeypatch):
    cached(world)
    monkeypatch.setattr(run, "alive", lambda session: (False, "beats stand still: lua_host"))
    started = begin(world)
    assert started.mode == "cold" and "lua_host" in (started.fallback or "")
    sidecar = cache.read_sidecar(world.directory, KEY)
    assert sidecar is not None and sidecar.framework == "dead"
    assert begin(world).fallback.startswith("framework does not survive")


def test_no_framework_is_not_checked(world, monkeypatch):
    cached(world, framework="none", prx=None)
    monkeypatch.setattr(run, "alive", lambda session: pytest.fail("no framework to check"))
    started = begin(world, TEXT.replace("[start]", '[build]\nprx = "none"\n[start]'), prx=None)
    assert started.mode == "state"


def test_a_named_state_is_loaded_as_it_is(world, tmp_path):
    named = tmp_path / "named.ppst"
    named.write_bytes(b"")
    text = TEXT.replace("[start]", '[build]\nprx = "none"\n[start]\nstate = "named.ppst"')
    text = text.replace('rank = 1\nquest = "Giadrome"\n', "")
    started = begin(world, text, root=tmp_path)
    assert started.mode == "state" and FakeRig.opened == [named]
