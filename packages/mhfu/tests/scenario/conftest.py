# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import copy
from typing import Any

import pytest
import tomli_w
from mhfu.fixtures import ram as ram  # noqa: F401
from mhfu.scenario import Scenario, loads
from mhfu.scenario.model import ScenarioError

BASE: dict[str, Any] = {
    "schema": 1,
    "name": "probe",
    "start": {"quest": "Giadrome"},
    "monster": [{"label": "tigrex", "species": "Tigrex"}],
    "metric": [{"name": "ticks", "value": "framework.ticks"}],
    "expect": [{"name": "alive", "always": "player.health > 0"}],
}


@pytest.fixture
def make():
    """A scenario from BASE with `changes` merged over it; each value replaces its key."""

    def build(**changes: Any) -> Scenario:
        return loads(tomli_w.dumps(copy.deepcopy(BASE) | changes))

    return build


@pytest.fixture
def reasons():
    """The problems of BASE with `changes`: the text of the ScenarioError."""

    def run(**changes: Any) -> str:
        with pytest.raises(ScenarioError) as caught:
            loads(tomli_w.dumps(copy.deepcopy(BASE) | changes))
        return str(caught.value)

    return run
