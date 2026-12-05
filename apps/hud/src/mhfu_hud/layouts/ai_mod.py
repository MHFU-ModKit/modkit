# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""AI_MOD: a read-only inspector of each monster's AI cells and its species row.

Three columns: the roster, the selected monster's cells (labelled by their addresses.toml field,
with the field's doc on hover), and its SPECIES_TABLE row. Every value comes from the snapshot;
nothing here writes.
"""

from __future__ import annotations

import textwrap

import pygame

from .. import widgets
from ..assets import AssetLibrary
from ..calibration import Calibration
from ..panels import action_text, cell_label, fmt_value, section_text, state_text
from ..regions import Region
from ..state import Cell, GameSnapshot, MonsterHUD
from ..theme import CANVAS_HEIGHT, CANVAS_WIDTH, Palette, font
from .base import Layout

R_HEADER = pygame.Rect(8, 8, CANVAS_WIDTH - 16, 44)
R_ROSTER = pygame.Rect(8, 60, 200, CANVAS_HEIGHT - 84)
R_CELLS = pygame.Rect(216, 60, 440, CANVAS_HEIGHT - 84)
R_SPECIES = pygame.Rect(664, 60, CANVAS_WIDTH - 672, CANVAS_HEIGHT - 84)

ROW_HEIGHT = 16
ROSTER_ROW_HEIGHT = 32
PAGE = 10
FLOATS_PER_LINE = 4
LABEL_WIDTH = 190


class AIModLayout(Layout):
    name = "ai_mod"

    def __init__(self, assets: AssetLibrary, calib: Calibration) -> None:
        super().__init__(assets, calib)
        self.sel_ptr: int | None = None
        self.scroll = 0
        self._mouse: tuple[float, float] | None = None

    # --- selection ---

    def _selected(self, monsters: tuple[MonsterHUD, ...]) -> MonsterHUD | None:
        if not monsters:
            return None
        for monster in monsters:
            if monster.ptr == self.sel_ptr:
                return monster
        self.sel_ptr = monsters[0].ptr
        return monsters[0]

    def _step(self, monsters: tuple[MonsterHUD, ...], delta: int) -> None:
        cur = self._selected(monsters)
        if cur is None:
            return
        position = monsters.index(cur)
        self.sel_ptr = monsters[(position + delta) % len(monsters)].ptr
        self.scroll = 0

    # --- input ---

    def handle_key(self, key: int, snapshot: GameSnapshot) -> bool:
        monsters = snapshot.monsters
        if key == pygame.K_RIGHTBRACKET:
            self._step(monsters, 1)
        elif key == pygame.K_LEFTBRACKET:
            self._step(monsters, -1)
        elif key == pygame.K_DOWN:
            self.scroll += 1
        elif key == pygame.K_UP:
            self.scroll = max(0, self.scroll - 1)
        elif key == pygame.K_PAGEDOWN:
            self.scroll += PAGE
        elif key == pygame.K_PAGEUP:
            self.scroll = max(0, self.scroll - PAGE)
        elif key == pygame.K_HOME:
            self.scroll = 0
        else:
            return False
        return True

    def activate(self, region: Region, snapshot: GameSnapshot) -> bool:
        """A click on a roster row selects that monster."""
        for monster in snapshot.monsters:
            if monster.slot == region.state.get("slot"):
                self.sel_ptr, self.scroll = monster.ptr, 0
                return True
        return False

    def handle_motion(self, pos: tuple[float, float], snapshot: GameSnapshot) -> bool:
        self._mouse = pos
        return False

    # --- render ---

    def render(self, surface: pygame.Surface, snapshot: GameSnapshot) -> None:
        surface.fill(Palette.BACKGROUND)
        self.regions.clear()
        monster = self._selected(snapshot.monsters)
        self._header(surface, snapshot, monster)
        self._roster(surface, snapshot, monster)
        self._cells(surface, monster)
        self._species(surface, snapshot, monster)
        widgets.text(
            surface,
            "] / [ monster   up/down PgUp/PgDn scroll   HOME top   hover a cell for its doc",
            (10, CANVAS_HEIGHT - 18),
            size=10,
            color=Palette.TEXT_FAINT,
        )
        self._tooltip(surface)

    def _header(
        self, surface: pygame.Surface, snap: GameSnapshot, monster: MonsterHUD | None
    ) -> None:
        widgets.panel(surface, R_HEADER, fill=Palette.PANEL_HI, border=Palette.ACCENT)
        self.mark("header/panel", R_HEADER, "panel", "AI MOD")
        if monster is None:
            title, color = "AI MOD  no monster loaded", Palette.PLACEHOLDER
        else:
            big = "  [BIG]" if monster.big else ""
            title = (
                f"AI MOD  {monster.name}  slot {monster.slot}  species 0x{monster.species:02X}  "
                f"vt 0x{monster.vtable:08X}  at 0x{monster.ptr:08X}{big}"
            )
            color = Palette.SELECT
        widgets.text(
            surface, title, (R_HEADER.x + 12, R_HEADER.y + 4), size=15, color=color, bold=True
        )
        widgets.text(
            surface,
            f"ctx {snap.context.value}  area {snap.area_index}  section {section_text(snap)}  "
            f"poll #{snap.poll_count}",
            (R_HEADER.x + 12, R_HEADER.y + 24),
            size=11,
            color=Palette.TEXT_DIM,
        )

    def _roster(self, surface: pygame.Surface, snap: GameSnapshot, sel: MonsterHUD | None) -> None:
        widgets.panel(surface, R_ROSTER, title="ROSTER")
        self.mark("roster/panel", R_ROSTER, "panel", f"ROSTER {len(snap.monsters)}")
        if not snap.monsters:
            widgets.text(
                surface,
                "no monsters loaded",
                (R_ROSTER.x + 12, R_ROSTER.y + 32),
                size=12,
                color=Palette.PLACEHOLDER,
            )
            return
        y = R_ROSTER.y + 26
        for monster in snap.monsters:
            if y + ROSTER_ROW_HEIGHT > R_ROSTER.bottom:
                break
            row = pygame.Rect(R_ROSTER.x + 4, y, R_ROSTER.w - 8, ROSTER_ROW_HEIGHT - 2)
            chosen = sel is not None and monster.ptr == sel.ptr
            self.mark_monster("roster", row, "row", monster, chosen)
            if chosen:
                pygame.draw.rect(surface, Palette.PANEL_HI, row, border_radius=3)
                pygame.draw.rect(surface, Palette.SELECT, row, width=1, border_radius=3)
            widgets.text(
                surface,
                f"{monster.name[:14]:<14}  s{monster.slot}",
                (row.x + 8, row.y + 2),
                size=11,
                color=Palette.WARN if monster.big else Palette.TEXT,
                bold=True,
            )
            widgets.text(
                surface,
                f"{action_text(monster)[:22]}  hp {monster.health}",
                (row.x + 8, row.y + 16),
                size=10,
                color=Palette.TEXT_FAINT,
            )
            y += ROSTER_ROW_HEIGHT

    def _cells(self, surface: pygame.Surface, monster: MonsterHUD | None) -> None:
        widgets.panel(surface, R_CELLS, title="AI CELLS")
        self.mark("cells/panel", R_CELLS, "panel", "AI CELLS")
        if monster is None:
            return
        x, y = R_CELLS.x + 10, R_CELLS.y + 26
        summary = [
            ("move (main, sub)", state_text(monster)),
            ("animating", action_text(monster)),
            ("drawn", "yes" if monster.drawn else "no (out of view or paused)"),
        ]
        if not monster.big:
            summary.append(("herd", f"{len(monster.herd)} members"))
        y = int(
            widgets.kv_rows(
                surface, (x, y), summary, size=11, line_height=ROW_HEIGHT, key_width=LABEL_WIDTH
            )
        )
        pygame.draw.line(surface, Palette.PANEL_BORDER, (x, y + 2), (R_CELLS.right - 10, y + 2))
        y += 8
        rows = R_CELLS.bottom - 8 - y
        visible = max(1, rows // ROW_HEIGHT)
        self.scroll = min(self.scroll, max(0, len(monster.cells) - visible))
        for index, cell in enumerate(
            monster.cells[self.scroll : self.scroll + visible], self.scroll
        ):
            rect = pygame.Rect(x - 4, y, R_CELLS.w - 12, ROW_HEIGHT)
            self._mark_cell("cells", index, rect, cell)
            widgets.text(surface, cell_label(cell.field), (x, y), size=11, color=Palette.TEXT_DIM)
            widgets.text(surface, fmt_value(cell.field, cell.value), (x + LABEL_WIDTH, y), size=11)
            y += ROW_HEIGHT
        if len(monster.cells) > visible:
            widgets.text(
                surface,
                f"{self.scroll + 1}-{self.scroll + visible} of {len(monster.cells)}",
                (R_CELLS.right - 10, R_CELLS.y + 6),
                size=10,
                color=Palette.TEXT_FAINT,
                align="right",
            )

    def _species(
        self, surface: pygame.Surface, snap: GameSnapshot, monster: MonsterHUD | None
    ) -> None:
        widgets.panel(surface, R_SPECIES, title="SPECIES ROW")
        self.mark("species/panel", R_SPECIES, "panel", "SPECIES ROW")
        if monster is None:
            return
        x, y = R_SPECIES.x + 10, R_SPECIES.y + 26
        row = snap.species_rows.get(monster.species)
        if row is None:
            widgets.text(surface, "not read yet", (x, y), size=11, color=Palette.PLACEHOLDER)
            return
        widgets.text(
            surface,
            f"species 0x{row.species:02X} at 0x{row.address:08X}",
            (x, y),
            size=10,
            color=Palette.TEXT_FAINT,
        )
        y += ROW_HEIGHT
        for index, cell in enumerate(row.cells):
            if y + ROW_HEIGHT > R_SPECIES.bottom - 6:
                break
            rect = pygame.Rect(x - 4, y, R_SPECIES.w - 12, ROW_HEIGHT)
            self._mark_cell("species", index, rect, cell)
            widgets.text(surface, cell_label(cell.field), (x, y), size=11, color=Palette.TEXT_DIM)
            value = cell.value
            if isinstance(value, tuple) and len(value) > FLOATS_PER_LINE:
                for start in range(0, len(value), FLOATS_PER_LINE):
                    y += ROW_HEIGHT
                    part = value[start : start + FLOATS_PER_LINE]
                    widgets.text(surface, fmt_value(cell.field, part), (x + 12, y), size=10)
            else:
                text = fmt_value(cell.field, value)
                widgets.text(surface, text, (R_SPECIES.right - 10, y), size=11, align="right")
            y += ROW_HEIGHT

    def _mark_cell(self, panel: str, index: int, rect: pygame.Rect, cell: Cell) -> None:
        """A cell's row, with its field's doc for the hover tooltip and the driver."""
        field = cell.field
        value = fmt_value(field, cell.value)
        label = cell_label(field)
        self.mark(f"{panel}/cell.{index}", rect, "label", label, doc=field.doc, value=value)

    def _tooltip(self, surface: pygame.Surface) -> None:
        """The hovered cell's field doc from addresses.toml."""
        if self._mouse is None:
            return
        mouse_x, mouse_y = self._mouse
        hit = self.regions.at((mouse_x, mouse_y), clickable=False)
        if hit is None or hit.role != "label":
            return
        lines = textwrap.wrap(str(hit.state["doc"]), 64) or [""]
        label_font = font(11, False)
        pad, line_height = 6, 14
        width = max(label_font.size(line)[0] for line in lines) + 2 * pad
        tip = pygame.Rect(
            int(mouse_x) + 14, int(mouse_y) + 14, width, 2 * pad + line_height * len(lines)
        )
        if tip.right > CANVAS_WIDTH - 4:
            tip.right = int(mouse_x) - 6
        if tip.bottom > CANVAS_HEIGHT - 4:
            tip.bottom = int(mouse_y) - 6
        veil = pygame.Surface(tip.size, pygame.SRCALPHA)
        veil.fill((10, 14, 22, 235))
        surface.blit(veil, tip.topleft)
        pygame.draw.rect(surface, Palette.ACCENT, tip, width=1, border_radius=4)
        for line_index, line in enumerate(lines):
            widgets.text(
                surface, line, (tip.x + pad, tip.y + pad + line_index * line_height), size=11
            )
