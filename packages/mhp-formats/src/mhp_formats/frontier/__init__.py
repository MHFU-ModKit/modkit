# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Where Monster Hunter Frontier (PC) diverges from MHFU. Its skeletons are MHFU's
(`mhp_formats.skeleton`); the files are read decrypted and decompressed."""

from .anim import Anim, WideChannel
from .fmod import Fmod, Mesh, Section

__all__ = ["Anim", "Fmod", "Mesh", "Section", "WideChannel"]
