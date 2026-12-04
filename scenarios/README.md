# Scenarios

One TOML file per in-game experiment: what goes on the stick, how the run starts, what is set up,
what is sampled and what must hold. A file holds numbers, names and expressions, never game data.
The format is read and checked by `mhfu.scenario`; `example.toml` is a short one.

| File | Checks |
|---|---|
| [`example.toml`](example.toml) | a Giadrome notices a pinned hunter; the framework ticks at about 2 Hz |
| `boot_core` | the PRX loads, every thread beats, `TICKS` at 2 Hz, the quest anchors fired |
| `events_reach_lua` | area changes count `MAP_SECTION_ENTERED`; section and big-monster events reach Lua |
| `em_vhook_rule` | two Tigrexes run `brains/em75.toml` and a brain rule fires within 60 s |
| `port_rides` | the Brute port is drawn, enters moves and hits the hunter |
| `hot_reload` | a rewritten mod is reloaded: `RELOADS` counts and the new line appears |
| `goto_points`, `lockstep_series` | `rig.goto` over three points; a lockstep run twice with equal sample series |
| `port_*_fights`, `example_*`, `soak` | each port for 5 minutes, each Lua example for 60 s, every probe for 15 minutes |

`example` and the five from `boot_core` to `hot_reload` are the `smoke` suite; every file is in
`full`. The probe mods the files load are in [`mods/`](mods), the points of the `rig.goto` files
in [`maps/`](maps).

```python
from mhfu import scenario

run = scenario.load("scenarios/example.toml")  # raises ScenarioError listing every problem
run.sampled()  # the expressions a runner evaluates each sample
```

Every name resolves offline: expression names against the structs, species against `SPECIES_IDS`,
keys against `addresses.toml`. A file is in normal form (`scenario.dumps`), so a format change
shows as a diff.
