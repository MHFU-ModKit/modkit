-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe_events.lua: big-monster events reaching Lua, as the first few log lines of each kind.
-- A handler answers nil, so the game's own choice stands.

local SHOWN = 5 -- lines per event kind; the game thread waits for every callback

local function counter(kind, describe)
  local lines = 0
  return function(...)
    lines = lines + 1
    if lines <= SHOWN then mhfu.log(string.format("[probe_events] %s %s", kind, describe(...))) end
  end
end

local spawned = counter("spawn", function(_, species, slot, health)
  return string.format("species %d slot %d hp %d", species, slot, health)
end)
local damaged = counter("damaged", function(_, species, amount, health)
  return string.format("species %d by %d to %d", species, amount, health)
end)
local died = counter("death", function(_, species, slot)
  return string.format("species %d slot %d", species, slot)
end)
local acted = counter("action", function(ctx)
  return string.format("species %d id %d", ctx.type, ctx.action_id)
end)
local noticed = counter("noticed", function(event)
  return string.format("entity %08X pair %d,%d", event.entity, event.main, event.sub)
end)

mhfu.on_bigmonster_spawn(spawned)
mhfu.on_bigmonster_damaged(damaged)
mhfu.on_bigmonster_death(died)
mhfu.on_bigmonster_action(function(ctx) acted(ctx) end)
mhfu.on_bigmonster_noticed(noticed)

mhfu.log("[probe_events] ready")
