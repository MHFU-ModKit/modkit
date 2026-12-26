# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Pytest fixtures over `testing`, imported by name into the conftests that use them."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu.files import Extracted
from mhfu.memory import Live
from mhp_formats.fu.stage import Stage
from ppsspp_debug import Client
from ppsspp_debug.testing import ThreadedFake

from mhfu_map_edit import testing
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.scene import MapScene, open_stage

__all__ = [
    "assets",
    "atlas",
    "bare",
    "camp",
    "game",
    "isolated_state_home",
    "ppsspp",
    "scene",
    "section_file",
    "small_game",
    "stage_file",
    "synth",
]


@pytest.fixture(autouse=True)
def isolated_state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A push's undo goes to the test's folder, never the user's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture
def game(tmp_path: Path) -> Extracted:
    """An extraction holding st139 and st098, both the synthetic section."""
    section = testing.section_stage_bytes()
    return testing.write_extraction(
        tmp_path,
        {testing.SECTION_STAGE: section, testing.SECTION_OTHER_STAGE: section},
        testing.SECTION_SURFACES,
        testing.SECTION_WALL_CLASSES,
    )


@pytest.fixture
def section_file(game: Extracted) -> StageFile:
    """The synthetic section, st139, as a file."""
    return StageFile.read(game, testing.SECTION_STAGE)


@pytest.fixture
def atlas(game: Extracted) -> Atlas:
    """The atlas over the synthetic section."""
    return Atlas(game, [(testing.SECTION_STAGE, testing.SECTION_OTHER_STAGE)])


@pytest.fixture
def scene(game: Extracted) -> MapScene:
    """The synthetic section as a scene."""
    return testing.section_scene(game)


@pytest.fixture(scope="module")
def camp(shipped: Extracted) -> MapScene:
    """The shipped snow camp as a scene."""
    return open_stage(shipped, testing.SECTION_OTHER_STAGE)


@pytest.fixture
def synth() -> SimpleNamespace:
    """The section's constants and builders."""
    return testing.section_namespace()


@pytest.fixture
def small_game(tmp_path: Path) -> Extracted:
    """An extraction holding st001 and st002 (whose bank differs in colour)."""
    return testing.write_extraction(
        tmp_path, {1: testing.small_stage_bytes(0), 2: testing.small_stage_bytes(40)}
    )


@pytest.fixture
def stage_file(small_game: Extracted) -> StageFile:
    """The small stage st001."""
    return StageFile.read(small_game, 1)


@pytest.fixture
def bare() -> StageFile:
    """st001 without props, as five retail stages ship."""
    stage = Stage.from_bytes(testing.small_stage_bytes())
    stage.props = b""
    return StageFile(1, stage.to_bytes())


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    """An edit list's folder of OBJ files."""
    return testing.write_obj_assets(tmp_path / "doc")


@pytest.fixture
def ppsspp(stage_file: StageFile) -> Iterator[tuple[ThreadedFake, Client, Live]]:
    """A fake game with the small stage loaded, its client and live memory."""
    with testing.running_game(stage_file) as running:
        yield running
