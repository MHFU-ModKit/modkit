# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import os
from pathlib import Path

import pytest
from mhfu_live import stick
from mhfu_live.session import DOCKER_STICK, Launcher

TREE = {
    "mhfu_framework.prx": b"prx",
    "plugin.ini": b"[games]\n",
    "mods/a.lua": b"a",
    "mods/lib/b.lua": b"b",
    "inject/file_1.bin": b"pac",
}


def test_install_writes_the_tree_and_reports_what_it_holds(tmp_path):
    held = stick.install(tmp_path, TREE)
    assert held == stick.manifest(TREE) == stick.installed(tmp_path)
    assert (stick.framework_dir(tmp_path) / "mods/lib/b.lua").read_bytes() == b"b"


def test_unchanged_files_keep_their_mtime_and_changed_ones_get_a_content_one(tmp_path):
    stick.install(tmp_path, TREE)
    target = stick.framework_dir(tmp_path) / "mods/a.lua"
    first = target.stat().st_mtime_ns
    stick.install(tmp_path, TREE)
    assert target.stat().st_mtime_ns == first
    stick.install(tmp_path, TREE | {"mods/a.lua": b"changed"})
    digest = stick.manifest({"x": b"changed"})["x"]
    assert int(target.stat().st_mtime) == stick.mtime_of(digest)
    assert stick.mtime_of(digest) != stick.mtime_of(stick.manifest({"x": b"a"})["x"])


def test_same_content_gets_the_same_mtime_on_two_sticks(tmp_path):
    stick.install(tmp_path / "one", TREE)
    stick.install(tmp_path / "two", TREE)
    times = {
        int((stick.framework_dir(root) / "mods/a.lua").stat().st_mtime)
        for root in (tmp_path / "one", tmp_path / "two")
    }
    assert len(times) == 1


def test_exclusive_moves_other_managed_files_off_and_leaves_the_rest(tmp_path):
    stick.install(tmp_path, TREE)
    top = stick.framework_dir(tmp_path)
    (top / "framework.log").write_text("log")
    held = stick.install(tmp_path, {"mhfu_framework.prx": b"prx"})
    assert held == stick.installed(tmp_path)
    assert not (top / "mods/a.lua").exists() and (top / "framework.log").exists()
    [moved] = [path for path in (top / stick.OFF_DIR).rglob("a.lua")]
    assert moved.read_bytes() == b"a" and moved.relative_to(top / stick.OFF_DIR).parts[1:] == (
        "mods",
        "a.lua",
    )


def test_not_exclusive_keeps_other_files(tmp_path):
    stick.install(tmp_path, TREE)
    stick.install(tmp_path, {"mods/c.lua": b"c"}, exclusive=False)
    assert set(stick.installed(tmp_path)) == {*TREE, "mods/c.lua"}


def test_a_path_outside_the_managed_set_is_refused(tmp_path):
    with pytest.raises(ValueError, match="framework.log"):
        stick.install(tmp_path, {"framework.log": b""})


def test_read_tree_takes_the_managed_files_only(tmp_path):
    (tmp_path / "mods").mkdir()
    (tmp_path / "mods/a.lua").write_bytes(b"a")
    (tmp_path / "framework.log").write_bytes(b"x")
    (tmp_path / "mods.off/s").mkdir(parents=True)
    (tmp_path / "mods.off/s/old.lua").write_bytes(b"x")
    assert stick.read_tree(tmp_path) == {"mods/a.lua": b"a"}


def test_retire_skips_absent_paths(tmp_path):
    stick.install(tmp_path, TREE)
    moved = stick.retire(tmp_path, ["mods/a.lua", "mods/none.lua"], stamp="s")
    assert [path.name for path in moved] == ["a.lua"]


def test_launcher_maps_a_stick_path_into_the_container(monkeypatch, tmp_path):
    monkeypatch.setenv("MHFU_MEMSTICK", str(tmp_path))
    launcher = Launcher(docker=True)
    assert launcher.stick() == tmp_path
    assert launcher.seen(tmp_path / "PPSSPP_STATE/x.ppst") == Path(
        DOCKER_STICK, "PPSSPP_STATE/x.ppst"
    )
    assert launcher.seen("/elsewhere/x") == Path("/elsewhere/x")
    assert Launcher().seen(tmp_path / "x") == tmp_path / "x"


def test_launcher_stick_of_a_lane():
    assert Launcher(lane=2).stick().parts[-5:] == ("lanes", "2", ".config", "ppsspp", "PSP")
    assert os.fspath(Launcher(lane=2).seen("/a/b")) == "/a/b"
