# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Mutation testing of one unit with mutmut; its survivors as JSON."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

from mhfu.data_folders import VARIABLES

from modkit_ci.registry import Registry, load

STATUSES: Final = ("killed", "survived", "timeout", "suspicious", "skipped")
_RESULT: Final = re.compile(r"^\s+(\S+): (.+?)\s*$")
_HUNK: Final = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")
_CLASS_SEP: Final = "\N{LATIN LETTER LATERAL CLICK}"  # mutmut joins class and method with it


class MutateError(RuntimeError):
    """mutmut or the unit's setup failed."""


def configured(registry: Registry) -> list[str]:
    """Names of the units whose pyproject has `[tool.mutmut]`."""
    names = []
    for module in registry.modules:
        path = registry.root / module.path / "pyproject.toml"
        if path.is_file() and _table(path):
            names.append(module.name)
    return names


def _table(pyproject: Path) -> dict[str, Any]:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    table: dict[str, Any] = data.get("tool", {}).get("mutmut", {})
    return table


def _env() -> dict[str, str]:
    """Without the game data, which would make a run depend on the machine."""
    data = set(VARIABLES.values())
    return {key: value for key, value in os.environ.items() if key not in data}


def run_mutmut(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """The one place mutmut is started; output captured, never the data env."""
    argv = [sys.executable, "-m", "mutmut", *args]
    return subprocess.run(argv, cwd=cwd, env=_env(), capture_output=True, text=True, check=False)


def parse_results(text: str) -> dict[str, str]:
    """Mutant name -> status from `mutmut results --all true`."""
    found = {}
    for line in text.splitlines():
        match = _RESULT.match(line)
        if match:
            found[match.group(1)] = match.group(2)
    return found


def function_of(mutant: str) -> str:
    """`Class.method` or `function` of a mutant name like `pkg.mod.x_func__mutmut_3`."""
    local = mutant.rsplit(".", 1)[-1].split("__mutmut_")[0]
    if local.startswith("x" + _CLASS_SEP):
        return local[1:].replace(_CLASS_SEP, ".").lstrip(".")
    return local.removeprefix("x_")


def _definition_line(source: str, qualified: str) -> int | None:
    scope: list[ast.AST] = [ast.parse(source)]
    node: Any = None
    for part in qualified.split("."):
        node = next(
            (
                child
                for parent in scope
                for child in getattr(parent, "body", [])
                if getattr(child, "name", None) == part
            ),
            None,
        )
        if node is None:
            return None
        scope = [node]
    # mutmut's snippet starts at the first decorator (only `@classmethod`/`@staticmethod` mutate)
    first = node.decorator_list[0] if getattr(node, "decorator_list", None) else node
    return int(first.lineno)


def parse_diff(text: str) -> tuple[str, int, str]:
    """(file, first changed line within the snippet, diff) of a `mutmut show` output."""
    lines = [line for line in text.splitlines() if not line.startswith("# ")]
    file = next((line[4:] for line in lines if line.startswith("--- ")), "")
    diff = "\n".join(lines)
    offset = 0
    counter = 0
    for line in lines:
        hunk = _HUNK.match(line)
        if hunk:
            counter = int(hunk.group(1))
        elif counter and line.startswith("-") and not line.startswith("--- "):
            offset = counter
            break
        elif counter and not line.startswith("+"):
            counter += 1
    return file, offset, diff


def survivor(unit_dir: Path, name: str, shown: str) -> dict[str, Any]:
    """One survivor record: name, file, line, function, diff."""
    file, offset, diff = parse_diff(shown)
    function = function_of(name)
    line: int | None = None
    path = unit_dir / file
    if offset and path.is_file():
        start = _definition_line(path.read_text(encoding="utf-8"), function)
        line = None if start is None else start + offset - 1
    return {"name": name, "file": file, "line": line, "function": function, "diff": diff}


def run(registry: Registry, unit: str, out: Path, *, max_children: int | None = None) -> int:
    """Mutate one unit and write `survivors-<unit>.json`; 1 only when mutmut itself fails."""
    try:
        module = registry.get(unit)
    except KeyError:
        print(f"mutate: unknown unit {unit}", file=sys.stderr)
        return 1
    unit_dir = registry.root / module.path
    if unit not in configured(registry):
        print(f"mutate: {unit} has no [tool.mutmut]", file=sys.stderr)
        return 1
    # a stale run would be resumed; each run starts clean
    shutil.rmtree(unit_dir / "mutants", ignore_errors=True)
    run_args = ["run", *(["--max-children", str(max_children)] if max_children else [])]
    try:
        _check(run_mutmut(run_args, unit_dir), "run")
        listing = _check(run_mutmut(["results", "--all", "true"], unit_dir), "results")
        results = parse_results(listing.stdout)
        survivors = [
            survivor(unit_dir, name, _check(run_mutmut(["show", name], unit_dir), "show").stdout)
            for name, status in results.items()
            if status == "survived"
        ]
    except MutateError as err:
        print(f"mutate: {err}", file=sys.stderr)
        return 1
    counts = Counter(status.replace(" ", "_") for status in results.values())
    report = {
        "unit": unit,
        "mutmut": version("mutmut"),
        "counts": {**dict.fromkeys(STATUSES, 0), **counts, "total": len(results)},
        "survivors": survivors,
    }
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"survivors-{unit}.json"
    target.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"mutate: {unit}: {report['counts']}; {target}")
    return 0


def _check(proc: subprocess.CompletedProcess[str], step: str) -> subprocess.CompletedProcess[str]:
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-15:]
        raise MutateError(f"mutmut {step} exited {proc.returncode}\n" + "\n".join(tail))
    return proc


def _cmd(args: argparse.Namespace) -> int:
    registry = load()
    if args.list:
        print(json.dumps(configured(registry)))
        return 0
    if not args.unit or args.out is None:
        print("mutate: UNIT and --out are required", file=sys.stderr)
        return 2
    return run(registry, args.unit, args.out, max_children=args.max_children)


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `mutate` command."""
    parser = sub.add_parser("mutate", help="run mutmut for one unit")
    parser.add_argument("unit", nargs="?")
    parser.add_argument("--max-children", type=int)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--list", action="store_true", help="units with [tool.mutmut], as JSON")
    parser.set_defaults(func=_cmd)
