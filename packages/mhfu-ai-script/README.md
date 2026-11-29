# mhfu-ai-script

MHFU's big-monster AI scripts offline: disassemble a species' script, lift it to text
and a routine graph, edit it, check it and assemble it again, with no emulator.

## Commands

| Command | What it prints |
|---|---|
| `mhfu script EM`, `--all`, `--source` | A big monster's AI script, disassembled: routines, structure, stats; `--source` writes a species row as source text (a game listing: keep it out of repositories) |
| `mhfu script EM --vars` | The script variables 1 to 9, a line each: free to keep a value in, or kept by the engine, the species' own code or the script (`--doc FILE`: a brain file's build) |
| `mhfu script EM --check FILE`, `--build FILE -o OUT` | An edited source text vetted, one line per finding; `--build` writes the image (`--base ADDR`, `--map MAP` for where things landed) unless a finding is an error |

The AI script's format, how it is edited and how it travels into the game are in
[`docs/formats/ai_script.md`](../../docs/formats/ai_script.md).

## Licence

MIT.
