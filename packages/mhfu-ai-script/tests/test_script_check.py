# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu_ai_script.check import finding_at, node_of


def test_node_finding_targets_the_node():
    finding = finding_at("warning", "P3_X", "text here", "n3", "call_3")
    assert (node_of(finding), finding.where, finding.target) == ("n3", "call_3", ("node", "n3"))


def test_item_finding_targets_the_routine():
    finding = finding_at("warning", "P3_X", "text here", item="call_3")
    assert node_of(finding) is None and finding.target == ("routine", "call_3")


def test_bare_finding_has_no_target():
    finding = finding_at("error", "DECODE", "bad")
    assert (node_of(finding), finding.where, finding.target) == (None, "", None)
