# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Fixtures for tests over both extracted games; conftests import them by name."""

from pathlib import Path

import pytest
from mhfu.files import Extracted

from .data import Data

__all__ = ["data", "p3rd"]


@pytest.fixture(scope="session")
def data(mhfu_data: Path, mhp3rd_data: Path) -> Data:
    """Both extracted games, from MHFU_DATA and MHP3RD_DATA."""
    return Data(Extracted.find(mhfu_data), Extracted.find(mhp3rd_data))


@pytest.fixture(scope="session")
def p3rd(mhp3rd_data: Path) -> Extracted:
    """The extracted MHP3rd game MHP3RD_DATA points at."""
    return Extracted.find(mhp3rd_data)
