# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A synthetic stage, small enough to reason about, for the data-free tests."""

from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.testing import small_stage_bytes, write_extraction, write_obj_assets
from mhp_formats.fu.stage import Stage


@pytest.fixture
def game(tmp_path: Path) -> Extracted:
    """An extraction holding st001 and st002 (whose bank differs in colour)."""
    return write_extraction(tmp_path, {1: small_stage_bytes(0), 2: small_stage_bytes(40)})


@pytest.fixture
def stage_file(game: Extracted) -> StageFile:
    return StageFile.read(game, 1)


@pytest.fixture
def bare() -> StageFile:
    """st001 without props, as five retail stages ship."""
    stage = Stage.from_bytes(small_stage_bytes())
    stage.props = b""
    return StageFile(1, stage.to_bytes())


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    return write_obj_assets(tmp_path / "doc")
