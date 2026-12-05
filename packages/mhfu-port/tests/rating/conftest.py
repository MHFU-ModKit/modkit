# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic ratings: no game data, no real port."""

import pytest
from mhfu_port.rating.rubric import Rubric, default_rubric
from mhfu_port.testing import Synthetic


@pytest.fixture(scope="session")
def rubric() -> Rubric:
    return default_rubric()


@pytest.fixture(scope="session")
def synthetic(rubric: Rubric) -> Synthetic:
    return Synthetic(rubric)
