# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu_studio.shell.document import History
from mhfu_studio.shell.findings import Finding, worst


def test_undo_redo_and_dirty() -> None:
    history = History([1])
    history.edit(lambda value: value.append(2))
    history.edit(lambda value: value.append(3))
    assert history.value == [1, 2, 3] and history.dirty
    history.undo()
    assert history.value == [1, 2]
    history.saved()
    history.redo()
    assert history.value == [1, 2, 3] and history.dirty
    history.undo()
    assert not history.dirty and history.can_redo()
    history.edit(lambda value: value.append(9))
    assert not history.can_redo() and history.value == [1, 2, 9]


def test_undo_keeps_snapshots_apart() -> None:
    history = History({"a": [1]})
    history.edit(lambda value: value["a"].append(2))
    history.undo()
    assert history.value == {"a": [1]}


def test_limit() -> None:
    history = History(0, limit=2)
    for step in range(1, 5):
        history.commit(step)
    history.undo()
    history.undo()
    history.undo()
    assert history.value == 2 and not history.can_undo()


def test_worst() -> None:
    assert worst([]) is None
    assert worst([Finding("info", "a", "x"), Finding("warning", "b", "y")]) == "warning"
    assert str(Finding("error", "c", "bad", where="clip 3")) == "error clip 3: bad [c]"
