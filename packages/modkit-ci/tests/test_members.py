# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The real repo: every workspace member is a module or private; real affected cases."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from modkit_ci import affected, registry

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(
    not (ROOT / registry.CONFIG).is_file(), reason="not inside the modkit repo"
)


def members() -> list[Path]:
    globs = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["tool"]["uv"]["workspace"]
    return sorted(
        path
        for pattern in globs["members"]
        for path in ROOT.glob(pattern)
        if (path / "pyproject.toml").is_file()
    )


def test_members_are_modules_or_private() -> None:
    reg = registry.load(ROOT)
    module_paths = {module.path for module in reg.modules}
    for path in members():
        rel = path.relative_to(ROOT).as_posix()
        project = tomllib.loads((path / "pyproject.toml").read_text("utf-8"))["project"]
        private = "Private :: Do Not Upload" in project.get("classifiers", [])
        assert (rel in module_paths) != private, f"{rel}: neither module nor private (or both)"


def test_lock_members_match_directories() -> None:
    reg = registry.load(ROOT)
    members_by_name = affected.workspace(reg, ROOT / "uv.lock")
    assert {path for path, _ in members_by_name.values()} == {
        path.relative_to(ROOT).as_posix() for path in members()
    }


def test_mhp_formats_dependents() -> None:
    reg = registry.load(ROOT)
    result = affected.compute(
        reg, ["packages/mhp-formats/src/mhp_formats/pac.py"], ROOT / "uv.lock"
    )
    assert not result.all
    assert result.modules == {
        "mhp-formats",
        "mhfu-port",
        "studio",
        "blender",
        "mhfu-map-edit",
        "framework",
        "monster-ai",
        "village-npc",
        "port-runtime",
        "mhfu-ai-script",
        "mhfu-live",
        "mhfu-sim",
    }


def test_the_sim_and_the_framework_affect_each_other() -> None:
    reg = registry.load(ROOT)
    lock = ROOT / "uv.lock"
    lua = affected.compute(reg, ["framework/lua/meta/mhfu.d.lua"], lock)
    sim = affected.compute(reg, ["packages/mhfu-sim/src/mhfu_sim/declarations.py"], lock)
    assert {"framework", "mhfu-sim"} <= lua.modules
    assert {"framework", "mhfu-sim"} <= sim.modules


def test_carried_module_affects_its_carrier() -> None:
    reg = registry.load(ROOT)
    result = affected.compute(reg, ["framework/modules/monster-ai/README.md"], ROOT / "uv.lock")
    assert not result.all
    assert {"monster-ai", "framework"} <= result.modules


def test_ports_dir_belongs_to_mhfu_port() -> None:
    reg = registry.load(ROOT)
    result = affected.compute(reg, ["ports/x.toml"], ROOT / "uv.lock")
    assert "mhfu-port" in result.modules
    assert result.changed == {"ports/x.toml"}


def test_ci_package_means_all() -> None:
    reg = registry.load(ROOT)
    result = affected.compute(reg, ["packages/modkit-ci/src/modkit_ci/cli.py"], ROOT / "uv.lock")
    assert result.all
    assert {"modkit-ci", "modkit-testing"} <= {unit.name for unit in result.units}


def test_port_lua_affects_its_users() -> None:
    reg = registry.load(ROOT)
    result = affected.compute(
        reg, ["framework/modules/port-runtime/lib/mhfu_port.lua"], ROOT / "uv.lock"
    )
    assert not result.all
    users = {"port-runtime", "framework", "monster-ai", "village-npc", "mhfu-live", "studio"}
    assert users <= result.modules
