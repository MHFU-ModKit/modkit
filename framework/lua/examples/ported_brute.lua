-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- ported_brute.lua: the Brute Tigrex, ported from MHP3rd, in place of a Giadrome.
--
-- Needs, once: the port built and placed for injection, from modkit with $MHFU_DATA and
-- $MHP3RD_DATA naming the extracted games,
--     uv run mhfu-port inject ports/brute_tigrex.toml --no-mod
-- (brute_tigrex.bin in the memory stick's PLUGINS/mhfu_framework/inject/); mhfu_port.lua in
-- mods/lib/; `memory = 64` in plugin.ini.
--
-- Cold boot into the Village Elder's 2-star Giadrome quest (`mhfu go-on-quest --rank 1 --quest
-- Giadrome`). The Giadrome becomes the Brute, on a species number of its own with its model,
-- clips, hit tables and brain; the Tigrex stays as it is. The brain here only reports: framework.log shows
-- "[ported_brute] in your section, D units away" when he comes to you.
--
-- A brain can also script moves: brute:play(name) enters a host (main, sub) pair declared in
-- port.define's `moves` and shows the port's clip with it. The engine bounces or parks a pair it
-- does not enter on its own, so pick pairs that hold when forced (`mhfu census`); mhfu_port logs
-- which happened. No move is verified for this port yet.
--
-- The port.define values mirror ports/brute_tigrex.toml. A brain runs at 2 Hz, and mhfu_port owns
-- the one mhfu_tick: a mod never defines it.

require("mhfu_port").mod("ported_brute", function(port)
  local brute = port.define{
    name = "brute_tigrex",
    species = mhfu.MON_TIGREX,
    replace = { mhfu.MON_GIADROME },
    pac = "brute_tigrex.bin",
  }

  local here = false
  brute:brain(function(state)
    if state.same_section == here then return end
    here = state.same_section
    if here then
      port.log("[ported_brute] in your section, %d units away", math.floor(state.dist))
    else
      port.log("[ported_brute] left your section")
    end
  end)
end)
