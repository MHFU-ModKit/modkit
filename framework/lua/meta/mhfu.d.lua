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
