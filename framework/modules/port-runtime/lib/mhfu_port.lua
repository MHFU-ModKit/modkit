-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- mhfu_port: the ported-monster runtime. It loads a port's assets into a quest and drives the
-- monster so that the move it executes and the clip on screen are the same thing.
--
-- A big monster runs on two channels: the executor's action id picks the CLIP, the behaviour pair
-- (ENTITY.MAIN_STATE, SUB_STATE) picks the MOVE, whose handler owns hitbox and damage. A port's
-- clips sit in the executor entries its manifest gives them (<name>_clips.lua, port.layout), not by
-- meaning, so a port declares which clip each move shows
--
--   moves = { charge = { main = 3, sub = 6, clip = "charge" } }
--
-- and the clip paints the pair whenever the engine enters it. A move with an executor `entry` and
-- no pair is the port's own: port:move("stamp") plays it through the framework's move player
-- (mhfu.em_move). A port's moves and rules default to its manifest's,
-- from <name>_moves.lua (port.behaviour), whose `vars` and `signals` name the monster's board:
-- port:var("kills") reads a counter the rules change, port:fire("rage") raises a signal.
-- port:enrage() and port:calm() start and end the monster's rage through the engine's own levers,
-- and the module's `sever_below` (an HP percent) and `natural_rage = false` set the tail cut's
-- gate and keep the species' anger from starting rage.
--
-- A mod requires the library at its top level and registers a setup function, which runs at once
-- and again after a library reload; registering the same name again replaces it:
--
--   require("mhfu_port").mod("my_mod", function(port)
--     local m = port.define{ ... }
--     m:brain(function(s) ... end)
--   end)
--
-- The library owns the one global mhfu_tick; a mod never defines it and uses m:brain(fn). The
-- tick is 2 Hz (every 5th pass of lua_host's 10 Hz worker; the executor hook fires only on a new
-- dispatch, ~0.5/s), so a brain's thresholds absorb 500 ms of travel, ~650 units in a charge.
--
-- More: framework/README.md (Lua mods); a port's clips and moves: ports/README.md.

if (mhfu.api_version or 0) < 25 then
  error("mhfu_port needs mhfu.api_version >= 25, this framework has "
        .. tostring(mhfu.api_version or 0))
end

local port = package.loaded.mhfu_port or {}
port.ports = {}               -- name -> port handle, rebuilt on a library reload
port._mods = port._mods or {} -- name -> setup fn, kept so a library reload rebuilds port.ports
port._once = port._once or {} -- side effects that happen once per boot
-- by port name, what the game holds of its block: kept over a redefine and a library reload
port._led = port._led or {}

-- ------------------------------------------------------------- offsets
-- Named here so a brain never needs a raw offset.
local ENTITY_OFFSETS = mhfu.addr.ENTITY
local OFF_POS       = ENTITY_OFFSETS.POSITION
local OFF_MAIN      = ENTITY_OFFSETS.MAIN_STATE
local OFF_SUB       = ENTITY_OFFSETS.SUB_STATE
local OFF_PHASE     = ENTITY_OFFSETS.PHASE          -- per-action phase cursor, 3 bytes
local OFF_SECTION   = ENTITY_OFFSETS.SECTION
local OFF_ACTIONS   = ENTITY_OFFSETS.ACTION_LIST
local OFF_HP        = ENTITY_OFFSETS.HP             -- current HP; MAX_HP is only the clamp
local OFF_MAX_HP    = ENTITY_OFFSETS.MAX_HP
local OFF_HZ_STATE  = ENTITY_OFFSETS.HITZONE_STATE
local OFF_FLAGS     = ENTITY_OFFSETS.FLAGS          -- 0x8000 visible, 0x20 enraged
local OFF_MESH_MASK = ENTITY_OFFSETS.MESH_MASK      -- a byte per mesh, 0 leaves it undrawn
-- who the monster has committed to, not whether it has noticed anyone (see port_state)
local OFF_TARGET    = ENTITY_OFFSETS.TARGET
local OFF_ACQUIRED  = ENTITY_OFFSETS.TARGET_ACQUIRED
-- The player's world position is the combat entity's transform row; mhfu.player_pos() reads the
-- camera eye.
local PLAYER_ENT  = mhfu.addr.PLAYER_ENTITY
local PLAYER_XYZ  = ENTITY_OFFSETS.TRANSLATION

-- ------------------------------------------------------------- floats
-- Use mhfu.read_f32/write_f32. The hand decoder scripts copy, `if u >= 0x80000000 then sign =
-- -1.0 ...`, is always true where lua_Integer is 32 bits (the PSP) and returns a clean sign flip:
-- invisible in a distance, a teleport to the mirror image once a position is written back. This
-- is the fixed form, kept only for the spawn cross-check.
local function u32_to_float(u)
  local sign = ((u & 0x80000000) ~= 0) and -1.0 or 1.0
  local exponent, mantissa = (u >> 23) & 0xFF, u & 0x7FFFFF
  if exponent == 0   then return sign * mantissa * (2.0 ^ -149) end
  if exponent == 255 then return sign * math.huge end
  return sign * (1.0 + mantissa * (2.0 ^ -23)) * (2.0 ^ (exponent - 127))
end
local function read_float(address) return mhfu.read_f32(address) end

-- math.atan2 is the pre-5.3 spelling
---@diagnostic disable-next-line: deprecated
local atan2 = math.atan2 or math.atan

-- ------------------------------------------------------------- logging
-- mhfu.log takes one string (extra args vanish). Lines queue here and only the tick writes them:
-- lines logged at load or from an event callback go missing from framework.log. The queue lives
-- on port, so handlers registered before a library reload still reach it.
port._pend = port._pend or {}
local PEND = port._pend
local function log(template, ...)
  PEND[#PEND + 1] = (select("#", ...) == 0) and template or string.format(template, ...)
end
port.log = log

local function drain()
  local count = #PEND
  for index = 1, count do mhfu.log(PEND[index]); PEND[index] = nil end
end

-- ------------------------------------------------------------- native seams
-- em_vhook's seams, live once it has latched the monster's vtable (mhfu.em_installed()): own moves
-- (mhfu.em_play), a move's `claim`, entered in place of the host brain's pairs in its set
-- (mhfu.em_substitute: the host decides when, the port what), and port:rule{}, a 30 Hz trigger with
-- no Lua in the loop (mhfu.em_rule). The latch happens on the spawn event that binds port.ent, so
-- claims and rules go in on the first tick after it (_arm_native).
local EM_ANY       = mhfu.EM_ANY or 0xFE
local EM_UNLIMITED = mhfu.EM_UNLIMITED or -1
local MAX_SUBS     = 4
local MAX_RULES    = mhfu.addr.EM_CFG.RULES_COUNT     -- rules the seam holds
local MAX_OWN      = mhfu.addr.EM_MOVES.MOVES_COUNT  -- own moves the framework's registry holds
local MAX_CONDS    = mhfu.addr.EM_RULE.CONDS_COUNT    -- conditions and effects a rule holds
local MAX_EFFECTS  = mhfu.addr.EM_RULE.EFFECTS_COUNT
local MAX_SIGNALS  = mhfu.addr.EM_BOARD.SIGNALS_COUNT -- the board's signals

local function native_ready()
  return mhfu.em_installed ~= nil and mhfu.em_installed() == true
end
port.native_ready = native_ready

--- A move's `claim` as a main-state bitmask + sub: `{ main = 1 }`, `{ main = {0, 1} }`,
--- `{ main = 1, sub = 7 }`. Returns mask, sub (EM_ANY when none).
local function claim_of(move)
  local claim = move.claim
  if claim == nil then return nil end
  if type(claim) == "number" then claim = { main = claim } end
  local mains = claim.main
  if type(mains) == "number" then mains = { mains } end
  local mask = 0
  for _, main in ipairs(mains or {}) do mask = mask | (1 << main) end
  if mask == 0 then return nil end
  return mask, claim.sub or EM_ANY
end

-- ------------------------------------------------------------- Port handle
local Port = {}
Port.__index = Port
local install   -- below, beside the hit tables

-- What a redefine keeps: the spawn event that bound `ent` will not fire again (ent = 0 would stop
-- the brain).
local KEEP = { "ent", "_in_seam" }

--- A port's clips, name -> executor entry, from mods/lib/<name>_clips.lua: `mhfu-port inject`
--- generates it from the manifest with the PAC, so the two agree. Empty, logged once, without it.
function port.layout(name)
  local ok, loaded = pcall(require, name .. "_clips")
  if ok and type(loaded) == "table" then return loaded end
  if not port._once["layout:" .. name] then
    port._once["layout:" .. name] = true
    log("[port:%s] no clip layout, so no clip names (mhfu-port inject writes %s_clips.lua): %s",
        name, name, tostring(loaded))
  end
  return {}
end

--- A port's moves and rules from mods/lib/<name>_moves.lua, which `mhfu-port inject` generates
--- from the manifest with the clips module: { moves = {...}, combos = { {k, first, then}, ... },
--- rules = {...}, vars = {name = index}, signals = {name = index}, sever_below = pct,
--- natural_rage = false, fatigue = {...}, charge = {...} }. Empty, logged once, without it.
function port.behaviour(name)
  local ok, loaded = pcall(require, name .. "_moves")
  if ok and type(loaded) == "table" then return loaded end
  if not port._once["behaviour:" .. name] then
    port._once["behaviour:" .. name] = true
    log("[port:%s] no moves module, so no moves or rules from the manifest (mhfu-port inject "
        .. "writes %s_moves.lua): %s", name, name, tostring(loaded))
  end
  return {}
end

--- An own move: an executor entry the move player plays, with no host pair.
local function is_own(move) return move ~= nil and move.main == nil and move.entry ~= nil end
port.is_own = is_own

--- The table a moves module packed into `text` (mhfu_port.moves.packed): a Lua literal without
--- spaces or quotes, `@n` the n-th string of `shared`.
local function unpacked(text, shared)
  local position = 1
  local function value()
    if text:byte(position) ~= 123 then   -- not "{"
      local word, after = text:match("^([^,{}]+)()", position)
      position = after
      if word == "true" or word == "false" then return word == "true" end
      return shared[tonumber(word:match("^@(%d+)$"))] or tonumber(word) or word
    end
    local out = {}
    position = position + 1
    while text:byte(position) ~= 125 do  -- "}"
      local key, after = text:match("^(%a[%w_]*)=()", position)
      position = after or position
      out[key or #out + 1] = value()
      if text:byte(position) == 44 then position = position + 1 end   -- ","
    end
    position = position + 1
    return out
  end
  return value()
end

--- Declare a ported monster.
--
--   name    identifier, also the hot-reload key
--   species host species id whose code the port runs (mhfu.MON_TIGREX)
--   pac     ported PAC filename under the framework's inject/ directory. With it the port on a
--           Tigrex gets a species number of its own (mhfu.own_species_claim, port.number): its
--           model, brain and hit tables are that number's and the host is left as it is. On any
--           other host (its module has `links`) it stands in for the species: port.number is the
--           host's. Without a number, and while the game has another model loaded (refused,
--           unreadable), it attaches nothing. Without `pac` the port only steers the host species
--   replace list of quest monster ids to swap for the port; `mhfu-port inject --replace` writes it
--   clips   name -> executor a1, the port's own animation vocabulary; by default every clip of
--           its source, from the module `mhfu-port inject` writes (port.layout)
--   moves   name -> { main, sub, clip }: which of the port's clips is shown while the engine runs
--           that host behaviour, for `latch` executor dispatches (1). `claim = { main = 1 }` (or
--           `{ main = {0, 1}, sub = 7 }`) enters this move in place of every host-brain pair in that set, so a port with one
--           attack rides the host's whole attack timing. A move with `entry` and no `main` is
--           an own move (port:move) and takes the registry slot of its `slot` (the manifest's
--           module numbers its own moves, which the brain splice's `enter` names), else the
--           first free one by name. Its `steer` goes to the move player as it is (mhfu.MoveSteer:
--           turn, rate, `window = { from, to }` the clip frames a turn keeps to or a fixed turn
--           spreads across, `travel` the move's own travel by code, `code_turn` its own yaw's
--           curve, `lunge` toward the target, `extras` more turns, `speeds` the clip's); its `blend`
--           is the AI frames the clip blends in, `lead` what it moves by meanwhile, `near` where
--           a near target ends it (mhfu.MoveNear), `after_right` the move that follows in place of
--           `after` with the target to its right, `after_ahead` with it within `ahead` (1/256 of a
--           turn) of straight ahead, `hand` how that one blends in (mhfu.OwnMove).
--           Default: the manifest's (port.behaviour)
--   combos  { {k, first, then, then_right, then_ahead, ahead}, ... }: the brain splice's
--           `enter 17 k 0` plays own move `first` on the hub ("": none), then `then` in place, or
--           the one of the last two the target's place calls for, as above (mhfu.em_combo); moves
--           by name, registered after the moves; default: the manifest's
--   rules   port:rule{} specs installed with the port; default: the manifest's
--   vars, signals  name -> index of the board's counters and signals (port:var, port:fire); default:
--           the manifest's
--   sever_below  an HP percent: the tail cuts only below it, -1: never (mhfu.em_sever_gate);
--           default: the manifest's; -1 for a rig without a tail tip
--   natural_rage false keeps the species' anger from starting rage (mhfu.em_natural_rage); default:
--           the manifest's, true
--   tip     { {joint, carrier}, ... }: the tail tip's joints follow the carriers until the tail
--           drops (mhfu.em_tip); default: the manifest's
--   enraged { hitzones, meshes }: while enraged he is hit by his second damage grid and these
--           meshes are drawn, else by the first and they are not; default: the module's, none
--   own_projectiles    the port's own projectile kinds (mhfu_port.projectiles.module)
--   projectile_meshes  { {kind, mesh}, ... }: the mesh of the effect model each projectile kind
--           flies as, for every monster of the quest; default: the manifest's, none
--   look    { joints, clips }: the neck turns toward the target in those clips (mhfu.em_look);
--           default: the manifest's, none
--   fatigue a stamina for the monster, charged per pair it enters and own move it starts, shown to
--           the AI script as gauge A low (mhfu.em_fatigue, mhfu.Fatigue); `own` keys are slots or
--           own move names; default: the manifest's, none
--   charge  a gauge, a charged state and a cooldown for the monster, answered to the AI script's
--           switch_query (mhfu.em_charge, mhfu.Charge): `ups` keys and `transform` are slots or
--           own move names; default: the manifest's, none
--
-- Returns a port handle. Safe to call again (hot reload): the injector is armed once per boot.
function port.define(spec)
  local previous = port.ports[spec.name]
  -- the moves first: compiling them takes the most of the VM's memory, and one piece of it
  local made = (spec.moves == nil or spec.rules == nil) and port.behaviour(spec.name) or {}
  port.hit_tables(spec.name)
  local path = spec.pac and (spec.inject_dir or "ms0:/PSP/PLUGINS/mhfu_framework/inject")
               .. "/" .. spec.pac
  local plan = package.loaded[spec.name .. "_hit"]
  local number, unregistered = spec.species, nil
  if path and type(plan) == "table" and plan.links then
    unregistered = not port._stand_in(spec.name, spec.species, path)
    if unregistered then number = nil end
  elseif path then
    number = port._claim(spec.name, spec.species, path)
  end
  local self = setmetatable({
    name    = spec.name,
    species = spec.species,
    clips   = spec.clips or port.layout(spec.name),
    moves   = spec.moves or made.moves or {},
    combos  = spec.combos or made.combos or {},
    _shared = made.shared or {},   -- the strings the moves' `body` names
    tip     = spec.tip or made.tip,
    look    = spec.look or made.look,
    enraged = spec.enraged or made.enraged,
    projectile_meshes = spec.projectile_meshes or made.projectile_meshes or {},
    own_projectiles = spec.own_projectiles or made.own_projectiles,
    fatigue = spec.fatigue or made.fatigue,
    charge  = spec.charge or made.charge,
    _vars   = spec.vars or made.vars or {},          -- board counter name -> index
    _signals = spec.signals or made.signals or {},   -- board signal name -> index
    _sever_below = spec.sever_below or made.sever_below,   -- the tail cuts only below this HP percent
    _natural_rage = spec.natural_rage ~= false and made.natural_rage ~= false,
    number  = number,   -- the species number of its monsters; nil while it has none
    replace = spec.replace or {},
    _file   = path and number and mhfu.addr.MONSTER_PAC + mhfu.addr.ENGINE_SKEW + number,
    _path   = path,
    ent     = 0,
    clip    = nil,      -- currently latched executor a1, nil = hands off
    _brain  = nil,
    _by_pair = {},      -- main*256+sub -> move name, for pairs the ENGINE enters
    _rules  = {},       -- Port:rule{} declarations, installed by _arm_native
    _native_armed = false,
    own     = nil,      -- the own move the move player plays
    _slot   = {},       -- own move name -> its slot in the framework's registry
    _own_at = {},       -- slot (from 0) -> own move name
    -- the moves module the moves or rules came from: a re-run of it (a new build deployed while
    -- the game runs) redefines the port (relink_changed)
    _made   = (spec.moves == nil or spec.rules == nil) and package.loaded[spec.name .. "_moves"]
              or nil,
  }, Port)
  if previous then for _, field in ipairs(KEEP) do self[field] = previous[field] end end
  -- declared pairs the engine enters on its own get the port's clip too (the action hook paints
  -- them), so the mapping holds whoever picked the move; first name wins for a pair declared twice
  local names = {}
  for name in pairs(self.moves) do names[#names + 1] = name end
  table.sort(names)
  local free = {}   -- own moves without a slot, by name
  for _, name in ipairs(names) do
    local move = self.moves[name]
    if is_own(move) then
      if move.slot == nil then free[#free + 1] = name else self:_seat(name, move.slot) end
    elseif move.main then
      local pair_key = move.main * 256 + (move.sub or 0)
      if self._by_pair[pair_key] == nil then self._by_pair[pair_key] = name end
    end
  end
  local slot_index = 0
  for _, name in ipairs(free) do
    while self._own_at[slot_index] ~= nil do slot_index = slot_index + 1 end
    self:_seat(name, slot_index)
  end
  for _, rule_spec in ipairs(spec.rules or made.rules or {}) do self:rule(rule_spec) end

  local victims = #self.replace == 0
    and "nothing: install it with --replace NAME" or "em " .. table.concat(self.replace, ", ")
  -- a port that stands in for its host has said what becomes it
  if number and (#self.replace > 0 or number ~= spec.species)
      and port._once["replaces:" .. spec.name] ~= victims then
    port._once["replaces:" .. spec.name] = victims
    log("[port:%s] replaces %s", spec.name, victims)
  end
  port.ports[spec.name] = self
  install(self)
  return self
end

--- The host's model file for a port that stands in for it; whether it is registered.
function port._stand_in(name, species, path)
  local registered = port._once["inject:" .. name]
  if not registered or registered.path ~= path then
    local file = mhfu.addr.MONSTER_PAC + mhfu.addr.ENGINE_SKEW + species
    registered = { path = path, ok = mhfu.inject_register(file, path) }
    port._once["inject:" .. name] = registered
    log("[port:%s] every em %d becomes %s", name, species, name)
    if not registered.ok then log("[port:%s] inject_register FAILED '%s'", name, path) end
  end
  return registered.ok
end

--- The species number for the port's model, or nil, logged once with why.
function port._claim(name, family, path)
  local number = mhfu.own_species_claim(family, path)
  local holder = port._once.number
  if number then
    if not holder then log("[port:%s] number 0x%02X, '%s'", name, number, path) end
    port._once.number = { name = name, path = path }
    return number
  end
  if port._once["number:" .. name] then return nil end
  port._once["number:" .. name] = true
  local why = "the game's code is not the one the framework knows, or a mod claimed the number"
  if family ~= mhfu.MON_TIGREX then
    why = "only a port on the Tigrex can have a number of its own"
  elseif holder and holder.path ~= path then
    why = string.format("the one number is '%s' (%s) until the game restarts", holder.name,
                        holder.path)
  end
  log("[port:%s] no species number, so no port: %s", name, why)
end

--- Put own move `name` in registry slot `k`, unless it is outside the registry or taken.
function Port:_seat(name, slot)
  if math.type(slot) ~= "integer" or slot < 0 or slot >= MAX_OWN or self._own_at[slot] ~= nil then
    log("[port:%s] own move '%s' ignored: no free slot %s (the framework holds %d)",
        self.name, name, tostring(slot), MAX_OWN)
    return
  end
  self._slot[name], self._own_at[slot] = slot, name
end

--- Register the per-tick brain. `fn(state)` where state carries the monster,
--- the player, the distance between them and the live behaviour pair.
function Port:brain(callback) self._brain = callback; return self end

--- Play own move `name` (a move with `entry` and no pair) through the framework's move player:
--- it starts at the monster's next AI frame, its clip on every body part, its attacks and steer
--- as declared, and its `after` follows in C when it ends on its clip, its length or a wall.
--- Asked while the monster's notice runs (mhfu.monster_state), it waits for combat unless
--- `opts.force`. False while the seam is not live; false,
--- "stale" when `opts.build` (not 0) is not the build of the moves module the port runs.
function Port:move(name, opts)
  local want = opts ~= nil and opts.build or 0
  if want ~= 0 and not (self._made and self._made.build == want) then return false, "stale" end
  local move = self.moves[name]
  if not is_own(move) then
    log("[port:%s] move('%s'): not an own move", self.name, tostring(name))
    return false
  end
  if self.ent == 0 then return false end
  if not native_ready() or mhfu.em_play == nil then
    if not port._once["own:" .. self.name] then
      port._once["own:" .. self.name] = true
      log("[port:%s] own moves need the em_vhook seam, which is not live", self.name)
    end
    return false
  end
  if not self._native_armed then self:_arm_native() end
  local slot = self._slot[name]
  if slot == nil or not mhfu.em_play(self.ent, slot, opts ~= nil and opts.force == true) then
    log("[port:%s] move('%s') refused (slot %s)", self.name, name, tostring(slot))
    return false
  end
  -- the move player's own dispatch passes the executor hook: nothing may be latched over it
  self.clip, self._clip_uses = nil, 0
  self.own = name
  return true
end

--- The own move the move player is playing, or nil.
function Port:own_playing()
  if mhfu.em_playing == nil then return nil end
  local slot = mhfu.em_playing()
  return slot >= 0 and self._own_at[slot] or nil
end

--- Latch a clip on the animation channel alone, with no behaviour write: the instrument for asking
--- which clip is in slot N of this build and whether it plays. It lands on the next executor
--- dispatch (a new action, ~0.5/s); `uses` defaults to 1, as overriding each dispatch of a move
--- restarts its clip. Not for shipping mods: a clip with no behaviour under it is the
--- clip/behaviour mismatch this library removes.
function Port:latch(a1, uses)
  if self.ent == 0 then return false end
  self.clip, self._clip_uses = a1, uses or 1
  return true
end

--- Drop a latched clip: the animation channel is the engine's again.
function Port:release()
  self.clip, self._clip_uses = nil, 0
end

--- A native 30 Hz brain rule, evaluated every AI frame in C by the seam with no Lua in the loop:
---
---   port:rule{ from = "lunge",            -- a move name, or { main = 1, sub = 4 },
---              from_main = { 0, 1 },      -- ...or a set of main states (any sub)
---              min_frames = 15,           -- the pair (or own move) must have stood this long
---              dist = { 250, 1e9 },       -- the target's XZ distance window [lo, hi)
---              receding = true,           -- only while the gap is GROWING
---              closing = false,           -- only while it is SHRINKING
---              play = "lunge_stop",       -- the move: its pair entered, or an own move played
---              mode = 0, cooldown = 30, count = mhfu.EM_UNLIMITED }
---
--- `from` an own move fires while it plays, its AI frames the dwell; a rule from a pair waits
--- while any own move plays. Fires at most once per entry into `from` (the pair changes when it
--- fires), then `cooldown` frames must pass; at most one rule that plays fires an AI frame. `on =
--- "<event>"` (a monster event, mhfu.MonsterEventKind) fires in the AI frame the event is seen
--- instead, `from` still gating when given;
--- `part` keeps a flinch or break to that part. `on = "flinch"` plays its own move in place of
--- the host's reaction. `force` plays an own move while the monster's notice runs, which would
--- otherwise wait for combat (a rule on "noticed" needs it). Up to mhfu.addr.EM_CFG.RULES_COUNT
--- rules per port, installed when the seam is live. Without the seam the rule is inert and logged
--- as such: the 2 Hz brain is the fallback.
---
--- A rule also takes conditions that must all hold (`conds = { {"hp_below", 0, 30}, ... }`: op,
--- arg, value; mhfu.EmCond), effects it applies each time it fires (`effects = { {"var_add", 2, 1} }`),
--- a `signal` (0-based index) that fires it in place of `on`, and `no_play = true`: it plays
--- nothing (no `play`) and applies its effects: each AI frame all such rules that hold run first,
--- wherever they sit, then the first rule that plays. The numbers are board indices, which the
--- moves module's `vars` and `signals` give names.
function Port:rule(spec)
  if #self._rules >= MAX_RULES then
    log("[port:%s] rule ignored: the seam holds %d", self.name, MAX_RULES)
    return self
  end
  local from = spec.from
  if type(from) == "string" and not self.moves[from] then
    log("[port:%s] rule: no such move '%s'", self.name, from)
    return self
  end
  local no_play = spec.no_play and true or false
  if not no_play and not self.moves[spec.play or ""] then
    log("[port:%s] rule: play='%s' is not a declared move", self.name, tostring(spec.play))
    return self
  end
  local label = no_play and "(no play)" or spec.play
  local from_mains = spec.from_main
  if type(from_mains) == "number" then from_mains = { from_mains } end
  if from == nil and #(from_mains or {}) == 0 and spec.on == nil and spec.signal == nil then
    log("[port:%s] rule -> '%s': no `from`, `on` or `signal`, ignored", self.name, label)
    return self
  end
  if #(spec.conds or {}) > MAX_CONDS or #(spec.effects or {}) > MAX_EFFECTS then
    log("[port:%s] rule -> '%s': the seam holds %d conditions and %d effects a rule, ignored",
        self.name, label, MAX_CONDS, MAX_EFFECTS)
    return self
  end
  if spec.signal ~= nil and (spec.signal < 0 or spec.signal >= MAX_SIGNALS) then
    log("[port:%s] rule -> '%s': signal %s is not 0..%d, ignored", self.name, label,
        tostring(spec.signal), MAX_SIGNALS - 1)
    return self
  end
  self._rules[#self._rules + 1] = {
    from = from, from_main = from_mains or {}, play = not no_play and spec.play or nil, label = spec.label,
    no_play = no_play, conds = spec.conds, effects = spec.effects, signal = spec.signal,
    on = spec.on, part = spec.part, force = spec.force and true or false,
    min_frames = spec.min_frames or 0,
    dist_lo = spec.dist and spec.dist[1] or 0, dist_hi = spec.dist and spec.dist[2] or 1.0e9,
    receding = spec.receding and true or false, closing = spec.closing and true or false,
    mode = spec.mode or 0, cooldown = spec.cooldown or 0, count = spec.count or EM_UNLIMITED,
  }
  self._native_armed = false          -- (re)install on the next tick
  return self
end

--- A rule's em_rule table: its moves resolved to pairs and own move slots; nil if it cannot be.
function Port:_seam_rule(rule)
  local seam = { from_mask = 0, from_sub = EM_ANY, mode = rule.mode, min_frames = rule.min_frames,
              dist_lo = rule.dist_lo, dist_hi = rule.dist_hi, receding = rule.receding,
              closing = rule.closing, cooldown = rule.cooldown, count = rule.count, on = rule.on,
              part = rule.part, force = rule.force, conds = rule.conds, effects = rule.effects,
              signal = rule.signal, no_play = rule.no_play }
  local from = rule.from
  if type(from) == "string" then
    local move = self.moves[from]
    if is_own(move) then seam.from_move = self._slot[from]
    else seam.from_mask, seam.from_sub = 1 << move.main, move.sub end
  elseif type(from) == "table" then
    seam.from_mask, seam.from_sub = 1 << (from.main or 0), from.sub or EM_ANY
  end
  for _, main in ipairs(rule.from_main) do seam.from_mask = seam.from_mask | (1 << main) end
  if seam.from_mask == 0 and seam.from_move == nil and rule.on == nil and rule.signal == nil then return nil end
  if rule.no_play then return seam end
  local target = self.moves[rule.play]
  if is_own(target) then seam.play_move = self._slot[rule.play]
  else seam.to_main, seam.to_sub = target.main, target.sub end
  if (is_own(target) and seam.play_move == nil) or (rule.on == "flinch" and not is_own(target)) then
    return nil
  end
  return seam
end

--- Counter `name` of the monster's board, which the moves module's `vars` declares: its value,
--- set to `v` first when given. 0, logged once, for a name it does not declare.
function Port:var(name, value)
  local index = self._vars[name]
  if index == nil or mhfu.em_var == nil then
    if index == nil and not port._once["var:" .. self.name .. ":" .. tostring(name)] then
      port._once["var:" .. self.name .. ":" .. tostring(name)] = true
      log("[port:%s] var('%s'): not in the moves module's vars", self.name, tostring(name))
    end
    return 0
  end
  return mhfu.em_var(index, value)
end

--- Raises signal `name`, which the moves module's `signals` declares: the rules on it fire in the
--- monster's next AI frame. False, logged once, for a name it does not declare.
function Port:fire(name)
  local index = self._signals[name]
  if index == nil or mhfu.em_signal == nil then
    if index == nil and not port._once["signal:" .. self.name .. ":" .. tostring(name)] then
      port._once["signal:" .. self.name .. ":" .. tostring(name)] = true
      log("[port:%s] fire('%s'): not in the moves module's signals", self.name, tostring(name))
    end
    return false
  end
  return mhfu.em_signal(index) == true
end

--- Starts the monster's rage in its next AI frame, through the engine's own start (it roars): the
--- same as a rule's `enrage` effect. False while the seam is not live.
function Port:enrage()
  return mhfu.em_rage ~= nil and mhfu.em_rage(true) == true
end

--- Ends the monster's rage in its next AI frame, through the engine's own end.
function Port:calm()
  return mhfu.em_rage ~= nil and mhfu.em_rage(false) == true
end

--- An own move's em_move table: its `body` unpacked, its `after`, `after_right` and `after_ahead` as slots, or `after` as the back pair of a pair move.
---@return mhfu.OwnMove
function Port:_seam_move(name)
  local move = self.moves[name]
  local seam = move.body and unpacked(move.body, self._shared) or {} --[[@as table]]
  for key, value in pairs(move) do seam[key] = value end
  seam.after, seam.after_right, seam.after_ahead, seam.slot, seam.body = nil, nil, nil, nil, nil
  for index = #(seam.projectiles or {}), 1, -1 do
    local row = seam.projectiles[index]
    if row[2] < 0 then
      local first = self._kinds[-row[2]]
      row[2], row[4] = mhfu.addr.OWN_PROJECTILE_KIND, row[4] + (first or 0)
      if first == nil then table.remove(seam.projectiles, index) end
    end
  end
  local next_move = move.after and self.moves[move.after]
  if is_own(next_move) then
    seam.after, seam.after_right = self._slot[move.after], self._slot[move.after_right]
    seam.after_ahead = self._slot[move.after_ahead]
  elseif next_move and next_move.main then seam.back = { next_move.main, next_move.sub, 0 } end
  return seam
end

--- The port's fatigue table as mhfu.em_fatigue takes it: `own` keyed by slot, a move's name
--- resolved to its slot (one that is not an own move of the port is dropped, said once); nil without.
function Port:_seam_fatigue()
  local fatigue = self.fatigue
  if fatigue == nil then return nil end
  local seam = {}
  for key, value in pairs(fatigue) do seam[key] = value end
  if fatigue.own ~= nil then
    seam.own = {}
    for key, cost in pairs(fatigue.own) do
      local slot = key
      if type(key) == "string" then slot = self._slot[key] end
      if slot == nil then
        if not port._once["fatigue:" .. self.name .. ":" .. key] then
          port._once["fatigue:" .. self.name .. ":" .. key] = true
          log("[port:%s] fatigue cost of '%s' dropped: no such own move", self.name, key)
        end
      else
        seam.own[slot] = cost
      end
    end
  end
  return seam
end

--- The port's charge table as mhfu.em_charge takes it: `ups` keyed by slot and `transform` a slot,
--- a move's name resolved to its slot. An up that is not an own move of the port is dropped, said
--- once; a charge whose transform is not one is dropped whole, said once; nil without a table.
function Port:_seam_charge()
  local charge = self.charge
  if charge == nil then return nil end
  local function lost(what, key)
    local once_key = "charge:" .. self.name .. ":" .. what .. ":" .. tostring(key)
    if not port._once[once_key] then
      port._once[once_key] = true
      log("[port:%s] charge %s '%s' dropped: no such own move", self.name, what, tostring(key))
    end
  end
  local seam = {}
  for key, value in pairs(charge) do seam[key] = value end
  if charge.ups ~= nil then
    seam.ups = {}
    for key, gains in pairs(charge.ups) do
      local slot = key
      if type(key) == "string" then slot = self._slot[key] end
      if slot == nil then lost("up", key) else seam.ups[slot] = gains end
    end
  end
  if type(charge.transform) == "string" then
    seam.transform = self._slot[charge.transform]
    if seam.transform == nil then
      lost("transform", charge.transform)
      return nil
    end
  end
  return seam
end

--- Lets the monster go: both channels back to the engine, and what _arm_native put on the seam
--- off it.
function Port:_take_off()
  self.ent = 0
  self:release()
  if not self._in_seam then return end
  self._in_seam, self.own = false, nil
  if mhfu.em_clear ~= nil then mhfu.em_clear() end   -- claims, rules, gate, rage, fatigue, charge
  if mhfu.em_moves_clear ~= nil then mhfu.em_moves_clear() end
  if mhfu.em_tip ~= nil then mhfu.em_tip({}) end
  if mhfu.em_look ~= nil then mhfu.em_look(nil) end
end

--- Install every claim, rule and the tail tip on the seam. Runs on the first tick the seam
--- is live for this port, and again after a redefine (hot reload). Idempotent:
--- the table is rewritten slot by slot, unused slots cleared.
function Port:_arm_native()
  self._native_armed, self._in_seam = true, true
  local names = {}
  for name, move in pairs(self.moves) do if claim_of(move) then names[#names + 1] = name end end
  table.sort(names)
  local slot = 0
  for _, name in ipairs(names) do
    local move = self.moves[name]
    local mask, sub = claim_of(move)
    ---@cast mask integer
    ---@cast sub integer
    if slot < MAX_SUBS then
      mhfu.em_substitute(slot, mask, sub, move.main, move.sub, EM_UNLIMITED)
      log("[port:%s] claim: host enter-actions with main in 0x%02X%s -> '%s' (%d,%d), standing",
          self.name, mask, sub == EM_ANY and "" or string.format(" sub %d", sub),
          name, move.main, move.sub)
    else
      log("[port:%s] claim on '%s' ignored: the seam holds %d", self.name, name, MAX_SUBS)
    end
    slot = slot + 1
  end
  for index = slot, MAX_SUBS - 1 do mhfu.em_substitute(index, 0, EM_ANY, 0, 0, 0) end
  self:_own_kinds()
  if mhfu.em_move ~= nil then
    mhfu.em_moves_clear()
    local made = 0
    for index = 0, MAX_OWN - 1 do
      local name = self._own_at[index]
      if name ~= nil then
        made = made + 1
        if not mhfu.em_move(index, self:_seam_move(name)) then
          log("[port:%s] own move '%s' not registered: no room for its turns, travel or lunge",
              self.name, name)
        end
      end
    end
    if made > 0 then log("[port:%s] %d own move(s) registered", self.name, made) end
    local combos = 0
    for _, combo in ipairs(self.combos) do
      local first, after, right = self._slot[combo[2]], self._slot[combo[3]], self._slot[combo[4]]
      local ahead = self._slot[combo[5]]
      if (first ~= nil or combo[2] == "") and after ~= nil and (right ~= nil or combo[4] == nil)
         and (ahead ~= nil or combo[5] == nil) and mhfu.em_combo ~= nil
         and mhfu.em_combo(combo[1], first, after, right, ahead, combo[6]) then
        combos = combos + 1
      else
        log("[port:%s] combo %s ('%s', '%s') not registered: no such own move, a first off the "
            .. "hub, a number past the table, or a framework without combos",
            self.name, tostring(combo[1]), tostring(combo[2]), tostring(combo[3]))
      end
    end
    if combos > 0 then log("[port:%s] %d combo(s) registered", self.name, combos) end
  end
  for rule_index = 1, MAX_RULES do
    local rule = self._rules[rule_index]
    local seam = rule and self:_seam_rule(rule)
    if seam then
      mhfu.em_rule(rule_index - 1, seam)
      log("[port:%s] rule %d: %s%s >=%d frames d[%d,%s)%s%s%s -> %s%s", self.name, rule_index,
          rule.on and string.format("on %s%s, ", rule.on, rule.part and (" part " .. rule.part) or "") or "",
          type(rule.from) == "string" and ("'" .. rule.from .. "'")
            or string.format("main 0x%02X", seam.from_mask),
          rule.min_frames, math.floor(rule.dist_lo),
          rule.dist_hi >= 1e9 and "inf" or tostring(math.floor(rule.dist_hi)),
          rule.receding and " receding" or "", rule.closing and " closing" or "",
          rule.signal and (" signal " .. rule.signal) or "",
          rule.no_play and "no play" or ("'" .. rule.play .. "'"),
          rule.label and (" (" .. rule.label .. ")") or "")
    else
      if rule then
        log("[port:%s] rule %d -> %s cannot be installed", self.name, rule_index,
            rule.no_play and "no play" or ("'" .. rule.play .. "'"))
      end
      mhfu.em_rule(rule_index - 1, nil)
    end
  end
  if mhfu.em_sever_gate ~= nil then
    local percent = self._sever_below or 0
    if mhfu.em_sever_gate(percent) and percent ~= 0 then
      log("[port:%s] tail cut only below %d%% HP", self.name, percent)
    end
  end
  if mhfu.em_natural_rage ~= nil then
    mhfu.em_natural_rage(self._natural_rage)
    if not self._natural_rage then log("[port:%s] natural rage off", self.name) end
  end
  if mhfu.em_fatigue ~= nil then
    local fatigue_table = self:_seam_fatigue()
    local ok = mhfu.em_fatigue(fatigue_table) == true   -- nil turns it off
    if fatigue_table ~= nil then
      log("[port:%s] fatigue: %s", self.name, ok and "armed" or "refused (see the framework log)")
    end
  end
  if mhfu.em_charge ~= nil then
    local charge_table = self:_seam_charge()
    local ok = mhfu.em_charge(charge_table) == true   -- nil turns it off
    if charge_table ~= nil then
      log("[port:%s] charge: %s", self.name, ok and "armed" or "refused (see the framework log)")
    end
  end
  if self.tip then
    if mhfu.em_tip == nil then
      if not port._once["tip:" .. self.name] then
        port._once["tip:" .. self.name] = true
        log("[port:%s] this framework has no mhfu.em_tip: the tail tip stays unattached",
            self.name)
      end
    else
      log("[port:%s] tail tip: %d joint(s) %s", self.name, #self.tip,
          mhfu.em_tip(self.tip) and "follow their carriers until the drop" or "refused")
    end
  end
  -- the table is the quest's own copy, so nothing puts it back
  for _, flies in ipairs(self.projectile_meshes) do
    mhfu.write_u16(mhfu.addr.PROJECTILE_KIND_MESH + 2 * flies[1], flies[2])
    log("[port:%s] projectile kind %d flies as mesh %d", self.name, flies[1], flies[2])
  end
  if mhfu.em_look ~= nil then
    local ok = mhfu.em_look(self.look) == true   -- nil turns it off
    if self.look ~= nil then
      log("[port:%s] look: %s", self.name, ok and "armed" or "refused (see the framework log)")
    end
  elseif self.look and not port._once["look:" .. self.name] then
    port._once["look:" .. self.name] = true
    log("[port:%s] this framework has no mhfu.em_look: the neck stays straight", self.name)
  end
end

--- Point the monster at (x, z). Writes ENTITY.YAW only, so the engine's own rotator renders the
--- turn. The angle is atan2(dx, dz), the engine's convention, packed 0..0xFFFF over 0..2pi. The
--- cell is obeyed exactly, so a wrong heading is the formula, not a contested write.
function Port:face(x, z)
  if self.ent == 0 then return end
  local own_x = read_float(self.ent + OFF_POS)
  local own_z = read_float(self.ent + OFF_POS + 8)
  local heading = math.floor(atan2(x - own_x, z - own_z) * 32768.0 / math.pi) % 65536
  mhfu.entity_set_yaw(self.ent, heading)
end

-- ------------------------------------------------------------- hit tables
-- A port's brain and hit tables, given to its number. mhfu_port.hit_tables.plan lays the `block`
-- out, as for the studio's debugger push; it is written into memory of the port's own, its words
-- at `base` turned into addresses, and the framework points the number's rows at it
-- (mhfu.own_species_tables): the host's tables stay as loaded. Applied at definition and again
-- when the module re-ran.

local function unhex(text)
  return (text:gsub("%s", ""):gsub("%x%x", function(pair) return string.char(tonumber(pair, 16)) end))
end

--- The u32 at byte `offset` of `bin`, as read_u32 returns it.
local function word(bin, offset)
  return (string.unpack("<i4", bin, offset))   -- signed, as mhfu.read_u32 answers on any integer width
end

local function put(address, bin)
  local index, length = 1, #bin
  while index <= length do
    local cell = address + index - 1
    if cell % 4 == 0 and index + 3 <= length then
      mhfu.write_u32(cell, word(bin, index)); index = index + 4
    else
      mhfu.write_u8(cell, bin:byte(index)); index = index + 1
    end
  end
end

local places = {}   -- place of an own projectile kind, from 1 -> the port that has it

--- The first of `needs` free places in a row.
local function free(needs)
  local first = 1
  for place = 1, mhfu.addr.OWN_PROJECTILES do
    if places[place] ~= nil then first = place + 1 end
    if place - first + 1 == needs then return first end
  end
end

--- Writes the port's own projectile kinds (mhfu_port.projectiles), each in places no other port with a
--- live monster holds; `_kinds` has the variant each starts at. One without a place does not fly.
function Port:_own_kinds()
  self._kinds = {}
  local own = self.own_projectiles
  if own == nil then return end
  for place, name in pairs(places) do
    local holder = port.ports[name]
    if holder == nil or holder == self or holder.ent == 0 then places[place] = nil end
  end
  local step = own.step
  local base = mhfu.reserve("projectiles", step * mhfu.addr.OWN_PROJECTILES)
  for index, kind in ipairs(own.kinds) do
    local bin = unhex(kind.own)
    local needs = (#bin + step - 1) // step
    local at = base and free(needs)
    if at then
      for place = at, at + needs - 1 do places[place] = self.name end
      put(base + step * (at - 1), bin)
      self._kinds[index] = mhfu.addr.OWN_PROJECTILE_PARTS * (at - 1)
    else
      log("[port:%s] projectile '%s' does not fly: no place left for it", self.name, kind.name)
    end
  end
  if base == nil then return end
  for cell, data in own.cells:gmatch("(%x+) (%x+)") do put(tonumber(cell, 16), unhex(data)) end
  mhfu.projectile_own(base, mhfu.addr.OWN_PROJECTILE_KIND)
end

--- An older studio's mods/<name>_hit.lua calls this with tables of an older build.
function port.hit(name)
  log("[port:%s] mods/%s_hit.lua is ignored, delete it: the port's build brings its hit tables "
      .. "(mods/lib/%s_hit.lua)", name, name, name)
end

--- A port's brain and hit tables from mods/lib/<name>_hit.lua, which `mhfu-port inject` and the
--- studio generate from the manifest: { id, brain = path, brain_id = the container's, notes, block = { size, tables = {name =
--- offset}, base = {offset, ...}, data = { {at = offset, hex, ...}, ... } }, values = { { what, at,
--- holds, wants }, ... } }. The tick reads the
--- module where `require` keeps it, so a changed file applies once lua_host re-ran it. Without it
--- the number has the host's: logged once.
function port.hit_tables(name)
  local ok, loaded = pcall(require, name .. "_hit")
  if not ok and not port._once["hit:" .. name] then
    port._once["hit:" .. name] = true
    log("[port:%s] hit tables FAILED, the host's stay (mhfu-port inject writes %s_hit.lua): %s",
        name, name, tostring(loaded))
  end
end

--- `block` written into memory of the port's own: the addresses mhfu.own_species_tables takes, the
--- address and the bytes reserved, nil without room. A reservation never grows: it is asked for in
--- whole KiB, so a rebuild may grow only into what that rounding leaves (else: a new game start).
--- The bytes between segments are the framework's and stay.
---
--- The game plays on while this runs. Only the words that differ are written, all found before the
--- first write, and from the highest address down: a new end stands before the old one goes, and the
--- words that lead there, in front, come last.
local function write_block(name, block)
  local room = (block.size + 1023) // 1024 * 1024
  local base = mhfu.reserve("hit_" .. name, room)
  if base == nil then return nil end
  local relocated = {}
  for _, offset in ipairs(block.base) do relocated[offset] = true end
  local bins, changed = {}, {}
  for number, segment in ipairs(block.data) do bins[number] = unhex(table.concat(segment)) end
  local function value_at(number, index)
    local value = word(bins[number], index + 1)
    if relocated[block.data[number].at + index] then value = value + base end
    return value
  end
  for number, segment in ipairs(block.data) do
    local differ = {}
    for index = 0, #bins[number] - 4, 4 do
      local held = mhfu.read_u32(base + segment.at + index)
      if held & 0xFFFFFFFF ~= value_at(number, index) & 0xFFFFFFFF then
        differ[#differ + 1] = index
      end
    end
    changed[number] = differ
  end
  for number = #block.data, 1, -1 do
    local differ = changed[number]
    for place = #differ, 1, -1 do
      local index = differ[place]
      mhfu.write_u32(base + block.data[number].at + index, value_at(number, index))
    end
  end
  local tables = {}
  for table_name, offset in pairs(block.tables) do tables[table_name] = base + offset end
  return tables, base, room
end

local lead_tables   -- below

--- What the game holds of the port's block: `plan`, the last one written, the `room` reserved, the
--- `words` linked (each with what it held) and `actions_from`, the host's action list.
local function led_of(handle)
  local led = port._led[handle.name] or { room = 0, words = {} }
  port._led[handle.name] = led
  return led
end

--- Gives a port with a number what its module holds: the brain, then the tables. A brain that
--- cannot be installed keeps the port off: the host's script would run the port's clips.
install = function(handle)
  local plan = package.loaded[handle.name .. "_hit"]
  handle._installed = plan
  if not (handle._path and handle.number) or type(plan) ~= "table" then return end
  handle._off = nil
  if plan.brain then
    local row, failure = mhfu.brain_install(plan.brain, handle.number)
    if not row and mhfu.brain_status(handle.number) then
      log("[port:%s] the rebuilt brain cannot be staged, the old one stays: %s", handle.name,
          tostring(failure))
    elseif not row then
      handle._off = true
      log("[port:%s] no brain, so no port (mhfu-port inject writes it): %s", handle.name,
          tostring(failure))
      return
    end
    local status = row and plan.brain_id and mhfu.brain_status(handle.number)
    if status and status.id & 0xFFFFFFFF ~= plan.brain_id & 0xFFFFFFFF then
      log("[port:%s] brain %08X is installed, the module goes with %08X: run mhfu-port inject",
          handle.name, status.id & 0xFFFFFFFF, plan.brain_id & 0xFFFFFFFF)
    end
  end
  local block, led = plan.block, led_of(handle)
  handle._linked = nil
  if block == nil then
    if led.plan then
      log("[port:%s] the module brings no hit tables: the old ones stay until a new game start",
          handle.name)
    end
    return
  end
  if block.data then
    local tables, base, room = write_block(handle.name, block)
    plan._tables, plan._base = tables, base
    if room then led.room = math.max(room, led.room) end
    if plan._tables == nil then
      log("[port:%s] hit tables FAILED, the old ones stay: no memory for %d bytes (a block that "
          .. "grew needs a new game start)", handle.name, block.size)
      return
    end
    block.data, block.base = nil, nil   -- written; the VM's memory is small
    for _, note in ipairs(plan.notes or {}) do
      log("[port:%s] hit tables: %s", handle.name, note)
    end
  end
  if plan._tables == nil then return end
  led.plan = plan
  if plan.links then
    -- the host's words are only there in the area; the tick keeps them
  elseif mhfu.own_species_tables(handle.number, plan._tables) then
    log("[port:%s] HIT TABLES APPLIED: %d byte(s)  id=%s", handle.name, block.size,
        tostring(plan.id))
  else
    log("[port:%s] hit tables FAILED: the framework refused them for 0x%02X", handle.name,
        handle.number)
  end
  -- in the call that wrote them: what the game holds of the old layout must not wait a tick.
  -- Only with a monster of the port's: without one the words stay the game's.
  if handle.ent ~= 0 and mhfu.get_screen_state() == 17 then lead_tables(handle) end
end

--- A word `what` leads to, as the game holds it: its hex.
local function hex_of(value)
  return string.format("%08X", string.unpack(">I4", string.pack("<I4", value & 0xFFFFFFFF)))
end

--- Whether `value` leads into the port's block.
local function ours(handle, value)
  local led = led_of(handle)
  return value >= led.plan._base and value < led.plan._base + led.room
end

--- The host's pointer words of a port that stands in for it, on its block: written when they do not
--- lead there (each quest loads them afresh), all or none, and only while each holds what it holds
--- as loaded or leads into the block already. A word the rebuilt port no longer names gets that back.
local function link_tick(handle, plan)
  local base, intact, wrong = plan._base, true, nil
  local named = {}
  for _, link in ipairs(plan.links) do
    named[link.at] = true
    local reads = mhfu.read_u32(link.at) & 0xFFFFFFFF
    if reads ~= base + link.to then
      intact = false
      if not ours(handle, reads) and hex_of(reads) ~= link.holds then
        wrong = string.format("%s: 0x%08X reads %08X", link.what, link.at, reads)
      end
    end
  end
  if wrong then
    handle._linked = nil
    if (handle._link_fail or 0) % 20 == 0 then
      log("[port:%s] hit tables FAILED, not linked: %s (another overlay, or a relocated one)",
          handle.name, wrong)
    end
    handle._link_fail = (handle._link_fail or 0) + 1
    return false
  end
  local words = led_of(handle).words
  for at, holds in pairs(words) do
    if not named[at] then
      if ours(handle, mhfu.read_u32(at) & 0xFFFFFFFF) then
        mhfu.write_u32(at, (string.unpack("<I4", unhex(holds))))
      end
      words[at] = nil
    end
  end
  if not intact then
    for _, link in ipairs(plan.links) do
      mhfu.write_u32(link.at, base + link.to)
      words[link.at] = link.holds
    end
    log("[port:%s] HIT TABLES APPLIED: %d link(s)  id=%s", handle.name, #plan.links,
        tostring(plan.id))
  end
  handle._linked, handle._link_fail = plan, 0
  return true
end

--- A monster keeps the action list it was made with: one that has the host's, or leads into the
--- block where an older layout had the rows, takes the rows where they are now (the host's when
--- the port has none any more).
local function follow_actions(handle, plan)
  local actions, led = plan.actions, led_of(handle)
  if actions then led.actions_from = actions.from end
  local from = led.actions_from
  if not from then return end
  local to = actions and plan._base + actions.to or from
  for _, ent in ipairs(mhfu.entities_of_type(handle.number)) do
    local reads = mhfu.read_u32(ent + OFF_ACTIONS) & 0xFFFFFFFF
    if reads ~= to and (reads == from or ours(handle, reads)) then
      mhfu.write_u32(ent + OFF_ACTIONS, to)
    end
  end
end

--- Puts the word `to` at `address` where it reads `from`, both in hex.
local function swap(address, from, to)
  if hex_of(mhfu.read_u32(address)) == from then
    mhfu.write_u32(address, (string.unpack("<I4", unhex(to))))
  end
end

--- The plain words of the species row that are the original's: each quest loads the row afresh. What
--- an older module wrote gets back what it held.
local function value_tick(handle, plan)
  local led = led_of(handle)
  if led.valued ~= plan then
    for _, old in ipairs(led.valued and led.valued.values or {}) do
      swap(old.at, old.wants, old.holds)
    end
    led.valued = plan
  end
  for _, value in ipairs(plan.values or {}) do swap(value.at, value.holds, value.wants) end
end

--- What leads the game to the port's block: links, and living monsters' action lists. With it the
--- species row's own words.
lead_tables = function(handle)
  local plan = led_of(handle).plan
  if not plan then return end
  if plan.links and not link_tick(handle, plan) then return end
  value_tick(handle, plan)
  follow_actions(handle, plan)
end

--- What rage changes on the port's monsters. The second damage grid is asked for only once the
--- tables that bring it are in.
local function rage_tick(handle)
  local enraged = handle.enraged
  if enraged == nil then return end
  local plan = led_of(handle).plan
  local grids = plan ~= nil and plan._tables.hitzones ~= nil
                and (not plan.links or handle._linked == plan)
  for _, ent in ipairs(mhfu.entities_of_type(handle.number)) do
    local on = mhfu.read_u32(ent + OFF_FLAGS) & 0x20 ~= 0 and 1 or 0
    local cells = {}
    if enraged.hitzones and grids then cells[1] = OFF_HZ_STATE end
    for _, mesh in ipairs(enraged.meshes or {}) do cells[#cells + 1] = OFF_MESH_MASK + mesh end
    for _, cell in ipairs(cells) do
      if mhfu.read_u8(ent + cell) ~= on then mhfu.write_u8(ent + cell, on) end
    end
  end
end

-- Whether the model the port's behaviour is made for is the one the game loaded.
local function model_in(handle)
  return handle._file == nil or mhfu.inject_served(handle._file, handle._path)
end

-- The monster is the port's from here on, unless the game's own model is in. A new one is a new
-- quest's: its seam starts empty.
local function adopt(handle, ent)
  if handle._off then   -- said when it went off
    handle:_take_off()
    return false
  end
  if not model_in(handle) then
    if handle._declined ~= ent then
      handle._declined = ent
      log("[port:%s] its model is not the one loaded: the port stays off 0x%08X", handle.name, ent)
    end
    handle:_take_off()
    return false
  end
  handle.ent, handle._declined = ent, nil
  handle._native_armed = false
  return true
end

-- ------------------------------------------------------------- events
-- Registered once per boot and dispatched to whatever ports exist, so a mod reload re-runs its
-- setup, rebuilds its ports and never stacks a handler.

-- Every hit the port takes, with the amount. It fires from the 5 Hz monster poll on an HP drop,
-- so two hits within 200 ms arrive as one line with their sum. `st` is HITZONE_STATE, the grid the
-- hit went through (it follows bit 0x20 of FLAGS and flips mid-fight). Registered outside the
-- once block on purpose: the binding installs its trampoline once and replaces the closure, so a
-- library reload picks up a new format without stacking.
mhfu.on_bigmonster_damaged(function(ent, monster_type, amount, health, slot)
  for _, handle in pairs(port.ports) do
    if handle.ent == ent then
      handle._hits = (handle._hits or 0) + 1
      log("[port:%s] HIT #%d  -%d  hp=%d  st=%d f638=0x%X", handle.name, handle._hits,
          amount, health, mhfu.read_u8(ent + OFF_HZ_STATE), mhfu.read_u32(ent + OFF_FLAGS))
    end
  end
end)

if not port._once.events then
port._once.events = true

mhfu.on_quest_targets_building(function(quest)
  if quest == 0 then return end
  for name, handle in pairs(port.ports) do
    handle._declined, handle._in_seam = nil, false   -- the framework empties the seam itself
    for _, victim in ipairs((handle._off or not handle.number) and {} or handle.replace) do
      if mhfu.quest_has(quest, victim) then
        local ok = mhfu.quest_replace_monster(quest, victim, handle.number)
        log("[port:%s] swap %d -> %d %s", name, victim, handle.number,
            ok and "applied" or "FAILED (claimed after the game read the quest code: cold boot)")
      end
    end
  end
end)

mhfu.on_bigmonster_spawn(function(ent, monster_type, slot, health)
  for name, handle in pairs(port.ports) do
    if monster_type == handle.number and handle.ent == 0 and adopt(handle, ent) then
      log("[port:%s] SPAWN ent=0x%08X slot=%d hp=%d sec=%d pos=(%d,%d,%d)",
          name, ent, slot, health, mhfu.read_u16(ent + OFF_SECTION),
          math.floor(read_float(ent + OFF_POS)), math.floor(read_float(ent + OFF_POS + 4)),
          math.floor(read_float(ent + OFF_POS + 8)))
      -- the two decoders must agree; if they diverge, believe the debugger (see floats)
      log("[port:%s] f32 check  binding=%d  hand=%d", name,
          math.floor(mhfu.read_f32(ent + OFF_POS)),
          math.floor(u32_to_float(mhfu.read_u32(ent + OFF_POS))))
    end
  end
end)

mhfu.on_bigmonster_death(function(ent)
  for _, handle in pairs(port.ports) do
    if handle.ent == ent then handle.ent = 0; handle:release() end
  end
end)

-- The alignment seam: the host handler has just asked the executor for its own clip; with a
-- scripted move active the port's is returned instead. nil abstains and the engine's choice stands.
mhfu.on_bigmonster_action(function(ctx)
  for _, handle in pairs(port.ports) do
    -- an own move's dispatch is the move player's: never painted over
    if ctx.entity == handle.ent and mhfu.em_playing ~= nil and mhfu.em_playing() >= 0 then
      return nil
    end
    if ctx.entity == handle.ent then
      if handle.clip and (handle._clip_uses or 0) > 0 then
        handle._clip_uses = handle._clip_uses - 1
        if handle.clip ~= ctx.action_id then
          log("[port:%s] clip %d -> %d  (latched)", handle.name, ctx.action_id, handle.clip)
        end
        return handle.clip
      end
      -- nothing latched, but the engine entered a declared pair itself: its clip paints it for
      -- as many dispatches as its latch says
      if handle.ent ~= 0 and next(handle._by_pair) ~= nil then
        local pair_key = mhfu.read_u8(handle.ent + OFF_MAIN) * 256 + mhfu.read_u8(handle.ent + OFF_SUB)
        local name = handle._by_pair[pair_key]
        local move = name and handle.moves[name]
        local clip = move and (move.clip and handle.clips[move.clip] or move.anim)
        if clip then
          local paint = handle._paint
          if not paint or paint.key ~= pair_key then
            paint = { key = pair_key, uses = move.latch or 1 }
            handle._paint = paint
          end
          if paint.uses > 0 then
            paint.uses = paint.uses - 1
            if clip ~= ctx.action_id then
              log("[port:%s] clip %d -> %d  (engine entered '%s' itself)", handle.name,
                  ctx.action_id, clip, name)
            end
            return clip
          end
        end
      end
    end
  end
  return nil
end, 10)

end  -- port._once.events

-- ------------------------------------------------------------- the tick
local g_tick = 0

local function port_state(handle)
  -- travelled since the last tick is a 2 Hz brain's only speed signal: ~650 units in a charge,
  -- ~180 in the pursuit walk
  local ent = handle.ent
  local monster_x = read_float(ent + OFF_POS)
  local monster_y = read_float(ent + OFF_POS + 4)
  local monster_z = read_float(ent + OFF_POS + 8)
  local player_x = read_float(PLAYER_ENT + PLAYER_XYZ)
  local player_y = read_float(PLAYER_ENT + PLAYER_XYZ + 4)
  local player_z = read_float(PLAYER_ENT + PLAYER_XYZ + 8)
  local section_id, area = mhfu.read_u16(ent + OFF_SECTION), mhfu.get_area_index()
  -- every section has its own world frame: positions from either side of a section change do
  -- not subtract, so the first tick after one has no previous sample
  local dist = math.sqrt((monster_x - player_x) ^ 2 + (monster_z - player_z) ^ 2)
  local last = handle._last
  local travelled, closing = 0, 0
  if last and last[3] == section_id then
    travelled = math.sqrt((monster_x - last[1]) ^ 2 + (monster_z - last[2]) ^ 2)
    -- a "does he reach the hunter" projection uses closing, not travelled: a hunter walking in
    -- shrinks the gap by both speeds. travelled says which pair is running.
    closing = last[4] - dist
  end
  handle._last = { monster_x, monster_z, section_id, dist }
  local target = mhfu.read_u32(ent + OFF_TARGET)
  return {
    travelled = travelled, closing = closing,
    move = handle.own, own = handle.own,   -- the own move playing
    phase = mhfu.read_u8(ent + OFF_PHASE),
    port = handle, ent = ent, tick = g_tick,
    x = monster_x, y = monster_y, z = monster_z,
    px = player_x, py = player_y, pz = player_z,
    dist = dist,
    section = section_id, area = area, same_section = (section_id == area),
    -- true on the first tick of a new frame: dist is readable, travelled is not
    reframed = (last == nil or last[3] ~= section_id),
    -- true while the em_vhook seam drives own moves, claims and rules
    native = native_ready(),
    -- has noticed a target and pursues it (the '!'), not full combat
    engaged = mhfu.entity_engaged(ent),
    -- who he has committed to: picked by a priority index where the Felyne outranks the hunter,
    -- so it flickers between them up close and sits on the cat at range. A diagnostic, not a
    -- gate: a brain gating on targets_player stutters. `acquired` is no combat signal either;
    -- it reads 0 on an engaged native mid-attack.
    target = target, targets_player = (target == PLAYER_ENT),
    acquired = mhfu.read_u8(ent + OFF_ACQUIRED),
    main = mhfu.read_u8(ent + OFF_MAIN), sub = mhfu.read_u8(ent + OFF_SUB),
    hp = mhfu.read_u16(ent + OFF_HP),
    max_hp = mhfu.read_u16(ent + OFF_MAX_HP),
    hz_state = mhfu.read_u8(ent + OFF_HZ_STATE),
    player_hp = mhfu.get_player_hp(),
  }
end

local relink_changed   -- below, beside the setups it re-runs

function mhfu_tick()
  drain()
  mhfu.paint_map()
  g_tick = g_tick + 1
  relink_changed()

  for _, handle in pairs(port.ports) do
    if package.loaded[handle.name .. "_hit"] ~= handle._installed then install(handle) end
    -- no entity but one of the port's number is live: adopt it (a missed spawn event, or a reload)
    if handle.ent ~= 0 and (handle._off or not handle.number or not model_in(handle)) then
      handle:_take_off()
    end
    if handle.ent == 0 and handle.number and not handle._off then
      local live_entities = mhfu.entities_of_type(handle.number)
      if live_entities and live_entities[1] and live_entities[1] ~= 0
         and adopt(handle, live_entities[1]) then
        log("[port:%s] adopted live_entities entity 0x%08X (no spawn event)", handle.name, handle.ent)
      end
    end
    if handle.ent ~= 0 and mhfu.entity_alive(handle.ent) then
      -- a paint of an engine-entered pair is per entry: forget it once he has left that pair,
      -- so his next native entry is painted too
      if handle._paint then
        local pair_key = mhfu.read_u8(handle.ent + OFF_MAIN) * 256 + mhfu.read_u8(handle.ent + OFF_SUB)
        if pair_key ~= handle._paint.key then handle._paint = nil end
      end
      -- the seam comes up on the spawn event; the first tick after it is where
      -- the claims and rules go in (and again after a redefine)
      if not handle._native_armed and native_ready() then
        if not port._once["native:" .. handle.name] then
          port._once["native:" .. handle.name] = true
          log("[port:%s] native seam live: claims and rules installed", handle.name)
        end
        handle:_arm_native()
      end
      handle.own = handle:own_playing()
      if mhfu.get_screen_state() == 17 then
        lead_tables(handle)
        rage_tick(handle)
      end
      if handle._brain then
        local ok, message = pcall(handle._brain, port_state(handle))
        if not ok then log("[port:%s] brain error: %s", handle.name, tostring(message)) end
      end
    elseif handle.ent ~= 0 then
      handle.ent = 0; handle:release()
    end
  end
  drain()
end

-- ------------------------------------------------------------- removed
-- What an older mod may still call: each says once what to use and answers nil.
local REMOVED = {
  play = "port:move(name) for an own move; a host pair gets its clip when the engine enters it",
  act_set = "port:move(name), or a move's `claim`",
  native_status = "mhfu.em_status()",
  pin = "nothing: an own move places the monster itself",
  unpin = "nothing: there is no pin",
  hold_pin = "nothing: there is no pin",
}
for name, instead in pairs(REMOVED) do
  local function gone()
    if port._once["removed:" .. name] then return end
    port._once["removed:" .. name] = true
    log("[port] '%s' is no longer part of mhfu_port: use %s", name, instead)
  end
  Port[name], port[name] = gone, gone
end

-- ------------------------------------------------------------- ready
-- port.mod keeps a setup by name (the same name replaces it) and runs it now. A library reload
-- resets port.ports, so every kept setup runs again to rebuild them.
local function run_setup(name, setup, suffix)
  port._mods[name] = setup
  local ok, message = pcall(setup, port)
  log("[port] mod '%s' setup %s%s", name, ok and "ok" or ("FAILED: " .. tostring(message)), suffix)
end

-- A port's moves module re-ran in place (lua_host re-runs a changed library): every kept setup
-- runs again, so the ports take the new moves and rules and re-arm the seam.
relink_changed = function()
  for _, handle in pairs(port.ports) do
    if handle._made ~= nil and package.loaded[handle.name .. "_moves"] ~= handle._made then
      for name, setup in pairs(port._mods) do run_setup(name, setup, " (moves module changed)") end
      return
    end
  end
end

port.mod = function(name, setup) run_setup(name, setup, "") end

for name, setup in pairs(port._mods) do run_setup(name, setup, " (relink)") end

log("[port] mhfu_port runtime ready")

return port
