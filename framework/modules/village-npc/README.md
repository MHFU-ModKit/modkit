# village-npc

Village NPCs of our own: a spawn-table row, a brain wrapper and a staged PAC, from Lua.

## Install

Nothing to install: the module is linked into `mhfu_framework.prx` by `make -C framework`, and
a mod calls it as `mhfu.npc_*`. The NPC's PAC is staged on the memory stick. See the
[framework README](../../README.md).

## Example

```lua
-- while mods load, never in the village
local slot, err = mhfu.npc_add("ms0:/PSP/PLUGINS/mhfu_framework/inject/guide.bin",
                               { right = 300, ahead = 100 })
if not slot then mhfu.log("npc_add: " .. err) end

mhfu.npc_play(slot, 1, 6, 2) -- entry 1, then entry 2 when it ends
```

## Licence

MIT.
