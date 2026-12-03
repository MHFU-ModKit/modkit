# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu.files import Extracted
from mhfu.stage import StageOverlay, row_name, stage_name, stage_title
from mhfu_map_edit import testing
from mhfu_map_edit.atlas import ORPHAN_STAGES, PLACEHOLDER, Atlas
from mhp_formats.fu.stage import Stage


def test_synthetic(atlas: Atlas, game: Extracted):
    assert atlas.village.stages == [139, 98] and atlas.village.entry is not None
    assert atlas.section(98) is not None and atlas.section(98).slot == 1
    assert atlas.rows_of(98) == [(0, 1)] and atlas.section(98, row=3) is None
    assert atlas.arrivals(139) == []  # no overlays in the synthetic game
    assert atlas.twins() == {139: [98], 98: [139]}
    assert "row  0  Pokke village & town" in atlas.describe(0)


def test_rows(shipped: Extracted):
    atlas = Atlas(shipped)
    assert len(atlas.rows) == 32 and len(atlas.live_rows()) == 30
    assert atlas.village.stages == [66, 139, 13, 46, 85, 17]
    assert atlas.row(11).stages == [98, 92, 93, 94, 95, 96, 97, 99, 100, 6]
    assert atlas.row(21).stages == [107, 101, 102, 103, 104, 105, 106, 108, 109, 15]
    assert atlas.row(24).sections == [] and atlas.row(25).sections == []
    entry = atlas.row(11).entry
    assert entry is not None and entry.stage == 98 and entry.is_entry
    assert (atlas.row(11).slot_of(99), atlas.row(11).slot_of(107)) == (7, None)
    s99, s17 = atlas.section(99), atlas.section(17)
    assert s99 is not None and s99.name == "Snowy area 1" and s17 is not None and not s17.present
    assert atlas.rows_of(139) == [(0, 1)]
    orphans = atlas.unreferenced()
    assert len(orphans) == 23 and set(ORPHAN_STAGES) <= set(orphans) and 98 not in orphans
    (frm, arrival), *_ = atlas.arrivals(98)
    assert frm == 99 and arrival.target == 98
    twins = atlas.twins()
    assert 107 in twins[98] and 98 in twins[107] and 66 in twins[139] and 99 not in twins[98]


def stage_game(tmp_path: Path) -> Extracted:
    section = testing.section_stage_bytes()
    small = testing.small_stage_bytes()
    stub = Stage().to_bytes()
    assert len(stub) <= PLACEHOLDER < len(section)
    return testing.write_extraction(
        tmp_path, {139: section, 98: section, 5: stub, 6: small, 7: section}
    )


def test_rows_and_sections(tmp_path: Path):
    atlas = Atlas(stage_game(tmp_path), [(139, 98), (), (5, 7), (7,)])
    assert [row.index for row in atlas.rows] == [0, 1, 2, 3]
    assert [row.name for row in atlas.rows] == [row_name(index) for index in range(4)]
    assert [row.index for row in atlas.live_rows()] == [0, 2, 3] and atlas.row(2).entry.stage == 5
    assert atlas.row(1).entry is None and atlas.row(1).stages == []
    section = atlas.section(98)
    assert (section.stage, section.slot, section.row, section.name) == (98, 1, 0, stage_name(98))
    assert (section.is_entry, section.present) == (False, True)
    assert section.size == atlas.size(98) > PLACEHOLDER
    first, stub = atlas.row(0).entry, atlas.section(5)
    assert first.is_entry and first.present and stub.is_entry and not stub.present
    assert stub.size == atlas.size(5) and 0 < stub.size <= PLACEHOLDER
    assert atlas.section(6) is None and atlas.size(6) > 0 and atlas.size(1) == 0
    assert atlas.rows_of(7) == [(2, 1), (3, 0)] and atlas.rows_of(8) == []
    assert atlas.section(7).row == 2 and atlas.section(7, row=3).row == 3
    assert atlas.section(7, row=1) is None and atlas.row(2).slot_of(7) == 1
    assert atlas.row(2).slot_of(139) is None and atlas.row(2).stages == [5, 7]
    assert atlas.rows_of(7) is not atlas._by_stage[7]


def test_unreferenced_files(tmp_path: Path):
    atlas = Atlas(stage_game(tmp_path), [(139, 98), (5,)])
    assert atlas.unreferenced() == [6, 7]
    assert Atlas(stage_game(tmp_path / "other"), [(139, 98, 5, 6, 7)]).unreferenced() == []


def test_twins_pair_by_content(tmp_path: Path):
    atlas = Atlas(stage_game(tmp_path), [(139, 98, 5), (6, 7)])
    assert atlas.twins() == {139: [98, 7], 98: [139, 7], 7: [139, 98], 6: []}
    assert Atlas(stage_game(tmp_path / "again"), [(139, 98, 8)]).twins() == {139: [98], 98: [139]}


def test_arrivals_from_overlays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    atlas = Atlas(stage_game(tmp_path), [(139, 98, 5, 7), (98, 7)])

    def exit_to(target: int):
        return SimpleNamespace(target=target)

    overlays = {
        139: SimpleNamespace(exits=lambda: [exit_to(98), exit_to(7), exit_to(98)]),
        98: SimpleNamespace(exits=lambda: [exit_to(139)]),
        5: SimpleNamespace(exits=lambda: [exit_to(98)]),
        7: None,
    }
    asked: list[int] = []

    def overlay(stage: int):
        asked.append(stage)
        return overlays[stage]

    monkeypatch.setattr(atlas, "overlay", overlay)
    found = [(source, item.target) for source, item in atlas.arrivals(98)]
    assert found == [(139, 98), (139, 98)]  # 5 is a placeholder; 7 has no overlay
    assert sorted(asked) == [7, 139]  # each other section once, though two rows name 98
    asked.clear()
    assert atlas.arrivals(5) == [] and atlas.arrivals(1000) == [] and 5 not in asked


def test_overlay_cached_forgiving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    atlas = Atlas(stage_game(tmp_path), [(139, 98)])
    reads: list[int] = []

    def read(game, stage: int):
        reads.append(stage)
        if stage == 98:
            raise ValueError("no code")
        if stage == 139:
            raise OSError("missing")
        return "overlay"

    monkeypatch.setattr(StageOverlay, "read", staticmethod(read))
    assert atlas.overlay(98) is None and atlas.overlay(98) is None and atlas.overlay(139) is None
    assert reads == [98, 139]
    monkeypatch.setattr(StageOverlay, "read", staticmethod(lambda game, stage: "overlay"))
    assert atlas.overlay(7) == "overlay" and atlas.overlay(98) is None


def test_describe_formats_every_row(tmp_path: Path):
    atlas = Atlas(stage_game(tmp_path), [(139, 98), (), (5, 7)])
    lines = atlas.describe().splitlines()
    assert lines == [
        f"row  0  {row_name(0):<28} 2 sections",
        f"   [ 0] {stage_title(139):<33} entry ",
        f"   [ 1] {stage_title(98):<33}       ",
        f"row  2  {row_name(2):<28} 2 sections",
        f"   [ 0] {stage_title(5):<33} entry (placeholder)",
        f"   [ 1] {stage_title(7):<33}       ",
    ]
    assert atlas.describe(2).splitlines() == lines[3:]
    assert atlas.describe(1) == f"row  1  {row_name(1):<28} 0 sections"
