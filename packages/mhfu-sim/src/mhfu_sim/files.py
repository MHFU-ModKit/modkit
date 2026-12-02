# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework files the simulator reads: the declarations, the Lua libraries, the prelude and
the sandbox list. A wheel carries a copy of them; a checkout reads them in place."""

from pathlib import Path

PACKAGED = Path(__file__).parent / "framework"
"""The wheel's copy, laid out as the checkout's framework directory."""
CHECKOUT = Path(__file__).resolve().parents[4] / "framework"
DECLARATIONS = ("lua/meta/*.d.lua", "modules/*/meta/*.d.lua")
LIBRARIES = ("lua/lib", "modules/*/lib")
PRELUDE = "lua/lib/_prelude.lua"
SANDBOX = "lua/sandbox.toml"


def framework() -> Path:
    """The framework directory the files come from: the wheel's copy, else the checkout."""
    return PACKAGED if PACKAGED.is_dir() else CHECKOUT


def declarations() -> list[Path]:
    """Every declaration file, sorted by path."""
    root = framework()
    return sorted(path for pattern in DECLARATIONS for path in root.glob(pattern))


def libraries() -> list[Path]:
    """The directories `require` finds bundled libraries in, the framework's first."""
    root = framework()
    return [path for pattern in LIBRARIES for path in sorted(root.glob(pattern)) if path.is_dir()]


def prelude() -> Path:
    """lua/lib/_prelude.lua, which runs before every mod."""
    return framework() / PRELUDE


def sandbox() -> Path:
    """lua/sandbox.toml."""
    return framework() / SANDBOX
