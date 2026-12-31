# Scenarios

One TOML file per in-game experiment: what goes on the stick, how the run starts, what is set up,
what is sampled and what must hold. A file holds numbers, names and expressions, never game data.
The format is read and checked by `mhfu.scenario`; `example.toml` is a short one.

| File | Checks |
|---|---|
| [`example.toml`](example.toml) | a Giadrome notices a pinned hunter; the framework ticks at about 2 Hz |
| `boot_core` | the PRX loads, every thread beats, `TICKS` at 2 Hz, the quest anchors fired |
| `events_reach_lua` | area changes count `MAP_SECTION_ENTERED`; section and big-monster events reach Lua; calls nested too deep are an error on every thread |
| `em_vhook_rule` | two Tigrexes run `brains/em75.toml` and a brain rule fires within 60 s |
| `port_rides` | the Brute port is drawn, enters moves and hits the hunter |
| `port_fights` | a port (`--port`) or the native Tigrex fights a pinned hunter for 5 minutes; the series and the hit census are recorded |
| `port_sever` | the tail is hit until it is cut, the tip drops and is counted, the run goes on |
| `hot_reload` | a rewritten mod is reloaded: `RELOADS` counts and the new line appears |
| `goto_points`, `lockstep_series` | `rig.goto` over three points; a lockstep run twice with equal sample series |
| `example_*`, `soak` | each Lua example for 60 s, every probe for 15 minutes |

`example` and the five from `boot_core` to `hot_reload` are the `smoke` suite; every file is in
`full`, where a file with a `port = true` monster (`port_fights`, `port_sever`) runs once per
manifest in `ports/`. The probe mods the files load are in [`mods/`](mods), the points of the `rig.goto` files
in [`maps/`](maps).

```python
from mhfu import scenario

run = scenario.load("scenarios/example.toml")  # raises ScenarioError listing every problem
run.sampled()  # the expressions a runner evaluates each sample
```

Every name resolves offline: expression names against the structs, species against `SPECIES_IDS`,
keys against `addresses.toml`. A file is in normal form (`scenario.dumps`), so a format change
shows as a diff.

## Ports

A `[[monster]]` with `port = true` is a port's monster, bound by the number the port's goes by:
the one port of `build.ports` or `port_assets`, else the port the run is given: `mhfu scenario run
scenarios/port_fights.toml --port ports/zinogre.toml --lane 2 --seed 3` builds the port once (cached by
its manifest and the builder) and rides it. Without `--port` the same file runs the native host,
which `build.native_mods` puts where the port would ride: the baseline of the port's numbers.
`build.replaces` names who the ports of `build.ports` and `--port` take the place of; without it
they replace nothing.

`[record] series` lists expressions written to `series.jsonl`, one line per sample; `census` names
a monster whose hit census is written to `census.json` (per move pair: entries and each entry's
duration, spawns, hits, damage) and feeds a `hits` count. `moves` (the move player's block, with
`end_counts` by end reason) and `own` (the own-move registry) are read like `framework`; a big
monster offers `clearance`, `clip_player`, `severed`, `mesh_mask` and a writable `cut_counter`.

From Python, `mhfu_live.scenario.suite.run_seeds(path, seeds, lanes, out, port=...)` runs the file
once per seed, the seeds dealt over the lanes under the suite's locks.
