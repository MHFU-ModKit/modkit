# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Sub-panels and formatting shared by more than one layout."""

from __future__ import annotations

import pygame
from mhfu.addresses import Field

from . import widgets
from .state import Cell, CellValue, Context, GameSnapshot, MonsterHUD, PlayerHUD
from .theme import Palette, font, hp_color

QUEST_TIMER_FPS = 30
"""QUEST.TIMER counts frames of the 30 Hz game logic, not the 60 Hz display."""

RectLike = pygame.Rect | tuple[int, int, int, int]


def cell_label(field: Field) -> str:
    """A field as `NAME +0xOFF`, from addresses.toml."""
    return f"{field.name} +0x{int(field):X}"


def fmt_value(field: Field, value: CellValue) -> str:
    """`value` formatted by the field's declared type."""
    kind = field.type.split("[", 1)[0]
    if isinstance(value, tuple):
        if kind in ("f32", "vec3"):
            return ", ".join(f"{float(element):.1f}" for element in value)
        return "/".join(str(element) for element in value)
    if kind in ("ptr", "vtable", "u32", "fn", "code"):
        return f"0x{int(value):08X}"
    if kind == "f32":
        return f"{float(value):.2f}"
    return str(value)


def fmt_cell(cell: Cell) -> str:
    return fmt_value(cell.field, cell.value)


def action_text(monster: MonsterHUD) -> str:
    """The decoded action per slot where the species decodes, else the raw inputs."""
    if monster.actions is None:
        return "input " + "/".join(str(element) for element in monster.anim_input)
    if len(set(monster.actions)) == 1:
        return f"action {monster.actions[0]}"
    return "actions " + "/".join(str(element) for element in monster.actions)


def state_text(monster: MonsterHUD) -> str:
    main, sub = monster.state
    return f"({main}, {sub})"


def section_text(snap: GameSnapshot) -> str:
    """The tracked section: "camp" for a base-camp area index, "?" while unknown."""
    if snap.tracked_section is not None:
        return str(snap.tracked_section)
    return "camp" if snap.tracked_section_source == "area_index" else "?"


def draw_vitals(surface: pygame.Surface, rect: RectLike, player: PlayerHUD) -> None:
    """HP and stamina bars with their numbers, like the game's own top-left HUD."""
    rect = pygame.Rect(rect)
    widgets.panel(surface, rect, title="VITALS")
    x, y, width = rect.x, rect.y, rect.width

    if player.weapon_drawn is None:
        badge, badge_colour = "WEAPON ?", Palette.PLACEHOLDER
    elif player.weapon_drawn:
        badge, badge_colour = "DRAWN", Palette.ACCENT
    else:
        badge, badge_colour = "SHEATHED", Palette.TEXT_DIM
    widgets.text(
        surface,
        badge,
        (x + width - 10, y + 6),
        size=11,
        color=badge_colour,
        bold=True,
        align="right",
    )

    hp_row = y + 30
    widgets.text(surface, "HP", (x + 12, hp_row + 1), size=14, color=Palette.TEXT_DIM, bold=True)
    hp_bar = pygame.Rect(x + 44, hp_row, width - 134, 16)
    if player.health is None:
        widgets.placeholder_box(surface, hp_bar, "not loaded")
        widgets.text(
            surface,
            "--/--",
            (x + width - 10, hp_row),
            size=14,
            color=Palette.PLACEHOLDER,
            align="right",
        )
    else:
        hp_max = max(1, player.hp_max)
        frac = player.health / hp_max
        recov = player.hp_recov if player.hp_recov is not None else player.health
        widgets.hp_bar(surface, hp_bar, frac, recov / hp_max, hp_color(frac))
        widgets.text(
            surface,
            f"{player.health}/{hp_max}",
            (x + width - 10, hp_row),
            size=14,
            color=Palette.TEXT,
            bold=True,
            align="right",
        )

    st_row = y + 56
    widgets.text(surface, "STA", (x + 12, st_row + 1), size=14, color=Palette.TEXT_DIM, bold=True)
    st_bar = pygame.Rect(x + 44, st_row, width - 134, 16)
    if player.stamina is None:
        widgets.placeholder_box(surface, st_bar, "not loaded")
        widgets.text(
            surface,
            "--/--",
            (x + width - 10, st_row),
            size=14,
            color=Palette.PLACEHOLDER,
            align="right",
        )
    else:
        st_max = max(1, player.stamina_max)
        widgets.bar(surface, st_bar, player.stamina / st_max, Palette.STAMINA)
        widgets.text(
            surface,
            f"{player.stamina}/{st_max}",
            (x + width - 10, st_row),
            size=14,
            color=Palette.TEXT,
            bold=True,
            align="right",
        )


def fmt_timer(frames: int) -> str:
    """Quest timer frames as MM:SS."""
    secs = max(0, frames) // QUEST_TIMER_FPS
    return f"{secs // 60:02d}:{secs % 60:02d}"


def draw_raw_strip(surface: pygame.Surface, rect: RectLike, snapshot: GameSnapshot) -> pygame.Rect:
    """A row of raw memory oracles: the debug truth behind the HUD."""
    rect = pygame.Rect(rect)
    widgets.panel(surface, rect, fill=Palette.PANEL)
    big = sum(1 for monster in snapshot.monsters if monster.big)
    bag_used = sum(1 for slot in snapshot.player.bag if not slot.empty)
    cells = [
        ("CONTEXT", snapshot.context.value),
        ("SCREEN", snapshot.screen_state),
        ("SUB-AREA", snapshot.map_subsection),
        ("SCENE", f"0x{snapshot.scene:08X}"),
        ("CARVE", snapshot.carve_count),
        ("MON s/b", f"{len(snapshot.monsters) - big}/{big}"),
        ("BAG", f"{bag_used}/{len(snapshot.player.bag) or 24}"),
        ("POLL ms", f"{snapshot.poll_latency_ms:.0f}"),
    ]
    cell_width = rect.width / len(cells)
    for cell_index, (label, value) in enumerate(cells):
        cell_x = rect.x + cell_width * cell_index + 10
        size = 15 if font(15).size(str(value))[0] <= cell_width - 14 else 11  # a narrow strip
        widgets.text(
            surface, label, (cell_x, rect.y + 7), size=10, color=Palette.TEXT_FAINT, bold=True
        )
        widgets.text(
            surface, value, (cell_x, rect.y + 20 + (15 - size) // 2), size=size, color=Palette.TEXT
        )
    return rect


def draw_status_screen(surface: pygame.Surface, snapshot: GameSnapshot) -> None:
    """The whole canvas for a context without a layout: disconnected, menus, loading."""
    surface.fill(Palette.BACKGROUND)
    width, height = surface.get_size()
    ctx = snapshot.context
    headline = {
        Context.DISCONNECTED: "NOT CONNECTED",
        Context.BOOT: "WAITING FOR GAME",
        Context.MENU: "IN MENUS",
        Context.LOADING: "LOADING AREA...",
    }.get(ctx, ctx.value.upper())
    color = {
        Context.DISCONNECTED: Palette.ERR,
        Context.BOOT: Palette.WARN,
        Context.MENU: Palette.TEXT_DIM,
        Context.LOADING: Palette.ACCENT,
    }.get(ctx, Palette.TEXT_DIM)

    widgets.text(
        surface,
        "MHFU LIVE HUD",
        (width // 2, height // 2 - 96),
        size=22,
        color=Palette.TEXT_DIM,
        bold=True,
        align="center",
    )
    widgets.text(
        surface,
        headline,
        (width // 2, height // 2 - 56),
        size=40,
        color=color,
        bold=True,
        align="center",
    )
    widgets.text(
        surface,
        snapshot.status_text,
        (width // 2, height // 2 + 4),
        size=16,
        color=Palette.TEXT_DIM,
        align="center",
    )
    if snapshot.game_title:
        widgets.text(
            surface,
            snapshot.game_title,
            (width // 2, height // 2 + 34),
            size=14,
            color=Palette.TEXT_FAINT,
            align="center",
        )
    hint = (
        "Start PPSSPP, load MHFU, and enable the remote debugger "
        "(Settings > Tools > Developer Tools)."
    )
    if ctx in (Context.MENU, Context.LOADING, Context.BOOT):
        hint = "The HUD switches automatically once you enter a village or quest."
    widgets.text(
        surface,
        hint,
        (width // 2, height // 2 + 80),
        size=13,
        color=Palette.TEXT_FAINT,
        align="center",
    )
