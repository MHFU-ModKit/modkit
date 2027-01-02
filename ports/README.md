# Ports

A manifest, `<name>.toml`, describes one monster ported from MHP3rd or Frontier: the donor's files
(`[source]`), the MHFU monster it rides (`[port]`), how it is built (`[build]`), and what the
studio and the Lua runtime read: its clips, moves, behaviour, hurtboxes, parts, hitboxes, attacks
and effects. The schema is `mhfu_port.manifest`; a key left out takes its default. The files are
written whole by `mhfu_port.manifest.save`, so they carry no comments; edit them in the studio
or by hand.

## Build

```bash
uv run mhfu-port build ports/brute_tigrex.toml    # brute_tigrex.bin
uv run mhfu-port inject ports/brute_tigrex.toml   # built and placed on the memory stick
```

`build` writes the model PAC that `[port] pac` names, from the extracted games in `MHFU_DATA`
and `MHP3RD_DATA`, and `<name>_clips.lua`, `<name>_moves.lua`, `<name>_hit.lua` (the hurtboxes, the
damage grid, the attacks and their volumes) and, where a clip turns, `<name>_turns.lua` beside it;
`inject` puts those modules in the memory stick's `mods/lib/` (`--lib` elsewhere) and, for a port
with a `[brain]`, its script as `brain/<name>.mhai`. The built files are game data: never commit
them. A port on any host but the Tigrex has no species number of its own: a real monster of the
host species becomes the port.

## Who a port replaces

The port file does not say it: it is chosen at the install.

```bash
uv run mhfu-port inject ports/zinogre.toml --replace Giadrome --replace Tigrex
uv run mhfu-port inject ports/zinogre.toml                    # keeps the choice
uv run mhfu-port inject ports/zinogre.toml --replace none     # clears it
```

`--replace` takes a species by name or number. `inject` writes `mods/zinogre.lua`, which holds the
choice; with none a port on the Tigrex replaces nothing. A port on another host takes the place of
every monster of its host, and the choice comes on top. There is one species number per game start:
of two ports on one host only one works.

Each install writes that mod anew and brings `mhfu_port.lua` into `mods/lib/`. A mod of your own
goes under another name and is installed with `--no-mod`, as the examples in
`framework/lua/examples` are: a second mod that defines the port stops an install, and so does a
`mods/<name>.lua` that `inject` did not write.

## Clips

Every clip of the donor's moveset goes into the port, each in an executor entry: the action id
(`a1`) that plays it. A donor clip is known by its MHP3rd id, `stream * 100 + slot`, so a
stream-0 id is its slot. `[clips.<name>]` names a clip, and with a `slot` places it too:

```toml
[clips.howl]
source = 2      # the MHP3rd clip; the packer gives it its entry

[clips.dash]
slot = 3        # the executor entry it is pinned in
source = 205    # without it, the clip numbered like the entry
```

The builder packs the rest: a clip whose id is under the host's entry count into the entry of its
own id (entry 100 + s plays slot s of the odd streams), every other clip, by id, into a free
entry, first those the host fills (its own brain asks for them), then the others from 0 up to
122 (the Tigrex has 123 entries). No clip goes to an entry the host plays on some
body parts only (the Tigrex's 24 and 25, head and neck over an idle body). An entry no clip
takes stays empty: the host's clips do not fit the port's skeleton. Two entries go by what a clip
does: the host walks with entry 3, with low HP with entry 10, and stops only once the clip has gone
the way asked, so the donor's looping clip with the pace nearest the host's own changes places with
the clip there.

A `slot` pins its clip on top of that packing: the clip the packer had in its entry takes the
entry the pin freed, so placing a clip swaps it with the clip there. A name without one pins
nothing and moves nothing. The studio's Clips panel lists every clip by MHP3rd id and names and
places them.

A `start` cuts the source: the entry holds its frames `start` to `start + frames` only, so one
source fills several entries, each cut pinned. Cuts that meet share the pose there, so a reaction
the engine plays over two entries runs straight through. The cuts of one source free its entry
once; another clip they displace takes a free entry:

```toml
[clips.flinch_tail_cut]       # (4,4): em75 drops the tail when entry 65 ends
slot = 65
source = 111
start = 0
frames = 2

[clips.flinch_tail_cut_drop]  # (4,15), which the drop enters
slot = 83
source = 111
start = 2
frames = 284
```

With `copy = true` a cut stands beside its source, which keeps its entry; the clip it displaces
takes a free one.

The port's clips have fewer keys than the donor's (`mhfu_port.thinning`): a joint may sit a few
units off the donor's curve, which does not show; clip lengths are the donor's.

`<name>_clips.lua` maps each clip's name (the manifest's, else `clip_<entry>`) to its entry, and
`mhfu_port.lua`'s `P.define` reads it as the port's clips, so no mod keeps a copy of the layout.
`mhfu-port pose` checks that each entry plays its clip. `<name>_turns.lua` holds each entry's turn
curve for `mhfu move play --curve`; moves carry their own, so the game never loads it.

## Moves and behaviour

A move with `main` and `sub` paints a host pair: the pair keeps its hitbox, damage and timing,
the clip is the port's, and the game ends it (no `after`). A move without them is the port's own,
played by the framework's move player on its carrier (none given: the
`hub` of its row in `mhfu_port.hosts`: em75's `(0,2)`, em01's `(0,17)`):

```toml
[moves.stamp]
clip = "stamp_right_claw"
attack = [{ id = 6, frame = 56, end = 80 }]   # an attack record, spawned and ended at clip frames
start = 24                                     # the clip starts at this frame ...
stop = 86                                      # ... and the move ends at this one
after = "dash"                                 # played when this one ends; own or a pair

[moves.stamp.steer]
turn = "clip"       # or still, hunter, away, fixed (angle over frames)
walls = true        # a wall ahead ends it
```

An own move can also fire a projectile of the game and light the flame at a fire breather's mouth, at a
clip frame and from a bone of the port's skeleton (from 1 on); attacks, projectiles and flames are 4 a
move together:

```toml
[[moves.fire_low.projectile]]
frame = 26
bone = 34
kind = 0            # Rathian's fireball, the default
pitch = 40          # degrees down; yaw = degrees to where he heads, without the clip's own turn

[[moves.fire_low.flame]]
frame = 20
bone = 36
kind = 2            # the flash of a shot, the default; 1 = a flame that hangs there
```

A projectile, its trail and its burst are drawn from the PAC's effect model (entries 5 and 6), which a
port keeps from its host. The fireballs 0, 11 and 12 use its first three meshes, so they look like fire on
Rathian (em01) and like whatever those meshes are on another host. The thrown 2, 3, 13, 25, 26 and 27 use
seven, Blangonga's chunks 15, 30 and 34 three. The game hangs on a missing mesh, so the build refuses a kind
whose meshes the model lacks, and every kind that is not tested.

`[effect_meshes]` puts meshes of the donor's own effect model (MHP3rd or Frontier) into the port's, with
their textures, and a projectile's `mesh` names the one that flies:

```toml
[effect_meshes.snowball]
source = 1          # the donor's mesh
slot = 0            # the host's mesh it replaces; left out: added behind them
size = 0.5
glow = true         # drawn additively, as fire
tint = "A0F0FF"     # RRGGBB its texture is multiplied with; left out: see below
shift = [0.0, 0.15] # moves its texture, u and v: the donor scrolls some, which stand still here

[[moves.throw.projectile]]
frame = 102
bone = 13
kind = 15
mesh = "snowball"
```

Left out, a mesh that `[brain.projectiles]` has flying takes the colour the donor's effect gives it (the
mean of one that pulses), any other stays as its texture is. The game draws what flies in white, so its
tint goes into its vertices, or into a copy of its texture where it fades out or takes the scene's light.

`mesh` holds for the kind, also for another monster of the quest that fires it, until the quest ends. Only
what flies changes: the trail and the burst stay the kind's own meshes (a chunk's burst is 1 and 2), so give
those a `slot` to change them. The fireballs always draw 0 and 1, so a `slot` is their way too.

`[projectile_kinds]` makes a kind of the port's own, which a projectile's `kind` names. It flies and hits as
the file says, and no native monster's changes:

```toml
[projectile_kinds.ball]
speed = 90.0        # units a frame along its pitch
gravity = -2.0      # what a frame adds upward
radius = 130.0
power = 40
hits = "hit"        # knocks the hunter down; "weak" staggers. With power 0 "wind", "gale" (longer),
                    # "tremor" and "quake" (longer) hold it where it is
offset = [0.0, 20.0, 0.0]   # from the bone, on the bone's axes
mesh = "snowball"
look = "tumbling"   # or still
impact = "snow"     # or none: what the game shows where it ends
```

How it flies and what it leaves behind can be said too:

```toml
[projectile_kinds.orb]
speed = 76.0
mesh = "orb"
life = 56           # frames until it is gone, faded out over the last 12; left out: until it hits
height = 350.0      # starts this high over the monster's own place, times its size, not at the bone
hover = 120.0       # glides this high over the floor instead of landing
swing_frames = 30   # a projectile's own `swing` is how far out to the left it goes in that time, and back

[[projectile_kinds.orb.splash]]   # a mesh that grows and fades where it ends, three at most
mesh = "ring"
frames = 10
start = 0.2         # its size, times the mesh's own, at first and at last
end = 1.5

[projectile_kinds.orb.trail]      # a mesh it leaves behind, time after time
mesh = "spark"      # or a number of the game's own effect model, there in every quest
every = 6           # frames from one to the next
life = 11           # how long each shows, 8 * every at most; it fades over the second half
start = 1.0         # its size, as a splash's
end = 1.5
tint = "FFC800"
opacity = 0.7
glow = true         # drawn additively
rides = false       # true: it stays on the projectile
faces = true        # the camera; false: it points the way the projectile was sent

[projectile_kinds.orb.blow]       # what it does to a hunter beside the damage
element = "thunder" # or fire, water, dragon, ice: the resistance that takes from the damage
status = "paralysis"   # or sleep, poison, deadly_poison, stench, fatigue, defence_down, snowman
amount = 3          # how much of the status a hit adds; stench and fatigue need none
stun = 20           # added to the count that stuns the hunter from 50
guard = 30          # its weight on a guard: from 15 a medium recoil, from 40 a heavy one
angle = 0           # the push, in degrees to the left of the way the monster faces; left out: away from the hit
pierces = false     # true: only Guard Inc. holds it

[[moves.throw.projectile]]
frame = 58
bone = 1
kind = "orb"
swing = -600.0      # four different ones to a kind
```

In `[brain.projectiles]` the trail is read from the donor's effect unless a `trail` is given; `life = 0`
is none. The blow is the donor's too, as it is for the moves' own attacks; its blights have nothing
like them in MHFU and are left out.

A kind with a `fuse` strikes instead of flying, and `strikes` says where, all as one of the move's
projectiles. They stop when the move's clip ends or is cut short:

```toml
[projectile_kinds.bolt]
speed = 0.0
mesh = "warning"    # on the floor until the fuse is out; only one without power may go without
fuse = 20           # frames until it goes off and its splashes show
waits = 5           # and until it hits
lasts = 5
radius = 200.0
power = 80
turns = true        # the angles go with the monster's yaw; left out: they are the world's

[[projectile_kinds.bolt.splash]]
mesh = "bolt"

[[moves.call.projectile]]
frame = 60
bone = 1
kind = "bolt"
strikes = [{ frame = 66, distance = 1300.0, angle = 50.0 }, { frame = 106, distance = 1200.0 }]
```

`distance` is from the monster's place, `angle` in degrees to the left, `frame` the clip's. A kind has four
patterns at most.

Eight own kinds fit in a quest, all its ports together, and long patterns take a place too; one that finds
no place is logged and does not fly. The bursts draw meshes 1 and 2 of the effect model, as above.

`start` and `stop` are clip frames, so they hold at any blend and cursor rate; a `stop` past the end
of a clip that does not loop holds its last pose until then. `length` is AI frames from the dispatch,
which the blend and the rate change. An attack must lie inside `[start, stop]`. A move derived from a donor pair gets its `start` and `stop` from the donor's own
clip frames (`mhfu-port own` lists them).

What the donor's code does besides its clip is a derived move's too; the build works it out, a
port file never holds it:

| Field | What it says |
|---|---|
| `travel` | Cumulative x, z, a sample every 2 clip frames; an AI frame the clip stands blending in counts 2. The AI frame that starts the clip moves by the first |
| `along` | The frame `travel` is in: `start`, `facing`, `faced` (as it stood before the AI frame's turns), `target` or `target_z` |
| `code_turn` | The yaw the code adds, cumulative YAW units (65536 a turn, past half a turn as the negative rest) on the same clock; the clip's facing rides on top. With `steer.turn = "aim"` it is scaled to turn exactly the angle to the target at the move's first frame; with a `steer.window` that angle is spread across the window, at most `steer.angle` degrees (360 or -360: always round to that side) |
| `lunge` | Travel toward the target by its distance; `sight` says which bearing it goes along (`start`, `kept` from the move before, `now`, or `ahead`, the monster's own facing), `at` the clip frame the distance is taken at |
| `blend` | AI frames the clip blends in, 1 a cut, negative where the monster does not move by its clips meanwhile |
| `lead` | What it moves by while the clip blends in |
| `speeds` | (clip frame, percent) from which the clip plays at that speed |
| `hand` | How long the move after it blends in, by the angle to the target still left: 16 hex digits |
| `steer.settles` | The least `hand` n from which the move turns out that angle while it blends in; `travel` and `code_turn` then begin after the blend. 16: they do, and the angle stays |
| `steer.slides` | What each AI frame of that moves the monster by, along the world's axes |
| `near` | Clip frames it ends at early with the target nearer than `distance`, or, `past`, once it went further than the target stood; `once`: near at any time before is enough; `ends`: the moves after it do not play. With `covers` it is a walk: it ends in any frame, from the one in `frames` on, once the monster has gone `distance`, signed, further than the target stood at that frame (none: at the start; `keeps`: `distance` more than what the move before it had left of its way) |

A picker, `pick`, is a move with no clip and no slot of its own:

```toml
[moves.p3_2_26]
pick = [[0, 63, "p3_2_26_a0"], [64, 127, "p3_2_26_a1"], [128, 191, "p3_2_26_a2"], [192, 255, "p3_2_26_a3"]]
```

Each entry is an arc of the target's bearing to the left of the move's facing, in 256ths of a turn
(0 to 127 the left half, as `if_target_in_arc`), and the own move, a variant, played in it; the arcs
cover 0 to 255 once. A donor pair that `[brain.pairs]` maps to a picker is entered as nested
`if_target_in_arc` over its variants. A list that names a picker and an own move,
`"7,23" = ["own", "p3_7_0"]`, enters one combo per variant: `enter 17 k 0`
(`mhfu_port.moves.combos`, written as the module's `combos`), which plays the variant, then the move
in place. An `after` may name a picker by the side, with or without a variant for a target ahead (one arc
either side of 0): where the target is as the move ends picks. Where the donor picks the next move
that way, the build makes that picker, `<name>_next`. The build makes a picker where a donor handler plays other plans by the bearing of the
target (`p3_7_23_a0` ... are its variants).

`[behaviour]` decides when a move plays, as a graph. A block is `[behaviour.blocks.<id>]`: its
`kind`, the kind's params flat beside it, `at` (canvas x, y), `next` (the blocks it feeds), `play`
(the moves a path that gets here plays) and `label`. A move on the canvas is
`[behaviour.moves.<name>]`: `at` and `during`, the blocks fed while it plays. The kinds and their
params are `mhfu_port.behaviour.KINDS`, which the studio's palette shows: events (`on_noticed`,
`on_flinch`, `on_signal`, ...), the base monster's state (`idle`, `any_time`, `host_state`),
conditions, modifiers and effects.

```toml
[behaviour.blocks.b1]     # the head flinches: play flinch_head in place of the host's flinch
kind = "on_flinch"
at = [260.0, 480.0]
part = 0                  # only the flinch of this part
play = ["flinch_head"]

[behaviour.blocks.b2]     # while the dash has played 10 frames, stamp if the hunter is close
kind = "played_for"
at = [260.0, 360.0]
frames = 10
next = ["b3"]

[behaviour.blocks.b3]
kind = "distance"
at = [480.0, 360.0]
hi = 800.0
play = ["stamp"]

[behaviour.moves.dash]
at = [0.0, 360.0]
during = ["b2"]
```

A path starts at an event or state block nothing feeds, or at a block a move lists in `during`,
follows `next` and plays the moves in each `play` it reaches; fan-out and fan-in make more paths.
Each path is one rule the framework checks every AI frame in C, and one playing path fires a frame;
a pair rule waits while an own move plays. Among the paths that play, higher on the canvas is
checked first. A path holds one event, one state and at most one block of a kind, but for
conditions and effects (below); a block on no complete path is loose, which loads but does
nothing. A cooldown waits after the path fired; a limit caps how often.

### Conditions, effects, counters and signals

| Role | Kinds |
|---|---|
| condition | `monster_hp` (share of max HP, from `lo`, below `hi`), `part_broken`, `rage`, `hunter_side` (front, left, right, behind; its left is the monster's own), `chance` (rolled last), `counter_is`, `flag_is` |
| effect | `counter_add`, `counter_set`, `flag_set`, `enrage`, `calm`: applied each time the path fires |
| event | `on_signal`: a mod raised it |

Condition and effect blocks may repeat on a path: a rule holds 4 conditions and 2 effects
(`monster_hp` with both bounds is two conditions). All conditions hold, or it does not fire.

A path that ends at an effect block with no `next` and no `play` plays nothing: it applies its
effects and counts as fired (cooldown and limit work). The rule table lists every no-play path
first, then the playing paths, each group by canvas order (higher first), and the framework runs
it in that order every AI frame: all the no-play paths, then the first playing path that holds. A
path's rank (the studio's `#n`) is its place in the table, so a no-play path outranks every
playing path wherever it sits on the canvas. On `on_flinch` a no-play path never replaces the
host's reaction. Its `force` and `mode` have nothing to act on, so a no-play path refuses them.
`any_time` and `idle` are pair gates: a path from them waits while an own move plays, and fires in
the frames between moves.

Counters and flags are named in the blocks (`[a-z][a-z0-9_]*`) and made on first use: 16 a
monster, signed 16 bits, 0 at first and again for a new monster (a flag is a counter that is 0 or
1). Signals are named the same, 16 a monster. `<name>_moves.lua` carries each rule's `conds`,
`effects` (`{ op, arg, value }`, the board indices resolved), `signal` and `no_play`, and the
top-level `vars` and `signals` tables that number the names by sorted name. In a mod:

```lua
local n = port:var("flinches")      -- the counter's value
port:var("flinches", 0)             -- set it
port:fire("roar")                   -- raise a signal: true if the port has it
```

A signal fires its rules in the AI frame the brain takes it, once. An unknown name is logged once.

A flinch rule that plays a move is armed ahead of the flinch: its conditions are judged in the
AI frame before the host step that flinches, so a counter it tests misses the flinch about to be
counted, in any order: a rule that counts flinches and one that acts on the count go on the
following frames, not on the flinch itself.

`enrage` starts the engine's own rage, roar included, unless the monster is enraged; `calm` ends
it, if it is. In a mod, `port:enrage()` and `port:calm()` ask the same, applied in the brain's
next AI frame. `[behaviour] natural_rage = false` stops the monster's own anger from ever
enraging it, so only an `enrage` effect or a mod does (default: on). `[parts.<name>]
sever_below = 50` (1..100, on the one severable part, `severable = true`) lets the tail cut only
below that share of the monster's HP; the module carries it as `sever_below`, and left out, a cut
lands whenever the engine allows. A donor without a tail tip is never cut: the build says so by
itself, and refuses a `severable` part.

An event fires in the AI frame it is seen; `part` narrows a flinch or a break to one part (`[parts]`
names them; em75's: 0 head, 1 neck, 2 body, 3 tail, 4/6 the left/right foreleg, 5/7 the left/right
hind leg). With `source`, the donor parts each stands for, the build takes the volumes the port is
hit in and their damage from the donor, the second damage grid included: a donor that is hit by it
while charged picks it by the charge, any other by the host's rage. `on_flinch` plays an own move in
place of the host's flinch: the engine counts the flinch and applies the damage, then enters the
move's carrier instead of `(4,x)`; a flinch that breaks a part plays the break path's move instead.
An own move asked while the monster's notice runs waits for combat, so the "!" and the roar are not
cut; a `force` block plays it at once (its carrier `[0, 4]` is the roar pair, which the notice
enters itself).

A schema 1 file, with `[[rule]]` tables, is refused: load and save it with mhfu-port 0.2.0.

`build` and `inject` also write `<name>_moves.lua`, the moves and the compiled rules as the game
runs them: each own move's executor entry and turn keys come from the same build as the clips module, and
a move it cannot carry (no entry, an attack past its clip or with no host record) or a path that
does not compile fails the build. `mhfu_port.lua`'s `P.define` takes it when a mod gives no `moves` or `rules`, and
`port:move(name)` plays an own move. A module re-written while the game runs (`inject`, the
studio's play in game; each writes only a module that changed) is the port's from the next tick;
its `build` lets `mhfu_live.moves.play_own(..., build=)` wait for that. `mhfu move ride NAME --brain` boots a
port with them; `mhfu move play --own NAME [--force]` plays one of its own moves.

## A new port of an MHP3rd monster

The model's file number, the donor's number and the joints of its parts are what a file has to say;
the build reads the rest from the two games:

```toml
[brain]
donor = 42          # its emNNN number: its own script picks the moves, its own moves are derived
fatigue = true      # it tires as it does there
flinch = true       # its own flinch in place of the host's
```

It keeps the donor's distance from walls, and leaves an area on foot where the donor does
(docs/formats/p3rd_ai_script.md, "Leaving an area").

`mhfu-port own ports/<name>.toml` lists each move with what could not be carried over. What it
gets wrong can be said in `[brain]` (`splice`, `entry`, `pairs`, `when`, `queries`, `attacks`:
docs/formats/p3rd_ai_script.md). `[brain.cells]` and `[brain.combo]` change how often it plays a combo
(there, "Changes to the combat tables").

What the donor throws or spits is read from its moves too: when, from which bone, at which angle, how fast it
flies and falls, its reach and its power. What it looks like is yours to say, by the donor's `class,kind` as
`mhfu-port own` lists it; one that is not named here is left out:

```toml
[brain.projectiles."5,49"]
mesh = "snowball"
look = "tumbling"   # as in an own kind
impact = "snow"
bone = 7            # only where the donor's bone is not known
```

The mesh and its size are in the donor's model PAC: entry 7 lists its effects, and the snowball's and the spit's
is the first. At its byte 0x68 it holds the species << 8 with the mesh (a u16), the `source` of
`[effect_meshes]`, and at 0x78 a scale (3 f32), of which about 0.43 is the `size`: measured on film for these
two only, 1.0 and 0.77. The effect ends in the tracks that scroll its texture, frame and value for u and for
v; `shift` is one of those values.

Donor kinds that differ only in their yaw and swing, as the Zinogre's orbs (class 40), share one own kind.
`[[brain.projectiles."5,50".splash]]` adds splashes as an own kind has them.

What the donor sets on the ground is read as strikes with their patterns: the Zinogre's lightning (40,15) and
class 3, the wind and the tremors a landing makes. Those show nothing, so an empty entry is enough:
`[brain.projectiles."3,13"]`.

With `kind` a projectile of the game flies instead, at its own speed, and `pitch` (degrees added to the
donor's; so is `yaw`) is there to make it land where the donor's does. One `mhfu-port own` cannot read the
flight of needs it.

## Exceptions

`mhfu-port bench` holds a port's moves against the original's. A pair it finds wrong and that stays
so is named, with what is wrong about it and why; the bench fails on anything else:

```toml
[[deviation]]
pair = [7, 98]
measures = ["missing_hit"]       # see bench.toml
reason = "why this cannot be as in the original"
```

## From Monster Hunter Frontier

`ports/frontier/` holds these: `[source] game = "frontier"` with the monster's `emNNN` number as
`model`, and a `[brain]` whose `donor` is that number. Every command and the studio take such a file
like any other; what reads MHP3rd's files only (`verify`, `pose`, `fidelity`, `bench`) refuses it.
It is built from two folders, by option, variable or the studio's Setup:

| Folder | Option | Variable |
|---|---|---|
| The PC client, which holds `mhfo-hd.dll` | `--frontier-data` | `MHFZ_DATA` |
| What [ReFrontier](https://github.com/Houmgaor/ReFrontier) unpacked of `emNNN.pac` and `mhfemd.bin` | `--frontier-unpacked` | `MHFZ_UNPACKED` |

- Every pair the script enters needs a host pair or an own move of `[moves]`; none can be `"own"`.
- `[build] glow` lists the meshes drawn additively (`mhfu-port meshes 80 --game frontier` numbers
  them); with `glow_enraged` only while he is enraged.
- A move's `anim` is the monster's own clip number, an attack's `id` his own attack id. The build
  reads that attack's record and volumes, his hurt volumes and his damage grids from the client and
  `mhfemd.bin`, so none of them is in the file. A second grid is the
  enraged one.
- A clip number past the host's list of actions works too: the build brings his rows for it.

```bash
uv run mhfu-port inject ports/frontier/espinas.toml --replace Rathian
```

## Example

`framework/lua/examples/ported_brute.lua` loads the Brute Tigrex in place of a Giadrome;
`ported_zinogre.lua` the Zinogre with its manifest's moves and behaviour.

The Zinogre's moves are the donor's: `[brain]` splices MHP3rd's own script (`base_3`, its charged
picker `base_6` and its normal one `base_5`) into em75's brain, so what he picks, when he charges
up (the helper's gauge, `[brain] charge`) and when he is tired (`[brain] fatigue`) is the donor's.
A donor pair plays a host pair (a turn), the authored move that is the donor's
(`charge_up`, `dash`, `dash_stop`, `break_howl`) or an own move derived from the donor
(`"own"`); a pair that only turns, then enters another (a wrapper), turns by its own picker, four
variants the donor's wrappers share (`p3_7_23_a0` to `a3`: the clips 9, 38, 37 and 8 by the side and
how far round the target is), and plays the move of the pair it leads to, as a combo of the two;
pairs whose derived moves come out identical (twins) share the first one's, and the ten whose donor
handler hands over elsewhere derive their own chains. A derived
move goes on into the pair the donor's handler hands over to (`p3_7_12` into `p3_7_156`), and
equal tails are one move. What a handler does by code, not by its clips, is derived with them: its
travel, a lunge, a half turn, and a jump's height as a lifted copy of its clip in a free entry
(`Move.travel`, `Move.lunge`, a fixed `steer`, `Move.code_turn` and `aim`, `Clip.lift`;
docs/formats/p3rd_ai_script.md). The donor's walks are derived moves on their own walk clips: em75's
(1, 0) walks to a destination its own script sets first (docs/formats/p3rd_ai_script.md). His 137
own moves take 4711 of the registry's 5696 turn keys (a run the registry holds twice is held
once), 1447 of its 1792 travel samples, 322 of its 448 code-turn values, 10 of its 12 lunges, 137 of
its 160 slots and 88 of its 96 combos.

What stays of the hand-built rules, after the brain's own picks (2 plays nothing and so runs
first):

1. The notice plays `notice_howl` at once, before anything that idles.
2. Combat start sets the flag `in_combat`, combat end clears it; both play nothing.
3. A break of the head plays `flinch_head`; of the left foreleg `topple_left`; of the right
   `topple_right`; of any part `break_howl`. A topple is a sequence: fall, lie helpless, get up,
   then `stamp` (`after`).
4. The signal `roar` plays `notice_howl`.

His tail cuts only below 50% HP (`sever_below`); natural rage stays on.

## Status

| Manifest | Donor | Rides |
|---|---|---|
| `brute_tigrex.toml` | Brute Tigrex (MHP3rd model 5248) | Tigrex, replacing the Giadrome |
| `lagombi.toml` | Lagombi (MHP3rd model 5354) | Tigrex, replacing the Giadrome |
| `zinogre.toml` | Zinogre (MHP3rd model 5339) | Tigrex, replacing the Giadrome |

All build and animate in the game with the Tigrex's AI. Every clip of the first and the last plays
in the game, on the frames the build gives it in every body part, the Zinogre's in entries 100 and
up included (`mhfu clips sweep`). Each is hit in its donor's own volumes. Their moves and hitboxes
are work in progress in the studio.

## Licence

MIT.
