# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""mhfu_port as a library, on the simulator."""

import struct
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from lupa.lua54 import LuaError, lua_type
from mhfu import addresses, hitzone, inject
from mhfu.memory import Image
from mhfu.structs import Screen
from mhfu_port import hit_tables, layout, manifest, moves, projectiles, travel
from mhfu_port.testing import manifest_head
from mhfu_sim.world import World

ENT = int(addresses.NPC_HEAP)
LIBRARY = "mhfu_port"


def test_require(world: World) -> None:
    assert world.lua.eval('require("mhfu_port") == package.loaded.mhfu_port')
    assert world.lua.eval('type(mhfu_tick) == "function" and mhfu.port == nil')


def test_mod_replaces(world: World) -> None:
    world.lua.execute(
        """
        local port = require("mhfu_port")
        runs = { a = 0, b = 0 }
        port.mod("m", function(port)
          runs.a = runs.a + 1; port.define{ name = "x", species = 75 }
        end)
        first = runs.a
        port.mod("m", function(port)
          runs.b = runs.b + 1; port.define{ name = "x", species = 75 }
        end)
        """
    )
    assert world.reload(LIBRARY)
    assert world.lua.eval("first") == 1
    assert (world.lua.eval("runs.a"), world.lua.eval("runs.b")) == (1, 2)


def test_hot_reload(world: World) -> None:
    world.lua.execute(
        """
        port = require("mhfu_port")
        port.mod("m", function(port) port.define{ name = "x", species = 75 } end)
        before = port.ports.x
        """
    )
    assert world.reload(LIBRARY)
    assert world.lua.eval('require("mhfu_port") == port')
    assert world.lua.eval("port.ports.x ~= nil and port.ports.x ~= before")


def test_log_survives_reload(world: World) -> None:
    world.lua.execute('port = require("mhfu_port"); old_log = port.log')
    assert world.reload(LIBRARY)
    world.lua.execute('old_log("from a handler of the first load"); mhfu_tick()')
    assert "from a handler of the first load" in world.log


def test_play_fallback(world: World) -> None:
    world.stub("em_installed", lambda: False)
    world.stub("entities_of_type", lambda _species: [ENT])
    world.stub("entity_alive", lambda ent: ent != 0)
    world.lua.execute(
        """
        port = require("mhfu_port")
        port.mod("m", function(port)
          port.define{ name = "x", species = 75, clips = { run = 61 },
                    moves = { charge = { main = 2, sub = 8, clip = "run" } } }
            :brain(function(s) if not s.move then s.port:play("charge") end end)
        end)
        mhfu_tick()
        """
    )
    assert world.memory.u8(ENT + addresses.ENTITY.MAIN_STATE) == 2
    assert world.memory.u8(ENT + addresses.ENTITY.SUB_STATE) == 8
    assert world.lua.eval("port.ports.x.clip") == 61


def mods_lib(world: World, tmp_path: Path) -> Path:
    """The `lib/` of a mod loaded from `tmp_path`, which `require` searches first."""
    mod = tmp_path / "mods" / "probe.lua"
    mod.parent.mkdir(parents=True, exist_ok=True)
    mod.write_text("", encoding="utf-8")
    assert world.load(mod)
    (tmp_path / "mods" / "lib").mkdir(exist_ok=True)
    return tmp_path / "mods" / "lib"


def test_layout_module(world: World, tmp_path: Path) -> None:
    """port.define takes its clips from the module mhfu-port generates, unless given its own."""
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'
        "[clips.howl]\nslot = 2\n"
    )
    (mods_lib(world, tmp_path) / layout.module_name(port_manifest)).write_text(
        layout.lua(port_manifest, layout.Layout({2: 2, 100: 205}))
    )
    world.lua.execute(
        """
        local port = require("mhfu_port")
        z = port.define{ name = "z", species = 75 }
        x = port.define{ name = "x", species = 75, clips = { a = 1 } }
        y = port.define{ name = "y", species = 75 }
        port.define{ name = "y", species = 75 }
        mhfu_tick()
        """
    )
    assert dict(world.lua.eval("z.clips").items()) == {"howl": 2, "clip_100": 100}
    assert dict(world.lua.eval("x.clips").items()) == {"a": 1}
    assert dict(world.lua.eval("y.clips").items()) == {}
    missing = [line for line in world.log if "no clip layout" in line]
    assert len(missing) == 1 and "y_clips.lua" in missing[0]


def test_a_port_without_a_hit_module_is_said_once(world: World, tmp_path: Path) -> None:
    mods_lib(world, tmp_path)
    world.lua.execute(
        """
        local port = require("mhfu_port")
        port.define{ name = "y", species = 75 }
        port.define{ name = "y", species = 75 }
        mhfu_tick()
        """
    )
    (line,) = [line for line in world.log if "hit tables" in line]
    assert "[port:y] hit tables FAILED" in line and "y_hit.lua" in line


def test_the_moves_load_first(world: World, tmp_path: Path) -> None:
    """The largest module compiles while the VM holds the least."""
    for module in ("hit", "moves", "clips"):
        text = f'loaded = (loaded or "") .. " {module}" return {{ id = "0" }}'
        (mods_lib(world, tmp_path) / f"z_{module}.lua").write_text(text)
    world.lua.execute('require("mhfu_port").define{ name = "z", species = 75 }')
    assert world.lua.eval("loaded") == " moves hit clips"


def test_api_version(world: World) -> None:
    world.lua.execute("mhfu.api_version = 0")
    with pytest.raises(LuaError, match=r"api_version >= 24"):
        world.lua.execute('require("mhfu_port")')


HELPERS = """
ENT = mhfu.addr.NPC_HEAP
local E = mhfu.addr.ENTITY
local MAIN, SUB = ENT + E.MAIN_STATE, ENT + E.SUB_STATE
function pair() return mhfu.read_u8(MAIN), mhfu.read_u8(SUB) end
function set_pair(m, s) mhfu.write_u8(MAIN, m); mhfu.write_u8(SUB, s) end
function set_phase(p) mhfu.write_u8(ENT + E.PHASE, p) end
function count(pat, from)
  local n = 0
  local lines = logs()
  for i = from or 1, #lines do if lines[i]:find(pat) then n = n + 1 end end
  return n
end
function ticks(n) for _ = 1, n do mhfu_tick() end end
"""


def prepare(world: World) -> None:
    """The world a script runs in: the entity heap, `logs()`, and `HOOK` and `QUEST`, which fire
    the executor and quest events as the host does."""
    world.memory.write_u16(addresses.AREA_INDEX, 99)
    world.stub("entity_alive", lambda ent: ent != 0)
    world.stub("em_playing", lambda: -1)
    lua_globals = world.lua.globals()
    lua_globals.logs = lambda: world.lua.table_from([line.encode() for line in world.log])
    lua_globals.HOOK = lambda ctx: world.fire(
        "on_bigmonster_action", entity=ctx["entity"], action_id=ctx["action_id"]
    )
    lua_globals.QUEST = lambda quest: world.fire("on_quest_targets_building", quest=quest)
    world.lua.execute(HELPERS)


CHAIN = """
local port = require("mhfu_port")
local zin = port.define{
  name = "zinogre", species = 75, replace = {77},
  clips = { lunge_forward = 6, stop_walk_forward = 5, other = 7 },
  moves = {
    lunge      = { main = 1, sub = 4, clip = "lunge_forward", after = "lunge_stop", hold_max = 8 },
    lunge_stop = { main = 1, sub = 3, clip = "stop_walk_forward" },
    held       = { main = 2, sub = 9, clip = "other" },
  },
}
zin.ent = ENT
ticks(1)

-- a re-entry of the running pair is refused, once in the log; forced it goes through
assert(zin:play("lunge"))
local m, s = pair()
assert(m == 1 and s == 4 and zin.scripted == "lunge")
ticks(3)
assert(not zin:play("lunge") and not zin:play("lunge"), "re-entry refused")
ticks(1)
assert(count("refused: %(1,4%) is already running %(ours%)") == 1 and count("refused") == 1)
assert(zin:play("lunge", 0, { force = true }) and zin.scripted == "lunge")

-- the engine leaves the pair: `after` is walked
set_pair(0, 3)
ticks(1)
m, s = pair()
assert(m == 1 and s == 3 and zin.scripted == "lunge_stop" and zin.last_move == "lunge")
assert(count("'lunge' ended %-> after='lunge_stop'") == 1 and zin.clip == 5)

-- hold_max ends a standing pair into `after`
set_pair(0, 1)
ticks(3)
assert(zin.scripted == nil and zin:play("lunge"))
ticks(9)
m, s = pair()
assert(m == 1 and s == 3, "hold_max walked to lunge_stop")
ticks(1)
assert(count("held %d+ ticks %(hold_max 8%)") == 1)
assert(count("'lunge' hold_max %-> after='lunge_stop'") == 1)

-- a move with neither, its phase never moving, is PARKED once and kept
set_pair(0, 1)
ticks(2)
assert(zin:play("held"))
set_phase(3)
ticks(25)
assert(count("move 'held' PARKED: %(2,9%) phase 3 unchanged") == 1 and count("PARKED") == 1)
assert(zin.scripted == "held")

-- a declared pair the engine enters itself is painted once per entry
zin:release()
set_pair(1, 4)
assert(HOOK({ entity = ENT, action_id = 17 }) == 6)
assert(HOOK({ entity = ENT, action_id = 17 }) == nil, "latch 1")
ticks(1)
assert(count("engine entered 'lunge' itself") == 1)
set_pair(0, 3); ticks(1); set_pair(1, 4)
assert(HOOK({ entity = ENT, action_id = 17 }) == 6, "painted again on the next entry")
set_pair(0, 4)
assert(HOOK({ entity = ENT, action_id = 51 }) == nil and zin.scripted == nil)

-- an `after` the engine already reached is adopted, not re-written
set_pair(0, 1)
ticks(2)
assert(zin:play("lunge"))
set_pair(1, 3)
ticks(2)
assert(zin.scripted == "lunge_stop" and count("the engine is already in %(1,3%), adopted") == 1)
"""


def test_move_chain(world: World) -> None:
    prepare(world)
    world.lua.execute(CHAIN)
    assert world.calls("on_bigmonster_action")  # the executor hook was registered


NATIVE = """
local SEAM = { installed = false, subs = {}, rules = {}, req = nil, req_done = 0, land = true,
               land_as = nil, ring = {} }
function mhfu.em_installed() return SEAM.installed end
function mhfu.em_substitute(slot, mask, sub, tm, ts, count)
  SEAM.subs[slot] = { mask = mask, sub = sub, to_main = tm, to_sub = ts, count = count }
  return true
end
function mhfu.em_rule(slot, r) SEAM.rules[slot] = r; return true end
function mhfu.em_clear() SEAM.subs, SEAM.rules = {}, {} end
function mhfu.em_request(m, s, mode)
  SEAM.req = { m, s, mode }
  SEAM.req_done = SEAM.req_done + 1
  if SEAM.land then
    local lm, ls = SEAM.land_as and SEAM.land_as[1] or m, SEAM.land_as and SEAM.land_as[2] or s
    set_pair(lm, ls)
    set_phase(0)
    SEAM.result = { lm, ls }
  else
    SEAM.result = { pair() }
  end
  table.insert(SEAM.ring, { main = m, sub = s, mode = mode, subst = 0 })
  return true
end
function mhfu.em_status()
  local ring = {}
  for i = math.max(1, #SEAM.ring - 7), #SEAM.ring do ring[#ring + 1] = SEAM.ring[i] end
  local r = SEAM.result or { 0, 0 }
  return { installed = SEAM.installed, req_done = SEAM.req_done, req_main = r[1], req_sub = r[2],
           ring = ring, sub_hits = 0, sub_landed = 0, brain_fires = 0 }
end

local port = require("mhfu_port")
local function define()
  local z = port.define{
    name = "zinogre", species = 75, replace = {77},
    clips = { lunge_forward = 6, dash_forward_stop = 21 },
    moves = {
      lunge      = { main = 1, sub = 4, clip = "lunge_forward", after = "lunge_stop",
                     hold_max = 8, claim = { main = 1 } },
      lunge_stop = { main = 0, sub = 3, clip = "dash_forward_stop" },
    },
  }
  z:rule{ from = "lunge", min_frames = 15, dist = { 250, 1e9 }, receding = true,
          play = "lunge_stop", cooldown = 30 }
  return z
end
local zin = define()
zin.ent = ENT

-- the seam down: play() writes the cells, nothing is armed, `after` walks by hand
ticks(1)
assert(zin:play("lunge"))
local m, s = pair()
assert(m == 1 and s == 4 and SEAM.req == nil and next(SEAM.subs) == nil)
set_pair(0, 1); ticks(1)
m, s = pair(); assert(m == 0 and s == 3 and zin.scripted == "lunge_stop")
set_pair(0, 1); ticks(2)
assert(zin.scripted == nil)

-- the seam up: the next tick arms claims and rules, the unused slots cleared
SEAM.installed = true
ticks(1)
assert(count("native seam live") == 1)
local c = SEAM.subs[0]
assert(c and c.mask == 0x02 and c.sub == mhfu.EM_ANY and c.to_main == 1 and c.to_sub == 4
       and c.count == mhfu.EM_UNLIMITED)
for k = 1, 3 do assert(SEAM.subs[k] and SEAM.subs[k].count == 0 and SEAM.rules[k] == nil) end
local r = SEAM.rules[0]
assert(r and r.from_mask == 0x02 and r.from_sub == 4 and r.to_main == 0 and r.to_sub == 3
       and r.min_frames == 15 and r.receding == true and r.closing == false
       and r.dist_lo == 250 and r.cooldown == 30)
assert(count("claim: host enter%-actions with main in 0x02 %-> 'lunge'") == 1)
assert(count("rule 1: 'lunge' >=15 frames d%[250,inf%) receding %-> 'lunge_stop'") == 1)

-- play() requests through the seam and is confirmed by the cells; `after` is adopted
local t2 = #logs()
assert(zin:play("lunge"))
assert(SEAM.req[1] == 1 and SEAM.req[2] == 4 and SEAM.req[3] == 0 and zin.clip == 6)
ticks(1)
assert(count("'lunge' entered natively %(1,4%), provisioned") == 1 and zin._req == nil)
set_pair(0, 3)
ticks(1)
assert(count("move 'lunge' %(1,4%) ended after", t2) == 1)
assert(zin.scripted == "lunge_stop" and count("adopted", t2) == 1 and SEAM.req[1] == 1)
set_pair(0, 1); ticks(2)

-- the translator's other main for the id is tracked, not read as ended
SEAM.land_as = { 2, 4 }
assert(zin:play("lunge"))
ticks(1)
assert(count("entered natively as %(2,4%) .*the translator's main for id 4") == 1)
ticks(3)
assert(zin.scripted == "lunge" and zin._entered[1] == 2)
set_pair(0, 3); ticks(1)
assert(count("move 'lunge' %(2,4%) ended after") == 1)
SEAM.land_as = nil
set_pair(0, 1); ticks(3)
assert(zin.scripted == nil)

-- landed and over within the tick: not a decline, `after` adopted where he stands
local t3 = #logs()
assert(zin:play("lunge"))
set_pair(0, 3)
ticks(1)
assert(count("'lunge' entered natively %(1,4%) and was over within the tick "
             .. "%(now %(0,3%)%)", t3) == 1)
assert(count("was requested and issued but", t3) == 0)
assert(zin.scripted == "lunge_stop" and count("adopted", t3) == 1)
set_pair(0, 1); ticks(3)

-- a declined request is reported with the ring and walks no `after`
SEAM.land = false
local t4 = #logs()
assert(zin:play("lunge"))
ticks(2)
assert(count("was requested and issued but the cells read %(0,1%)", t4) == 1)
assert(count("last enter%-actions: .*%(1,4,m0%)", t4) == 1)
assert(zin.scripted == nil and zin.clip == nil and count("after='lunge_stop'", t4) == 0)
SEAM.land = true

-- {raw=true} writes the cells with the seam live
local reqs = SEAM.req_done
assert(zin:play("lunge", 0, { raw = true }))
m, s = pair()
assert(m == 1 and s == 4 and SEAM.req_done == reqs)
ticks(1)
assert(zin.scripted == "lunge")
set_pair(0, 1); ticks(2)

-- a redefine re-arms; the seam-live line is said once
SEAM.subs, SEAM.rules = {}, {}
zin = define(); zin.ent = ENT
ticks(1)
assert(SEAM.subs[0] and SEAM.subs[0].to_sub == 4 and SEAM.rules[0])
assert(count("native seam live") == 1)
set_pair(1, 4)
assert(HOOK({ entity = ENT, action_id = 17 }) == 6, "a claimed pair the engine enters is painted")
"""


def test_native_seam(world: World) -> None:
    prepare(world)
    world.lua.execute(NATIVE)


OWN = """
local SEAM = { moves = {}, rules = {}, plays = {}, playing = -1 }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
function mhfu.em_play(ent, slot, force)
  SEAM.plays[#SEAM.plays + 1] = { ent, slot, force }
  return true
end
function mhfu.em_playing() return SEAM.playing end
function mhfu.em_rule(slot, r) SEAM.rules[slot] = r; return true end
local port = require("mhfu_port")
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)

-- own moves in the module's slots; `after` a slot, or a pair move's pair as the back pair
assert(z._slot.dash == 0 and z._slot.spin == 1 and z._slot.stamp == 2)
local st, da = SEAM.moves[2], SEAM.moves[0]
assert(st.entry == 46 and st.after == 0 and st.attacks[1][1] == 56 and st.steer.curve)
assert(da.after == nil and da.back[1] == 1 and da.back[2] == 4 and da.steer.turn == "hunter")
assert(SEAM.moves[1].after == nil and SEAM.moves[1].back == nil)

-- rules: from a pair to an own move, from an own move to a pair, on monster events
local r0, r1 = SEAM.rules[0], SEAM.rules[1]
assert(r0.from_mask == 1 and r0.play_move == 2 and r0.from_move == nil and r0.cooldown == 300)
assert(r1.from_move == 0 and r1.from_mask == 0 and r1.to_main == 1 and r1.to_sub == 4)
assert(r1.receding and r1.count == 2 and r1.play_move == nil)
local r2, r3 = SEAM.rules[2], SEAM.rules[3]
assert(r2.on == "flinch" and r2.part == 0 and r2.play_move == 1 and r2.from_mask == 0)
assert(r3.on == "noticed" and r3.part == nil and r3.to_main == 1 and r3.force)
assert(not r2.force)
assert(SEAM.rules[4] == nil and SEAM.rules[mhfu.addr.EM_CFG.RULES_COUNT - 1] == nil)

-- port:move plays the slot and drops any latch; a pair move is not one
z.clip, z._clip_uses = 99, 1
assert(z:move("stamp") and SEAM.plays[1][2] == 2 and z.clip == nil and z.own == "stamp")
assert(SEAM.plays[1][3] == false and z:move("spin", { force = true }) and SEAM.plays[2][3] == true)
table.remove(SEAM.plays)
assert(not z:move("lunge") and z:play("dash") and SEAM.plays[2][2] == 0)

-- the executor hook leaves the move player's dispatch alone
set_pair(1, 4)
SEAM.playing = 2
assert(HOOK({ entity = ENT, action_id = 17 }) == nil)
ticks(1)
assert(z.own == "stamp")

-- an own move ended into its `after` pair move: that move is adopted
SEAM.playing = 0
ticks(1)
SEAM.playing = -1
ticks(1)
assert(z.own == nil and z.scripted == "lunge" and count("own move ended into after='lunge'") == 1)
"""


def test_own_moves(world: World, tmp_path: Path) -> None:
    """A port's own moves and rules from the module mhfu-port generates, into the seam."""
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'
        "[clips.stamp]\nsource = 200\n[clips.dash]\nslot = 20\n"
        "[moves.lunge]\nmain = 1\nsub = 4\nclip = 'dash'\n"
        "[moves.stamp]\nclip = 'stamp'\nafter = 'dash'\n"
        "[[moves.stamp.attack]]\nid = 6\nframe = 56\nend = 80\n"
        "[moves.dash]\nclip = 'dash'\nafter = 'lunge'\n[moves.dash.steer]\nturn = 'hunter'\n"
        "[moves.spin]\nanim = 9\n"
        "[[rule]]\nplay = 'stamp'\nfrom_main = [0]\ncooldown = 300\n"
        "[[rule]]\nplay = 'lunge'\nfrom = 'dash'\nreceding = true\ncount = 2\n"
        "[[rule]]\nplay = 'spin'\non = 'flinch'\npart = 0\n"
        "[[rule]]\nplay = 'lunge'\non = 'noticed'\nforce = true\n"
    )
    turn = travel.Turn(4, (0, 0x2000, 0x4000), 0x4000, None)
    lay = layout.Layout({20: 20, 46: 200, 9: 9}, turns={46: turn})
    lib = mods_lib(world, tmp_path)
    (lib / moves.module_name(port_manifest)).write_text(moves.lua(port_manifest, lay))
    (lib / layout.module_name(port_manifest)).write_text(layout.lua(port_manifest, lay))
    prepare(world)
    world.lua.execute(OWN)


def plain(value: object) -> object:
    """A Lua table as a list or a dict, all the way down."""
    if lua_type(value) != "table":
        return value
    items = {key: plain(item) for key, item in value.items()}  # type: ignore[attr-defined]
    return list(items.values()) if list(items) == [*range(1, len(items) + 1)] else items


def test_a_packed_move_arrives_as_it_was_written(world: World, tmp_path: Path) -> None:
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'
        "[moves.hop]\nanim = 9\ncarrier = [0, 2]\nblend = -7\nspeeds = [[0, 90], [59, 80]]\n"
        "along = 'target_z'\nhand = '3333366799a99999'\ntravel = [[0.0, 0.0], [1.0, -2.5]]\n"
        "lead = [2.0, -0.5]\n"
        "near = { frames = [40, 60], distance = 800, once = true, lets_pass = 1 }\n"
        "[moves.hop.lunge]\nwindow = [34, 44]\nnear = 0.0\nspan = 1000.0\nbase = -500.0\n"
        'range = 1000.0\nsight = "kept"\nat = 36\n'
        "[moves.hop.steer]\nturn = 'fixed'\nangle = -90.0\nwindow = [10, 20]\nsettles = 4\n"
        "slides = [[16385, 6.25, -14.5]]\n"
        "[[moves.hop.steer.extra]]\nturn = 'hunter'\nrate = 64\nwindow = [12, 24]\n"
        "hold = 'stands'\n"
    )
    lay = layout.Layout({9: 9})
    module = moves.lua(port_manifest, lay)
    (mods_lib(world, tmp_path) / moves.module_name(port_manifest)).write_text(module)
    prepare(world)
    seen: dict[int, object] = {}
    world.stub("em_installed", lambda: True)
    world.stub("em_moves_clear", lambda: True)
    world.stub("em_move", lambda slot, move: seen.update({slot: plain(move)}) or True)
    world.lua.execute(
        'z = require("mhfu_port").define{ name = "z", species = 75 }; z.ent = ENT; ticks(1)'
    )
    assert seen[0] == {
        "entry": 9,
        "carrier": [0, 2],
        "blend": -7,
        "hand": "3333366799a99999",
        "lead": "0008fffe",
        "near": {"frames": [40, 60], "distance": 800, "once": True, "lets_pass": 1},
        "steer": {
            "turn": "fixed",
            "total": -90.0,
            "window": [10, 20],
            "walls": True,
            "settles": 4,
            "slides": [[16385, 25, -58]],
            "extras": [{"turn": "hunter", "rate": 64, "window": [12, 24], "hold": "stands"}],
            "along": "target_z",
            "speeds": [[0, 90], [59, 80]],
            "travel": "000000000004fff6",
            "lunge": {
                "window": [34, 44],
                "near": 0.0,
                "span": 1000.0,
                "base": -500.0,
                "range": 1000.0,
                "sight": "kept",
                "at": 36,
            },
        },
    }


SLOTS = """
local SEAM = { moves = {} }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
local port = require("mhfu_port")
local MAX = mhfu.addr.EM_MOVES.MOVES_COUNT

-- a moves module's `slot` is the slot, whatever the names sort to; it is not sent on
package.loaded.z_moves = {
  moves = {
    stamp = { entry = 46, slot = 0 }, spin = { entry = 9, slot = 1 },
    dash = { entry = 20, slot = 3 }, lunge = { main = 1, sub = 4 },
  },
  rules = {},
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
assert(z._slot.stamp == 0 and z._slot.spin == 1 and z._slot.dash == 3 and z._slot.lunge == nil)
assert(z._own_at[3] == "dash" and z._own_at[2] == nil)
assert(SEAM.moves[3].entry == 20 and SEAM.moves[0].entry == 46 and SEAM.moves[2] == nil)
assert(SEAM.moves[3].slot == nil)
mhfu.em_playing = function() return 3 end
assert(z:own_playing() == "dash")

-- a hand-written port's own moves have none: sorted by name
local h = port.define{
  name = "h", species = 75, moves = { b = { entry = 2 }, c = { entry = 3 }, a = { entry = 1 } },
}
assert(h._slot.a == 0 and h._slot.b == 1 and h._slot.c == 2 and h._own_at[0] == "a")

-- both: the ones with a slot keep it, the rest take the free slots by name
local m = port.define{
  name = "m", species = 75,
  moves = {
    b = { entry = 2, slot = 0 }, a = { entry = 1 }, c = { entry = 3 }, d = { entry = 4, slot = 1 },
  },
}
assert(m._slot.b == 0 and m._slot.d == 1 and m._slot.a == 2 and m._slot.c == 3)

-- a taken slot or one past the registry: the move is left out, said once
local n = port.define{
  name = "n", species = 75,
  moves = {
    a = { entry = 1, slot = 0 }, b = { entry = 2, slot = 0 }, c = { entry = 3, slot = MAX },
  },
}
assert(n._slot.a == 0 and n._slot.b == nil and n._slot.c == nil)
ticks(1)
assert(count("own move 'b' ignored: no free slot 0") == 1)
assert(count("own move 'c' ignored: no free slot " .. MAX) == 1)
"""


def test_own_move_slots(world: World) -> None:
    prepare(world)
    world.lua.execute(SLOTS)


STEER_WINDOW = """
local SEAM = { moves = {} }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
local port = require("mhfu_port")

-- a moves module's steer window is handed to the registry as it is, beside the rest of the steer
package.loaded.z_moves = {
  moves = {
    lunge = { entry = 20, slot = 0, steer = { turn = "hunter", rate = 546, window = { 10, 40 } } },
    spin = { entry = 9, slot = 1, steer = { turn = "away" } },
  },
  rules = {},
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
local w = SEAM.moves[0].steer
assert(w.turn == "hunter" and w.rate == 546 and w.window[1] == 10 and w.window[2] == 40)
assert(SEAM.moves[1].steer.window == nil)
"""


def test_steer_window_reaches_the_registry(world: World) -> None:
    prepare(world)
    world.lua.execute(STEER_WINDOW)


STEER_TRAVEL = """
local SEAM = { moves = {} }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
local port = require("mhfu_port")

-- a moves module's travel, lunge and fixed turn window reach the registry as they are
package.loaded.z_moves = {
  moves = {
    jump = { entry = 20, slot = 0, steer = {
      turn = "fixed", total = 90, window = { 10, 40 }, travel = "0000000000040010",
      lunge = { window = { 0, 32 }, near = 400, span = 1800, base = -700, range = 1800 },
    } },
  },
  rules = {},
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
local s = SEAM.moves[0].steer
assert(s.turn == "fixed" and s.total == 90 and s.window[1] == 10 and s.window[2] == 40)
assert(s.travel == "0000000000040010")
assert(s.lunge.window[2] == 32 and s.lunge.near == 400 and s.lunge.base == -700)
"""


def test_steer_travel_reaches_the_registry(world: World) -> None:
    prepare(world)
    world.lua.execute(STEER_TRAVEL)


STEER_AIM = """
local SEAM = { moves = {} }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
local port = require("mhfu_port")

-- a moves module's code turn, aim, blend and hand reach the registry as they are
package.loaded.z_moves = {
  moves = {
    wheel = { entry = 9, slot = 0, blend = 6, hand = "3333336679", after = "left",
              after_right = "right", after_ahead = "ahead", ahead = 48,
              steer = { turn = "aim", code_turn = "00000bb8fffe7fff8000" } },
    left = { entry = 10, slot = 4 }, right = { entry = 11, slot = 5 },
    ahead = { entry = 12, slot = 6 },
  },
  rules = {},
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
local w = SEAM.moves[0]
assert(w.after == 4 and w.after_right == 5 and SEAM.moves[4].after_right == nil)
assert(w.after_ahead == 6 and w.ahead == 48)
assert(w.blend == 6 and w.hand == "3333336679" and w.steer.turn == "aim")
assert(w.steer.code_turn == "00000bb8fffe7fff8000")
"""


def test_code_turn_and_aim_reach_the_registry(world: World) -> None:
    prepare(world)
    world.lua.execute(STEER_AIM)


COMBOS = """
local SEAM = { moves = {}, combos = {}, clears = 0 }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear()
  SEAM.moves, SEAM.combos, SEAM.clears = {}, {}, SEAM.clears + 1
  return true
end
function mhfu.em_combo(number, first, after, right, ahead, within)
  if number >= mhfu.addr.EM_COMBOS then return false end   -- the registry's refusal
  SEAM.combos[number] = { first, after, right, ahead, within }
  return true
end
local port = require("mhfu_port")
local PAST = mhfu.addr.EM_COMBOS

-- a moves module's combos are registered by slot, after the moves; one that names a move the port
-- does not have, or that the registry refuses, is dropped and said once
package.loaded.z_moves = {
  moves = { stamp = { entry = 46, slot = 0 }, spin = { entry = 9, slot = 1 },
            dash = { entry = 20, slot = 3 }, lunge = { main = 1, sub = 4 } },
  combos = { { 0, "stamp", "spin" }, { 1, "spin", "ghost" },
             { 2, "dash", "stamp", "spin", "dash", 48 },
             { 3, "lunge", "spin" }, { 4, "stamp", "spin", "ghost" }, { PAST, "stamp", "spin" } },
  rules = {},
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
assert(SEAM.combos[0][1] == 0 and SEAM.combos[0][2] == 1 and SEAM.combos[0][3] == nil)
assert(SEAM.combos[2][1] == 3 and SEAM.combos[2][2] == 0 and SEAM.combos[2][3] == 1)
assert(SEAM.combos[2][4] == 3 and SEAM.combos[2][5] == 48)
assert(SEAM.combos[1] == nil and SEAM.combos[3] == nil and SEAM.combos[4] == nil)
assert(count("3 combo%(s%) registered") == 0 and count("2 combo%(s%) registered") == 1)
assert(count("combo %d+ %('spin', 'ghost'%) not registered") == 1)
assert(count("combo %d+ %('lunge', 'spin'%) not registered") == 1)
assert(count("combo [4" .. PAST .. "]+ %('stamp', 'spin'%) not registered") == 2)

-- a redefine (hot reload) clears the registry and registers again
z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
assert(SEAM.clears == 2 and SEAM.combos[0] ~= nil and SEAM.combos[2] ~= nil)

-- a framework without combos, and a module without any, register none
mhfu.em_combo = nil
package.loaded.z_moves = { moves = { stamp = { entry = 46, slot = 0 } }, rules = {} }
z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
assert(next(SEAM.combos) == nil)
"""


def test_combos_are_registered_after_the_moves(world: World) -> None:
    prepare(world)
    world.lua.execute(COMBOS)


FATIGUE = """
local SEAM = { moves = {}, fatigue = "unset", calls = 0 }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
function mhfu.em_fatigue(t) SEAM.fatigue, SEAM.calls = t, SEAM.calls + 1; return true end
local port = require("mhfu_port")
local MOVES = { stamp = { entry = 46, slot = 0 }, spin = { entry = 9, slot = 3 },
                lunge = { main = 1, sub = 4 } }

-- a moves module's fatigue table is armed with the port; `own` by slot or by the move's name
package.loaded.z_moves = {
  moves = MOVES, rules = {},
  fatigue = {
    max = 1000, starts = { 400, 600 }, tired = 2250, refill = 500, low_hp = 25, calm = true,
    pairs = { { 2, 10, 15 }, { 7, 1, 5 } },
    own = { stamp = 15, [3] = 7, ghost = 99, lunge = 5 },
  },
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
local f = SEAM.fatigue
assert(f.max == 1000 and f.starts[1] == 400 and f.starts[2] == 600 and f.tired == 2250)
assert(f.refill == 500 and f.low_hp == 25 and f.calm == true)
assert(#f.pairs == 2 and f.pairs[1][3] == 15 and f.pairs[2][1] == 7)
assert(f.own[0] == 15 and f.own[3] == 7 and f.own.stamp == nil and f.own.ghost == nil)
assert(f.own.lunge == nil and f.own[1] == nil)   -- a pair move has no slot, nor does a stranger
assert(count("fatigue cost of 'ghost' dropped") == 1 and count("fatigue cost of 'lunge'") == 1)
assert(count("fatigue: armed") == 1 and SEAM.calls == 1)

-- a redefine from the same module arms it again (the framework keeps an unchanged one as it is);
-- one whose module has none turns it off
z = port.define{ name = "z", species = 75 }
ticks(1)
assert(SEAM.calls == 2 and SEAM.fatigue.max == 1000)
package.loaded.z_moves = { moves = MOVES, rules = {} }
z = port.define{ name = "z", species = 75 }
ticks(1)
assert(SEAM.calls == 3 and SEAM.fatigue == nil)
assert(count("fatigue cost of 'ghost' dropped") == 1, "said once")
"""


def test_fatigue_is_armed_with_the_port(world: World) -> None:
    prepare(world)
    world.lua.execute(FATIGUE)


PROJECTILE_MESHES = """
function mhfu.em_installed() return true end
function mhfu.entities_of_type() return { ENT } end
function mhfu.em_move(slot, t) return true end
function mhfu.em_moves_clear() return true end
local TABLE = mhfu.addr.PROJECTILE_KIND_MESH
local port = require("mhfu_port")

-- every quest loads the table anew, so each monster taken over writes it again, its spawn event
-- seen or not; a kind not named is left alone
package.loaded.z_moves = { moves = {}, rules = {}, projectile_meshes = { { 15, 3 }, { 30, 4 } } }
mhfu.write_u16(TABLE + 2 * 14, 77)
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
assert(mhfu.read_u16(TABLE + 30) == 3 and mhfu.read_u16(TABLE + 60) == 4)
assert(mhfu.read_u16(TABLE + 28) == 77)
mhfu.write_u16(TABLE + 30, 0)
z.ent = 0
ticks(1)
assert(mhfu.read_u16(TABLE + 30) == 3)
"""


def test_what_projectiles_fly_as_is_written_each_quest(world: World) -> None:
    prepare(world)
    world.lua.execute(PROJECTILE_MESHES)


TABLES = range(int(addresses.PROJECTILE_SETS), int(addresses.PROJECTILE_IMPACT_CASES) + 4 * 44)


def game_tables() -> Image:
    """game_task's projectile tables, every word its own address, but for the record numbers."""
    words = struct.pack(f"<{len(TABLES) // 4}I", *TABLES[::4])
    tables = Image(words, TABLES.start)
    for kind in range(44):
        tables.write_u16(addresses.PROJECTILE_KIND_RECORD + 2 * kind, kind)
    return tables


class GameFiles:
    def overlay(self, number: int) -> Image:
        return game_tables()


def own_kinds(count: int, strikes: int = 0) -> str:
    """What the moves module of a port with `count` own kinds, the first the fastest, carries; that
    one has a pattern of `strikes`."""
    port_manifest = manifest.loads(manifest_head())
    port_manifest.projectile_kinds = {
        f"kind_{index}": manifest.ProjectileKind(90.0 - index, -2.0, 130.0, mesh="ball")
        for index in range(count)
    }
    if strikes:
        port_manifest.projectile_kinds["kind_0"].fuse = 20
        pattern = [manifest.Strike(66 + index, 400.0) for index in range(strikes)]
        shot = manifest.Projectile(60, 1, "kind_0", strikes=pattern)
        port_manifest.moves["throw"] = manifest.Move(projectiles=[shot])
    made = projectiles.module(port_manifest, {"ball": 7}, GameFiles())
    return moves.lua_value(made)


OWN_PROJECTILES = """
SEAM = {}
function mhfu.em_installed() return true end
function mhfu.entities_of_type() return { ENT } end
function mhfu.em_move(slot, t) SEAM[slot] = t; return true end
function mhfu.em_moves_clear() return true end
LED = {}
function mhfu.projectile_own(own, kind) LED[#LED + 1] = { own, kind } end
port = require("mhfu_port")
function thrower(name, own)
  local rows = {}
  for index = 1, #own.kinds do rows[index] = { 5, -index, 3, 0, -13, 0 } end
  package.loaded[name .. "_moves"] = { rules = {}, own_projectiles = own,
    moves = { throw = { entry = 1, slot = 0, projectiles = rows } } }
  local made = port.define{ name = name, species = 75 }
  made.ent = ENT
  return made
end
"""


def row_of(world: World, kind: int) -> dict[str, bytes]:
    """What each of the game's tables has for `kind`."""
    steps = {"s16": 2, "ptr": 4, "f32": 4, "vec3": 12}
    return {
        name: world.memory.read(table + step * kind, step)
        for name, table in vars(addresses.table())["addresses"].items()
        if name.startswith("PROJECTILE_") and (step := steps.get(table.type.partition("[")[0]))
        if table.count and table.count > 40
    }


def own_at(world: World, place: int) -> bytes:
    """The OWN_PROJECTILE the game would find at `place`, from 0."""
    (records, kind), *_ = [list(each.values()) for each in world.lua.eval("LED").values()]
    assert kind == addresses.OWN_PROJECTILE_KIND
    step = addresses.OWN_PROJECTILE.step
    return world.memory.read(records + step * place, step)


def test_own_projectile_kinds_are_written_beside_the_games(world: World) -> None:
    prepare(world)
    game = game_tables()
    world.memory.write(TABLES.start, bytes(game.data))
    before = {kind: row_of(world, kind) for kind in range(42)}
    world.lua.execute(OWN_PROJECTILES)
    world.lua.execute(f'z = thrower("z", {own_kinds(2)}) ticks(1)')
    kind = addresses.OWN_PROJECTILE_KIND
    fired = [
        [world.lua.eval(f"SEAM[0].projectiles[{at}][{cell}]") for cell in (2, 4)] for at in (1, 2)
    ]
    assert fired == [[kind, 0], [kind, addresses.OWN_PROJECTILE_PARTS]]
    assert [each for each in range(42) if row_of(world, each) != before[each]] == [kind]
    row = row_of(world, kind)
    assert row["PROJECTILE_KIND_SPEED"] == struct.pack("<f", 1.0)
    own = addresses.OWN_PROJECTILE
    for place in (0, 1):
        record = own_at(world, place)
        speed, gravity = struct.unpack_from("<2f", record, own.SPEED)
        assert (speed, gravity, record[own.MESH], record[own.LOOK]) == (90.0 - place, -2.0, 7, 17)
        walked = hitzone.walk_set(Image(record.ljust(256, b"\0"), 0), int(own.VOLUME))
        assert walked is not None and [each.radius for each in walked.volumes] == [130.0]


def test_two_ports_of_a_quest_throw_kinds_of_their_own(world: World) -> None:
    prepare(world)
    most = addresses.OWN_PROJECTILES
    world.lua.execute(OWN_PROJECTILES)
    world.lua.execute(f'z = thrower("z", {own_kinds(1)}) ticks(1)')
    world.lua.execute(f'y = thrower("y", {own_kinds(most)}) ticks(1)')
    starts = [addresses.OWN_PROJECTILE_PARTS * place for place in range(most)]
    assert [list(world.lua.eval(f"{name}._kinds").values()) for name in "zy"] == [
        starts[:1],
        starts[1:],
    ]
    assert world.lua.eval(f"count(\"'kind_{most - 1}' does not fly\")") == 1
    assert world.lua.eval("#SEAM[0].projectiles") == most - 1
    # a new quest without z: y takes over its place
    world.lua.execute("require('mhfu_port').ports.z = nil; y._native_armed = false")
    world.lua.execute("ticks(1)")
    assert list(world.lua.eval("y._kinds").values()) == starts


def test_a_kind_with_patterns_takes_places_in_a_row(world: World) -> None:
    prepare(world)
    world.lua.execute(OWN_PROJECTILES)
    world.lua.execute(f'z = thrower("z", {own_kinds(2, strikes=12)}) ticks(1)')
    assert list(world.lua.eval("z._kinds").values()) == [0, 2 * addresses.OWN_PROJECTILE_PARTS]
    behind = own_at(world, 0)[addresses.OWN_PROJECTILE.PATTERNS :][:2]
    assert struct.unpack("<H", behind) == (addresses.OWN_PROJECTILE.step,)
    assert struct.unpack_from("<3H", own_at(world, 1)) == (66, 0, 400)


FATIGUE_SPEC = """
local SEAM = { fatigue = "unset" }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) return true end
function mhfu.em_moves_clear() return true end
function mhfu.em_fatigue(t) SEAM.fatigue = t; return false end
local port = require("mhfu_port")

-- a hand-written port gives its own; a refusal is logged and the port goes on
local h = port.define{ name = "h", species = 75, moves = { a = { entry = 1 } },
                    fatigue = { max = 500, own = { a = 3 } } }
h.ent = ENT
ticks(1)
assert(SEAM.fatigue.max == 500 and SEAM.fatigue.own[0] == 3)
assert(count("fatigue: refused") == 1)
"""


def test_fatigue_of_a_hand_written_port(world: World) -> None:
    prepare(world)
    world.lua.execute(FATIGUE_SPEC)


CHARGE = """
local SEAM = { moves = {}, charge = "unset", calls = 0 }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
function mhfu.em_charge(t) SEAM.charge, SEAM.calls = t, SEAM.calls + 1; return true end
local port = require("mhfu_port")
local MOVES = { up_a = { entry = 46, slot = 0 }, up_b = { entry = 9, slot = 3 },
                roar = { entry = 20, slot = 4 }, lunge = { main = 1, sub = 4 } }

-- a moves module's charge table is armed with the port; `ups` keys and `transform` by slot or by
-- the move's name, the rest as it is
package.loaded.z_moves = {
  moves = MOVES, rules = {},
  charge = {
    ups = { up_a = { 20, 15, 10, 5 }, [3] = { 30, 25, 20, 10 }, ghost = { 1, 1, 1, 1 },
            lunge = { 1, 1, 1, 1 } },
    transform = "roar", chip_gauge = 5, chip_durability = 10, cooldown_up = 420,
    cooldown_out = 900, discharge = { { 11, 0 }, { 11, 1 } },
  },
}
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)
local c = SEAM.charge
assert(c.transform == 4 and c.chip_gauge == 5 and c.chip_durability == 10)
assert(c.cooldown_up == 420 and c.cooldown_out == 900)
assert(c.ups[0][1] == 20 and c.ups[0][4] == 5 and c.ups[3][2] == 25 and c.ups.up_a == nil)
assert(c.ups.ghost == nil and c.ups.lunge == nil and c.ups[1] == nil)  -- a stranger, a pair move
assert(#c.discharge == 2 and c.discharge[2][2] == 1)
assert(count("charge up 'ghost' dropped") == 1 and count("charge up 'lunge'") == 1)
assert(count("charge: armed") == 1 and SEAM.calls == 1)

-- a redefine from the same module arms it again (the framework keeps an unchanged one as it is);
-- one whose module has none turns it off
z = port.define{ name = "z", species = 75 }
ticks(1)
assert(SEAM.calls == 2 and SEAM.charge.transform == 4)
package.loaded.z_moves = { moves = MOVES, rules = {} }
z = port.define{ name = "z", species = 75 }
ticks(1)
assert(SEAM.calls == 3 and SEAM.charge == nil)
assert(count("charge up 'ghost' dropped") == 1, "said once")

-- a transform that is no own move of the port drops the charge, said once
package.loaded.z_moves = { moves = MOVES, rules = {}, charge = { transform = "lunge" } }
z = port.define{ name = "z", species = 75 }
ticks(1)
z = port.define{ name = "z", species = 75 }
ticks(1)
assert(SEAM.charge == nil and count("charge transform 'lunge' dropped") == 1)
assert(count("charge: armed") == 2, "the two armings before it, none after")
"""


def test_charge_is_armed_with_the_port(world: World) -> None:
    prepare(world)
    world.lua.execute(CHARGE)


CHARGE_SPEC = """
local SEAM = { charge = "unset" }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) return true end
function mhfu.em_moves_clear() return true end
function mhfu.em_charge(t) SEAM.charge = t; return false end
local port = require("mhfu_port")

-- a hand-written port gives its own, with the slots as numbers; a refusal is logged and the port
-- goes on
local h = port.define{ name = "h", species = 75, moves = { a = { entry = 1 }, b = { entry = 2 } },
                    charge = { transform = 1, ups = { [0] = { 10, 10, 10, 10 } } } }
h.ent = ENT
ticks(1)
assert(SEAM.charge.transform == 1 and SEAM.charge.ups[0][1] == 10)
assert(count("charge: refused") == 1)

-- the names resolve through the same slot map as an own move's
local n = port.define{ name = "n", species = 75, moves = { a = { entry = 1 }, b = { entry = 2 } },
                    charge = { transform = "b", ups = { a = { 1, 2, 3, 4 } } } }
n.ent = ENT
ticks(1)
assert(SEAM.charge.transform == 1 and SEAM.charge.ups[0][4] == 4)
"""


def test_charge_of_a_hand_written_port(world: World) -> None:
    prepare(world)
    world.lua.execute(CHARGE_SPEC)


RELINK = """
local SEAM = { moves = {}, rules = {} }
function mhfu.em_installed() return true end
function mhfu.em_move(slot, t) SEAM.moves[slot] = t; return true end
function mhfu.em_moves_clear() SEAM.moves = {}; return true end
function mhfu.em_play(ent, slot) return SEAM.moves[slot] ~= nil end
function mhfu.em_rule(slot, r) SEAM.rules[slot] = r; return true end
package.loaded.z_moves = { build = 1, moves = { stamp = { entry = 46 } }, rules = {} }
local port = require("mhfu_port")
port.mod("z_rig", function(port) port.define{ name = "z", species = 75 } end)
port.ports.z.ent = ENT
ticks(1)
assert(not port.ports.z:move("probe"))
assert(select(2, port.ports.z:move("stamp", { build = 2 })) == "stale")
-- a new build's module re-ran in place: the next tick redefines the port from it and re-arms
package.loaded.z_moves = {
  build = 2, moves = { stamp = { entry = 46 }, probe = { entry = 47 } }, rules = {},
}
ticks(2)
local z = port.ports.z
assert(z.ent == ENT and count("moves module changed") == 1)
assert(SEAM.moves[z._slot.probe].entry == 47)
assert(z:move("probe", { build = 2 }))
ticks(2)
assert(count("moves module changed") == 1, "once per new module")
"""


def test_a_new_moves_module_relinks_the_port(world: World) -> None:
    prepare(world)
    world.lua.execute(RELINK)


TIP = """
local TIP, calls = nil, 0
function mhfu.em_installed() return true end
function mhfu.em_tip(pairs) TIP, calls = pairs, calls + 1; return true end
package.loaded.z_moves = {
  moves = {}, rules = {}, tip = { { 46, 42 }, { 47, 42 }, { 48, 43 }, { 49, 44 }, { 50, 45 } },
}
package.loaded.y_moves = { moves = {}, rules = {} }
local port = require("mhfu_port")
port.define{ name = "z", species = 75 }.ent = ENT
ticks(2)
assert(calls == 1 and TIP[1][1] == 46 and TIP[5][2] == 45, "once, when the port latches")
assert(count("tail tip: 5 joint%(s%) follow their carriers") == 1)
port.ports.z = nil
port.define{ name = "y", species = 75 }.ent = ENT
ticks(1)
assert(calls == 1, "no tip, no call")
-- a framework without em_tip: one line
mhfu.em_tip = nil
for _ = 1, 2 do port.define{ name = "z", species = 75 }.ent = ENT; ticks(1) end
assert(count("no mhfu.em_tip") == 1)
"""


def test_tip_on_latch(world: World) -> None:
    prepare(world)
    world.lua.execute(TIP)


LOOK = """
local LOOK, calls = "unset", 0
function mhfu.em_installed() return true end
function mhfu.em_look(look) LOOK, calls = look, calls + 1; return true end
package.loaded.z_moves = {
  moves = {}, rules = {}, look = { joints = { { 33, 39, 3641 } }, clips = { { 1001, 0.02 } } },
}
package.loaded.y_moves = { moves = {}, rules = {} }
local port = require("mhfu_port")
port.define{ name = "z", species = 75 }.ent = ENT
ticks(2)
assert(calls == 1 and LOOK.joints[1][3] == 3641 and count("look: armed") == 1)
port.ports.z = nil
port.define{ name = "y", species = 75 }.ent = ENT
ticks(1)
assert(calls == 2 and LOOK == nil, "a port without one turns it off")
mhfu.em_look = nil
for _ = 1, 2 do port.define{ name = "z", species = 75 }.ent = ENT; ticks(1) end
assert(count("no mhfu.em_look") == 1)
"""


def test_look_on_latch(world: World) -> None:
    prepare(world)
    world.lua.execute(LOOK)


CONDITIONS = """
local SEAM = { rules = {}, vars = {}, signals = {} }
function mhfu.em_installed() return true end
function mhfu.em_substitute() return true end
function mhfu.em_rule(slot, r) SEAM.rules[slot] = r; return true end
function mhfu.em_var(k, v) if v ~= nil then SEAM.vars[k] = v end; return SEAM.vars[k] or 0 end
function mhfu.em_signal(k) SEAM.signals[#SEAM.signals + 1] = k; return true end
package.loaded.z_moves = {
  moves = { stamp = { entry = 46 }, lunge = { main = 1, sub = 4 } },
  rules = {
    { play = "stamp", on = "flinch", part = 0, effects = { { "var_add", 2, 1 } },
      conds = { { "hp_below", 0, 30 }, { "chance", 0, 50 } } },
    { no_play = true, on = "flinch", effects = { { "var_add", 0, 1 } } },
    { play = "lunge", signal = 1, from_main = { 0, 1 }, conds = { { "var_at_least", 0, 2 } } },
    { no_play = true, from_main = { 0 }, effects = { { "var_set", 3, 0 } }, cooldown = 30 },
    { no_play = true, effects = { { "var_add", 0, 1 } } },
    { play = "stamp", signal = 99 },
    { play = "stamp", on = "enraged", conds = { {}, {}, {}, {}, {} } },
  },
  vars = { kills = 0, rage = 2 }, signals = { go = 1 },
}
local port = require("mhfu_port")
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)

-- the fields pass through; a rule with no play target is the one that plays nothing
local r = SEAM.rules
assert(r[0].on == "flinch" and r[0].play_move == 0 and r[0].part == 0 and not r[0].no_play)
assert(r[0].conds[1][1] == "hp_below" and r[0].conds[1][3] == 30 and r[0].conds[2][1] == "chance")
assert(r[0].effects[1][1] == "var_add" and r[0].effects[1][2] == 2)
assert(r[1].no_play == true and r[1].on == "flinch")
assert(r[1].play_move == nil and r[1].to_main == nil)
assert(r[1].effects[1][2] == 0)
assert(r[2].signal == 1 and r[2].from_mask == 3 and r[2].to_main == 1 and r[2].to_sub == 4)
assert(r[3].no_play and r[3].from_mask == 1 and r[3].cooldown == 30)
assert(r[4] == nil and count("no `from`, `on` or `signal`") == 1, "a rule with no trigger")
assert(r[5] == nil and r[6] == nil and count("signal 99 is not 0%.%.") == 1)
assert(count("holds %d+ conditions") == 1, "more conditions than a rule holds")
assert(count("rule 2: on flinch, main 0x00") == 1 and count("%-> no play") == 2)
assert(count("signal 1 %-> 'lunge'") == 1)

-- the board by name
assert(z:var("rage") == 0 and z:var("rage", 5) == 5 and SEAM.vars[2] == 5 and z:var("rage") == 5)
assert(z:var("nope") == 0 and z:var("nope") == 0)
assert(z:fire("go") == true and SEAM.signals[1] == 1)
assert(z:fire("nope") == false and z:fire("nope") == false)
ticks(1)
assert(count("var%('nope'%)") == 1 and count("fire%('nope'%)") == 1, "each said once")

-- a framework without the board
mhfu.em_var, mhfu.em_signal = nil, nil
assert(z:var("rage") == 0 and z:fire("go") == false)

-- a hand-written port names its own
local h = port.define{
  name = "h", species = 75, moves = { stamp = { entry = 46 } },
  vars = { n = 4 }, signals = { s = 7 },
  rules = { { no_play = true, signal = 7, effects = { { "var_add", 4, 1 } } } },
}
h.ent = ENT
mhfu.em_var = function(k) return k end
mhfu.em_signal = function(k) return k == 7 end
ticks(2)
assert(h:var("n") == 4 and h:fire("s") == true)
assert(SEAM.rules[0].signal == 7 and SEAM.rules[0].no_play)
"""


def test_rule_conditions_and_the_board(world: World) -> None:
    prepare(world)
    world.lua.execute(CONDITIONS)


RAGE = """
local SEAM = { rules = {}, rage = {} }
function mhfu.em_installed() return true end
function mhfu.em_substitute() return true end
function mhfu.em_rule(slot, r) SEAM.rules[slot] = r; return true end
function mhfu.em_sever_gate(pct) SEAM.gate = pct; return true end
function mhfu.em_natural_rage(on) SEAM.natural = on; return true end
function mhfu.em_rage(on) SEAM.rage[#SEAM.rage + 1] = on; return true end
package.loaded.z_moves = {
  moves = {}, sever_below = 50, natural_rage = false,
  rules = { { no_play = true, on = "flinch", effects = { { "enrage", 0, 0 } } } },
}
package.loaded.y_moves = { moves = {}, rules = {} }
local port = require("mhfu_port")
local z = port.define{ name = "z", species = 75 }
z.ent = ENT
ticks(1)

-- the moves module's gate and natural rage go in, the rage effect passes through
assert(SEAM.gate == 50 and SEAM.natural == false)
assert(SEAM.rules[0].effects[1][1] == "enrage" and SEAM.rules[0].no_play)
assert(count("tail cut only below 50%% HP") == 1 and count("natural rage off") == 1)
assert(z:enrage() == true and z:calm() == true)
assert(SEAM.rage[1] == true and SEAM.rage[2] == false)

-- none declared: any cut, natural rage on
local y = port.define{ name = "y", species = 75 }
y.ent = ENT
ticks(1)
assert(SEAM.gate == 0 and SEAM.natural == true)

-- a hand-written port says its own; the redefine re-arms
port.define{ name = "y", species = 75, sever_below = 30, natural_rage = false }.ent = ENT
ticks(1)
assert(SEAM.gate == 30 and SEAM.natural == false)

-- a framework without them
mhfu.em_rage, mhfu.em_sever_gate, mhfu.em_natural_rage = nil, nil, nil
assert(z:enrage() == false and z:calm() == false)
z._native_armed = false
ticks(1)
"""


def test_rage_and_the_cut_gate(world: World) -> None:
    prepare(world)
    world.lua.execute(RAGE)


OWN_NUMBER = int(addresses.OWN_SPECIES)
TIGREX = int(addresses.OWN_SPECIES_FAMILY)
HURT = b"h" * addresses.HIT_VOLUME.step + hitzone.SENTINEL
RECORD = addresses.ATTACK_RECORD.step
REC = addresses.HIT_VOLUME.step
ROWS = (b"\1" * 8, b"\2" * 8)
GRID = (b"g" * 72, b"G" * 72)
HOST = hit_tables.Host(
    TIGREX,
    HURT,
    GRID,
    hit_tables.AttackTables((b"\x11" * RECORD,) * 4, frozenset(range(56))),
    ROWS,
)
BROUGHT = hit_tables.Brought(
    (b"\xaa" * RECORD,), ((b"\xbb" * 0x28,),), (b"\1" * 70, b"\2" * 70), (b"\3" * 8,)
)


def numbers(world: World) -> list[tuple[object, ...]]:
    """The framework's claim, brain and table calls, one number for the path claimed first;
    every one noted in order. The loaded model is the one asked for."""
    done: list[tuple[object, ...]] = []
    paths: list[str] = []

    def claim(family: int, path: str) -> int | None:
        done.append(("claim", family, path))
        if family != TIGREX:
            return None
        paths.append(path)
        return OWN_NUMBER if paths[0] == path else None

    def brain(path: str, number: int) -> int:
        done.append(("brain", path, number))
        return number

    def tables(number: int, given: object) -> bool:
        done.append(("tables", number, dict(given.items())))
        return True

    world.stub("own_species_claim", claim)
    world.stub("brain_install", brain)
    world.stub("own_species_tables", tables)
    world.stub("inject_served", lambda _file, _path: True)
    world.stub("entity_alive", lambda ent: ent != 0)
    return done


def module(brought: hit_tables.Brought | None = BROUGHT, brain: bool = True) -> str:
    """The hit module of a port named `zin` over `HOST`."""
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    if brain:
        port_manifest.brain = manifest.Brain(donor=1)
    return hit_tables.lua(port_manifest, HOST, brought=brought)


def block_of(brought: hit_tables.Brought = BROUGHT) -> hit_tables.Block:
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    return hit_tables.plan(port_manifest, HOST, brought=brought)


DEFINE = """
port = require("mhfu_port")
zin = port.define{ name = "zin", species = 75, pac = "zin.bin", inject_dir = "d",
                   replace = { 1 } }
"""


def watched(world: World) -> list[tuple[int, int]]:
    """(address, length) of every write to the game's memory from now on."""
    written: list[tuple[int, int]] = []
    write = world.memory.write

    def note(address: int, data: bytes) -> None:
        written.append((address, len(data)))
        write(address, data)

    world.memory.write = note
    return written


def test_a_port_runs_on_a_number_of_its_own(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(module())
    block = block_of()
    world.stub("quest_has", lambda _quest, _species: True)
    swapped: list[tuple[int, ...]] = []
    world.stub("quest_replace_monster", lambda *args: swapped.append(args) or True)
    world.stub("entities_of_type", lambda number: [ENT] if number == OWN_NUMBER else [])
    world.screen = 17
    written = watched(world)
    world.lua.execute(DEFINE)
    world.fire("on_quest_targets_building", quest=ENT)
    world.lua.execute("ticks(3)")
    path = inject.port_brain_path("zin")
    assert [call[:2] for call in done] == [
        ("claim", TIGREX),
        ("brain", path),
        ("tables", OWN_NUMBER),
    ], "once each, the brain before the tables"
    assert done[1] == ("brain", path, OWN_NUMBER)
    base = done[2][2]["attacks"] - hit_tables.HEADER
    assert done[2][2] == {name: base + offset for name, offset in block.tables.items()}
    for address, what, pieces in block.filled(base):
        data = b"".join(piece for piece, _ in pieces)
        assert world.memory.read(address, len(data)) == data, what
    inside = [
        (base <= at and at + size <= base + block.size) or at == addresses.MAP_PAINT
        for at, size in written
    ]
    outside = [hex(at) for (at, _), ok in zip(written, inside, strict=True) if not ok]
    assert inside and not outside, "the host's tables and overlay are not written"
    hole = base + block.tables["sets"]
    assert not any(hole <= at < hole + 4 * hit_tables.SETS for at, _ in written)
    assert swapped == [(ENT, 1, OWN_NUMBER)]
    assert world.lua.eval("zin.ent") == ENT and world.lua.eval("zin.number") == OWN_NUMBER
    assert world.lua.eval("zin._file") == OWN_NUMBER + addresses.MONSTER_PAC + addresses.ENGINE_SKEW
    assert world.lua.eval("package.loaded.zin_hit.block.data") is None, "the hex is not kept"


def test_only_the_numbers_spawn_is_the_ports(world: World) -> None:
    prepare(world)
    numbers(world)
    world.lua.execute(DEFINE)
    world.fire("on_bigmonster_spawn", ent=ENT, species=TIGREX, slot=1, health=1)
    assert world.lua.eval("zin.ent") == 0
    world.fire("on_bigmonster_spawn", ent=ENT, species=OWN_NUMBER, slot=1, health=1)
    assert world.lua.eval("zin.ent") == ENT


@pytest.mark.parametrize(
    ("species", "other", "why"),
    [
        (75, "a", "the one number is 'a' (d/a.bin)"),
        (1, "", "only a port on the Tigrex"),
        (75, "", "claimed the number"),
    ],
)
def test_without_a_number_there_is_no_port(
    world: World, species: int, other: str, why: str
) -> None:
    prepare(world)
    numbers(world)
    swapped: list[tuple[int, ...]] = []
    world.stub("quest_has", lambda _quest, _species: True)
    world.stub("quest_replace_monster", lambda *args: swapped.append(args) or True)
    world.stub("entities_of_type", lambda _species: [ENT])
    if not other and species == 75:
        world.stub("own_species_claim", lambda _family, _path: None)
    world.lua.globals().other, world.lua.globals().species = other, species
    world.lua.execute(
        """
        port = require("mhfu_port")
        if other ~= "" then
          port.define{ name = other, species = 75, pac = other .. ".bin", inject_dir = "d" }
        end
        for _ = 1, 2 do
          zin = port.define{ name = "zin", species = species, pac = "zin.bin", inject_dir = "d",
                             replace = { 2 } }
        end
        """
    )
    world.fire("on_quest_targets_building", quest=ENT)
    world.lua.execute("ticks(2)")
    (line,) = [line for line in world.log if "no species number" in line]
    assert "[port:zin]" in line and why in line
    assert world.lua.eval("zin.ent") == 0 and not swapped


def test_a_brain_that_does_not_install_keeps_the_port_off(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    world.stub("brain_install", lambda _path, _number: (None, "no such file"))
    world.stub("entities_of_type", lambda _species: [ENT])
    swapped: list[tuple[int, ...]] = []
    world.stub("quest_has", lambda _quest, _species: True)
    world.stub("quest_replace_monster", lambda *args: swapped.append(args) or True)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(module())
    world.lua.execute(DEFINE)
    world.fire("on_quest_targets_building", quest=ENT)
    world.lua.execute("ticks(2)")
    world.fire("on_bigmonster_spawn", ent=ENT, species=OWN_NUMBER, slot=1, health=1)
    (line,) = [line for line in world.log if "no brain, so no port" in line]
    assert "no such file" in line
    assert not [line for line in world.log if "not the one loaded" in line]
    assert world.lua.eval("zin.ent") == 0 and not swapped
    assert [call[0] for call in done] == ["claim"], "no tables for a port that is off"


def test_a_missing_brain_is_recovered_by_the_next_module(world: World, tmp_path: Path) -> None:
    prepare(world)
    numbers(world)
    there: list[bool] = []
    world.stub("brain_install", lambda _path, number: number if there else (None, "no file"))
    status = {"id": -0x6FFFFFFE}
    world.stub("brain_status", lambda _row: world.lua.table_from(status) if there else None)
    world.stub("entities_of_type", lambda _species: [ENT])
    lib = mods_lib(world, tmp_path)
    (lib / "zin_hit.lua").write_text(module())
    world.lua.execute(DEFINE + "ticks(2)")
    assert world.lua.eval("zin.ent") == 0
    there.append(True)
    named = module().replace("return {", "return {\n  brain_id = 0x90000002,")
    reload(world, named)
    world.lua.execute("ticks(1)")
    assert world.lua.eval("zin.ent") == ENT
    assert not [line for line in world.log if "is installed" in line], "the same id"
    reload(world, named.replace("0x90000002", "0x00000011"))
    (line,) = [line for line in world.log if "is installed" in line]
    assert "brain 90000002" in line and "00000011" in line


def test_a_port_without_a_brain_asks_for_none(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(module(brain=False))
    world.lua.execute(DEFINE)
    assert [call[0] for call in done] == ["claim", "tables"]
    assert not [line for line in world.log if "brain" in line]


def test_no_room_for_a_block(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    world.stub("reserve", lambda _name, _size: None)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(module())
    world.screen = 17
    world.lua.execute(DEFINE + "ticks(2)")
    (line,) = [line for line in world.log if "no memory" in line]
    assert "[port:zin]" in line and [call[0] for call in done] == ["claim", "brain"]


def test_hit_reload(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(module())
    world.lua.execute(DEFINE + "ticks(2)")
    base = done[-1][2]["attacks"] - hit_tables.HEADER
    grid = base + block_of().tables["hitzones"]
    second = world.memory.u32(grid + 4)
    assert world.memory.read(second, 70) == b"\2" * 70
    # a redefine finds what is written already: the framework is told again, nothing rewritten
    written = watched(world)
    world.lua.execute(DEFINE + "ticks(2)")
    assert [call[0] for call in done].count("tables") == 2
    assert {at for at, _ in written} <= {addresses.MAP_PAINT}
    changed = replace(BROUGHT, grids=(b"\4" * 70, b"\5" * 70))
    world.lua.execute(f"package.loaded.zin_hit = (function() {module(changed)} end)(); ticks(2)")
    assert world.memory.read(second, 70) == b"\5" * 70, "a re-run module applies"
    given = done[-1][2]["attacks"] - hit_tables.HEADER
    assert [call[0] for call in done].count("tables") == 3 and given == base


def attack(world: World, words: int, sets: int, record: int = 4) -> list[bytes]:
    """An attack as the game resolves it: the record through the word at `words`, its set through
    the table at `sets`, then the volumes to the end."""
    data = world.memory.read(world.memory.u32(words) + record * RECORD, RECORD)
    number = data[addresses.ATTACK_RECORD.VOLUME_SET]
    return walk(world, world.memory.u32(sets + 4 * number))


def walk(world: World, at: int) -> list[bytes]:
    out = []
    for row in range(at, at + 64 * REC, REC):
        data = world.memory.read(row, REC)
        if data[:2] == hitzone.SENTINEL[:2]:
            return out
        out.append(data)
    raise AssertionError(f"no end of set behind 0x{at:08X}")


def donor(volumes: int, hurtboxes: int = 0, sets: int = 1) -> str:
    """`zin`'s module with an attack of the port's own walking `volumes` volumes of its first
    of `sets` sets."""
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    port_manifest.hurtboxes = [manifest.Hurtbox(2, 1.0, 1, 3)] * hurtboxes
    record = bytearray(RECORD)
    record[addresses.ATTACK_RECORD.VOLUME_SET] = hit_tables.SETS
    brought = replace(
        BROUGHT,
        records=(bytes(record),),
        sets=((b"\xbb" * REC,) * volumes,) * sets,
    )
    return hit_tables.lua(port_manifest, HOST, brought=brought)


def reload(world: World, text: str) -> None:
    world.lua.execute(f"package.loaded.zin_hit = (function() {text} end)(); ticks(1)")


def test_a_rebuilt_layout_keeps_what_the_game_holds(world: World, tmp_path: Path) -> None:
    prepare(world)
    done = numbers(world)
    action_list = ENT + int(addresses.ENTITY.ACTION_LIST)
    world.stub("entities_of_type", lambda number: [ENT] if number == OWN_NUMBER else [])
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(donor(3, hurtboxes=3))
    world.screen = 17
    world.lua.execute(DEFINE)
    first = dict(done[-1][2])
    old_sets = [world.memory.u32(first["sets"] + 4 * hit_tables.SETS), first["hurtboxes"]]
    world.memory.write_u32(action_list, first["actions"])
    reserved = list(world._host.reserved.values())
    assert reserved == [2048], "whole KiB"

    for volumes, hurtboxes in ((3, 2), (3, 4), (2, 1)):
        reload(world, donor(volumes, hurtboxes))
        second = dict(done[-1][2])
        assert [second[name] for name in ("attacks", "sets")] == [first["attacks"], first["sets"]]
        assert attack(world, first["attacks"], first["sets"]) == [b"\xbb" * REC] * volumes
        for address in old_sets:
            walk(world, address)
        assert world.memory.u32(action_list) == second["actions"], "a living monster follows"
    assert list(world._host.reserved.values()) == reserved
    assert not [line for line in world.log if "FAILED" in line]


def each_write(world: World, start: int, size: int, check: Callable[[], None]) -> list[int]:
    """The addresses written in the block from now on, `check` run after each one."""
    written: list[int] = []
    write = world.memory.write

    def note(address: int, data: bytes) -> None:
        write(address, data)
        if start <= address < start + size:
            written.append(address)
            check()

    world.memory.write = note
    return written


def held_sets(world: World, tables: dict[str, int]) -> list[int]:
    """The addresses the set words of the port and the hurtbox pointer hold now."""
    at = tables["sets"] + 4 * hit_tables.SETS
    found = [world.memory.u32(at + 4 * number) for number in range(hit_tables.SETS)]
    return [address for address in found if address] + [tables["hurtboxes"]]


@pytest.mark.parametrize(
    "after", [(9, 8, 1), (4, 3, 1), (6, 6, 2)], ids=["longer", "shorter", "a set more"]
)
def test_the_block_reads_whole_after_every_write(
    world: World, tmp_path: Path, after: tuple[int, int, int]
) -> None:
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(donor(6, hurtboxes=6))
    world.screen = 17
    world.lua.execute(DEFINE)
    tables = dict(done[-1][2])
    base = tables["attacks"] - hit_tables.HEADER
    (size,) = world._host.reserved.values()
    old = held_sets(world, tables)
    records = world.memory.u32(tables["attacks"])
    whole = world.memory.read(records, len(b"".join(HOST.attacks.records)) + RECORD)

    def check() -> None:
        for address in old + held_sets(world, tables):
            assert base <= address < base + size
            walk(world, address)
            assert address + REC * (len(walk(world, address)) + 1) <= base + size
        assert world.memory.u32(tables["attacks"]) == records
        assert world.memory.read(records, len(whole)) == whole

    written = each_write(world, base, size, check)
    reload(world, donor(*after))
    assert not [line for line in world.log if "FAILED" in line]
    assert written == sorted(written, reverse=True), "from the highest address down"
    words = held_sets(world, tables)[:-1]  # the unused all lead to one end
    assert written and len(set(words)) == after[2] + 1
    written.clear()
    reload(world, donor(*after))
    assert not written, "the same module again writes nothing"


def test_dropping_the_last_own_attack_keeps_what_the_code_reads(
    world: World, tmp_path: Path
) -> None:
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(donor(2, hurtboxes=1))
    world.screen = 17
    world.lua.execute(DEFINE)
    first = dict(done[-1][2])
    games = struct.pack(f"<{hit_tables.SETS}I", *range(HEAP, HEAP + hit_tables.SETS))
    world.memory.write(first["sets"], games)  # what the framework puts there
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    port_manifest.hurtboxes = [manifest.Hurtbox(2, 1.0, 1, 3)]
    reload(world, hit_tables.lua(port_manifest, HOST))
    second = dict(done[-1][2])
    assert [second[name] for name in ("attacks", "sets")] == [first["attacks"], first["sets"]]
    records = world.memory.u32(first["attacks"])
    held = b"".join(HOST.attacks.records)
    assert world.memory.read(records, len(held)) == held
    assert world.memory.read(first["sets"], len(games)) == games


def test_a_living_monster_gets_the_hosts_actions_back(world: World, tmp_path: Path) -> None:
    prepare(world)
    numbers(world)
    action_list = ENT + int(addresses.ENTITY.ACTION_LIST)
    world.stub("entities_of_type", lambda number: [ENT] if number == OWN_NUMBER else [])
    host = replace(HOST, actions_va=HEAP + 0x13000)
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    rows = hit_tables.lua(port_manifest, host, brought=BROUGHT)
    none = hit_tables.lua(port_manifest, host, brought=replace(BROUGHT, actions=()))
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(rows)
    world.memory.write_u32(action_list, host.actions_va)
    world.screen = 17
    world.lua.execute(DEFINE + "ticks(1)")
    moved = world.memory.u32(action_list)
    assert moved != host.actions_va
    world.lua.execute(DEFINE)  # a redefine: the port still knows the host's list
    for text, leads in ((none, host.actions_va), (rows, moved)):
        world.lua.execute(f"package.loaded.zin_hit = (function() {text} end)()")
        world.lua.execute(DEFINE)
        assert world.memory.u32(action_list) == leads, "led in the defining call"
    reload(world, none)
    assert world.memory.u32(action_list) == host.actions_va
    world.memory.write_u32(action_list, 0x1234)
    reload(world, rows)
    assert world.memory.u32(action_list) == 0x1234, "another list is left"


OTHER = 1
HEAP = int(addresses.NPC_HEAP)
HANDLE, VOLUMES = HEAP + 0x10000, HEAP + 0x10100
ON_OTHER = hit_tables.Host(
    OTHER,
    HURT,
    GRID,
    hit_tables.AttackTables(
        (b"\x11" * RECORD,) * 4, frozenset(range(8)), HANDLE, VOLUMES + 32, VOLUMES
    ),
    ROWS,
    hurtboxes_va=HEAP + 0x11000,
    grids_va=HEAP + 0x12000,
    actions_va=HEAP + 0x13000,
)


def linked(brought: hit_tables.Brought = BROUGHT) -> tuple[str, hit_tables.Block]:
    """The hit module of `zin` in place of species 1, and its block."""
    port_manifest = manifest.loads(manifest_head(name="zin", species=OTHER))
    port_manifest.brain = manifest.Brain(donor=1)
    block = hit_tables.plan(port_manifest, ON_OTHER, brought=brought)
    return hit_tables.lua(port_manifest, ON_OTHER, brought=brought), block


def test_a_port_on_another_host_leads_the_hosts_words_to_its_block(
    world: World, tmp_path: Path
) -> None:
    prepare(world)
    done = numbers(world)
    text, block = linked()
    world.stub("inject_register", lambda _file, _path: True)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(text)
    for link in block.links:
        world.memory.write(link.address, link.holds)
    action_list = ENT + int(addresses.ENTITY.ACTION_LIST)
    world.memory.write_u32(action_list, ON_OTHER.actions_va)
    world.stub("entities_of_type", lambda number: [ENT] if number == OTHER else [])
    world.stub("quest_has", lambda _quest, _species: True)
    swapped: list[tuple[int, ...]] = []
    world.stub("quest_replace_monster", lambda *args: swapped.append(args) or True)
    base = HEAP + 0x20000
    world.stub("reserve", lambda _name, _size: base)
    world.screen = 17
    written = watched(world)
    world.lua.execute(
        'port = require("mhfu_port")\n'
        'zin = port.define{ name = "zin", species = 1, pac = "zin.bin", inject_dir = "d",'
        " replace = { 2 } }"
    )
    world.fire("on_quest_targets_building", quest=ENT)
    world.lua.execute("ticks(3)")
    words = {link.address: base + link.offset for link in block.links}

    def reads() -> dict[int, int]:
        return {address: world.memory.u32(address) for address in words}

    assert reads() == words
    assert [call[0] for call in done] == ["brain"] and done[0][2] == OTHER, "no number claimed"
    assert swapped == [(ENT, 2, OTHER)] and world.lua.eval("zin.number") == OTHER
    assert world.memory.u32(action_list) == base + block.tables["actions"]
    assert any("in place of species 1: a real one becomes the port" in line for line in world.log)
    allowed = {*words, action_list, addresses.MAP_PAINT}
    assert not [
        hex(at) for at, _ in written if at not in allowed and not base <= at < base + block.size
    ]

    def holds() -> None:
        for link in block.links:
            world.memory.write(link.address, link.holds)

    holds()  # a quest loads them afresh
    world.lua.execute("ticks(1)")
    assert reads() == words

    holds()
    first = block.links[0].address
    world.memory.write_u32(first, 0x1234)  # another overlay
    before = reads()
    world.lua.execute("ticks(3)")
    assert reads() == before, "all or none"
    (line,) = [line for line in world.log if "not linked" in line]
    assert f"0x{first:08X} reads 00001234" in line

    holds()
    world.lua.execute("ticks(1)")
    text, smaller = linked(replace(BROUGHT, records=(), sets=()))
    world.lua.execute(f"package.loaded.zin_hit = (function() {text} end)(); ticks(2)")
    dropped = {link.address for link in block.links} - {link.address for link in smaller.links}
    assert dropped
    for link in block.links:
        if link.address in dropped:
            assert world.memory.read(link.address, 4) == link.holds, "given back"
    assert reads() != before


@pytest.mark.parametrize(("grids", "stage"), [(BROUGHT.grids, 1), ((), 0)])
def test_rage_shows_and_hardens(
    world: World, tmp_path: Path, grids: tuple[bytes, ...], stage: int
) -> None:
    prepare(world)
    numbers(world)
    world.stub("entities_of_type", lambda number: [ENT] if number == OWN_NUMBER else [])
    brought = replace(BROUGHT, grids=grids)
    hit = hit_tables.lua(
        manifest.loads(manifest_head(name="zin", species=TIGREX)),
        replace(HOST, grids=()),
        brought=brought,
    )
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(hit)
    world.lua.globals().stage = stage
    world.screen = 17
    world.lua.execute(
        DEFINE
        + """
        zin.enraged = { hitzones = true, meshes = { 2 } }
        local E = mhfu.addr.ENTITY
        local glow, state = ENT + E.MESH_MASK + 2, ENT + E.HITZONE_STATE
        local function look() return mhfu.read_u8(glow), mhfu.read_u8(state) end
        mhfu.write_u8(glow, 1); ticks(1)
        local seen, grid = look(); assert(seen == 0 and grid == 0)
        mhfu.write_u32(ENT + E.FLAGS, 0x8020); ticks(1)
        seen, grid = look(); assert(seen == 1 and grid == stage)
        mhfu.write_u32(ENT + E.FLAGS, 0x8000); ticks(1)
        seen, grid = look(); assert(seen == 0 and grid == 0)
        """
    )


def test_the_port_follows_the_model_the_game_loaded(world: World) -> None:
    numbers(world)
    served = [False]
    world.stub("inject_served", lambda _file, _path: served[0])
    world.stub("em_installed", lambda: True)
    world.stub("em_tip", lambda _pairs: True)
    world.stub("entities_of_type", lambda _species: [ENT])
    world.stub("entity_alive", lambda ent: ent != 0)
    world.lua.execute(
        """
        port = require("mhfu_port")
        thought = 0
        port.mod("m", function(port)
          port.define{ name = "x", species = 75, pac = "x.bin", tip = { { 1, 2 } } }
            :brain(function() thought = thought + 1 end)
        end)
        mhfu_tick(); mhfu_tick()
        """
    )
    assert world.lua.eval("port.ports.x.ent") == world.lua.eval("thought") == 0
    assert world.calls("em_tip") == []
    assert sum("the port stays off" in line for line in world.log) == 1
    served[0] = True
    world.lua.execute("mhfu_tick()")
    assert world.lua.eval("port.ports.x.ent") == ENT and world.lua.eval("thought") == 1
    assert len(world.calls("em_tip")) == 1
    served[0] = False
    world.lua.execute("mhfu_tick()")
    assert world.lua.eval("port.ports.x.ent") == 0 and world.lua.eval("thought") == 1
    assert world.calls("em_tip")[-1] == ({},)


SEAM_CALLS = ("em_clear", "em_moves_clear", "em_tip", "em_look")


def test_a_port_that_goes_off_empties_its_seam(world: World) -> None:
    numbers(world)
    served = ["d/a.bin"]
    world.stub("inject_served", lambda _file, path: path in served)
    world.stub("em_installed", lambda: True)
    for name in ("em_clear", "em_tip", "em_look"):
        world.stub(name, lambda *_args: True)
    world.stub("entities_of_type", lambda _species: [ENT])
    world.lua.execute(
        """
        port = require("mhfu_port")
        port.mod("a", function(port)
          port.define{ name = "a", species = 75, pac = "a.bin", inject_dir = "d",
                       tip = { { 1, 2 } } }
        end)
        mhfu_tick()
        """
    )
    before = {name: len(world.calls(name)) for name in SEAM_CALLS}
    served.clear()
    world.lua.execute("mhfu_tick(); mhfu_tick()")
    assert {name: len(world.calls(name)) - before[name] for name in SEAM_CALLS} == dict.fromkeys(
        SEAM_CALLS, 1
    )
    assert world.calls("em_tip")[-1] == ({},)
    assert world.calls("em_look")[-1] == (None,)


def stand_in(world: World, tmp_path: Path) -> tuple[hit_tables.Block, int, str]:
    """`zin` in place of species 1 with the host's words as loaded: its block, where it is
    reserved, and the module of a rebuild that leaves links out."""
    prepare(world)
    numbers(world)
    text, block = linked()
    smaller, _ = linked(replace(BROUGHT, records=(), sets=()))
    world.stub("inject_register", lambda _file, _path: True)
    world.stub("entities_of_type", lambda number: [ENT] if number == OTHER else [])
    base = HEAP + 0x20000
    world.stub("reserve", lambda _name, _size: base)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(text)
    for link in block.links:
        world.memory.write(link.address, link.holds)
    return block, base, smaller


LINKED_DEFINE = (
    'port = require("mhfu_port")\n'
    'zin = port.define{ name = "zin", species = 1, pac = "zin.bin", inject_dir = "d" }\n'
)


def dropped(block: hit_tables.Block, text: str) -> hit_tables.Link:
    """A link of `block`'s that the module `text` no longer names."""
    return next(link for link in block.links if f"at = 0x{link.address:08X}" not in text)


def test_no_link_is_written_outside_an_area(world: World, tmp_path: Path) -> None:
    block, _, _ = stand_in(world, tmp_path)
    world.screen = Screen.VILLAGE
    world.lua.execute(LINKED_DEFINE + "ticks(3)")
    for link in block.links:
        assert world.memory.read(link.address, 4) == link.holds


def test_words_that_lead_there_already_do_not_hold_up_the_rest(
    world: World, tmp_path: Path
) -> None:
    block, base, _ = stand_in(world, tmp_path)
    first = block.links[0]
    world.memory.write_u32(first.address, base + first.offset)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    for link in block.links:
        assert world.memory.u32(link.address) == base + link.offset, link.what
    assert not [line for line in world.log if "not linked" in line]


def test_a_dropped_links_word_is_given_back_after_a_redefine(world: World, tmp_path: Path) -> None:
    block, _, smaller = stand_in(world, tmp_path)
    link = dropped(block, smaller)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    reload(world, smaller)
    assert world.memory.read(link.address, 4) == link.holds


def test_a_dropped_links_word_that_leads_elsewhere_is_left(world: World, tmp_path: Path) -> None:
    block, _, smaller = stand_in(world, tmp_path)
    link = dropped(block, smaller)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    world.memory.write_u32(link.address, 0x1234)
    reload(world, smaller)
    assert world.memory.u32(link.address) == 0x1234


def test_a_port_that_loses_its_number_is_taken_off(world: World, tmp_path: Path) -> None:
    prepare(world)
    numbers(world)
    world.stub("entities_of_type", lambda number: [ENT] if number == OWN_NUMBER else [])
    text = module(brain=False).replace("return {", "return {\n  links = nil,")
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(text)
    world.screen = 17
    define = DEFINE.replace("replace = { 1 } }", "enraged = { meshes = { 0 } } }")
    world.lua.execute(define + "ticks(2)")
    assert world.lua.eval("zin.ent") == ENT
    world.lua.execute(define.replace("zin.bin", "other.bin") + "ticks(3)")
    assert world.lua.eval("zin.number") is None and world.lua.eval("zin.ent") == 0
    assert not [line for line in world.log if "error" in line.lower()]


def test_a_stand_in_registers_its_model_once(world: World, tmp_path: Path) -> None:
    stand_in(world, tmp_path)
    asked: list[object] = []
    world.stub("inject_register", lambda _file, path: bool(asked.append(path)) or True)
    world.lua.execute(LINKED_DEFINE + LINKED_DEFINE)
    assert len(asked) == 1


def test_a_stand_in_that_cannot_register_swaps_nothing(world: World, tmp_path: Path) -> None:
    stand_in(world, tmp_path)
    swapped: list[object] = []
    world.stub("inject_register", lambda _file, _path: False)
    world.stub("quest_replace_monster", lambda *args: bool(swapped.append(args)) or True)
    world.stub("quest_has", lambda _quest, _victim: True)
    define = LINKED_DEFINE.replace("inject_dir", "replace = { 2 }, inject_dir")
    world.lua.execute(define)
    world.fire("on_quest_targets_building", quest=0x1000)
    world.lua.execute("ticks(1)")
    assert not swapped
    assert [line for line in world.log if "inject_register FAILED" in line]


def test_the_rage_grid_waits_for_the_links(world: World, tmp_path: Path) -> None:
    block, base, _ = stand_in(world, tmp_path)
    world.stub("entities_of_type", lambda number: [ENT] if number == OTHER else [])
    link = block.links[0]
    world.memory.write_u32(link.address, 0x1234)
    state = ENT + int(addresses.ENTITY.HITZONE_STATE)
    world.memory.write_u32(ENT + int(addresses.ENTITY.FLAGS), 0x8020)
    world.lua.execute(LINKED_DEFINE + "zin.enraged = { hitzones = true }\nticks(2)")
    assert world.memory.u8(state) == 0
    world.memory.write(link.address, link.holds)
    world.lua.execute("ticks(1)")
    assert world.memory.u8(state) == 1
    assert world.memory.u32(link.address) == base + link.offset


MOD = (
    'port = require("mhfu_port")\n'
    'port.mod("m", function(port)\n'
    '  zin = port.define{ name = "zin", species = 1, pac = "zin.bin", inject_dir = "d" }\n'
    "  finished = (finished or 0) + 1\n"
    "end)\n"
)


def led(world: World, block: hit_tables.Block, base: int) -> list[str]:
    return [
        link.what for link in block.links if world.memory.u32(link.address) == base + link.offset
    ]


def another_overlay(world: World, block: hit_tables.Block) -> None:
    """A quest without the host: what lies where its words were is code."""
    world.stub("entities_of_type", lambda _number: [])
    world.stub("entity_alive", lambda _ent: False)
    for link in block.links:
        world.memory.write_u32(link.address, 0x27BDFFE0)


def test_no_word_is_led_for_a_refused_model(world: World, tmp_path: Path) -> None:
    block, base, _ = stand_in(world, tmp_path)
    world.stub("inject_served", lambda _file, _path: False)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(2)")
    world.lua.execute(LINKED_DEFINE + "ticks(2)")  # a redefine leads none either
    assert world.lua.eval("zin.ent") == 0 and not led(world, block, base)


def test_a_library_reload_in_a_quest_of_another_host_sets_up_the_mod(
    world: World, tmp_path: Path
) -> None:
    block, _, _ = stand_in(world, tmp_path)
    world.screen = 17
    world.lua.execute(MOD + "ticks(1)")
    another_overlay(world, block)
    assert world.reload(LIBRARY)
    world.lua.execute("ticks(1)")
    assert world.lua.eval("finished") == 2
    assert not [line for line in world.log if "FAILED" in line]


def test_a_module_re_run_in_a_quest_of_another_host_says_nothing(
    world: World, tmp_path: Path
) -> None:
    block, _, _ = stand_in(world, tmp_path)
    world.screen = 17
    world.lua.execute(MOD + "ticks(1)")
    another_overlay(world, block)
    world.lua.execute("ticks(1)")
    reload(world, linked()[0])
    assert not [line for line in world.log if "not linked" in line]


def test_a_block_that_grew_past_its_room_leaves_the_last_one_led(
    world: World, tmp_path: Path
) -> None:
    block, base, _ = stand_in(world, tmp_path)
    world.screen = 17
    world.lua.execute(MOD + "ticks(1)")
    world.stub("reserve", lambda _name, _size: None)
    reload(world, linked(replace(BROUGHT, records=BROUGHT.records * 2))[0])
    assert [line for line in world.log if "the old ones stay" in line]
    for link in block.links:  # the next quest loads the host's words afresh
        world.memory.write(link.address, link.holds)
    world.lua.execute("ticks(1)")
    assert len(led(world, block, base)) == len(block.links)


def test_a_block_that_shrank_still_knows_its_own_words(world: World, tmp_path: Path) -> None:
    """The room is the largest reserved: a word into the longer block is not another's."""
    stand_in(world, tmp_path)
    long, block = linked(replace(BROUGHT, records=BROUGHT.records * 40))
    short, smaller = linked()
    assert block.size > 1024 >= smaller.size or block.size // 1024 > smaller.size // 1024
    for link in block.links:
        world.memory.write(link.address, link.holds)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(long)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    base = HEAP + 0x20000
    assert len(led(world, block, base)) == len(block.links)
    assert world.reload(LIBRARY)
    world.lua.execute(LINKED_DEFINE)
    reload(world, short)
    assert len(led(world, smaller, base)) == len(smaller.links)
    assert not [line for line in world.log if "not linked" in line]


def test_a_module_without_tables_says_the_old_ones_stay(world: World, tmp_path: Path) -> None:
    prepare(world)
    numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(donor(2))
    world.screen = 17
    world.lua.execute(DEFINE)
    bare = manifest.loads(manifest_head(name="zin", species=TIGREX))
    reload(world, hit_tables.lua(bare, None))
    assert [line for line in world.log if "brings no hit tables" in line]


def test_a_brain_that_cannot_be_staged_leaves_the_old_one_and_the_port(
    world: World, tmp_path: Path
) -> None:
    prepare(world)
    numbers(world)
    staged = [True]
    world.stub(
        "brain_install", lambda _path, number: number if staged[0] else (None, "no room left")
    )
    world.stub("brain_status", lambda _row: world.lua.table_from({"id": 0x11}))
    world.stub("entities_of_type", lambda _species: [ENT])
    named = module().replace("return {", "return {\n  brain_id = 0x11,")
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(named)
    world.screen = 17
    world.lua.execute(DEFINE + "ticks(2)")
    staged[0] = False
    reload(world, named.replace("0x11,", "0x12,"))
    assert world.lua.eval("zin.ent") == ENT
    assert [line for line in world.log if "the old one stays: no room left" in line]
    assert not [line for line in world.log if "is installed" in line or "no brain" in line]


def attack_record(number: int, power: int) -> bytes:
    raw = bytearray(RECORD)
    raw[0] = 1
    raw[addresses.ATTACK_RECORD.POWER] = power
    raw[addresses.ATTACK_RECORD.VOLUME_SET] = number
    return bytes(raw)


def authored(sets: int, grid: bool = False, attacks: int = 0) -> manifest.Manifest:
    """`zin` with `sets` sets of its own, the last `attacks` each walked by an attack."""
    port_manifest = manifest.loads(manifest_head(name="zin", species=TIGREX))
    port_manifest.hurtboxes = [manifest.Hurtbox(2, 1.0, 1, 3)] * 3
    if grid:
        port_manifest.hitzones = [manifest.HitzoneState("normal", [[35] * 10] * 7)]
    port_manifest.hitboxes = [manifest.Hitbox(9, 130.0, index) for index in range(sets)]
    port_manifest.attacks = [
        manifest.Attack(index, volume=sets - 1 - index) for index in range(attacks)
    ]
    return port_manifest


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (authored(2), authored(2, grid=True)),
        (authored(2, grid=True), authored(2)),
        (authored(18), authored(16)),
        (authored(10), authored(17)),
        (authored(2, attacks=1), authored(3, attacks=2)),
    ],
    ids=["a first grid", "the grid gone", "18 -> 16 sets", "10 -> 17 sets", "a set and attack"],
)
def test_every_attack_reads_whole_after_every_write(
    world: World, tmp_path: Path, before: manifest.Manifest, after: manifest.Manifest
) -> None:
    """Each of the game's attacks: its record as it was or as it will be, its set at an end."""
    records = tuple(attack_record(number % hit_tables.SETS, 40 + number) for number in range(107))
    host = replace(
        HOST, attacks=hit_tables.AttackTables(records, frozenset(range(hit_tables.SETS)))
    )
    prepare(world)
    done = numbers(world)
    (mods_lib(world, tmp_path) / "zin_hit.lua").write_text(hit_tables.lua(before, host))
    world.screen = 17
    world.lua.execute(DEFINE)
    tables = dict(done[-1][2])
    base = tables["attacks"] - hit_tables.HEADER
    (size,) = world._host.reserved.values()
    games = HEAP + 0x40000
    for number in range(hit_tables.SETS):  # the framework's copy of the game's set words
        world.memory.write(games + REC * number, hitzone.SENTINEL)
        world.memory.write_u32(tables["sets"] + 4 * number, games + REC * number)

    def read() -> list[bytes]:
        at = world.memory.u32(tables["attacks"])
        return [world.memory.read(at + RECORD * number, RECORD) for number in range(107)]

    held = [read()]

    def check() -> None:
        for number, record in enumerate(read()):
            assert record in [layout[number] for layout in held], f"attack {number}"
            volume_set = record[addresses.ATTACK_RECORD.VOLUME_SET]
            address = world.memory.u32(tables["sets"] + 4 * volume_set)
            if address < games or address >= games + REC * hit_tables.SETS:
                assert base <= address < base + size, f"attack {number}: set {volume_set}"
                walk(world, address)

    start = world.memory.read(base, size)
    reload(world, hit_tables.lua(after, host))
    held.append(read())
    world.memory.write(base, start)
    written = each_write(world, base, size, check)
    reload(world, hit_tables.lua(after, host))
    assert written and not [line for line in world.log if "FAILED" in line]


def test_a_redefine_outside_an_area_leads_no_word(world: World, tmp_path: Path) -> None:
    block, base, _ = stand_in(world, tmp_path)
    world.screen = 17
    world.lua.execute(LINKED_DEFINE + "ticks(1)")
    for link in block.links:
        world.memory.write(link.address, link.holds)
    world.screen = Screen.VILLAGE
    world.lua.execute(LINKED_DEFINE)
    assert world.lua.eval("zin.ent") != 0 and not led(world, block, base)


@pytest.mark.parametrize(
    ("replaces", "said"),
    [([], "nothing: mhfu-port inject FILE --replace NAME"), ([77, 75], "em 77, 75")],
)
def test_the_generated_mod_defines_the_port_and_says_who_gives_way(
    world: World, replaces: list[int], said: str
) -> None:
    prepare(world)
    numbers(world)
    world.lua.execute(inject.port_mod("zin", "zin.bin", 75, replaces))
    world.lua.execute(inject.port_mod("zin", "zin.bin", 75, replaces))
    world.lua.execute("mhfu_tick()")
    assert list(world.lua.eval('require("mhfu_port").ports.zin.replace').values()) == replaces
    assert [line for line in world.log if "replaces" in line] == [f"[port:zin] replaces {said}"]
