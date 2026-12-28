# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Fixtures for tests of game memory and the extracted game; conftests import them by name."""

from pathlib import Path

import pytest

from .files import Extracted
from .memory import Image
from .testing import RAM_BASE, RAM_SIZE, Counting

__all__ = ["counting_space", "game", "ram"]


@pytest.fixture(scope="session")
def game(mhfu_data: Path) -> Extracted:
    """The extracted MHFU EU game MHFU_DATA points at."""
    return Extracted.find(mhfu_data)


@pytest.fixture
def ram() -> Image:
    """A zeroed span of game memory, RAM_SIZE bytes from RAM_BASE."""
    return Image(bytes(RAM_SIZE), RAM_BASE)


@pytest.fixture
def counting_space() -> type[Counting]:
    """`Counting`, for tests that build their own fake memory."""
    return Counting
