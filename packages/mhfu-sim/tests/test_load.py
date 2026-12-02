# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu.structs import Screen
from mhfu_sim.world import SimError, World

HELPER = "local name, path = ...\nreturn { name = name, path = path }\n"


def test_a_compile_or_run_failure_is_logged(world: World, load: Callable[..., bool]) -> None:
    assert not load("x = = 1")
    assert not load('error("boom")', "other.lua")
    assert not load("error(12)", "third.lua")
    assert world.log == [
        "[lua_host] compile FAILED test_mod.lua: test_mod.lua:1: unexpected symbol near '='",
        "[lua_host] run FAILED other.lua: other.lua:1: boom",
        "[lua_host] run FAILED third.lua: 12",
    ]


@pytest.mark.parametrize("name", ["_partial.lua", "mod.txt", ".lua", "x" * 60 + ".lua"])
def test_the_host_skips_the_name(world: World, load: Callable[..., bool], name: str) -> None:
    with pytest.raises(SimError, match="does not load a mod named"):
        load("", name)


def test_require_finds_the_mods_lib_first(
    world: World, load: Callable[..., bool], tmp_path: Path
) -> None:
    (tmp_path / "mods" / "lib").mkdir(parents=True)
    (tmp_path / "mods" / "lib" / "helper.lua").write_text(HELPER, encoding="utf-8")
    assert load('helper = require("helper"); port = require("mhfu_port")')
    helper = world.lua.globals().helper
    assert (helper.name, helper.path) == (
        "helper",
        "ms0:/PSP/PLUGINS/mhfu_framework/mods/lib/helper.lua",
    )
    assert world.lua.eval("type(port.mod)") == "function"


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("nope", "no file 'mods/lib/nope.lua'"),
        ("_prelude", "no file 'mods/lib/_prelude.lua'"),
        ("a.b", "no library 'a.b': names are letters, digits and _"),
        ("", "no library '': the name is empty or too long"),
        ("x" * 56, "the name is empty or too long"),
    ],
)
def test_require_refuses(world: World, name: str, error: str) -> None:
    ok, message = world.lua.eval(f'pcall(require, "{name}")')
    assert not ok
    assert error in message


def test_a_library_that_does_not_compile(
    world: World, load: Callable[..., bool], tmp_path: Path
) -> None:
    (tmp_path / "mods" / "lib").mkdir(parents=True)
    (tmp_path / "mods" / "lib" / "broken.lua").write_text("x = = 1", encoding="utf-8")
    assert not load('require("broken")')
    assert world.log == [
        "[lua_host] compile FAILED lib/broken.lua: lib/broken.lua:1: unexpected symbol near '='",
        "[lua_host] run FAILED test_mod.lua: mods/lib/broken.lua did not load"
        " (framework.log has why)",
    ]


def test_require_outside_the_load_waits_for_ms0(world: World, load: Callable[..., bool]) -> None:
    assert load("mhfu.on_ai_overlay_loaded(function() lib = select(2, pcall(require, 'x')) end)")
    world.screen = Screen.MENU
    world.fire("on_ai_overlay_loaded")
    assert world.lua.globals().lib.startswith(
        "module 'x' not found:\n\tno field package.preload['x']\n\tmods/lib/x.lua not read: no"
        " Memory Stick access now"
    )


def test_reload_runs_a_required_library_again(
    world: World, load: Callable[..., bool], tmp_path: Path
) -> None:
    lib = tmp_path / "mods" / "lib" / "helper.lua"
    lib.parent.mkdir(parents=True)
    lib.write_text("runs = (runs or 0) + 1; return { runs = runs }", encoding="utf-8")
    assert not world.reload("helper")  # not required yet
    assert load('helper = require("helper")')
    assert world.reload("helper")
    assert world.lua.eval('require("helper").runs') == 2
    lib.write_text("x = = 1", encoding="utf-8")
    assert not world.reload("helper")
    assert "[lua_host] compile FAILED lib/helper.lua" in world.log[-1]
    lib.write_text("error('boom')", encoding="utf-8")
    assert not world.reload("helper")
    assert world.log[-1].startswith("[lua_host] run FAILED lib/helper.lua: ")
    lib.write_text("runs = runs + 1", encoding="utf-8")  # no result: the loaded one stays
    assert world.reload("helper")
    assert world.lua.eval('require("helper").runs') == 2
