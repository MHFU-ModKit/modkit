# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The duplicates command against throwaway repos."""

from __future__ import annotations

from typing import TYPE_CHECKING

from modkit_ci import cli, duplicates

if TYPE_CHECKING:
    from conftest import GitRepo


def block(name: str) -> str:
    """A function whose five-line body is the same whatever its name."""
    return (
        f"def {name}(values):\n    total = 0\n    for value in values:\n"
        "        total += value * 2\n        total -= 1\n    return total\n"
    )


def test_split() -> None:
    paths = ["pkg/src/a.py", "pkg/tests/test_a.py", "pkg/tests/fixtures/f.py", "app/conftest.py"]
    assert duplicates.split(paths) == (
        ["pkg/src/a.py"],
        ["pkg/tests/test_a.py", "pkg/tests/fixtures/f.py", "app/conftest.py"],
    )


def test_distinct_code_passes(git_repo: GitRepo) -> None:
    git_repo.commit({"a.py": block("one"), "b.py": "VALUE = 1\n"}, "feat(x): a")
    assert cli.main(["duplicates"]) == 0


def test_a_copied_source_block_fails(git_repo: GitRepo) -> None:
    git_repo.commit({"a.py": block("one"), "b.py": block("two")}, "feat(x): a")
    assert cli.main(["duplicates"]) != 0


def test_a_copied_test_block_fails(git_repo: GitRepo) -> None:
    files = {"tests/test_a.py": block("one"), "tests/test_b.py": block("two")}
    git_repo.commit(files, "feat(x): a")
    assert cli.main(["duplicates"]) != 0


def test_a_test_may_repeat_a_source(git_repo: GitRepo) -> None:
    git_repo.commit({"a.py": block("one"), "tests/test_a.py": block("two")}, "feat(x): a")
    assert cli.main(["duplicates"]) == 0


def test_untracked_files_are_not_read(git_repo: GitRepo) -> None:
    git_repo.commit({"a.py": block("one")}, "feat(x): a")
    (git_repo.path / "b.py").write_text(block("two"))
    assert cli.main(["duplicates"]) == 0
