# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every UX task file is sound: its schema, its requests, and every step path in the names golden
(a rename that breaks a task fails here)."""

from __future__ import annotations

from pathlib import Path

import pytest
from ui_driver import tasks

TASKS = Path(__file__).parents[2] / "tasks"
GOLDEN = Path(__file__).parent / "golden" / "names.txt"
FILES = sorted(TASKS.glob("*.toml"))


def test_there_are_task_files() -> None:
    assert {path.stem for path in FILES} >= {"author_port", "wall_climbable", "push_brain"}


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_a_task_file_checks(path: Path) -> None:
    task = tasks.load(path)
    assert task.name == path.stem and task.app == "studio"
    assert tasks.problems(task, tasks.load_names(GOLDEN)) == []


def test_live_variants_need_a_lane_and_the_rest_do_not() -> None:
    live = {path.stem for path in FILES if tasks.load(path).game.lane}
    assert live == {path.stem for path in FILES if path.stem.endswith("_live")}
