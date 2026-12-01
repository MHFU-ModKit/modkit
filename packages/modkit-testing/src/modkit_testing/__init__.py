# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Pytest plugin with the fixtures every modkit package's tests share."""

import os
from pathlib import Path

import pytest
from hypothesis import settings

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "dev"

# ci: few examples and no database; dev: local runs; deep: before a release
settings.register_profile("ci", max_examples=50, deadline=500, database=None)
settings.register_profile("dev", max_examples=100, deadline=500)
settings.register_profile("deep", max_examples=2000, deadline=None)


def pytest_configure(config: pytest.Config) -> None:
    """Loads the profile HYPOTHESIS_PROFILE names, unless `--hypothesis-profile` gave one."""
    if config.getoption("hypothesis_profile", None) is None:
        settings.load_profile(os.environ.get(PROFILE_VARIABLE, DEFAULT_PROFILE))


def _game_data(var: str) -> Path:
    value = os.environ.get(var)
    if not value:
        pytest.skip(f"{var} is not set")
    path = Path(value).expanduser()
    if not path.is_dir():
        pytest.fail(f"{var}={value} is not a directory")
    return path


@pytest.fixture(scope="session")
def mhfu_data() -> Path:
    """Directory of extracted MHFU (ULES01213) DATA.BIN files, from MHFU_DATA."""
    return _game_data("MHFU_DATA")


@pytest.fixture(scope="session")
def mhp3rd_data() -> Path:
    """Directory of extracted MHP3rd DATA.BIN files, from MHP3RD_DATA."""
    return _game_data("MHP3RD_DATA")
