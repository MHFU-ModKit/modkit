# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The LIVE tab in the village: the background art with the hunter's marker, vitals and raw
readouts. The marker's spot on the art is a calibration value (C, then arrows, [ ], S)."""

from __future__ import annotations

import math

import pygame

from .. import panels, widgets
from ..assets import AssetLibrary
from ..calibration import Calibration
from ..state import GameSnapshot, PlayerHUD
from ..theme import CANVAS_HEIGHT, CANVAS_WIDTH, Palette
from .base import Layout


class VillageLayout(Layout):
    name = "village"

    def __init__(self, assets: AssetLibrary, calib: Calibration) -> None:
        super().__init__(assets, calib)
        self.calib_mode = False

    def handle_key(self, key: int, snapshot: GameSnapshot) -> bool:
        village = self.calib.village
        if key == pygame.K_c:
            self.calib_mode = not self.calib_mode
            return True
        if not self.calib_mode:
            return False
        step = 0.01
        if key == pygame.K_LEFT:
            village["nx"] = max(0.0, village["nx"] - step)
        elif key == pygame.K_RIGHT:
            village["nx"] = min(1.0, village["nx"] + step)
        elif key == pygame.K_UP:
            village["ny"] = max(0.0, village["ny"] - step)
        elif key == pygame.K_DOWN:
            village["ny"] = min(1.0, village["ny"] + step)
        elif key == pygame.K_LEFTBRACKET:
            village["facing_offset_deg"] -= 5
        elif key == pygame.K_RIGHTBRACKET:
            village["facing_offset_deg"] += 5
        elif key == pygame.K_s:
            self.calib.save()
        else:
            return False
        return True

    def render(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        full = pygame.Rect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)
        self.regions.clear()
        self.blit_cover(surface, self.assets.background("village"), full)
        self.dim(surface, full, 96)
        widgets.text(surface, "POKKE VILLAGE", (16, 8), size=14, color=Palette.ACCENT, bold=True)
        self._marker(surface, snapshot.player)
        panels.draw_vitals(surface, (12, 28, 300, 86), snapshot.player)
        self._time_panel(surface, (748, 28, 200, 86))
        self._info_panel(surface, (12, 392, 320, 140), snapshot)
        for name, rect in (("vitals", (12, 28, 300, 86)), ("hunter", (12, 392, 320, 140))):
            self.mark(f"{name}/panel", pygame.Rect(rect), "panel", name.upper())
        self.mark("raw/panel", pygame.Rect(344, 476, 604, 56), "panel", "RAW")
        panels.draw_raw_strip(surface, (344, 476, 604, 56), snapshot)
        if self.calib_mode:
            self._calib_hint(surface)

    def _marker(self, surface: pygame.Surface, player: PlayerHUD) -> None:
        village = self.calib.village
        center_x, center_y = village["nx"] * CANVAS_WIDTH, village["ny"] * CANVAS_HEIGHT
        heading = None
        if player.facing_rad is not None:
            heading = player.facing_rad + math.radians(village["facing_offset_deg"])
        glow = pygame.Surface((60, 60), pygame.SRCALPHA)
        pygame.draw.circle(glow, (96, 184, 236, 70), (30, 30), 26)
        surface.blit(glow, (center_x - 30, center_y - 30))
        widgets.marker(surface, (center_x, center_y), heading, Palette.PLAYER, radius=12)
        self.mark(
            "map/player",
            pygame.Rect(center_x - 12, center_y - 12, 24, 24),
            "marker",
            "player",
        )
        widgets.text(
            surface,
            "YOU",
            (center_x, center_y + 18),
            size=11,
            color=Palette.PLAYER,
            bold=True,
            align="center",
        )

    def _time_panel(self, surface: pygame.Surface, rect: tuple[int, int, int, int]) -> None:
        widgets.panel(surface, rect, title="TIME")
        x, y, width, _ = rect
        widgets.placeholder_box(surface, (x + 12, y + 30, width - 24, 44), "no quest clock here")

    def _info_panel(
        self, surface: pygame.Surface, rect: tuple[int, int, int, int], snapshot: GameSnapshot
    ) -> None:
        widgets.panel(surface, rect, title="HUNTER")
        player = snapshot.player
        facing = "-" if player.facing_rad is None else f"{math.degrees(player.facing_rad):.0f}°"
        weapon = (
            "-" if player.weapon_drawn is None else ("drawn" if player.weapon_drawn else "sheathed")
        )
        rows = [
            ("World X/Z", f"{player.pos.x:.0f}, {player.pos.z:.0f}"),
            ("World Y", f"{player.pos.y:.0f}"),
            ("Facing", facing),
            ("Weapon", weapon),
            ("Sub-area", snapshot.map_subsection),
            ("Screen", snapshot.screen_state),
        ]
        widgets.kv_rows(
            surface, (rect[0] + 12, rect[1] + 28), rows, size=13, line_height=18, key_width=110
        )

    def _calib_hint(self, surface: pygame.Surface) -> None:
        box = pygame.Rect(CANVAS_WIDTH // 2 - 230, CANVAS_HEIGHT - 70, 460, 40)
        widgets.panel(surface, box, fill=Palette.PANEL_HI, border=Palette.ACCENT)
        widgets.text(
            surface,
            "CALIBRATION — arrows: move marker   [ ]: heading   S: save   C: exit",
            box.inflate(-20, -16).topleft,
            size=12,
            color=Palette.ACCENT,
        )
