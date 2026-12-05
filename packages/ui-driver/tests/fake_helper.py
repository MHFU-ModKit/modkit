# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A fake `game.serve` helper: prints a port (or not, with `--silent`), ends when stdin closes."""

import sys

if "--silent" not in sys.argv:
    print(4242, flush=True)
sys.stdin.read()
