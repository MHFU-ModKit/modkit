# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Shell commands on the player, the quest, the screen, the monsters and savestates."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import TYPE_CHECKING

from mhfu import addresses
from mhfu.structs import NO_SIGHT, Player, Screen
from ppsspp_debug import Unsupported

from mhfu_live.shell_base import SCENES, CommandError, Monster, Poller, integer, table, vec

if TYPE_CHECKING:
    from mhfu_live.shell import Shell

__all__ = ["register"]

QUEST_FPS = 30
"""QUEST.TIMER counts frames at this rate."""
PAINT = 0xFF
PAINT_PERIOD = 0.5
"""MAP_PAINT has to be rewritten at 2 Hz or faster."""


def register(shell: Shell) -> None:
    shell.command("get player hp", "current, cap and maximum HP", get_player_hp)
    parser = shell.command("set player hp", "write current HP", set_player_hp)
    parser.add_argument("value", type=integer)
    shell.command("get player stamina", "stamina", get_player_stamina)
    parser = shell.command("set player stamina", "write stamina", set_player_stamina)
    parser.add_argument("value", type=integer)
    shell.command("get player pos", "world position", get_player_pos)
    parser = shell.command("set player pos", "teleport the player", set_player_pos)
    parser.add_argument("xyz", type=float, nargs=3, metavar=("x", "y", "z"))
    shell.command("get timer", "quest time left", get_timer)
    parser = shell.command("set timer", "set the quest time left", set_timer)
    parser.add_argument("seconds", type=integer)
    parser = shell.command("paint", "keep every big monster painted on the map", paint)
    parser.add_argument("on", choices=("on", "off"))
    shell.command("sys screen", "screen state and scene", sys_screen)
    shell.command("sys section", "map section", sys_section)
    shell.command("sys status", "one-line summary", sys_status)

    shell.command("ls mon", "every monster in the entity registry", ls_mon)
    shell.command("ls bigmon", "the monsters whose species is a quest target", ls_bigmon)
    parser = shell.command("get mon", "a monster's fields", get_mon)
    parser.add_argument("slot", type=integer)
    parser.add_argument(
        "field", nargs="?", choices=sorted(FIELDS), metavar="field", help=", ".join(FIELDS)
    )
    parser = shell.command("set mon", "write a monster's hp, size or position", set_mon)
    parser.add_argument("slot", type=integer)
    parser.add_argument("field", choices=("hp", "size", "pos"))
    parser.add_argument("values", type=float, nargs="+")
    parser = shell.command(
        "mon aggro", "let a monster notice the hunter, or calm its species", aggro
    )
    parser.add_argument("slot", type=integer)
    parser.add_argument("on", choices=("on", "off"))

    parser = shell.command(
        "state save", "save a savestate to a path, as the emulator sees it", save
    )
    parser.add_argument("path")
    parser = shell.command(
        "state load", "load a savestate from a path, as the emulator sees it", load
    )
    parser.add_argument("path")


# --- player and quest ---


def _player(shell: Shell) -> Player:
    player = shell.game.player
    if not player.loaded:
        raise CommandError("no player entity: the game is loading or on a menu")
    return player


def get_player_hp(shell: Shell, args: argparse.Namespace) -> str:
    player = _player(shell)
    health, cap = player.health, player.hp_cap
    return f"HP {health}/{player.max_hp}" + (f" (cap {cap})" if cap != health else "")


def set_player_hp(shell: Shell, args: argparse.Namespace) -> str:
    _player(shell).health = args.value
    return f"player HP -> {args.value}"


def get_player_stamina(shell: Shell, args: argparse.Namespace) -> str:
    return f"stamina {shell.game.stamina}"


def set_player_stamina(shell: Shell, args: argparse.Namespace) -> str:
    shell.game.stamina = args.value
    shell.mem.write_u16(addresses.PLAYER_STAMINA_HEAP, args.value)
    return f"player stamina -> {args.value}"


def get_player_pos(shell: Shell, args: argparse.Namespace) -> str:
    return f"pos {vec(_player(shell).position)}"


def set_player_pos(shell: Shell, args: argparse.Namespace) -> str:
    x, y, z = args.xyz
    _player(shell).position = (x, y, z)
    return f"player pos -> {vec(args.xyz)}"


def _clock(frames: int) -> str:
    seconds = frames // QUEST_FPS
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def get_timer(shell: Shell, args: argparse.Namespace) -> str:
    frames = shell.game.quest.timer
    return f"quest timer {_clock(frames)} ({frames} frames)"


def set_timer(shell: Shell, args: argparse.Namespace) -> str:
    frames = args.seconds * QUEST_FPS
    shell.game.quest.timer = frames
    shell.game.quest_timer_mirror = frames
    return f"quest timer -> {_clock(frames)}"


def paint(shell: Shell, args: argparse.Namespace) -> str:
    game = shell.game
    shell.stop("paint")
    if args.on == "off":
        game.map_paint = 0
        return "map paint off"

    def tick() -> None:
        game.map_paint = PAINT

    shell.start("paint", Poller(tick, PAINT_PERIOD))
    return f"map paint on, rewritten every {PAINT_PERIOD:g} s"


def _screen(shell: Shell) -> str:
    state = shell.game.screen_state
    try:
        return f"{state} ({Screen(state).name})"
    except ValueError:
        return str(state)


def sys_screen(shell: Shell, args: argparse.Namespace) -> str:
    scene = shell.game.scene
    return f"screen {_screen(shell)}, scene {SCENES.get(scene, f'0x{scene:08X}')}"


def sys_section(shell: Shell, args: argparse.Namespace) -> str:
    return f"area {shell.game.area_index}, sub-area {shell.game.map_subsection}"


def sys_status(shell: Shell, args: argparse.Namespace) -> str:
    game = shell.game
    player = game.player
    health_text = f"{player.health}/{player.max_hp}" if player.loaded else "n/a"
    return (
        f"screen={_screen(shell)} area={game.area_index} timer={_clock(game.quest.timer)} "
        f"monsters={len(game.monsters())} player_hp={health_text}"
    )


# --- monsters ---


def _rows(monsters: dict[int, Monster]) -> str:
    if not monsters:
        return "(no monsters loaded)"
    rows = [
        [
            slot,
            f"0x{monster.base:08X}",
            f"0x{monster.species:02X}",
            monster.name,
            monster.health,
            f"{monster.size_scale:.2f}",
        ]
        + [vec(monster.position)]
        for slot, monster in monsters.items()
    ]
    return table(["slot", "entity", "species", "name", "hp", "size", "pos"], rows)


def ls_mon(shell: Shell, args: argparse.Namespace) -> str:
    return _rows(shell.monsters())


def ls_bigmon(shell: Shell, args: argparse.Namespace) -> str:
    targets = shell.game.quest.target_species
    return _rows(
        {slot: monster for slot, monster in shell.monsters().items() if monster.species in targets}
    )


FIELDS: dict[str, Callable[[Monster], object]] = {
    "hp": lambda monster: f"{monster.health}/{monster.max_hp}",
    "size": lambda monster: f"{monster.size_scale:.3f}",
    "pos": lambda monster: vec(monster.position),
    "species": lambda monster: f"0x{monster.species:02X} {monster.name}",
    "id": lambda monster: f"0x{monster.id:02X}",
    "state": lambda monster: f"(main {monster.main_state}, sub {monster.sub_state})",
    "speed": lambda monster: "/".join(map(str, monster.anim_speed)),
}


def get_mon(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    names = [args.field] if args.field else list(FIELDS)
    return "\n".join(f"{name} = {FIELDS[name](monster)}" for name in names)


def set_mon(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    want = 3 if args.field == "pos" else 1
    if len(args.values) != want:
        raise CommandError(f"{args.field} takes {want} value(s)")
    if args.field == "hp":
        monster.health = int(args.values[0])
        return f"mon {args.slot} hp -> {monster.health}"
    if args.field == "size":
        value = args.values[0]
        monster.resize(value)
        return f"mon {args.slot} size -> {value:.3f}"
    x, y, z = args.values
    monster.position = (x, y, z)
    return f"mon {args.slot} pos -> {vec(args.values)}, one-shot"


def aggro(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    species = shell.game.species(monster.species)
    sight = shell.sight_radii
    if args.on == "off":
        # ENGAGE alone is rewritten every frame; no sight only delays the next notice
        sight.setdefault(monster.species, species.sight_radii)
        species.sight_radii = NO_SIGHT
        monster.engage = 0.0
        return f"mon {args.slot} calm: no sight for every {monster.name}"
    if monster.species in sight:
        species.sight_radii = sight.pop(monster.species)
    monster.engage = 1.0
    return f"mon {args.slot} engaged, {monster.name} sight radius {species.sight_radius:g}"


# --- savestates ---


def save(shell: Shell, args: argparse.Namespace) -> str:
    try:
        shell.session.client.save_state(args.path)
    except Unsupported as error:
        raise CommandError(
            "this PPSSPP has no savestate commands; the modkit's build does"
        ) from error
    return f"saved {args.path}"


def load(shell: Shell, args: argparse.Namespace) -> str:
    try:
        shell.session.client.load_state(args.path)
    except Unsupported as error:
        raise CommandError(
            "this PPSSPP has no savestate commands; the modkit's build does"
        ) from error
    return f"loaded {args.path}; a framework plugin that was running is stopped until a cold boot"
