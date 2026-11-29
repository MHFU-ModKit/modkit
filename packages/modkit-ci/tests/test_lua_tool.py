# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The framework family's declaration files and library dirs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from modkit_ci import lua_tool, registry
from modkit_ci.registry import CONFIG, MANIFEST, Registry

LUA_DIRS = {
    "framework": ["framework/lua/meta", "framework/lua/lib"],
    "framework/modules/monster-ai": ["framework/modules/monster-ai/meta"],
    "framework/modules/port-runtime": ["framework/modules/port-runtime/lib"],
    "packages/other": ["packages/other/lua"],
}
FILES = [
    "framework/lua/meta/mhfu.d.lua",
    "framework/lua/lib/_prelude.lua",
    "framework/modules/monster-ai/meta/monster-ai.d.lua",
    "framework/modules/port-runtime/lib/mhfu_port.lua",
    "packages/other/lua/other.d.lua",
    "packages/other/lua/other.lua",
]


@pytest.fixture
def family(tmp_path: Path) -> Registry:
    """The framework, two carried modules with Lua and one module outside the family."""
    packages = {
        path: {
            "component": path.rsplit("/", 1)[-1],
            "release-type": "simple",
            "x-modkit": {"api": ["lua"], "lua": lua_dirs},
        }
        for path, lua_dirs in LUA_DIRS.items()
    }
    (tmp_path / CONFIG).write_text(json.dumps({"packages": packages}), encoding="utf-8")
    (tmp_path / MANIFEST).write_text(json.dumps(dict.fromkeys(packages, "0.1.0")))
    for rel in FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("-- lua\n", encoding="utf-8")
    return registry.load(tmp_path)


def test_declarations_of_the_family(family: Registry) -> None:
    assert lua_tool.declarations(family) == [
        family.root / "framework/lua/meta/mhfu.d.lua",
        family.root / "framework/modules/monster-ai/meta/monster-ai.d.lua",
    ]


def test_library_path_skips_declaration_dirs(family: Registry) -> None:
    assert lua_tool.library_path(family).split(";") == [
        str(family.root / "framework/lua/lib/?.lua"),
        str(family.root / "framework/modules/port-runtime/lib/?.lua"),
    ]


def test_defaults_to_the_checkout() -> None:
    assert lua_tool.ROOT / "framework/lua/meta/mhfu.d.lua" in lua_tool.declarations()
    assert str(lua_tool.ROOT / "framework/lua/lib/?.lua") in lua_tool.library_path().split(";")


def test_family_api_merges_every_declaration(family: Registry) -> None:
    (family.root / "framework/lua/meta/mhfu.d.lua").write_text(
        "---The version.\nmhfu.api_version = 4\n---Logs.\nfunction mhfu.log(text) end\n"
    )
    (family.root / "framework/modules/monster-ai/meta/monster-ai.d.lua").write_text(
        "---Plays.\nfunction mhfu.em_play(entity) end\n---Cap.\nmhfu.EM_MAX = 8\n"
    )
    api = lua_tool.family_api(family)
    assert (api.version, api.funcs) == (4, ("em_play", "log"))
    assert [const.name for const in api.consts] == ["EM_MAX", "api_version"]
