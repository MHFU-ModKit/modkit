-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- village_follower.lua: a small Zinogre that follows the hunter around Pokke village. It walks
-- toward a point beside them, on the side away from the camera unless it is well over on the
-- other, turning as it goes, stops there, and turns on the spot to face them when they stand
-- behind it. While they keep moving it keeps pace a slide's length behind that point, its clips
-- sped up or slowed to their speed, so it slides in beside them when they stop. It can't be talked
-- to and isn't solid.
--
-- Needs, once: the port built and placed for injection, from modkit with $MHFU_DATA and
-- $MHP3RD_DATA naming the extracted games,
--     uv run mhfu-port inject ports/zinogre.toml --no-mod
-- (zinogre.bin in PLUGINS/mhfu_framework/inject/, zinogre_clips.lua in mods/lib/);
-- `memory = 64` in plugin.ini. Cold boot, then walk into the village.
--
-- npc_add reads the PAC from the memory stick, so it runs while mods load and once per boot (a
-- hot reload in the village keeps the NPC it added). The brain is the global mhfu_tick, 2 Hz while
-- the hunter roams: it reads npc_status and gives one order a tick, and C keeps turning and
-- chaining clips between ticks. Every walk arms npc_arrive, so C stops it at its aim on the frame
-- it gets there, also while a dialogue or a prompt zone holds the tick. What plays is learned from
-- status.entry, so a respawn or a clip that ended on its own needs no bookkeeping. Don't run it
-- next to a mhfu_port mod or cli_bridge.lua: they own the tick.

local PAC = "ms0:/PSP/PLUGINS/mhfu_framework/inject/zinogre.bin"
local FPS = 30                                    -- game frames a second: what a rate counts
local TICK = 0.5                                  -- seconds between ticks
local SIZE = 0.3                                  -- of the Zinogre; its root motion scales with it,
                                                  -- so every distance below does (measured at 0.3)

local function deg(degrees) return degrees * 0x10000 // 360 end

local FAR, FASTER = 1200 * SIZE, 1800 * SIZE      -- from the hunter: walk from idle, walk faster
local PACE = 800 * SIZE                           -- or faster once a moving hunter's aim is this far
local MOVED = 400 * SIZE                          -- or walk once they moved this far from where it rested
local SIDE = 500 * SIZE                           -- aims this far beside the hunter, not at them
local SWAP = 120 * SIZE                           -- changes side once this far over their line
local CAM = 200 * SIZE                            -- or to the aim this much farther from the camera
-- the stop clip slides ~170 at 0.3 out of either walk, at any clip speed: the arrival fires this
-- far short of the aim, less how far the aim draws off over LEAD seconds of the hunter's walk; never
-- under ARRIVE_MIN, so a tick held while the hunter walks lets it slide past the aim by 90 at most
local SLIDE, LEAD, ARRIVE_MIN = 570 * SIZE, 2, 300 * SIZE
local WALK_MIN = 300 * SIZE                       -- a walk from idle covers this before it stops,
                                                  -- as if the hunter stood: their turn swings the aim
local TURN_MIN = deg(50)                          -- idle turns start with a still hunter this far off
local TURN_DIST = 240 * SIZE                      -- closer, the bearing is noise
local WALK_RATE = deg(150) // FPS                 -- YAW units a frame
local TURN_RATE = 0x4000 // 50                    -- a quarter turn over the turn clip's 50 frames
local BLEND = 6                                   -- frames a clip cross-fades
-- the walks' loops cover 93 and 194 units/s at 0.3 and clip speed 1; the hunter runs 174. While
-- they move, the clip speed holds it SLIDE behind its aim, plus half a tick of the aim's drift:
-- CATCH units/s more per unit over that, within SPEED_MIN..SPEED_MAX
local WALK_SPEED, FAST_SPEED = 310 * SIZE, 650 * SIZE
local MOVING = 50                                 -- units/s: the hunter keeps moving
local CATCH = 0.5
local SPEED_MIN, SPEED_MAX = 0.7, 1.4

local ok, CLIPS = pcall(require, "zinogre_clips") -- the entries, as the PAC was built
if not (ok and CLIPS.idle and CLIPS.start_walk_forward and CLIPS.stop_walk_forward
        and CLIPS.walk_forwards_faster and CLIPS.turn_right and CLIPS.turn_left) then
  mhfu.log("[village_follower] needs zinogre_clips.lua (mhfu-port inject) naming idle, "
           .. "start_walk_forward, stop_walk_forward, walk_forwards_faster, turn_right, turn_left")
  return
end
local IDLE, START, STOP_CLIP, FAST = CLIPS.idle, CLIPS.start_walk_forward, CLIPS.stop_walk_forward,
                                     CLIPS.walk_forwards_faster
local TURN_RIGHT, TURN_LEFT = CLIPS.turn_right, CLIPS.turn_left

local slot = _G.village_follower_slot
if slot == nil then
  local added, reason = mhfu.npc_add(PAC, { size = SIZE, right = SIDE })  -- spawns at its aim
  if not added then mhfu.log("[village_follower] npc_add failed: " .. tostring(reason)) end
  slot = added or false
  _G.village_follower_slot = slot
end
if not slot then return end
mhfu.npc_speed(slot, 1)                           -- C keeps it over a hot reload

local function say(template, ...) mhfu.log(string.format("[village_follower] " .. template, ...)) end

-- the hunter's own position: mhfu.player_pos() is the camera eye
local HUNTER = mhfu.addr.PLAYER_ENTITY + mhfu.addr.ENTITY.TRANSLATION
local HUNTER_YAW = mhfu.addr.PLAYER_ENTITY + mhfu.addr.ENTITY.YAW

local seen                                        -- the last status, nil while not shown
local was                                         -- the hunter at the last tick
local rested                                      -- where the hunter was when it came to rest
local side = SIDE                                 -- the walk's aim: right of the hunter, or left
local speed = 1                                   -- the clip speed given last

--- The hunter: where, facing (radians, as YAW), their speed since the last tick, and whether they
--- keep moving.
local function hunter(status)
  local player = { x = mhfu.read_f32(HUNTER), z = mhfu.read_f32(HUNTER + 8),
              yaw = mhfu.read_u16(HUNTER_YAW) * math.pi / 0x8000, vx = 0, vz = 0 }
  local elapsed = was and (status.frames - was.frames) / FPS or 0
  if elapsed > 0 and elapsed < 2 then
    player.vx, player.vz = (player.x - was.x) / elapsed, (player.z - was.z) / elapsed
  end
  player.moving = math.sqrt(player.vx ^ 2 + player.vz ^ 2) > MOVING
  was = { x = player.x, z = player.z, frames = status.frames }
  return player
end

--- Distance from the NPC to the point `side` right of the hunter (left when negative), where
--- they will be after `lead` seconds at their speed.
local function to_aim(status, player, lead)
  local x = player.x + player.vx * lead - side * math.cos(player.yaw)
  local z = player.z + player.vz * lead + side * math.sin(player.yaw)
  return math.sqrt((x - status.x) ^ 2 + (z - status.z) ^ 2)
end

--- Picks `side`: the one whose aim is farther from the camera at `eye`, so it hides the hunter
--- less, unless it is well over on the other side (more beside the hunter than behind them); else
--- the side it is on, so a turn of theirs never has it cross them. CAM and SWAP keep it from
--- flipping each tick.
local function pick_side(status, player, eye)
  local cos_yaw, sin_yaw = math.cos(player.yaw), math.sin(player.yaw)
  local delta_x, delta_z = status.x - player.x, status.z - player.z
  local right, behind = delta_z * sin_yaw - delta_x * cos_yaw, -(delta_x * sin_yaw + delta_z * cos_yaw)
  local far = 0                                   -- the right aim's distance from the eye, less the left's
  if eye then
    far = math.sqrt((player.x - SIDE * cos_yaw - eye.x) ^ 2 + (player.z + SIDE * sin_yaw - eye.z) ^ 2)
        - math.sqrt((player.x + SIDE * cos_yaw - eye.x) ^ 2 + (player.z - SIDE * sin_yaw - eye.z) ^ 2)
  end
  local want = far > CAM and SIDE or far < -CAM and -SIDE or nil
  if want and right * want / SIDE >= -math.max(SWAP, behind) then
    side = want
  elseif math.abs(right) > SWAP then
    side = right < 0 and -SIDE or SIDE
  end
end

--- How far from its aim the arrival stops a walk; how far the aim is now; how fast it draws off.
local function arrival(status, player)
  local now = to_aim(status, player, 0)
  local away = (to_aim(status, player, LEAD) - now) / LEAD
  return math.max(ARRIVE_MIN, SLIDE - away * LEAD), now, away
end

--- Clip speed `x`, in steps of 0.05, given when it changes.
local function set_speed(x)
  x = math.floor(x * 20 + 0.5) / 20
  if x ~= speed then
    speed = x
    mhfu.npc_speed(slot, x)
  end
end

--- Arms the stop of a walk on `entry` at its aim (npc_face disarms it, so it follows every face),
--- and paces it: clip speed 1 toward a still hunter.
local function arm(status, player, entry)
  local stop, now, away = arrival(status, player)
  mhfu.npc_arrive(slot, stop, STOP_CLIP, BLEND, IDLE)
  local x = 1
  if player.moving then
    local hold = SLIDE + math.max(away, 0) * TICK / 2
    x = (away + CATCH * (now - hold)) / (entry == FAST and FAST_SPEED or WALK_SPEED)
    x = math.min(SPEED_MAX, math.max(SPEED_MIN, x))
  end
  set_speed(x)
end

--- Walks on `entry` (none: the one playing) toward `side` of the hunter, stopping there.
local function walk(status, player, entry)
  if entry then mhfu.npc_play(slot, entry, BLEND) end
  mhfu.npc_face(slot, "hunter", side, 0, WALK_RATE)
  arm(status, player, entry or status.entry)
end

--- Walks faster from now on: past FASTER, or past PACE while the hunter keeps moving.
local function faster(status, player, now)
  return status.dist > FASTER or player.moving and now > PACE
end

--- YAW units from the NPC's facing to the hunter, in -0x8000..0x7FFF. Positive is toward its left,
--- the way YAW grows, which is turn_left's way.
local function bearing_error(status, player)
  local want = math.floor(math.atan(player.x - status.x, player.z - status.z) * 32768 / math.pi + 0.5)
  return (want - status.yaw + 0x8000) % 0x10000 - 0x8000
end

local function stand(blend)
  mhfu.npc_play(slot, IDLE, blend)
  mhfu.npc_face(slot, "still")
end

local function from_idle(status, player, eye)
  local bearing_gap = bearing_error(status, player)
  rested = rested or { x = player.x, z = player.z }
  if not player.moving and status.dist > TURN_DIST and math.abs(bearing_gap) > TURN_MIN then
    say("turn %s, %.0f deg off", bearing_gap > 0 and "left" or "right",
        math.abs(bearing_gap) * 360 / 0x10000)
    mhfu.npc_play(slot, bearing_gap > 0 and TURN_LEFT or TURN_RIGHT, BLEND, IDLE)
    mhfu.npc_face(slot, "hunter", 0, 0, TURN_RATE)
    return
  end
  pick_side(status, player, eye)
  local moved = math.sqrt((player.x - rested.x) ^ 2 + (player.z - rested.z) ^ 2)
  local stop, now = arrival(status, player)
  local fast = faster(status, player, now)
  if (status.dist > FAR or moved > MOVED) and (fast or now - math.max(stop, SLIDE) > WALK_MIN) then
    say("walk%s, %.0f away", fast and " faster" or "", status.dist)
    rested = nil
    walk(status, player, fast and FAST or START)
  else
    mhfu.npc_face(slot, "still")                  -- a turn's gentle facing ends with its clip
  end
end

--- C stops the walk at its aim; each tick re-aims and re-paces it as the hunter moves.
local function from_walk(status, player, eye)
  local was_side = side
  pick_side(status, player, eye)
  if status.entry == START and faster(status, player, to_aim(status, player, 0)) then
    say("walk faster, %.0f away", status.dist)
    walk(status, player, FAST)                    -- never back: START would replay its start-up
  elseif side ~= was_side then
    walk(status, player)
  else
    arm(status, player, status.entry)
  end
end

function mhfu_tick()
  local status = mhfu.npc_status(slot)
  if not status or status.object == 0 then seen = nil; return end
  local born = not seen or status.object ~= seen.object or status.frames < seen.frames
  seen = status
  local player = hunter(status)
  local eye_x, _, eye_z = mhfu.player_pos()
  local eye = eye_z and { x = eye_x, z = eye_z }
  local current = status.entry
  if born or (current ~= START and current ~= FAST) then set_speed(1) end
  if born then
    say("spawned")
    rested = nil
    stand(0)
  elseif current == IDLE then
    from_idle(status, player, eye)
  elseif current == START or current == FAST then
    from_walk(status, player, eye)
  elseif (current ~= STOP_CLIP and current ~= TURN_RIGHT and current ~= TURN_LEFT) or not status.playing then
    stand(BLEND)                                  -- a clip nobody asked for, or one that ended
  elseif player.moving and faster(status, player, to_aim(status, player, 0)) then
    pick_side(status, player, eye)                -- a stop or turn gives way when they run on
    say("walk faster, %.0f away", status.dist)
    walk(status, player, FAST)
  end
end

say("ready")
