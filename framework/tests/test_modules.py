# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""tools/modules.py: the module table and the link-group name check."""

import importlib.util
import json
from pathlib import Path

import pytest
from modkit_ci import registry
from modkit_ci.registry import CONFIG, MANIFEST, Registry

_spec = importlib.util.spec_from_file_location(
    "modules", Path(__file__).parents[1] / "tools" / "modules.py"
)
assert _spec and _spec.loader
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

# registry order, not name order; one module outside the family
PACKAGES = {
    "framework": ("0.1.1", ["framework/lua/meta"]),
    "framework/modules/zeta": ("0.3.0", []),
    "framework/modules/alpha": ("0.2.0", ["framework/modules/alpha/meta"]),
    "packages/other": ("1.0.0", ["packages/other/lua"]),
}
DECLARATIONS = [
    "framework/lua/meta/mhfu.d.lua",
    "framework/modules/alpha/meta/alpha.d.lua",
    "packages/other/lua/other.d.lua",
]


@pytest.fixture
def family(tmp_path: Path) -> Registry:
    packages = {
        path: {"component": path.rsplit("/", 1)[-1], "release-type": "simple", "x-modkit": {}}
        for path in PACKAGES
    }
    for path, (_, lua_dirs) in PACKAGES.items():
        packages[path]["x-modkit"]["lua"] = lua_dirs
        (tmp_path / path).mkdir(parents=True, exist_ok=True)
    (tmp_path / CONFIG).write_text(json.dumps({"packages": packages}))
    versions = {path: version for path, (version, _) in PACKAGES.items()}
    (tmp_path / MANIFEST).write_text(json.dumps(versions))
    for rel in DECLARATIONS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("---@meta\n")
    return registry.load(tmp_path)


def test_table_lists_the_family_in_registry_order(family: Registry) -> None:
    assert tool.render_table(family).splitlines()[2:5] == [
        '    { "framework", "0.1.1" },',
        '    { "zeta", "0.3.0" },',
        '    { "alpha", "0.2.0" },',
    ]


def test_mk_names_the_dirs_and_declarations(family: Registry) -> None:
    assert tool.render_mk(family).splitlines()[1:] == [
        "MODULE_DIRS  = modules/zeta modules/alpha",
        "DECLARATIONS = lua/meta/mhfu.d.lua modules/alpha/meta/alpha.d.lua",
    ]


@pytest.mark.parametrize(
    ("sources", "clash"),
    [
        (["src/core/events.cpp", "modules/alpha/src/events.cpp"], "core: "),
        (["mods/lua_host/bind.cpp", "modules/zeta/lua/bind.cpp"], "lua_host: "),
        (["src/core/events.cpp", "mods/lua_host/events.cpp", "modules/zeta/src/call.S"], None),
    ],
)
def test_a_name_clash_in_a_link_group_fails(
    family: Registry, sources: list[str], clash: str | None
) -> None:
    framework = family.root / "framework"
    for rel in sources:
        (framework / rel).parent.mkdir(parents=True, exist_ok=True)
        (framework / rel).write_text("")
    if clash is None:
        tool.check_link_groups(framework, tool.module_dirs(family))
    else:
        with pytest.raises(ValueError, match=clash):
            tool.check_link_groups(framework, tool.module_dirs(family))


def test_main_writes_the_checkout_family(tmp_path: Path) -> None:
    assert tool.main(["-o", str(tmp_path)]) == 0
    assert "modules/monster-ai" in (tmp_path / "modules.mk").read_text().split()
    assert '{ "framework", "' in (tmp_path / "modules.gen.inc").read_text()
