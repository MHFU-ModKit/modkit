# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

from mhfu_studio.cli import AREAS
from mhfu_studio.shell import workspace
from mhfu_studio.shell.input import Key, Pointer
from mhfu_studio.shell.testing import FakeWorkspace
from mhfu_studio.shell.workspace import Gesture, discover, pick, register


def test_registry() -> None:
    register("fake", lambda: FakeWorkspace("fake"))
    try:
        found = discover(AREAS)
        assert found["fake"]().name == "fake" and {"map", "monster"} <= set(found)
    finally:
        workspace.unregister("fake")
    assert "fake" not in workspace.registered()


def test_pick_and_defaults() -> None:
    first, second = FakeWorkspace("a", ".pac"), FakeWorkspace("b", ".toml")
    assert (
        pick([first, second], Path("x.toml")) is second
        and pick([first, second], Path("x.png")) is None
    )
    assert first.pointer(Pointer("press", 1, 1, (8, 8))) is Gesture.NONE and not first.key(Key("F"))
    assert not first.animating() and first.docks() == () and first.tool_groups() == ()
