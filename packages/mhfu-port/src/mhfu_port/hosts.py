# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the porter knows of a species that can host a port: one row each, a new host a new row."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from mhfu import addresses
from mhfu.addresses import Address

from .behaviour import ManifestError

__all__ = ["HOSTS", "Flight", "HostRow", "missing", "row"]


@dataclass(frozen=True)
class Flight:
    """How a host's script goes by air, for a port that walks."""

    main: int
    """The main of its pairs in the air and into it."""
    leaves: tuple[int, int]
    """The one of them that goes to another area."""
    roams: tuple[int, int]
    """The `call_deep` that picks an area and goes there, for a leave to one it does not name."""
    afoot: Mapping[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    """What does on the ground as some of them do; the others are left out."""


@dataclass(frozen=True)
class HostRow:
    """What one host species is to the porter."""

    hub: tuple[int, int]
    """The pair an own move rides when it names no carrier: the species' alert hub, which takes one
    clip and hands back to the brain once it ends."""
    entries: int
    """Executor entries: the rows of its overlay's descriptor table, found live."""
    plays: Mapping[int, int] = field(default_factory=dict)
    """Action id -> the entry it plays, where the descriptor row does not name its own number."""
    combat: str | None = None
    """Its script's routine for combat, which the donor's takes the place of."""
    reactions: Address | None = None
    """Its AI step's jump table over REACTION_CHECK codes."""
    code_sets: frozenset[int] = frozenset()
    """The volume sets its attack nodes' code names itself, so no record does."""
    walk: int | None = None
    """The entry its pair (1, 0) walks with, which ends only when that clip has gone the way asked:
    never, with one that stands still."""
    limp: int | None = None
    """The entry it walks with instead once its HP are low, which ends as `walk` does."""
    flight: Flight | None = None
    """None: it goes from area to area on foot itself, or that is not known."""


HOSTS: Mapping[int, HostRow] = {
    1: HostRow(hub=(0, 17), entries=101, plays={5: 6, 6: 5}, walk=3, limp=10),
    75: HostRow(
        hub=(0, 2),
        entries=123,
        combat="base_3",
        reactions=addresses.EM75_REACTIONS,
        code_sets=frozenset({12, 13}),  # the second phase of attacks 0x15 and 0x16
        walk=3,
        limp=10,
        flight=Flight(
            main=2, leaves=(2, 8), roams=(0, 2), afoot={(2, 16): (1, 2), (2, 24): (1, 0)}
        ),
    ),
}


def missing(species: int) -> str:
    """What to say of a species without a row, wherever that stops something."""
    return (
        f"species {species} has no row in mhfu_port.hosts (its hub pair and executor entries, "
        "its combat routine and reaction table where known)"
    )


def row(species: int) -> HostRow:
    """The row of `species`; ManifestError says what it lacks."""
    found = HOSTS.get(species)
    if found is None:
        raise ManifestError(missing(species))
    return found
