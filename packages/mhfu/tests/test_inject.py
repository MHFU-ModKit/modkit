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
    assert inject.lua_call(6185, "a.bin") == (
        'mhfu.inject_register(6186, "ms0:/PSP/PLUGINS/mhfu_framework/inject/a.bin")'
    )
    for bad in ("tigrex.bin", "file_12.bin"):
        with pytest.raises(ValueError):
            inject.file_id_from_name(bad)


def test_write_inject_bytes(tmp_path):
    folder = tmp_path / "made"
    path = inject.write_inject_bytes(b"new" * 9, 6185, str(folder))
    assert path == str(folder / "file_06185.bin")
    assert (folder / "file_06185.bin").read_bytes() == b"new" * 9
    assert [child.name for child in folder.iterdir()] == ["file_06185.bin"]


def test_files_go_together_or_not_at_all(tmp_path):
    first, second = tmp_path / "a.lua", tmp_path / "b.lua"
    first.write_bytes(b"old")
    with inject.staged({first: b"new", second: b"new"}):
        assert first.read_bytes() == b"old" and not second.exists()
    assert first.read_bytes() == second.read_bytes() == b"new"
    with pytest.raises(KeyError), inject.staged({first: b"newer"}):
        raise KeyError
    with pytest.raises(FileNotFoundError), inject.staged({first: b"newer", tmp_path / "no/c": b""}):
        pytest.fail("the block ran")
    assert first.read_bytes() == b"new" and sorted(tmp_path.iterdir()) == [first, second]


def test_named(tmp_path):
    path = inject.write_inject_bytes(b"grown", 6185, tmp_path, name="zinogre.bin")
    assert path == str(tmp_path / "zinogre.bin")
    assert [child.name for child in tmp_path.iterdir()] == ["zinogre.bin"]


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
    pac = tmp_path / "edited.pac"
    pac.write_bytes(b"e" * 8)
    out = tmp_path / "inject"
    assert main(["inject", "6185", str(pac), "--dir", str(out)]) == 0
    assert (out / "file_06185.bin").read_bytes() == b"e" * 8
    assert "mhfu.inject_register(6186, " in capsys.readouterr().out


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


def mod(mods, name="zin", host=75, replaces=(77,)):
    return inject.write_port_mod(mods, name, f"{name}.bin", host, replaces)


def test_the_port_mod_keeps_its_choice(tmp_path):
    path = mod(tmp_path, replaces=(77, 75))
    assert path == tmp_path / "zin.lua"
    text = path.read_text()
    assert text == inject.port_mod("zin", "zin.bin", 75, [77, 75])
    assert "replaces em 77, 75" in text and "replace = { 77, 75 }" in text
    assert inject.read_port_mod(path) == (75, [77, 75])
    assert inject.read_port_mod(mod(tmp_path, replaces=())) == (75, [])
    assert inject.read_port_mod(tmp_path / "none.lua") is None
    assert "moves = {}" in inject.port_mod("zin", "zin.bin", 75, [], brain=False)


def test_a_hand_written_mod_is_left_alone(tmp_path):
    path = tmp_path / "zin.lua"
    path.write_text("port.define{ species = 75, replace = { 77 } }\n")
    with pytest.raises(ValueError, match="not a generated mod"):
        inject.read_port_mod(path)
    assert inject.refresh_port_mod(tmp_path, "zin", "zin.bin", 75) is None
    assert path.read_text().startswith("port.define")


@pytest.mark.parametrize(
    ("asked", "after"),
    [(None, [77]), ([75, 1, 75], [75, 1]), ([None], [])],
    ids=["kept", "changed", "cleared"],
)
def test_the_choice_after_an_install(asked, after):
    assert inject.chosen_replaces(asked, [77]) == after


def test_none_goes_alone():
    with pytest.raises(ValueError, match="alone"):
        inject.chosen_replaces([None, 77], [])


def test_refresh_only_rewrites_a_changed_mod(tmp_path):
    assert inject.refresh_port_mod(tmp_path, "zin", "zin.bin", 75) is None
    assert not list(tmp_path.iterdir())
    mod(tmp_path)
    assert inject.refresh_port_mod(tmp_path, "zin", "zin.bin", 75) is None
    path = inject.refresh_port_mod(tmp_path, "zin", "new.bin", 75)
    assert path is not None and 'pac = "new.bin"' in path.read_text()
    assert inject.read_port_mod(path) == (75, [77])


def test_other_ports_on_the_number(tmp_path):
    mod(tmp_path)
    mod(tmp_path, "arz")
    mod(tmp_path, "esp", host=1)
    (tmp_path / "own.lua").write_text("-- somebody's\n")
    assert [path.name for path in inject.other_port_mods(tmp_path, "zin", 75)] == ["arz.lua"]
    assert inject.other_port_mods(tmp_path, "zin", 1) == [tmp_path / "esp.lua"]


def test_every_mod_that_defines_a_port_is_seen(tmp_path):
    (tmp_path / "a.lua").write_text(
        'require("mhfu_port").mod("a", function(port)\n'
        "  local m = port.define{\n"
        '    moves = { { x = 1 } },\n    name = "zin",\n  }\nend)\n'
    )
    (tmp_path / "b.lua").write_text('-- port.define{ name = "arz" }\nlocal x = 1\n')
    (tmp_path / "c_rig.lua").write_text("port.define({ species = 75, name = 'brute' })\n")
    mod(tmp_path)
    found = {path.name: names for path, _, names in inject.defining_mods(tmp_path)}
    assert found == {"a.lua": {"zin"}, "c_rig.lua": {"brute"}, "zin.lua": {"zin"}}


def test_an_edited_choice_is_read_or_refused(tmp_path):
    path = mod(tmp_path)
    text = path.read_text()
    path.write_text(text.replace("{ 77 }", "{ 77,75, }"))
    assert inject.read_port_mod(path) == (75, [77, 75])
    path.write_text(text.replace("{ 77 }", "{ 77 75 }"))
    with pytest.raises(ValueError, match="is not a generated mod"):
        inject.read_port_mod(path)


def test_the_library_is_copied_when_it_differs(tmp_path):
    source, lib = tmp_path / "mhfu_port.lua", tmp_path / "lib"
    source.write_text("-- now\n")
    assert inject.sync_library(lib, source) == lib / "mhfu_port.lua"
    assert inject.sync_library(lib, source) is None
    (lib / "mhfu_port.lua").write_text("-- old\n")
    assert inject.sync_library(lib, source) is not None
    assert (lib / "mhfu_port.lua").read_text() == "-- now\n"
