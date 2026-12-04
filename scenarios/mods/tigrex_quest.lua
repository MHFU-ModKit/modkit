-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- tigrex_quest.lua: the Giadrome quest's monster becomes one Tigrex. A rule's dwell needs one
-- monster of the species: em_vhook keeps one dwell for all of them.

mhfu.on_quest_targets_building(function(quest)
  if quest ~= 0 and mhfu.quest_has(quest, mhfu.MON_GIADROME) then
    mhfu.quest_replace_monster(quest, mhfu.MON_GIADROME, mhfu.MON_TIGREX)
  end
end)
