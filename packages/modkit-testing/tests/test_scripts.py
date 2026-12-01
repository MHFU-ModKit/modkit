# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from modkit_testing import scripts


def test_loads_a_script(tmp_path: Path) -> None:
    (tmp_path / "tool.py").write_text("ANSWER = 42\n", encoding="utf-8")
    module = scripts.load(tmp_path / "tool.py")
    assert (module.__name__, module.ANSWER) == ("tool", 42)


def test_rejects_a_missing_script(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        scripts.load(tmp_path / "absent.py")
