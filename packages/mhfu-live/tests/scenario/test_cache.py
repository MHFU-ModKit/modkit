# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import os
import time

import pytest
from mhfu.points import Point
from mhfu.scenario.model import Start
from mhfu_live.scenario import cache
from mhfu_live.session import DOCKER_STICK, Launcher
from ppsspp_debug import CACHE_ENV

MANIFEST = {"mods/a.lua": "aa", "mhfu_framework.prx": "bb"}
EMULATOR = ("commit", "stamp")


def make_key(**changes):
    parts = {
        "manifest": MANIFEST,
        "start": Start(rank=1, quest="Giadrome"),
        "save_sha256": "save",
        "emulator": EMULATOR,
        "launcher_kind": "local",
    } | changes
    return cache.key(**parts)


def test_key_is_stable_and_ignores_manifest_order():
    assert make_key() == make_key(manifest=dict(reversed(MANIFEST.items())))


def test_key_covers_the_points_stage_and_coordinates():
    here = Point("a", 99, (1.0, 2.0, 3.0))
    assert make_key(point=here) == make_key(point=Point("renamed", 99, (1.0, 2.0, 3.0)))
    assert make_key(point=here) != make_key(point=Point("a", 98, (1.0, 2.0, 3.0)))
    assert make_key(point=here) != make_key(point=Point("a", 99, (1.0, 2.5, 3.0)))


@pytest.mark.parametrize(
    "change",
    [
        {"manifest": MANIFEST | {"mods/a.lua": "cc"}},
        {"manifest": MANIFEST | {"mods/b.lua": "dd"}},
        {"start": Start(rank=2, quest="Giadrome")},
        {"start": Start(rank=1, quest="Giadrome", language="deutsch")},
        {"save_sha256": "other save"},
        {"emulator": ("commit", "other patches")},
        {"launcher_kind": "docker"},
        {"point": Point("a", 99, (1.0, 2.0, 3.0))},
    ],
)
def test_key_covers_every_input(change):
    assert make_key(**change) != make_key()


def test_save_digest_follows_the_save(tmp_path):
    assert cache.save_digest(tmp_path) == cache.save_digest(tmp_path / "nothing")
    (tmp_path / "SAVEDATA/GAME").mkdir(parents=True)
    (tmp_path / "SAVEDATA/GAME/DATA.BIN").write_bytes(b"one")
    first = cache.save_digest(tmp_path)
    (tmp_path / "SAVEDATA/GAME/DATA.BIN").write_bytes(b"two")
    assert cache.save_digest(tmp_path) != first


def test_emulator_identity_reads_the_build_the_script_made(tmp_path):
    build = tmp_path / "ppsspp"
    binary = build / "src/build/PPSSPPSDL.app/Contents/MacOS/PPSSPPSDL"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"")
    (build / "src/.git").mkdir()
    (build / "src/.git/HEAD").write_text("abc123\n")
    (build / "patches.stamp").write_text("stamp\n")
    assert cache.emulator_identity(Launcher(ppsspp=str(binary))) == ("abc123", "stamp")
    other = tmp_path / "elsewhere"
    other.write_bytes(b"")
    assert cache.emulator_identity(Launcher(ppsspp=str(other))) == ("", "")
    assert cache.emulator_identity(Launcher(docker=True)) == ("", "")


def test_state_dir_per_launcher(monkeypatch, tmp_path):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path))
    assert cache.state_dir(Launcher(lane=2)) == tmp_path / "scenarios/states"
    monkeypatch.setenv("MHFU_MEMSTICK", str(tmp_path))
    docker = Launcher(docker=True)
    assert cache.state_dir(docker) == tmp_path / "PPSSPP_STATE/modkit"
    seen = docker.seen(cache.state_path(cache.state_dir(docker), "k"))
    assert str(seen) == f"{DOCKER_STICK}/PPSSPP_STATE/modkit/k.ppst"


def test_sidecar_round_trip_and_bad_files(tmp_path):
    sidecar = cache.Sidecar("k", "name", "sha", "dead", "no beats", 61.5)
    cache.write_sidecar(tmp_path, sidecar)
    assert cache.read_sidecar(tmp_path, "k") == sidecar
    assert cache.read_sidecar(tmp_path, "absent") is None
    cache.sidecar_path(tmp_path, "bad").write_text("not json")
    assert cache.read_sidecar(tmp_path, "bad") is None
    cache.sidecar_path(tmp_path, "worse").write_text('{"key": 3}')
    assert cache.read_sidecar(tmp_path, "worse") is None


def fill(directory, name, size, age):
    cache.state_path(directory, name).write_bytes(bytes(size))
    cache.write_sidecar(directory, cache.Sidecar(name, "n", None, "none"))
    moment = time.time() - age
    os.utime(cache.state_path(directory, name), (moment, moment))


def test_prune_deletes_the_least_recently_used_first(tmp_path):
    fill(tmp_path, "old", 1000, 300)
    fill(tmp_path, "mid", 1000, 200)
    fill(tmp_path, "new", 1000, 100)
    assert [entry.key for entry in cache.entries(tmp_path)] == ["old", "mid", "new"]
    cache.touch(tmp_path, "old")
    gone = cache.prune(tmp_path, cap=2500)
    assert [entry.key for entry in gone] == ["mid"]
    assert not cache.sidecar_path(tmp_path, "mid").exists()
    assert cache.prune(tmp_path, cap=10**9) == []
    assert cache.entries(tmp_path / "none") == []
