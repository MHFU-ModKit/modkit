-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- cli_bridge.lua: the in-game side of the debug shell's command block.
--
-- The shell (`mhfu shell`, `mhfu clips`) writes a command block (struct CLI_BRIDGE) in extra
-- RAM; this script polls it each tick and applies holds a debugger cannot do smoothly: force a
-- big monster's action (held coherently through the executor hook), freeze or unfreeze its AI,
-- play a move (the move player, `mhfu move`) or the riding port's own move by name, and clear.
--
-- Deploy: copy to ms0:/PSP/PLUGINS/mhfu_framework/mods/cli_bridge.lua; it hot-reloads. Needs
-- memory=64 (the block is in extra RAM) and a big monster.
--
-- Lua has one executor hook (mhfu.on_bigmonster_action), and mhfu_port.lua owns it when it is
-- on the stick: a monster a port drives is forced through that port's latch, any other through
-- the bridge's own hook, registered on first use.

local BLOCK     = mhfu.addr.CLI_BRIDGE_BLOCK
local FIELDS    = mhfu.addr.CLI_BRIDGE
local MAGIC     = 0x4D484252          -- 'MHBR'
local FREEZE    = 0x100 | 0x10000     -- ENTITY.FREEZE_GATE bits that halt the AI tick
local OFF_GATE  = mhfu.addr.ENTITY.FREEZE_GATE
local HOLD      = 0x3FFFFFFF          -- latch uses: held until cleared

local CMD_FORCE = 1
local CMD_FREEZE = 2
local CMD_CLEAR = 3
local CMD_MOVE  = 4                   -- the MOVE struct in the block, on SLOT's monster
local ARG_OWN   = 1                   -- ...or, with this ARG bit, the port's own move NAME
local ARG_FORCE = 2                   -- ...played past the monster's notice
local STALE     = 2                   -- RESULT: the port's moves module is not build ARG2 yet

-- loaded before the tick is wrapped below, so the library's mhfu_tick is the one wrapped
local has_port, port_lib = pcall(require, "mhfu_port")
local PORTS = has_port and type(port_lib) == "table" and port_lib or nil

local g_force    = nil                 -- forced action id, or nil
local g_ent      = nil                 -- the entity it is forced on
local g_port     = nil                 -- the port that latches it, or nil for the own hook
local g_freeze   = false
local g_slot     = 1                   -- target registry slot
local g_frozen   = nil                 -- slot whose AI tick we halted, or nil

local function entity(slot)
  local found = mhfu.entity_at(slot)
  if found and found ~= 0 then return found end
  return nil
end

-- a NUL-terminated name of at most max_length bytes at `address`
local function name_at(address, max_length)
  local chars = {}
  for index = 0, max_length - 1 do
    local byte = mhfu.read_u8(address + index)
    if byte == 0 then break end
    chars[#chars + 1] = string.char(byte)
  end
  return table.concat(chars)
end

local function port_of(ent)
  if not PORTS then return nil end
  for _, candidate in pairs(PORTS.ports) do
    if candidate.ent == ent then return candidate end
  end
  return nil
end

-- every dispatch of the forced entity returns OUR id, so the engine fans it coherently to all
-- body parts (no desync); nil leaves the engine's choice
_G.__cli_bridge_hooked = _G.__cli_bridge_hooked or false
local function own_hook()
  if _G.__cli_bridge_hooked then return end
  _G.__cli_bridge_hooked = true
  mhfu.on_bigmonster_action(function(ctx)
    local forced_id, forced_ent = cli_bridge_force()
    if forced_id ~= nil and ctx.entity == forced_ent then return forced_id end
    return ctx.action_id
  end, 90)
end

-- global, so the hook (registered once) reads the state of the freshest reload
function cli_bridge_force() return g_force, g_ent end

local function force(slot, id)
  local ent = entity(slot)
  if g_port then g_port:release() end
  g_force, g_ent, g_port = id, ent, nil
  local port = ent and port_of(ent)
  if port then
    port:latch(id, HOLD)
    g_port = port
  else
    own_hook()
  end
end

local function unforce()
  if g_port then g_port:release() end
  g_force, g_ent, g_port = nil, nil, nil
end

-- clear the AI-halting bits once: the engine sets them too while an action is forced
local function unfreeze(slot)
  local ent = slot and entity(slot)
  if not ent then return end
  local flags = mhfu.read_u32(ent + OFF_GATE)
  if (flags & FREEZE) ~= 0 then mhfu.write_u32(ent + OFF_GATE, flags & ~FREEZE) end
end

-- the monster moves again: nothing held, nothing halted
local function release(slot)
  unfreeze(slot)
  if g_frozen ~= slot then unfreeze(g_frozen) end
  g_frozen = nil
end

-- global (not local) so the chained wrapper resolves the FRESH definition after a
-- hot-reload instead of a stale captured upvalue
function cli_bridge_tick()
  -- poll the command block: a SEQ not yet in ACK is new, and a reload of this script finds the
  -- ACK in the block, so it never applies a command twice
  if mhfu.read_u32(BLOCK + FIELDS.MAGIC) == MAGIC then
    local seq = mhfu.read_u32(BLOCK + FIELDS.SEQ)
    if seq ~= mhfu.read_u32(BLOCK + FIELDS.ACK) then
      local cmd = mhfu.read_u32(BLOCK + FIELDS.CMD)
      local target_slot = mhfu.read_u32(BLOCK + FIELDS.SLOT)
      local argument    = mhfu.read_u32(BLOCK + FIELDS.ARG)   -- action id / on-off
      g_slot = target_slot
      if cmd == CMD_FORCE then
        force(target_slot, argument)
      elseif cmd == CMD_FREEZE then
        g_freeze = (argument ~= 0)
        if not g_freeze then release(target_slot) end
      elseif cmd == CMD_CLEAR then
        unforce()
        g_freeze = false
        release(target_slot)
        mhfu.move_stop()
        mhfu.write_u32(BLOCK + FIELDS.STATUS, 0)   -- nothing held
      elseif cmd == CMD_MOVE and (argument & ARG_OWN) ~= 0 then
        local ent = entity(target_slot)
        local port = ent and port_of(ent)
        local ok, reason = false, nil
        if port then
          ok, reason = port:move(name_at(BLOCK + FIELDS.NAME, FIELDS.NAME_COUNT),
                           { force = (argument & ARG_FORCE) ~= 0, build = mhfu.read_u32(BLOCK + FIELDS.ARG2) })
        end
        mhfu.write_u32(BLOCK + FIELDS.RESULT, ok and 1 or reason == "stale" and STALE or 0)
      elseif cmd == CMD_MOVE then
        local ent = entity(target_slot)
        -- a refused move leaves the block's PENDING and STARTED as they were
        if ent ~= nil then mhfu.move_play(ent, BLOCK + FIELDS.MOVE) end
      end
      mhfu.write_u32(BLOCK + FIELDS.ACK, seq)
      mhfu.log(string.format("[cli_bridge] cmd=%d slot=%d a1=%d (seq=%d)%s", cmd, target_slot, argument, seq,
                             g_port and (" via port " .. g_port.name) or ""))
    end
  end

  local ent = entity(g_slot)
  if not ent then return end

  if g_force ~= nil then
    unfreeze(g_slot)   -- keep the AI tick alive so the forced action keeps (re)playing
    mhfu.write_u32(BLOCK + FIELDS.STATUS, g_force)   -- the action being held
  elseif g_freeze then
    -- halt the AI tick -> the monster holds its current pose
    if g_frozen ~= g_slot then unfreeze(g_frozen) end
    g_frozen = g_slot
    local flags = mhfu.read_u32(ent + OFF_GATE)
    if (flags & FREEZE) ~= FREEZE then mhfu.write_u32(ent + OFF_GATE, flags | FREEZE) end
  end
end

-- lua_host calls one global `mhfu_tick`: chain onto a tick another script already
-- set instead of replacing it. Guarded against re-wrapping on hot reload (the
-- wrapper stays, cli_bridge_tick is redefined). Scripts load in directory order; a
-- script that sets mhfu_tick after this one replaces the wrapper, so re-save
-- cli_bridge.lua to re-wrap.
if not _G.__cli_bridge_installed then
  _G.__cli_bridge_prev_tick = _G.mhfu_tick   -- sandbox has no rawget; plain read is fine
  _G.__cli_bridge_installed = true
  function mhfu_tick()
    local previous_tick = _G.__cli_bridge_prev_tick
    local ok, message = true, nil
    if previous_tick then ok, message = pcall(previous_tick) end
    cli_bridge_tick()
    if not ok then error(message, 0) end   -- lua_host counts and logs it
  end
end

mhfu.write_u32(BLOCK + FIELDS.MOVE_STATE, mhfu.move_block())
mhfu.log(string.format("[cli_bridge] ready, polling 0x%08X%s", BLOCK,
                       PORTS and "; ported monsters through mhfu_port" or ""))
