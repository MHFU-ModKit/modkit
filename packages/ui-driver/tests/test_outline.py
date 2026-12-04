# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from ui_driver.outline import line, outline, quoted, walk


def test_quoted_is_one_line_and_cut() -> None:
    assert quoted('say "hi"\n  there') == "\"say 'hi' there\""
    assert quoted("x" * 70) == '"' + "x" * 57 + '..."'


def test_a_line_says_name_role_text_items_and_state() -> None:
    node = {
        "name": "count",
        "role": "number",
        "text": "3",
        "items": {"count": 5, "unit": "rows", "current": "row 2"},
        "state": {
            "visible": False,
            "enabled": False,
            "checked": True,
            "read_only": True,
            "focused": True,
            "value": 3,
            "range": [0, 9],
        },
    }
    assert line(node) == (
        'count [number] "3" 5 rows, current "row 2" hidden disabled checked read-only focused'
        " = 3 (0..9)"
    )
    assert line({"ref": "w4", "role": "check", "state": {"checked": False, "value": True}}) == (
        "w4 [check] unchecked"
    )
    assert line({}) == "? [?]"


def test_outline_indents_children() -> None:
    tree = [{"name": "top", "role": "window", "children": [{"name": "inner", "role": "button"}]}]
    assert outline(tree) == "top [window]\n  inner [button]"
    assert [node["name"] for node in walk(tree)] == ["top", "inner"]
