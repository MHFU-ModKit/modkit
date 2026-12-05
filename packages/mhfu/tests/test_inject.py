# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import ppsspp_debug
import pytest
from mhfu import inject
from mhfu.cli import main
from ppsspp_debug import Lane


def test_names():
    assert inject.file_id_from_name("any/dir/file_06185.bin") == 6185
    assert inject.inject_filename(6185) == "file_06185.bin"
    assert inject.relocate_filename(6185) == "file_06185_grown.bin"
    assert inject.orig_filename(6185) == "file_06185.bin.orig"
    for bad in ("tigrex.bin", "file_12.bin"):
        with pytest.raises(ValueError):
            inject.file_id_from_name(bad)


def test_write_inject_bytes(tmp_path):
    path = inject.write_inject_bytes(b"new" * 9, 6185, tmp_path, orig=b"old" * 9)
    assert path == str(tmp_path / "file_06185.bin")
    assert (tmp_path / "file_06185.bin").read_bytes() == b"new" * 9
    assert (tmp_path / "file_06185.bin.orig").read_bytes() == b"old" * 9
    assert sorted(child.name for child in tmp_path.iterdir()) == [
        "file_06185.bin",
        "file_06185.bin.orig",
    ]


def test_write_relocate_bytes(tmp_path):
    folder = tmp_path / "made"
    path = inject.write_relocate_bytes(b"grown", 6185, str(folder))
    assert path == str(folder / "file_06185_grown.bin")
    assert [child.name for child in folder.iterdir()] == ["file_06185_grown.bin"]


def test_named(tmp_path):
    path = inject.write_relocate_bytes(b"grown", 6185, tmp_path, orig=b"o", name="zinogre.bin")
    assert path == str(tmp_path / "zinogre.bin")
    assert sorted(child.name for child in tmp_path.iterdir()) == [
        "file_06185.bin.orig",
        "zinogre.bin",
    ]


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(inject.MEMSTICK_ENV, raising=False)
    monkeypatch.delenv(inject.LANE_ENV, raising=False)


def test_default_inject_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "none"), str(tmp_path)))
    folder = inject.default_inject_dir()
    assert (
        folder == str(tmp_path / inject.INJECT_SUBDIR)
        and (tmp_path / inject.INJECT_SUBDIR).is_dir()
    )
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "none"),))
    with pytest.raises(FileNotFoundError):
        inject.default_inject_dir()


def test_default_mods_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "none"), str(tmp_path)))
    assert inject.memstick() == tmp_path
    with pytest.raises(FileNotFoundError):
        inject.default_mods_dir()
    (tmp_path / inject.MODS_SUBDIR).mkdir(parents=True)
    assert inject.default_mods_dir() == tmp_path / inject.MODS_SUBDIR


def test_memstick_override(tmp_path, monkeypatch):
    found, env, given = (tmp_path / name for name in ("found", "env", "given"))
    for folder in (found, env / "PSP", given):
        folder.mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(found),))
    assert inject.memstick() == found == inject.detect()
    monkeypatch.setenv(inject.MEMSTICK_ENV, str(env))
    assert inject.memstick() == env / "PSP"  # the folder holding PSP means PSP
    assert inject.memstick(given) == given
    (given / inject.MODS_SUBDIR).mkdir(parents=True)
    assert inject.default_mods_dir(given) == given / inject.MODS_SUBDIR
    with pytest.raises(FileNotFoundError, match="no memory stick at"):
        inject.memstick(tmp_path / "nowhere")
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", ())
    monkeypatch.delenv(inject.MEMSTICK_ENV)
    assert inject.detect() is None


def test_memstick_lane(tmp_path, monkeypatch):
    stick = tmp_path / "3/.config/ppsspp/PSP"
    stick.mkdir(parents=True)
    monkeypatch.setattr(ppsspp_debug, "Lane", lambda number: Lane(number, root=tmp_path))
    monkeypatch.setenv(inject.MEMSTICK_ENV, str(tmp_path / "elsewhere"))
    monkeypatch.setenv(inject.LANE_ENV, "3")
    assert inject.lane() == Lane(3, root=tmp_path)
    assert inject.memstick() == stick
    (other := tmp_path / "other").mkdir()
    assert inject.memstick(other) == other
    assert inject.lane({}) is None


def test_cli(tmp_path, capsys):
    pac, orig = tmp_path / "edited.pac", tmp_path / "orig.pac"
    pac.write_bytes(b"e" * 8)
    orig.write_bytes(b"o" * 8)
    out = tmp_path / "inject"
    assert main(["inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out)]) == 0
    assert (out / "file_06185.bin").read_bytes() == b"e" * 8
    pac.write_bytes(b"e" * 9)
    assert main(["inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out)]) == 1
    assert "--relocate" in capsys.readouterr().err
    args = ["inject", "6185", str(pac), "--orig", str(orig), "--dir", str(out), "--relocate"]
    assert main(args) == 0
    assert (out / "file_06185_grown.bin").read_bytes() == b"e" * 9


def test_cli_orig_from_the_game(game, tmp_path):
    pac = tmp_path / "file_06185.bin"
    pac.write_bytes(game.read(6185))
    out = tmp_path / "i"
    assert main(["inject", "6185", str(pac), "--dir", str(out), "--data", str(game.root)]) == 0
    assert (out / "file_06185.bin.orig").read_bytes() == game.read(6185)


def test_debugger_port_is_explicit_then_the_lanes_then_none(tmp_path, monkeypatch):
    monkeypatch.setattr(ppsspp_debug, "Lane", lambda number: Lane(number, root=tmp_path))
    listening = []
    monkeypatch.setattr(Lane, "debuggers", lambda self: listening)
    assert inject.debugger_port() is None  # no lane: the machine's own
    monkeypatch.setenv(inject.LANE_ENV, "3")
    assert inject.debugger_port() == Lane(3, root=tmp_path).port  # not listening yet: configured
    listening.append(45999)
    assert inject.debugger_port() == 45999  # the port it listens on, not the machine-wide search
    assert inject.debugger_port(1234) == 1234
    assert inject.debugger_port(env={}) is None
