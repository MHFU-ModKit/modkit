# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`modkit-ci mutate`: mutmut's output parsed, and one real run on a tiny package."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from modkit_ci import mutate, registry
from modkit_ci.cli import main

SEP = mutate._CLASS_SEP

SHOWN = f"""# mypkg.mod.x{SEP}Box{SEP}area__mutmut_1: survived
--- src/mypkg/mod.py
+++ src/mypkg/mod.py
@@ -1,3 +1,3 @@
 def area(self):
     width = self.width
-    return width * self.height
+    return width + self.height
"""

LISTING = f"""    mypkg.mod.x_top__mutmut_1: killed
    mypkg.mod.x_top__mutmut_2: survived
    mypkg.mod.x{SEP}Box{SEP}area__mutmut_1: survived
    mypkg.mod.x_top__mutmut_3: timeout
    mypkg.mod.x_top__mutmut_4: no tests
"""

MODULE = """\
class Box:
    def __init__(self, width, height):
        self.width = width
        self.height = height

    def area(self):
        width = self.width
        return width * self.height


def top(value):
    return value


class Made:
    @classmethod
    def make(cls):
        width = 1
        return width * 2
"""

# mutmut's snippet of a decorated method starts at the decorator; context starts at line 2
SHOWN_CLASSMETHOD = f"""# mypkg.mod.x{SEP}Made{SEP}make__mutmut_1: survived
--- src/mypkg/mod.py
+++ src/mypkg/mod.py
@@ -2,3 +2,3 @@
 def make(cls):
     width = 1
-    return width * 2
+    return width / 2
"""


def test_parse_results() -> None:
    assert mutate.parse_results("noise\n" + LISTING) == {
        "mypkg.mod.x_top__mutmut_1": "killed",
        "mypkg.mod.x_top__mutmut_2": "survived",
        f"mypkg.mod.x{SEP}Box{SEP}area__mutmut_1": "survived",
        "mypkg.mod.x_top__mutmut_3": "timeout",
        "mypkg.mod.x_top__mutmut_4": "no tests",
    }


@pytest.mark.parametrize(
    ("name", "function"),
    [
        ("mypkg.mod.x_top__mutmut_12", "top"),
        ("mypkg.mod.x__private__mutmut_1", "_private"),
        (f"mypkg.mod.x{SEP}Box{SEP}area__mutmut_1", "Box.area"),
        (f"mypkg.mod.x{SEP}Box{SEP}__init____mutmut_2", "Box.__init__"),
    ],
)
def test_function_of(name: str, function: str) -> None:
    assert mutate.function_of(name) == function


def test_parse_diff_first_changed_line() -> None:
    file, offset, diff = mutate.parse_diff(SHOWN)
    assert (file, offset) == ("src/mypkg/mod.py", 3)
    assert diff.startswith("--- src/mypkg/mod.py") and "# mypkg" not in diff


def test_survivor_line_is_in_the_file(tmp_path: Path) -> None:
    (tmp_path / "src/mypkg").mkdir(parents=True)
    (tmp_path / "src/mypkg/mod.py").write_text(MODULE, encoding="utf-8")
    record = mutate.survivor(tmp_path, f"mypkg.mod.x{SEP}Box{SEP}area__mutmut_1", SHOWN)
    assert record["function"] == "Box.area"
    assert record["line"] == 8  # the `return` line of area
    assert record["file"] == "src/mypkg/mod.py"


def test_survivor_line_of_a_classmethod(tmp_path: Path) -> None:
    (tmp_path / "src/mypkg").mkdir(parents=True)
    (tmp_path / "src/mypkg/mod.py").write_text(MODULE, encoding="utf-8")
    record = mutate.survivor(
        tmp_path, f"mypkg.mod.x{SEP}Made{SEP}make__mutmut_1", SHOWN_CLASSMETHOD
    )
    assert record["line"] == MODULE.splitlines().index("        return width * 2") + 1


def test_survivor_unknown_function_has_no_line(tmp_path: Path) -> None:
    (tmp_path / "src/mypkg").mkdir(parents=True)
    (tmp_path / "src/mypkg/mod.py").write_text("x = 1\n", encoding="utf-8")
    assert mutate.survivor(tmp_path, "mypkg.mod.x_gone__mutmut_1", SHOWN)["line"] is None


@pytest.fixture
def reg(registry_root: Path) -> registry.Registry:
    pyproject = registry_root / "packages/alpha/pyproject.toml"
    pyproject.write_text("[project]\n\n[tool.mutmut]\nsource_paths = []\n", encoding="utf-8")
    (registry_root / "packages/alpha/src/mypkg").mkdir(parents=True)
    (registry_root / "packages/alpha/src/mypkg/mod.py").write_text(MODULE, encoding="utf-8")
    return registry.load(registry_root)


@pytest.fixture
def mutmut(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        seen.append(list(args))
        out = {"results": LISTING, "show": SHOWN}.get(args[0], "")
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(mutate, "run_mutmut", fake)
    return seen


def test_configured_units(reg: registry.Registry) -> None:
    assert mutate.configured(reg) == ["alpha"]


def test_run_writes_survivors(
    reg: registry.Registry, mutmut: list[list[str]], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    assert mutate.run(reg, "alpha", out, max_children=3) == 0
    assert mutmut[0] == ["run", "--max-children", "3"]
    report = json.loads((out / "survivors-alpha.json").read_text(encoding="utf-8"))
    assert report["counts"] == {
        "killed": 1,
        "survived": 2,
        "timeout": 1,
        "suspicious": 0,
        "skipped": 0,
        "no_tests": 1,
        "total": 5,
    }
    assert [item["function"] for item in report["survivors"]] == ["top", "Box.area"]
    assert report["mutmut"]


def test_run_without_max_children(
    reg: registry.Registry, mutmut: list[list[str]], tmp_path: Path
) -> None:
    assert mutate.run(reg, "alpha", tmp_path) == 0
    assert mutmut[0] == ["run"]


def test_survivors_are_not_a_failure(
    reg: registry.Registry, mutmut: list[list[str]], tmp_path: Path
) -> None:
    assert mutate.run(reg, "alpha", tmp_path) == 0


def test_mutmut_failure_is_one(
    reg: registry.Registry, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 2, "", "boom")

    monkeypatch.setattr(mutate, "run_mutmut", broken)
    assert mutate.run(reg, "alpha", tmp_path) == 1
    assert not (tmp_path / "survivors-alpha.json").exists()


def test_unknown_and_unconfigured(
    reg: registry.Registry, mutmut: list[list[str]], tmp_path: Path
) -> None:
    assert mutate.run(reg, "nope", tmp_path) == 1
    assert mutate.run(reg, "beta", tmp_path) == 1
    assert mutmut == []


def test_stale_mutants_removed(
    reg: registry.Registry, mutmut: list[list[str]], tmp_path: Path
) -> None:
    stale = reg.root / "packages/alpha/mutants"
    stale.mkdir()
    (stale / "old").write_text("x", encoding="utf-8")
    assert mutate.run(reg, "alpha", tmp_path) == 0
    assert not stale.exists()


def test_data_env_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MHFU_DATA", "/x")
    monkeypatch.setenv("MHP3RD_DATA", "/y")
    monkeypatch.setenv("KEEP_ME", "1")
    env = mutate._env()
    assert "MHFU_DATA" not in env and "MHP3RD_DATA" not in env and env["KEEP_ME"] == "1"


def test_cli(
    reg: registry.Registry,
    mutmut: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(reg.root)
    assert main(["mutate", "--list"]) == 0
    assert json.loads(capsys.readouterr().out) == ["alpha"]
    assert main(["mutate", "alpha"]) == 2
    assert main(["mutate", "alpha", "--max-children", "2", "--out", str(tmp_path)]) == 0
    assert mutmut[0] == ["run", "--max-children", "2"]


def test_real_run_on_a_tiny_package(registry_root: Path, tmp_path: Path) -> None:
    unit = registry_root / "packages/alpha"
    (unit / "src/tiny").mkdir(parents=True)
    (unit / "tests").mkdir()
    (unit / "src/tiny/__init__.py").write_text(
        "def pick(flag):\n    if flag:\n        return 1\n    return 2\n", encoding="utf-8"
    )
    (unit / "tests/test_tiny.py").write_text(
        "from tiny import pick\n\n\ndef test_pick():\n    assert pick(True) == 1\n",
        encoding="utf-8",
    )
    (unit / "pyproject.toml").write_text(
        '[project]\nname = "tiny"\n\n[tool.mutmut]\nsource_paths = ["src/tiny"]\n'
        'pytest_add_cli_args_test_selection = ["tests"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert mutate.run(registry.load(registry_root), "alpha", out) == 0
    report = json.loads((out / "survivors-alpha.json").read_text(encoding="utf-8"))
    counts = report["counts"]
    assert counts["killed"] >= 1 and counts["survived"] >= 1
    assert all(item["function"] == "pick" for item in report["survivors"])
    assert {item["line"] for item in report["survivors"]} <= {2, 3, 4}
