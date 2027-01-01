# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port of a Frontier monster: its moves are written in the port file, what they hit with, what he
is hit on and his script come from the client."""

from __future__ import annotations

from dataclasses import replace

from mhfu import hitzone
from mhfu.findings import Finding
from mhfu_ai_script import ir

from ... import build, hit_tables, moves
from ...brain import frontier, frontier_hits, hurt, splice
from ...brain.own import Report
from ...build import Built
from ...data import Data
from ...donors import Donor, Grafted, Prepared, Tables
from ...manifest import Manifest, ManifestError, Source
from . import CLIENT, ENEMIES, UNPACKED, monster, unpacked

__all__ = ["DONOR"]


class _Frontier(Donor):
    def read(self, source: Source, data: Data) -> monster.Monster:
        folder = data.folder(UNPACKED)
        return monster.read(unpacked(folder, f"em{source.model:03d}.pac", ".unpacked"))

    def derives(self, port_manifest: Manifest) -> bool:
        return True

    def derived(self, port_manifest: Manifest, data: Data) -> tuple[Prepared, list[Finding]]:
        return Prepared(port_manifest), []

    def prepared(
        self, port_manifest: Manifest, data: Data, report: Report | None = None
    ) -> Prepared:
        species, source = port_manifest.port.host_species, port_manifest.source
        host = hit_tables.host_in(data.mhfu, species)
        if host is None:
            raise ManifestError(f"host species {species} has no hit tables of its own")
        overlay = data.mhfu.species_overlay(species)
        own = hitzone.own_set(hitzone.space(data.mhfu, species), overlay, species)
        client = frontier.Client.from_bytes(data.folder(CLIENT).read_bytes())
        port_manifest, brought = frontier_hits.carry(
            port_manifest,
            client,
            unpacked(data.folder(UNPACKED), ENEMIES, ".bin").read_bytes(),
            host,
            set() if own is None else hurt.heads_of(own),
        )
        if host.actions:
            frame = build.host(port_manifest, data)
            placed = self.read(source, data).layout(port_manifest, frame)
            lacking = range(len(host.actions), placed.capacity)
            rows = frontier_hits.action_rows(client, source.model, lacking)
            brought = replace(brought, actions=rows)
        return Prepared(port_manifest, brought)

    def graft(self, port_manifest: Manifest, data: Data, host: ir.Program) -> Grafted:
        brain = port_manifest.brain
        assert brain is not None
        translator = frontier.Translator(
            frontier.lift(data.folder(CLIENT), brain.donor, brain.entry),
            brain,
            moves.slots(port_manifest),
            moves.picks(port_manifest),
            moves.combo_ids(port_manifest),
        )
        return Grafted(splice.graft(host, translator))

    def tables(
        self, port_manifest: Manifest, data: Data, built: Built, report: Report | None = None
    ) -> Tables:
        return Tables()


DONOR = _Frontier()
