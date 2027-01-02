# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a port's manifest comes to, on the thread that derives: its brain for the Brain tab, and
everything `mhfu-port inject` writes of it. No toolkit."""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Generic, NamedTuple, TypeVar

from mhfu.findings import Finding
from mhfu_ai_script import brainfile, ir
from mhfu_ai_script.build import Built
from mhfu_port import build, donors
from mhfu_port.brain import cells as port_cells
from mhfu_port.brain.report import SpliceReport, compile_brain, splice_report
from mhfu_port.brain.report import brain_file as spliced_file
from mhfu_port.build import Built as Model
from mhfu_port.data import Data
from mhfu_port.donors import Prepared
from mhfu_port.manifest import Manifest

from mhfu_studio.monster import brain_edit

Kept = TypeVar("Kept")


@dataclass(frozen=True)
class PortBrain:
    """The open port's own brain, the splice of its `[brain]`; `errors` say why there is none."""

    built: Built | None = None
    brain_file: brainfile.BrainFile | None = None
    errors: tuple[str, ...] = ()
    misfits: tuple[str, ...] = ()
    """What the manifest sets in a combat table and has no place there."""
    moves: port_cells.Moves = field(default_factory=dict)
    """The port's own moves, which a combo can play."""
    stalls: frozenset[str] = frozenset()
    """`brain_edit.stalls_of` its script."""

    @property
    def program(self) -> ir.Program | None:
        return None if self.built is None else self.built.program


class Made(NamedTuple):
    """A port built for the memory stick."""

    prepared: Prepared
    model: Model
    brain: Built | None
    """The script of its `[brain]`."""


def _errors(report: SpliceReport) -> tuple[str, ...]:
    return tuple(str(finding) for finding in report.findings if finding.level == "error")


_TABLES = ("cells", "combo", "table")
"""The keys of a `[brain]` that say what is set in the combat tables."""


class _Last(Generic[Kept]):
    """What `make` gave for the last manifest, as long as only its combat tables change."""

    def __init__(self, make: Callable[[Manifest, Data], Kept]) -> None:
        self._make = make
        self._held: tuple[Manifest, Data, Kept] | None = None

    def __call__(self, manifest: Manifest, games: Data) -> Kept:
        plain = _with_tables(manifest, None)
        if self._held is None or self._held[:2] != (plain, games):
            self._held = (plain, games, self._make(copy.deepcopy(plain), games))
        return self._held[2]


def _with_tables(manifest: Manifest, other: Manifest | None) -> Manifest:
    """`manifest` with what is set in the combat tables of `other`, None for nothing."""
    if manifest.brain is None:
        return manifest
    source = None if other is None else other.brain
    own = {key: {} if source is None else getattr(source, key) for key in _TABLES}
    return dataclasses.replace(manifest, brain=dataclasses.replace(manifest.brain, **own))


def _derive(manifest: Manifest, games: Data) -> tuple[Manifest, Sequence[Finding]]:
    prepared, said = donors.of_port(manifest).derived(manifest, games)
    return prepared.manifest, said


def _model(manifest: Manifest, games: Data) -> tuple[Prepared, Model]:
    prepared = donors.of_port(manifest).prepared(manifest, games)
    return prepared, build.build(prepared.manifest, games)


class PortMaker:
    """What the donor derives, and the model, take longest and stay while only the combat tables
    change."""

    def __init__(self) -> None:
        self._derived = _Last(_derive)
        self._model = _Last(_model)

    def splice(self, manifest: Manifest, games: Data) -> PortBrain:
        """What `mhfu-port splice` builds of a manifest with a `[brain]`."""
        plain, derived = self._derived(manifest, games)
        manifest = _with_tables(plain, manifest)
        report = splice_report(manifest, games, derived)
        if errors := _errors(report):
            return PortBrain(errors=errors)
        misfits = brain_edit.misfits_of(report.findings)
        return PortBrain(
            report.built,
            spliced_file(report, manifest),
            misfits=tuple(misfits.values()),
            moves=report.spliced.moves,
            stalls=brain_edit.stalls_of(report.findings),
        )

    def make(self, manifest: Manifest, games: Data) -> Made:
        """What `mhfu-port inject` builds of it; ValueError with the first error of its script."""
        prepared, model = self._model(manifest, games)
        full = _with_tables(prepared.manifest, manifest)
        prepared = dataclasses.replace(prepared, manifest=full)
        if full.brain is None:
            return Made(prepared, model, None)
        report = splice_report(full, games)
        if errors := _errors(report):
            raise ValueError(errors[0])
        return Made(prepared, model, compile_brain(report, full, games.mhfu))
