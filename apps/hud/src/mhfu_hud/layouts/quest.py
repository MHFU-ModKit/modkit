# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The LIVE tab in a quest: the map with the monsters on it, vitals, timer, roster, bag. It
only reads; QUEST_PREP stages the edits.

[ ] cycle the selected monster, ENTER opens its detail page, C enters map calibration.
"""

from __future__ import annotations

import math

import pygame

from .. import item_db, panels, widgets
from ..assets import AssetLibrary
from ..calibration import Calibration
from ..panels import action_text, cell_label, fmt_value, state_text
from ..regions import Region
from ..state import GameSnapshot, MonsterHUD, PlayerHUD
from ..theme import CANVAS_HEIGHT, CANVAS_WIDTH, Palette
from .base import Layout, Reader

R_VITALS = pygame.Rect(12, 12, 300, 86)
R_PLAYER = pygame.Rect(318, 12, 424, 86)
R_TIMER = pygame.Rect(748, 12, 200, 86)
R_ROSTER = pygame.Rect(12, 110, 200, 278)
R_SHARP = pygame.Rect(12, 396, 200, 78)
R_MAP = pygame.Rect(224, 110, 510, 364)
R_DETAIL = pygame.Rect(746, 110, 202, 222)
R_BAG = pygame.Rect(746, 338, 202, 136)
R_RAW = pygame.Rect(12, 484, 936, 48)

MARKER_PX = 20
MARKER_RING_RADIUS = 12
PLAYER_MARKER_RADIUS = 9
ROSTER_ROW_HEIGHT = 42

SHARPNESS_TIERS = (
    ("Red", (220, 64, 56)),
    ("Orange", (228, 132, 44)),
    ("Yellow", (232, 200, 72)),
    ("Green", (108, 196, 92)),
    ("Blue", (86, 156, 232)),
    ("White", (228, 232, 240)),
    ("Purple", (188, 116, 220)),
)
"""SHARPNESS_TIER 0..6: name and bar colour."""


class QuestLayout(Layout):
    name = "quest"

    DETAIL_SUBTABS = ("stats", "ai")

    def __init__(
        self, assets: AssetLibrary, calib: Calibration, reader: Reader | None = None
    ) -> None:
        super().__init__(assets, calib)
        self.reader = reader
        self.selected = 0
        self.detail_open = False
        self.detail_subtab = "stats"
        self.calib_mode = False
        self.bag_visible = True
        """With the bag hidden, DETAIL grows into its space."""
        self.map_slug = "snowy_mountains"
        self._maps = self.assets.map_slugs() or [self.map_slug]
        if self.map_slug not in self._maps:
            self._maps.insert(0, self.map_slug)
        self._map_blit: tuple[pygame.Rect, float] | None = None
        """The map image's on-screen rect and scale, for native-pixel projection."""
        self._detail_rect = R_DETAIL
        self._bag_rect: pygame.Rect | None = R_BAG

    # --- input ---

    def handle_key(self, key: int, snapshot: GameSnapshot) -> bool:
        monster_count = len(snapshot.monsters)
        # TAB cycles the detail sub-pages only while the detail page is open
        if key == pygame.K_TAB and self.detail_open:
            position = self.DETAIL_SUBTABS.index(self.detail_subtab)
            self.detail_subtab = self.DETAIL_SUBTABS[(position + 1) % len(self.DETAIL_SUBTABS)]
            return True
        if key in (pygame.K_RIGHTBRACKET, pygame.K_LEFTBRACKET):
            if monster_count:
                step = 1 if key == pygame.K_RIGHTBRACKET else -1
                self.selected = (self.selected + step) % monster_count
            return True
        if key == pygame.K_RETURN:
            self.detail_open = not self.detail_open
            return True
        if key == pygame.K_b:
            self.bag_visible = not self.bag_visible
            return True
        if key == pygame.K_c:
            self.calib_mode = not self.calib_mode
            return True
        if key == pygame.K_m:
            position = self._maps.index(self.map_slug) if self.map_slug in self._maps else -1
            self.map_slug = self._maps[(position + 1) % len(self._maps)]
            return True
        if self.calib_mode:
            return self._calib_key(key)
        return False

    def _calib_key(self, key: int) -> bool:
        quest_map = self.calib.quest
        if key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
            quest_map["scale"] *= 1.1
        elif key in (pygame.K_MINUS, pygame.K_KP_MINUS):
            quest_map["scale"] /= 1.1
        elif key == pygame.K_COMMA:
            quest_map["rot_deg"] -= 5
        elif key == pygame.K_PERIOD:
            quest_map["rot_deg"] += 5
        elif key == pygame.K_t:
            quest_map["mode"] = (
                "fixed" if quest_map["mode"] == "player_centered" else "player_centered"
            )
        elif key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN):
            delta_x, delta_z = {
                pygame.K_LEFT: (-50, 0),
                pygame.K_RIGHT: (50, 0),
                pygame.K_UP: (0, -50),
                pygame.K_DOWN: (0, 50),
            }[key]
            quest_map["origin_x"] += delta_x
            quest_map["origin_z"] += delta_z
        elif key == pygame.K_h:
            quest_map["facing_offset_deg"] = float(quest_map.get("facing_offset_deg", 0.0)) - 5.0
        elif key == pygame.K_j:
            quest_map["facing_offset_deg"] = float(quest_map.get("facing_offset_deg", 0.0)) + 5.0
        elif key == pygame.K_f:
            quest_map["facing_flip"] = not bool(quest_map.get("facing_flip", False))
        elif key == pygame.K_s:
            self.calib.save()
        elif pygame.K_1 <= key <= pygame.K_8:
            if self.reader is not None:
                self.reader.set_section_override(key - pygame.K_0)
        elif key == pygame.K_0:
            if self.reader is not None:
                self.reader.reset_section_tracking()
        else:
            return False
        return True

    def activate(self, region: Region, snapshot: GameSnapshot) -> bool:
        """A click on a roster row or a map marker selects that monster."""
        slot = region.state.get("slot")
        for index, monster in enumerate(snapshot.monsters):
            if monster.slot == slot:
                self.selected = index
                return True
        return False

    # --- render ---

    def render(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        surface.fill(Palette.BACKGROUND_QUEST)
        self.regions.clear()
        monsters = snapshot.monsters
        self.selected = self.selected % len(monsters) if monsters else 0

        panels.draw_vitals(surface, R_VITALS, snapshot.player)
        self._player_panel(surface, snapshot)
        self._timer_panel(surface, snapshot)
        self._map_panel(surface, snapshot)
        self._roster_panel(surface, snapshot)
        self._sharpness_panel(surface, snapshot)
        if self.bag_visible:
            self._detail_rect, self._bag_rect = R_DETAIL, R_BAG
        else:
            self._detail_rect = pygame.Rect(
                R_DETAIL.x, R_DETAIL.y, R_DETAIL.w, R_BAG.bottom - R_DETAIL.y
            )
            self._bag_rect = None
        self._detail_panel(surface, snapshot)
        if self._bag_rect is not None:
            self._bag_panel(surface, snapshot, self._bag_rect)
        panels.draw_raw_strip(surface, R_RAW, snapshot)
        self._mark_panels(snapshot)

        if self.detail_open and monsters:
            self._detail_overlay(surface, monsters[self.selected], snapshot.player)
        if self.calib_mode:
            self._calib_hint(surface)

    # --- panels ---

    def _mark_panels(self, snapshot: GameSnapshot) -> None:
        """The framed areas; the rows and markers are marked as their panels draw."""
        timer = panels.fmt_timer(snapshot.quest_timer_frames)
        for name, rect, label in (
            ("vitals", R_VITALS, "VITALS"),
            ("player", R_PLAYER, "PLAYER"),
            ("timer", R_TIMER, f"QUEST TIME {timer}"),
            ("sharpness", R_SHARP, "SHARPNESS"),
            ("detail", self._detail_rect, "DETAIL"),
            ("raw", R_RAW, "RAW"),
        ):
            self.mark(f"{name}/panel", rect, "panel", label)
        if self._bag_rect is not None:
            self.mark("bag/panel", self._bag_rect, "panel", "BAG")

    def _player_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        """The player's world position and heading, to check map anchors against."""
        widgets.panel(surface, R_PLAYER, title="PLAYER")
        player = snapshot.player
        x, y_start = R_PLAYER.x + 12, R_PLAYER.y + 26
        col, col2 = R_PLAYER.x + 156, R_PLAYER.x + 296
        if not player.loaded:
            widgets.text(
                surface, "not loaded", (x, y_start + 14), size=13, color=Palette.PLACEHOLDER
            )
            return
        heading = (
            "  -" if player.facing_rad is None else f"{math.degrees(player.facing_rad) % 360:5.1f}°"
        )
        widgets.stat_block(surface, (x, y_start), "WORLD X", f"{player.pos.x:.0f}", size_value=20)
        widgets.stat_block(surface, (col, y_start), "WORLD Z", f"{player.pos.z:.0f}", size_value=20)
        widgets.stat_block(
            surface, (col2, y_start), "WORLD Y", f"{player.pos.y:.0f}", size_value=20
        )
        sub_y = y_start + 44
        widgets.text(surface, "HEADING", (x, sub_y), size=10, color=Palette.TEXT_DIM, bold=True)
        widgets.text(surface, heading, (x + 60, sub_y - 1), size=13, color=Palette.TEXT, bold=True)
        widgets.text(surface, "MAP SEC", (col, sub_y), size=10, color=Palette.TEXT_DIM, bold=True)
        sec = widgets.text(
            surface,
            panels.section_text(snapshot),
            (col + 60, sub_y - 1),
            size=13,
            color=Palette.TEXT,
            bold=True,
        )
        widgets.text(
            surface,
            f"({snapshot.tracked_section_source}, idx {snapshot.area_index})",
            (sec.right + 10, sub_y - 1),
            size=11,
            color=Palette.TEXT_FAINT,
        )

    def _timer_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        widgets.panel(surface, R_TIMER, title="QUEST TIME")
        frames = snapshot.quest_timer_frames
        running = 0 < frames < 60 * 60 * 100
        widgets.text(
            surface,
            panels.fmt_timer(frames) if running else "--:--",
            (R_TIMER.centerx, R_TIMER.y + 28),
            size=34,
            color=Palette.TEXT if running else Palette.PLACEHOLDER,
            bold=True,
            align="center",
        )
        widgets.text(
            surface,
            f"{frames} frames",
            (R_TIMER.centerx, R_TIMER.y + 66),
            size=11,
            color=Palette.TEXT_FAINT,
            align="center",
        )

    def _sharpness_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        widgets.panel(surface, R_SHARP, title="SHARPNESS")
        player = snapshot.player
        cur, maximum, tier = player.sharpness, player.sharpness_max, player.sharpness_tier
        bar_rect = (R_SHARP.x + 12, R_SHARP.y + 32, R_SHARP.w - 24, 18)
        if cur is None or maximum is None or maximum <= 0:
            widgets.placeholder_box(surface, bar_rect, "")
            widgets.text(
                surface,
                "not loaded" if not player.loaded else "no live read",
                (R_SHARP.centerx, R_SHARP.y + 56),
                size=11,
                color=Palette.PLACEHOLDER,
                align="center",
            )
            return
        name, color = SHARPNESS_TIERS[tier] if tier is not None else ("?", SHARPNESS_TIERS[2][1])
        widgets.bar(surface, bar_rect, cur / maximum, color)
        widgets.text(
            surface, name, (R_SHARP.x + 14, R_SHARP.y + 54), size=14, color=color, bold=True
        )
        widgets.text(
            surface,
            f"{cur} / {maximum}",
            (R_SHARP.right - 14, R_SHARP.y + 54),
            size=14,
            color=Palette.TEXT,
            bold=True,
            align="right",
        )

    def _map_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        widgets.panel(surface, R_MAP, fill=Palette.BACKGROUND)
        self.mark("map/panel", R_MAP, "panel", f"MAP {self.map_slug}", slug=self.map_slug)
        widgets.text(
            surface,
            f"MAP — {self.map_slug.replace('_', ' ').title()}",
            (R_MAP.x + 10, R_MAP.y + 6),
            size=12,
            color=Palette.ACCENT,
            bold=True,
        )
        sec = snapshot.tracked_section
        if sec is not None:
            anchor_count = len(self.calib.section_anchors(self.map_slug, sec))
            mode = {0: "no anchors", 1: "1-anchor", 2: "2-anchor"}.get(anchor_count, "affine")
            status = f"sec {sec} ({snapshot.tracked_section_source})  {mode}"
        else:
            quest_map = self.calib.quest
            status = (
                f"sec {panels.section_text(snapshot)}  ({quest_map['mode']}  "
                f"x{quest_map['scale']:.3f})"
            )
        widgets.text(
            surface,
            status,
            (R_MAP.right - 10, R_MAP.y + 6),
            size=11,
            color=Palette.TEXT_FAINT,
            align="right",
        )

        img_box = pygame.Rect(R_MAP.x + 6, R_MAP.y + 24, R_MAP.w - 12, R_MAP.h - 30)
        img = self.assets.map_image(self.map_slug)
        self._map_blit = None
        scaled = None
        if img is not None:
            scale = widgets.fit_scale(img.get_size(), img_box.size)
            scaled = self.assets.scaled(img, (img.get_width() * scale, img.get_height() * scale))
        if img is not None and scaled is not None:
            blit_rect = scaled.get_rect(center=img_box.center)
            surface.blit(scaled, blit_rect)
            self._map_blit = (blit_rect, widgets.fit_scale(img.get_size(), img_box.size))
        else:
            widgets.placeholder_box(surface, img_box, "no map image in the assets folder")
        self._draw_entities(surface, img_box, snapshot)

    def _project(
        self, box: pygame.Rect, x: float, z: float, player: PlayerHUD, section: int | None
    ) -> tuple[float, float]:
        """A world x/z on screen: through the section's own anchors (sections have their own
        world frames) when the section and the image are known, else player-centred."""
        if self._map_blit and section is not None:
            img_xy = self.calib.world_to_image_section(self.map_slug, section, x, z)
            if img_xy is not None:
                rect, scale = self._map_blit
                return rect.left + img_xy[0] * scale, rect.top + img_xy[1] * scale
        return self.calib.world_to_map(box, x, z, player.pos.x, player.pos.z)

    def _draw_entities(self, surface: pygame.Surface, box: pygame.Rect, snap: GameSnapshot) -> None:
        prev_clip = surface.get_clip()
        surface.set_clip(box)
        player, section = snap.player, snap.tracked_section

        def clamp(point: tuple[float, float]) -> tuple[float, float]:
            return (
                max(box.left + 4, min(box.right - 4, point[0])),
                max(box.top + 4, min(box.bottom - 4, point[1])),
            )

        hit_radius = MARKER_RING_RADIUS + 6
        for monster_index, monster in enumerate(snap.monsters):
            marker_x, marker_y = clamp(
                self._project(box, monster.pos.x, monster.pos.z, player, section)
            )
            self._blit_monster(
                surface, monster, (marker_x, marker_y), monster_index == self.selected
            )
            hit = pygame.Rect(
                marker_x - hit_radius, marker_y - hit_radius, 2 * hit_radius, 2 * hit_radius
            )
            self.mark_monster("map", hit, "marker", monster, monster_index == self.selected)

        ppx, ppy = clamp(self._project(box, player.pos.x, player.pos.z, player, section))
        self.mark(
            "map/player",
            pygame.Rect(ppx - PLAYER_MARKER_RADIUS, ppy - PLAYER_MARKER_RADIUS, 18, 18),
            "marker",
            "player",
        )
        widgets.marker(
            surface,
            (ppx, ppy),
            self._player_heading(player),
            Palette.PLAYER,
            radius=PLAYER_MARKER_RADIUS,
        )
        surface.set_clip(prev_clip)
        if not snap.monsters:
            widgets.text(
                surface,
                "no monsters loaded",
                box.center,
                size=14,
                color=Palette.TEXT_FAINT,
                align="center",
            )

    def _player_heading(self, player: PlayerHUD) -> float | None:
        """The marker's heading with the calibration's offset and flip; None draws a dot."""
        if player.facing_rad is None:
            return None
        quest_map = self.calib.quest
        heading = -player.facing_rad if quest_map.get("facing_flip") else player.facing_rad
        return heading + math.radians(float(quest_map.get("facing_offset_deg", 0.0)))

    def _blit_monster(
        self,
        surface: pygame.Surface,
        monster: MonsterHUD,
        center: tuple[float, float],
        selected: bool,
    ) -> None:
        center_x, center_y = int(center[0]), int(center[1])
        grow = 1.6 if monster.big else 1.0  # big monsters dominate the map, as on the in-game one
        ring_radius = int(MARKER_RING_RADIUS * grow)
        icon_px = int(MARKER_PX * grow)
        ring = Palette.SELECT if selected else (Palette.WARN if monster.big else Palette.MONSTER)
        pygame.draw.circle(surface, (0, 0, 0, 120), (center_x, center_y), ring_radius)
        pygame.draw.circle(surface, ring, (center_x, center_y), ring_radius, width=2)
        icon = self.assets.scaled(self.assets.monster_icon(monster.icon_slug), (icon_px, icon_px))
        if icon is not None:
            surface.blit(icon, icon.get_rect(center=(center_x, center_y)))
        else:
            pygame.draw.circle(surface, Palette.MONSTER_DIM, (center_x, center_y), ring_radius - 2)
            widgets.text(
                surface,
                monster.name[:1],
                (center_x, center_y - 7),
                size=14,
                color=Palette.TEXT,
                bold=True,
                align="center",
            )
        if selected or monster.big:
            widgets.text(
                surface,
                monster.name,
                (center_x, center_y - ring_radius - 10),
                size=11,
                color=Palette.SELECT if selected else Palette.WARN,
                bold=True,
                align="center",
            )

    def _roster_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        widgets.panel(surface, R_ROSTER, title="MONSTERS")
        self.mark("roster/panel", R_ROSTER, "panel", f"MONSTERS {len(snapshot.monsters)}")
        monsters = snapshot.monsters
        if not monsters:
            widgets.text(
                surface,
                "none loaded",
                (R_ROSTER.x + 12, R_ROSTER.y + 34),
                size=13,
                color=Palette.TEXT_FAINT,
            )
            return
        # big first; `selected` keeps indexing snapshot.monsters so clicks stay right
        groups = (
            ("BIG", [index for index, monster in enumerate(monsters) if monster.big]),
            ("SMALL", [index for index, monster in enumerate(monsters) if not monster.big]),
        )
        y = R_ROSTER.y + 26
        for label, group in groups:
            if not group:
                continue
            widgets.text(
                surface, label, (R_ROSTER.x + 12, y - 2), size=10, color=Palette.ACCENT, bold=True
            )
            y += 12
            for index in group:
                monster = monsters[index]
                if y + ROSTER_ROW_HEIGHT > R_ROSTER.bottom:
                    break
                row = pygame.Rect(R_ROSTER.x + 6, y, R_ROSTER.w - 12, ROSTER_ROW_HEIGHT - 4)
                self.mark_monster("roster", row, "row", monster, index == self.selected)
                if index == self.selected:
                    pygame.draw.rect(surface, Palette.PANEL_HI, row, border_radius=4)
                    pygame.draw.rect(surface, Palette.SELECT, row, width=1, border_radius=4)
                icon = self.assets.scaled(self.assets.monster_icon(monster.icon_slug), (30, 30))
                if icon is not None:
                    surface.blit(icon, (row.x + 4, row.y + 4))
                widgets.text(
                    surface,
                    monster.name,
                    (row.x + 40, row.y + 4),
                    size=13,
                    color=Palette.TEXT,
                    bold=True,
                )
                size = "?" if monster.render_scale is None else f"{monster.render_scale:.2f}x"
                widgets.text(
                    surface,
                    f"slot {monster.slot}  ·  size {size}",
                    (row.x + 40, row.y + 21),
                    size=10,
                    color=Palette.TEXT_FAINT,
                )
                widgets.bar(
                    surface,
                    (row.x + 40, row.y + 33, row.w - 46, 4),
                    monster.health / max(1, monster.hp_max),
                    Palette.MONSTER,
                )
                widgets.text(
                    surface, str(monster.health), (row.right - 6, row.y + 4), size=12, align="right"
                )
                y += ROSTER_ROW_HEIGHT
            y += 4

    def _bag_panel(
        self, surface: pygame.Surface, snapshot: GameSnapshot, rect: pygame.Rect
    ) -> None:
        """PLAYER_BAG as a 6x4 grid: known items by icon, the rest by id, each with its count."""
        widgets.panel(surface, rect, title="BAG")
        widgets.text(
            surface,
            f"poll #{snapshot.poll_count}",
            (rect.right - 8, rect.y + 6),
            size=10,
            color=Palette.TEXT_FAINT,
            align="right",
        )
        bag = snapshot.player.bag
        cols, rows, pad = 6, 4, 4
        slot_width = (rect.w - (cols + 1) * pad) // cols
        slot_height = (rect.h - 22 - (rows + 1) * pad) // rows
        prev = surface.get_clip()
        for slot_index in range(cols * rows):
            x = rect.x + pad + (slot_index % cols) * (slot_width + pad)
            y = rect.y + 22 + pad + (slot_index // cols) * (slot_height + pad)
            cell = pygame.Rect(x, y, slot_width, slot_height)
            slot = bag[slot_index] if slot_index < len(bag) else None
            if slot is None or slot.empty:
                pygame.draw.rect(surface, Palette.PANEL, cell, border_radius=3)
                pygame.draw.rect(surface, Palette.PANEL_HI, cell, width=1, border_radius=3)
                continue
            pygame.draw.rect(surface, Palette.PANEL_HI, cell, border_radius=3)
            pygame.draw.rect(surface, Palette.ACCENT, cell, width=1, border_radius=3)
            surface.set_clip(cell.clip(prev))  # nothing spills into a neighbour
            _name, slug = item_db.identify(slot.item_id)
            size = min(slot_width - 4, slot_height - 4)
            icon = self.assets.scaled(self.assets.item_icon(slug), (size, size))
            if icon is not None:
                surface.blit(icon, icon.get_rect(center=cell.center))
            else:
                widgets.text(
                    surface,
                    f"{slot.item_id:X}",
                    (cell.centerx, cell.y + 1),
                    size=9,
                    color=Palette.TEXT_DIM,
                    align="center",
                )
            position = (cell.right - 2, cell.bottom - 12)
            widgets.text(
                surface, f"x{slot.count}", position, 9, Palette.SELECT, bold=True, align="right"
            )
            surface.set_clip(prev)

    def _detail_panel(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        rect = self._detail_rect
        widgets.panel(surface, rect, title="DETAIL")
        monsters = snapshot.monsters
        if not monsters:
            widgets.text(
                surface,
                "select a monster",
                (rect.x + 12, rect.y + 34),
                size=12,
                color=Palette.TEXT_FAINT,
            )
            widgets.text(
                surface,
                "[ ] to cycle  ·  B toggles bag",
                (rect.x + 12, rect.y + 52),
                size=11,
                color=Palette.TEXT_FAINT,
            )
            return
        monster = monsters[self.selected]
        x = rect.x + 12
        icon_rect = pygame.Rect(x, rect.y + 28, 44, 44)
        icon = self.assets.scaled(self.assets.monster_icon(monster.icon_slug), icon_rect.size)
        if icon is not None:
            surface.blit(icon, icon_rect)
        else:
            widgets.placeholder_box(surface, icon_rect, "")
        prev = surface.get_clip()
        surface.set_clip(rect.inflate(-8, -4).clip(prev))  # long values stop at the border
        right = icon_rect.right + 10
        widgets.text(
            surface, monster.name, (right, rect.y + 28), size=14, color=Palette.SELECT, bold=True
        )
        bar = pygame.Rect(right, rect.y + 52, rect.right - 10 - right, 14)
        widgets.bar(surface, bar, monster.health / max(1, monster.hp_max), Palette.MONSTER)
        widgets.text(
            surface,
            f"HP {monster.health}",
            (bar.centerx, bar.y),
            size=10,
            bold=True,
            align="center",
        )
        dist = self._distance(monster, snapshot.player)
        size = "?" if monster.render_scale is None else f"{monster.render_scale:.3f}x"
        rows = [
            ("Slot", monster.slot),
            ("Species", f"0x{monster.species:02X}"),
            ("Size", size),
            ("Animating", action_text(monster)),
            ("Move", state_text(monster)),
            ("Dist", "-" if dist is None else f"{dist:.0f}"),
            ("Pointer", f"0x{monster.ptr:08X}"),
            ("Entity ID", f"0x{monster.entity_id:02X}"),
            ("World X", f"{monster.pos.x:.0f}"),
            ("World Z", f"{monster.pos.z:.0f}"),
        ]
        top, line_height, footer = rect.y + 82, 16, rect.bottom - 18
        fit = max(0, (footer - top) // line_height)
        widgets.kv_rows(
            surface, (x, top), rows[:fit], size=11, line_height=line_height, key_width=84
        )
        surface.set_clip(prev)
        widgets.text(
            surface,
            "ENTER details  ·  B bag",
            (rect.centerx, footer),
            size=10,
            color=Palette.TEXT_FAINT,
            align="center",
        )

    # --- overlays ---

    def _detail_overlay(
        self, surface: pygame.Surface, monster: MonsterHUD, player: PlayerHUD
    ) -> None:
        self.dim(surface, pygame.Rect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT), 170)
        box = pygame.Rect(CANVAS_WIDTH // 2 - 280, CANVAS_HEIGHT // 2 - 200, 560, 400)
        self.mark("detail/page", box, "page", monster.name, subtab=self.detail_subtab)
        widgets.panel(surface, box, fill=Palette.PANEL_HI, border=Palette.SELECT)
        widgets.text(
            surface,
            f"{monster.name}  —  {self.detail_subtab.upper()}",
            (box.x + 20, box.y + 14),
            size=18,
            color=Palette.SELECT,
            bold=True,
        )
        chip_x = box.x + 20
        for tab in self.DETAIL_SUBTABS:
            active = tab == self.detail_subtab
            chip = widgets.text(
                surface,
                tab.upper(),
                (chip_x, box.y + 40),
                size=10,
                color=Palette.SELECT if active else Palette.TEXT_DIM,
                bold=active,
            )
            chip_x = chip.right + 18
        widgets.text(
            surface,
            "TAB switch  ·  ENTER/ESC close",
            (box.right - 20, box.bottom - 24),
            size=11,
            color=Palette.TEXT_DIM,
            align="right",
        )
        if self.detail_subtab == "stats":
            self._detail_stats(surface, box, monster, player)
        else:
            self._detail_ai(surface, box, monster)

    def _detail_stats(
        self, surface: pygame.Surface, box: pygame.Rect, monster: MonsterHUD, player: PlayerHUD
    ) -> None:
        icon = self.assets.scaled(self.assets.monster_icon(monster.icon_slug), (140, 140))
        if icon is not None:
            surface.blit(icon, (box.x + 24, box.y + 60))
        else:
            widgets.placeholder_box(surface, (box.x + 24, box.y + 60, 140, 140), "no icon")
        hp_max = max(1, monster.hp_max)
        widgets.bar(
            surface, (box.x + 24, box.y + 214, 140, 16), monster.health / hp_max, Palette.MONSTER
        )
        widgets.text(
            surface, f"HP  {monster.health} / {hp_max}", (box.x + 24, box.y + 236), size=12
        )
        dist = self._distance(monster, player)
        size = "?" if monster.render_scale is None else f"{monster.render_scale:.4f}"
        rows = [
            ("Name", monster.name),
            ("Registry slot", monster.slot),
            ("Entity", f"0x{monster.ptr:08X}"),
            ("Vtable", f"0x{monster.vtable:08X}"),
            ("Species", f"0x{monster.species:02X}"),
            ("Entity ID", f"0x{monster.entity_id:02X}"),
            ("Render scale", size),
            ("Animating", action_text(monster)),
            ("Move (main, sub)", state_text(monster)),
            ("Position", f"{monster.pos.x:.1f}, {monster.pos.y:.1f}, {monster.pos.z:.1f}"),
            ("Distance", "-" if dist is None else f"{dist:.0f} units"),
        ]
        widgets.kv_rows(
            surface, (box.x + 190, box.y + 62), rows, size=13, line_height=24, key_width=150
        )

    def _detail_ai(self, surface: pygame.Surface, box: pygame.Rect, monster: MonsterHUD) -> None:
        """The AI cells in two columns; AI_MOD lists them with their docs."""
        line_height, key_width = 18, 160
        per_col = (box.h - 110) // line_height
        cols = (box.x + 24, box.x + 290)
        for cell_index, cell in enumerate(monster.cells[: 2 * per_col]):
            x = cols[cell_index // per_col]
            y = box.y + 62 + (cell_index % per_col) * line_height
            widgets.text(surface, cell_label(cell.field), (x, y), size=11, color=Palette.TEXT_DIM)
            widgets.text(
                surface, fmt_value(cell.field, cell.value)[:14], (x + key_width, y), size=11
            )

    def _calib_hint(self, surface: pygame.Surface) -> None:
        box = pygame.Rect(CANVAS_WIDTH // 2 - 320, CANVAS_HEIGHT - 116, 640, 76)
        widgets.panel(surface, box, fill=Palette.PANEL_HI, border=Palette.ACCENT)
        widgets.text(
            surface,
            "MAP CALIBRATION",
            (box.x + 16, box.y + 8),
            size=12,
            color=Palette.ACCENT,
            bold=True,
        )
        widgets.text(
            surface,
            "+/-: scale   , .: rotate   T: mode   arrows: origin (fixed)",
            (box.x + 16, box.y + 26),
            size=12,
        )
        quest_map = self.calib.quest
        flip = "ON" if quest_map.get("facing_flip") else "off"
        widgets.text(
            surface,
            f"H/J: heading offset ({quest_map.get('facing_offset_deg', 0):.0f}°)  F: flip ({flip}) "
            "  "
            "1-8: set section   0: re-snap   S: save   C: exit",
            (box.x + 16, box.y + 46),
            size=12,
        )

    # --- helpers ---

    @staticmethod
    def _distance(monster: MonsterHUD, player: PlayerHUD) -> float | None:
        if not player.loaded:
            return None
        return math.hypot(monster.pos.x - player.pos.x, monster.pos.z - player.pos.z)
