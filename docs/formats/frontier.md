# Monster Hunter Frontier (PC)

A big monster's files (`dat/emmodel/emNNN.pac`) are close to MHFU's. The PACs are encrypted (ECD)
and compressed (JKR); modkit undoes neither and reads what
[ReFrontier](https://github.com/Houmgaor/ReFrontier) writes when it unpacks one:

| File | Read by | What it is |
|---|---|---|
| `0001_*.bin.unpacked/0001_*.bin` | `mhp_formats.frontier.Fmod` | The model |
| `0001_*.bin.unpacked/0002_*.bin` | `mhp_formats.skeleton.Skeleton` | The skeleton, MHFU's format |
| `0002_*.bin.unpacked/*.png` | Pillow | The textures |
| `0003_*.bin` | `mhp_formats.frontier.Anim` | The clips |

Both formats round-trip byte for byte on 303 monsters, except one pack (`em137`) whose header
has no end entry and is refused.

## FMOD

Nested sections, each `u32 tag, u32 count, u32 size` with the header in `size`. The root (tag 1)
spans the file.

| Tag | In | Holds |
|---|---|---|
| 0x2 | root | The meshes, a section 0x4 each |
| 0x9 | root | The materials: texture count at 52, texture indices from 256 |
| 0xA | root | The textures: `u32` image, width, height |
| 0x5 | mesh | Sections of strips. A strip is `u32` length, bit 31 set when it starts flipped, then `u32` vertices |
| 0x50000 | mesh | `u32` materials the mesh uses |
| 0x60000 | mesh | `u32` per strip: an index into those |
| 0x70000, 0x80000 | mesh | `f32[3]` positions, normals. A few normals are NaN |
| 0xA0000 | mesh | `f32[2]` texture coordinates |
| 0xC0000 | mesh | Per vertex `u32` count, then `u32` slot and `f32` percent each |
| 0x100000 | mesh | `u32` palette: slot to bone. In a mesh without one a slot is the bone |

Entries of 0x9 and 0xA carry section headers whose tags mean something else. Sections 0xB0000,
0xE0000 and 0xF0000 are kept and not read. Positions are model units, as in MHFU.

## Clips

The pack, its streams and its slots are MHFU's ([animation.md](animation.md)), and so are most
clips. The upper half of a channel's tag names the form of its keys:

| Channel tag | Key | Clip tag |
|---|---|---|
| 0x8012 | MHFU's | 0x80000002 |
| 0x8022 | `f32` value, frame, ease in, ease out: rotation in radians, size and location in units | 0x80000001 |
| 0x8011 | `s16, u16`, meaning not established | 0x80000002 |
| 0x8013 | `s16[6]`, meaning not established | 0x80000002 |
| 0x8023 | `f32[5]`, meaning not established | 0x80000001 |

`mhp_formats.frontier.anim.narrow` turns a clip of the first two into MHFU's keys.

## AI script

A monster's brain is bytecode in the client's `mhfo-hd.dll`, in its data sections, with MHFU's
header, lists and opcodes ([ai_script.md](ai_script.md)) but for two (`mhfu_ai_script.FRONTIER`):

- a random has up to 32 branches, not 13; the weights still add up to 32;
- a `switch_class` (0x57) case is a `u16`.

The headers are found through a table, a pointer per map type to a pointer per `emNNN` number. Its
address is known for one build of the client, told by its link time (`mhfu_port.brain.frontier`).
The moves the script enters are x86 code, which nothing here reads.

## Hits

All at addresses known for that one build (`mhfu_port.brain.frontier_hits`). A volume is MHFU's record
([hitbox](../../packages/mhfu/src/mhfu/hitzone.py)), and so is a damage grid.

- **Attack records**, 0x28 bytes, one table a class of monsters: `u16` frames before it hits, `u16`
  frames it lives, `u16` power, `u16` kind, `u8` at 8, `u8` family at 0xA (0x52 or 0x54), four `u8`
  from 0xC (angle, ?, tag, element), `u16` volume set, `u16`, `u16` status flags, `u16`, `u32` status
  amount. The records MHFU has too are equal but for the kind's number.
- **Hurt volumes**: a table of 0x28 bytes a species, its first word the set. Flag 0x800 is on the legs
  and 0x1800 on one sphere about the body, neither known to MHFU; the head has no flag.
- **Damage grids** in `mhfemd.bin`: from 0x7A0 a record of 0xC0 bytes a species, at 0xC a pointer to
  the grid of each quest rank, 70 bytes a state. Espinas has two, the second while he is enraged.
- **Action rows**, how the executor blends into each clip: the word at 0x14 of the species' 0x28 bytes
  leads to 12 bytes an action, MHFU's row (`ACTION_ROW` in `addresses.toml`) and a word more.
  Rathian's list in MHFU ends at 100, Espinas plays up to 149.

## Porting

A port from Frontier is a manifest with `[source] game = "frontier"`
([ports/README.md](../../ports/README.md)), built like any other. `mhfu_port.games.frontier` fits the
model, textures and clips, their keys thinned (`mhfu_port.thinning`), to a host's PAC.
It refuses a model that breaks an engine rule, whose tail tip fits no tail joint, or that draws an
untextured material: 28 of the 303. A mesh drawn as a glow is named by hand (`[build] glow`); section
0xF0000 marks many of them, but whole bodies too. A slot it leaves empty takes the host's clip when
both rigs have the same joint tree and body parts: a host's move that plays an empty slot never ends.

The combat part of a monster's script goes into the host's. `[brain.pairs]` names a host move, or an
own move of the port, for each of its own. How near "near" is stays the host's: the
limits of `switch_range` are species data, not script.
