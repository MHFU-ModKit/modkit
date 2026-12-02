# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""tools/hooks.py: what it refuses in a row, and what it renders for hooks.cpp."""

from pathlib import Path
from typing import Any

import pytest
from modkit_testing import scripts

tool = scripts.load(Path(__file__).parents[1] / "tools" / "hooks.py")

DETOUR = {
    "site": "AI_TICK",
    "displaced": [0x27BDFFE0, 0xAFBF000C],
    "kind": "detour",
    "when": "quiet",
    "code": "eboot",
    "thread": "ai",
    "stub": "wrap.pre_detour",
    "args": 1,
    "module": "framework",
}
VTABLE = {
    **{key: DETOUR[key] for key in ("thread", "args", "module")},
    "site": "ENTITY.VTABLE",
    "slot": "OBJ_VTABLE.BRAIN",
    "kind": "vtable",
    "when": "now",
    "code": "data",
    "stub": "wrap.call_post",
}


def _parse(**rows: dict[str, Any]) -> list[Any]:
    return tool.parse({"hook": rows})


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({**DETOUR, "colour": 1}, "unknown"),
        ({key: value for key, value in DETOUR.items() if key != "args"}, "missing"),
        ({**DETOUR, "kind": "patch"}, "is not one of"),
        ({**DETOUR, "displaced": [0]}, "displaces"),
        ({**DETOUR, "slot": "OBJ_VTABLE.BRAIN"}, "slot"),
        ({**VTABLE, "slot": None}, "slot"),
        ({**DETOUR, "callee": "AI_TICK"}, "callee"),
        ({**DETOUR, "stub": "wrap.call_post"}, "wrap shape"),
        ({**DETOUR, "stub": "joint_fix"}, "wrap shape"),
    ],
)
def test_a_malformed_row_is_named(row: dict[str, Any], message: str) -> None:
    row = {key: value for key, value in row.items() if value is not None}
    with pytest.raises(ValueError, match=rf"hook\.ai_step: .*{message}"):
        _parse(ai_step=row)


@pytest.mark.parametrize("name", ["count", "AiStep", "ai-step"])
def test_a_row_name_is_a_lower_case_identifier_and_not_reserved(name: str) -> None:
    with pytest.raises(ValueError, match="lower-case"):
        _parse(**{name: DETOUR})


def test_an_unknown_table_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown table"):
        tool.parse({"hooks": {}})


def test_the_ids_follow_the_rows() -> None:
    ids = tool.render_ids(_parse(ai_step=DETOUR, em_brain=VTABLE))
    assert "MHFU_HOOK_AI_STEP,\n    MHFU_HOOK_EM_BRAIN,\n    MHFU_HOOK_COUNT" in ids


def test_a_row_renders_its_kind_timing_and_helpers() -> None:
    rows = tool.render_rows(_parse(ai_step=DETOUR, em_brain=VTABLE)).splitlines()
    assert rows[2] == (
        "{ ROW_DETOUR, WHEN_QUIET, 2, ROW_PRE, MHFU_AI_TICK, 0, 0, { 0x27BDFFE0u, 0xAFBF000Cu } },"
    )
    assert rows[4] == "{ ROW_VTABLE, WHEN_NOW, 1, ROW_BASE, 0, MHFU_OBJ_VTABLE_BRAIN, 0, { 0 } },"


def test_main_writes_both_files(tmp_path: Path) -> None:
    table = Path(__file__).parents[1] / "hooks.toml"
    assert tool.main([str(table), "-o", str(tmp_path)]) == 0
    count = len(tool.load(table))
    assert (tmp_path / "hooks.gen.inc").read_text().count("\n{ ROW_") == count
    assert "MHFU_HOOK_COUNT" in (tmp_path / "hooks.gen.h").read_text()
