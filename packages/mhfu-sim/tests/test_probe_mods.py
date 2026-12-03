# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim.world import World

MODS = Path(__file__).resolve().parents[3] / "scenarios" / "mods"
PROBES = sorted(MODS.glob("probe_*.lua"))


def test_there_are_probes() -> None:
    assert [path.stem for path in PROBES] == [
        "probe_core",
        "probe_events",
        "probe_hot",
        "probe_rule",
    ]


@pytest.mark.parametrize("path", PROBES, ids=lambda path: path.stem)
def test_a_probe_loads_and_ticks(world: World, path: Path) -> None:
    world.spawn("Tigrex")
    assert world.load(path), world.log
    world.advance(10.0)
    assert not [line for line in world.log if line.startswith("[lua_host]")]
    assert [line for line in world.log if line.startswith(f"[{path.stem}] ")]


def test_the_probes_share_one_tick(world: World) -> None:
    for path in PROBES:
        assert world.load(path), world.log
    world.advance(10.0)
    heartbeats = {line.split("]")[0] for line in world.log if " tick " in line or " v1 " in line}
    assert heartbeats == {"[probe_core", "[probe_hot", "[probe_rule"}
