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

## Porting

`mhfu-port frontier` puts the model, textures and clips into a host's PAC (`mhfu_port.frontier`).
It refuses a model that breaks an engine rule, whose tail tip fits no tail joint, or that draws an
untextured material: 28 of the 303. A mesh drawn as a glow is named by hand (`--glow`); section
0xF0000 marks many of them, but whole bodies too. A slot it leaves empty takes the host's clip when
both rigs have the same joint tree and body parts: a host's move that plays an empty slot never ends.
