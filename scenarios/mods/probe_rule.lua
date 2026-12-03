-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe_rule.lua: one em_vhook brain rule, and its fire count as a log line a scenario counts.
-- Once a monster is wrapped it installs "stood in a hub for 30 AI frames: enter the roar, at most
-- once every 10 s" and logs "[probe_rule] fires N" whenever em_status().brain_fires changes.

local probe = require("probe")

local HUB_MAIN = 0
local ROAR = { main = 0, sub = 4 } -- brains/em75.toml: "0,4" is the roar
local STOOD = 30                   -- AI frames (30 Hz)
local COOLDOWN = 300               -- AI frames between two fires

local beat = probe.beat("probe_rule", "tick", 4)
local installed, fires = false, 0

probe.on_tick("probe_rule", function()
  beat()
  if not installed and mhfu.em_installed() then
    mhfu.em_rule(0, {
      from_mask = 1 << HUB_MAIN,
      min_frames = STOOD,
      to_main = ROAR.main,
      to_sub = ROAR.sub,
      cooldown = COOLDOWN,
    })
    installed = true
    mhfu.log("[probe_rule] rule installed")
  end
  if installed then
    local fired = mhfu.em_status().brain_fires
    if fired ~= fires then
      fires = fired
      mhfu.log(string.format("[probe_rule] fires %d", fires))
    end
  end
end)

mhfu.log("[probe_rule] ready")
