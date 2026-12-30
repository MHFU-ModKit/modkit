# mhfu

What the modkit knows about Monster Hunter Freedom Unite (PSP, EU release ULES01213): the game's
addresses and structs and the analysis of its code. Everything
reads through one memory interface, so the same code runs on the running game, a RAM dump or the
game's own files.

## Install

In a clone of modkit, `uv sync`, then `uv run mhfu --help`. For a wheel, see the root README's
[Wheels](../../README.md#wheels). The analysis commands need an extracted game (`mhp-formats
extract`), from `--data` or `MHFU_DATA`.

## Example

```python
from mhfu import addresses
from mhfu.files import Extracted
from mhfu.memory import Image, Live
from mhfu.structs import Entity

game = Extracted.find("workspace/extracted")  # the output of `mhp-formats extract`
em75 = game.em(75)  # the Tigrex overlay, mapped where the game loads it
em75.u32(em75.text.start)

addresses.SCREEN_STATE  # <SCREEN_STATE 0x08A8CA48 u8>, usable as an int
Entity(Image(dump, base), address).hp  # from a RAM dump
Entity(Live(client), address).hp = 1  # in the running game, via ppsspp_debug.Client
```

```bash
uv run mhfu addresses c -o addresses.gen.h   # the framework's C header, from addresses.toml
uv run mhfu dis ADDR 20                      # twenty instructions of BOOT.BIN
```

Driving the running game is [`mhfu-live`](../mhfu-live/README.md), the AI scripts are
[`mhfu-ai-script`](../mhfu-ai-script/README.md); both add their commands to `mhfu`.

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
| `mhfu effects`, `attacks` | The effects and attacks each move spawns |
| `mhfu abi inventory\|vtables\|interface\|factory\|classes\|callers` | The engine-to-overlay interface: overlays, entity vtables and their slots, em id to overlay, calls through a slot |
| `mhfu hitzones`, `hitboxes SPECIES` | Where a monster can be hit, and where it hits |
| `mhfu census --log framework.log` | How long each move lasted in a real game, from the framework's log |
| `mhfu intel --all` | All of the above per species, with each executor entry's animation events (the attacks slot 30 spawns at a clip frame), as `species/emNN.json` |
| `mhfu stage ids\|maps\|exits\|surfaces` | Stage files, the map table, area exits, surface tables |
| `mhfu stage spots\|spawns` | In the running game: the quest's gathering spots and small-monster spawns |
| `mhfu inject FILE_ID FILE` | Places a finished file for the framework to serve and prints the Lua call |
| `mhfu names build\|show\|coverage` | Names for EU code, matched from the MHP2G decomp's JP symbols (needs the JP disc, for research) |

## Scenarios

`mhfu.scenario` reads the TOML files in [`scenarios/`](../../scenarios/README.md): what an
in-game experiment builds, starts, samples and expects, and the JSON a run leaves. It checks every
name offline and judges samples and counts; the live runner is in `mhfu-live`.

```python
from mhfu import scenario

run = scenario.load("scenarios/example.toml")
checks = scenario.evaluate(run, samples, counts, final)  # pass, fail or inconclusive each
scenario.run_verdict(checks, trips)  # pass, fail, invalid or error
```

## Status

Addresses and analysis cover MHFU EU only.

## Licence

MIT.
