# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import tomllib
from pathlib import Path

import pytest
from mhfu_sim import files
from mhfu_sim.world import World

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_a_checkout_reads_in_place() -> None:
    assert files.framework() == files.CHECKOUT
    assert [path.name for path in files.declarations()] == [
        "mhfu.d.lua",
        "monster-ai.d.lua",
        "village-npc.d.lua",
    ]
    assert files.libraries()[0] == files.CHECKOUT / "lua" / "lib"
    assert files.prelude().is_file()
    assert files.sandbox().is_file()


def test_a_wheel_reads_its_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "PACKAGED", tmp_path)
    assert files.framework() == tmp_path
    assert files.declarations() == []


def test_the_wheel_carries_every_file_the_sim_reads() -> None:
    """The force-include list is the checkout's dirs and files, laid out as there."""
    wheel = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
    carried = wheel["targets"]["wheel"]["force-include"]
    root = files.CHECKOUT.parent
    read = [
        *(
            path
            for pattern in ("lua/meta", "modules/*/meta")
            for path in files.CHECKOUT.glob(pattern)
        ),
        *files.libraries(),
        files.sandbox(),
    ]
    expected = {
        f"../../{path.relative_to(root)}": f"mhfu_sim/{path.relative_to(root)}" for path in read
    }
    assert carried == expected


def test_a_broken_prelude_stops_the_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "_prelude.lua").write_text("x = = 1", encoding="utf-8")
    monkeypatch.setattr(files, "prelude", lambda: tmp_path / "_prelude.lua")
    with pytest.raises(RuntimeError, match="unexpected symbol"):
        World()
