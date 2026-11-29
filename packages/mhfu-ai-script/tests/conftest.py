# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import mhfu_ai_script as script
import pytest
from mhfu.files import EM_SPECIES
from mhfu.fixtures import game as game
from mhfu_ai_script import lift


@pytest.fixture(scope="module")
def rows(game):
    """Every overlay's species rows, lifted: {em: (Scripts, {row: Program})}."""
    out = {}
    for species in EM_SPECIES:
        scripts = script.Scripts(game, species)
        out[species] = (scripts, lift.lift_all(scripts))
    return out
