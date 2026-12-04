-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- probe_hot.lua: the mod a hot-reload scenario rewrites. "[probe_hot] v1 N" every 2 s; the
-- rewritten file says v2.

local probe = require("probe")

probe.on_tick("probe_hot", probe.beat("probe_hot", "v1", 4))

mhfu.log("[probe_hot] v1 loaded")
