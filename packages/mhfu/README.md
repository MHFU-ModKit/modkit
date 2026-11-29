# mhfu

What the modkit knows about Monster Hunter Freedom Unite (PSP, EU release ULES01213): the game's
addresses and structs, the analysis of its code, and automation of the running game. Everything
reads through one memory interface, so the same code runs on the running game, a RAM dump or the
game's own files.

## Install

In a clone of modkit, `uv sync`, then `uv run mhfu --help`. For a wheel, see the root README's
[Wheels](../../README.md#wheels). The analysis commands need an extracted game (`mhp-formats
extract`), from `--data` or `MHFU_DATA`.

## Example

```bash
uv run mhfu go-on-quest --rank 1 --quest Giadrome   # cold boot to standing in the quest
uv run mhfu shell                                   # a debug shell on the running game
```

## Addresses

`src/mhfu/addresses.toml` is the one list of game addresses and struct layouts. Python reads it
directly; the framework's C header and Lua table are generated from it, so a new address is added
in this file only.

```python
from mhfu import addresses

addresses.SCREEN_STATE  # <SCREEN_STATE 0x08A8CA48 u8>, usable as an int
addresses.SCREEN_STATE.doc  # what it is
addresses.ENTITY.HP  # <HP +0x2E4 u16>, the field's offset
```

```bash
mhfu addresses c -o addresses.gen.h      # MHFU_SCREEN_STATE, MHFU_ENTITY_HP, ...
mhfu addresses lua -o addresses.gen.lua  # mhfu.addr.SCREEN_STATE, mhfu.addr.ENTITY.HP, ...
```

A struct's `size` may be `"auto"` and a field's `offset` `"next"`: C's layout (each field aligned to
its type, the size rounded to the largest alignment) is then worked out, and an array's `[n]` may
name a `[const]`, so a capacity (`OWN_MOVES`, a pool) is one number and the offsets after it
follow. The C structs that mirror such a layout `static_assert` against it.

Product code in this repository never writes an address as a number: a pre-commit check rejects
one. For a value that only looks like an address, such as a MIPS jump opcode, end the line with
a `noaddr` comment.

## Memory and typed views

```python
from mhfu.files import Extracted
from mhfu.memory import Image, Live
from mhfu.structs import Entity

game = Extracted.find("workspace/extracted")  # the output of `mhp-formats extract`
em75 = game.em(75)  # the Tigrex overlay, mapped where the game loads it
em75.u32(em75.text.start)

Entity(Image(dump, base), address).hp  # from a RAM dump
Entity(Live(client), address).hp = 1  # in the running game, via ppsspp_debug.Client
```

A view's fields take their offset and type from `addresses.toml`; one that disagrees fails at
import.

## Overlay and EBOOT analysis

The game's code is plain MIPS in `BOOT.BIN` and in its overlays (`game_task`, `game_sub`, one
`emNN` per big monster, one per stage). `mhfu.mips` decodes it with
[rabbitizer](https://github.com/Decompollaborate/rabbitizer) and finds functions, calls, switches
and constants; the commands below are built on it.

| Command | What it prints |
|---|---|
| `mhfu dis ADDR [COUNT]`, `xref ADDR`, `switch ADDR` | Disassembly, references, jump tables, in BOOT.BIN or `--overlay` |
| `mhfu reloc OVERLAY DELTA -o OUT` | An overlay moved to another address |
| `mhfu moveset`, `phases`, `chain SPECIES` | A big monster's moves, what ends each, what follows it |
| `mhfu script EM`, `--all`, `--source` | A big monster's AI script, disassembled: routines, structure, stats; `--source` writes a species row as source text (a game listing: keep it out of repositories) |
| `mhfu script EM --vars` | The script variables 1 to 9, a line each: free to keep a value in, or kept by the engine, the species' own code or the script (`--doc FILE`: a brain file's build) |
| `mhfu script EM --check FILE`, `--build FILE -o OUT` | An edited source text vetted, one line per finding; `--build` writes the image (`--base ADDR`, `--map MAP` for where things landed) unless a finding is an error |
| `mhfu effects`, `attacks` | The effects and attacks each move spawns |
| `mhfu abi inventory\|vtables\|interface\|factory\|classes\|callers` | The engine-to-overlay interface: overlays, entity vtables and their slots, em id to overlay, calls through a slot |
| `mhfu hitzones`, `hitboxes SPECIES` | Where a monster can be hit, and where it hits |
| `mhfu census --log framework.log` | How long each move lasted in a real game, from the framework's log |
| `mhfu intel --all` | All of the above per species, with each executor entry's animation events (the attacks slot 30 spawns at a clip frame), as `species/emNN.json` |
| `mhfu stage ids\|maps\|exits\|surfaces` | Stage files, the map table, area exits, surface tables |
| `mhfu stage spots\|spawns` | In the running game: the quest's gathering spots and small-monster spawns |
| `mhfu inject FILE_ID FILE` | Places a finished file for the framework's live injection |
| `mhfu names build\|show\|coverage` | Names for EU code, matched from the MHP2G decomp's JP symbols (needs the JP disc, for research) |

The AI script's format, how it is edited and how it travels into the game are in
[`docs/formats/ai_script.md`](../../docs/formats/ai_script.md).

## Status

Addresses and analysis cover MHFU EU only. The automation boots the first save slot and is
tested in German and English; French, Spanish and Italian are untested.

## Licence

MIT.
