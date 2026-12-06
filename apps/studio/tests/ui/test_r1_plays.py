# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""R1 author_port-01: picking the move a new rule plays raises no error."""

from pathlib import Path
from typing import Any

import pytest
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.shell.studio import Studio
from mhfu_studio.ui.agent import StudioApp, start_args
from mhfu_studio.ui.window import Window
from PySide6.QtCore import QSettings
from ui_driver.protocol import events_in
from ui_driver.qt.local import LocalDriver

from ..monster.conftest import PORT, load_port
from .test_names import _no_game_data, intel75, make_pair, species, synthetic_pac  # noqa: F401

# the driver reads an uncaught slot exception as an event; pytest-qt would fail the test instead
pytestmark = pytest.mark.qt_no_exception_capture

BEHAVIOUR = "studio/monster/Behaviour"
REPRO = [
    ("select", {"target": "studio/tabs", "item": "Behaviour"}),
    ("click", {"target": f"{BEHAVIOUR}/triggers", "at": [60, 84]}),
    ("click", {"target": f"{BEHAVIOUR}/add_rule"}),
    ("click", {"target": f"{BEHAVIOUR}/canvas", "item": "open:b1"}),
    ("select", {"target": f"{BEHAVIOUR}/plays", "item": "charge"}),
]


def test_picking_the_move_of_a_new_rule_raises_nothing(
    synthetic_pac: bytes,  # noqa: F811
    intel75: Any,  # noqa: F811
    tmp_path: Path,
    qtbot: Any,
) -> None:
    path = tmp_path / "port.toml"
    path.write_text(PORT, encoding="utf-8")
    monster = load_port(PortDocument.open(path), synthetic_pac, intel75, path)
    settings = QSettings(str(tmp_path / "r1.ini"), QSettings.Format.IniFormat)
    window = Window(Studio([monster]), settings, native=False)
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    with LocalDriver(StudioApp(lambda start: window, start_args([])), tmp_path) as driver:
        replies = [driver.raw(method, params) for method, params in REPRO]
    assert [events_in(reply)["errors"] for reply in replies] == [[]] * len(REPRO)
    assert monster.doc is not None
    assert [block.play for block in monster.doc.manifest.behaviour.blocks.values()] == [["charge"]]
