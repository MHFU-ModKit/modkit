-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
---@meta
-- The core's part of the mhfu API; each module declares its own in modules/<module>/meta.
-- tools/lua_api.py builds the registered table from all of them, so a function exists in the game
-- exactly when one declares it.

---The C bindings lua_host gives every mod, and what lua/lib/_prelude.lua adds to them.
---@class mhfu
---@field addr mhfu.addr every game address and struct offset, built on first read
mhfu = {}

---The API's version, raised whenever a declaration here changes; a mod that needs something added
---in version N checks `mhfu.api_version >= N`. A removal raises it too, so a mod tests the
---function itself (`if mhfu.x then`).
mhfu.api_version = 25

-- log, memory and world state (bind_memory.cpp) ----------------------------------------------

---Appends a line to framework.log, cut at 255 bytes; lines logged outside an area are held until
---the game is in one.
---
---```lua
---mhfu.log("[my_mod] ready, api " .. mhfu.api_version)
---```
---@param message string
function mhfu.log(message) end

---Reads the u8 at addr, unchecked: an unmapped address crashes the game.
---
---```lua
---local state = mhfu.read_u8(mhfu.addr.SCREEN_STATE)
---```
---@param addr integer
---@return integer
function mhfu.read_u8(addr) end

---Reads the u16 at addr (2-aligned), unchecked.
---@param addr integer
---@return integer
function mhfu.read_u16(addr) end

---Reads the u32 at addr (4-aligned), unchecked. lua_Integer is 32 bits, so a value from
---0x80000000 up is negative: test bits with `&`.
---
---```lua
---local ent = mhfu.entity_at(1)
---local gate = mhfu.read_u32(ent + mhfu.addr.ENTITY.FREEZE_GATE)
---local frozen = gate & 0x10000 ~= 0
---```
---@param addr integer
---@return integer
function mhfu.read_u32(addr) end

---True if addr is in user RAM; the extra-RAM window, where clones live, is not. Check a pointer
---read from the game before following it.
---
---```lua
---local ent = mhfu.entity_at(1)
---local model = mhfu.read_u32(ent + mhfu.addr.ENTITY.PMO)
---if mhfu.mem_valid(model) then mhfu.log("model at " .. model) end
---```
---@param addr integer
---@return boolean
function mhfu.mem_valid(addr) end

---The address of a zeroed block of size bytes (at most 0x4000, 64-aligned) that stays until the game
---quits, for tables the game keeps pointers into. The same name returns the same block, so a mod may
---ask again after a hot reload; nil when there is no room, or the block of that name is smaller. Four
---names at most.
---
---```lua
---local base = mhfu.reserve("my_mod", 256)
---if base then mhfu.write_u32(base, 1) end
---```
---@param name string 1 to 23 characters
---@param size integer
---@return integer?
function mhfu.reserve(name, size) end

---Writes the low 8 bits of v at addr, unchecked.
---@param addr integer
---@param v integer
function mhfu.write_u8(addr, v) end

---Writes the low 16 bits of v at addr (2-aligned), unchecked.
---@param addr integer
---@param v integer
function mhfu.write_u16(addr, v) end

---Writes v at addr (4-aligned), unchecked; a code word takes only while the JIT is cold (screen
---state 1 or 4).
---
---```lua
----- let a forced action's AI tick run again; once, not per tick
---local gate_addr = mhfu.entity_at(1) + mhfu.addr.ENTITY.FREEZE_GATE
---mhfu.write_u32(gate_addr, mhfu.read_u32(gate_addr) & ~(0x100 | 0x10000))
---```
---@param addr integer
---@param v integer
function mhfu.write_u32(addr, v) end

---Reads the f32 at addr (4-aligned), unchecked.
---
---```lua
---local ent = mhfu.entity_at(1)
---local scale = mhfu.read_f32(ent + mhfu.addr.ENTITY.SIZE_SCALE)
---```
---@param addr integer
---@return number
function mhfu.read_f32(addr) end

---Writes v as an f32 at addr (4-aligned), unchecked.
---@param addr integer
---@param v number
function mhfu.write_f32(addr, v) end

---The screen-state id; its values are listed on mhfu.addr.SCREEN_STATE (17 = in an area).
---
---```lua
---local in_area = mhfu.get_screen_state() == 17
---```
---@return integer
function mhfu.get_screen_state() end

---The visible map section, in the encoding entity_section uses.
---@return integer
function mhfu.get_area_index() end

---Quest frames left, at 30 Hz.
---
---```lua
---local seconds_left = mhfu.get_quest_timer() // 30
---```
---@return integer
function mhfu.get_quest_timer() end

---The camera eye (mhfu.addr.CAM_VIEW_EYE), about 500 units off the hunter: not his own position.
---@return number x
---@return number y
---@return number z
function mhfu.player_pos() end

---The hunter's current HP.
---@return integer
function mhfu.get_player_hp() end

---Shows every big monster on the map; repeat at 2 Hz or faster to keep them shown.
function mhfu.paint_map() end

-- entities and clones (bind_entity.cpp) ------------------------------------------------------
-- An entity is its pointer. The getters return 0 for a pointer outside RAM; the setters do nothing.

---The entity in registry slot 0..20, or 0 if the slot is empty; monsters are in 1..20.
---
---```lua
---local ent = mhfu.entity_at(1)
---if ent ~= 0 and mhfu.entity_alive(ent) then
---  mhfu.log("slot 1 is type " .. mhfu.entity_type(ent))
---end
---```
---@param slot integer
---@return integer ent
function mhfu.entity_at(slot) end

---The entity's monster type (mhfu.MON_*).
---@param ent integer
---@return integer
function mhfu.entity_type(ent) end

---Current HP.
---@param ent integer
---@return integer
function mhfu.entity_hp(ent) end

---The size multiplier.
---@param ent integer
---@return number
function mhfu.entity_size(ent) end

---Sets the size multiplier, in every copy the engine keeps of it.
---@param ent integer
---@param size number
function mhfu.entity_set_size(ent, size) end

---True while ent is in the entity registry; says nothing about its HP.
---@param ent integer
---@return boolean
function mhfu.entity_alive(ent) end

---World position.
---@param ent integer
---@return number x
---@return number y
---@return number z
function mhfu.entity_pos(ent) end

---Moves ent, its transform's translation row with it.
---
---```lua
---local ent = mhfu.entity_at(1)
---local x, y, z = mhfu.entity_pos(ent)
---mhfu.entity_set_pos(ent, x + 300, y, z)
---```
---@param ent integer
---@param x number
---@param y number
---@param z number
function mhfu.entity_set_pos(ent, x, y, z) end

---Facing: 0..0xFFFF is one turn, atan2(dx, dz).
---@param ent integer
---@return integer
function mhfu.entity_yaw(ent) end

---Sets the facing (0..0xFFFF is one turn).
---@param ent integer
---@param yaw integer
function mhfu.entity_set_yaw(ent, yaw) end

---The byte at ENTITY.ANIM_SPEED: it tracks the action playing, and 2 is part of the engage
---signature; not a real AI state.
---@param ent integer
---@return integer
function mhfu.entity_ai_state(ent) end

---True while ent has noticed a target and pursues it (ENTITY.ENGAGE >= 0.5).
---@param ent integer
---@return boolean
function mhfu.entity_engaged(ent) end

---The section the engine places ent in (get_area_index's encoding); lags a transition.
---@param ent integer
---@return integer
function mhfu.entity_section(ent) end

---Sets the section the engine places ent in.
---@param ent integer
---@param section integer
function mhfu.entity_set_section(ent, section) end

---Makes a swapped monster draw in section (pass get_area_index()) by setting what the visibility
---gate checks. Once, not every tick.
---@param ent integer
---@param section integer
function mhfu.entity_make_visible(ent, section) end

---Up to 16 live entities of one monster type, in registry order.
---
---```lua
---for _, ent in ipairs(mhfu.entities_of_type(mhfu.MON_TIGREX)) do
---  mhfu.entity_set_size(ent, 0.5)
---end
---```
---@param species integer
---@return integer[]
function mhfu.entities_of_type(species) end

---Clones source into a free registry slot, calm and sharing its model and overlay; 0 on failure.
---Needs `memory = 64` when partition RAM is short. A clone has no collision node, so it deals no damage.
---
---```lua
---local native = mhfu.entity_at(1)
---local clone = mhfu.entity_clone(native)
---if clone ~= 0 then
---  local x, y, z = mhfu.entity_pos(native)
---  mhfu.entity_set_pos(clone, x + 300, y, z)
---end
---```
---@param source integer
---@return integer ent
function mhfu.entity_clone(source) end

---Anteka's monster id.
mhfu.MON_ANTEKA = 0x45 -- MHFU_MONSTER_ANTEKA
---Popo's monster id.
mhfu.MON_POPO = 0x46 -- MHFU_MONSTER_POPO
---Tigrex's monster id.
mhfu.MON_TIGREX = 0x4B -- MHFU_MONSTER_TIGREX
---Giadrome's monster id.
mhfu.MON_GIADROME = 0x4D -- MHFU_MONSTER_GIADROME

-- the quest's big monsters (bind_quest.cpp) --------------------------------------------------
-- quest is the handle on_quest_targets_building passes; the list is editable only in that event.

---True if the quest lists species among its big monsters.
---@param quest integer
---@param species integer
---@return boolean
function mhfu.quest_has(quest, species) end

---Every from_species of the quest becomes to_species, in the list and in the objectives that hunt
---it; HP class, start area and direction stay the quest's. False if the quest has none, or hunts
---both species.
---A wave loads one species AI overlay: replace and add are false, and change nothing, when a wave
---would need two.
---
---```lua
---mhfu.on_quest_targets_building(function(quest)
---  if mhfu.quest_has(quest, mhfu.MON_GIADROME) then
---    mhfu.quest_replace_monster(quest, mhfu.MON_GIADROME, mhfu.MON_TIGREX)
---  end
---end)
---```
---@param quest integer
---@param from_species integer
---@param to_species integer
---@return boolean
function mhfu.quest_replace_monster(quest, from_species, to_species) end

---Adds species to the first wave as its second big monster, with a target group of its own, which
---is what lets it deal damage; it need not be killed. False once the wave holds two, or in a quest
---without a big monster.
---
---```lua
---mhfu.on_quest_targets_building(function(quest)
---  if mhfu.quest_monster_count(quest) < 2 then
---    mhfu.quest_add_monster(quest, mhfu.MON_TIGREX)
---  end
---end)
---```
---@param quest integer
---@param species integer
---@param x? number spawn point; 0 or nil keeps the first monster's
---@param z? number
---@return boolean
function mhfu.quest_add_monster(quest, species, x, z) end

---How many big monsters the quest lists, over all its waves.
---@param quest integer
---@return integer
function mhfu.quest_monster_count(quest) end

---The monster id of the first big-monster record, or -1.
---@param quest integer
---@return integer
function mhfu.quest_first_monster(quest) end

-- a second species number (bind_own_species.cpp) ---------------------------------------------

---A second species number that runs family's code, its model the PAC at path on the memory
---stick. One number per game start; only the Tigrex can be the family. nil once the game
---refused it. quest_add_monster and quest_replace_monster answer false for the number while
---it is not ready: claim at boot, a claim in the village waits for the quest code's next read.
---```lua
---local number = mhfu.own_species_claim(mhfu.MON_TIGREX, "ms0:/mhfu_data/port.pac")
---mhfu.on_quest_targets_building(function(quest)
---  if number then mhfu.quest_add_monster(quest, number) end
---end)
---```
---@param family integer
---@param path string
---@return integer? number
function mhfu.own_species_claim(family, path) end

---The claimed number's own hit tables, each an address of memory that stays (mhfu.reserve); one
---left out is the family's. hurtboxes, hitzones and actions are what the number's species row and
---action list word hold, attacks a word with its attack records' address, sets a table of hit volume
---set pointers: the framework writes the game's 56 first, the number's own follow. New addresses of
---attacks or sets wait for the Tigrex code's next load; call again after writing a block anew. False
---when number is not the claimed one or an address is none. While its model is refused, it has the
---family's.
---```lua
---local number = mhfu.own_species_claim(mhfu.MON_TIGREX, "ms0:/mhfu_data/port.pac")
---local sets = mhfu.reserve("port_sets", 4 * 64)
---if not mhfu.own_species_tables(number or 0, { sets = sets }) then mhfu.log("no number") end
---```
---@param number integer
---@param tables { hurtboxes: integer?, hitzones: integer?, actions: integer?, attacks: integer?, sets: integer?, movement: integer? }
---@return boolean
function mhfu.own_species_tables(number, tables) end

---The species whose code number runs: the family of the claimed number, else number.
---```lua
---mhfu.on_bigmonster_spawn(function(ent, species)
---  if mhfu.own_species_family(species) == mhfu.MON_TIGREX then mhfu.log("Tigrex code") end
---end)
---```
---@param number integer
---@return integer
function mhfu.own_species_family(number) end

-- relocated overlays and served files (bind_inject.cpp) -----------------------------------
-- file_id is the engine's file id: the extracted file number + 1.

---Loads a second em*.ovl at a fresh address, relocated, bss zeroed; once per session, and not
---wired to the engine. On failure returns nil and a negative error code (framework.log says why).
---@param path string
---@param run_inits? boolean run its static initializers
---@return integer? base the footprint's start
---@return integer load_or_err the relocated load address, or the error code
---@return integer? delta
function mhfu.load_relocated_overlay(path, run_inits) end

---Serves the file at path for engine file file_id: when the game loads that file into one of its
---file slots (big and small monster, stage and NPC model PACs), it gets these bytes. A file
---larger than the game's is taken only for monster and stage PACs in a quest that still has the
---room, else the game's own is loaded and framework.log says so. An edited file shows at its next
---load; another path for a file already registered holds from the next quest.
---
---```lua
---local ok = mhfu.inject_register(6186, "ms0:/PSP/PLUGINS/mhfu_framework/inject/tigrex.bin")
---if not ok then mhfu.log("inject_register failed") end
---```
---@param file_id integer
---@param path string
---@return boolean ok
function mhfu.inject_register(file_id, path) end

---Whether the last load of engine file file_id gave the file at path. False before any load, when
---the file is registered with another path or not at all, and after a load that gave the game's
---own (a refusal or a failure): what belongs to the served file then stays off.
---
---```lua
---if not mhfu.inject_served(6186, "ms0:/PSP/PLUGINS/mhfu_framework/inject/tigrex.bin") then return end
---```
---@param file_id integer
---@param path string as given to inject_register
---@return boolean served
function mhfu.inject_served(file_id, path) end

-- input (bind_input.cpp) ---------------------------------------------------------------------

---The controller now.
---
---```lua
---local pressed, stick_x, stick_y = mhfu.buttons()
---if pressed & mhfu.CTRL_SELECT ~= 0 then mhfu.log("select held") end
---```
---@return integer buttons the mhfu.CTRL_* bits held
---@return integer lx stick x, 0..255, centred near 128
---@return integer ly stick y, 0..255, centred near 128
function mhfu.buttons() end

---The SELECT bit of `mhfu.buttons()`.
mhfu.CTRL_SELECT = 0x0001 -- PSP_CTRL_SELECT
---The START bit of `mhfu.buttons()`.
mhfu.CTRL_START = 0x0008 -- PSP_CTRL_START
---The d-pad up bit of `mhfu.buttons()`.
mhfu.CTRL_UP = 0x0010 -- PSP_CTRL_UP
---The d-pad right bit of `mhfu.buttons()`.
mhfu.CTRL_RIGHT = 0x0020 -- PSP_CTRL_RIGHT
---The d-pad down bit of `mhfu.buttons()`.
mhfu.CTRL_DOWN = 0x0040 -- PSP_CTRL_DOWN
---The d-pad left bit of `mhfu.buttons()`.
mhfu.CTRL_LEFT = 0x0080 -- PSP_CTRL_LEFT
---The L trigger bit of `mhfu.buttons()`.
mhfu.CTRL_L = 0x0100 -- PSP_CTRL_LTRIGGER
---The R trigger bit of `mhfu.buttons()`.
mhfu.CTRL_R = 0x0200 -- PSP_CTRL_RTRIGGER
---The triangle bit of `mhfu.buttons()`.
mhfu.CTRL_TRIANGLE = 0x1000 -- PSP_CTRL_TRIANGLE
---The circle bit of `mhfu.buttons()`.
mhfu.CTRL_CIRCLE = 0x2000 -- PSP_CTRL_CIRCLE
---The cross bit of `mhfu.buttons()`.
mhfu.CTRL_CROSS = 0x4000 -- PSP_CTRL_CROSS
---The square bit of `mhfu.buttons()`.
mhfu.CTRL_SQUARE = 0x8000 -- PSP_CTRL_SQUARE

-- events (events.cpp) ------------------------------------------------------------------------
-- Each event holds one Lua handler: a second mhfu.on_X(callback) replaces the first, and priority
-- only orders it against C subscribers (higher first; the first call's stays). The game thread
-- waits for every callback but spawn, death and damaged's, so keep them short. "Register at load":
-- the event's code patch lands at the next title or menu screen.

---Calls callback while the quest builds its monster list, before the models load: where
---quest_replace_monster and quest_add_monster go. Register at load.
---@param callback fun(quest: integer)
---@param priority? integer
function mhfu.on_quest_targets_building(callback, priority) end

---Calls callback when a big monster enters the entity registry (5 Hz poll).
---
---```lua
---mhfu.on_bigmonster_spawn(function(ent, species, slot, health)
---  mhfu.log(string.format("type %d spawned in slot %d with %d HP", species, slot, health))
---end)
---```
---@param callback fun(ent: integer, species: integer, slot: integer, health: integer)
---@param priority? integer
function mhfu.on_bigmonster_spawn(callback, priority) end

---Calls callback once when a big monster's HP reaches 0 (5 Hz poll).
---@param callback fun(ent: integer, species: integer, slot: integer)
---@param priority? integer
function mhfu.on_bigmonster_death(callback, priority) end

---Calls callback when a big monster's HP dropped since the last 5 Hz poll (hits in between add up),
---after the engine's own flinch; intercept that with on_bigmonster_action.
---@param callback fun(ent: integer, species: integer, amount: integer, health: integer, slot: integer)
---@param priority? integer
function mhfu.on_bigmonster_damaged(callback, priority) end

---Calls callback after a species AI overlay is copied in and before the JIT translates it: the window
---to patch overlay code. Register at load.
---@param callback fun()
---@param priority? integer
function mhfu.on_ai_overlay_loaded(callback, priority) end

---callback returns the action id the executor runs, which the engine fans out to every body slot. It
---moves the ANIMATION only, not the move and its damage (em_request). Register at load.
---
---```lua
---local SPIN = 43 -- a Tigrex's spin clip; a1 ids are per species
---
---mhfu.on_bigmonster_action(function(ctx)
---  if ctx.type == mhfu.MON_TIGREX and ctx.action_id == 5 then return SPIN end
---  return nil
---end)
---```
---@param callback fun(ctx: mhfu.ActionCtx): integer?
---@param priority? integer
function mhfu.on_bigmonster_action(callback, priority) end

---What on_bigmonster_action passes. Check type: other entities use the executor too.
---@class mhfu.ActionCtx
---@field entity integer
---@field type integer monster type
---@field action_id integer the action the engine asked for
