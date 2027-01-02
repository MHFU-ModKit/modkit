# MHP3rd AI script

A monster's brain in MHP3rd is bytecode, as in MHFU, with its own opcode numbering and no gate
operand. The script picks what the monster does next; the moves themselves are code in the
overlay. Read and written by `mhfu_port.brain` (`mhfu-port brain ID`): the 71 ids that have a
script lift into trees, and each routine encodes back to the game's bytes. It is static
research: nothing here has run on a PSP or in PPSSPP. A manifest's `[brain]` carries one routine
into an MHFU host's script ([below](#onto-an-mhfu-brain)). The MHFU script is
[ai_script.md](ai_script.md).

## Finding a script

- game_task's species table has one 8-byte row `{u32 records, u32 info}` per monster id (1 to 74).
  `info & 0xFF` is the number of slots; `records` points at `{u32 descriptor, u32 file}` pairs,
  one per slot (m0, m1, ...). The engine file id is the extracted one plus 1 (`0xFFFF`: the
  descriptor sits in game_task). m0 and m1 are the same code linked twice; 33 ids have four slots (m2 and m3 too).
- A **descriptor** is in the em overlay. Its `+0x14` points at a table of 13 list pointers, in
  this order: base (routine 0 starts the script), call, walk, event interrupts 3 to 7, the
  pending-state pair, death, hit reaction, event interrupt 11, trigger. `p3ops.LISTS` names them.
- A **list** is `u32` routine addresses, 0 for an empty slot, and has no length: it ends where
  the next item starts, usually after one zero word. An item is a descriptor, a list table, a
  list or a routine that a descriptor field or a list slot points at; finding every extent is a
  fixpoint (`p3.Region`).
- Sibling ids share lists (Brute Tigrex 23 and Tigrex 58), except the pairs {6, 20}, {8, 54},
  {9, 55} and {19, 57}, which share an overlay but not their scripts. Ids 65, 66 and 67 have no
  script.
- A routine is named `<list>_<index>` after the first slot that holds it (`base_0`, `call_12`,
  `death_0`).

## Instructions

An instruction is an opcode byte and `u8` operands. The opcodes are 0x00 to 0x6F and 0xFF;
`p3ops.OPS` has each one's name, kind, operands, flow and a line on what it does. 0x10 is the same
end as 0xFF (`end_alias`). 0x70 to 0xFE do not exist. A name with an offset in it (`if_flag_3a8`)
is a placeholder for a byte the species code or an unnamed field owns.

The length comes from one rule, the game's own: a plain opcode is 1 byte plus its operands. A
block opcode has a sub-code after it:

| Sub-code | Marker | Bytes |
|---|---|---|
| 0 | opens the block, with the opener's operands | 2 to 4 |
| 1 | a case: one value byte (a case value, or a random branch's weight) | 3 |
| 2 | else (an if) or default | 2 |
| 3 | break (`repeat` only) | 2 |
| 0xFF | ends the block | 2 |

The block shapes (`p3ops.Kind`): 36 ifs, 41 switches, `random`, `repeat` (a loop) and `transit` (a
bracket). An if's true-branch sits between the opener and its first marker. A `random`'s weights
add to 100 against a draw % 100; `switch_roll` does the same with its case values. Blocks nest,
and a marker belongs to the innermost open block of its opcode: a `repeat`'s break sits inside
the ifs of its body, and the decoder keeps it as a `Leave` there.

A routine runs from its entry to an end instruction at block depth 0. Nothing jumps inside a
routine, so decoding it linearly is exact. An end inside a block is an ordinary instruction (a
dead end after `goto_base`).

- `enter` and `wait` yield; everything else runs on.
- `call` runs a routine of list 1, `call_base` one of list 0, `call_list2` routine 0 of list 2;
  all come back. `goto_base` restarts routine 0 of list 0.
- What follows an end depends on the list its routine runs from.

## Onto an MHFU brain

A manifest's `[brain]` names a donor routine (`entry`) and a routine of the host species' script
(`splice`). `mhfu-port splice` (`mhfu_port.brain.splice`) reads both games and makes the host
routine's body the donor's, as an edit set that `mhfu brain push|deploy` carries on. The host
keeps everything else: when and where it roams, target pick and interrupts; how it gets there is
the donor's ([Leaving an area](#leaving-an-area)). A `[brain]` with only a
`donor` is enough: what it leaves out is read from the donor ([Defaults](#defaults)).

- The host routine keeps its leading plain instructions and its `end`. The donor's `entry` is
  pasted after them without its `end`, and so is the base routine it ends on with `call_base`.
- A `call n` in pasted code runs a new routine `p3_<name>` that ends `end return`. A `call` from
  there is inlined, so no call nests deeper than one level. Where that makes a branch longer than
  the game's scan for the next marker goes (`walk.GUARD`), the routine is pasted where it is called
  instead, and what it calls stays a call.
- A donor op maps as below; any other op is a finding.

| Donor | Host |
|---|---|
| `enter m s` | `enter M S 0`, the pair from `[brain.pairs]`; an own move there: `enter 16 k 0`; a list there: one `enter` per item; a picker (below): nested `if_target_in_arc`, one `enter` (or combo) per variant |
| `random` | `random`: each weight `w` becomes `w * 32 / 100` by largest remainder, at least 1; a zero arm goes. Too many live arms for MHFU's 13 branches (the padding one counts): an outer `random` over groups of at most 12 and an inner `random` per group, all reading one draw (`P3_SPLIT`, below) |
| `switch_range` | `switch_range`: case `k` is bucket `k + 1`, the default the last, a missing case copies the default |
| `switch_mode` | `if_mode2` for mode 1, the default as its else |
| `if_enraged` | `if_enraged` |
| `if_facing ang` | `if_pursuit_off_facing` at `ang * 360 / 256` degrees with the arms swapped; past 127, `if_off_facing` |
| `switch_query arg` | `[brain] charge`: args 0 (charged) and 6 (cooldown running) stay a `switch_query`, which the framework answers, cases ascending and repeats dropped; an arg that asks how the donor stands is an `if_var` ([Posture](#posture)); any other is answered with `[brain.queries]`, else 0: that case's arm or else the default, the rest dropped (`P3_FOLDED`, naming them) |
| `switch_dist` | `switch_dist`: the cases are hundreds in both; a case at or under an earlier one, which no distance reaches, goes |
| `switch_hp` | `switch_hp` with each case one higher: MHP3rd's matches the integer HP percent at or below it, MHFU's below it |
| `if_hp_low` | `switch_hp` with the donor's own percent, one higher |
| `if_target_side` | `if_target_in_arc 0 127`: the target's bearing minus the facing in the first half turn (bit 15 clear), arms as they are |
| `if_target_in_arc lo hi` | the same |
| `nop` | dropped |
| `switch_global_540` | its case 2, the only value the scripts test (the default without one): the host has no such word |
| `if_target_state sel` | 7, whether the target is in the monster's area, holds in a fight, and 9, whether it is laid up, does not; any other as the next row |
| `if_target_state`, `if_tired`, `if_stamina_low`, `if_target_set` | no host state: `[brain.when]` picks the arm; with `[brain] fatigue`, `if_tired` and `if_stamina_low 0` are `if_gauge_a_low` ([Fatigue](#fatigue)) |
| `if_object_near` | false |
| `set_target 0 0 0` | dropped: the host picked its target before |
| `set_latch`, `switch_latch` | folded: case 0 when something between them yields, else the default |
| `switch_prev_call` | `if_var` on `[brain] history` (unset: the host's first free variable, `mhfu script N --vars`), which each called routine sets to its own index on every path, after the read where it reads |
| `set_flag_eb8` | dropped on the way out of an area: the host's engine keeps that mark itself |
| other map and area ops | none: the host's roaming owns them |

The history is one variable, MHP3rd's two ids: the variable holds the newest call, and a read before
the routine's own note sees the call before it. The note goes first on each path, but the read's
arms follow the read, wherever it is (after code, in a branch, in its own default). That is right
while no call precedes the read in the routine, as at every site of the Zinogre's script: a
call before it would be the newest (`P3_HISTORY` warns), and two reads in a row, the second seeing
the first's note, are an error.

A random that can follow another draw in the same run gets an `rng_step2` first, as the host's
own picks do. MHP3rd draws a fresh number per pick; MHFU's `random` reads the entity's counter and
only a step moves it, by 1, so that pick reads the next value, not a fresh one (`CORRELATED_DRAW`
says so; the draws after another draw stay, as in MHFU's own scripts). The way back to the script's
start steps the draw 13 times (`splice.AGAIN`): a donor's pick that plays nothing draws again there,
and MHFU, with the draw it had, would take the same branch until the run ends.

A split `random` is one draw read twice: the inner random is the first node of its outer arm, gets
no step, and reads the outer's draw. The weights are rounded once over all the live arms, arm `k`
owning the slots `c_k` to `c_k + s_k` of the 32. A group's outer weight is its arms' slot sum, so
it owns the band `lo` to `hi`; its inner weights are its arms' `s_k`, the `lo` slots below the band
added to the first arm and the `32 - hi` from its end to the last (they never occur). Every value
then takes the arm one random over all of them would. A group of one arm is its body.

Findings are errors (`P3_DEVIATION` for a `[[deviation]]` of a pair the port does not play,
`P3_PAIR_UNMAPPED`, `P3_OWN_MISSING`, `P3_UNSUPPORTED`, `P3_HOST_OP`, `P3_UNDECIDED`, `P3_LATCH`,
`P3_HISTORY`, `P3_POSTURE` with no free variable, `P3_WIDE`, `P3_ROUTINE`, `P3_FATIGUE_HOST`,
`P3_FLIES`), which stop a build, warnings (`P3_FOLDED`, `P3_APPROX`, `P3_PAIR_UNUSED` (not for a pair
the charge table names or whose move another pair plays), `P3_WHEN`, `P3_WHEN_IGNORED`, a
`P3_HISTORY` for a call before the read) and notes (`P3_DROPPED`, `P3_WEIGHT`, `P3_SPLIT`, an `info` `P3_FOLDED`).

### Defaults

What `[brain]` does not say, the build reads (`mhfu_port.brain.defaults`):

- `splice`: the host's routine for combat (`COMBAT`).
- `entry`: the routine the donor's `base_0` goes on to in combat with a target; donors that share a
  script are told apart in it by their number.
- `[brain.pairs]`: `"own"` for each pair the splice enters, once the folds have dropped the others.
- `[brain.queries]`: what the donor's own function answers a `switch_query arg` in a plain fight
  (`Moveset.usual`), where that is one answer.

### Changes to the combat tables

`[brain.cells]` and `[brain.combo]` change how often the spliced brain plays a combo, and
`[brain.table]` copies a table for when a test holds, with the keys of a
[brain file](brain_file.md#an-edit-set)'s `cells`, `combo` and `table`. A choice and its branches go by
the donor's own addresses, `{donor}:{pc:08X}` (`mhfu-port brain ID --raw` lists them), which hold
whatever else the splice makes of the script; a choice that is pasted twice changes in both places.
What the script keeps of the host goes by the host's ids, as in a brain file. A combo names an own
move by its name. A branch the donor never takes (weight 0) is not in the script.

```toml
[brain.combo]
"slam twice" = ["p3_7_13", "p3_7_13"]

[brain.cells."58:09C70000"]
said = "near"                    # for messages
"58:09C70003" = 13               # of 32
"slam twice" = 4

[brain.table.hurt]
of = "58:09C70000"               # in the copy: "hurt/58:09C70000"
when = "switch_hp 30"            # below 30 percent
```

### Posture

A donor that stands in more than one way (on all fours, upright) keeps which one in a byte of its
entity, and its script asks with a `switch_query` of its own. The build finds both in the donor's
code (`Moveset.stance`): the query whose answer goes by one such byte alone. It walks every own pair
with the byte at each value; where the handler plays another way, the pair has a move for each
(`p3_7_21`, `p3_7_21_s1`). The splice notes the stance a move leaves in the host's next free
variable before it (`Move.stands`; no note where it leaves it as it was) and enters a pair with
several moves by that variable. Nothing of it is in the port file.

### Host pairs

A host pair needs what the host's own script does around it. em75 enters (1, 0) only after a
destination is set (`set_target kind=2`, a `walk_next` step) and, mostly, a turn (1, 2) toward it;
(1, 0) then walks there. Entered without one, it waits for good, and the script with it. So map a
donor pair to a host pair only where the host enters that pair the same way (`mhfu script <row>`
shows each site); a donor walk is derived (`"own"`).

The host's own script still enters (1, 0) in a port, after a change of area for one. The pair ends
once its clip has carried the monster the way asked, so the entry it plays (`HostRow.walk`) holds a
clip of the donor's that walks: the packer sees to it, and `mhfu-port verify` fails a port without.

### Leaving an area

Where the donor has a routine to walk from stop to stop (list 2, `walk_0`), a port on a host that
flies leaves as the donor does; one without it, as the Brute Tigrex, flies with the host. Nothing of
it is in the port file (`brain.leave`, `ways_out`):

- **The ways** are those of MHFU's own walking species, per map the host's script names an area of;
  where several walk one, the species most the port's size. Each stop is as wide as the port's own
  distance from walls needs, and as far past it as the donor's move comes to a stand (the Volvidon
  rolls on for 511): the game asks for the stop only then. An area none of them walks to or from
  (the Snowy Mountains' 94, where the Tigrex rests, and 99) is entered and left by the map's exits.
- **A stop in sight**: in the hunter's area the game sends a monster to the first stop it sees, and
  straight at the last when it sees none. A way with a place that sees none gets further stops, round
  the walls (`ground`). The area's way with the most stops comes first in the block: the game holds
  every way's stop to the number of the first.
- **The script**: every flight of the host's goes (`P3_FLIES`, an error, for one that stays), and
  `walk_out`, the donor's `walk_0`, runs at each stop. It starts with `set_lock 2`: many a way out
  ends on floor a big monster may not stand on, from which the game calls one back; each run of the
  script starts with `set_lock 0`. The target there is the stop, which
  `if_target_in_arc` never takes: a picker asks `if_pursuit_off_facing`, and a combo without a first
  move picks the side.
- **To rest**, where the host goes with little HP: the game holds a monster that still fights where
  it came in until a hunter is there, in the air excepted. So the fight ends (`set_combat 0`) where
  the host finds no hunter in the area.

### Distance from walls

A species' row holds the ball walls keep off it, in both games. A port has the donor's: 150 for the
Volvidon, where the Tigrex has 500. The second ball, about the body, stays the host's.

### Own moves

A `[brain.pairs]` value may name an own move of the port's `[moves]` (`"7,13" = "slam"`) instead of
a host pair; `"own"` stands for the move the build derives from the donor (below), `p3_7_13`. The
donor's `enter 7 13` becomes `enter 16 k 0`: main 16 is
`OWN_MOVE_MAIN`, which no species uses, and `k` the move's registry slot. em_vhook plays move `k`
in place of the pair and the script goes on after the `enter` when it ends, as for a host pair.

A value may be a list, played in order, each item one `enter` that yields: `"7,5" = [[1, 2], "own"]`
is the host's turn (1, 2), then the move. An item is a host pair, an own move's name or `"own"`; the
build charges the donor pair's stamina to the last item.

A pair can also name the move another pair derives, `"7,23" = ["own", "p3_7_0"]` where `"7,0" =
"own"`: a turn wrapper (a donor pair that turns toward the target, then enters another pair)
turns by its own derived move, then plays the move of the pair it leads to rather than a duplicate
of its own handler, and twin pairs (same clips, attacks and steer) share one move, which saves
slots and turn keys. The name must be `own_name` of a pair mapped to `"own"` (`Brain.derived`), and
that pair is not reported unused while another pair plays its move (`Brain.shared`). A wrapper's
own move plays other turns by the bearing of the target, so it is a picker (below): the script
enters one combo of a variant and the move after it for each arc, `enter 17 k 0`
(`OWN_COMBO_MAIN`), numbered from 0.

The slots are `mhfu_port.moves.slots`: the own moves by sorted name, numbered from 0, at most
`EM_MOVES.MOVES.count`. The moves module `mhfu-port` writes carries each one as `slot = k` and
`mhfu_port.lua` registers by it, so the number in the script, the module and the registry is one.
`mhfu-port splice` passes the slots; `-o` names the pair `(16, k)` after the move in the brain
file, so the Brain tab reads `Move (own k) slam`.

### Derived own moves

`"own"` has the build derive the move from both games' files each time, in `own.expand`
(`mhfu_port.brain.own`): the moves module, `splice` and the slots read the manifest it returns,
and nothing derived is stored. A move of the same name in `[moves]` is used instead.
`mhfu-port own M` lists them.

The donor's handler for the pair is run an AI frame at a time on the clip cursor its own tests
ask about (`mhfu_port.p3hits`), which gives a chain of steps, `p3_7_14`, `p3_7_14_2`, ..., each a
clip that hands to the next by `after`:

- **Clips.** The default path. A branch on something the build cannot know (a counter, a wait) is
  tried each way and the path that spawns most attacks and plays fewest clips is taken; the others
  are named in `P3_OWN_BRANCH`. A branch on the bearing of the target (the side rule, a compare of
  the angle to it) is not tried: see Arms. A clip the donor starts past its first frame gets that
  `start`; one the handler leaves at a frame it tests gets that frame as `stop`. Both are clip
  frames, so they hold at any blend and cursor rate (a blend holds the cursor 2 to 5 AI frames,
  enraged it runs 2.8 a frame). Only a step that ended on no frame of its clip (a pair, a loop,
  a test the cursor never changed) gets the `length`, in AI frames, the donor played it for.
- **Hand-over.** A handler that ends by entering another pair (not a rest pair) hands over to it,
  as MHP3rd does: the chain goes on into that pair's moves, `p3_7_12` into `p3_7_156`. The pair
  plays the `[brain.pairs]` move that names it (`"7,5" = "p3_7_4"`), else the one `own_name`
  gives it, derived the same way and so following its own hand-over; an authored move of that
  name is used as it is. Each pair is derived once, and a hand-over that would close a ring is cut
  where it closes. A hand-over to a pair the manifest plays as a host pair or a list, or the port
  cannot play (no clip, a clip the donor lacks, a walk that gave up), is not followed:
  `P3_OWN_NEXT`.
- **Sharing.** After every pair is derived, moves equal in every field but `label` become one
  (their `after` compared as the merge renames it, so equal tails make their predecessors equal):
  `p3_7_237`, which the donor dispatches as `(7, 0)`, is `p3_7_0`. The one kept is the one
  `[brain.pairs]`, the behaviour graph, an effect or an authored move's `after` names, else the
  first derived; two named moves stay apart.
- **Attacks.** A record's START and LEN against the cursor at the spawn give the frames; a node
  that outlives a clip change is split per clip. A record that hurts plays its own volumes, on a
  record of the port's own (below). One that hurts nobody, or that gets none, plays as the host record
  whose volumes overlap it most on the port's rig (the same kind first, then power); below 0.25
  there is no match. `[brain.attacks] "26" = 40` names the host record for donor record 26; the port
  may define it with `[[attack]]` and `[[hitbox]]`.
- **Launches.** The five functions that make an object of the donor's (`p3hits.LAUNCHERS`) are logged at
  the cursor with its class and kind. Class 5, what flies, gets a block with the bone, an offset and two
  angles; bones count from 0 in both games, so the port's bone is the match's. MHFU's spawner takes
  no offset, so it is dropped (20 units on the snowball). The flight is the host kind's own.
- **Turn.** A `hunter` steer toward the target (the AI target's position, as `TURN` aims at the
  target it refreshes each frame) with the donor's rate (`ent[0xAC4]` 1.0 in the walk; the move
  player scales it by the clip speed) and the cursor window it turned in (`steer.window`), the
  longest of them if the handler turns more than once; where the handler spreads a total over a
  window (`yaw_spread`) a `fixed` one with that total as `angle` and the window, which wins over
  the other. A spread whose total goes by the angle D to the target, read as the clip starts (told
  from the totals at bearings all round), is a `turn = "aim"` steer across the window: D the short
  way and at most `angle`, or for `angle` 360 or -360 D always round to that side. A handler that
  adds to its yaw along a curve (`yaw += F * d(curve)` each AI frame) has the sum as
  `Move.code_turn`: with F = |D| / 90 or / 180 degrees for the angle D to the target (the donor's
  turn that turns exactly D) a `turn = "aim"` steer and the curve at 90 or 180 degrees; with F = 1
  the curve as it is, and the steer stays. A turn that depends on the bearing in any other way is
  left out (`P3_OWN_MOTION`).
- **Arms.** A handler that asks for the bearing of the target (`ANGLE`, and the side rule built on
  it) is walked with the target at bearings D from the facing, every 45 degrees, each change of
  plan found to 1/256 of a turn (the script's arc resolution, a bucket judged at its first bearing
  plus one unit). The runs of buckets that play one plan, compared by their clips, where they start
  and stop and where they hand over to, are its arms; one arm is the handler's plain plan, as
  without this. With more, the pair's move is a picker (`Move.pick`) over a variant per arm,
  `p3_2_26_a0`, ..., each a chain as above; the zinogre's (2,26) has four (clips 9, 38, 37, 8 at
  arcs 0-63, 64-127, 128-191, 192-255, each an aim turn), (1,1) two (11 and 39, a fixed 20 degrees),
  and the wrappers four (arcs 0-85, 86-127, 128-170, 171-255, the curve as it is). A variant hands
  over as any chain does, except that where the pair's list names the move that follows, the list
  does: the variant stops where the donor hands over (clip frame 52 for a turn under 120 degrees,
  62 for more), with `hand` the blend the donor hands over with, by the angle still left. Pairs of
  one handler that differ only in what they hand over to share one set of variants. A pair another
  chain hands over to is one move, or a picker of the two half turns; with more arms it is not
  followed.
- **Blend.** A clip played with n stands at its start for the (2n + 2) / step - 1/2 AI frames, rounded
  down, less one, that its weight 3t^2 - 2t^3 takes to 1; the monster moves by the clip's step up to
  that start (its first step, at frame 0) times that weight (`Length.lead`). A pair handed over to
  turns out the angle left, 1/n in each of these AI frames, if n is at least 4.
- **A near target.** Where a handler ends its clip early by the target's distance, it is walked with
  a target that comes near at one AI frame or another, which tells the clip frames it looks at that
  and the distance (`Move.near`).
- **Turns and walks to the target.** Most handlers call two engine helpers for them, which the walk
  runs as they are (`mhfu_port.p3seek`): a turn on the spot by a record (the clip by the side and
  size of the angle, played again until the target is ahead) becomes a picker over its clips, and a
  walk that ends as far as the target was, or `distance` past it, a move with `near.covers`.
- **Motion by code.** The walk keeps the cells a handler moves the monster by (position, velocity,
  acceleration, the floor: `mhfu_port.p3motion`), which the handler's float loads and stores and its
  helpers (`VEL_APPLY`, `VEL_ACC`, `VEL_WORLD`, `CURVE_DELTA`, `curve_move`, `LIFT`, ...) act on,
  and so does what a handler does itself on the vector unit (`mhfu.em.vectors`): the tests of the
  clip cursor and of the height come out as in the donor (an air roll lasts 22 AI frames, the
  stamp's hop 18, its wind-up 16 or 39). Each step's motion, in the monster's frame at the step's
  first frame, becomes `Move.travel` (cumulative x, z every 2 clip frames, the first (0, 0): what
  the first frames did shows from the second), `Move.lunge` (the handler's window and distances, or
  what its travel makes of the target's distance), and, for a jump, `Clip.lift`: a one-shot copy of
  the clip cut to the frames the step plays, on round the clip's loop where it goes past its end
  (`motion.cut`), named `p3_<clip>_air`, in a free executor entry (`layout.spare`), whose joint 0
  `travel.raised` gives the height over rest at each frame. The engine puts the monster's Y back on
  the floor every frame, so a height lives only in the pose. Windows count from the move's first
  clip frame and are cut to the frames it plays, the total by the share left. The rest height is
  `p3motion.REST`, 298, the value the donor's stamp snaps to; the landing tests of a jump depend on
  it. A step whose travel or code turn is longer than one move holds is two moves on its clip, the
  second from the frame the first stops at.
- **Size.** A species has a size of its own (a float at `+0x08` of its descriptor: the three bears
  1.1, the Brute Tigrex 0.9, the Zinogre 1), and its handlers' lengths are world units for a
  monster of that size. The walk runs at it, and `Walk.arms` divides every length by it: the
  framework scales a move by the monster's size.

| Finding | Level | What |
|---|---|---|
| `P3_OWN_NOCLIPS`, `P3_OWN_CARRIER`, `P3_OWN_SLOTS` | error | no clip for the pair; no carrier for the host; more own moves than the framework holds |
| `P3_OWN_ATTACK` | warning | a donor record that gets none of the port's own: on the closest host record, or left out where none matches; more attacks on a clip than the move player holds: left out |
| `P3_OWN_LAUNCH` | warning | a projectile left out: not in `[brain.projectiles]`, from no known bone, a strike with no known place, or past what a move holds; info: what the donor launches at another distance |
| `P3_OWN_RECORD` | info | the record of the port's own a donor record plays on, and the closest of the host's: its id, set, volumes, power, kind, active frames |
| `P3_OWN_PARTIAL` | warning | the walk gave up, or a clip it could not resolve |
| `P3_OWN_BRANCH`, `P3_OWN_MOTION` | info | a branch taken one way; code movement the walk could not follow, or a window cut or left out |
| `P3_OWN_AIR` | info, error | a jump's lifted copy of its clip and its entry (an error where no entry is free), or its height left out |
| `P3_OWN_NEXT` | info | a hand-over not followed, and why |
| `P3_OWN_LOOK` | info | a clip that looks at the target for a part of it: the port looks for all of it |
| `P3_OWN_SPLIT`, `P3_OWN_GROUP`, `P3_OWN_ACTIVE` | info | a node split per clip; records that land one hit between them in the donor; a window longer than the host record's life |

### Attack records of the port's own

A donor record that hurts becomes one of the port's own (`mhfu_port.brain.records`), so its attack
lands where the donor's does: the closest Tigrex volumes share 0.39 (Zinogre) and 0.49 (Brute
Tigrex) of the donor's. One that hurts nobody becomes one where nothing matches it. The records and
their volume sets go behind the host's own in the port's block (`hit_tables.Brought`, as a Frontier
port's do), so their ids start at the host's record count (107 on em75) and any host takes them. The
port file never has them.

- **Record.** The donor's are the power, the kind (hit 2, weak 1, a node that hurts nobody 29: donor
  kind 0x34, or no power, stun or status), the active frames, the volumes and what it does to a hunter
  (`records.blow`): element, status, stun, weight on a guard and push. What MHFU has nothing like, the
  blights above all, is a finding (`records.lost`). A node that hurts nobody has the bytes of the
  host record it stands for.
- **Power** is the donor's times the median of host power over donor power across this port's
  matched records (0.78, em75 against em058, where none matched); 0 for a node that hurts nobody.
- **Active frames** are the donor's LEN, grown to the longest window a move holds the node
  (a node the donor refreshes lives to the clip's end), at most 255.
- **Set.** Records on one donor set share one set, of at most 64 volumes.
- **Volumes** are the donor's on the port's joints (`binding.joint_of`, the match's rig); a capsule
  across two bones becomes two that meet at its middle in bind pose. One on the donor's bone 0, its
  place on the ground, is moved back by what the port's joint 0 is off that in the record's frames.
  Markers, bones off
  the rig and empty volumes are left out.

The tables reach the game as one block of the port's own (`mhfu_port.hit_tables`), not the moves module:
`mhfu-port build` and `inject` write it as `<name>_hit.lua` beside the moves, and `mhfu_port.lua`
applies it with the port; the studio sends the same module or pushes the same block. Without the
block the host's table has no record at such an id.

### Fatigue

MHP3rd keeps a stamina per monster and its script asks `if_tired`; MHFU has none and its script
cannot count. `[brain] fatigue = true` has the framework's helper (`mhfu.em_fatigue`, armed by
`mhfu_port.lua` from the moves module's `fatigue` table) keep it and show "tired" as the host's
gauge A, which `if_gauge_a_low` tests. The build does two things (`mhfu_port.brain.fatigue`):

- **The splice** turns `if_tired`, and `if_stamina_low` at 0 (stamina 0 only precedes tired), into
  `if_gauge_a_low` with the arms as they are. Any other `if_stamina_low` stays a `[brain.when]`
  answer. The host must leave gauge A alone: `P3_FATIGUE_HOST` (error) where its species code calls
  `GAUGE_A_LATCH` or a routine other than `splice` tests or refills it. em75 does neither.
- **The moves module** gets `fatigue = {...}` from the donor species' row (descriptor `+0xA4`, its
  `+0x3C`): the maximum (1000), the two starting staminas the spawn rolls between (row 0 of the
  start rows: 400 or 600), the frames a tired spell lasts, what `recover` adds afterwards (the
  stamina after a spell), and the HP percent at or below which costs halve; no rage starts while
  tired (`calm`).

A donor pair's cost, which MHP3rd charges when the move ends, is charged when the host enters what
`[brain.pairs]` plays for it: a host pair into `pairs`, an own move into `own` by name (its head
only, one charge per donor pair, whatever its chain). Two donor pairs on one target with different
costs (a free one counts) charge the larger. The hub pair that carries own moves has no entry, so
the moves are not charged twice.

The donor's reactions cost by sub in three classes (15, 50, 200 for the Brute). em75's reaction
pairs, from the cases of its AI step (`EM75_REACTIONS`), are sorted into the same three: a
knockout where a trap's REACTION_CHECK code enters the pair, a fall where it plays three or more
clips, else a flinch, which is also what a pair that cannot be told costs. Other hosts have none:
hits cost nothing there.

| Finding | Level | What |
|---|---|---|
| `P3_FATIGUE_DONOR`, `P3_FATIGUE_PAIRS`, `P3_FATIGUE_HOST` | error | the species has no fatigue row; more pair costs than the helper holds; the host keeps gauge A itself |
| `P3_WHEN_IGNORED`, `P3_FATIGUE_HUB`, `P3_FATIGUE_REACTIONS` | warning | a `[brain.when]` answer the helper gives; a cost on a pair that carries own moves, dropped; no reaction table for the host |
| `P3_FATIGUE_SHARED`, `P3_FATIGUE_UNMAPPED`, `P3_FATIGUE_STARTS` | info | the larger of two costs on one target; donor pairs that cost stamina but have no host move; a spawn roll that is not a coin flip |

`mhfu-port splice` prints the table's size and findings with the splice's.

### Charge

MHP3rd's Zinogre fills a gauge by charge-ups, transforms at 100 and stays charged until hits wear
its durability out; its script asks `switch_query` for "charged" and "the cooldown runs". `[brain]
charge = true` has the framework's helper (`mhfu.em_charge`, armed by `mhfu_port.lua` from the
moves module's `charge` table) keep that state and answer the two queries; the splice keeps those
two `switch_query` args (`P3_FOLDED` for any other). The build reads the donor's overlay
(`mhfu_port.p3charge`) and `mhfu_port.brain.charge` maps it onto the port's moves:

- **Charge-ups**: the pairs whose handler calls the gauge's one writer. Each is run to its end
  from an empty gauge at an HP ratio in each of the helper's bands (`Walk.settle`: the handler's
  counter, the gauge and the float tests of the HP ratio against the species' constants answered
  from the code), and the gauge left is the gain, by HP at or above 95 %, 75 %, 40 % and below. For
  the Zinogre, (1,15) gives 25, 35, 40, 55 and (1,16) 40, 55, 65, 100: the repeats of one handler
  add up, and a charge-up near full tops itself up to 100. The gains are for the normal spawn (the
  variant byte clear). The helper adds a gain when the own move starts, the donor over the
  handler's keyframes.
- **The transform**: the pair whose handler sets the charged state, (1,4); the lowest of the
  pairs sharing that handler.
- **Chips**: a hit takes the row's step off the gauge while the monster is not charged and off the
  durability while it is charged, by rank; the lowest rank's row (5, with a cap of 10 per burst of
  hits, both tables). The helper chips each hit and has no cap; the donor chips in its
  flinch handler.
- **Cooldowns** are the constants the handlers store: 420 frames after a charge-up, 900 after a
  discharge.
- **Discharge**: em75's knockout reaction pairs (the class `brain.fatigue` sorts, where a trap's
  REACTION_CHECK code enters the pair), as MHP3rd's knockout and trap handler zeroes the charge.

A donor pair becomes the own move `[brain.pairs]` plays for it (the last item of a list). A
charge-up pair the map lacks is a warning, the transform's an error; a pair mapped for the table
that the script never enters is not reported unused. Two charge-ups on one move take the larger
gain in each band. The moves module's `charge = { ups = { name = { g95, g75, g40, glow } },
transform = name, chip_gauge, chip_durability, cooldown_up, cooldown_out, discharge = {{m, s}},
grid }`
is written with the module (`mhfu-port build`, `inject`, the studio's deploy).

| Finding | Level | What |
|---|---|---|
| `P3_CHARGE_DONOR`, `P3_CHARGE_PAIRS`, `P3_CHARGE_UPS` | error | the species has no charge state or one the build cannot read; more discharge pairs or charge-up moves than the helper holds |
| `P3_CHARGE_UNMAPPED`, `P3_CHARGE_MOVE` | error for the transform, warning for a charge-up | no own move for the donor pair: no `[brain.pairs]` entry, a host pair, or a name `[moves]` lacks |
| `P3_CHARGE_REACTIONS` | warning | no reaction table for the host: nothing discharges |
| `P3_CHARGE_SHARED` | info | the larger gain of two charge-ups on one move |

### Look

MHP3rd turns the neck of some species toward the target, in the picture and in the hit volumes.
`brain.look` reads it at each build of a port on its donor's own skeleton; a manifest says nothing
about it.

- **The joints**: descriptor `+0x94` points at records of 0x18 bytes (s32 bone, u8 kind, s32 slot,
  s32 reach in YAW units), ended by bone -1; kind 1 turns. The Zinogre has three.
- **When**: a handler sets the byte `+0xA48` in each AI frame it looks in, and the float `+0xA44`,
  the share of a joint's reach it turns by in a frame at most (0.03 unless set).
- **How far**: the target's bearing from the lowest joint, less YAW, held to the sum of the
  reaches and shared out by reach. A frame without the byte turns the neck back at 0.03.

The port looks by clip, as MHFU's handlers know nothing of it, and only in combat: outside it the
donor looks at a point of its walk that the port has not. The moves module's
`look = { joints = {{joint, end, reach}}, clips = {{input, rate}} }` goes to `mhfu.em_look`.

| Finding | Level | What |
|---|---|---|
| `P3_LOOK_CLIP` | warning | a clip looks in one donor pair and not, or at another rate, in the next: the higher rate |
| `P3_LOOK_RIG` | error | a neck the port's rig lacks |
| `P3_LOOK_SIZE` | error | more joints or clips than the framework holds |

### Where it is hit

`brain.hurt` reads a donor's hurt volumes and damage grids at each build and adds them to the
*expanded* manifest as `[[hurtbox]]` and `[[hitzone]]`, where the saved one has no hurtbox. Without
them a port is hit in its host's volumes, which sit on the host's joint numbers.

- **The volumes**: descriptor `+0x1C` points at records of 0x2C bytes (six u16: bone, second bone,
  shape as in an attack's volume, grid row, part, kind; u32 flags; f32 radius; offset and far end),
  ended by bone 0xFFFF. Flag 1 is a volume that goes with the cut tail: the host's marker record
  (bone 0x7D) goes before it.
- **The kind** becomes the host's flags, by the monsters both games have: 9, the lower legs, is
  0x101; 0x12, the sphere about the body no weapon meets, is the host's pair 0x5 and 0x300; others
  are 0. The game's weapon test passes by a volume with a bit of 0x152, so all but 0x12 of those
  are left out (the Zinogre's 0x100, on his back). A volume of the part the host marks as the head gets that mark (0x8000000).
- **The grids**: the hit block's `+0x14` and `+0x18` point at 8 rows of 10 percentages, the host's
  columns 1 to 9 in the host's order and one more. The host has 7 rows: a volume on the eighth
  takes the row most like it. A donor with one grid has it in each of the host's states.
- **Which grid counts**: em75's step takes its second while enraged, as the Brute does. The
  Zinogre's code takes his in the function that charges him (it calls `0x09C973B4`), so his
  `charge` table says `grid = 1` and the framework's charge picks it.
- **The parts** are the one thing a manifest says: `[parts.<name>] source` lists the donor parts
  that feed the host's part `index`, by which the host flinches, breaks and cuts.
- **Capsules** across two bones are halved as an attack's are, the longest first, while the host's
  table (42 records in em75) has room; the others stay whole on their first bone.

| Finding | Level | What |
|---|---|---|
| `P3_HURT_HOST` | warning | no part names its source, or the host's own volumes are unknown: hit where the host is |
| `P3_HURT_PART` | error | a donor part that is no part's source |
| `P3_HURT_RIG` | warning | a volume on a bone the port has not: left out |
| `P3_HURT_ROOM` | warning | more volumes than the host's table holds |
| `P3_HURT_ROW` | info | a grid row the host has not, and the one that stands in |

## Checking

`mhfu-port brain --check` lifts every id and slot and compares each routine with its bytes. It
holds when no opcode is unknown, no byte after a routine is unaccounted for beyond zero padding,
every routine encodes to its own bytes, and the only problem is em003's: its list 1 routine 59
(ids 3 and 51, in each slot) has no end and runs into the next item. `p3ops.length` is checked
against the game's length table for all 0x70 opcodes in a game-data test.

## Open

- Which hit raises each interrupt list, and the format of list 2.
- The dispatch budget (a run stops after 1000 steps) and what it means for a ported script.
