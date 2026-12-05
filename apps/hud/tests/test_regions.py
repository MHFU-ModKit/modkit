# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every frame of the render matrix marks well-named, unique regions, and a click on each lands."""

import pygame
import pytest
from mhfu_hud.app import TABS
from mhfu_hud.edits import Edit, Kind
from mhfu_hud.regions import NAME, Regions
from mhfu_hud.state import Context

CONTEXTS = ["disconnected", "boot", "menu", "loading", "village", "camp", "quest"]


def frames(app, snaps, writer):
    """(label, snapshot) for the matrix test_render draws: contexts and tabs, forced layouts,
    the quest overlays, a staged edit and help."""
    writer.stage(Edit.for_species(Kind.SIZE, 0x4B))
    quest_layout = app.layouts[Context.QUEST]
    for name in CONTEXTS:
        for tab in TABS:
            app.tab = tab
            yield f"{name}/{tab}", snaps[name]
    app.tab = "live"
    for name in CONTEXTS:
        for key, forced in (
            (pygame.K_F3, "village"),
            (pygame.K_F4, "quest"),
            (pygame.K_F2, "auto"),
        ):
            app._handle_key(key, snaps[name], None)
            yield f"{name}/forced {forced}", snaps[name]
    for sub in quest_layout.DETAIL_SUBTABS:
        quest_layout.detail_open, quest_layout.detail_subtab = True, sub
        yield f"detail {sub}", snaps["quest"]
    quest_layout.detail_open = False
    quest_layout.bag_visible = False
    yield "no bag", snaps["quest"]
    quest_layout.bag_visible, quest_layout.calib_mode = True, True
    yield "calibration", snaps["quest"]
    app.show_help = True
    yield "help", snaps["quest"]


def test_every_region_is_named_and_unique(app, snaps, writer):
    count = 0
    for label, snap in frames(app, snaps, writer):
        app._render(snap)
        regions = app.regions()
        assert regions, label
        paths = [region.name for region in regions]
        assert len(paths) == len(set(paths)), (
            label,
            sorted(path for path in paths if paths.count(path) > 1),
        )
        for region in regions:
            tab, _, rest = region.name.partition("/")
            assert tab in TABS and NAME.match(rest), (label, region.name)
            assert region.label and region.role, (label, region.name)
            assert region.rect.w > 0 and region.rect.h > 0, (label, region.name)
        count += len(regions)
    assert count > 500


def test_a_click_lands_on_each_clickable_region(app, snaps, writer):
    """The window's click at a point `landing` gives (placed in window pixels and mapped back,
    as a posted mouse event is) is taken by that region; only a marker covered whole by
    another may have none."""
    clickable = covered = 0
    for label, snap in frames(app, snaps, writer):
        app._render(snap)
        layout = app._drawn
        for region in layout.regions if layout is not None else ():
            if not region.clickable:
                continue
            clickable += 1
            point = app.landing(f"{app.tab}/{region.name}")
            if point is None:
                covered += 1
                assert region.role == "marker", (label, region.name)
                continue
            pos = app._to_canvas(app.to_window(point))
            assert layout.regions.at(pos).name == region.name, (label, region.name)
            assert layout.handle_click(pos, snap), (label, region.name)
    assert clickable > 30 and covered < clickable // 5


def test_regions_unit():
    regions = Regions()
    back = regions.mark("a/panel", pygame.Rect(0, 0, 10, 10), "panel", "A")
    front = regions.mark("a/row.1", pygame.Rect(0, 0, 5, 5), "row", "one", clickable=True, n=1)
    assert regions.at((1, 1)) is front and regions.at((8, 8)) is None
    assert regions.at((8, 8), clickable=False) is back
    assert regions.get("a/row.1") is front and regions.get("a/none") is None
    assert [region.name for region in regions] == ["a/panel", "a/row.1"] and len(regions) == 2
    assert (front.panel, front.kind, front.state) == ("a", "row.1", {"n": 1})
    for bad in ("panel", "a/Panel", "a/b/c", "a/b."):
        with pytest.raises(ValueError, match="not <panel>"):
            regions.mark(bad, pygame.Rect(0, 0, 1, 1), "panel", "x")
    with pytest.raises(ValueError, match="role"):
        regions.mark("a/b", pygame.Rect(0, 0, 1, 1), "button", "x")
    regions.clear()
    assert len(regions) == 0


def test_a_click_selects_the_monster_under_it(app, snaps):
    quest = snaps["quest"]
    app._render(quest)
    layout = app.layouts[Context.QUEST]
    row = layout.regions.get("roster/monster.2")
    assert row is not None and layout.handle_click(row.rect.center, quest)
    assert layout.selected == 1
    app._render(quest)
    assert layout.regions.get("roster/monster.2").state["selected"]
    assert not layout.handle_click((1, 1), quest)  # nothing clickable there


def test_ai_mod_roster_and_tooltip(app, snaps):
    quest = snaps["quest"]
    app.tab = "ai_mod"
    app._render(quest)
    row = app.ai_mod.regions.get("roster/monster.2")
    assert app.ai_mod.handle_click(row.rect.center, quest)
    assert app.ai_mod.sel_ptr == quest.monsters[1].ptr
    app._render(quest)
    cell = app.ai_mod.regions.get("cells/cell.0")
    app.ai_mod.handle_motion(cell.rect.center, quest)
    app._render(quest)
    assert cell.state["doc"]


def test_quest_prep_rows_and_switch(app, writer, snaps):
    quest = snaps["quest"]
    app.tab = "quest_prep"
    prep = app.quest_prep
    for _ in range(3):
        prep.handle_key(pygame.K_PAGEDOWN, quest)  # the picker scrolls to the Tigrex
    app._render(quest)
    tigrex = next(region for region in prep.regions if region.state.get("species") == 0x4B)
    assert tigrex.name == "picker/species.75" and prep.handle_click(tigrex.rect.center, quest)
    assert prep.selected_species == tigrex.state["index"]
    writer.stage(Edit.for_species(Kind.SIZE, 0x4B))
    app._render(quest)
    edit = prep.regions.get("edits/edit.0")
    assert prep.handle_click(edit.rect.center, quest) and prep.zone == "edits"
    switch = prep.regions.get("header/writing")
    assert switch.state["on"] and prep.handle_click(switch.rect.center, quest)
    assert not writer.status.enabled
    app._render(quest)
    assert not prep.regions.get("header/writing").state["on"]


def test_read_only_has_no_switch(app_ro, snaps):
    app_ro.tab = "quest_prep"
    app_ro._render(snaps["quest"])
    assert app_ro.quest_prep.regions.get("header/writing") is None
    assert not app_ro.quest_prep.activate(
        Regions().mark("header/writing", pygame.Rect(0, 0, 1, 1), "switch", "x"), snaps["quest"]
    )
