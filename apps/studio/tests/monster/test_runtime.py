# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses, files, hitzone
from mhfu.hitzone import HitVolume
from mhfu.memory import Image, Space
from mhfu.structs import Screen
from mhfu.writes import Refused, Write, apply
from mhfu_port import hit_tables, manifest
from mhfu_port.manifest import Attack, HitzoneState
from mhfu_port.testing import HITZONE_ROW, with_attacks, with_hurtboxes
from mhfu_sim.world import World
from mhfu_studio.monster import runtime

FRAMEWORK = Path(__file__).parents[4] / "framework"
HOST = hit_tables.Host(75, 0x1000, 3, 0x3100, (0x3000, 0x3048))
HV = addresses.HIT_VOLUME
REC = HV.step


def test_export_and_deploy(make, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port_manifest = with_hurtboxes(make())
    path = runtime.export(port_manifest, None, HOST)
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


def boom() -> None:
    raise AssertionError("no game data is read")


def test_only_a_port_with_own_moves_to_derive_is_expanded(make):
    port_manifest = with_attacks(make())
    assert not runtime.derives(port_manifest) and runtime.expanded(
        port_manifest, boom, "ports/t.toml"
    ) == (
        port_manifest,
        "ports/t.toml",
    )  # type: ignore[arg-type]
    brain = '[brain]\ndonor = 23\nsplice = "base_3"\nentry = "base_12"\n'
    plain = make(brain)
    assert not runtime.derives(plain) and runtime.expanded(plain, boom)[0] is plain  # type: ignore[arg-type]
    pairs = brain + '[brain.pairs]\n"7,13" = "own"\n'
    assert runtime.derives(make(pairs))
    own = make('[clips.c]\nsource = 61\n[moves.p3_7_13]\nclip = "c"\n' + pairs)
    assert not runtime.derives(own) and runtime.expanded(own, boom)[0] is own  # type: ignore[arg-type]


def test_library():
    assert runtime.library() == FRAMEWORK / "modules" / "port-runtime" / "lib" / runtime.LIBRARY


def test_host(intel75):
    host = hit_tables.host(intel75)
    assert host is not None and (host.species, host.hurtboxes, host.capacity) == (75, 0x1000, 3)
    assert host.grids == (0x3000,) and host.attacks is not None
    table = host.attacks
    assert (table.handle_va, table.records_va, table.volumes_va, table.record_count) == (
        0x5000,
        0x6000,
        0x7800,
        8,
    )
    assert table.sets[2] == (0x7000, 2) and table.set_count == 4
    assert hit_tables.host(None) is None


# the generated module under mhfu_port.lua, over the real em75 bytes


@pytest.fixture
def world(mhfu_world: World) -> World:
    """The simulator's world in an area, for tests that seed real bytes into its memory."""
    mhfu_world.screen = Screen.IN_AREA
    mhfu_world.stub("entity_alive", lambda ent: ent != 0)
    return mhfu_world


AY, BZ = HV.OFFSET_A + 4, HV.OFFSET_B + 8


def run(world: World, text: str) -> list[str]:
    world.lua.globals().package.loaded.t_hit = world.lua.execute(text)
    world.lua.execute(
        'port = require("mhfu_port").define{ name = "t", species = 75, replace = {77} }'
    )
    world.lua.globals().port.ent = addresses.NPC_HEAP
    world.lua.execute("mhfu_tick(); mhfu_tick()")
    return world.log


def applied(logs: list[str]) -> list[str]:
    return [line for line in logs if "HIT TABLES APPLIED" in line]


def game(games: Any) -> Any:
    """game_task.ovl and em75.ovl at the addresses the game maps them, writable."""
    ovls = (games.mhfu.overlay(files.GAME_TASK), games.mhfu.species_overlay(75))
    return Space([Image(bytes(overlay.data), overlay.base) for overlay in ovls])


def seed(memory: Space, space: Any, writes: tuple[Write, ...]) -> None:
    """The game's bytes under every write and guard into the world's memory."""
    for write in writes:
        memory.write(write.address, space.read(write.address, len(write.data)))
        for address, byte in write.guards:
            memory.write(address, space.read(address, len(byte)))


def full(make):
    port_manifest = with_attacks(with_hurtboxes(make()))
    grid = [list(HITZONE_ROW)] + [[0] * 10 for _ in range(6)]
    grid[0][1:4] = [255] * 3
    port_manifest.hitzones = [
        HitzoneState("normal", grid),
        HitzoneState("enraged", [[255] * 10] * 7),
    ]
    return port_manifest


def test_both_routes_write_the_same_bytes(world, make, games, em75):
    """The stick's module under mhfu_port.lua and the debugger push leave the game alike."""
    port_manifest, host = full(make), hit_tables.host(em75)
    plan = hit_tables.plan(port_manifest, host)
    space = game(games)
    memory = world.memory
    seed(memory, space, plan.writes)
    done = apply(space, plan)
    assert not done.mismatched and not plan.notes
    (line,) = applied(run(world, hit_tables.lua(port_manifest, host)))
    assert f"{len(plan.writes)} write(s), {plan.size} byte(s)" in line
    for write in plan.writes:
        assert (
            memory.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == write.data
        ), write.what
    assert space.read(host.hurtboxes + 2 * REC, REC) == hitzone.SENTINEL
    assert space.u16(host.hurtboxes + host.capacity * REC) == hitzone.SENTINEL_BONE
    memory.write_f32(host.hurtboxes + HV.RADIUS, 97.0)
    world.lua.execute("mhfu_tick()")
    assert "live table changed under us" in applied(world.log)[-1]
    assert memory.f32(host.hurtboxes + HV.RADIUS) == pytest.approx(600.0)


def test_a_failing_guard_writes_nothing(world, make, games, em75):
    port_manifest, host = full(make), hit_tables.host(em75)
    assert host is not None and host.attacks is not None
    plan = hit_tables.plan(port_manifest, host)
    space = game(games)
    memory = world.memory
    seed(memory, space, plan.writes)
    moved = host.attacks.volumes_va + 4 * 2  # set 2's pointer, as a relocated overlay has it
    elsewhere = (addresses.RAM.start + 0x2000000).to_bytes(4, "little")
    memory.write(moved, elsewhere)
    space.write(moved, elsewhere)
    before = [space.read(write.address, len(write.data)) for write in plan.writes]
    with pytest.raises(Refused, match="attack set 2: .* reads 0000000A"):
        apply(space, plan)
    logs = run(world, hit_tables.lua(port_manifest, host))
    assert not applied(logs) and any("FAILED, not written: attack set 2" in x for x in logs), logs
    for write, byte in zip(plan.writes, before, strict=True):
        assert (
            memory.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == byte
        ), write.what


def test_an_older_studio_s_mod_is_ignored(world):
    world.lua.execute('require("mhfu_port").hit("t", { species = 75, writes = {} }); mhfu_tick()')
    assert any("mods/t_hit.lua is ignored, delete it" in x for x in world.log)


def test_notes_reach_the_log(world, make):
    port_manifest = with_hurtboxes(make())
    port_manifest.hurtboxes *= 2
    mapped = replace(HOST, hurtboxes=addresses.RAM.start + 0x1000)  # inside the world's RAM
    logs = run(world, hit_tables.lua(port_manifest, mapped))
    assert any("hit tables: hurtboxes: 4 volume(s), the host's set holds 3" in x for x in logs)
    assert any("FAILED, not written: hurtboxes: 0x" in x for x in logs), (
        "the empty game fails a guard"
    )


# a port with a [brain]: the spare record its own moves play ships with the tables


@pytest.fixture(scope="module")
def brute(games: Any, ports: Path) -> tuple[Any, str]:
    port_manifest = manifest.load(ports / "brute_tigrex.toml")
    assert not hit_tables.has_tables(port_manifest), (
        "every table of the plan comes from the derivation"
    )
    return runtime.expanded(port_manifest, lambda: games)


def feet(port_manifest: Any) -> Attack:
    (spare,) = [attack for attack in port_manifest.attacks if attack.label == "donor 26"]
    return spare


def test_the_hit_plan_of_a_brain_port_carries_all_it_takes_from_the_donor(brute, em75):
    port_manifest, source = brute
    assert source == "ports/brute_tigrex.toml + the donor's spare attack records"
    host = hit_tables.host(em75)
    plan = hit_tables.plan(port_manifest, host, source)
    assert {write.what for write in plan.writes} == {
        "hurtboxes",
        "grid state 0",
        "grid state 1",
        *(f"attack set {spare.volume}" for spare in port_manifest.attacks),
        *(f"attack {spare.id}" for spare in port_manifest.attacks),
    }
    assert not plan.notes and "donor 26" in hit_tables.lua(port_manifest, host, source)


def test_the_spare_record_lands_in_the_game(brute, games, em75):
    port_manifest, _ = brute
    host = hit_tables.host(em75)
    assert host is not None and host.attacks is not None
    spare = feet(port_manifest)
    space = game(games)
    done = apply(space, hit_tables.plan(port_manifest, host))
    assert not done.mismatched
    rec = addresses.ATTACK_RECORD
    record_address = host.attacks.records_va + spare.id * rec.step
    assert space.read(record_address + rec.POWER, 1) == bytes([spare.power])
    assert space.read(record_address + rec.KIND, 1) == bytes([spare.kind])
    assert space.read(record_address + rec.UNKNOWN_01, 1) == bytes([spare.active])
    assert space.read(record_address + rec.VOLUME_SET, 1) == bytes([spare.volume])
    address, cap = host.attacks.sets[spare.volume]
    volumes = [HitVolume(space, address + index * REC) for index in range(3)]
    assert [(volume.bone, volume.shape, volume.radius) for volume in volumes[:2]] == [
        (24, 0, 130.0),
        (29, 0, 130.0),
    ]
    assert cap >= 2 and volumes[2].bone == hitzone.SENTINEL_BONE


def test_the_stick_writes_the_spare_record_as_the_push_does(world, brute, games, em75):
    port_manifest, source = copy.deepcopy(brute[0]), brute[1]
    port_manifest.port.name = "t"  # the port `run` defines
    host = hit_tables.host(em75)
    plan = hit_tables.plan(port_manifest, host, source)
    space = game(games)
    memory = world.memory
    seed(memory, space, plan.writes)
    assert not apply(space, plan).mismatched
    (line,) = applied(run(world, hit_tables.lua(port_manifest, host, source)))
    assert f"{len(plan.writes)} write(s), {plan.size} byte(s)" in line
    for write in plan.writes:
        assert (
            memory.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == write.data
        ), write.what
