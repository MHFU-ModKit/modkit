-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe_deep.lua: calls nested too deep for the stack, on each thread that runs Lua (loading, the
-- tick, events): the mod gets an error and the game goes on.

local probe = require("probe")

local function deep(text) return (text:gsub(".", deep)) end

---Nests too deep on the first of every `every` calls.
local function dive(thread, every)
  local calls = 0
  return function()
    calls = calls + 1
    if calls % every ~= 1 % every then return end
    local ok, why = pcall(deep, "x")
    mhfu.log(string.format("[probe_deep] %s: %s", thread, ok and "no error" or tostring(why)))
  end
end

dive("load", 1)()
probe.on_tick("probe_deep", dive("tick", 20))
mhfu.on_bigmonster_action_decided(dive("event", 5)) -- probe_events holds the other events
