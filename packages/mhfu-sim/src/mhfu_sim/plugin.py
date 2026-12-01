# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The pytest plugin (entry point pytest11): the fixture `mhfu_world`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from mhfu_sim.world import World


@pytest.fixture
def mhfu_world() -> World:
    """A fresh `World`, user RAM zeroed and no mod loaded."""
    # lazy: pytest loads plugins before coverage starts, which would miss mhfu's module lines
    from mhfu_sim.world import World

    return World()
