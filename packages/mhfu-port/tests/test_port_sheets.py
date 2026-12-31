# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lagombi's spliced brain as combat sheets. Needs both games' files."""

import pytest
from mhfu import checkout
from mhfu_ai_script import combat, combat_testing
from mhfu_port import manifest
from mhfu_port.brain import own
from mhfu_port.brain.report import splice_report
from mhfu_port.data import Data


@pytest.fixture(scope="module")
def spliced(data: Data):
    prepared, derived = own.expand(manifest.load(checkout.ports() / "lagombi.toml"), data)
    port_manifest = prepared.manifest
    program = splice_report(port_manifest, data, derived).built.program
    return program, combat.read(program)


def test_nothing_of_it_is_dropped(spliced):
    program, model = spliced
    assert combat_testing.missing(program, model) == []
    assert combat_testing.wrong_passed(program, model) == []


def test_the_bytes_play_what_its_table_says(spliced):
    assert combat_testing.column_differences(*spliced) == []


def test_the_way_of_every_sheet_leads_to_it(spliced):
    assert combat_testing.lost_ways(*spliced) == []
