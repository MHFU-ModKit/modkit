# mhfu-live

Drive a running MHFU in PPSSPP: sessions and lanes, automation from memory reads,
observation of what the game does, and pushes of edited AI scripts.

## Install

In a clone of modkit, `uv sync`. For a wheel, see the root README's
[Wheels](../../README.md#wheels).

## Example

`mhfu_live` drives the game in PPSSPP through its debugger (`ppsspp-debug`): boot, walk, talk,
take a quest. Every step waits on what memory says, never on a count of button presses, since
the game's menus drop presses.

```python
from mhfu_live import boot, quests
from mhfu_live.session import Session

with Session.launch(cold=True) as s:  # PPSSPP here, or in the modkit container
    boot.to_village(s, "english")
    quests.take(s, 1, "Giadrome")  # rank 2, the first quest naming the Giadrome
    s.game.player.hp
```

| Command | What it does |
|---|---|
| `mhfu go-on-quest --rank R --quest NAME` | Cold boot to standing in the quest |
| `mhfu start`, `mhfu stop` | The game with its debugger open, or stopped |
| `mhfu shell` | A debug shell on the running game: player, monsters, animations, hit volumes |
| `mhfu rig load\|save\|where\|teleport\|summon\|pin\|speed` | Set up a live experiment: savestates, the player on the floor at x, z, a big monster beside the player, pinned HP (`--cull`: no small monsters in the section), fast-forward |
| `mhfu rig hold\|aim BONE` | A big monster's AI script held until its next reaction; the player put before one of its bones, facing it |
| `mhfu brain push EM [FILE \| --doc brains/emNN.toml]`, `restore EM`, `status` | A species' AI script, as lifted or edited (`FILE` is `mhfu script EM --source` edited, `--doc` a brain file of edits; checked first), pushed into the running quest (PPSSPP's 64 MB mode) with its monsters moved onto it, until the next quest load; the game's own back; what is pushed and who runs it |
| `mhfu brain build EM [FILE] -o OUT`, `deploy EM [FILE]` | The same script as a stick container, in a file (`build`) or on the memory stick with the mod that has the framework install it in every quest (`deploy`, no game needed; a monster already running keeps the game's script) |
| `mhfu rig points\|goto\|walk` | Named points of a map document; the player put at one (one area change away) or walked to it, exit to exit |
| `mhfu observe trace\|cost` | Which engine functions a big monster's overlay calls in each of its states, and how often, without stopping the game |
| `mhfu hits [--seconds N] [--reach R] [--json OUT]` | A big monster's hit census: per (main, sub) pair its entries, attack spawns (and those within reach of the hunter), hits on the hunter and damage |

`mhfu_live.script` reads a big monster's AI script state from the running game (`monsters(mem)`:
its header, where each context resumes, the interrupts raised), which the studio's Brain tab marks
on the script's lines.

Named points live in a map document's `map.toml` (`mhfu.points`; the studio's map editor sets
them). `mhfu rig goto NAME --map DIR` changes area straight to the point's stage and puts the
player on its floor; `mhfu rig walk NAME...` walks there. The walk's route crosses stages by
their files (floor, walls, exits): an exit counts only if a walk reaches it. Besides walking it
takes three things the collision gives: climbable walls (material 9 or 10), ledges (an unmarked
step of 120 to 350 units) and drops off a cliff (one way). Climb points in the document replace
a ledge the collision gets wrong. Both need the extracted game (`--data` or
`MHFU_DATA`); `MHFU_MAP` names the document.

```python
from mhfu.files import Extracted
from mhfu_live import route
from mhfu_live.rig import Rig
from mhfu import points

wall = points.find(points.load("maps/snow"), "tigrex_wall")
with Rig.open(state=6) as rig:
    plan = route.Map.live(rig.s, Extracted.find())
    rig.goto(wall, plan)  # one area change: about two seconds
```

PPSSPP must open its debugger at startup (`RemoteDebuggerOnStartup = True` in `ppsspp.ini`).
`MHFU_ISO` names the game image, `MHFU_PPSSPP` a PPSSPP binary not on `PATH`, and
`MHFU_LAUNCHER=docker` (with `MHFU_CONTAINER`) uses the container from `ppsspp/`.
`--lane N` (`MHFU_LANE`) runs a hidden PPSSPP of its own, so several run side by side
([`ppsspp/README.md`](../../ppsspp/README.md)).

## Scenarios

A scenario file ([`scenarios/`](../../scenarios/README.md)) is one in-game experiment: what goes on
the stick, how the run starts, what is sampled and what must hold. `mhfu scenario run FILE` plays
one in a lane, `mhfu scenario suite smoke|full --lanes 4,5` plays a suite.

- `smoke` is the files that list it: the PRX boots, events reach Lua, a brain rule fires, a port
  fights, a mod hot-reloads. About 5 minutes on two lanes from cached starts. Run it before the PR
  of a branch that changes the PRX, a Lua library, a port manifest or a brain file.
- `full` is every file, a smoke file three times, a lockstep file twice with equal metrics, plus
  each port for 5 minutes, each Lua example, a village NPC, `rig.goto` over three points and a
  15-minute soak. About 40 minutes on two lanes.

```python
from pathlib import Path
from mhfu_live.scenario import suite

out = Path("~/.cache/modkit/scenarios/suites/smoke").expanduser()
summary = suite.run_suite("smoke", directory=Path("scenarios"), lanes=[4, 5], out=out)
print(summary.table())  # one line per scenario; summary.exit_code is 0 when all passed
```

The suite orders files by the cache key of their start, so one cold boot serves every file of a
key on a lane, retries a run that is `invalid` once from a cold boot, and writes `summary.json`.
It holds `~/.cache/modkit/heavy.lock` and each lane's lock, and refuses to start while another
process has one. The probe mods the files load are in `scenarios/mods/`.

## Hit census

`mhfu hits` attaches to a game already in a quest (`--lane N` or `MHFU_LANE`; it never starts
one) and watches the first big monster (`--slot N` for another) for `--seconds` of emulated time
with four log-only breakpoints, so the game keeps running: the pair change, the species' attack
spawner, the attack table setter (which node a hit came from) and the engine's HP change of the
hunter. It prints one line per pair, with how many entries, spawns, hits and points of damage
were in reach (`--reach`, units from the hunter at the spawn), and writes the census with every
event under `--json`.

```text
pair     entries   dwell  spawns in reach  hits in reach  damage  ids
(0,3)         40   18.4s       0        0     0        0       0  -
(1,4)         22   31.2s      22       19    19       17    1331  6x22
```

The hunter's HP is held (`--hp`, default 1000; 0 leaves it) and small monsters are zeroed
(`--keep-small`), so the damage is the big monster's and the window measures what it deals, not
whether a hunter survives. `--engage` brings the monster back by one summon when it is out of
the section, far in combat or idle. The window ends early (exit status 1) when the hunter dies or
leaves the area.

A zero is a result only if its breakpoint can fire, so the last lines name every breakpoint that
logged nothing, and a spawner that logs while no node is built, or the reverse. em75's attack
spawner is an address of the list; any other species' is the one its overlay calls like a moveset
(`mhfu attacks`), which needs the extracted game (`--data` or `MHFU_DATA`); a species with none
(em01, em33) is refused with that said. Do not arm another debugger connection meanwhile:
PPSSPP logs to the newest one only.

```python
from mhfu.files import Extracted
from mhfu_live import clips, hits
from mhfu_live.rig import Rig

with Rig.attach() as rig:
    _, monster = clips.monster(rig.s)
    aim = hits.target(monster.vtable, Extracted.find())
    print(hits.report(hits.run(rig.s, monster, aim, seconds=60)))
```

## Status

The automation boots the first save slot and is tested in German and English; French, Spanish and
Italian are untested.

## Licence

MIT.
