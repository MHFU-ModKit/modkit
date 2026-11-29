-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
---@meta

---The fixture API.
---@class mhfu
mhfu = {}

---The API's version.
mhfu.api_version = 1

---Pings the core.
---
---```lua
---mhfu.core_ping(1)
---```
---@param count integer
function mhfu.core_ping(count) end

---Moves the core.
---
---```lua
---mhfu.core_move(1)
---```
---@param step integer
function mhfu.core_move(step) end
