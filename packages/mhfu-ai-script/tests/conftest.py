# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import mhfu_ai_script as script
import pytest
from mhfu.files import EM_SPECIES
from mhfu.fixtures import game as game
from mhfu_ai_script import combat, lift


@pytest.fixture(scope="session")
def rows(game):
    """Every overlay's species rows, lifted: {em: (Scripts, {row: Program})}."""
    out = {}
    for species in EM_SPECIES:
        scripts = script.Scripts(game, species)
        out[species] = (scripts, lift.lift_all(scripts))
    return out


@pytest.fixture(scope="session")
def combat_models(rows):
    """Every species row's model, read once for rows of the same bytes."""
    read, found = {}, {}
    for species in EM_SPECIES:
        for row, program in rows[species][1].items():
            data = script.asm.assemble(program).data
            if data not in read:
                read[data] = combat.read(program)
            found[species, row] = program, read[data]
    return found
