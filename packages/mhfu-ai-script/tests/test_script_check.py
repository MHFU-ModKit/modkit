# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu_ai_script.check import Finding


def test_line_with_item():
    finding = Finding("warning", "P3_X", "text here", item="call_3")
    assert finding.line() == "warning P3_X call_3: text here"


def test_line_without_item():
    assert Finding("error", "DECODE", "bad").line() == "error   DECODE: bad"
