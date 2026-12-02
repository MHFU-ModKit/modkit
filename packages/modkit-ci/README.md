# modkit-ci

The CLI behind the repo's CI: `uv run modkit-ci --help`. The module list is
`release-please-config.json` (key `x-modkit` per package); everything here reads it through
`modkit_ci.registry`. Never published.

## Mutation testing

`mutate UNIT --out DIR` runs mutmut over the unit's synthetic tests (`MHFU_DATA` and
`MHP3RD_DATA` removed) and writes `DIR/survivors-UNIT.json`. The unit's `[tool.mutmut]` names
the paths; `mutate --list` prints the units that have one. Survivors are not a failure. On
demand only: the `mutate` workflow.

## Example

```console
$ uv run modkit-ci registry --json
$ uv run modkit-ci affected --base origin/main --output json
$ uv run modkit-ci mutate mhp-formats --max-children 4 --out build/mutants
```

## Licence

MIT.
