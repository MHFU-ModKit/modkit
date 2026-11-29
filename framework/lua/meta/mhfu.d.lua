-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
---@meta
-- The declaration of the mhfu API: tools/lua_api.py builds the registered table from it, so a
-- function exists in the game exactly when it is declared here.

---The C bindings lua_host gives every mod, and what lua/lib/_prelude.lua adds to them.
---@class mhfu
---@field addr mhfu.addr every game address and struct offset, built on first read
mhfu = {}

---The API's version, raised whenever a declaration here changes; a mod that needs something added
---in version N checks `mhfu.api_version >= N`.
mhfu.api_version = 11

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

-- entities, clones and collision nodes (bind_entity.cpp) -------------------------------------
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
---signature (entity_force_aggro); not a real AI state.
---@param ent integer
---@return integer
function mhfu.entity_ai_state(ent) end

---Writes the byte entity_ai_state reads; the next action the engine installs overwrites it.
---@param ent integer
---@param state integer
function mhfu.entity_set_ai_state(ent, state) end

---True while ent has noticed a target and pursues it (ENTITY.ENGAGE >= 0.5).
---@param ent integer
---@return boolean
function mhfu.entity_engaged(ent) end

---Writes ENTITY.ENGAGE as 1.0 or 0.0; the engine rewrites it every frame.
---@param ent integer
---@param engaged boolean
function mhfu.entity_set_engaged(ent, engaged) end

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

---Engages ent on the point x, y, z as the engine does, for where its own target resolver finds
---nothing: pursuit vector, ENGAGE, ai state 2 and the acquired flag in one go.
---@param ent integer
---@param x number
---@param y number
---@param z number
function mhfu.entity_force_aggro(ent, x, y, z) end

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
---Needs `memory = 64` when partition RAM is short. A clone deals no damage until it has a node.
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

---Gives clone ent a collision node copied from a native's node template, so it can damage the
---hunter; 0 on failure. A nonzero uid becomes the node id (16 at most; a large one crashes).
---Once per clone.
---
---```lua
---local native = mhfu.entity_at(1)
---local clone = mhfu.entity_clone(native)
---local node = mhfu.node_clone(mhfu.node_of(native), clone, 1)
---if node == 0 then mhfu.log("the clone has no node and deals no damage") end
---```
---@param template integer
---@param ent integer
---@param uid integer
---@return integer node
function mhfu.node_clone(template, ent, uid) end

---ent's collision node, or 0: without one it cannot deal damage.
---@param ent integer
---@return integer node
function mhfu.node_of(ent) end

---True while node is reachable from the collision list's head.
---@param node integer
---@return boolean
function mhfu.node_linked(node) end

---Re-inserts node into the collision list after a section change; true if it had to.
---@param node integer
---@return boolean
function mhfu.node_relink(node) end

---Copies ent's position into node.
---@param node integer
---@param ent integer
function mhfu.node_sync(node, ent) end

---Unlinks node; call before its clone goes away, since a dangling node crashes the game.
---@param node integer
function mhfu.node_detach(node) end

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

---Retags monster from_species as to_species in place, so the engine loads to_species natively; false
---if from_species is missing or to_species's record layout is unknown (only Tigrex's is known).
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

---Adds species as another big monster in its own target group, which is what lets it deal
---damage; false once the groups are taken or for an unknown layout (only Tigrex's is known).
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
---@param x? number spawn point; 0 or nil keeps the source record's
---@param z? number
---@return boolean
function mhfu.quest_add_monster(quest, species, x, z) end

---How many big monsters the quest lists (8 at most).
---@param quest integer
---@return integer
function mhfu.quest_monster_count(quest) end

---The monster id of the first big-monster record, or -1.
---@param quest integer
---@return integer
function mhfu.quest_first_monster(quest) end

-- relocated overlays and model injection (bind_inject.cpp) -----------------------------------
-- file_id is the engine's file id: the extracted file number + 1.

---Loads a second em*.ovl at a fresh address, relocated, bss zeroed; once per session, and not
---wired to the engine. On failure returns nil and a negative error code (framework.log says why).
---@param path string
---@param run_inits? boolean run its static initializers
---@return integer? base the footprint's start
---@return integer load_or_err the relocated load address, or the error code
---@return integer? delta
function mhfu.load_relocated_overlay(path, run_inits) end

---Replaces a big-monster PAC as the game loads it, with no disk edit: the PAC at path overwrites
---the raw buffer that byte-matches <path>.orig (same size), again whenever the file changes.
---
---```lua
---local ok = mhfu.inject_register(6186, "ms0:/PSP/PLUGINS/mhfu_framework/inject/tigrex.bin")
---if not ok then mhfu.log("inject_register failed") end
---```
---@param file_id integer
---@param path string
---@return boolean ok
function mhfu.inject_register(file_id, path) end

---inject_register for a PAC larger than the engine's buffer: the load reads grown_path from extra
---RAM instead, and orig_path (the unedited PAC) recognises the engine's buffer.
---@param file_id integer
---@param grown_path string
---@param orig_path string
---@return boolean ok
function mhfu.inject_relocate(file_id, grown_path, orig_path) end

---Re-reads file_id's PAC now, ignoring its mtime; returns the overwrites so far, 0 if file_id is
---unknown or the read failed.
---@param file_id integer
---@return integer
function mhfu.inject_now(file_id) end

---The overwrites of file_id so far, 0 if it is unknown.
---@param file_id integer
---@return integer
function mhfu.inject_locate(file_id) end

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

-- AI (bind_ai.cpp) ---------------------------------------------------------------------------

---What the vt[8] picker last returned for input on this monster type (a per-run pointer for
---Tigrex), or 0 before it picked it once: a valid answer for on_bigmonster_action_decided.
---
---```lua
---local ptr = mhfu.action_ptr_for(mhfu.MON_TIGREX, 1)
---if ptr == 0 then mhfu.log("the picker has not chosen for this input yet") end
---```
---@param species integer
---@param input integer
---@return integer
function mhfu.action_ptr_for(species, input) end

-- em_vhook, the big-monster vtable seams (bind_em.cpp) ---------------------------------------
-- A behaviour pair (main, sub) is the MOVE a big monster runs, hitbox and damage included.
-- While a tail cut waits for its drop (em75's (4,4), on a model with the dropped tail's mesh 1),
-- requests, plays, own moves and rules wait with it; events seen meanwhile reach rules after it.

---True while a big monster's vtable is wrapped: from its spawn to the next quest.
---@return boolean
function mhfu.em_installed() end

---Enters (main, sub) on the next AI frame through the engine's own dispatcher, so the pair is
---provisioned like a native one; false while nothing is wrapped.
---
---```lua
---if mhfu.em_installed() then
---  mhfu.em_request(3, 27) -- the roar, on the next AI frame
---end
---```
---@param main integer
---@param sub integer
---@param mode? integer the enter-action's mode argument, default 0
---@return boolean
function mhfu.em_request(main, sub, mode) end

---Substitution slot 0..3: the engine's own choice with main in from_mask (bit k = main k) and sub
---from_sub (or mhfu.EM_ANY) is entered as (to_main, to_sub) instead, count times.
---
---```lua
----- the first time the engine picks a pair of main 2, enter the roar instead
---mhfu.em_substitute(0, 1 << 2, mhfu.EM_ANY, 3, 27, 1)
---```
---@param slot integer
---@param from_mask integer
---@param from_sub integer
---@param to_main integer
---@param to_sub integer
---@param count integer mhfu.EM_UNLIMITED for a standing entry, 0 clears the slot
---@return true
function mhfu.em_substitute(slot, from_mask, from_sub, to_main, to_sub, count) end

---Rule slot 0..mhfu.addr.EM_CFG.RULES_COUNT-1: a brain rule the AI step checks every frame (30 Hz),
---with no Lua in the loop. A rule that cannot hold (no trigger, an op or a board index it does not
---know) is cleared and logged.
---
---```lua
----- far from the hunter for 2 s of AI frames: roar, at most once every 30 s
---mhfu.em_rule(0, { from_mask = 1 << 0, min_frames = 60, dist_lo = 1500,
---                  to_main = 3, to_sub = 27, cooldown = 900 })
---```
---@param slot integer
---@param rule mhfu.EmRule? nil clears the slot
---@return true
function mhfu.em_rule(slot, rule) end

---Drops every substitution, rule and pending request, and sets the sever gate and natural rage
---back to any HP and on.
---@return true
function mhfu.em_clear() end

---The seam's counters and its last enter-actions.
---
---```lua
---local status = mhfu.em_status()
---mhfu.log("rule fires " .. status.brain_fires .. ", last pair " .. status.last_main .. "," .. status.last_sub)
---```
---@return mhfu.EmStatus
function mhfu.em_status() end

---A port's tail tip: each `{ joint, carrier }` gets the carrier's pose every frame after the
---species brain, on every monster of the wrapped species, until the tail drops; at most 8 pairs,
---`{}` clears. False while nothing is wrapped or for more pairs. Dropped at the quest's end.
---@param pairs integer[][]
---@return boolean
function mhfu.em_tip(pairs) end

---Any sub state, for `mhfu.em_substitute` and `mhfu.em_rule`.
mhfu.EM_ANY = 0xFE -- MHFU_EM_SUB_ANY
---A fire budget that never runs out (-1 in the 32-bit lua_Integer).
mhfu.EM_UNLIMITED = -1 -- MHFU_EM_UNLIMITED

---"In a pair from `from_mask`/`from_sub` for `min_frames`, the hunter's XZ distance in
---[dist_lo, dist_hi) -> enter (to_main, to_sub, mode)"; every field is optional.
---@class mhfu.EmRule
---@field from_mask? integer bit k: may fire from main state k; default 0, never
---@field from_sub? integer exact sub, default mhfu.EM_ANY
---@field to_main? integer default 0
---@field to_sub? integer default 0
---@field mode? integer default 0
---@field min_frames? integer frames the pair must have stood, default 0
---@field dist_lo? number default 0
---@field dist_hi? number default 1e9
---@field receding? boolean only while the distance grows
---@field closing? boolean only while the distance shrinks
---@field cooldown? integer frames between two fires, default 0
---@field count? integer fires allowed, default mhfu.EM_UNLIMITED
---@field from_move? integer own move slot (`mhfu.em_move`): fires while it plays, its AI frames the dwell; a pair rule waits while any move plays
---@field play_move? integer own move slot played instead of entering (to_main, to_sub)

---What `mhfu.em_status()` returns.
---@class mhfu.EmStatus
---@field installed boolean
---@field ai_ticks integer AI frames seen
---@field act_enters integer enter-actions seen
---@field last_main integer the last pair entered
---@field last_sub integer
---@field frames integer frames the current pair has stood
---@field dist number the hunter's XZ distance at the last measurement
---@field sub_hits integer substitutions made
---@field sub_landed integer substitutions whose pair reached the state cells
---@field sub_last_main integer the last substituted enter-action, before the rewrite
---@field sub_last_sub integer
---@field sub_last_mode integer
---@field brain_fires integer rule fires
---@field events_muted integer animation-event steps a move skipped (its host_attacks off)
---@field tip_pairs integer the tail tip's pairs in force (`mhfu.em_tip`)
---@field tip_copies integer frames the tip was posed
---@field cut_waits integer AI frames the tail cut held requests, plays and rules for its drop
---@field vars integer[] the board's counters, by index + 1
---@field broken integer the board's broken parts, bit k: part k
---@field sever_pct integer `mhfu.em_sever_gate`'s percent, 0 off
---@field gate_refused integer tail cuts the gate refused
---@field natural_rage boolean `mhfu.em_natural_rage`
---@field req_pending integer 1 while a request waits for its AI frame
---@field req_done integer requests entered
---@field req_main integer the last request's pair
---@field req_sub integer
---@field own_enters integer AI script enters of `mhfu.addr.OWN_MOVE_MAIN`, whether the slot held a move or not
---@field own_last? integer the slot of the last that played, nil for none
---@field ring mhfu.EmEnter[] the last 8 enter-actions, oldest first
---@field rule_fired integer[] fires per rule slot
---@field rule_left integer[] budget left per rule slot
---@field sub_left integer[] budget left per substitution slot

---One enter-action in `mhfu.EmStatus.ring`.
---@class mhfu.EmEnter
---@field main integer
---@field sub integer
---@field mode integer
---@field subst integer nonzero if a substitution rewrote it

-- screen capture (bind_capture.cpp) ----------------------------------------------------------

---Starts or stops streaming the framebuffer on its own thread; the options apply only when
---starting with scale given. Returns whether it runs.
---
---```lua
---local running = mhfu.capture(true, 2, 100)
---```
---@param enabled boolean
---@param scale? integer 1 full size, 2 half (default), up to 4
---@param interval_ms? integer between frames, default 66 (about 15 fps)
---@param path? string default host0:/cap/stream.bin (psplink usbhostfs)
---@return boolean
function mhfu.capture(enabled, scale, interval_ms, path) end

---The capture's state.
---@return boolean active
---@return integer frames written
---@return integer kb written
---@return integer last_err the last error code, 0 for none
function mhfu.capture_status() end

-- combat for clones and scripted movesets (combat.cpp) ---------------------------------------

---Runs the engine's attack resolution (timers, hitboxes, damage) for ent, which the engine does
---only for its ~2 managed combatants. Only from an override callback, never from mhfu_tick.
---@param ent integer
function mhfu.resolve_attack(ent) end

---World position of bone in ent's loaded skeleton; nothing for a bad entity or bone.
---
---```lua
---local x, y, z = mhfu.bone_pos(mhfu.entity_at(1), 5)
---if not x then mhfu.log("no such bone") end
---```
---@param ent integer
---@param bone integer 0..255, the loaded skeleton's numbering
---@return number? x
---@return number? y
---@return number? z
function mhfu.bone_pos(ent, bone) end

---Spawns engine effect effect_id at ent's bone. 0 means not spawned, which is what happens while
---ent is outside the hunter's section, not a bad id. Only from an override callback.
---@param ent integer
---@param effect_id integer
---@param bone? integer default 0, the loaded skeleton's numbering
---@return integer handle
function mhfu.spawn_effect(ent, effect_id, bone) end

---Experimental: runs each clones_set clone's AI tick and attack resolver alongside the native's,
---so clones fight. Its code patch lands only at a title or menu screen, so enable it at load. It
---can crash the game.
---
---```lua
----- register at load; experimental
---local clone = mhfu.entity_clone(mhfu.entity_at(1))
---mhfu.clones_set({ clone })
---mhfu.clone_combat(true)
---```
---@param enable boolean
function mhfu.clone_combat(enable) end

---The clone pointers clone_combat and combat_nodes drive (12 at most, zeros skipped); {} stops.
---@param clones integer[]
function mhfu.clones_set(clones) end

---Points the monster manager at the combat-node wrapper, and again whenever a quest reload reverts
---it; call each tick while combat_nodes is on.
function mhfu.combat_swap() end

---Arms or disarms a collision node per clone each frame, copied from an engaged native Tigrex's,
---so clones damage the hunter; needs combat_swap.
---@param enable boolean
function mhfu.combat_nodes(enable) end

---Does nothing; combat_swap does its work.
---@deprecated
function mhfu.combat_register_all() end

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

---callback returns the body slot the slot loop processes next (current is the engine's); one outside
---0..ctx.count-1 is ignored. Register at load.
---@param callback fun(ctx: mhfu.SlotCtx, current: integer): integer?
---@param priority? integer
function mhfu.on_bigmonster_slot_picked(callback, priority) end

---callback returns the input the vt[8] picker reads instead of ctx.input. Fires for one body slot only,
---so forcing here desyncs the body: force with on_bigmonster_action.
---@param callback fun(ctx: mhfu.PickCtx): integer?
---@param priority? integer
function mhfu.on_bigmonster_action_input(callback, priority) end

---callback returns the vt[8] picker's outcome instead of value: a u16 action id for Popo, Anteka and
---Giadrome, a per-run pointer for Tigrex (action_ptr_for), never a small literal.
---@param callback fun(ctx: mhfu.PickCtx, value: integer): integer?
---@param priority? integer
function mhfu.on_bigmonster_action_decided(callback, priority) end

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

---What the vt[8] picker events pass.
---@class mhfu.PickCtx
---@field entity integer
---@field type integer monster type
---@field slot integer body slot
---@field input integer the slot's picker input

---What on_bigmonster_slot_picked passes.
---@class mhfu.SlotCtx
---@field entity integer
---@field type integer monster type
---@field slot integer the slot the loop started from
---@field count integer body slots

-- the move player (bind_move.cpp) ----------------------------------------------------------
-- A big monster plays one of its executor entries as a move of its own, on the AI step em_vhook
-- wraps: the clip on every body part, attacks at clip frames, the native AI back at the end.

---Starts a move on ent at its next AI step, ending one it plays; false while nothing is wrapped.
---`spec` is a table, or the address of a MOVE struct in memory (the debug bridge's, FORCE in it).
---Asked while the monster's notice runs (`mhfu.monster_state(ent).noticing`), it waits up to 450
---AI frames for the roar and combat entry, unless `force`.
---
---```lua
---mhfu.move_play(mhfu.entity_at(1), { entry = 43, length = 90 })
---```
---@param ent integer
---@param spec mhfu.Move|integer
---@param force? boolean
---@return boolean
function mhfu.move_play(ent, spec, force) end

---Ends the running move at the next AI step; the carrier pair keeps running and hands off itself.
---@return true
function mhfu.move_stop() end

---The move player's state: the move it runs or ran last, and what happened.
---@return mhfu.MoveStatus
function mhfu.move_status() end

---The move player's block (struct MOVE_STATE), for a debugger; 0 before the framework's init.
---@return integer
function mhfu.move_block() end

---A move for `mhfu.move_play`; every field but `entry` is optional.
---@class mhfu.Move
---@field entry integer executor entry: the clip
---@field length? integer AI frames from the clip's dispatch (the blend's among them), default 0 = until the clip ends or `stop`
---@field start? integer clip frame the clip starts at, default 0 = its first; an attack before it never spawns
---@field stop? integer clip frame the move ends at, when `part`'s cursor reaches it, whatever the blend and the cursor's rate; default 0 = none
---@field aim_out? integer AI frames, 0..255, default 0 = none: when this move hands over in place (`after` on its carrier), the angle still to turn to the target at the switch is spread linearly into the entity's own yaw over the successor's first `aim_out` AI frames, on top of its own steering
---@field carrier? integer[] { main, sub } the native pair the move rides, default { 0, 2 }
---@field back? integer[] { main, sub, mode } entered at the end, default none
---@field skip? boolean the host AI step skips while the clip plays, except on a hit
---@field part? integer body part whose cursor times the attacks, default 0
---@field attacks? integer[][] up to 4 { frame, id, end? }: attack id spawned at clip frame `frame`, its node ended at `end` (or when the move ends first); without `end` it lives as its record says
---@field spawner? integer the species' attack spawner, default the Tigrex's
---@field host_attacks? boolean keep the host entry's own attacks and effects at its clip frames (MONSTER_VTABLE.ANIM_EVENTS); default off while the move plays
---@field steer? mhfu.MoveSteer how it turns and stops; default no turn, no walls

---How a move turns and stops (mhfu/steer.h); every field is optional.
---@class mhfu.MoveSteer
---@field curve? string YAW while the clip plays: the entry's string in `<port>_turns.lua`
---@field turn? "still"|"hunter"|"away"|"fixed"|"aim" also: toward or away from the target (ENTITY.TARGET, the player without one) at `rate`, or `total` over `frames`; "aim" scales `code_turn` to turn exactly the angle to the target on the first playing frame (it needs one)
---@field rate? integer YAW units an AI frame toward or away at clip speed 1, times the clip's speed / 2 in play; default 64 (the Tigrex charge's)
---@field window? integer[] { from, to }: clip frames, 0 <= from < to, in which "hunter" and "away" turn (the donor turns inside a window), or across which "fixed" spreads `total` by the clip cursor; default the whole move
---@field total? number degrees for "fixed", positive the way YAW grows
---@field frames? integer AI frames "fixed" spreads `total` over, without a `window`
---@field walls? boolean a wall ahead ends the move; a class-2 one enters `stuck`
---@field dir? number degrees of the travel against YAW, which sectors count as ahead; default 0
---@field stuck? integer[] { main, sub, mode } entered on a class-2 wall, default { 0, 6, 1 }
---@field travel? string the move's own travel by code, as the port's moves module writes it: 8 hex digits a sample, x then z as 16 bits each in 1/mhfu.addr.STEER_TRAVEL_SCALE world units, cumulative, every mhfu.addr.STEER_KEY_STEP clip frames from the move's `start`, at most mhfu.addr.STEER_SAMPLES; each AI frame moves the monster by the curve's change since the cursor's last frame, in its frame at the first playing frame (x its left, z forward), scaled by its size, held past the last sample
---@field code_turn? string the move's code turn, the donor's entity-yaw curve: 4 hex digits a value, a signed 16 bits of YAW units turned since the move's `start`, cumulative, every mhfu.addr.STEER_KEY_STEP clip frames, at most mhfu.addr.STEER_TURNS; each AI frame the entity's own yaw moves by the curve's change since the cursor's last frame (times the scale: 1, or for "aim" the angle to the target over the curve's total), held past the last value; the clip's facing (`curve`) rides on top
---@field lunge? mhfu.MoveLunge travel toward the target, by the target's distance when the move begins

---A move's lunge (mhfu.MoveSteer.lunge): over the clip frames `window` (lo, hi] the monster moves 0 units while the target's XZ distance `d` is under `near`, else `base + range * min((d - near) / span, 1)` along the bearing to the target at the first playing frame, in world axes, spread by the clip cursor; `near`, `span`, `base` and `range` are times the monster's size.
---@class mhfu.MoveLunge
---@field window integer[] { lo, hi }: clip frames, 0 <= lo < hi
---@field near? number default 0
---@field span? number default 0, which counts as the whole range
---@field base? number default 0, negative away from the target
---@field range? number default 0

---What `mhfu.move_status()` returns.
---@class mhfu.MoveStatus
---@field started integer moves started since boot
---@field pending integer 1 while a move waits for its AI step
---@field state integer 0 idle, 1 entering the carrier, 2 playing, 3 reading the successor, 4 done
---@field end_reason integer a MOVE_END code: its name is mhfu.addr.MOVE_END[end_reason]
---@field entity integer
---@field entry integer
---@field frames integer AI frames since the clip's dispatch
---@field skipped integer host AI steps skipped
---@field end_main integer the pair after the end
---@field end_sub integer
---@field end_frame integer
---@field peak number[] per body part, the furthest cursor of the move's clip
---@field clip_end number[] per body part, the clip's last frame
---@field spawns mhfu.MoveSpawn[] one per attack, in order
---@field waited integer AI frames the last move asked for waited for the monster's notice
---@field reactions integer reactions replaced since boot (`mhfu.move_react`)
---@field react_entity integer the monster whose reaction is replaced, 0 none
---@field react_parts integer ENTITY.FLINCH_MASK of the last replaced reaction
---@field react_part integer ENTITY.MOST_DAMAGED_PART then
---@field react_main integer the pair the engine would have entered
---@field react_sub integer

---A spawned attack in `mhfu.MoveStatus.spawns`.
---@class mhfu.MoveSpawn
---@field frame integer AI frame of the spawn, -1 if it never spawned
---@field cursor number the timing part's cursor then
---@field node integer the attack node, 0 out of section
---@field ended integer AI frame the move ended the node at, -1 if it did not
---@field ended_state integer the node's state then: 1 or 2 ended, 0 it had ended itself, 255 no longer the move's

-- own moves: a port's moves by slot, played by the move player (bind_em.cpp) ------------------
-- The em_vhook brain plays one, in C on the AI step, when asked (em_play), when the move before
-- it ends and names it (`after`), or when a rule says (EmRule.play_move).

---Own move slot 0..mhfu.addr.EM_MOVES.MOVES_COUNT-1 plays `spec`; `spec.after` is the slot played when it ends on its clip, its
---length, its stop or a wall. False for a bad slot or no room left for its turn keys, travel
---samples or lunge.
---
---```lua
----- slot 0 plays the spin clip, then slot 1 in place
---mhfu.em_move(0, { entry = 43, after = 1 })
---mhfu.em_move(1, { entry = 44 })
---```
---@param slot integer
---@param spec mhfu.OwnMove
---@return boolean
function mhfu.em_move(slot, spec) end

---Empties every own move slot and every combo.
---@return true
function mhfu.em_moves_clear() end

---Combo `id` (mhfu.addr.OWN_MOVES..255): an AI script's `enter 16 id 0` plays own move slot `first`
---on em75's hub, then slot `next_slot` in place when `first` ends (as an `after` on the same carrier
---does), in place of `first`'s own `after`. Only that play follows: any other play of `first`, a
---reaction, a stop or a replacement drops the second. False for an id outside OWN_MOVES..255, an
---empty slot, or a `first` that does not ride the hub; register after the moves, which
---`mhfu.em_moves_clear` empties along with the combos.
---
---```lua
---mhfu.em_combo(mhfu.addr.OWN_MOVES, 0, 1) -- `enter 16 OWN_MOVES` in the script
---```
---@param id integer
---@param first integer
---@param next_slot integer
---@return boolean
function mhfu.em_combo(id, first, next_slot) end

---Plays own move `slot` (or combo `id`, OWN_MOVES..255) on ent at its next AI step; false while
---nothing is wrapped or the slot is empty or the combo none. `force` starts it while the monster's
---notice runs, as `mhfu.move_play`'s.
---
---```lua
---if mhfu.em_play(mhfu.entity_at(1), 0) then mhfu.log("own move 0 asked") end
---```
---@param ent integer
---@param slot integer
---@param force? boolean
---@return boolean
function mhfu.em_play(ent, slot, force) end

---The slot of the own move the move player is playing, -1 if none of ours.
---@return integer
function mhfu.em_playing() end

---The own moves' state.
---@return mhfu.OwnMovesStatus
function mhfu.em_moves_status() end

---An own move for `mhfu.em_move`: a `mhfu.Move` and the slot after it.
---@class mhfu.OwnMove: mhfu.Move
---@field after? integer own move slot played when this one ends on its clip, its length, its stop or a wall

---What `mhfu.em_moves_status()` returns.
---@class mhfu.OwnMovesStatus
---@field block integer the registry (struct EM_MOVES)
---@field playing integer the slot the move player is playing, -1 none of ours
---@field last integer the slot of its current or last move, -1 none of ours
---@field plays integer own moves started
---@field chained integer of them by `after`
---@field keys integer turn keys in use
---@field samples integer travel samples in use
---@field turns integer code-turn values in use
---@field lunges integer lunges in use

-- fatigue (bind_em.cpp, include/mhfu/fatigue.h) ---------------------------------------------------
-- MHFU has no fatigue and its AI script cannot count. A stamina for the wrapped species' monster is
-- kept in C: charged when it enters a pair and when one of our own moves starts, and shown to the
-- script as gauge A low (`if_gauge_a_low`), which em75 never tests otherwise. Do not arm it on a
-- species whose AI step drains gauge A itself (ENTITY.GAUGE_A).

---Arms the stamina helper for the board's monster, from its next AI step; nil turns it off. The
---same settings again change nothing, a stamina included. False for settings it refuses (logged),
---or too many pairs. A cost halves at low HP, is not charged while the monster is enraged or
---tired, and a negative one gives stamina back; at 0 a tired spell begins.
---
---```lua
----- the spin costs 300 of 1000 stamina; at 0 the monster is tired for 15 s
---mhfu.em_fatigue({ max = 1000, tired = 450, pairs = { { 4, 0, 300 } } })
---```
---@param settings? mhfu.Fatigue
---@return boolean
function mhfu.em_fatigue(settings) end

---The stamina helper's state.
---@return mhfu.FatigueStatus
function mhfu.em_fatigue_status() end

---Settings for `mhfu.em_fatigue`; every field is optional.
---@class mhfu.Fatigue
---@field max? integer stamina maximum, 1..30000, default 1000
---@field starts? integer[] { a, b }: stamina at the monster's first AI step, one of them by chance; default { max, max }
---@field tired? integer AI frames a tired spell lasts, default 2250 (75 s at 30 fps)
---@field refill? integer stamina when it ends, 1..max, default max / 2
---@field low_hp? integer costs halve at or below this HP percent; default 0, never
---@field calm? boolean the species' own anger starts no rage while tired (`mhfu.em_natural_rage`)
---@field pairs? integer[][] up to `mhfu.addr.FATIGUE_CFG.PAIRS_COUNT` of { main, sub, cost }: the cost of entering a pair
---@field own? table<integer, integer> the cost of starting an own move, by slot (a `mhfu_port` module may key it by the move's name)

---What `mhfu.em_fatigue_status()` returns.
---@class mhfu.FatigueStatus
---@field armed boolean
---@field stamina integer the board's monster's, 0 until its first AI step after arming
---@field tired boolean in a tired spell: gauge A reads low
---@field left integer AI frames of the spell left
---@field charges integer costs charged
---@field spells integer tired spells begun
---@field gauge integer gauge A as the helper last wanted it

-- charge (bind_em.cpp, include/mhfu/charge.h) ---------------------------------------------------
-- MHP3rd's Zinogre charges up a gauge, transforms at 100 and stays charged until hits wear it
-- out; its script asks the species "charged" (query `mhfu.addr.CHARGE_QUERY_CHARGED`) and "the
-- cooldown runs" (`CHARGE_QUERY_COOLDOWN`), which em75 answers 0 to. The helper keeps that state in
-- C for the wrapped species' monster and answers those two queries to the AI script's
-- `switch_query` (the species' query slot is wrapped); any other query, and any other monster, gets
-- the species' own answer.

---Arms the charge helper for the board's monster, from its next AI step; nil turns it off. The
---gauge gains when the move player starts a charge-up (`ups`, by the monster's HP), a hit chips
---the gauge (not charged) or the durability (charged), a full gauge plays the transform own move
---once the move player is idle, durability 0 or a discharge pair discharges. False for settings it
---refuses (logged), too many ups or pairs, or when the query slot could not be wrapped. The same
---settings again change nothing, the state included.
---
---```lua
---mhfu.em_charge({ chip_gauge = 5, chip_durability = 10, cooldown_out = 900 })
---```
---@param settings? mhfu.Charge
---@return boolean
function mhfu.em_charge(settings) end

---The charge helper's state.
---@return mhfu.ChargeStatus
function mhfu.em_charge_status() end

---Settings for `mhfu.em_charge`; every field is optional.
---@class mhfu.Charge
---@field ups? table<integer, integer[]> up to `mhfu.addr.CHARGE_CFG.UPS_COUNT` charge-up own moves by slot, each { g95, g75, g40, glow }: the gauge it gains at or above 95, 75, 40 percent of the monster's HP, and below (a `mhfu_port` module may key it by the move's name)
---@field transform? integer own-move slot played when the gauge is full (a name in a `mhfu_port` module); default none
---@field chip_gauge? integer gauge a hit takes while not charged, 0..100, default 0
---@field chip_durability? integer durability a hit takes while charged, 0..100, default 0
---@field cooldown_up? integer AI frames of cooldown after a charge-up starts, default 420
---@field cooldown_out? integer AI frames after a discharge, default 900
---@field discharge? integer[][] up to `mhfu.addr.CHARGE_CFG.PAIRS_COUNT` host { main, sub } pairs that discharge a charged monster at once

---What `mhfu.em_charge_status()` returns.
---@class mhfu.ChargeStatus
---@field armed boolean
---@field charged boolean
---@field gauge integer 0..100
---@field durability integer 100 at the transform, 0 when not charged
---@field cooldown integer AI frames left, counted while not charged
---@field ups integer charge-ups started
---@field transforms integer transforms started
---@field discharges integer
---@field hits integer hits counted
---@field asked integer queries answered to the AI script

-- reactions and monster events (bind_move.cpp, bind_monster_events.cpp) ----------------------

---Plays `spec` in place of the monster's reaction `kind` from the next one on, until called again;
---no spec stops it. The engine's reaction runs up to its enter-action (flinch counters, pending
---damage into HP), which then enters the move's carrier; the move plays from the next AI step.
---"flinch" is em75's flinch pairs (4, 0|1|5|6|8). Needs the wrapped species (cold boot).
---
---```lua
---local ent = mhfu.entity_at(1)
---mhfu.move_react("flinch", ent, { entry = 43 }) -- no spec stops it
---```
---@param kind "flinch"
---@param ent integer
---@param spec? mhfu.Move
---@return boolean
function mhfu.move_react(kind, ent, spec) end

---Calls callback when a big monster notices the player (its ENTITY.AWARE bit for the player rises).
---Monster events come from em_vhook's brain on the wrapped species, one AI frame after the
---engine's change, and are raised on the 5 Hz registry poll. Register at load.
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_noticed(callback, priority) end

---Calls callback when the player's yellow eye comes on for a big monster: in combat with the player.
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_combat_entered(callback, priority) end

---Calls callback when the player's yellow eye goes off for a big monster: it lost the player, the player
---left its section, or it died.
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_combat_left(callback, priority) end

---Calls callback when parts of a big monster flinch; event.part is the lowest, event.data all of them, and
---event.main/event.sub the reaction the engine entered (or the replacing move's carrier).
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_flinch(callback, priority) end

---Calls callback when a part of a big monster breaks, once per part: event.part is the part, event.data its
---BREAK_ID bit in ENTITY.BROKEN (two parts may share one, so the second adds no new bit there).
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_part_broken(callback, priority) end

---Calls callback when a big monster's tail is cut; event.data is its tail-cut count.
---
---```lua
---mhfu.on_bigmonster_tail_cut(function(event)
---  mhfu.log("tail cut " .. event.data .. " times")
---end)
---```
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_tail_cut(callback, priority) end

---Calls callback when a big monster enrages (ENTITY.FLAGS bit 0x20 rises).
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_enraged(callback, priority) end

---Calls callback when a big monster calms down (ENTITY.FLAGS bit 0x20 falls).
---@param callback fun(event: mhfu.MonsterEvent)
---@param priority? integer
function mhfu.on_bigmonster_calmed(callback, priority) end

---The monster events, as a brain rule's `on` and `mhfu.MonsterEvent.kind` name them.
---@alias mhfu.MonsterEventKind "noticed"|"combat_entered"|"combat_left"|"flinch"|"part_broken"|"tail_cut"|"enraged"|"calmed"

---The monster-event block (struct MONSTER_EVENTS), for a debugger; 0 before the framework's init.
---@return integer
function mhfu.monster_events_block() end

---One monster event.
---@class mhfu.MonsterEvent
---@field entity integer
---@field kind mhfu.MonsterEventKind
---@field frame integer the monster's AI frame the change was seen in
---@field usec integer the emulated clock then
---@field delay integer microseconds from then to this call
---@field main integer the monster's pair then
---@field sub integer
---@field data integer flinch: the flinched parts; part_broken: the part's BREAK_ID bit, as ENTITY.BROKEN has it; noticed: the aware bits; combat: 1 entered, 0 left; tail_cut: the cut count; enraged, calmed: 1 and 0
---@field part? integer flinch: the lowest flinched part; part_broken: the part that broke

---A big monster now, read from its cells (the monster events' own reads): whether it noticed the
---player, is in combat, runs its notice; nil for no entity. Any thread.
---
---```lua
---local state = mhfu.monster_state(mhfu.entity_at(1))
---if state and state.combat then mhfu.log("in combat") end
---```
---@param ent integer
---@return mhfu.MonsterState?
function mhfu.monster_state(ent) end

---What `mhfu.monster_state` returns.
---@class mhfu.MonsterState
---@field aware boolean the player's ENTITY.AWARE bit: it noticed the player
---@field combat boolean the player's yellow eye is on for it
---@field noticing boolean aware, COMBAT_MODE still 0: its notice runs, and a move asked now waits unless forced
---@field dead boolean
---@field severed boolean the tail is cut
---@field main integer its pair
---@field sub integer
---@field flinched integer ENTITY.FLINCH_MASK: the parts that flinched this AI frame
---@field broken integer ENTITY.BROKEN

-- brain rules on monster events, with conditions, effects and signals (bind_em.cpp) -------------

---A brain rule's condition: hp_at_least, hp_below (value: percent of max HP), broken, not_broken
---(arg: part), enraged, calm, side (arg: sides, 1 front, 2 the monster's left, 4 right, 8
---behind), chance (value: percent), var_at_least, var_below, var_equal (arg: counter, value).
---@alias mhfu.EmCond "hp_at_least"|"hp_below"|"broken"|"not_broken"|"enraged"|"calm"|"side"|"chance"|"var_at_least"|"var_below"|"var_equal"

---What a brain rule changes when it fires: var_add (saturating), var_set (arg: counter, value);
---enrage (the monster's rage starts, unless it is enraged) and calm (its rage ends in the next AI
---frame), which take no arg or value.
---@alias mhfu.EmEffect "var_add"|"var_set"|"enrage"|"calm"

---`{ op, arg, value }`, arg and value 0 when left out.
---@alias mhfu.EmCondOp [mhfu.EmCond, integer?, integer?]
---@alias mhfu.EmEffectOp [mhfu.EmEffect, integer?, integer?]

---@class mhfu.EmRule
---@field on? mhfu.MonsterEventKind fires in the AI frame the event is seen, `from_*` and the distance still gating; "flinch" plays its own move (`play_move`) in place of the host's reaction
---@field part? integer "flinch", "part_broken": only that part's (an ENTITY.FLINCH_MASK bit); default any
---@field force? boolean `play_move` starts while the monster's notice runs (a rule on "noticed" needs it)
---@field signal? integer fires in the AI frame the board's signal of this 0-based index (`mhfu.em_signal`) is taken; not with `on`
---@field conds? mhfu.EmCondOp[] all must hold, at most mhfu.addr.EM_RULE.CONDS_COUNT; a chance is rolled last
---@field effects? mhfu.EmEffectOp[] applied each time it fires, at most mhfu.addr.EM_RULE.EFFECTS_COUNT
---@field no_play? boolean plays nothing: applies its effects and counts the fire, in every AI frame before the rules that play are tried and wherever it sits among them; with `on = "flinch"` it never replaces the reaction

---Counter `index` of the board the rules and Lua share for the wrapped species' monster (16 counters,
---s16, 0 for a bad `index`); with v, sets it first. A new monster resets the board, from its spawn on.
---
---```lua
----- count hits on the board a rule reads
---mhfu.em_var(0, mhfu.em_var(0) + 1)
---```
---@param index integer 0-based
---@param v? integer
---@return integer
function mhfu.em_var(index, v) end

---Raises board signal `index` (0-based): a rule with `signal = index` fires in the next AI frame, once. False
---for a bad `index`.
---
---```lua
---mhfu.em_signal(0) -- a rule with `signal = 0` fires in the next AI frame
---```
---@param index integer
---@return boolean
function mhfu.em_signal(index) end

-- rage and the tail cut's gate (bind_em.cpp) -----------------------------------------------------

---Enrages (true) or calms (false) the wrapped species' monster in its next AI frame, through the
---engine's own start and end: the same as a rule's `enrage` and `calm` effects. The request waits
---on the board for the brain, since Lua must not write the monster's flags from its thread. False
---while nothing is wrapped.
---
---```lua
---mhfu.em_rage(true)
---```
---@param enabled boolean
---@return boolean
function mhfu.em_rage(enabled) end

---False keeps the species' own anger from starting rage (its threshold is raised once per monster);
---true, the default, restores the species' value. The quest's end sets it on.
---@param enabled boolean
---@return true
function mhfu.em_natural_rage(enabled) end

---The wrapped species' tail cut only below `percent`% of the monster's HP (1..100), 0 for any;
---the species' own gate still runs on the cuts it allows. False while nothing is wrapped or for a
---bad percent. The quest's end sets it to 0.
---
---```lua
---mhfu.em_sever_gate(50) -- the tail cuts only below half HP
---```
---@param percent integer
---@return boolean
function mhfu.em_sever_gate(percent) end

-- village NPCs of our own (bind_npc.cpp) ------------------------------------------------------

---Adds an NPC that the lobby spawns on every load of Pokke village's main area, `opts.right` and
---`opts.ahead` from the hunter in their frame. Its model is the PAC at `pac` (a path as
---`inject_register` takes it), read now: call it while mods load, never in the village. It runs no
---AI, can't be talked to and is not solid.
---
---```lua
---local slot, err = mhfu.npc_add("ms0:/PSP/PLUGINS/mhfu_framework/inject/guide.bin",
---                               { right = 300, ahead = 100 })
---if not slot then mhfu.log("npc_add: " .. err) end
---```
---@param pac string
---@param opts? {size?: number, char?: integer, right?: number, ahead?: number} size 1, char 0x1E, right 300, ahead 0 unless given
---@return integer? slot
---@return string? err
function mhfu.npc_add(pac, opts) end

---slot's live object while the village shows it, else 0.
---@param slot integer
---@return integer
function mhfu.npc_object(slot) end

---Plays `entry` of the PAC's animation pack on clip slots 0-2 from the next frame, cross-fading
---over `blend` frames (default 6, 0 cuts). When a clip that doesn't loop ends, entry `after`
---follows with the same blend; without it the last frame holds.
---
---```lua
---mhfu.npc_play(0, 1, 6, 2) -- entry 1, then entry 2 when it ends
---```
---@param slot integer
---@param entry integer
---@param blend? integer
---@param after? integer
function mhfu.npc_play(slot, entry, blend, after) end

---Turns slot a little every frame: "still"; "point", toward world (x, z); or "hunter", toward the
---hunter offset by (x right, z ahead) in their frame. At most `rate` YAW units a frame (0x10000 a turn).
---@param slot integer
---@param mode "still"|"point"|"hunter"
---@param x? number
---@param z? number
---@param rate? integer default 0x200
function mhfu.npc_face(slot, mode, x, z, rate) end

---Arms slot's current `npc_face` order: once it is within `dist` of what it faces ("point" or
---"hunter"), `entry` plays as `npc_play(slot, entry, blend, after)` would, and the turn stops. C
---checks it every frame, so it holds while no mod ticks (dialogue, a prompt zone); it fires once,
---and the next `npc_face` disarms it.
---@param slot integer
---@param dist number
---@param entry integer
---@param blend? integer default 6
---@param after? integer
function mhfu.npc_arrive(slot, dist, entry, blend, after) end

---Plays slot's clips at `scale` times their own speed from the next frame, so it walks that much
---faster too; 1 (the default) is the clips' own, 0 freezes them. It holds across loads.
---@param slot integer
---@param scale? number default 1
function mhfu.npc_speed(slot, scale) end

---slot as of its last frame, or nil while it is unused.
---@param slot integer
---@return mhfu.NpcStatus?
function mhfu.npc_status(slot) end

---What `mhfu.npc_status` returns.
---@class mhfu.NpcStatus
---@field object integer 0 while the village does not show it
---@field frames integer frames since it spawned
---@field entry integer the entry clip slot 0 plays
---@field playing boolean slot 0's clip has not ended
---@field yaw integer ENTITY.YAW
---@field x number
---@field y number
---@field z number
---@field dist number XZ distance to the hunter

---How many NPCs `npc_add` takes.
mhfu.NPC_MAX = 4 -- MHFU_NPC_MAX

-- AI scripts from the memory stick (bind_brain.cpp) -------------------------------------------

---Installs the AI script container at `path` (an `MHAI` stick container, as `mhfu brain build`
---writes it; a path as `inject_register` takes it) for the species row it names, relocated, and
---the row's header words pointed at it now and after every overlay read, so a monster that starts
---its script later runs it. A monster already running keeps the script it has. Installing a row
---again replaces it, unless the container is the row's live one: then nothing is staged. The
---container is staged in PPSSPP's 64 MB raw window, else (a real PSP, PPSSPP's 32 MB mode) in a
---user-partition block; the installs keep at most 256 KB of blocks for the session. Reads the
---Memory Stick: call it while mods load.
---
---```lua
---local row, err = mhfu.brain_install("ms0:/PSP/PLUGINS/mhfu_framework/inject/em75.mhai")
---if not row then mhfu.log("brain_install: " .. err) end
---```
---@param path string
---@return integer? row
---@return string? err
function mhfu.brain_install(path) end

---row's install as of now, or nil while the row has none.
---@param row integer
---@return mhfu.BrainStatus?
function mhfu.brain_status(row) end

---What `mhfu.brain_status` returns.
---@class mhfu.BrainStatus
---@field id integer the container's id, a u32 that is negative from 0x80000000: format it with %08X
---@field image integer where the relocated image sits
---@field size integer the image's bytes
---@field headers integer the headers it carries
---@field patched integer row words pointed at the image since the install, the install's included
---@field maps integer[] the map types whose header word points into the image now

---How many rows `brain_install` holds at once.
mhfu.BRAIN_MAX = 8 -- MHFU_BRAIN_MAX
