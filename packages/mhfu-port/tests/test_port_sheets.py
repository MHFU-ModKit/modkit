# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lagombi's spliced brain as combat sheets. Needs both games' files."""

import dataclasses
from fractions import Fraction

import pytest
from mhfu import checkout
from mhfu_ai_script import combat, combat_testing, ir, refs
from mhfu_port import manifest
from mhfu_port.brain import own
from mhfu_port.brain.report import splice_report
from mhfu_port.data import Data


@pytest.fixture(scope="module")
def expanded(data: Data):
    return own.expand(manifest.load(checkout.ports() / "lagombi.toml"), data)[0].manifest


@pytest.fixture(scope="module")
def spliced(data: Data, expanded):
    program = splice_report(expanded, data).built.program
    return program, combat.read(program)


def test_nothing_of_it_is_dropped(spliced):
    program, model = spliced
    assert combat_testing.missing(program, model) == []
    assert combat_testing.wrong_passed(program, model) == []


def test_the_bytes_play_what_its_table_says(spliced):
    assert combat_testing.column_differences(*spliced) == []


def test_the_way_of_every_sheet_leads_to_it(spliced):
    assert combat_testing.lost_ways(*spliced) == []


def test_every_table_takes_a_situation_by_a_donor_s_address(data, expanded, spliced):
    program, model = spliced
    index = ir.Index(program)
    new = [sheet.id for sheet in model.sheets if not refs.is_native(sheet.id)]
    origins = [index.node(one).origin or "" for one in new]
    assert len(new) > 2 and all(map(refs.is_native, origins))
    table = {f"copy {at}": {"of": one, "when": "if_quest_flag"} for at, one in enumerate(origins)}
    brain = dataclasses.replace(expanded.brain, table=table)
    report = splice_report(dataclasses.replace(expanded, brain=brain), data)
    assert [one.message for one in report.findings if one.code.startswith("CELL")] == []
    made = {node.origin for node in report.built.program.nodes()}
    assert made >= {f"{name}/{one['of']}" for name, one in table.items()}


def branches(program: ir.Program) -> dict[str, dict[str, Fraction]]:
    """Each branch's part of the draws, by the donor's addresses of its column and its own."""
    index = ir.Index(program)
    out: dict[str, dict[str, Fraction]] = {}
    for sheet in combat.read(program).sheets:
        for row in sheet.rows:
            for at, cell in row.cells.items():
                pick = sheet.columns[at].pick
                if pick and (origin := index.node(pick).origin):
                    names = {index.node(one.node).origin or "": one.share for one in cell.weights}
                    out.setdefault(origin, {}).update(names)
    return out


def test_every_column_of_the_donor_takes_a_share(data, expanded, spliced):
    set_ = {
        pick: {list(shares)[number % len(shares)]: number % 31 + 1}
        for number, (pick, shares) in enumerate(branches(spliced[0]).items())
    }
    brain = dataclasses.replace(expanded.brain, cells=set_)
    rested = {"if_tired": False, "if_stamina_low": False}
    for changed in (brain, dataclasses.replace(brain, fatigue=False, when=rested)):
        report = splice_report(dataclasses.replace(expanded, brain=changed), data)
        assert [one for one in report.findings if one.level == "error"] == []
        left = {one.message for one in report.findings if one.code.startswith("CELL")}
        after = branches(report.built.program)
        assert len(after) > 5 and len(left) == len(set_) - len(after)
        for pick, shares in after.items():
            assert set_[pick].items() <= {key: int(one * 32) for key, one in shares.items()}.items()
