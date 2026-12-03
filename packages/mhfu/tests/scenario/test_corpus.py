# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu.scenario import dumps, load

FILES = sorted((Path(__file__).resolve().parents[4] / "scenarios").glob("*.toml"))


def test_there_are_files():
    assert FILES


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_file_loads_and_is_in_normal_form(path):
    assert dumps(load(path)) == path.read_text(encoding="utf-8")
