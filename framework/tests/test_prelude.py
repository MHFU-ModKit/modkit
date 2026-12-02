# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The prelude against the declared API, on the simulator."""

from mhfu_sim.world import World


def test_runs_against_the_declared_api(world: World) -> None:
    assert world.lua.eval("mhfu.world.player() ~= nil and mhfu.MON.TIGREX == mhfu.MON_TIGREX")
    assert any("[prelude]" in line for (line,) in world.calls("log"))
