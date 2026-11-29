# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every Qt test: no question blocks, and the GL context comes back (root conftest). Also the
game as the Behaviour tab's tests fake it."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import pytest
from mhfu_live.brain import UNLIMITED, Brain, Slot
from mhfu_port import behaviour as model
from mhfu_port.manifest import Manifest
from mhfu_studio.monster import rule_game

CFG = 0x1000


class FakeGame:
    """The game: it runs the rules of `m` as sent, fired `fired` times each; `calls` is where
    each read was told the brain was."""

    def __init__(self, manifest: Manifest) -> None:
        self.rules = model.compile(manifest)
        self.fired = [0] * len(self.rules)
        self.ticks = 100
        self.calls: list[int | None] = []
        #: a read to answer with instead of the brain, and whether the game runs other rules
        self.answer: Callable[[], rule_game.Read] | None = None
        self.other_build = False

    def __call__(
        self, attach: Callable[[], AbstractContextManager[Any]], config: int | None
    ) -> rule_game.Read:
        self.calls.append(config)
        if self.answer is not None:
            return self.answer()
        slots = tuple(
            Slot(
                index,
                rule_game.kind(rule.event),
                -1 if rule.signal is None else rule.signal,
                bool(rule.play),
                rule.min_frames,
                rule.cooldown + (7 if self.other_build else 0),
                fired_count,
                UNLIMITED,
                0,
            )
            for index, (rule, fired_count) in enumerate(zip(self.rules, self.fired, strict=True))
        )
        return rule_game.Read(CFG, Brain(CFG, self.ticks, slots))


@pytest.fixture(autouse=True)
def _ui_setup(asked: list[Any], gl_back: None) -> None:
    """No question blocks; the GL context comes back after the test's windows close."""
