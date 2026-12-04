-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- native_host.lua: the quest's Giadrome becomes a Tigrex, nothing else. A scenario's
-- `build.native_mods` puts it on the stick where a port would ride (`--port` absent): the host
-- species a port replaces the Giadrome with, native, as the baseline of the port's numbers.

local TIGREX, GIADROME = mhfu.MON_TIGREX, mhfu.MON_GIADROME

mhfu.on_quest_targets_building(function(quest)
  if quest ~= 0 and mhfu.quest_has(quest, GIADROME) then
    mhfu.quest_replace_monster(quest, GIADROME, TIGREX)
    mhfu.log("[native_host] the Giadrome became a Tigrex")
  end
end)

mhfu.log("[native_host] ready")
