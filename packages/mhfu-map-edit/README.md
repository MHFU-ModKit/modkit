# mhfu-map-edit

Edit MHFU stages without a window: a stage's mesh, collision and textures as op lists
in a map document, checked, written and pushed into the running game.

## Install

In a clone of modkit, `uv sync`. For a wheel, see the root README's
[Wheels](../../README.md#wheels).

## Example

```python
from pathlib import Path

from mhfu_map_edit.document import MapDocument
from mhfu_map_edit.live import describe, prepare

doc = MapDocument.load(Path("map.toml"))
doc.game = extracted  # the game files, from mhfu.files
for finding in doc.findings():  # the op checks, per stage
    print(finding)
doc.export(Path("out"))  # the bytes each half needs, as files

stage = doc.stage(98)
push = prepare(doc.file(98), stage.ops, doc.directory)
print("\n".join(describe(push)))  # what would be written into the running game
```

`live.run` writes a `Push` into the running game through `ppsspp-debug`; the studio's map
workspace is the window over the same library.

## Licence

GPL-3.0-or-later: built on mhp-formats, which contains code derived from
[mhff](https://github.com/svanheulen/mhff).
