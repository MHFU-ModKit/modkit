# port-runtime

The Lua runtime for ported monsters, `mhfu_port.lua`: it loads a port's assets and drives its
animation and behaviour channels together.

A port with a `pac` on the Tigrex runs on a species number of its own
(`mhfu.own_species_claim`): its model, brain (`brain/<name>.mhai`) and hit tables are that
number's, and the Tigrex is left as it is. There is one number per game start. On any other host a
port stands in for the species: its hit tables still lie in memory of its own, and the host's
pointers to them are turned there, so a real monster of that species becomes the port.

Without a number where one is due, without the brain its build has, or while the game has another
model loaded (no file, or one that does not fit), nothing of the port attaches; `framework.log`
says why. Without a `pac` a port only steers the host species.

## Install

Not built into the PRX: copy `lib/mhfu_port.lua` to `mods/lib/` on the memory stick (see the
[framework README](../../README.md#memory-stick)). A mod loads it with `require("mhfu_port")`
at its top level.

## Example

`mhfu-port inject --replace` writes a mod like this one, without the brain; write your own for one,
and install with `--no-mod`.

```lua
require("mhfu_port").mod("ported_zinogre", function(port)
  local zin = port.define{
    name = "zinogre",
    species = mhfu.MON_TIGREX,
    replace = { mhfu.MON_GIADROME },
    pac = "zinogre.bin",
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
