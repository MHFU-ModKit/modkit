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


@pytest.fixture(scope="module")
def shipped(mhfu_data: Path) -> Extracted:
    return Extracted.find(mhfu_data)


@pytest.fixture(scope="module")
def camp(shipped: Extracted) -> MapScene:
    return open_stage(shipped, testing.SECTION_OTHER_STAGE)


@pytest.fixture
def synth() -> SimpleNamespace:
    return testing.section_namespace()
