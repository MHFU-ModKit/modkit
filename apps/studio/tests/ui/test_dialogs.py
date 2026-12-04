# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The question boxes: each is built by a function and carries its name."""

from __future__ import annotations

from typing import Any

from mhfu_studio.ui import dialogs
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFileDialog, QWidget


def test_every_box_is_named(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    boxes = {
        "choose_place": dialogs.file_box(
            parent, "choose_place", "t", mode=QFileDialog.FileMode.Directory
        ),
        "note": dialogs.text_box(parent, "note", "Note", "A note:", "x", lines=True),
        "flat_colour": dialogs.colour_box(parent, "flat_colour", "c", QColor(1, 2, 3)),
        "unsaved": dialogs.unsaved_box(parent, ["a"]),
        "revert": dialogs.revert_box(parent, "a"),
        "warning": dialogs.warn_box(parent, "t", "x"),
    }
    assert all(box.objectName() == name for name, box in boxes.items())
    assert boxes["note"].textValue() == "x"
