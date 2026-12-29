# mhfu-port

Ports Monster Hunter Portable 3rd big monsters into Monster Hunter Freedom Unite (EU). A port
rides an MHFU monster, the host: it keeps the host's AI and replaces its model PAC with the
donor's own skeleton, skinned model, textures and moveset. The framework injects that PAC into
the running game.

Builds donors whose animation-record offset is pinned in `records.OFFSET`: the Brute Tigrex and
the Zinogre, both on the Tigrex. A port's animations come across; its AI is the host's, and the
studio edits its hit volumes and attacks.

## Install

In a clone of modkit, `uv sync`, then `uv run mhfu-port --help`. For a wheel, see the root
README's [Wheels](../../README.md#wheels). Building reads both extracted games
(`mhp-formats extract`) from `--data` / `--p3rd-data`, or `MHFU_DATA` / `MHP3RD_DATA`.

## Example

Each submodule's `__all__` is its public API. A manifest in `ports/` names the donor's files, the host and the build settings (see
[`ports/`](../../ports)), and is the only input:

```bash
uv run mhfu-port build ports/zinogre.toml    # zinogre.bin, the model PAC, and its Lua modules
uv run mhfu-port inject ports/zinogre.toml   # the same, placed for the framework to load
```

```python
from mhfu_port import build, manifest
from mhfu_port.data import Data

port = build.build(manifest.load("ports/zinogre.toml"), Data.find())
port.pac, port.summary.text()
```

`build` runs as steps (`donor`, `host`, `record_map`, `binding`, `parts`, `skin`, `layout`,
`animation`, `pac`), each a function a tool can stop at:

| Module | Does |
|---|---|
| `records` | Which donor bone each MHP3rd animation record drives; the records are not positional |
| `rig` | The skeleton the port ships: the donor's, reordered so each animation stream is one run of joints |
| `retarget` | Matches the donor's bones to the host's, to ship the host's skeleton instead |
| `mesh`, `skin` | The donor's geometry, bound to the rig by the donor's own weights, by distance, or by the host's |
| `layout` | Which executor entry each donor clip goes to: the manifest's, else the packer's; and the Lua module that carries it to the game |
| `motion` | The donor's moveset, every stream, as MHFU's in-game animation in those entries; `put` writes an edited clip back into an entry |
| `fk` | The engine's forward kinematics: joint matrices and skinned positions for any clip and frame |
| `model` | A model PAC of either game read into skinned groups, textures and clips; imports nothing of `mhfu` |

## From Monster Hunter Frontier

`mhfu-port frontier FOLDER --host SPECIES -o OUT.bin` puts a Frontier monster's model, textures and
clips into that species' model PAC (`mhfu_port.frontier`), with the host's own clip in a slot the
monster leaves empty where both share a rig. FOLDER is one
`emNNN.pac` as [ReFrontier](https://github.com/Houmgaor/ReFrontier) unpacks it. Without `-o` it
lists the meshes, and `--glow MESH` draws one additively, for glowing veins on black. With
`--port FILE.toml --enemies mhfemd.bin` in place of `--host` it also writes the port's clips, moves
and hit modules beside the PAC: his own attacks, hurt volumes and damage grids
([ports/README.md](../../ports/README.md)). What it reads and refuses: [docs/formats/frontier.md](../../docs/formats/frontier.md).

## Checking a build

| Command | What it prints |
|---|---|
| `mhfu-port diff OLD NEW` | Two builds compared group by group and clip by clip |
| `mhfu-port verify PAC --manifest M` | A structural audit against the donor: stream partition, driven palette joints, tears across the body's fork, joints a clip blows up, every vertex's weights |
| `mhfu-port validate PAC` | The engine's rules (`constraints`) on any monster PAC; `build` refuses a port that breaks one |
| `mhfu-port pose PAC --manifest M` | The port's clips against the donor's, joint by joint |
| `mhfu-port stretch PAC [--fork]` | How far each clip pulls the mesh apart, and the tear across the fork |
| `mhfu-port floor PAC... --host 75` | Where the idle pose puts the feet by the animation alone, against the host (not where the game puts a port) |
| `mhfu-port fidelity M` | The port's skin weights against the donor's own |
| `mhfu-port slots`, `labels` | Which host move plays which ported clip; hand labels checked against a build |

## A port against the original

`mhfu-port bench M ORIGINAL PORT` plays every move the donor's brain picks in both games, with
neither running, and compares the monster's clips, pose, way, turn, hits and what it sends off, which
flies over a flat floor without walls (`mhfu_port.bench`). It
needs [`snapshot_runner`](../../ppsspp/README.md#the-snapshot-runner) and a folder with a snapshot of
each game ([`ppsspp_debug.snapshot`](../ppsspp-debug/README.md#calling-a-games-functions-without-the-game)),
taken where the monster's frame begins, while it stands in combat: MHP3rd stopped at `0x0889F99C`,
MHFU with this build of the port at `addresses.OBJ_TICK`, each with the monster in `a0`.

The situations and the limits of what counts as the same, as visible and as wrong are data in
`bench/bench.toml`. A pair that is wrong fails the command unless the manifest names it
([`[[deviation]]`](../../ports/README.md#exceptions)). A stage's walls and slopes, effects and sounds
are not compared.

## The donor's brain

| Command | What it prints |
|---|---|
| `mhfu-port brain ID` | An MHP3rd monster's AI script as text (`mhfu_port.brain`; [format](../../docs/formats/p3rd_ai_script.md)) |
| `mhfu-port brain --check` | Every monster's script lifted and encoded back to the game's bytes |
| `mhfu-port p3moveset ID` | The monster's (main, sub) pairs, the clips each plays and the pairs it enters, as CSV (`p3moveset`) |
| `mhfu-port own M` | The own moves a manifest's `[brain.pairs] ... = "own"` derives from the donor: each chain, across the pairs its handlers hand over to, its clips, its attacks as donor record to host record (a spare one with the donor's volumes, `brain.spare`), its turn, and the findings (`brain.own`) |
| `mhfu-port splice M` | A manifest's `[brain]`: the donor's routine translated into the host's script, the findings on what did not carry over, the size and the longest run (`brain.splice`; `--source`, `-o FILE`) |

`splice` writes an edit set for the host's row, which `mhfu brain push|deploy --doc FILE` sends on.
A donor pair that `[brain.pairs]` maps to an own move of `[moves]` becomes `enter 16 k 0`, `k` its
slot in `mhfu_port.moves.slots`; a list value (`[[1, 2], "own"]`) enters each item in turn.
`[brain] charge = true` keeps the donor's `switch_query` on the two args the framework's charge
helper answers (charged, cooldown running; any other query is taken as answer 0) and has the
build write the donor's charge-ups, transform, chips and cooldowns into the moves module for it
(`brain.charge`, `p3charge`).
`[brain] fatigue = true` also has the build write the donor's stamina into the moves module for the
framework's helper, and the splice read it as `if_gauge_a_low` (`brain.fatigue`).
`-o FILE` holds code translated from the game: keep it in the workspace, never in a repo. How a
donor routine maps onto the host's brain is in the
[format notes](../../docs/formats/p3rd_ai_script.md#onto-an-mhfu-brain),
[fatigue](../../docs/formats/p3rd_ai_script.md#fatigue) and
[charge](../../docs/formats/p3rd_ai_script.md#charge).

## Ratings

`mhfu_port.rating` holds the documents of a port's quality rating: a scorecard (`port-scorecard`)
and a render judge's judgement (`port-judgement`), both JSON, and the owner's calibration
ratings (`owner-rating`, TOML). Each carries a `version`; a file of another one is refused. The
rubric is data in `rating/rubric.toml`: every metric with its marks, the render
criteria and weights, the part weights and the map from finding-code prefixes to metrics.

| Command | What it does |
|---|---|
| `mhfu-port scorecard show CARD` | A scorecard as Markdown (`rating.markdown`) |
| `mhfu-port scorecard check CARD...` | Each file against the schema |

A card is made by the studio's `port rate`; reading one needs no studio.

## Licence

GPL-3.0-or-later: it is built on `mhp-formats`, which contains code derived from
[mhff](https://github.com/svanheulen/mhff).
