# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Who a port replaces, chosen when it is installed (`--replace`): the flags of the commands that
install, and the port's mod that keeps the choice (`mhfu.inject.port_mod`)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from mhfu import addresses, inject
from mhfu.structs import species_id, species_label

from .manifest import Port

__all__ = ["Choice", "add_arguments", "choice", "place"]


def _word(text: str) -> int | None:
    """`--replace`'s value: a species, or None for `none`."""
    if text.lower() == "none":
        return None
    try:
        return species_id(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Adds `--replace` and `--no-mod`."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--replace",
        action="append",
        type=_word,
        metavar="NAME",
        help="a monster the port takes the place of in quests, by name or number (repeatable); "
        "`none` clears the choice; without it the earlier one is kept",
    )
    group.add_argument(
        "--no-mod",
        action="store_true",
        help="write no mod: a hand-written one defines the port",
    )


@dataclass(frozen=True)
class Choice:
    """What an install does with the port's mod."""

    port: Port
    mods: Path
    replaces: list[int]
    kept: bool
    """Nothing was asked for, so the earlier choice stands."""
    again: str
    """What to type to choose."""


def choice(args: argparse.Namespace, port: Port, mods: Path, again: str) -> Choice | None:
    """What the install does with the mod in `mods`, None with `--no-mod`; ValueError for a
    hand-written mod in the way. Call it before writing anything."""
    if args.no_mod:
        return None
    found = inject.read_port_mod(mods / inject.port_mod_name(port.name))
    replaces = inject.chosen_replaces(args.replace, [] if found is None else found[1])
    return Choice(port, mods, replaces, args.replace is None, again)


def place(chosen: Choice | None) -> None:
    """Write the mod and say who the port replaces, and which other port shares the number."""
    if chosen is None:
        return
    port = chosen.port
    path = inject.write_port_mod(
        chosen.mods, port.name, port.pac, port.host_species, chosen.replaces
    )
    print(f"wrote {path}")
    names = ", ".join(map(species_label, chosen.replaces))
    if names:
        print(f"{port.name} {'still ' if chosen.kept else ''}replaces {names}")
    else:
        print(f"{port.name} replaces nothing: {chosen.again}")
    if port.host_species != int(addresses.OWN_SPECIES_FAMILY):
        return
    for other in inject.other_port_mods(chosen.mods, port.name):
        print(f"{other} is a port too: there is one number, so only one gets it; remove one")
