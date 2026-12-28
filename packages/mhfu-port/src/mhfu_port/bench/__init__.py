# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's moves against the original's, with neither game running.

A snapshot of each game (`ppsspp_debug.snapshot`) is played move by move from the same situations
(`side`, `original`, `port`), each move becomes a `Track` in the donor's terms, and `compare`
says how far apart two tracks are by the limits in bench.toml.
"""

from .rules import Level, Rules, Situation, default_rules
from .verdict import Bench, Verdict

__all__ = ["Bench", "Level", "Rules", "Situation", "Verdict", "default_rules"]
