# modkit-testing

The pytest plugin every modkit package's tests share. It is installed with the workspace and
registers itself with pytest, so a test only names a fixture. It is never published.

## Install

In a clone of modkit, `uv sync`; nothing else to do.

## Example

```python
def test_tigrex(mhfu_data):  # skips unless MHFU_DATA is set
    data = (mhfu_data / "file_06185.bin").read_bytes()
```

| Fixture | Gives |
|---|---|
| `mhfu_data` | `MHFU_DATA` as a `Path`: MHFU's (ULES01213) extracted DATA.BIN files |
| `mhp3rd_data` | `MHP3RD_DATA` as a `Path`: MHP3rd's extracted DATA.BIN files |
| `mhfz_data` | `MHFZ_DATA` as a `Path`: the unpacked Frontier PC client |
| `mhfz_unpacked` | `MHFZ_UNPACKED` as a `Path`: ReFrontier's `emNNN.pac.decd.unpacked/` and `mhfemd.bin.decd.bin` |

Every test runs with a `MODKIT_CACHE` of the session's own, so none writes into a lane a game is
running in.

`MHFU_DATA` and `MHP3RD_DATA` name the `data_files` directory `mhp-formats extract` writes. The
fixtures are session-scoped; an unset variable skips the test, one that names no directory fails it.

It registers three hypothesis profiles and loads the one `HYPOTHESIS_PROFILE` names, `dev` by
default: `ci` (50 examples, no example database), `dev` (100) and `deep` (2000, no deadline and
no per-test time limit).

`modkit_testing.mutations.byte_mutations(data)` is a hypothesis strategy that edits a valid
file's bytes (a bit flip, a cut, an extension, a word overwritten), for a reader's
malformed-input property.

`modkit_testing.mips` encodes MIPS instructions for test code (`lui`, `lw`, `jal`, `beq`, ...,
with `hi`/`lo` for address halves), so a test can build the code it analyses.

## Status

The game-data fixtures, the hypothesis profiles, the byte mutations and the MIPS encoders; the packages' own
fixtures live in their `conftest.py`.

## Licence

MIT.
