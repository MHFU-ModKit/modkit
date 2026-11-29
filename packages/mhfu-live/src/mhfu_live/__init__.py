# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Driving the running game: a `Session` that launches or attaches, and flows built on it.

from mhfu_live import Session, boot, dialog

with Session.launch(cold=True) as s:
    boot.to_village(s)
    dialog.has_control(s)
"""

from mhfu_live.session import Launcher, Session

__all__ = ["Launcher", "Session"]
