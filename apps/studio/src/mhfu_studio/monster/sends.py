# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the send buttons say, wherever they stand: each names where the edits go."""

from __future__ import annotations

SEND_HITBOXES = "Send hitboxes to game"
SEND_HITBOXES_TIP = (
    "Puts your hitboxes, hurtboxes and damage grid on the memory stick, saved or not; a running"
    " game reloads them"
)
SEND_BRAIN, PUSH_BRAIN = "Send brain to memory stick", "Send brain to running game"
SEND_BRAIN_TIP = (
    "Puts the script on the memory stick as a mod, saved or not: the next quest runs it"
)
PUSH_BRAIN_TIP = (
    "Writes the script into the running game, saved or not, and reads it back: its monsters run"
    " it until the next quest load"
)
