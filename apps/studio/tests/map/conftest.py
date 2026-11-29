# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu import fixtures as mhfu_fixtures
from mhfu_map_edit.fixtures import assets as assets
from mhfu_map_edit.fixtures import atlas as atlas
from mhfu_map_edit.fixtures import camp as camp
from mhfu_map_edit.fixtures import game as game
from mhfu_map_edit.fixtures import isolated_state_home as isolated_state_home
from mhfu_map_edit.fixtures import ppsspp as ppsspp
from mhfu_map_edit.fixtures import scene as scene
from mhfu_map_edit.fixtures import small_game as small_game
from mhfu_map_edit.fixtures import stage_file as stage_file
from mhfu_map_edit.fixtures import synth as synth

shipped = mhfu_fixtures.game


@pytest.fixture
def doc_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "doc"
    folder.mkdir()
    return folder
