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
WORD = {**DETOUR, "kind": "word", "displaced": [0x27BDFFE0], "stub": "joint_fix"}
CALL = {
    **{key: DETOUR[key] for key in ("when", "code", "thread", "args", "module")},
    "site": "OVERLAY_LOAD_CALL",
    "callee": "AI_TICK",
    "kind": "call",
    "stub": "wrap.pre_call_post",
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
        ({**DETOUR, "stub": "wrap.magic"}, "no wrap shape and no builder"),
        ({**VTABLE, "stub": "wrap.pre_detour"}, "a builder or a wrap shape that calls"),
        ({**WORD, "stub": "wrap.pre_call"}, "a builder or a wrap shape that calls"),
        ({**DETOUR, "original": "AI_TICK"}, "an original belongs to vtable rows"),
        ({**VTABLE, "original": "NO_SUCH_KEY"}, "is no addresses.toml key"),
        ({**VTABLE, "original": "OBJ_VTABLE.BRAIN"}, "is no addresses.toml key"),
    ],
)
def test_a_malformed_row_is_named(row: dict[str, Any], message: str) -> None:
    row = {key: value for key, value in row.items() if value is not None}
    with pytest.raises(ValueError, match=rf"hook\.ai_step: .*{message}"):
        _parse(ai_step=row)


@pytest.mark.parametrize("name", [*(name.lower() for name in tool.RESERVED), "AiStep", "ai-step"])
def test_a_row_name_is_a_lower_case_identifier_and_not_reserved(name: str) -> None:
    with pytest.raises(ValueError, match="lower-case"):
        _parse(**{name: DETOUR})


@pytest.mark.parametrize("member", ["MHFU_HOOK_LATE", "MHFU_HOOK_LATE = 0x5", "LATE = 5"])
def test_a_status_without_its_decimal_value_is_refused(tmp_path: Path, member: str) -> None:
    header = tmp_path / "hooks.h"
    header.write_text(
        f"typedef enum {{\n    MHFU_HOOK_OK = 0, /* fine */\n    {member},\n}} mhfu_hook_rc_t;"
    )
    with pytest.raises(ValueError, match=f"'{member}' is no MHFU_HOOK_<NAME> = <decimal>"):
        tool.statuses(header)


def test_an_unknown_table_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown table"):
        tool.parse({"hooks": {}})


def test_the_ids_follow_the_rows() -> None:
    ids = tool.render_ids(_parse(ai_step=DETOUR, em_brain=VTABLE))
    assert "MHFU_HOOK_AI_STEP,\n    MHFU_HOOK_EM_BRAIN,\n    MHFU_HOOK_COUNT" in ids


@pytest.mark.parametrize(
    ("row", "helpers"),
    [
        (DETOUR, {"pre"}),
        (CALL, {"pre", "post"}),
        (VTABLE, {"post", "base"}),
        ({**VTABLE, "stub": "wrap.call_only"}, {"call", "base"}),
        ({**VTABLE, "stub": "em_vhook.query"}, {"base", "at"}),
        (WORD, {"at"}),
        ({**WORD, "stub": "function"}, {"call"}),
    ],
)
def test_a_row_names_the_helpers_its_site_hands_over(
    row: dict[str, Any], helpers: set[str]
) -> None:
    (hook,) = _parse(ai_step=row)
    assert hook.helpers == helpers


def test_a_row_renders_its_kind_timing_helpers_and_builder() -> None:
    rows = tool.render_rows(
        _parse(ai_step=DETOUR, em_brain=VTABLE, em_query={**VTABLE, "stub": "em_vhook.query"})
    ).splitlines()
    assert rows[2] == (
        "{ ROW_DETOUR, WHEN_QUIET, 2, ROW_PRE, MHFU_AI_TICK, 0, 0, "
        "{ 0x27BDFFE0u, 0xAFBF000Cu }, 0 },"
    )
    assert rows[4] == (
        "{ ROW_VTABLE, WHEN_NOW, 1, ROW_POST | ROW_BASE, 0, MHFU_OBJ_VTABLE_BRAIN, 0, { 0 }, 0 },"
    )
    assert rows[6] == (
        "{ ROW_VTABLE, WHEN_NOW, 1, ROW_BASE | ROW_AT, 0, MHFU_OBJ_VTABLE_BRAIN, 0, { 0 }, "
        "mhfu_em_build_query },"
    )


def test_an_original_is_kept_but_not_rendered() -> None:
    (named,) = _parse(em_brain={**VTABLE, "original": "NPC_BRAIN"})
    assert named.original == "NPC_BRAIN"
    assert tool.render_rows([named]) == tool.render_rows(_parse(em_brain=VTABLE))


def test_the_ids_declare_the_builders_the_rows_name() -> None:
    ids = tool.render_ids(_parse(ai_step=WORD, em_brain=VTABLE, joint=WORD))
    assert ids.count("mhfu_hook_build_fn") == 1
    assert "mhfu_hook_build_fn mhfu_joint_fix_build;" in ids


def test_main_writes_both_files(tmp_path: Path) -> None:
    table = Path(__file__).parents[1] / "hooks.toml"
    assert tool.main([str(table), "-o", str(tmp_path)]) == 0
    count = len(tool.load(table))
    assert (tmp_path / "hooks.gen.inc").read_text().count("\n{ ROW_") == count
    assert "MHFU_HOOK_COUNT" in (tmp_path / "hooks.gen.h").read_text()
