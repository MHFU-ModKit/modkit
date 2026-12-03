# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live scenario runner: `run.run_file` carries a scenario file out in a lane.

    from mhfu_live.scenario import run
    result = run.run_file("scenarios/example.toml", lane=2, out=Path("runs/example"))

`cache` files the start's states, `sources` counts the events a file names, `run` is the flow.
The file format and its verdicts are `mhfu.scenario`.
"""
