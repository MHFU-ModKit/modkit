# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Who a port replaces, chosen when it is installed (`--replace`): the flags of the commands that
install, and the port's mod that keeps the choice (`mhfu.inject.port_mod`)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from mhfu import addresses, checkout, inject
from mhfu.files import GAME_TASK, Extracted
from mhfu.structs import species_id, species_label

from .manifest import Port

__all__ = ["Choice", "add_arguments", "choice", "place"]


def _word(text: str) -> int | None:
    """`--replace`'s value: a species, or None for `none`."""
    if text.lower() == "none":
        return None
    try:
        number = species_id(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    if number == int(addresses.OWN_SPECIES):
        raise argparse.ArgumentTypeError(
            f"{text}: that is the number a port gets; name the monster whose place it takes"
        )
    return number


def _never_big(game: Extracted, species: int) -> bool:
    """Whether no quest has `species` as a big monster."""
    if species >= (addresses.SPECIES_TABLE.count or 0):
        return True
    row = addresses.SPECIES_TABLE + species * addresses.SPECIES.stride
    flags = game.overlay(GAME_TASK).u32(row + addresses.SPECIES.FLAGS)
    return not flags & addresses.SPECIES_FLAG_BIG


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
    small: list[int]
    """The chosen ones that are never a quest's big monster."""


def choice(
    args: argparse.Namespace, port: Port, mods: Path, again: str, game: Extracted
) -> Choice | None:
    """What the install does with the mod in `mods`, None with `--no-mod`; ValueError for a
    hand-written mod, or another mod that defines the port. Call it before writing anything."""
    if args.no_mod:
        return None
    own = mods / inject.port_mod_name(port.name)
    try:
        found = inject.read_port_mod(own)
    except ValueError as error:
        raise ValueError(f"{error}, or pass --no-mod") from None
    for path, _, names in inject.defining_mods(mods):
        if port.name in names and path != own:
            raise ValueError(
                f"{path} defines {port.name} too, and the mod loaded last wins: pass --no-mod "
                "to keep it, or move it away"
            )
    replaces = inject.chosen_replaces(args.replace, [] if found is None else found[1])
    small = [species for species in replaces if _never_big(game, species)]
    return Choice(port, mods, replaces, args.replace is None, again, small)


def _bring_library(lib: Path) -> None:
    """The framework's `mhfu_port.lua` into `lib`, which the port's mod needs."""
    try:
        source = checkout.port_runtime()
    except FileNotFoundError:
        print(f"{lib / 'mhfu_port.lua'} may be missing or older: copy the framework's there")
        return
    if (done := inject.sync_library(lib, source)) is not None:
        print(f"wrote {done}")


def place(chosen: Choice | None, lib: Path) -> None:
    """Bring the library into `lib`, write the mod and say who the port replaces, and which other
    port is on its host."""
    _bring_library(lib)
    if chosen is None:
        return
    port = chosen.port
    path = inject.write_port_mod(
        chosen.mods, port.name, port.pac, port.host_species, chosen.replaces
    )
    print(f"wrote {path}")
    host = species_label(port.host_species)
    stands_in = port.host_species != int(addresses.OWN_SPECIES_FAMILY)
    if stands_in:
        print(f"every {host} becomes {port.name}")
    names = ", ".join(map(species_label, chosen.replaces))
    if names:
        print(f"{port.name} {'still ' if chosen.kept else ''}replaces {names}")
    elif not stands_in:
        print(f"{port.name} replaces nothing: {chosen.again}")
    for species in chosen.small:
        never = f"{species_label(species)} is never a quest's big monster"
        print(f"{never}: {port.name} will not come up in its place")
    for other in inject.other_port_mods(chosen.mods, port.name, port.host_species):
        print(f"{other} is a port on the {host} too: only one of them works, remove one")
