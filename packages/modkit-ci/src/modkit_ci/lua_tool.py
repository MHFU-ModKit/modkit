# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework family's Lua files (the framework and the modules it carries), and the one
loader of framework/tools/lua_api.py, a script and not a package."""

from __future__ import annotations

import importlib.util
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from modkit_ci import registry
from modkit_ci.registry import Registry

# modkit-ci is never installed away from the checkout, so the script sits at a fixed distance
ROOT: Final = Path(__file__).resolve().parents[4]
SCRIPT: Final = ROOT / "framework" / "tools" / "lua_api.py"
FAMILY: Final = "framework"
DECLARATION_GLOB: Final = "*.d.lua"


@cache
def load() -> ModuleType:
    """The `lua_api` module: `parse`, `merge`, `examples`, `block_fences`."""
    spec = importlib.util.spec_from_file_location("lua_api", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lua_dirs(reg: Registry | None) -> list[Path]:
    """The family's lua dirs: the framework's, then each carried module's, in registry order."""
    reg = registry.load(ROOT) if reg is None else reg
    family = (reg.get(FAMILY), *reg.carried(FAMILY))
    return [reg.root / lua_dir for module in family for lua_dir in module.lua]


def declarations(reg: Registry | None = None) -> list[Path]:
    """Every `*.d.lua` in the family's lua dirs, sorted by path."""
    return sorted(path for lua_dir in _lua_dirs(reg) for path in lua_dir.glob(DECLARATION_GLOB))


def library_path(reg: Registry | None = None) -> str:
    """Lua `package.path` over the family's lua dirs that hold a `*.lua` other than `*.d.lua`."""
    libraries = [
        lua_dir
        for lua_dir in _lua_dirs(reg)
        if any(not path.match(DECLARATION_GLOB) for path in lua_dir.glob("*.lua"))
    ]
    return ";".join(str(lua_dir / "?.lua") for lua_dir in libraries)


def family_api(reg: Registry | None = None) -> Any:
    """The merged `lua_api.Api` of `declarations()`."""
    lua_api = load()
    return lua_api.merge(
        [lua_api.parse(path.read_text(encoding="utf-8")) for path in declarations(reg)]
    )
