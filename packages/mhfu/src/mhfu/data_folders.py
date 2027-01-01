# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The environment variables that name the folders of game files. The one list: what is built from
the folders depends on all of them, whoever builds it."""

from __future__ import annotations

from typing import Final

__all__ = ["VARIABLES"]

VARIABLES: Final = {
    "mhfu": "MHFU_DATA",
    "mhp3rd": "MHP3RD_DATA",
    "mhfz": "MHFZ_DATA",
    "mhfz_unpacked": "MHFZ_UNPACKED",
}
"""By folder: the two extracted games, Frontier's PC client and what ReFrontier unpacked of it."""
