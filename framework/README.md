# framework

`mhfu_framework.prx`, the plugin that runs mods inside MHFU (EU, ULES01213): a C++ core, the mods
composed into it at build time, and a Lua host that runs mods from the memory stick and reloads
them when they change. `mhfu_boot.prx` loads it on a real PSP.

## Build

Needs docker, uv and make.

```bash
make -C framework          # both PRXs, compiled in the pinned pspdev image
make -C framework clean
```

| Output | |
|---|---|
| `build/mhfu_framework.prx` | the plugin |
| `build/mhfu_boot.prx` | the real-PSP loader: a kernel plugin that loads the framework from its own directory once the game shows the title or a menu |
| `build/*.elf` | the same with symbols and relocations |
| `build/gen/addresses.gen.h`, `addresses_table.gen.inc` | the address map, rendered from `packages/mhfu`; Lua reads it as `mhfu.addr`, an entry built when first read |
| `build/gen/lua_api.gen.h`, `.inc` | the `mhfu` table's C side, rendered from the declaration files of the framework and its modules |
| `build/gen/host.gen.h` | the host's constants (log limits, mods dir, worker timing, entity values), rendered from `lua/host.toml`, which mhfu-sim reads too |
| `build/gen/hooks.gen.h`, `hooks.gen.inc` | every hook's id and row, rendered from `hooks.toml` by `tools/hooks.py`; only `src/core/hooks.cpp` reads the rows |

The image budget is `FRAMEWORK_BUDGET` in `Makefile`, raised in a reviewed change.

`mods.manifest` lists the mods linked into the plugin, one directory under `mods/` per line; `#`
disables one. Every mod directory is compiled either way.

## Example

A mod is a `.lua` file in the memory stick's `mods/` (below). This one logs every big monster as
it spawns:

```lua
mhfu.on_bigmonster_spawn(function(_, species, slot, hp)
  mhfu.log(string.format("[hello] species %d in slot %d, hp %d", species, slot, hp))
end)
```

A mod may also define a global `mhfu_tick()`: it runs at 2 Hz in a quest area and while the hunter
roams Pokke village; menus, dialogue, prompt zones and loads pause it.

`lua/examples/` has five to start from: an animation override, a second big monster in a quest,
the ported Brute Tigrex and Zinogre, and a small Zinogre that follows the hunter around the
village (`village_follower.lua`, on the village NPC calls `mhfu.npc_*`).

## Modules

The plugin carries three modules, each with its own README:

| Module | |
|---|---|
| [monster-ai](modules/monster-ai/README.md) | the big-monster runtime: brain rules, move player, fatigue, charge, monster events, AI scripts from the stick |
| [village-npc](modules/village-npc/README.md) | village NPCs of our own, from Lua |
| [port-runtime](modules/port-runtime/README.md) | `mhfu_port.lua`, the Lua runtime for ported monsters |

## Memory stick

```
PSP/PLUGINS/mhfu_framework/
    mhfu_framework.prx
    mhfu_boot.prx       real PSP only
    plugin.ini          PPSSPP only
    mods/*.lua          Lua mods, loaded at boot and reloaded when they change
    mods/lib/*.lua      Lua libraries, run by require and reloaded when they change
    brain/*.mhai        AI script containers, installed by a mod (`mhfu brain deploy`) or a port
    framework.log       written at run time
```

`plugin.ini` for PPSSPP is [`plugin.ini`](plugin.ini), the one copy; the release bundle and
`mhfu scenario run` ship it. PPSSPP ignores a file without both sections (the addresses are EU
only). Its `memory = 64` gives the emulated PSP the extra RAM that village NPC models, entity
clones, relocated overlays and the debug shell's bridge live in.

On a real PSP under PRO CFW, `seplugins/game.txt` names `mhfu_boot.prx` instead:

```
ms0:/PSP/PLUGINS/mhfu_framework/mhfu_boot.prx 1
```

The plugin loads on a cold boot. A PPSSPP savestate saved with it running carries it, its threads
and its build: loaded or launched with `--state`, that build runs on. A state saved without it
has none until the next cold boot.

## Lua mods

| `lua/` | |
|---|---|
| `meta/mhfu.d.lua` | the core's part of the `mhfu` API, every function and constant with its doc; the build registers exactly what the declaration files of the framework and its modules declare |
| `lib/` | `_prelude.lua`, embedded and run before any mod |
| `tools/` | `cli_bridge.lua`, the in-game side of `mhfu shell` |
| `examples/` | small mods to start from |

A library in `mods/lib/` runs once, when a mod first requires it:
`local port = require("mhfu_port")`. Require at a mod's top level; later, while the Memory Stick
may be busy, `require` refuses to read a new library. A mod that needs a newer API checks
`mhfu.api_version`. Errors from the boot load are written to `framework.log` right after it;
lines logged while the Memory Stick may be busy (a quest load) follow within half a second of play.

Mods share one 448 KB Lua heap. `framework.log` gives `live=` after each mod and library loads,
and `VM ready` the largest free block, which bounds what a hot reload can compile. A Lua thread's
stack is 32 KB: C calls nested too deep for it (`gsub` inside its own callback, some 30 levels) are
the error `C stack overflow`. `print` writes nowhere; log with `mhfu.log`.

An editor with the Lua language server (VS Code's Lua extension) gets completion and hover docs
from `.luarc.json` at the repo root; `mhfu.addr` needs `make -C framework
build/gen/addresses.gen.lua` once. Outside this repo, add `framework/lua/meta`, `framework/lua/lib`
and each `framework/modules/<module>/meta` (and `port-runtime/lib`) to `workspace.library`.

## Files of your own

`mhfu.inject_register(file_id, path)` serves a file of yours when the game loads the one it
stands in for: big and small monster PACs, stage PACs and NPC model PACs. A monster or stage PAC
may be larger than the game's while the quest has the room; an NPC PAC may not. In a quest with
three monsters in one group a larger third one needs more room than it takes, and some quests
refuse it. A file that is missing or does not fit leaves the game's own, and `framework.log` says
so. A larger file counts from a quest built after its registration, and a changed path from the
next quest. When the first registration of a session comes from a mod added in the village, and no
mod listens for quest targets yet, that can take until a title or menu screen has passed. `mhfu inject` places
a file and prints the call.

A port's quest swaps come from its mod (`mhfu-port inject --replace`, [`ports/`](../ports)). Only
one port gets the one species number, and a wave loads one AI overlay: a port cannot join or
replace a monster in a wave that also holds a species of another AI overlay.

## Moves of a port's own

`mhfu.move_play(ent, { entry = 46, attacks = { { 56, 6 } } })` plays executor entry 46 as a
move on a big monster: the move rides a native carrier pair (default `(0,2)`, the Tigrex's
alert hub), its clip goes on every body part, attack id 6 spawns when the clip crosses frame 56,
and when the clip ends the carrier hands back to the monster's own brain. A reaction, a hit
that flinches it for one, ends the move at once. An attack can also end at a frame
(`{ 56, 6, 80 }`), and while the move plays the host's own attacks and effects for the entry
its clip sits in are skipped (`host_attacks = true` keeps them). It runs in C on the AI step
em_vhook wraps (`include/mhfu/move.h`), so it needs a cold boot and a spawned big monster.
`projectiles = { { 26, 0, 34, 0, 40 } }` fires the game's projectile kind 0 from bone 34 at frame
26, 40 degrees down, and `flames = { { 20, 2, 36 } }` lights the mouth's flame at bone 36 (`mhfu.Move`). From
the debugger: `mhfu move ride <port>`, then `mhfu move play 46 --attack 6@56-80`. A move asked
for while the monster's notice runs (it knows the player, not yet in combat) waits for the roar
and the combat entry; the call's `force` starts it at once (`mhfu.move_play(ent, spec, true)`).
`mhfu.monster_state(ent)` says whether it noticed the player, is in combat, runs its notice.

`start` and `stop` are clip frames: the clip starts at `start` (the executor's a3, so every part
agrees and an attack before it never spawns) and the move ends when the timing part's cursor
reaches `stop`, as the clip's end or `length` would end it. Neither depends on the blend (2 to 5
AI frames held at `start`) or on the cursor's rate (2.0 a frame, 2.8 enraged); `length` counts
AI frames from the dispatch and does.

## Monster events

The same AI step finds what a mod may answer, one AI frame after the engine's change at most,
raised on the 5 Hz registry poll (`include/mhfu/monster_events.h`): `mhfu.on_bigmonster_noticed`,
`_combat_entered` and `_combat_left` (the yellow eye beside the player's name), `_flinch` (with
the part), `_part_broken` (once per part, when its flinch count reaches its species' break row,
so two parts sharing a break id both raise it), `_tail_cut`, `_enraged` and `_calmed`
(ENTITY.FLAGS bit 0x20), each `fn(ev)` with the entity, the AI frame, the pair and the part.
From the debugger: `mhfu events --follow 60`.

## Own moves from a manifest

A port's own moves sit in a registry by slot (`mhfu.em_move`): `mhfu.addr.OWN_MOVES` of them, and
the turn keys (`EM_KEYS`), travel samples (`EM_SAMPLES`), code-turn values (`EM_TURNS`) and lunges
(`EM_LUNGES`) they share, in one partition block. These are consts in `addresses.toml`, sized there:
raising one is that one line, every offset after it is laid out from it. A run
a pool holds already, anywhere in it, word for word (a lunge byte for byte), is shared, not
appended: `mhfu_port.moves.Pools` counts the same way, so a module its check passes fits. The seam's
brain, in C on the AI step, plays one through the move player when asked (`mhfu.em_play`), when the
move before it ends on its clip, its length, its stop or a wall and names it as its `after`, or when a rule
says (`play_move`, and `from_move` to fire while one plays). `mhfu_port.lua` does all of it from the
port's generated `<name>_moves.lua`: `port:move("stamp")` (`ports/README.md` "Moves and
behaviour"). Its `tip` goes to `mhfu.em_tip`: each tip joint takes its carrier's pose after the
species brain, so the tail stays whole until it drops. Its `look` goes to `mhfu.em_look`: the neck
turns toward the target while a clip plays that the donor looks in, and the head's hit volumes with
it.

An own move's `steer` (`mhfu.MoveSteer`) sets how YAW follows its clip: a turn curve, a turn
toward or away from the hunter at `rate` units a frame, a fixed turn, walls that end the move. The
hunter and away turns apply on every frame of the move unless the steer has a `window = { from,
to }`: then only while the clip frame part 0's cursor leaves is in `[from, to)`, as the donor turns
in a cursor window. `hold` says what such a turn does while the clip still stands at `start`,
blending in: as the window says, `"stands"`, or turns `"only"` then. `extras` is a list of up to
`STEER_EXTRAS` more turns, each with its own window, taken in the same AI frame.

`blend` is the AI frames the clip stands at `start` while it blends in from the pose before, 0 a cut,
below 0 as many in which no clip moves the monster;
without it the entry's own blend applies, or what the dispatch before left. While a clip blends in
MHFU moves the monster by the step after `start`, MHP3rd by the one before it: a `lead`, that step as
a sample of `travel`, plays it MHP3rd's way, by the weight the clip has in the pose, or whole in the
blend's last AI frame with a `blend` below 0. `speeds = { { frame,
percent }, ... }` plays the clip at `percent` of the engine's speed from a clip frame on: the player
writes `ENTITY.CLIP_RATE` for it and gives the engine's value, 1 or the rage's, back when the move
ends.

A move can travel by code, as MHP3rd's airborne steps do, where the clip carries nothing.
`steer.travel` is the monster's own (x, z) every `mhfu.addr.STEER_KEY_STEP` on the
move's clock, the clip frames since its `start` and `STEER_KEY_STEP` for each AI frame the clip stood
there blending in: cumulative, x toward its left and z forward in its frame when the move began, as
16-bit samples of 1/`STEER_TRAVEL_SCALE` units (8 hex digits a sample in the moves module,
`mhfu.steering`), at most `STEER_SAMPLES` a move. Each AI frame the move player adds the curve's
change (straight lines between samples; the frame that starts the clip adds the first) to POSITION,
turned by the entity's own YAW when the move began (the base the clips' facing rides on), or as
`along` says: `"facing"` by that YAW as it turns, `"faced"` the same before the AI frame's turns, which
come after the travel then, `"target"` by the bearing to the target when the move began, `"target_z"`
the same and only its world z. It is scaled by the monster's size.
It does so before the engine's root motion, wall push-out and floor in the same frame: walls
undo it as they undo root motion, and the floor keeps the height. `steer.lunge = { window = {
lo, hi }, near, span, base, range, sight, at }` travels toward the target across the clip frames (lo, hi]: by
the target's XZ distance `d` when the move began, nothing under `near`, else `base + range *
min((d - near) / span, 1)` units along the bearing to the target then, in world axes, with `near`,
`span`, `base` and `range` times the monster's size. `sight = "kept"` goes along the bearing as
the clip before it began, `"now"` along the one of each AI frame, `"ahead"` along the monster's own
facing, and one with an `at` takes `d` and the bearing as the cursor comes to that clip frame.
The target is what `ENTITY.TARGET` points at,
the player when it is 0 or not RAM: the turn reads it every frame, the lunge at the move's first,
the brain's distance and side gates too. A turn's `rate` is YAW units a frame at clip speed 1 (times
the clip's speed / 2 in play) and turns the entity's own YAW, which the clip's turn rides on. An
`after` on the same carrier plays in the AI frame its move ends, the carrier not entered again; it
keeps the entity's own YAW, and the jump in the clips' facing fades over its blend. A fixed turn
with a `window` turns `total` across it by the cursor instead of over `frames` AI frames. All of it
is data in the registry and in `mhfu.move_play`'s steer; a move without it writes what it always
did.

A move's own yaw can follow a code turn, MHP3rd's entity-yaw curves. `steer.code_turn` is the YAW
units turned since the move's `start`, cumulative, every `STEER_KEY_STEP` on the clock (4 hex digits
a value, signed 16 bits, at most `STEER_TURNS` a move; `mhfu.steering`). Each AI frame the entity's
own YAW (the base the clips' facing rides on) moves by the curve's change, as travel does, a loop
included. `turn = "aim"` scales it by the angle to the target on the
frame that starts the clip over the curve's last value, so the move turns exactly that angle along the
curve's shape; with a `window` it spreads that angle across it instead, at most `total` degrees, a
`total` over 180 always to the side of its sign.

An AI script plays own move k with `enter 16 k 0` (`mhfu.addr.OWN_MOVE_MAIN`): the enter-action
stub enters the slot's carrier (the hub `(0,2)` for an empty slot, the game never sees main 16),
files a forced play, and the brain starts the move at the next AI step; the script carries on after
its `enter` once the move and its `after` chain end and the carrier hands back. `mhfu.em_status()`
has `own_enters` and `own_last`, and the ring shows `(16, k)`.

`enter 17 k 0` (`OWN_COMBO_MAIN`) is combo k, from 0, registered with `mhfu.em_combo(k, first, then)`
once the moves are: the stub enters the hub and files the id (it reads no slot past the registry),
and the brain plays slot `first`, which must ride the hub, with slot `then` following in place in the
AI frame it ends, as an `after` does and instead of `first`'s own. Only that play follows: any
other play of `first`, a reaction, a stop or a replacement drops the `then`. It is how one shared
move hands over to a different attack for each caller without a slot per pair.

A move ends early at one of its `near.frames` with the target nearer than `near.distance`
(`mhfu.MoveNear`); with `ends` its `after` does not play, a combo's `then` still does. A `stop` up to
`MOVE_HOLDS` past the end of a clip that does not loop holds its last pose.

## Rules on monster events

A brain rule (`mhfu.em_rule`) with `on = "<event>"` fires in C in the AI frame the event is seen,
`part` narrowing a flinch or a break; capacity `mhfu.addr.EM_CFG.RULES_COUNT`. A rule on the
flinch owns the reaction replacement while installed: a flinch of its part, in a frame its gates
and conditions hold, enters its own move's carrier instead of `(4,x)`, and the move plays from the
next AI frame. `force = true` plays a rule's move past the notice wait. While em75's tail cut
`(4,4)` waits for its drop, on a model with the mesh 1 the dropped tail draws, requests, plays and
rules wait with it, and the events, signals and rage requests seen meanwhile reach them after it.
`ports/README.md` "Moves and behaviour" has the manifest's side.

A rule also takes `conds` that must all hold (`{ "hp_below", 0, 30 }`: op, arg, value; the ops are
`mhfu.EmCond`: HP percent, broken parts, enraged or calm, the hunter's side of the monster, a
chance rolled last, a counter against a number), `effects` it applies each time it fires
(`var_add`, `var_set` on a counter; `enrage`, `calm`), a `signal` that fires it in place of `on`,
and `no_play = true`: it plays nothing and applies its effects. Each AI frame the rules that play
nothing run first, every one that holds wherever it sits among the others, so a counter counts the
frame's events whatever plays; then the first rule that plays and holds fires, seeing the
counters as they stand. The counters (`mhfu.em_var`), signals (`mhfu.em_signal`) and the parts
broken so far are the monster's board, reset with a new monster; a port names them in its moves
module's `vars` and `signals` (`port:var`, `port:fire`). The board holds
`mhfu.addr.EM_BOARD.VARS_COUNT` counters and `SIGNALS_COUNT` signals, a rule
`mhfu.addr.EM_RULE.CONDS_COUNT` conditions and `EFFECTS_COUNT` effects. The partitions em_vhook
takes grow with the rules and moves; its log lines give their sizes.

## Rage and the tail cut

The `enrage` and `calm` effects (and `mhfu.em_rage(true | false)`, `port:enrage()`, `port:calm()`,
which queue the same on the board for the brain, since Lua must not write the monster's flags from
its thread) use the engine's own levers: `enrage` sets the start pending in `ENTITY.FLAGS` unless
the monster is enraged, so the engine's rage start runs in the next AI frame (it roars), and
`calm` leaves one frame on `ENTITY.RAGE_TIMER` while it is, so the engine's own end runs.
`mhfu.em_natural_rage(false)` raises the species' anger threshold once per monster so damage never
starts rage (`true` restores it). `mhfu.em_sever_gate(pct)` wraps the species' tail-cut gate
(`OBJ_VTABLE.CUT_GATE`, a vtable swap) so the tail cuts only below `pct` percent of the monster's
HP, or never at -1; the species' own gate still runs on the cuts it allows. A port's moves module
sets the last two with `natural_rage = false` and `sever_below = <pct>`, -1 for a rig without a tail
tip, which has nothing to drop; the quest's end drops both.

## Fatigue

MHFU's monsters tire of nothing and its AI script cannot count, so `mhfu.em_fatigue{ ... }`
(`include/mhfu/fatigue.h`) keeps a stamina for the wrapped species' monster in C and shows it to
the script as gauge A low: `if_gauge_a_low` is true at or below 30 % of gauge A, which em75 never
tests and nothing drains. The brain charges a cost when the monster enters a pair (`pairs = {
{ main, sub, cost } }`) and when the move player starts one of our own moves (`own = { [slot] =
cost }`), halved at or below `low_hp` percent of HP and never while enraged or tired; at 0 stamina
the monster is tired for `tired` AI frames (gauge A low, `calm` keeps its anger from starting rage)
and then has `refill` stamina. The first AI step picks the stamina from `starts` by the board's
generator, and a new monster starts afresh. A moves module's `fatigue` table does all of it with
the port (`own` keyed by move name there too); the quest's end, `mhfu.em_clear()` and
`mhfu.em_fatigue(nil)` drop it, and `mhfu.em_fatigue_status()` reads the state. Do not arm it on a
species whose AI step drains gauge A itself (those that call `GAUGE_A_LATCH`).

## Charge

MHP3rd's Zinogre charges a gauge, transforms at 100 and stays charged until hits wear it out; its
AI script asks the species "charged?" (`mhfu.addr.CHARGE_QUERY_CHARGED`, 0) and "is the cooldown
running?" (`CHARGE_QUERY_COOLDOWN`, 6) with `switch_query`, which em75 answers 0 to.
`mhfu.em_charge{ ... }` (`include/mhfu/charge.h`) keeps that state in C for the wrapped species'
monster and answers the two: em_vhook wraps the species' query slot (`MONSTER_VTABLE.QUERY`) with a
frame-free, branchless stub that returns the helper's table for that monster, and the species' own
answer for every other entity and arg.

The gauge rises by `ups[slot] = { g95, g75, g40, glow }` (at 95, 75, 40 percent of the monster's HP,
and below) when the move player starts that own move, whoever asked, and `cooldown_up` frames of
cooldown start; they run down while it is not charged. A hit (an AI frame in which its HP fell)
takes `chip_gauge` from the gauge, or `chip_durability` from the durability while charged. At 100,
once the move player is idle and no chain is due, it plays the `transform` own move, forced: its
start sets charged, durability 100, gauge 100. Durability 0 or a `discharge` pair (the knockout, the
traps) discharges it: gauge 0, `cooldown_out` frames of cooldown. With `grid` it is hit by that
damage grid while charged and by the first while not. The state stays across areas; a new
monster, the quest's end, `mhfu.em_clear()` and `mhfu.em_charge(nil)` reset or drop it, and
`mhfu.em_charge_status()` reads it. A moves module's `charge` table does all of it with the port,
its `ups` keys and `transform` by move name or slot; `mhfu-port` writes it from the donor's code
with `[brain] charge` (docs/formats/p3rd_ai_script.md).

## AI scripts from the stick

`mhfu brain deploy EM [FILE]` writes a species' AI script as an `MHAI` stick container,
`brain/brain_row_NN.mhai`, and a mod beside the others, `mods/brain_row_NN.lua`, that calls
`mhfu.brain_install(path)` (`mhfu brain build` writes the container alone). A port with a
`[brain]` needs no mod: `mhfu_port.lua` installs its `brain/<name>.mhai`. The framework checks
the container, stages it and points the species row's header words at it now and after every quest
load re-reads the overlay (`include/mhfu/brain.h`): a monster that starts its script later runs it,
one already running keeps the game's. `brain_install` returns the row, or nil and why; installing a
row again replaces it, and the replaced image stays where it is, never freed, unless the container
is the row's live one, which stages nothing (`[brain] row N id X unchanged`); `mhfu.BRAIN_MAX` rows
fit. `mhfu.brain_status(row)` gives the container's `id`, where the image sits and, as `maps`, the
map types whose header word points into it now. The container is staged in PPSSPP's `memory = 64`
window when there is one, else in a block of user-partition memory (a real PSP, PPSSPP's 32 MB
mode), taken at install and capped at 256 KB for the session; `framework.log` says which, as
`staged raw` or `staged partition`. The mod is one of the 16 scripts hot reload tracks, and
reloads, so installs again, when it changes. `docs/formats/ai_script.md` has the container.

Checked in PPSSPP with an edited Tigrex script (`--lane`, a cold boot into a quest with a native
Tigrex): `framework.log` gives `[brain] row 75: 17 word(s) to image ...` once per quest load, the
monster's script words lie in the image and every instruction it dispatches runs there, and a
second quest without a cold boot repoints the row again (`brain_status(75).patched` counts both).

## Calling the game from C

C calls a game function through `mhfu_call(fn, a0, ...)` (`mhfu/call.h`, word arguments only).
The game's VFPU code stores quads into its stack frame, which needs 16-byte alignment, and
psp-gcc keeps frames at 8: a direct call halts the game at the first such store.
`tests/test_engine_calls.py` refuses one.

## Tests

`uv run pytest framework` compiles framework sources for the host and runs the Lua against the
declared API; it needs a host `c++` (else those tests skip) and `lupa`, which `uv sync` installs.

## Status

Runs in PPSSPP and on a real PSP under PRO CFW, for MHFU EU only. `mhfu.api_version` is the Lua API's version.

## Licence

MIT.
