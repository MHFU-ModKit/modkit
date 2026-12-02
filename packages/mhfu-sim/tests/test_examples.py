# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim import files
from mhfu_sim.world import World

EXAMPLES = sorted((files.CHECKOUT / "lua" / "examples").glob("*.lua"))


def test_there_are_five() -> None:
    assert len(EXAMPLES) == 5


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_an_example_loads_and_ticks(world: World, path: Path) -> None:
    world.spawn("Tigrex")
    world.spawn("Giadrome")
    assert world.load(path), world.log
    world.advance(10.0)
    assert not [line for line in world.log if line.startswith("[lua_host]")]
