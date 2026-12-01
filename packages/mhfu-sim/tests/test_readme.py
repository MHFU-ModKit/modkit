# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from pathlib import Path

import pytest

README = Path(__file__).parents[1] / "README.md"


def fence(language: str) -> str:
    found = re.findall(
        rf"^```{language}\n(.*?)^```$", README.read_text(encoding="utf-8"), re.S | re.M
    )
    assert len(found) == 1
    return str(found[0])


def test_the_readme_example_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "mods").mkdir()
    (tmp_path / "mods" / "my_mod.lua").write_text(fence("lua"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    exec(fence("python"), {})
