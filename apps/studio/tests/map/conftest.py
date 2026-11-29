# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The synthetic section for the data-free tests, and the shipped stages for the data ones."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu.files import Extracted
from mhfu_map_edit import testing
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.scene import MapScene, open_stage


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A push's undo goes to the test's folder, never the user's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture
def game(tmp_path: Path) -> Extracted:
    """An extraction holding st139 and st098, both the synthetic section."""
    section = testing.section_stage_bytes()
    return testing.write_extraction(
        tmp_path, {testing.SECTION_STAGE: section, testing.SECTION_OTHER_STAGE: section}
    )


@pytest.fixture
def atlas(game: Extracted) -> Atlas:
    return Atlas(game, [(testing.SECTION_STAGE, testing.SECTION_OTHER_STAGE)])


@pytest.fixture
def scene(game: Extracted) -> MapScene:
    return testing.section_scene(game)


@pytest.fixture
def doc_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "doc"
    folder.mkdir()
    return folder


@pytest.fixture(scope="module")
def shipped(mhfu_data: Path) -> Extracted:
    return Extracted.find(mhfu_data)


@pytest.fixture(scope="module")
def camp(shipped: Extracted) -> MapScene:
    return open_stage(shipped, testing.SECTION_OTHER_STAGE)


@pytest.fixture
def synth() -> SimpleNamespace:
    return testing.section_namespace()
