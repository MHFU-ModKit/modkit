-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
---@meta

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
---with no Lua in the loop, for each monster of the species on its own dwell and distance. A rule
---that cannot hold (no trigger, an op or a board index it does not know) is cleared and logged.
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

---A neck and the clips it turns in, for `mhfu.em_look`.
---@class mhfu.EmLook
---@field joints integer[][] `{ joint, end, reach }`, the lowest first, at most 6: it turns the joints from `joint` up to `end` by at most `reach` YAW units
---@field clips number[][] `{ input, rate }`, at most 32: a clip as `ENTITY.ANIM_INPUT[0]` has it, and the share of its reach a joint turns by a frame

---Turns a port's neck toward its target while one of `clips` plays in combat, else back: MHP3rd's
---look, in the picture and in the hit volumes, on every monster of the wrapped species. Nil turns
---it off. False while nothing is wrapped or for a look it cannot run. Dropped at the quest's end.
---
---```lua
----- joint 33 with all up to 39 turns by 20 degrees at most, while entry 23 plays
---mhfu.em_look({ joints = { { 33, 39, 3641 } }, clips = { { 1023, 0.03 } } })
---```
---@param look mhfu.EmLook?
---@return boolean
function mhfu.em_look(look) end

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
---@field min_frames? integer AI frames the monster's pair must have stood, default 0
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
---@field frames integer AI frames the board's monster's pair has stood
---@field dist number the board's monster's XZ distance to its target
---@field sub_hits integer substitutions made
---@field sub_landed integer substitutions whose pair reached the state cells
---@field sub_last_main integer the last substituted enter-action, before the rewrite
---@field sub_last_sub integer
---@field sub_last_mode integer
---@field brain_fires integer rule fires
---@field events_muted integer animation-event steps a move skipped (its host_attacks off)
---@field tip_pairs integer the tail tip's pairs in force (`mhfu.em_tip`)
---@field tip_copies integer frames the tip was posed
---@field look_joints integer the look's joints in force (`mhfu.em_look`)
---@field look_frames integer frames it turned a neck
---@field cut_waits integer AI frames the tail cut held requests, plays and rules for its drop
---@field vars integer[] the board's counters, by index + 1
---@field broken integer the board's broken parts, bit k: part k
---@field sever_pct integer `mhfu.em_sever_gate`'s percent, 0 off, -1 no cut
---@field gate_refused integer tail cuts the gate refused
---@field natural_rage boolean `mhfu.em_natural_rage`
---@field req_pending integer 1 while a request waits for its AI frame
---@field req_done integer requests entered
---@field req_main integer the last request's pair
---@field req_sub integer
---@field own_enters integer AI script enters of `mhfu.addr.OWN_MOVE_MAIN` and `OWN_COMBO_MAIN`, whether the slot held a move or not
---@field own_last? integer the slot of the last that played, or `mhfu.addr.EM_COMBO_ID` + its combo; nil for none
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

---Makes the game's projectile `kind` fly, hit and end as `own` says, for this quest: the address of
---`mhfu.addr.OWN_PROJECTILES` records (struct OWN_PROJECTILE, 168 bytes) in memory that stays
---(`mhfu.reserve`). A projectile's variant is `mhfu.addr.OWN_PROJECTILE_PARTS` times the place of its
---own among them, plus the part it is.
---
---```lua
---local own = mhfu.reserve("orbs", mhfu.addr.OWN_PROJECTILES * 168)
---if own then
---    mhfu.write_u32(own + 12, 0x42B40000)   -- SPEED, 90.0; the rest is zero: straight, no power
---    mhfu.projectile_own(own, mhfu.addr.OWN_PROJECTILE_KIND)
---end
---```
---@param own integer
---@param kind integer
function mhfu.projectile_own(own, kind) end

---The move player's block (struct MOVE_STATE), for a debugger; 0 before the framework's init.
---@return integer
function mhfu.move_block() end

---A move for `mhfu.move_play`; every field but `entry` is optional.
---@class mhfu.Move
---@field entry integer executor entry: the clip
---@field length? integer AI frames from the clip's dispatch (the blend's among them), default 0 = until the clip ends or `stop`
---@field start? integer clip frame the clip starts at, default 0 = its first; an attack before it never spawns
---@field stop? integer clip frame the move ends at, when `part`'s cursor reaches it, whatever the blend and the cursor's rate; up to mhfu.addr.MOVE_HOLDS past the end of a clip that does not loop it holds the last pose until then; default 0 = none
---@field blend? integer AI frames, -63..63, the clip stands at `start` while it blends in from the pose before, negative where the monster does not move by its clips then; 0 is a cut; default the entry's own, or what the dispatch before it left
---@field lead? string with a `blend`: what the monster moves by while the clip blends in, in place of the engine's root motion: a sample as in `steer.travel`, the way the clip goes in the mhfu.addr.STEER_KEY_STEP clip frames before `start`; each AI frame takes it at the clip's speed by the weight the clip has in the pose, or with a `blend` below 0 the last one takes it whole
---@field near? mhfu.MoveNear the move ends already at a clip frame with the target near
---@field carrier? integer[] { main, sub } the native pair the move rides, default { 0, 2 }
---@field back? integer[] { main, sub, mode } entered at the end, default none
---@field skip? boolean the host AI step skips while the clip plays, except on a hit
---@field part? integer body part whose cursor times the attacks, default 0
---@field attacks? integer[][] up to 4 { frame, id, end? }: attack id spawned at clip frame `frame`, its node ended at `end` (or when the move ends first); without `end` it lives as its record says; `attacks`, `projectiles` and `flames` together at most 4
---@field projectiles? integer[][] { frame, kind, bone, variant?, pitch?, yaw? }: a projectile of the game's `kind` leaving `bone` (1..255) at clip frame `frame`, degrees, `pitch` down, `yaw` to the move's heading, without the clip's own turn; kinds 0, 11 and 12 draw on any monster, the others need the second model of the firing monster's PAC and crash the game without it
---@field flames? integer[][] { frame, kind, bone }: the flame at a fire breather's mouth, kind 1 or 2, at `bone` (1..255) at clip frame `frame`
---@field spawner? integer the species' attack spawner, default the Tigrex's
---@field host_attacks? boolean keep the host entry's own attacks and effects at its clip frames (MONSTER_VTABLE.ANIM_EVENTS); default off while the move plays
---@field steer? mhfu.MoveSteer how it turns and stops; default no turn, no walls

---How a move turns and stops (mhfu/steer.h); every field is optional.
---@class mhfu.MoveSteer
---@field curve? string YAW while the clip plays: the entry's string in `<port>_turns.lua`
---@field turn? "still"|"hunter"|"away"|"fixed"|"aim" also: toward or away from the target (ENTITY.TARGET, the player without one) at `rate`, or `total` over `frames`; "aim" turns the angle to the target on the first playing frame: evenly across `window`, at most `total`, or without a window along `code_turn` scaled to it (it needs one of the two)
---@field hold? "turns"|"stands"|"only" for "hunter" and "away" while the clip stands at `start` blending in: the window decides (default), no turn, or turn only then
---@field rate? integer YAW units an AI frame toward or away at clip speed 1, times the clip's speed / 2 in play; default 64 (the Tigrex charge's)
---@field window? integer[] { from, to }: clip frames, 0 <= from < to, in which "hunter" and "away" turn (the donor turns inside a window), or across which "fixed" and "aim" spread their turn by the clip cursor; default the whole move
---@field total? number degrees for "fixed", positive the way YAW grows; for "aim" with a window the most it turns, default 180: over 180 it always turns to the side of the sign (360: 10 degrees to the other side are 350)
---@field frames? integer AI frames "fixed" spreads `total` over, without a `window`
---@field extras? mhfu.MoveTurn[] up to mhfu.addr.STEER_EXTRAS more turns, each on its own window, after this one in the same AI frame
---@field speeds? integer[][] up to mhfu.addr.STEER_SPEEDS { frame, percent }, by frame: from that clip frame on the clip plays at `percent` of the speed the engine gives it
---@field along? "start"|"facing"|"target"|"target_z"|"faced" the frame `travel` is in: the monster's own as the clip starts (default), its own as it turns ("faced": as it stood before the AI frame's turns, which come after the travel), or with z along the bearing to the target then; "target_z" keeps only the world z of that and of the lunge
---@field settles? integer while the clip stands at `start` blending in, the monster turns out the angle the move before it left, by that move's `hand`, if its n is at least this; `travel` and `code_turn` begin after it, also with 16, which no n reaches
---@field slides? integer[][] with `settles`, up to mhfu.addr.STEER_SLIDES { from, x, z }, by `from`: in each AI frame it stands so, the monster moves x and z (in 1/mhfu.addr.STEER_TRAVEL_SCALE world units at clip speed 1, times its size) along the world's axes, by the last whose `from` (YAW units) the angle left reaches, whatever n
---@field walls? boolean a wall ahead ends the move; a class-2 one enters `stuck`
---@field dir? number degrees of the travel against YAW, which sectors count as ahead; default 0
---@field stuck? integer[] { main, sub, mode } entered on a class-2 wall, default { 0, 6, 1 }
---@field travel? string the move's own travel by code, as the port's moves module writes it: 8 hex digits a sample, x then z as 16 bits each in 1/mhfu.addr.STEER_TRAVEL_SCALE world units, cumulative, every mhfu.addr.STEER_KEY_STEP on the move's clock (the clip frames since its `start`, and STEER_KEY_STEP for each AI frame the clip stood there blending in), at most mhfu.addr.STEER_SAMPLES; each AI frame moves the monster by the curve's change, the one that starts the clip by the first sample, in its frame then (x its left, z forward), scaled by its size, held past the last sample
---@field code_turn? string the move's code turn, the donor's entity-yaw curve: 4 hex digits a value, a signed 16 bits of YAW units turned since the move's `start`, cumulative, every mhfu.addr.STEER_KEY_STEP on the move's clock, at most mhfu.addr.STEER_TURNS; each AI frame the entity's own yaw moves by the curve's change, in the one that starts the clip by the first value (times the scale: 1, or for "aim" without a window the angle to the target over the curve's last value), held past the last value; the clip's facing (`curve`) rides on top
---@field lunge? mhfu.MoveLunge travel toward the target, by the target's distance when the move begins

---One more turn of a move (mhfu.MoveSteer.extras); the fields are mhfu.MoveSteer's.
---@class mhfu.MoveTurn
---@field turn "hunter"|"away"|"fixed"|"aim"
---@field rate? integer
---@field window? integer[]
---@field hold? "turns"|"stands"|"only"
---@field total? number
---@field frames? integer

---A move's lunge (mhfu.MoveSteer.lunge): over the clip frames `window` (lo, hi] the monster moves 0 units while the target's XZ distance `d` is under `near`, else `base + range * min((d - near) / span, 1)` along the bearing to the target as the clip starts, in world axes, spread by the clip cursor; `near`, `span`, `base` and `range` are times the monster's size.
---@class mhfu.MoveLunge
---@field window integer[] { lo, hi }: clip frames, 0 <= lo < hi
---@field near? number default 0
---@field span? number default 0, which counts as the whole range
---@field base? number default 0, negative away from the target
---@field range? number default 0
---@field sight? "start"|"kept"|"now"|"ahead" the bearing to the target it goes along: as the clip starts (the default) or at `at`, as the clip before started, or anew each AI frame; `"ahead"`: the monster's own facing
---@field at? integer clip frame `d` and the bearing are taken at instead, as the cursor comes to it

---What `mhfu.move_status()` returns.
---@class mhfu.MoveNear
---@field frames? integer[] 1 to 3 clip frames: the move ends as `part`'s cursor comes to one of them, in a loop each time round, if the target is near
---@field distance? integer nearer than this, times the monster's size, is near
---@field ends? boolean that ends the move's pair: its `after` does not play
---@field once? boolean it is enough that the target was near once while the move played
---@field past? boolean or that the monster has gone further than the target was as the clip started
---@field lets_pass? integer how many of `frames` it goes on past once the target is near, default 0
---@field covers? boolean it ends at any frame instead, from `frames[1]` on, once the monster has gone `distance`, which may be negative, further than the target was at that frame, without one as the clip started
---@field keeps? boolean with `covers`: once it has gone `distance` more than the move before it left of its way, which is how far the target was then where that move does not cover one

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
---samples, extra turns or lunge.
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

---Combo `combo` (0..mhfu.addr.EM_COMBOS-1): an AI script's `enter 17 combo 0` plays own move slot
---`first` on em75's hub, then slot `next_slot` in place when `first` ends (as an `after` on the same
---carrier does), or `next_right`, if given, when the target is to the monster's right by then, or
---`next_ahead` when it is within `ahead` (1/256 of a turn) of straight ahead. Only that play follows: any other play of `first`, a reaction, a stop or a replacement drops the
---second. False for a number outside 0..EM_COMBOS-1, an empty slot, or a `first` that does not ride the hub; register after the moves, which
---`mhfu.em_moves_clear` empties along with the combos.
---
---```lua
---mhfu.em_combo(0, 0, 1) -- `enter 17 0` in the script
---```
---@param combo integer
---@param first integer
---@param next_slot integer
---@param next_right? integer
---@param next_ahead? integer
---@param ahead? integer
---@return boolean
function mhfu.em_combo(combo, first, next_slot, next_right, next_ahead, ahead) end

---Plays own move `slot` (or combo k: `mhfu.addr.EM_COMBO_ID + k`) on ent at its next AI step; false while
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
---@field after_right? integer the slot played instead when the target is to the monster's right then
---@field after_ahead? integer the slot played instead of either when the target is ahead then, within `ahead`
---@field ahead? integer how far to either side is ahead, in 1/256 of a turn
---@field hand? string how long the move after it blends in, by the size of the angle to the target when this one ends: 16 hex digits, one for each 1/32 of a turn. n is (n + 1) / clip speed - 1/2 AI frames, and a move that `settles` turns 1/n of the angle in each; default that move's own `blend`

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
---@field grid? integer the damage grid (`HITZONE_STATE`) it is hit by while charged, the first while not; default 0, the species' own choice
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

---The wrapped species' tail cut only below `percent`% of the monster's HP (1..100), 0 for any,
----1 for none, as a model without a tail tip needs: the cut would crash the game;
---the species' own gate still runs on the cuts it allows. False while nothing is wrapped or for a
---bad percent. The quest's end sets it to 0.
---
---```lua
---mhfu.em_sever_gate(50) -- the tail cuts only below half HP
---```
---@param percent integer
---@return boolean
function mhfu.em_sever_gate(percent) end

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
