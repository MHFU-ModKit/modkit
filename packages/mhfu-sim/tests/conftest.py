# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu.structs import Screen
from mhfu_sim.world import World


def write_mod(folder: Path, code: str, name: str = "test_mod.lua") -> Path:
    """`code` as the mod `name` in `folder`/mods."""
    path = folder / "mods" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code, encoding="utf-8")
    return path


@pytest.fixture
def world(mhfu_world: World) -> World:
    """The plugin's world, in an area."""
    mhfu_world.screen = Screen.IN_AREA
    return mhfu_world


@pytest.fixture
def load(world: World, tmp_path: Path) -> Callable[..., bool]:
    """Loads Lua code into `world` as a mod."""

    def load_code(code: str, name: str = "test_mod.lua") -> bool:
        return world.load(write_mod(tmp_path, code, name))

    return load_code
