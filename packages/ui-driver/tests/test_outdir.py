# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import subprocess
from pathlib import Path

import pytest
from ui_driver.outdir import outside_repos


def test_an_unignored_work_tree_is_refused(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("kept/\n")
    with pytest.raises(ValueError, match="does not ignore"):
        outside_repos(repo / "runs/one")
    assert not (repo / "runs").exists()
    assert outside_repos(repo / "kept/one").is_dir()
    assert outside_repos(tmp_path / "outside/one").is_dir()
