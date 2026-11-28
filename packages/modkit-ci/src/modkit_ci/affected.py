# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Changed files -> affected modules and test units."""

from __future__ import annotations

import argparse
import json
import os
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modkit_ci import git
from modkit_ci.registry import Module, Registry, load


@dataclass(frozen=True)
class Unit:
    name: str
    path: str
    tests: str
    packages: tuple[str, ...]
    pyproject: str | None
    qt: bool


@dataclass(frozen=True)
class Affected:
    all: bool
    changed: frozenset[str]
    modules: frozenset[str]
    units: tuple[Unit, ...]


def _lock_packages(lock: Path) -> tuple[set[str], list[dict[str, Any]]]:
    data = tomllib.loads(lock.read_text(encoding="utf-8"))
    members = set(data.get("manifest", {}).get("members", []))
    return members, [
        package for package in data.get("package", []) if package.get("name") in members
    ]


def workspace(registry: Registry, lock: Path) -> dict[str, tuple[str, frozenset[str]]]:
    """uv name -> (editable path, workspace dependencies) from uv.lock."""
    members, packages = _lock_packages(lock)
    result: dict[str, tuple[str, frozenset[str]]] = {}
    for pkg in packages:
        source = pkg.get("source", {})
        path = source.get("editable") or source.get("virtual") or ""
        groups = [pkg.get("dependencies", [])]
        groups += list(pkg.get("optional-dependencies", {}).values())
        groups += list(pkg.get("dev-dependencies", {}).values())
        deps = {dep["name"] for group in groups for dep in group if dep["name"] in members}
        result[pkg["name"]] = (path, frozenset(deps - {pkg["name"]}))
    return result


def _unit(registry: Registry, module: Module) -> Unit:
    root = registry.root
    pyproject = f"{module.path}/pyproject.toml"
    return Unit(
        name=module.name,
        path=module.path,
        tests=f"{module.path}/tests",
        packages=module.packages(root),
        pyproject=pyproject if (root / pyproject).is_file() else None,
        qt=module.qt,
    )


def _member_unit(registry: Registry, name: str, path: str) -> Unit:
    root = registry.root
    pyproject = f"{path}/pyproject.toml"
    src = root / path / "src"
    return Unit(
        name=name,
        path=path,
        tests=f"{path}/tests",
        packages=tuple(sorted(init.parent.name for init in src.glob("*/__init__.py"))),
        pyproject=pyproject if (root / pyproject).is_file() else None,
        qt=False,
    )


def all_units(registry: Registry, lock: Path) -> tuple[Unit, ...]:
    """Every module plus every workspace member that is not a module."""
    units = [_unit(registry, module) for module in registry.modules]
    module_paths = {module.path for module in registry.modules}
    for name, (path, _deps) in sorted(workspace(registry, lock).items()):
        if path and path not in module_paths:
            units.append(_member_unit(registry, name, path))
    return tuple(units)


def _dependents(registry: Registry, lock: Path) -> dict[str, set[str]]:
    """Module name -> modules that depend on it, directly."""
    by_path = {module.path: module.name for module in registry.modules}
    result: dict[str, set[str]] = {module.name: set() for module in registry.modules}
    members = workspace(registry, lock)
    for path, deps in members.values():
        if path not in by_path:
            continue
        for dep in deps:
            dep_path = members[dep][0]
            if dep_path in by_path:
                result[by_path[dep_path]].add(by_path[path])
    for module in registry.modules:
        for dep in module.depends:
            result[dep].add(module.name)
    return result


def compute(registry: Registry, files: Iterable[str], lock: Path) -> Affected:
    """Owners of `files` plus their dependents; any unowned file means all."""
    changed = frozenset(files)
    owners = {file: registry.owner(file) for file in changed}
    if any(owner is None for owner in owners.values()):
        return everything(registry, lock, changed)
    dependents = _dependents(registry, lock)
    todo = [owner.name for owner in owners.values() if owner is not None]
    modules: set[str] = set()
    while todo:
        name = todo.pop()
        if name not in modules:
            modules.add(name)
            todo.extend(dependents[name])
    units = tuple(_unit(registry, module) for module in registry.modules if module.name in modules)
    return Affected(False, changed, frozenset(modules), units)


def everything(registry: Registry, lock: Path, changed: frozenset[str] = frozenset()) -> Affected:
    """The result when every unit runs."""
    return Affected(
        True,
        changed,
        frozenset(module.name for module in registry.modules),
        all_units(registry, lock),
    )


def _cmd(args: argparse.Namespace) -> int:
    registry = load()
    lock = registry.root / "uv.lock"
    if args.all:
        result = everything(registry, lock)
    else:
        result = compute(registry, git.changed_files(args.base), lock)
    modules = sorted(result.modules)
    units = sorted(unit.name for unit in result.units)
    if args.output == "json":
        print(json.dumps({"all": result.all, "modules": modules, "units": units}))
    elif args.output == "github":
        flag = "true" if result.all else "false"
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
            out.write(f"all={flag}\nmodules={json.dumps(modules)}\nunits={json.dumps(units)}\n")
    else:
        print(f"all: {str(result.all).lower()}")
        print("modules: " + " ".join(modules))
        print("units: " + " ".join(units))
    return 0


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `affected` command."""
    parser = sub.add_parser("affected", help="modules and units a change touches")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--base")
    group.add_argument("--all", action="store_true")
    parser.add_argument("--output", choices=["text", "json", "github"], default="text")
    parser.set_defaults(func=_cmd)
