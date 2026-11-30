# port-runtime

The Lua runtime for ported monsters, `mhfu_port.lua`: it loads a port's assets and drives its
animation and behaviour channels together.

## Install

Not built into the PRX: copy `lib/mhfu_port.lua` to `mods/lib/` on the memory stick (see the
[framework README](../../README.md#memory-stick)). A mod loads it with `require("mhfu_port")`
at its top level.

## Example

```lua
require("mhfu_port").mod("ported_zinogre", function(port)
  local zin = port.define{
    name = "zinogre",
    species = mhfu.MON_TIGREX,
    replace = { mhfu.MON_GIADROME },
    pac = "zinogre.bin",
    orig = "file_06185.bin.orig",
    fid = 6186,
  }
  zin:brain(function(state)  -- 2 Hz
    if state.move or not state.native or state.dist < 1500 or state.dist > 3000 then return end
    zin:face(state.px, state.pz)
    zin:move("dash")
  end)
end)
```

## Licence

MIT.
