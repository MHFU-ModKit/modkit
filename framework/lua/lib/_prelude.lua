-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- Handles over the flat mhfu bindings, run before every mod: mhfu.mem, mhfu.world, mhfu.entity
-- (Entity), mhfu.MON and mhfu.AREA. Annotations stay whole `---` lines: the embedded copy blanks
-- them (Makefile).

---@class mhfu
local api = mhfu

---The raw memory bindings under short names; valid is mem_valid.
api.mem = {
  read_u8   = api.read_u8,   read_u16 = api.read_u16,  read_u32 = api.read_u32,
  write_u8  = api.write_u8,  write_u16= api.write_u16, write_u32= api.write_u32,
  read_f32  = api.read_f32,  write_f32= api.write_f32, valid    = api.mem_valid,
}

---A handle, an {x, y, z} or {x=, y=, z=} table.
---@alias mhfu.Point mhfu.Entity|mhfu.Player|table

---@param point_or_x mhfu.Point|number
---@param y? number
---@param z? number
---@return number x, number y, number z
local function to_xyz(point_or_x, y, z)
  if type(point_or_x) == "table" then
    if point_or_x.pos then return point_or_x:pos() end
    if point_or_x.x then return point_or_x.x, point_or_x.y, point_or_x.z end
    return point_or_x[1], point_or_x[2], point_or_x[3]
  end
  ---@cast point_or_x number
  ---@cast y number
  ---@cast z number
  return point_or_x, y, z
end

---A handle over an entity pointer: a method named like an mhfu.entity_* binding is that binding
---on ptr, and setters return the handle.
---@class mhfu.Entity
---@field ptr integer
local Entity = {}
Entity.__index = Entity

---A handle over ptr.
---@param ptr integer
---@return mhfu.Entity
function api.entity_wrap(ptr) return setmetatable({ ptr = ptr }, Entity) end
---Entity handles: wrap is mhfu.entity_wrap.
api.entity = api.entity or {}
api.entity.wrap = api.entity_wrap

---True while ptr is nonzero and in the registry.
---@return boolean
function Entity:valid()      return self.ptr ~= 0 and api.entity_alive(self.ptr) end
function Entity:type()       return api.entity_type(self.ptr) end
function Entity:hp()         return api.entity_hp(self.ptr) end
function Entity:size()       return api.entity_size(self.ptr) end
---@param size number
function Entity:set_size(size)  api.entity_set_size(self.ptr, size); return self end
function Entity:pos()        return api.entity_pos(self.ptr) end
---@param point_or_x mhfu.Point|number
---@param y? number
---@param z? number
function Entity:set_pos(point_or_x,y,z) api.entity_set_pos(self.ptr, to_xyz(point_or_x,y,z)); return self end
function Entity:yaw()        return api.entity_yaw(self.ptr) end
---@param yaw integer
function Entity:set_yaw(yaw)   api.entity_set_yaw(self.ptr, yaw); return self end
function Entity:ai_state()   return api.entity_ai_state(self.ptr) end
---@param state integer
function Entity:set_ai_state(state) api.entity_set_ai_state(self.ptr, state); return self end
function Entity:engaged()    return api.entity_engaged(self.ptr) end
---@param engaged boolean
function Entity:set_engaged(engaged) api.entity_set_engaged(self.ptr, engaged); return self end
function Entity:section()    return api.entity_section(self.ptr) end
---@param section integer
function Entity:set_section(section) api.entity_set_section(self.ptr, section); return self end

---A same-species clone as a new handle, or nil (mhfu.entity_clone).
---@return mhfu.Entity?
function Entity:clone()
  local pointer = api.entity_clone(self.ptr)
  if not pointer or pointer == 0 then return nil end
  return api.entity_wrap(pointer)
end

---mhfu.entity_make_visible, in the player's area by default.
---@param section? integer
function Entity:make_visible(section)
  api.entity_make_visible(self.ptr, section or api.get_area_index()); return self
end

---XZ distance to target.
---@param target mhfu.Point
---@return number
function Entity:dist_to(target)
  local target_x, _, target_z = to_xyz(target)
  local own_x, _, own_z = self:pos()
  local delta_x, delta_z = target_x - own_x, target_z - own_z
  return math.sqrt(delta_x*delta_x + delta_z*delta_z)
end

---mhfu.entity_force_aggro on target's position.
---@param target mhfu.Point
function Entity:force_aggro(target)
  local target_x, target_y, target_z = to_xyz(target)
  api.entity_force_aggro(self.ptr, target_x, target_y, target_z); return self
end

---Moves offset units (default 0) past target along +X, then make_visible().
---@param target mhfu.Point
---@param offset? number
function Entity:teleport_near(target, offset)
  local target_x, target_y, target_z = to_xyz(target)
  self:set_pos(target_x + (offset or 0), target_y, target_z)
  self:make_visible()
  return self
end

---The hunter, from mhfu.world.player(); pos is mhfu.player_pos.
---@class mhfu.Player
local Player = {}
Player.__index = Player
---@type mhfu.Player
local PLAYER = setmetatable({}, Player)

function Player:pos()          return api.player_pos() end
function Player:hp()           return api.get_player_hp() end
function Player:area()         return api.get_area_index() end
function Player:screen_state() return api.get_screen_state() end
---XZ distance to ent.
---@param ent mhfu.Point
---@return number
function Player:dist_to(ent)
  local own_x, _, own_z = to_xyz(self)
  local other_x, _, other_z = to_xyz(ent)
  local delta_x, delta_z = own_x - other_x, own_z - other_z
  return math.sqrt(delta_x*delta_x + delta_z*delta_z)
end

---World state: the player, screen, area, quest clock and entity lookup.
api.world = {
  player        = function() return PLAYER end,
  screen_state  = api.get_screen_state,
  area          = api.get_area_index,
  quest_timer   = api.get_quest_timer,
  ---True in a quest area (screen state 17).
  in_area       = function() return api.get_screen_state() == 17 end,
  paint_map     = api.paint_map,
}

---Every live entity of a monster type, as handles.
---@param type integer
---@return mhfu.Entity[]
function api.world.entities(type)
  local out = {}
  for _, pointer in ipairs(api.entities_of_type(type)) do out[#out+1] = api.entity_wrap(pointer) end
  return out
end
---The first live entity of a monster type, or nil.
---@param type integer
---@return mhfu.Entity?
function api.world.first(type)
  local list = api.entities_of_type(type)
  if list and list[1] and list[1] ~= 0 then return api.entity_wrap(list[1]) end
  return nil
end

---Monster ids by name: the mhfu.MON_* constants.
api.MON = {
  ANTEKA = api.MON_ANTEKA, POPO = api.MON_POPO,
  TIGREX = api.MON_TIGREX, GIADROME = api.MON_GIADROME,
}
---Snowy-mountains area indices, as get_area_index and entity_section give them; an index names
---the map as well as the section.
api.AREA = { BASECAMP = 98, SNOW_S1 = 99, SNOW_S6 = 100 }

api.log("[prelude] OO layer ready (mhfu.world / mhfu.entity / mhfu.mem / mhfu.MON / mhfu.AREA)")
