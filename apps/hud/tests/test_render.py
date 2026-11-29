# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every tab, context, overlay and sub-page draws from a synthetic snapshot."""

import pygame
import pytest
from mhfu_hud.app import TAB_AI_MOD, TAB_LIVE, TABS
from mhfu_hud.edits import Edit, Kind
from mhfu_hud.panels import section_text
from mhfu_hud.state import Context
from mhfu_hud.theme import CANVAS_WIDTH, STATUS_HEIGHT, Palette

CONTEXTS = ["disconnected", "boot", "menu", "loading", "village", "camp", "quest"]


def warn_in_status_row(app) -> bool:
    return any(
        app.canvas.get_at((x, y))[:3] == Palette.WARN
        for x in range(CANVAS_WIDTH // 2, CANVAS_WIDTH)
        for y in range(STATUS_HEIGHT)
    )


@pytest.mark.parametrize("name", CONTEXTS)
def test_tabs(app, reader, snaps, name, tmp_path):
    reader.snapshot = snaps[name]
    paths = app.shoot(tmp_path / name)
    assert [path.stem for path in paths] == list(TABS)
    for path in paths:
        assert pygame.image.load(str(path)).get_size() == app.canvas.get_size()


@pytest.mark.parametrize("name", CONTEXTS)
def test_forced(app, snaps, name):
    for key in (pygame.K_F3, pygame.K_F4, pygame.K_F2):
        app._handle_key(key, snaps[name], None)
        app._render(snaps[name])


def test_overlays(app, snaps):
    quest = snaps["quest"]
    quest_layout = app.layouts[Context.QUEST]
    app.tab = TAB_LIVE
    for sub in quest_layout.DETAIL_SUBTABS:
        quest_layout.detail_open, quest_layout.detail_subtab = True, sub
        app._render(quest)
    quest_layout.detail_open = False
    for bag in (True, False):
        quest_layout.bag_visible = bag
        app._render(quest)
    quest_layout.calib_mode = True
    app._render(quest)
    app.show_help = True
    app._render(quest)


def test_ai_mod(app, snaps):
    quest = snaps["quest"]
    app.tab = TAB_AI_MOD
    for key in (pygame.K_DOWN, pygame.K_PAGEDOWN, pygame.K_RIGHTBRACKET, pygame.K_HOME):
        assert app.ai_mod.handle_key(key, quest)
    app.ai_mod.handle_motion((300, 160), quest)  # over a cell: its doc as a tooltip
    app._render(quest)


def test_calibration_keys(app, reader, snaps):
    quest = snaps["quest"]
    quest_layout = app.layouts[Context.QUEST]
    quest_layout.calib_mode = True
    for key in (pygame.K_3, pygame.K_0, pygame.K_EQUALS, pygame.K_COMMA, pygame.K_t, pygame.K_f):
        assert quest_layout.handle_key(key, quest)
    assert reader.sections == [3, None]


def test_badge(app, writer, snaps):
    app._render(snaps["quest"])
    assert not warn_in_status_row(app)
    writer.stage(Edit.for_species(Kind.SIZE, 0x4B))
    app._render(snaps["quest"])
    assert warn_in_status_row(app)
    writer.toggle()
    app._render(snaps["quest"])
    assert not warn_in_status_row(app)


def test_section_text(snaps):
    assert [section_text(snaps[name]) for name in ("quest", "camp", "disconnected")] == [
        "1",
        "camp",
        "?",
    ]
