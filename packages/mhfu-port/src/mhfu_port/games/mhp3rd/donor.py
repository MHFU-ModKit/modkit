# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port of an MHP3rd monster: its moves, brain and tables are derived from the game's files."""

from __future__ import annotations

from mhfu.findings import Finding
from mhfu_ai_script import ir
from mhfu_ai_script import vars as script_vars

from ... import moves, p3monster
from ...brain import charge, fatigue, look, own, p3, splice
from ...brain.own import Report
from ...build import Built
from ...data import Data
from ...donors import Donor, Grafted, Prepared, Tables
from ...manifest import Manifest, Source, own_name

__all__ = ["DONOR"]


class _Mhp3rd(Donor):
    def read(self, source: Source, data: Data) -> p3monster.Monster:
        return p3monster.read(source, data)

    def derives(self, port_manifest: Manifest) -> bool:
        """A `[brain]` with own moves the manifest does not define itself has spare records."""
        brain = port_manifest.brain
        return brain is not None and any(
            own_name(pair) not in port_manifest.moves for pair in own.pairs(brain)
        )

    def derived(self, port_manifest: Manifest, data: Data) -> tuple[Manifest, list[Finding]]:
        return own.expand(port_manifest, data)

    def prepared(
        self, port_manifest: Manifest, data: Data, report: Report | None = None
    ) -> Prepared:
        return Prepared(own.expanded(port_manifest, data, report))

    def graft(self, port_manifest: Manifest, data: Data, host: ir.Program) -> Grafted:
        brain = port_manifest.brain
        assert brain is not None
        overlay = data.mhfu.species_overlay(port_manifest.port.host_species)
        stamina, tiring = fatigue.table(port_manifest, data)
        charging, powered = charge.table(port_manifest, data)
        spliced = splice.splice(
            p3.lift(data.p3rd, brain.donor, brain.slot),
            host,
            brain,
            script_vars.survey(host, overlay),
            moves.slots(port_manifest),
            overlay,
            charging.named if charging is not None else (),
            moves.picks(port_manifest),
            moves.combo_ids(port_manifest),
            moves.stands(port_manifest),
        )
        return Grafted(spliced, [*tiring, *powered], stamina, charging)

    def tables(
        self, port_manifest: Manifest, data: Data, built: Built, report: Report | None = None
    ) -> Tables:
        stamina = fatigue.expanded(port_manifest, data, report)
        charging = charge.expanded(port_manifest, data, report)
        looking = look.expanded(port_manifest, data, built, report)
        return Tables(
            None if stamina is None else stamina.module(),
            None if charging is None else charging.module(),
            None if looking is None else looking.module(),
        )


DONOR = _Mhp3rd()
