# Scenarios

One TOML file per in-game experiment: what goes on the stick, how the run starts, what is set up,
what is sampled and what must hold. A file holds numbers, names and expressions, never game data.
The format is read and checked by `mhfu.scenario`; `example.toml` is a complete one.

| File | Checks |
|---|---|
| [`example.toml`](example.toml) | a Tigrex notices a pinned hunter; the framework ticks at about 2 Hz |

```python
from mhfu import scenario

run = scenario.load("scenarios/example.toml")  # raises ScenarioError listing every problem
run.sampled()  # the expressions a runner evaluates each sample
```

Every name resolves offline: expression names against the structs, species against `SPECIES_IDS`,
keys against `addresses.toml`. A file is in normal form (`scenario.dumps`), so a format change
shows as a diff.
