# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Fire on the Behaviour tab: when a trigger can be raised in the running game, why not, and the
one byte it writes. A fake reader and a fake session stand in for the game."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from typing import Any

import pytest
from mhfu import addresses
from mhfu.live.brain import RAGE_OFF, RAGE_ON
from mhfu_port import behaviour as model
from mhfu_port.behaviour import Block
from mhfu_port.manifest import Move
from mhfu_studio.monster import rule_game
from mhfu_studio.monster.panels import triggers
from mhfu_studio.monster.panels.behaviour import BehaviourPanel
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.studio import Studio
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from .conftest import CFG, FakeGame

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
ROAR, FLINCH, ENRAGED, CALMED = "on_signal:roar", "on_flinch", "on_enraged", "on_calmed"
TIP = (
    "Raises Signal · roar in the running game now; the rules' counts show whether their"
    " conditions held"
)


def graph(manifest: Any) -> None:
    """A rule on the signal `bellow` (board signal 0), one on `roar` (1), a flinch, and one each on
    enraged and calmed."""
    for name in ("stamp", "howl"):
        manifest.moves[name] = Move(clip="walk")
    behaviour = manifest.behaviour
    behaviour.blocks["b1"] = Block("on_signal", (260.0, 0.0), {"name": "bellow"}, play=["stamp"])
    behaviour.blocks["b2"] = Block("on_signal", (260.0, 100.0), {"name": "roar"}, play=["howl"])
    behaviour.blocks["b3"] = Block("on_flinch", (260.0, 200.0), play=["stamp"])
    behaviour.blocks["b4"] = Block("on_enraged", (260.0, 300.0), play=["howl"])
    behaviour.blocks["b5"] = Block("on_calmed", (260.0, 400.0), play=["stamp"])


class Mem:
    """What a session's memory is asked to write."""

    def __init__(self) -> None:
        self.writes: list[tuple[int, int]] = []
        self.fail: Exception | None = None
        self.opened = 0

    def session(self) -> AbstractContextManager[Session]:
        """The game's session, as `workspace.game_session` opens it."""
        self.opened += 1
        return nullcontext(Session(self))

    def write_u8(self, address: int, value: int) -> None:
        if self.fail is not None:
            raise self.fail
        self.writes.append((address, value))


class Session:
    def __init__(self, mem: Mem) -> None:
        self.mem = mem


@pytest.fixture
def running_workspace(workspace: MonsterWorkspace) -> MonsterWorkspace:
    assert workspace.doc is not None
    workspace.doc.edit(graph)
    workspace.sync()
    workspace.game_running = lambda: True
    return workspace


@pytest.fixture
def game(running_workspace: MonsterWorkspace) -> FakeGame:
    game = FakeGame(running_workspace.manifest)  # type: ignore[arg-type]
    running_workspace.read_brain = game
    return game


@pytest.fixture
def mem(running_workspace: MonsterWorkspace) -> Mem:
    mem = Mem()
    running_workspace.game_session = mem.session
    return mem


@pytest.fixture
def clock(running_workspace: MonsterWorkspace) -> list[float]:
    now = [100.0]
    running_workspace.watch.clock = lambda: now[0]
    return now


@pytest.fixture
def panel(
    qtbot: Any, running_workspace: MonsterWorkspace, game: FakeGame, mem: Mem, clock: list[float]
) -> BehaviourPanel:
    studio = Studio([running_workspace])
    panel = BehaviourPanel(running_workspace, studio)
    studio.listen(panel.sync)
    qtbot.addWidget(panel)
    panel.resize(1100, 640)
    panel.show()
    qtbot.waitExposed(panel)
    panel.sync()
    qtbot.wait(20)
    return panel


def scope(qtbot: Any, panel: BehaviourPanel, key: str) -> None:
    out = panel.outline
    QTest.mouseClick(out.viewport(), LEFT, NONE, out.visualItemRect(out.item_of(key)).center())
    qtbot.wait(40)


def watching(qtbot: Any, panel: BehaviourPanel, clock: list[float]) -> None:
    QTest.mouseClick(panel.watch, LEFT, NONE)

    def step() -> bool:
        clock[0] += 1.0
        panel._tick()
        return panel.workspace.fires is not None

    qtbot.waitUntil(step, timeout=3000)


def test_fire_is_there_for_a_signal_enraged_or_calmed_trigger_only(
    qtbot: Any, panel: BehaviourPanel
) -> None:
    assert panel.fire.isHidden()
    for key in (ROAR, ENRAGED, CALMED):
        scope(qtbot, panel, key)
        assert not panel.fire.isHidden() and panel.fire.text() == "Fire"
    scope(qtbot, panel, FLINCH)
    assert panel.fire.isHidden()
    scope(qtbot, panel, "all")
    assert panel.fire.isHidden()


def test_not_watching_is_the_first_reason(qtbot: Any, panel: BehaviourPanel) -> None:
    scope(qtbot, panel, ROAR)
    assert not panel.fire.isEnabled()
    assert panel.fire.toolTip() == f"Fire: {panel.workspace.watch.blocker()}"
    assert "Watch the game" in panel.fire.toolTip()


def test_it_says_why_it_cannot_fire_while_watching(
    qtbot: Any, panel: BehaviourPanel, game: FakeGame, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    QTest.mouseClick(panel.watch, LEFT, NONE)
    assert panel.fire.toolTip() == "Fire: Watch the game has not read the game yet"
    panel.workspace.game_running = lambda: False
    clock[0] += 1.0
    panel._tick()
    assert panel.fire.toolTip() == f"Fire: {rule_game.NO_GAME}" and not panel.fire.isEnabled()


def test_a_brain_not_found_and_another_build_disable_it_with_their_reason(
    qtbot: Any, panel: BehaviourPanel, game: FakeGame, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    game.answer = lambda: rule_game.Read(None, None)
    QTest.mouseClick(panel.watch, LEFT, NONE)

    def step(until: str) -> bool:
        clock[0] += 1.0
        panel._tick()
        return panel.workspace.watch.status == until

    qtbot.waitUntil(lambda: step(rule_game.NOT_FOUND), timeout=3000)
    assert panel.fire.toolTip() == f"Fire: {rule_game.NOT_FOUND}" and not panel.fire.isEnabled()
    QTest.mouseClick(panel.watch, LEFT, NONE)
    game.answer, game.other_build = None, True
    QTest.mouseClick(panel.watch, LEFT, NONE)
    qtbot.waitUntil(lambda: step(rule_game.OTHER_BUILD), timeout=3000)
    assert panel.fire.toolTip() == f"Fire: {rule_game.OTHER_BUILD}" and not panel.fire.isEnabled()


def test_found_and_running_these_rules_it_is_on_with_the_tip(
    qtbot: Any, panel: BehaviourPanel, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    watching(qtbot, panel, clock)
    assert panel.fire.isEnabled() and panel.fire.toolTip() == TIP


def test_fire_writes_the_triggers_board_signal_where_watch_found_the_brain(
    qtbot: Any, panel: BehaviourPanel, game: FakeGame, mem: Mem, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    watching(qtbot, panel, clock)
    qtbot.wait(100)  # the read the last tick asked has landed on its worker
    reads, doc = len(game.calls), panel.workspace.doc
    assert doc is not None
    before = (doc.manifest, doc.can_undo())
    index = model.signals(doc.manifest)["roar"]
    assert index == 1
    QTest.mouseClick(panel.fire, LEFT, NONE)
    board = CFG + int(addresses.EM_BLOCK.BOARD) + int(addresses.EM_BOARD.SIGNALS)
    assert mem.writes == [(board + index, 1)]
    assert panel.workspace.message == f"raised signal roar in the game (board signal {index})"
    assert len(game.calls) == reads, "no second look for the brain"
    assert (doc.manifest, doc.can_undo()) == before, "the game is not the document"


def test_fire_on_another_signal_writes_its_own_index(
    qtbot: Any, panel: BehaviourPanel, mem: Mem, clock: list[float]
) -> None:
    scope(qtbot, panel, "on_signal:bellow")
    watching(qtbot, panel, clock)
    QTest.mouseClick(panel.fire, LEFT, NONE)
    board = CFG + int(addresses.EM_BLOCK.BOARD) + int(addresses.EM_BOARD.SIGNALS)
    assert mem.writes == [(board + model.signals(panel.workspace.manifest)["bellow"], 1)]  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("key", "byte", "said"),
    [
        (ENRAGED, RAGE_ON, "asked the game to enrage the monster"),
        (CALMED, RAGE_OFF, "asked the game to calm the monster"),
    ],
    ids=["enraged", "calmed"],
)
def test_fire_on_enraged_or_calmed_writes_the_boards_rage_byte(
    qtbot: Any,
    panel: BehaviourPanel,
    mem: Mem,
    clock: list[float],
    key: str,
    byte: int,
    said: str,
) -> None:
    scope(qtbot, panel, key)
    assert not panel.fire.isEnabled() and "Watch the game" in panel.fire.toolTip()
    watching(qtbot, panel, clock)
    assert panel.fire.isEnabled()
    QTest.mouseClick(panel.fire, LEFT, NONE)
    assert mem.writes == [
        (CFG + int(addresses.EM_BLOCK.BOARD) + int(addresses.EM_BOARD.RAGE), byte)
    ]
    assert panel.workspace.message.startswith(said)


def test_a_disabled_fire_on_enraged_writes_nothing(
    qtbot: Any, panel: BehaviourPanel, mem: Mem
) -> None:
    scope(qtbot, panel, ENRAGED)
    trigger = panel._current()
    assert trigger is not None and panel.workspace.fire_blocker(trigger) is not None
    panel.workspace.fire(trigger)
    assert mem.writes == [] and mem.opened == 0


def test_a_click_is_one_act_and_one_session(
    qtbot: Any, panel: BehaviourPanel, mem: Mem, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    watching(qtbot, panel, clock)
    told: list[int] = []
    panel.studio.listen(lambda: told.append(1))
    QTest.mouseClick(panel.fire, LEFT, NONE)
    assert len(told) == 1 and mem.opened == 1 and len(mem.writes) == 1
    assert panel.studio.errors == []


def test_a_disabled_fire_writes_nothing(qtbot: Any, panel: BehaviourPanel, mem: Mem) -> None:
    scope(qtbot, panel, ROAR)
    trigger = panel._current()
    assert trigger is not None and panel.workspace.fire_blocker(trigger) is not None
    panel.workspace.fire(trigger)
    assert mem.writes == [] and mem.opened == 0
    assert panel.workspace.message.startswith("not fired: ")


def test_a_write_that_fails_says_so(
    qtbot: Any, panel: BehaviourPanel, mem: Mem, clock: list[float]
) -> None:
    scope(qtbot, panel, ROAR)
    watching(qtbot, panel, clock)
    mem.fail = OSError("connection reset")
    QTest.mouseClick(panel.fire, LEFT, NONE)
    assert panel.workspace.message == "not fired: connection reset" and panel.studio.errors == []


def test_only_a_trigger_in_the_table_can_fire(panel: BehaviourPanel) -> None:
    flinch = next(trigger for trigger in panel._triggers if trigger.key == FLINCH)
    assert (
        set(rule_game.FIRE) == {"on_signal", "on_enraged", "on_calmed"}
        and flinch.kind not in rule_game.FIRE
    )
    assert panel.workspace.fire_blocker(flinch) == "nothing in the studio raises this trigger"
    assert (
        triggers.title(next(trigger for trigger in panel._triggers if trigger.key == ROAR))
        == "Signal · roar"
    )
