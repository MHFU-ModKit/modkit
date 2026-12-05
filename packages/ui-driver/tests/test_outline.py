# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from ui_driver.outline import line, outline, quoted, walk


def test_quoted_is_one_line_and_cut() -> None:
    assert quoted('say "hi"\n  there') == "\"say 'hi' there\""
    assert quoted("x" * 70) == '"' + "x" * 57 + '..."'


def test_a_line_says_target_role_text_items_and_state() -> None:
    node = {
        "path": "panel/count",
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
        'panel/count [number] "3" 5 rows, current "row 2" hidden disabled checked read-only focused'
        " = 3 (0..9)"
    )
    assert line({"ref": "w4", "role": "check", "state": {"checked": False, "value": True}}) == (
        "w4 [check] unchecked"
    )
    assert line({}) == "? [?]"


def test_outline_indents_children() -> None:
    tree = [{"path": "top", "role": "window", "children": [{"path": "top/in", "role": "button"}]}]
    assert outline(tree) == "top [window]\n  top/in [button]"
    assert [node["path"] for node in walk(tree)] == ["top", "top/in"]


def test_a_shared_path_shows_as_refs() -> None:
    twins = [{"path": "top/twin", "ref": f"w{number}", "role": "button"} for number in (2, 3)]
    tree = [{"path": "top", "ref": "w1", "role": "window", "children": twins}]
    assert outline(tree) == "top [window]\n  w2 [button]\n  w3 [button]"
