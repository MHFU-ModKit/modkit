# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
import struct
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses, files, hitzone
from mhfu.hitzone import HitVolume
from mhfu.memory import Image, Space
from mhfu.writes import Refused, Write, apply
from mhfu_port import manifest
from mhfu_port.manifest import Attack, Hitbox, HitzoneState, Hurtbox, ManifestError
from mhfu_studio.monster import runtime
from modkit_ci import lua_tool

FRAMEWORK = Path(__file__).parents[4] / "framework"
ROW = [100, 75, 65, 40, 0, 15, 5, 30, 20, 110]
SETS = {index: (0x7000 + 0x100 * index, 10 if index == 2 else 5) for index in range(56)}
TABLES = runtime.AttackTables(0x5000, 0x6000, 107, 0x7800, SETS)
HOST = runtime.Host(75, 0x1000, 3, 0x3100, (0x3000, 0x3048), TABLES)
HV = addresses.HIT_VOLUME
REC = HV.step


def hurt(port_manifest):
    port_manifest.hurtboxes = [
        Hurtbox(2, 600.0, 1, 0, offset=[0.0, 55.0, 0.0], label="one big sphere"),
        Hurtbox(6, 65.0, 4, 5, "capsule", [35.0, 0.0, 0.0], [330.0, 0.0, 0.0], 0x101),
    ]
    port_manifest.hitzones = [HitzoneState("normal", [list(ROW)] + [[0] * 10 for _ in range(6)])]
    return port_manifest


def hits(port_manifest):
    port_manifest.hitboxes = [
        Hitbox(12, 170.0, 2, offset=[0.0, 20.0, 0.0], label="head"),
        Hitbox(125, 0.0, 2, "capsule", far=[0.0, 0.0, 0.0]),
        Hitbox(44, 100.0, 2, "capsule", far=[0.0, 0.0, -175.0], label="tail tip"),
    ]
    port_manifest.attacks = [Attack(6, power=40, label="softer"), Attack(31, volume=5)]
    return port_manifest


def test_records():
    volume = HitVolume(Image(runtime.volume(Hurtbox(2, 600.0, 1, 3, offset=[0.0, 55.0, 0.0])), 0))
    assert (volume.bone, volume.shape, volume.row, volume.part, volume.radius, volume.offset) == (
        2,
        0,
        3,
        1,
        600.0,
        (0, 55, 0),
    )
    cap = Hurtbox(6, 65.0, 4, 5, "capsule", [35.0, 0.0, 0.0], [330.0, 0.0, 0.0], 0x101)
    volume = HitVolume(Image(runtime.volume(cap), 0))
    assert (volume.shape, volume.flags, volume.far) == (1, 0x101, (330.0, 0.0, 0.0))
    assert HitVolume(Image(runtime.volume(Hurtbox(1, 1.0, far=[9.0] * 3)), 0)).far == (0, 0, 0)
    volume = HitVolume(
        Image(runtime.attack_volume(Hitbox(44, 1.0, 2, "capsule", [1.0] * 3, [0, 0, -5])), 0)
    )
    assert (volume.bone, volume.shape, volume.row, volume.part, volume.far) == (
        44,
        1,
        0,
        0,
        (0.0, 0.0, -5.0),
    )


def test_plan(make):
    port_manifest = hits(hurt(make()))
    plan = runtime.plan(port_manifest, HOST)
    whats = [write.what for write in plan.writes]
    assert whats == [
        "hurtboxes",
        "grid state 0",
        "attack set 2",
        "attack 6 power",
        "attack 31 volume",
    ]
    hurtboxes_write, grid, second_write, power, vol = plan.writes
    assert (
        hurtboxes_write.address == 0x1000
        and len(hurtboxes_write.data) == 3 * REC
        and hurtboxes_write.data[-REC:] == hitzone.SENTINEL
    )
    field = addresses.SPECIES_TABLE + 75 * addresses.SPECIES.stride
    assert hurtboxes_write.guards == (
        (field + addresses.SPECIES.HURTBOX_SET, (0x1000).to_bytes(4, "little")),
        (0x1000 + 3 * REC, b"\xff\xff"),
    )
    assert grid.address == 0x3000 and grid.data == bytes(ROW) + bytes(60)
    assert grid.guards[1] == (0x3100, (0x3000).to_bytes(4, "little"))
    assert second_write.address == 0x7200 and len(second_write.data) == 4 * REC
    assert second_write.guards == (
        (0x7808, (0x7200).to_bytes(4, "little")),
        (0x7200 + 10 * REC, b"\xff\xff"),
    )
    rec = addresses.ATTACK_RECORD
    assert (power.address, power.data) == (0x6000 + 6 * rec.step + rec.POWER, bytes([40]))
    assert (vol.address, vol.data) == (0x6000 + 31 * rec.step + rec.VOLUME_SET, bytes([5]))
    assert power.guards == ((0x5000, (0x6000).to_bytes(4, "little")),)
    assert plan.notes == ("grid: 1 state(s), host em75 has 2: 1 written",)


def test_plan_carries_a_spare_record(make):
    port_manifest = make()
    port_manifest.hitboxes = [Hitbox(9, 130.0, 19, offset=[0.0, 1.0, 2.0], label="donor 26")]
    port_manifest.attacks = [Attack(34, power=18, volume=19, kind=2, active=59, label="donor 26")]
    plan = runtime.plan(port_manifest, HOST)
    assert [write.what for write in plan.writes] == [
        "attack set 19",
        "attack 34 power",
        "attack 34 volume",
        "attack 34 kind",
        "attack 34 active",
    ]
    rec = addresses.ATTACK_RECORD
    base = 0x6000 + 34 * rec.step
    got = {write.what: (write.address - base, write.data) for write in plan.writes[1:]}
    assert got == {
        "attack 34 power": (rec.POWER, bytes([18])),
        "attack 34 volume": (rec.VOLUME_SET, bytes([19])),
        "attack 34 kind": (rec.KIND, bytes([2])),
        "attack 34 active": (rec.UNKNOWN_01, bytes([59])),
    }


def test_plan_leaves_out(make):
    port_manifest = hurt(make())
    port_manifest.hurtboxes *= 2
    plan = runtime.plan(port_manifest, HOST)
    assert len(plan.writes[0].data) == 4 * REC, "three fit, then the sentinel"
    assert "hurtboxes: 4 volume(s), the host's set holds 3" in plan.notes[0]


def test_module(make):
    port_manifest = hits(hurt(make()))
    text = runtime.lua_hit_module(port_manifest, HOST, source="ports/t.toml")
    assert 'local port = require("mhfu_port")' in text and 'port.mod("t_hit"' in text
    assert 'P.hit("t", {' in text and "species = 75," in text and "ports/t.toml" in text
    assert 'what = "hurtboxes", at = 0x00001000, guard = {' in text
    assert '{ 0x00001078, "FFFF" }' in text
    assert '"02000000 00000100 00000000 00001644 00000000 00005C42 00000000 00000000' in text
    assert "-- one big sphere" in text and "-- head" in text and "-- softer" in text
    assert text.count('what = "') == 5
    assert 'notes = { "grid: 1 state(s), host em75 has 2: 1 written" },' in text


def test_refused(make):
    with pytest.raises(ManifestError, match="no hurtbox"):
        runtime.plan(make(), HOST)
    port_manifest = hits(make())
    with pytest.raises(ManifestError, match="attack table addresses are unknown"):
        runtime.plan(port_manifest, runtime.Host(75))
    port_manifest.hitboxes.append(Hitbox(1, 1.0, 56))
    with pytest.raises(ManifestError, match="0..55"):
        runtime.plan(port_manifest, HOST)
    port_manifest.hitboxes.pop()
    port_manifest.attacks.append(Attack(107, power=1))
    with pytest.raises(ManifestError, match="107 record"):
        runtime.plan(port_manifest, HOST)
    with pytest.raises(ManifestError, match="hurtboxes but the set host em75 walks"):
        runtime.plan(hurt(make()), runtime.Host(75))
    with pytest.raises(ManifestError, match="intel"):
        runtime.plan(hurt(make()), None)


def test_content_id(make):
    port_manifest = hits(hurt(make()))
    ids = [runtime.content_id(port_manifest)]
    port_manifest.hurtboxes[0].radius = 2.0
    ids.append(runtime.content_id(port_manifest))
    port_manifest.attacks[0] = Attack(6, power=41)
    ids.append(runtime.content_id(port_manifest))
    port_manifest.hitboxes[0] = Hitbox(13, 170.0, 2)
    ids.append(runtime.content_id(port_manifest))
    port_manifest.hitboxes[0].label = "renamed"
    ids.append(runtime.content_id(port_manifest))
    assert len(set(ids)) == 4 and all(len(content_id) == 8 for content_id in ids)
    port_manifest.attacks[0] = Attack(6, power=41, kind=2)
    second_manifest = runtime.content_id(port_manifest)
    port_manifest.attacks[0] = Attack(6, power=41, active=9)
    assert len({ids[2], second_manifest, runtime.content_id(port_manifest)}) == 3


def test_export_and_deploy(make, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port_manifest = hurt(make())
    path = runtime.export(port_manifest, None, HOST)
    assert path == Path("t_hit.lua") and path.read_text().startswith("-- t_hit.lua, GENERATED")
    lib = tmp_path / "mhfu_port.lua"
    lib.write_text("-- the library\n")
    mods = tmp_path / "mods"
    with pytest.raises(FileNotFoundError):
        runtime.deploy(path, mods, lib)
    (mods / "lib").mkdir(parents=True)
    (mods / "lib" / "mhfu_port.lua").write_text("-- older\n")
    (mods / "mhfu_port.lua").write_text("-- where it ran as a mod\n")
    dep = runtime.deploy(path, mods, lib)
    assert (mods / "t_hit.lua").read_text() == path.read_text() and "was stale" in dep.describe()
    assert (mods / "lib" / "mhfu_port.lua").read_text() == "-- the library\n"
    assert not (mods / "mhfu_port.lua").exists()
    assert runtime.deploy(path, mods, lib).library is None


def boom() -> None:
    raise AssertionError("no game data is read")


def test_only_a_port_with_own_moves_to_derive_is_expanded(make):
    port_manifest = hits(make())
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
    assert runtime.library() == FRAMEWORK / "lua" / "lib" / runtime.LIBRARY


def test_host(intel75):
    host = runtime.host(intel75)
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
    assert runtime.host(None) is None


# the generated module under mhfu_port.lua, over the real em75 bytes


@pytest.fixture
def lua() -> Any:
    """A Lua runtime like lua_host's, `mhfu` stubbed from its declaration, its memory a byte
    map `mem` that tests seed with real bytes."""
    lua54 = pytest.importorskip("lupa.lua54")
    api = lua_tool.load().parse(
        (FRAMEWORK / "lua" / "meta" / "mhfu.d.lua").read_text(encoding="utf-8")
    )
    lua_runtime = lua54.LuaRuntime()
    lua_runtime.execute(f"package.path = {str(FRAMEWORK / 'lua' / 'lib' / '?.lua')!r}")
    lua_runtime.eval(
        """function(funcs, consts, addr, lo, hi)
          local m = { logs = {}, addr = addr }
          for _, name in ipairs(funcs) do m[name] = function() return 0 end end
          for name, value in pairs(consts) do m[name] = value end
          mem = {}
          local function rd(x) return mem[x] or 0 end
          local function wr(x, b) mem[x] = b & 0xFF end
          m.read_u8 = rd
          m.read_u16 = function(x) return rd(x) | rd(x + 1) << 8 end
          m.read_u32 = function(x) return m.read_u16(x) | m.read_u16(x + 2) << 16 end
          m.write_u8 = wr
          m.write_u16 = function(x, v) wr(x, v); wr(x + 1, v >> 8) end
          m.write_u32 = function(x, v) m.write_u16(x, v); m.write_u16(x + 2, v >> 16) end
          m.read_f32 = function(x)
            return (string.unpack("<f", string.char(rd(x), rd(x+1), rd(x+2), rd(x+3))))
          end
          m.write_f32 = function(x, v)
            local s = string.pack("<f", v)
            for i = 1, 4 do wr(x + i - 1, s:byte(i)) end
          end
          m.mem_valid = function(x) return x >= lo and x < hi end
          m.log = function(s) m.logs[#m.logs + 1] = s end
          m.get_screen_state = function() return 17 end
          m.entity_alive = function(e) return e ~= 0 end
          m.entities_of_type = function() return {} end
          mhfu = m
        end"""
    )(
        lua_runtime.table_from(list(api.funcs)),
        lua_runtime.table_from({const.name: const.value for const in api.consts}),
        lua_runtime.execute(addresses.render_lua(addresses.table())),
        addresses.RAM.start,
        addresses.RAM.stop,
    )
    return lua_runtime


class Mem:
    def __init__(self, lua: Any) -> None:
        self.mem = lua.globals().mem

    def load(self, address: int, blob: bytes) -> None:
        for index, byte in enumerate(blob):
            self.mem[address + index] = byte

    def read(self, address: int, size: int) -> bytes:
        return bytes(self.mem[address + index] or 0 for index in range(size))

    def u8(self, address: int) -> int:
        return self.read(address, 1)[0]

    def u16(self, address: int) -> int:
        return int.from_bytes(self.read(address, 2), "little")

    def f32(self, address: int) -> float:
        return float(struct.unpack("<f", self.read(address, 4))[0])


AY, BZ = HV.OFFSET_A + 4, HV.OFFSET_B + 8


def run(lua: Any, text: str) -> list[str]:
    lua.execute(text)
    lua.execute(
        'P = require("mhfu_port"); port = P.define{ name = "t", species = 75, replace = {77} }'
    )
    lua.globals().port.ent = addresses.NPC_HEAP
    lua.execute("mhfu_tick(); mhfu_tick()")
    return list(lua.eval("mhfu.logs").values())


def applied(logs: list[str]) -> list[str]:
    return [line for line in logs if "HIT TABLES APPLIED" in line]


def game(games: Any) -> Any:
    """game_task.ovl and em75.ovl at the addresses the game maps them, writable."""
    ovls = (games.mhfu.overlay(files.GAME_TASK), games.mhfu.species_overlay(75))
    return Space([Image(bytes(overlay.data), overlay.base) for overlay in ovls])


def seed(mem: Mem, space: Any, writes: tuple[Write, ...]) -> None:
    """The game's bytes under every write and guard into the Lua byte map."""
    for write in writes:
        mem.load(write.address, space.read(write.address, len(write.data)))
        for address, byte in write.guards:
            mem.load(address, space.read(address, len(byte)))


def full(make):
    port_manifest = hits(hurt(make()))
    grid = [list(ROW)] + [[0] * 10 for _ in range(6)]
    grid[0][1:4] = [255] * 3
    port_manifest.hitzones = [
        HitzoneState("normal", grid),
        HitzoneState("enraged", [[255] * 10] * 7),
    ]
    return port_manifest


def test_both_routes_write_the_same_bytes(lua, make, games, em75):
    """The stick's module under mhfu_port.lua and the debugger push leave the game alike."""
    port_manifest, host = full(make), runtime.host(em75)
    plan = runtime.plan(port_manifest, host)
    space = game(games)
    mem = Mem(lua)
    seed(mem, space, plan.writes)
    done = apply(space, plan)
    assert not done.mismatched and not plan.notes
    (line,) = applied(run(lua, runtime.lua_hit_module(port_manifest, host)))
    assert f"{len(plan.writes)} write(s), {plan.size} byte(s)" in line
    for write in plan.writes:
        assert (
            mem.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == write.data
        ), write.what
    assert space.read(host.hurtboxes + 2 * REC, REC) == hitzone.SENTINEL
    assert space.u16(host.hurtboxes + host.capacity * REC) == hitzone.SENTINEL_BONE
    lua.eval("mhfu.write_f32")(host.hurtboxes + HV.RADIUS, 97.0)
    lua.execute("mhfu_tick()")
    logs = list(lua.eval("mhfu.logs").values())
    assert "live table changed under us" in applied(logs)[-1]
    assert mem.f32(host.hurtboxes + HV.RADIUS) == pytest.approx(600.0)


def test_a_failing_guard_writes_nothing(lua, make, games, em75):
    port_manifest, host = full(make), runtime.host(em75)
    assert host is not None and host.attacks is not None
    plan = runtime.plan(port_manifest, host)
    space = game(games)
    mem = Mem(lua)
    seed(mem, space, plan.writes)
    moved = host.attacks.volumes_va + 4 * 2  # set 2's pointer, as a relocated overlay has it
    elsewhere = (addresses.RAM.start + 0x2000000).to_bytes(4, "little")
    mem.load(moved, elsewhere)
    space.write(moved, elsewhere)
    before = [space.read(write.address, len(write.data)) for write in plan.writes]
    with pytest.raises(Refused, match="attack set 2: .* reads 0000000A"):
        apply(space, plan)
    logs = run(lua, runtime.lua_hit_module(port_manifest, host))
    assert not applied(logs) and any("NOT written: attack set 2" in x for x in logs), logs
    for write, byte in zip(plan.writes, before, strict=True):
        assert (
            mem.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == byte
        ), write.what


def test_old_export_is_ignored(lua):
    lua.execute('P = require("mhfu_port"); P.hit("t", { species = 75, volumes = {} }); mhfu_tick()')
    assert any("re-export" in x for x in lua.eval("mhfu.logs").values())


def test_notes_reach_the_log(lua, make):
    port_manifest = hurt(make())
    port_manifest.hurtboxes *= 2
    logs = run(lua, runtime.lua_hit_module(port_manifest, HOST))
    assert any("hit tables: hurtboxes: 4 volume(s), the host's set holds 3" in x for x in logs)
    assert any("NOT written: hurtboxes: 0x" in x for x in logs), "the empty game fails a guard"


# a port with a [brain]: the spare record its own moves play ships with the tables


@pytest.fixture(scope="module")
def brute(games: Any, ports: Path) -> tuple[Any, str]:
    port_manifest = manifest.load(ports / "brute_tigrex.toml")
    assert not runtime.has_tables(port_manifest), (
        "every table of the plan comes from the derivation"
    )
    return runtime.expanded(port_manifest, lambda: games)


def feet(port_manifest: Any) -> Attack:
    (spare,) = port_manifest.attacks
    return spare


def test_the_hit_plan_of_a_brain_port_carries_the_spare_record(brute, em75):
    port_manifest, source = brute
    assert source == "ports/brute_tigrex.toml + the donor's spare attack records"
    host = runtime.host(em75)
    spare = feet(port_manifest)
    plan = runtime.plan(port_manifest, host, source)
    assert [write.what for write in plan.writes] == [
        f"attack set {spare.volume}",
        *(f"attack {spare.id} {lever}" for lever in ("power", "volume", "kind", "active")),
    ]
    assert not plan.notes and "donor 26" in runtime.lua_hit_module(port_manifest, host, source)


def test_the_spare_record_lands_in_the_game(brute, games, em75):
    port_manifest, _ = brute
    host = runtime.host(em75)
    assert host is not None and host.attacks is not None
    spare = feet(port_manifest)
    space = game(games)
    done = apply(space, runtime.plan(port_manifest, host))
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


def test_the_stick_writes_the_spare_record_as_the_push_does(lua, brute, games, em75):
    port_manifest, source = copy.deepcopy(brute[0]), brute[1]
    port_manifest.port.name = "t"  # the port `run` defines
    host = runtime.host(em75)
    plan = runtime.plan(port_manifest, host, source)
    space = game(games)
    mem = Mem(lua)
    seed(mem, space, plan.writes)
    assert not apply(space, plan).mismatched
    (line,) = applied(run(lua, runtime.lua_hit_module(port_manifest, host, source)))
    assert f"{len(plan.writes)} write(s), {plan.size} byte(s)" in line
    for write in plan.writes:
        assert (
            mem.read(write.address, len(write.data))
            == space.read(write.address, len(write.data))
            == write.data
        ), write.what
