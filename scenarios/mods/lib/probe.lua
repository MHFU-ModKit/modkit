-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe.lua: the one mhfu_tick of the scenario probe mods. Each mod registers a handler under its
-- own name (a reload replaces it) and the tick runs them all, so the mods can share a stick.

local probe = package.loaded.probe or {}
probe.handlers = probe.handlers or {}

---Runs `handler` on every mhfu_tick (2 Hz) as `name`; the same name again replaces it.
---@param name string
---@param handler fun()
function probe.on_tick(name, handler)
  probe.handlers[name] = handler
end

---Logs `[name] kind N` on every `every`-th call: a line a scenario's log count can see.
---@param name string
---@param kind string
---@param every integer
---@return fun() beat
function probe.beat(name, kind, every)
  local calls = 0
  return function()
    calls = calls + 1
    if calls % every == 0 then mhfu.log(string.format("[%s] %s %d", name, kind, calls)) end
  end
end

function mhfu_tick()
  for _, handler in pairs(probe.handlers) do handler() end
end

return probe
