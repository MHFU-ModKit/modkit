# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Argument types shared by several `mhfu` commands."""

from __future__ import annotations

import argparse

from .. import addresses
from ..files import EM_SPECIES

__all__ = ["address", "species"]


def address(text: str) -> int:
    """A number, or a name from the address table."""
    try:
        return int(text, 0)
    except ValueError:
        if text.isupper() and text.isidentifier() and text in addresses.table().addresses:
            return int(getattr(addresses, text))
        raise argparse.ArgumentTypeError(
            f"{text!r} is neither a number nor an address name"
        ) from None


def species(text: str) -> int:
    """`75`, `em75` or `em75.ovl`."""
    try:
        species_id = int(text.removesuffix(".ovl").removeprefix("em"))
    except ValueError:
        species_id = -1
    if species_id not in EM_SPECIES:
        raise argparse.ArgumentTypeError(f"{text}: not one of the em overlays {EM_SPECIES}")
    return species_id
