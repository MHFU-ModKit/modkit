# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim.world import World

MODS = Path(__file__).resolve().parents[3] / "scenarios" / "mods"
PROBES = sorted(MODS.glob("probe_*.lua"))
TIGREX, GIADROME = 0x4B, 0x4D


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


def test_the_rewrite_replaces_the_heartbeat(world: World) -> None:
    assert world.load(MODS / "probe_hot.lua"), world.log
    world.advance(4.0)
    assert world.load(MODS / "rewrites" / "probe_hot.lua"), world.log
    world.advance(4.0)
    after = world.log[world.log.index("[probe_hot] v2 loaded") :]
    assert [line for line in after if line.startswith("[probe_hot] v2 ")]
    assert not [line for line in after if line.startswith("[probe_hot] v1 ")]


def test_the_tigrex_quest_replaces_and_adds_nothing(world: World) -> None:
    assert world.load(MODS / "tigrex_quest.lua"), world.log
    calls: list[tuple[int, ...]] = []
    world.stub("quest_has", lambda _quest, mon: mon == GIADROME)
    world.stub("quest_replace_monster", lambda _quest, *pair: calls.append(pair) or True)
    world.stub("quest_add_monster", lambda _quest, mon: calls.append((mon,)) or True)
    world.fire("on_quest_targets_building", quest=1)
    assert calls == [(GIADROME, TIGREX)]
