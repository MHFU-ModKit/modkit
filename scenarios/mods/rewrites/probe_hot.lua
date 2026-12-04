-- SPDX-License-Identifier: MIT
-- SPDX-FileCopyrightText: 2026 sp00ktober
-- rewrites/probe_hot.lua: what the hot-reload scenario writes over probe_hot.lua mid-run.
-- "[probe_hot] v2 N" every 2 s.

local probe = require("probe")

probe.on_tick("probe_hot", probe.beat("probe_hot", "v2", 4))

mhfu.log("[probe_hot] v2 loaded")
