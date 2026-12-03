# mhfu-sim

MHFU as the framework's Lua mods see it, simulated offline: a mod loads, ticks and gets its
events in a test, with no PPSSPP. The `mhfu` table is built from the framework's declaration
files, the same ones the framework registers its functions from.

## Install

In a clone of modkit, `uv sync`, then `uv run mhfu-sim run my_mod.lua` prints a mod's log. For
a wheel, see the root README's [Wheels](../../README.md#wheels); it carries the declarations,
the Lua libraries and the sandbox list of its own commit. Installed, it gives pytest the
fixture `mhfu_world`, a fresh `World`.

## Example

A mod, `mods/my_mod.lua`:

```lua
local SPIN = 43

mhfu.on_bigmonster_action(function(ctx)
  if ctx.type == mhfu.MON_TIGREX and ctx.action_id == 5 then return SPIN end
end)

function mhfu_tick()
  for _, ent in ipairs(mhfu.entities_of_type(mhfu.MON_TIGREX)) do
    mhfu.entity_set_size(ent, 0.5)
  end
  mhfu.paint_map()
end

mhfu.log("[my_mod] ready")
```

and a test of it:

```python
from mhfu.structs import Screen
from mhfu_sim.world import World

world = World()
world.screen = Screen.IN_AREA  # the tick runs and the log is written in an area
tigrex = world.spawn("Tigrex")
assert world.load("mods/my_mod.lua")
world.advance(seconds=2.0)  # four ticks at 2 Hz
assert tigrex.size_scale == 0.5
assert world.fire("on_bigmonster_action", entity=tigrex, type=tigrex.species, action_id=5) == 43
assert world.log == ["[my_mod] ready"]
assert len(world.calls("paint_map")) == 4
```

## Status

Modelled after the C host's source:
- memory: user RAM, zeroed; an access outside it raises `SimCrash`. Screen, area, quest timer
  and player state are memory at their `addresses.toml` keys.
- entities: `spawn` writes one into the registry; the entity functions read and write it.
- the log: cut at 255 bytes, held outside an area.
- events: one handler each, the last registered; `fire` builds the arguments from the declared
  callback type and its class.
- the tick: `mhfu_tick` at 2 Hz, in an area or the village, or after three passes of village
  roam.
- the sandbox and the host's constants (`framework/lua/host.toml`), the prelude, and `require`
  over the mod's own `lib/` and the bundled libraries. `mhfu_sim.hostconfig` reads `host.toml`:
  the log cap, the worker's timing and the other values come from there, as the PRX's do.

Any other function records its call (`calls`) and answers the zero of its declared return
types; `stub` answers otherwise. A call with the wrong arity or an integer outside 32 bits raises
`SimError`, also inside a mod's `pcall`. Not modelled: the 5 Hz registry poll (spawn, death and
damage come only from `fire`), and the hot-reload scan (`reload` runs one required library again). `World(extra_ram=True)` maps the extra-RAM window.

Lua here has 64-bit integers where the PSP's has 32-bit ones: values past 32 bits stop at the
API, but arithmetic that overflows inside a mod (`0x7FFFFFFF + 1`) gives another result than in
the game.

## Scenarios

`mhfu-sim scenario FILE [--root DIR] [--json PATH]` runs a scenario file (`scenarios/*.toml`) in a
`World`: its mods and libraries (paths against `--root`, default the working directory), spawned
monsters, the player's cells, steps and checks, judged by `mhfu.scenario`. `--json` writes the
result. The simulated hunter has 100 health (`health = "max"`).

Exit codes: 0 pass, 1 fail, 2 invalid, 3 error, 4 the file needs a game (`sim_problems` in
`mhfu.scenario.tiers` lists why: a port, a brain, the framework's status block, a press, a savestate).

## Licence

MIT.
