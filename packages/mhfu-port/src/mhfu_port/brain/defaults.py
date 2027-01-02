# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a `[brain]` leaves unsaid, read from the donor's script at each build.

    port_manifest = filled(manifest, moveset, data)    # `brain.own.expand` begins with it

The host's routine for combat, the donor's, how the donor stands, answers its script and leaves an
area, and `OWN` for each pair the translation enters and the map does not name (`NO_MOVE` plays the
host's hub).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from functools import lru_cache

from mhfu.files import Extracted
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.build import lift_row

from .. import hosts
from ..data import Data
from ..manifest import OWN, Leaving, Manifest, Pair, Plays, Posture
from ..p3moveset import Moveset
from ..p3species import low_hp
from . import p3, p3ops, splice

__all__ = ["combat_routine", "filled"]

NO_MOVE: Mapping[Pair, Plays] = {(0, 0xFF): (0, 1)}
"""The donor's pair without a handler, for no move at all -> the host's hub that picks again."""
QUERIES = 8
"""The args a script gives `switch_query`: 0..7."""


def filled(port_manifest: Manifest, moveset: Moveset, data: Data) -> Manifest:
    """A copy of `port_manifest` whose `[brain]` says everything the build goes by; `moveset` is the
    donor's."""
    out = copy.deepcopy(port_manifest)
    brain, species = out.brain, out.port.host_species
    assert brain is not None
    stances = ((arg, moveset.stance(arg)) for arg in range(QUERIES))
    brain.posture = next(
        (Posture(arg, list(stance.values)) for arg, stance in stances if stance is not None), None
    )
    for arg in range(QUERIES):
        if (answer := moveset.usual(arg)) is not None:
            brain.queries.setdefault(str(arg), answer)
    donor = p3.lift(data.p3rd, brain.donor, brain.slot)
    known = hosts.HOSTS.get(species)
    brain.splice = brain.splice or (known and known.combat) or ""
    brain.entry = brain.entry or combat_routine(donor) or ""
    walk = donor.entry(p3ops.WALK, 0)
    gone = sorted(splice.entered(donor, walk)) if known and known.flight and walk else []
    brain.leaving = None
    if walk and gone:
        brain.leaving = Leaving(walk, low_hp(data.p3rd, brain.donor, brain.slot), gone)
    for main, sub in sorted(splice.played(donor, brain, _survey(data.mhfu, species))):
        brain.pairs.setdefault(f"{main},{sub}", NO_MOVE.get((main, sub), OWN))
    return out


@lru_cache(maxsize=4)
def _survey(mhfu: Extracted, species: int) -> dict[int, script_vars.Var]:
    return script_vars.survey(lift_row(mhfu, species, species), mhfu.species_overlay(species))


def combat_routine(donor: p3.Brain) -> str | None:
    """The base routine the script calls in combat with a target, None where it has none such:
    donors that share a script are told apart in it."""
    base = donor.routines.get("base_0")
    return _combat(donor, base.body) if base else None


def _combat(donor: p3.Brain, nodes: list[p3.Node], fights: bool = False) -> str | None:
    for node in nodes:
        if fights and (name := p3.called(donor, node)):
            return name
        if not isinstance(node, p3.Block):
            continue
        kind = node.opcode.name
        asked = {"switch_species": donor.id, "switch_combat_mode": 1}.get(kind)
        if asked is not None:
            arm = p3.taken(node, asked)
            bodies = [arm.body] if arm else []
        elif kind == "if_target_set":
            bodies = [p3.branches(node)[0]]
        else:
            bodies = [node.head, *(arm.body for arm in node.arms)]
        for body in bodies:
            if name := _combat(donor, body, fights or kind == "switch_combat_mode"):
                return name
    return None
