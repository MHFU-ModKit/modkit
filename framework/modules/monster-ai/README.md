# monster-ai

The big-monster runtime the framework PRX carries: the em_vhook brain and its rules, the move
player and own moves, fatigue, charge, monster events, and AI scripts loaded from the memory
stick. Its Lua functions are on `mhfu`.

## Install

Nothing to install: the module is linked into `mhfu_framework.prx` by `make -C framework`, and
a mod calls it as `mhfu.em_*`, `mhfu.move_*` and the like. See the
[framework README](../../README.md).

## Example

```lua
-- far from the hunter for 2 s of AI frames: roar, at most once every 30 s
mhfu.em_rule(0, { from_mask = 1 << 0, min_frames = 60, dist_lo = 1500,
                  to_main = 3, to_sub = 27, cooldown = 900 })

if mhfu.em_installed() then
  mhfu.em_request(3, 27) -- the roar, on the next AI frame
end
local status = mhfu.em_status()
mhfu.log("rule fires " .. status.brain_fires .. ", last pair " .. status.last_main .. "," .. status.last_sub)
```

## Licence

MIT.
