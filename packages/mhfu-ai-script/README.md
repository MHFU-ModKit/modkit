# mhfu-ai-script

MHFU's big-monster AI scripts offline: disassemble a species' script, lift it to text and a
routine graph, edit it, check it and assemble it again, with no emulator. It adds the
`mhfu script` command to the `mhfu` CLI.

## Install

In a clone of modkit, `uv sync`, then `uv run mhfu script --help`. For a wheel, see the root
README's [Wheels](../../README.md#wheels). The commands need an extracted game (`mhp-formats
extract`), from `--data` or `MHFU_DATA`.

## Example

```python
from mhfu_ai_script import Budget, Scripts, asm, lift, parse, source

scripts = Scripts(game, 75)  # game: the extracted game; 75 is the Tigrex's em id
program = lift.lift(scripts, 75)  # one species row as a Program
image = asm.assemble(program)  # its bytes, identical to the game's
text = "\n".join(line.text for line in source.render(program))  # the source, to edit
program = parse.parse(text, like=program)  # an edited text as a program again
print(Budget(program).worst)  # the most instructions a run dispatches, of 999
```

## Commands

| Command | What it prints |
|---|---|
| `mhfu script EM`, `--all`, `--source` | A big monster's AI script, disassembled: routines, structure, stats; `--source` writes a species row as source text (a game listing: keep it out of repositories) |
| `mhfu script EM --table [all]` | The fight as combat sheets: per situation a table of what the monster plays by distance, with the chance (`--variant N`: another map type, `--doc FILE`: a brain file's build, what it changes marked, `--json`: the model) |
| `mhfu script EM --vars` | The script variables 1 to 9, a line each: free to keep a value in, or kept by the engine, the species' own code or the script (`--doc FILE`: a brain file's build) |
| `mhfu script EM --check FILE`, `--build FILE -o OUT` | An edited source text vetted, one line per finding; `--build` writes the image (`--base ADDR`, `--map MAP` for where things landed) unless a finding is an error |

The AI script's format, how it is edited and how it travels into the game are in
[`docs/formats/ai_script.md`](../../docs/formats/ai_script.md).

## Licence

MIT.
