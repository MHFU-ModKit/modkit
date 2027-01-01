# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The one path from a brain file to a stick container: the row's lift, the file's edits applied,
the result vetted, laid out and packed.

    built = build.compile(bf, game, 75)       # `lift=` a cached lift, `intel=` the species' intel
    built.findings, built.ok                  # apply's DOC_* findings, then the checks
    built.container, built.id                 # None while a finding is an error
    stick.ship(built, root)

The CLI and the studio both call `compile`. Per gesture the studio keeps the lift and passes it
back, so only apply, assemble and check run (em75: tens of ms, em01: about two seconds, most of
it the run budget). Nothing here writes: `stick.ship` and `script_push.push` take a `Built`.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from mhfu.files import Extracted, em_label
from mhfu.findings import Finding

from mhfu_ai_script import asm, check, container, draw, editset, ir, stick
from mhfu_ai_script import lift as lifting
from mhfu_ai_script.budget import Budget
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.disasm import Scripts
from mhfu_ai_script.editset import Applied, EditSet

if TYPE_CHECKING:
    from mhfu.em.intel import SpeciesIntel

    from mhfu_ai_script.brainfile import BrainFile

__all__ = ["Built", "compile", "lift_row"]


@dataclass
class Built:
    """What a row's edits come to."""

    row: int
    lift: ir.Program
    """The game's own program of the row."""
    edits: EditSet
    applied: Applied
    findings: list[Finding]
    """Apply's, then the checks'; each level `error`, `warning` or `info`."""
    image: asm.Image | None = None
    """The program laid out; None when it cannot be (an `ASSEMBLE` finding)."""
    container: bytes | None = None
    """The stick container; None while a finding is an error."""
    id: int | None = None
    """The container's id, the first 4 bytes of the image's SHA-1: what the installer carries."""

    @property
    def program(self) -> ir.Program:
        """Resolved, so it assembles as it is; the lift itself when nothing was edited."""
        return self.applied.program

    @property
    def ok(self) -> bool:
        return not any(finding.level == "error" for finding in self.findings)

    runs: Budget | None = field(default=None, repr=False)

    @property
    def budget(self) -> Budget:
        """The run budget of the program, the one the checks used, else built when asked for: it
        is the slow part of a check."""
        if self.runs is None:
            self.runs = Budget(self.program)
        return self.runs

    @classmethod
    def from_lift(
        cls, lift: ir.Program, edit_set: EditSet, intel: SpeciesIntel | None = None
    ) -> Built:
        """`edit_set` applied to `lift`, vetted and packed. `edit_set` is for `lift`'s row, or lists
        it in `also`; anything else is a DOC_BUILD finding."""
        applied = editset.apply(lift, edit_set)
        findings = list(applied.findings)
        program = applied.program
        try:
            image = asm.assemble(program)
        except asm.AssembleError as error:
            findings.append(finding_at("error", "ASSEMBLE", str(error)))
            return cls(lift.row, lift, edit_set, applied, findings)
        runs = None
        if program is not lift:  # nothing edited, nothing for the checks to hold to the rules
            runs = Budget(program)
            chosen = _arms_of(program, applied.shares)
            findings += [
                finding
                for finding in check.check(program, image, runs)
                if finding.code != "WEIGHT_ZERO" or check.node_of(finding) not in chosen
            ]
            if intel is not None:
                findings += _pairs(program, applied.touched, intel)
        built = cls(lift.row, lift, edit_set, applied, findings, image, runs=runs)
        if built.ok:
            built.container = stick.build(program, image)
            built.id = container.Head.parse(built.container).id
        return built


def _arms_of(program: ir.Program, columns: Collection[str]) -> set[str]:
    """The branches that the draw of the randoms `columns` decides: a share of 0 there is meant."""
    index = ir.Index(program) if columns else None
    found = [] if index is None else [index.node(column) for column in columns]
    picks = [node for node in found if isinstance(node, ir.Block)]
    for pick in picks:
        inside = [draw.inner(arm.body) for arm in pick.arms if pick.opcode.name == "random"]
        picks += [within for within in inside if within is not None]
    return {arm.id for pick in picks for arm in pick.arms}


def _pairs(program: ir.Program, touched: Sequence[str], intel: SpeciesIntel) -> list[Finding]:
    """PAIR_UNKNOWN: a new or edited `enter` of a pair the species' intel has no record of, or
    that its census measured as never entered. An unmeasured pair says nothing."""
    if not (intel.has_static or intel.has_census):
        return []
    out = []
    for routine in (routine for routine in program.routines() if routine.name in touched):
        for node in ir.walk(routine.body):
            if not (isinstance(node, ir.Insn) and node.pc is None and node.opcode.name == "enter"):
                continue
            main, sub = node.args.get("main"), node.args.get("sub")
            if not (isinstance(main, int) and isinstance(sub, int)):
                continue
            known = intel.pair(main, sub)
            if known is None:
                why = "neither the overlay's tables nor the census have it"
            elif known.entered == 0:
                why = "the census saw the engine never enter it, and a forced pair bounces back"
            else:
                continue
            text = f"enter ({main}, {sub}): {why}"
            out.append(finding_at("warning", "PAIR_UNKNOWN", text, node.id, routine.name))
    return out


def lift_row(game: Extracted, overlay: int, row: int) -> ir.Program:
    """The game's own program of species row `row`, served by `overlay`. Seconds for a large
    overlay (em01's): the caller keeps it."""
    return lifting.lift(Scripts(game, overlay), row)


def compile(  # noqa: A001
    brain_file: BrainFile,
    game: Extracted | None,
    row: int,
    *,
    lift: ir.Program | None = None,
    intel: SpeciesIntel | None = None,
) -> Built:
    """Row `row` of the file's overlay as the file edits it. A row the file has no edits for
    builds the game's own bytes. `lift` is the row's lift when the caller has it (then `game`
    is not read), and `intel` the overlay's species intel, which adds PAIR_UNKNOWN; ValueError
    if the overlay does not serve the row, or the intel is another species'."""
    if intel is not None and intel.host_species != brain_file.overlay:
        raise ValueError(
            f"the intel is {em_label(intel.host_species)}'s, "
            f"the file {em_label(brain_file.overlay)}'s"
        )
    if lift is None:
        if game is None:
            raise ValueError("name the game, or give the row's lift")
        lift = lift_row(game, brain_file.overlay, row)
    elif lift.row != row:
        raise ValueError(f"the lift is row {lift.row}'s, not row {row}'s")
    return Built.from_lift(lift, brain_file.edits(row) or EditSet.from_lift(lift), intel)
