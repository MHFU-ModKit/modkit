# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Declaration files for tests: the framework's, declaring `api_version`, and a module's."""

DECLARATION = """---@meta
---@class mhfu
mhfu = {}

---The version.
mhfu.api_version = 3

---Reads a byte.
---@param addr integer
---@return integer
function mhfu.read_u8(addr) end

---The up bit.
mhfu.CTRL_UP = 0x0010 -- PSP_CTRL_UP
"""

MODULE_DECLARATION = """---Plays a move.
---@param entity integer
function mhfu.em_play(entity) end

---Rows at once.
mhfu.EM_MAX = 8 -- MHFU_EM_MAX
"""
