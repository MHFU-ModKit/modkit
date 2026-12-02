# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable

from mhfu.structs import Screen
from mhfu_sim.world import World


def test_a_line_is_cut_at_255_bytes_and_a_nul(world: World, load: Callable[..., bool]) -> None:
    assert load('mhfu.log(string.rep("a", 300)); mhfu.log("x\\0y"); mhfu.log(12); mhfu.log("")')
    assert world.log == ["a" * 255, "x", "12"]


def test_a_cut_through_a_character_drops_it(world: World, load: Callable[..., bool]) -> None:
    assert load('mhfu.log(string.rep("a", 254) .. "\\u{e4}")')
    assert world.log == ["a" * 254]


def test_lines_are_held_until_an_area(world: World, load: Callable[..., bool]) -> None:
    world.screen = Screen.TITLE
    assert load('mhfu.on_ai_overlay_loaded(function() mhfu.log("[t] overlay") end)')
    world.fire("on_ai_overlay_loaded")
    assert world.log == []
    world.advance(0.5)
    assert world.log == []
    world.screen = Screen.IN_AREA
    world.advance(0.5)
    assert world.log == ["--- held until ms0 was safe ---", "[t] overlay"]


def test_the_boot_load_writes_held_lines(world: World, load: Callable[..., bool]) -> None:
    world.screen = Screen.BOOT
    assert load('for i = 1, 40 do mhfu.log(string.rep("b", 120) .. i) end')
    assert world.log[0] == "--- held until ms0 was safe ---"
    assert world.log[-1] == "--- 7 more held line(s) did not fit ---"
    assert len(world.log) == 1 + 33 + 1
