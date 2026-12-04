# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The pygame window: main loop, tab and layout switching, letterboxed scaling.

Layouts draw on a fixed body (CANVAS_W x CANVAS_H) under a status row; the window scales both to
fit and never shrinks below them.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pygame

from . import panels, widgets
from .assets import AssetLibrary
from .calibration import Calibration
from .layouts import AIModLayout, QuestLayout, QuestPrepLayout, VillageLayout
from .layouts.base import Layout, Reader, Writer
from .reader import QUEST_MAP
from .regions import Region
from .state import Context, GameSnapshot
from .theme import CANVAS_HEIGHT, CANVAS_WIDTH, STATUS_HEIGHT, Palette, font

WINDOW_TITLE = "MHFU Live HUD"
GAMEPLAY = {Context.VILLAGE, Context.QUEST}

# LIVE follows the game context, QUEST_PREP stages spawn edits, AI_MOD inspects the AI cells
TAB_LIVE = "live"
TAB_QUEST_PREP = "quest_prep"
TAB_AI_MOD = "ai_mod"
TABS = (TAB_LIVE, TAB_QUEST_PREP, TAB_AI_MOD)

_HELP = [
    ("F1", "toggle this help"),
    ("F2 / F3 / F4", "layout: auto / force village / force quest"),
    ("F11", "toggle fullscreen"),
    ("ESC", "close overlay, or quit"),
    ("TAB", "cycle tabs LIVE -> QUEST-PREP -> AI-MOD"),
    ("", ""),
    ("B", "toggle bag panel (quest)"),
    ("] / [", "select next / previous monster (quest)"),
    ("ENTER", "open / close monster detail page"),
    ("TAB", "in monster detail: cycle STATS -> AI"),
    ("M", "cycle map image (quest)"),
    ("", ""),
    ("arrows", "navigate quest-prep panels + rows"),
    ("+ / -", "adjust selected staged edit"),
    ("T", "staged edit kind: size / species / HP"),
    ("ENTER", "stage / toggle edit"),
    ("X / DEL", "remove staged edit"),
    ("M", "master switch for writing the edits"),
    ("", ""),
    ("] / [", "AI-MOD: next / previous monster"),
    ("up / down", "AI-MOD: scroll the cells"),
    ("", ""),
    ("C", "toggle calibration mode"),
    ("+  /  -", "calib: map scale"),
    (",  /  .", "calib: map rotation"),
    ("T", "calib: player-centered / fixed mode"),
    ("arrows", "calib: nudge map origin or village marker"),
    ("S", "calib: save calibration.json"),
]


class HUDApp:
    def __init__(
        self,
        reader: Reader,
        calib: Calibration | None = None,
        *,
        writer: Writer | None = None,
        assets: Path | None = None,
        fullscreen: bool = False,
    ) -> None:
        """`writer` None is `--read-only`: QUEST_PREP's edits are off."""
        self.reader = reader
        self.writer = writer
        # not pygame.init(): its joystick subsystem races PPSSPP for the gamepad on macOS
        pygame.display.init()
        pygame.font.init()
        pygame.display.set_caption(WINDOW_TITLE)
        self._windowed_size = (CANVAS_WIDTH, STATUS_HEIGHT + CANVAS_HEIGHT)
        self.fullscreen = fullscreen
        self.screen = self._make_window(self._windowed_size, fullscreen)
        self.canvas = pygame.Surface((CANVAS_WIDTH, STATUS_HEIGHT + CANVAS_HEIGHT)).convert()
        self.body = self.canvas.subsurface((0, STATUS_HEIGHT, CANVAS_WIDTH, CANVAS_HEIGHT))
        """What the layouts draw on."""
        self.clock = pygame.time.Clock()
        self.assets = AssetLibrary(assets)
        self.calib = calib or Calibration()
        self._build_layouts()
        self.forced: Context | None = None
        self.tab = TAB_LIVE
        self._tab_user_pinned = False
        self._last_quest_prep_eligible = False
        self.show_help = False
        self.running = True
        self._blit_off = (0, 0)
        self._blit_scale = 1.0
        self.failures: list[str] = []
        """Frames that raised, when `run` was told to go on (`hud --agent`)."""
        self._drawn: Layout | None = None
        self._chrome: list[Region] = []

    def _build_layouts(self) -> None:
        self.layouts: dict[Context, Layout] = {
            Context.VILLAGE: VillageLayout(self.assets, self.calib),
            Context.QUEST: QuestLayout(self.assets, self.calib, reader=self.reader),
        }
        self.quest_prep = QuestPrepLayout(self.assets, self.calib, writer=self.writer)
        self.ai_mod = AIModLayout(self.assets, self.calib)

    def reset(self) -> None:
        """The window as at start: LIVE, fresh layouts, nothing staged, help closed."""
        self._build_layouts()
        self.forced, self.tab, self._tab_user_pinned = None, TAB_LIVE, False
        self.show_help = False
        while self.writer is not None and self.writer.status.staged:
            self.writer.change(0, None)

    # --- window ---

    def _make_window(self, size: tuple[int, int], fullscreen: bool) -> pygame.Surface:
        if fullscreen:
            return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        width, height = max(CANVAS_WIDTH, size[0]), max(STATUS_HEIGHT + CANVAS_HEIGHT, size[1])
        return pygame.display.set_mode((width, height), pygame.RESIZABLE)

    def _toggle_fullscreen(self) -> None:
        self.fullscreen = not self.fullscreen
        self.screen = self._make_window(self._windowed_size, self.fullscreen)

    # --- loop ---

    def run(self, before_frame: Callable[[], None] | None = None, keep_going: bool = False) -> None:
        """Frames until `running` ends; `before_frame` runs first in each (the driver's
        queue). With `keep_going` a frame that raises is recorded in `failures`, not fatal."""
        while self.running:
            try:
                if before_frame is not None:
                    before_frame()
                snap = self.reader.snapshot
                self._absorb(snap)
                self._handle_events(snap)
                self._render(snap)
            except Exception:
                if not keep_going:
                    raise
                self.failures.append(traceback.format_exc().splitlines()[-1])
            self.clock.tick(60)

    def shoot(self, out: Path) -> list[Path]:
        """Render every tab once to `out/<tab>.png`."""
        out.mkdir(parents=True, exist_ok=True)
        snap = self.reader.snapshot
        paths = []
        for tab in TABS:
            self.tab = tab
            self._render(snap)
            path = out / f"{tab}.png"
            pygame.image.save(self.canvas, str(path))
            paths.append(path)
        return paths

    def _absorb(self, snap: GameSnapshot) -> None:
        """Keep the area_index pairs the reader learnt in the user's calibration."""
        if snap.learnt_sections and self.calib.learn(QUEST_MAP, snap.learnt_sections):
            self.calib.save()

    def _context(self, snap: GameSnapshot) -> Context:
        return self.forced if self.forced is not None else snap.context

    def _handle_events(self, snap: GameSnapshot) -> None:
        self._maybe_auto_switch_tab(snap)
        layout = self._active_layout(snap)
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
            elif event.type == pygame.VIDEORESIZE and not self.fullscreen:
                self._windowed_size = (event.w, event.h)
                self.screen = self._make_window(self._windowed_size, False)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if layout is not None:
                    layout.handle_click(self._to_canvas(event.pos), snap)
            elif event.type == pygame.MOUSEMOTION:
                if layout is not None:
                    layout.handle_motion(self._to_canvas(event.pos), snap)
            elif event.type == pygame.KEYDOWN:
                self._handle_key(event.key, snap, layout)

    def _quest_prep_eligible(self, snap: GameSnapshot) -> bool:
        """Outside a quest with an area index set: the engine prefetches the next quest's."""
        return snap.context != Context.QUEST and snap.area_index not in (0, -1)

    def _maybe_auto_switch_tab(self, snap: GameSnapshot) -> None:
        """Flip to QUEST_PREP when a quest is queued and back when it lapses, unless the user
        picked a tab; entering the quest clears that pick."""
        eligible = self._quest_prep_eligible(snap)
        if snap.context == Context.QUEST:
            self._tab_user_pinned = False
        if not self._tab_user_pinned:
            if eligible and not self._last_quest_prep_eligible:
                self.tab = TAB_QUEST_PREP
            elif not eligible and self._last_quest_prep_eligible:
                self.tab = TAB_LIVE
        self._last_quest_prep_eligible = eligible

    def _active_layout(self, snap: GameSnapshot) -> Layout | None:
        """The layout that takes keys and clicks: the tab's, or LIVE's for the context."""
        if self.tab == TAB_AI_MOD:
            return self.ai_mod
        if self.tab == TAB_QUEST_PREP:
            return self.quest_prep
        return self.layouts.get(self._context(snap))

    def _handle_key(self, key: int, snap: GameSnapshot, layout: Layout | None) -> None:
        if key == pygame.K_F1:
            self.show_help = not self.show_help
        elif key == pygame.K_F2:
            self.forced = None
        elif key == pygame.K_F3:
            self.forced = Context.VILLAGE
        elif key == pygame.K_F4:
            self.forced = Context.QUEST
        elif key == pygame.K_F11:
            self._toggle_fullscreen()
        elif self.show_help and key == pygame.K_ESCAPE:
            self.show_help = False
        # the layout sees TAB first: the quest detail page cycles its sub-pages with it
        elif layout is not None and layout.handle_key(key, snap):
            return
        elif key == pygame.K_TAB:
            tab_index = TABS.index(self.tab) if self.tab in TABS else 0
            self.tab = TABS[(tab_index + 1) % len(TABS)]
            self._tab_user_pinned = True
        elif key == pygame.K_ESCAPE:
            self.running = False

    # --- render ---

    def _render(self, snap: GameSnapshot) -> None:
        ctx = self._context(snap)
        self._drawn = None
        if self.tab == TAB_AI_MOD:
            self._drawn = self.ai_mod
        elif self.tab == TAB_QUEST_PREP:
            self._drawn = self.quest_prep
        else:
            layout = self.layouts.get(ctx)
            if layout is not None and (
                self.forced is not None or (snap.connected and ctx in GAMEPLAY)
            ):
                self._drawn = layout
        if self._drawn is not None:
            self._drawn.render(self.body, snap)
        else:
            panels.draw_status_screen(self.body, snap)
        self._status_row(snap, ctx)
        if self.show_help:
            self._draw_help()
        self._chrome = self._mark_chrome(snap, ctx)
        self._present()

    def _mark_chrome(self, snap: GameSnapshot, ctx: Context) -> list[Region]:
        """The regions the window itself draws, in canvas coordinates."""
        row = pygame.Rect(0, 0, CANVAS_WIDTH, STATUS_HEIGHT)
        chrome = [
            Region(
                "status/row",
                row,
                "panel",
                f"{ctx.value} {self.tab}",
                state={
                    "connected": snap.connected,
                    "forced": self.forced is not None,
                    "writing": bool(self.writer and self.writer.status.active),
                },
            )
        ]
        if self._drawn is None:
            body = self.body.get_rect().move(0, STATUS_HEIGHT)
            chrome.append(Region("screen/panel", body, "panel", snap.status_text))
        if self.show_help:
            box = pygame.Rect(CANVAS_WIDTH // 2 - 300, STATUS_HEIGHT + 40, 600, 464)
            chrome.append(Region("help/page", box, "page", "CONTROLS"))
        return chrome

    def regions(self) -> list[Region]:
        """What the last frame drew that can be addressed, named `<tab>/<panel>/<kind>` and
        placed on the canvas; the window's own regions (`status`, `screen`, `help`) too."""
        out = [replace(region, name=f"{self.tab}/{region.name}") for region in self._chrome]
        if self._drawn is not None:
            for region in self._drawn.regions:
                out.append(
                    replace(
                        region,
                        name=f"{self.tab}/{region.name}",
                        rect=region.rect.move(0, STATUS_HEIGHT),
                    )
                )
        return out

    def _status_row(self, snap: GameSnapshot, ctx: Context) -> None:
        """Connection, context, tab and rates; a badge while edits would be written."""
        self.canvas.fill(Palette.BACKGROUND, (0, 0, CANVAS_WIDTH, STATUS_HEIGHT))
        mid = STATUS_HEIGHT // 2
        pygame.draw.circle(self.canvas, Palette.OK if snap.connected else Palette.ERR, (14, mid), 5)
        tab = {TAB_AI_MOD: "[AI-MOD]", TAB_QUEST_PREP: "[PREP]"}.get(self.tab, "[LIVE]")
        parts = [ctx.value.upper(), tab]
        if self.forced is not None:
            parts.append("[FORCED]")
        parts += [f"{self.clock.get_fps():.0f}fps", f"poll {snap.poll_latency_ms:.0f}ms"]
        widgets.text(
            self.canvas, "  ·  ".join(parts), (26, mid - 8), size=12, color=Palette.TEXT_DIM
        )
        help_at = (CANVAS_WIDTH - 10, mid - 8)
        right = widgets.text(self.canvas, "F1 help", help_at, 12, Palette.TEXT_DIM, align="right")
        status = self.writer.status if self.writer else None
        if status is not None and status.active:
            enabled_count = sum(1 for staged_edit in status.staged if staged_edit.edit.enabled)
            label = f"WRITES ON · {enabled_count} edit{'s' * (enabled_count != 1)}"
            width, height = font(12, True).size(label)
            badge = pygame.Rect(0, 1, width + 12, STATUS_HEIGHT - 2)
            badge.right = right.x - 14
            pygame.draw.rect(self.canvas, Palette.WARN, badge, border_radius=4)
            position = (badge.centerx, badge.y + (badge.h - height) // 2)
            widgets.text(
                self.canvas,
                label,
                position,
                12,
                Palette.BACKGROUND,
                bold=True,
                align="center",
                shadow=False,
            )

    def _draw_help(self) -> None:
        veil = pygame.Surface((CANVAS_WIDTH, CANVAS_HEIGHT), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 200))
        self.body.blit(veil, (0, 0))
        box = pygame.Rect(CANVAS_WIDTH // 2 - 300, 40, 600, 464)
        widgets.panel(self.body, box, fill=Palette.PANEL_HI, border=Palette.ACCENT)
        widgets.text(
            self.body,
            "MHFU LIVE HUD — CONTROLS",
            (box.x + 20, box.y + 16),
            size=18,
            color=Palette.ACCENT,
            bold=True,
        )
        y = box.y + 48
        for keys, desc in _HELP:
            if keys:
                widgets.text(
                    self.body, keys, (box.x + 24, y), size=13, color=Palette.SELECT, bold=True
                )
                widgets.text(self.body, desc, (box.x + 180, y), size=13, color=Palette.TEXT)
            y += 14 if keys else 6
        widgets.text(
            self.body,
            "only QUEST-PREP's staged edits write game memory (none with --read-only)",
            (box.x + 20, box.bottom - 24),
            size=11,
            color=Palette.TEXT_FAINT,
        )

    def _present(self) -> None:
        window_width, window_height = self.screen.get_size()
        canvas_width, canvas_height = self.canvas.get_size()
        self._blit_scale = min(window_width / canvas_width, window_height / canvas_height)
        scaled_width, scaled_height = (
            int(canvas_width * self._blit_scale),
            int(canvas_height * self._blit_scale),
        )
        self._blit_off = ((window_width - scaled_width) // 2, (window_height - scaled_height) // 2)
        self.screen.fill((0, 0, 0))
        self.screen.blit(
            pygame.transform.smoothscale(self.canvas, (scaled_width, scaled_height)), self._blit_off
        )
        pygame.display.flip()

    def landing(self, path: str) -> tuple[int, int] | None:
        """A canvas point where a click lands on the clickable region `path` (see `regions`),
        else None: nothing there, or another region covers it."""
        _, _, name = path.partition("/")
        if self._drawn is None or (region := self._drawn.regions.get(name)) is None:
            return None
        point = self._drawn.regions.landing(region)
        return None if point is None else (point[0], point[1] + STATUS_HEIGHT)

    def to_window(self, point: tuple[float, float]) -> tuple[int, int]:
        """A canvas point in window pixels: `_to_canvas` undone, for input posted as events."""
        offset_x, offset_y = self._blit_off
        scale = self._blit_scale or 1.0
        return round(offset_x + point[0] * scale), round(offset_y + point[1] * scale)

    def _to_canvas(self, pos: tuple[int, int]) -> tuple[float, float]:
        """A window position in the layouts' coordinates."""
        offset_x, offset_y = self._blit_off
        scale = self._blit_scale or 1.0
        return (pos[0] - offset_x) / scale, (pos[1] - offset_y) / scale - STATUS_HEIGHT
