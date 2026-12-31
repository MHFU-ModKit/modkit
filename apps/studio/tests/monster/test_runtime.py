# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses, hitzone, inject
from mhfu.hitzone import HitVolume
from mhfu.memory import Image
from mhfu.structs import Screen
from mhfu.writes import apply
from mhfu_port import hit_tables, manifest
from mhfu_port.data import Data
from mhfu_port.manifest import Attack, HitzoneState
from mhfu_port.testing import HITZONE_ROW, with_attacks, with_hurtboxes
from mhfu_sim.world import World
from mhfu_studio.monster import runtime
from mhfu_studio.monster.runtime import HitModule

FRAMEWORK = Path(__file__).parents[4] / "framework"
HOST = hit_tables.Host(75, hitzone.SENTINEL, grids=(bytes(72),))
REC = addresses.HIT_VOLUME.step
AT = int(addresses.RAM.start) + 0x400000


def test_export_and_deploy(make, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port_manifest = with_hurtboxes(make())
    path = runtime.export(HitModule(port_manifest, HOST))
    assert path == Path("t_hit.lua") and path.read_text().startswith("-- t_hit.lua, GENERATED")
    lib = tmp_path / "mhfu_port.lua"
    lib.write_text("-- the library\n")
    mods = tmp_path / "mods"
    with pytest.raises(FileNotFoundError):
        runtime.deploy(path, mods, lib)
    (mods / "lib").mkdir(parents=True)
    (mods / "lib" / "mhfu_port.lua").write_text("-- older\n")
    for name in ("mhfu_port.lua", "t_hit.lua"):
        (mods / name).write_text("-- where it ran as a mod\n")
    dep = runtime.deploy(path, mods, lib)
    assert (mods / "lib" / "t_hit.lua").read_text() == path.read_text()
    assert "was stale" in dep.describe()
    assert (mods / "lib" / "mhfu_port.lua").read_text() == "-- the library\n"
    assert not list(mods.glob("*.lua"))
    assert runtime.deploy(path, mods, lib).library is None


def boom(folder: object) -> Path:
    raise AssertionError("no game data is read")


def test_only_a_port_whose_donor_can_add_tables_is_expanded(make):
    port_manifest, games = with_attacks(make()), Data(find=boom)
    module = runtime.expanded(port_manifest, HOST, games, "ports/t.toml")
    assert not runtime.derives(port_manifest)
    assert module == HitModule(port_manifest, HOST, "ports/t.toml")
    brain = '[brain]\ndonor = 23\nsplice = "base_3"\nentry = "base_12"\n'
    # the pairs a brain does not list are its donor's to name
    for port in (make(brain), make(brain + '[brain.pairs]\n"7,13" = "own"\n')):
        assert runtime.derives(port)
        with pytest.raises(AssertionError, match="no game data"):
            runtime.expanded(port, HOST, games)


def test_only_an_mhp3rd_brain_takes_minutes(make):
    brain = '[brain]\ndonor = 23\nsplice = "base_3"\nentry = "base_12"\n'
    port_manifest = make(brain)
    assert runtime.walks(port_manifest) and not runtime.walks(make())
    port_manifest.source.game = "frontier"
    assert runtime.derives(port_manifest) and not runtime.walks(port_manifest)


def test_library():
    assert runtime.library() == FRAMEWORK / "modules" / "port-runtime" / "lib" / runtime.LIBRARY


def test_host(intel75):
    host = hit_tables.host(intel75)
    assert host is not None and host.species == 75 and host.attacks is not None
    assert len(host.hurtboxes) % REC == 0 and host.hurtboxes.endswith(hitzone.SENTINEL)
    assert len(host.grids) == 1
    assert (host.attacks.record_count, host.attacks.set_count) == (8, 4)
    assert hit_tables.host(None) is None


def test_an_older_studio_s_mod_is_ignored(mhfu_world: World):
    mhfu_world.screen = Screen.IN_AREA
    mhfu_world.lua.execute(
        'require("mhfu_port").hit("t", { species = 75, writes = {} }); mhfu_tick()'
    )
    assert any("mods/t_hit.lua is ignored, delete it" in x for x in mhfu_world.log)


def full(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    grid = [list(HITZONE_ROW)] + [[0] * 10 for _ in range(6)]
    grid[0][1:4] = [255] * 3
    port_manifest.hitzones = [
        HitzoneState("normal", grid),
        HitzoneState("enraged", [[255] * 10] * 7),
    ]
    return port_manifest


def run(world: World, text: str) -> int:
    """The module under mhfu_port.lua for a port `t`; where its block went."""
    world.screen = Screen.IN_AREA
    bases: list[int] = []

    def tables(_number: int, given: Any) -> bool:
        bases.append(given["hurtboxes"])
        return True

    world.stub("own_species_claim", lambda _family, _path: int(addresses.OWN_SPECIES))
    world.stub("own_species_tables", tables)
    world.stub("brain_install", lambda _path, number: number)
    world.lua.globals().package.loaded.t_hit = world.lua.execute(text)
    world.lua.execute('require("mhfu_port").define{ name = "t", species = 75, pac = "t.bin" }')
    assert bases, world.log
    return bases[0]


def same_both_ways(world: World, block: hit_tables.Block, text: str) -> int:
    """The stick's module and the debugger push leave the block alike."""
    base = run(world, text) - block.tables["hurtboxes"]
    pushed = Image(bytearray(block.size), base)
    pushed.write(base, world.memory.read(base, hit_tables.HEADER))
    done = apply(pushed, hit_tables.push_plan(block, base))
    assert not done.mismatched
    for address, what, pieces in block.filled(base):
        data = b"".join(piece for piece, _ in pieces)
        assert world.memory.read(address, len(data)) == pushed.read(address, len(data)) == data, (
            what
        )
    return base


def test_both_routes_write_the_same_bytes(mhfu_world: World, make, em75):
    port_manifest, host = full(make), hit_tables.host(em75)
    block = hit_tables.plan(port_manifest, host)
    same_both_ways(mhfu_world, block, hit_tables.lua(port_manifest, host))


# a port with a [brain]: the spare record its own moves play ships with the tables


@pytest.fixture(scope="module")
def brute(games: Any, ports: Path) -> tuple[Any, str]:
    port_manifest = manifest.load(ports / "brute_tigrex.toml")
    assert not hit_tables.has_tables(port_manifest), (
        "every table of the plan comes from the derivation"
    )
    module = runtime.expanded(port_manifest, None, games)
    return module.manifest, module.source


def feet(port_manifest: Any) -> Attack:
    (spare,) = [attack for attack in port_manifest.attacks if attack.label == "donor 26"]
    return spare


def test_the_spare_record_lands_in_the_block(mhfu_world: World, brute, em75):
    port_manifest, source = copy.deepcopy(brute[0]), brute[1]
    port_manifest.port.name = "t"  # the port `run` defines
    host = hit_tables.host(em75)
    block = hit_tables.plan(port_manifest, host, source)
    assert list(block.tables) == ["attacks", "sets", "hitzones", "hurtboxes"]
    text = hit_tables.lua(port_manifest, host, source)
    assert not block.notes and "donor 26" in text
    base = same_both_ways(mhfu_world, block, text)
    spare, memory = feet(port_manifest), mhfu_world.memory
    rec = addresses.ATTACK_RECORD
    record = memory.u32(base + block.tables["attacks"]) + spare.id * rec.step
    assert memory.read(record + rec.POWER, 1) == bytes([spare.power])
    assert memory.read(record + rec.KIND, 1) == bytes([spare.kind])
    assert memory.read(record + rec.UNKNOWN_01, 1) == bytes([spare.active])
    number = memory.u8(record + rec.VOLUME_SET)
    assert number >= hit_tables.SETS
    address = memory.u32(base + block.tables["sets"] + 4 * number)
    volumes = [HitVolume(memory, address + index * REC) for index in range(3)]
    assert [(volume.bone, volume.shape, volume.radius) for volume in volumes[:2]] == [
        (24, 0, 130.0),
        (29, 0, 130.0),
    ]
    assert volumes[2].bone == hitzone.SENTINEL_BONE


def test_ship_brings_the_ports_own_mod_up_to_date(make, tmp_path):
    lib = tmp_path / "mhfu_port.lua"
    lib.write_text("-- the library\n")
    mods = tmp_path / "mods"
    (mods / "lib").mkdir(parents=True)
    port_manifest = with_hurtboxes(make())
    module, name = HitModule(port_manifest, HOST), port_manifest.port.name
    runtime.ship(module, tmp_path / "out.lua", mods_dir=mods, library_path=lib)
    assert not list(mods.glob("*.lua")), "none is made"
    inject.write_port_mod(mods, name, "old.bin", 75, [77])
    runtime.ship(module, tmp_path / "out.lua", mods_dir=mods, library_path=lib)
    assert (mods / f"{name}.lua").read_text() == inject.port_mod(
        name, port_manifest.port.pac, 75, [77]
    )
