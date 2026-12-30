# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Pytest plugin with the fixtures every modkit package's tests share."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import settings

PROFILE_VARIABLE = "HYPOTHESIS_PROFILE"
DEFAULT_PROFILE = "dev"
DEEP_PROFILE = "deep"
GAME_DATA = frozenset({"mhfu_data", "mhp3rd_data", "mhfz_data", "mhfz_unpacked"})
GAME_DATA_TIMEOUT = 600
"""Seconds a test on game data may take: the first of a module derives a whole port."""

# ci: few examples and no database; dev: local runs; deep: before a release, no time limits
settings.register_profile("ci", max_examples=50, deadline=500, database=None)
settings.register_profile("dev", max_examples=100, deadline=500)
settings.register_profile(DEEP_PROFILE, max_examples=2000, deadline=None)


def _profile(config: pytest.Config) -> str:
    return config.getoption("hypothesis_profile", None) or os.environ.get(
        PROFILE_VARIABLE, DEFAULT_PROFILE
    )


def pytest_configure(config: pytest.Config) -> None:
    """Loads the profile HYPOTHESIS_PROFILE names, unless `--hypothesis-profile` gave one."""
    if config.getoption("hypothesis_profile", None) is None:
        settings.load_profile(_profile(config))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Under the deep profile no test has pytest-timeout's per-test limit; one on game data has a
    longer one."""
    if _profile(config) == DEEP_PROFILE:
        for item in items:
            item.add_marker(pytest.mark.timeout(0), append=False)
        return
    for item in items:
        if GAME_DATA.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.timeout(GAME_DATA_TIMEOUT))


@pytest.fixture(scope="session", autouse=True)
def modkit_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A MODKIT_CACHE of the tests' own: the machine's lanes and states may be in use by a game."""
    folder = tmp_path_factory.mktemp("modkit-cache")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MODKIT_CACHE", str(folder))
        yield folder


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


@pytest.fixture(scope="session")
def mhfz_data() -> Path:
    """Directory of the unpacked Frontier PC client, from MHFZ_DATA."""
    return _game_data("MHFZ_DATA")


@pytest.fixture(scope="session")
def mhfz_unpacked() -> Path:
    """Directory of what ReFrontier unpacked (`emNNN.pac.decd.unpacked/`, `mhfemd.bin.decd.bin`),
    from MHFZ_UNPACKED."""
    return _game_data("MHFZ_UNPACKED")
