-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe_core.lua: a heartbeat and the visible section, as log lines a scenario counts.
-- "[probe_core] tick N" every 2 s; "[probe_core] section N" when get_area_index changes.

local probe = require("probe")

local beat = probe.beat("probe_core", "tick", 4)
local section = nil

probe.on_tick("probe_core", function()
  beat()
  local now = mhfu.get_area_index()
  if now ~= section then
    section = now
    mhfu.log(string.format("[probe_core] section %d", now))
  end
end)

mhfu.log("[probe_core] ready")
