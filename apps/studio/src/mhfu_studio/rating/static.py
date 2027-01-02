# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The static part: every offline check of a built port, in process, as the rubric's metrics.

    facts = gather(manifest, games, pac, intel)            # one pass over the build
    part = score_part(rubric, "static", metrics(rubric, facts))

`gather` makes the numbers, `metrics` turns them into verdicts through the rubric; the first
reads the games, the second is plain data.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from mhfu.em.intel import SpeciesIntel
from mhfu.findings import Finding
from mhfu_ai_script.budget import LIMIT
from mhfu_port import (
    behaviour,
    build,
    constraints,
    data,
    donors,
    fidelity,
    layout,
    moves,
    verify,
)
from mhfu_port import pose as port_pose
from mhfu_port.brain import own
from mhfu_port.brain.report import splice_report
from mhfu_port.donors import Prepared
from mhfu_port.manifest import Manifest
from mhfu_port.rating.model import Metric, MetricVerdict
from mhfu_port.rating.rubric import MetricRule, Rubric
from mhfu_port.rating.score import finding_verdict, rule_text, verdict_of

from mhfu_studio.monster import align, clips, validate

__all__ = ["Facts", "gather", "metrics", "pac_facts"]

AUDIT_RULES = frozenset(
    holds for code, (_, holds, _) in constraints.RULES.items() if code != "TEMPLATE"
)
"""The audit checks that restate a constraint rule: `crash_rules` counts them."""
TEAR_CHECK = "clips do not tear the mesh across the body fork"
TIP_CHECK = "the host's dropped tail finds the port's tip"
"""Name starts of the audit checks with a metric of their own (`fork_tear`, `tip`)."""
BEHAVIOUR_CAP = behaviour.SEAM_RULES
OWN_MOTION = "P3_OWN_MOTION"


@dataclass(frozen=True)
class Facts:
    """What the static checks measured of one build; `None` where a check did not apply."""

    constraint_errors: list[str]
    failed_checks: list[str]
    """Audit checks that failed and have no metric of their own."""
    fork_tear: float | None
    """The worst edge across the body fork, 0 when none crosses it."""
    stretch: float | None
    """The worst edge growth over every clip sample, 0 without a sampled clip."""
    tip: verify.Check | None = None
    pose_worst: float | None = None
    skin: fidelity.Fidelity | None = None
    coverage: float | None = None
    """Donor clip ids in the build's layout, percent."""
    own_total: int = 0
    own_flagged: int = 0
    """Own moves with a P3_OWN_MOTION finding."""
    findings: list[Finding] = field(default_factory=list)
    has_behaviour: bool = False
    has_brain: bool = False
    unsynced: bool = False
    """No own hit tables: the hitboxes are the host's."""
    aligned: list[Finding] = field(default_factory=list)
    """`align` findings over host-riding moves: `hitbox_sync` whatever their codes."""
    brain: list[Finding] = field(default_factory=list)
    """The splice's findings, the script analysis' among them: `brain_splice` whatever their
    codes."""
    volumes: list[own.Share] = field(default_factory=list)
    """How much of the donor's volumes each damaging window of the own moves hits with."""


def pac_facts(pac: bytes, host: bytes | None = None, species: int | None = None) -> Facts:
    """The checks of the PAC alone: engine rules, the audit, the fork tear, the stretch and the
    tip; `species` is the host's."""
    port = verify.Port(pac)
    checks = verify.audit(port, host=None if host is None else verify.Port(host), species=species)
    errors = [
        result.message
        for result in constraints.validate(port.model, port.skeleton, port.anim)
        if result.level == "error"
    ]
    failed = [
        check.name
        for check in checks
        if not check.ok
        and check.name not in AUDIT_RULES
        and not check.name.startswith((TEAR_CHECK, TIP_CHECK))
    ]
    tear = verify.tear(port)
    worst = verify.worst(port)
    tip = next((check for check in checks if check.name.startswith(TIP_CHECK)), None)
    return Facts(
        errors,
        failed,
        0.0 if tear is None else tear.growth,
        worst[0].growth if worst else 0.0,
        tip,
    )


def gather(
    manifest: Manifest,
    games: data.Data,
    pac: bytes,
    intel: SpeciesIntel | None,
    expanded: tuple[Prepared, list[Finding]] | None = None,
) -> Facts:
    """Every static check of the build `pac` of `manifest` (as it is, own moves not yet derived)
    against `games`; `expanded` is `Donor.derived` of the manifest when the caller has it."""
    host = games.mhfu.read(manifest.port.host_frame)
    facts = pac_facts(pac, host, manifest.port.host_species)
    port = verify.Port(pac)
    prepared, derived = expanded or donors.of_port(manifest).derived(manifest, games)
    full, brought = prepared.manifest, prepared.brought
    donor = donors.of_port(full).read(full.source, games)
    placed, moveset = donor.layout(full, build.host(full, games)), donor.moveset(full.build)
    try:
        comparison = port_pose.compare(
            port,
            moveset.skeleton,
            layout.clips(placed, moveset.clips),
            moveset.record_of,
        )
        worst: float | None = comparison.worst
    except ValueError:
        worst = None
    wanted = set(moveset.clips)
    placed_ids = set(placed.entries.values()) & wanted
    found = [*derived, *validate.validate(full, pac, intel, placed, brought)]
    found += _behaviour(full)
    has_brain = full.brain is not None
    brain = _splice(full, games) if has_brain else []
    motion = [finding for finding in derived if finding.code == OWN_MOTION]
    flagged = (
        len({finding.where for finding in motion})
        if all(item.where for item in motion)
        else len(motion)
    )
    return replace(
        facts,
        pose_worst=worst,
        skin=fidelity.of_build(full, games),
        coverage=100.0 * len(placed_ids) / len(wanted) if wanted else 100.0,
        own_total=sum(move.played for move in full.moves.values()),
        own_flagged=flagged,
        findings=found,
        has_behaviour=bool(full.behaviour.blocks),
        has_brain=has_brain,
        unsynced=not (brought or full.attacks or full.hitzones),
        aligned=_aligned(full, intel, pac, placed.entries),
        brain=brain,
        volumes=own.volume_shares(prepared, games),
    )


def _aligned(
    manifest: Manifest, intel: SpeciesIntel | None, pac: bytes, sources: dict[int, int]
) -> list[Finding]:
    ends = {slot: print_[0] for slot, print_ in clips.pac_clip_table(pac).items()}
    ids = layout.ids_of(sources)
    found = align.align_all(manifest, intel, ends, ids=ids)
    return [finding for alignment in found for finding in alignment.findings]


def _behaviour(manifest: Manifest) -> list[Finding]:
    """Blocks on no path, refused paths and the cap, as findings."""
    if not manifest.behaviour.blocks:
        return []
    found = [
        Finding("warning", "BEHAVIOUR_LOOSE", f"block {name} is on no complete path", name)
        for name in behaviour.loose(manifest)
    ]
    found += [
        Finding("error", "BEHAVIOUR_REFUSED", why, name)
        for name, why in behaviour.refused(manifest).items()
    ]
    try:
        behaviour.compile(manifest)
    except behaviour.ManifestError as error:
        if not found:
            found.append(Finding("error", "BEHAVIOUR_REFUSED", str(error), "behaviour"))
    return found


def _splice(manifest: Manifest, games: data.Data) -> list[Finding]:
    """The splice's findings, the derivation's apart, and a routine run over the budget."""
    report = splice_report(manifest, games)
    found = list(report.findings)
    worst = report.built.budget.worst if report.built.image else None
    if worst is not None and worst.count > LIMIT:
        found.append(Finding("error", "P3_RUN_OVER", f"a routine runs {worst.count} of {LIMIT}"))
    return found


def metrics(rubric: Rubric, facts: Facts) -> list[Metric]:
    """One metric per static rule of `rubric`, verdicts from its marks."""
    by_metric: dict[str, list[Finding]] = {}
    for finding in facts.findings:
        by_metric.setdefault(rubric.metric_for(finding.code), []).append(finding)
    by_metric.setdefault("hitbox_sync", []).extend(facts.aligned)
    by_metric.setdefault("brain_splice", []).extend(facts.brain)
    makers: dict[
        str, Callable[[MetricRule], tuple[object, MetricVerdict | None, str, list[str]]]
    ] = {
        "crash_rules": lambda rule: _count(rule, facts.constraint_errors, by_metric),
        "verify": lambda rule: _count(rule, facts.failed_checks, {}),
        "fork_tear": lambda rule: (facts.fork_tear, None, _tear_text(facts), []),
        "stretch": lambda rule: (facts.stretch, None, "", []),
        "skin": lambda rule: _skin(facts),
        "pose": lambda rule: (facts.pose_worst, None, "", []),
        "tip": lambda rule: _tip(facts),
        "clip_coverage": lambda rule: (facts.coverage, None, "", []),
        "behaviour": lambda rule: _findings(rule, facts.has_behaviour, by_metric),
        "brain_splice": lambda rule: _findings(rule, facts.has_brain, by_metric),
        "own_moves": lambda rule: _own_moves(rule, facts, by_metric),
        "own_motion": lambda rule: _own_motion(facts),
        "hit_volume": lambda rule: _volumes(facts),
        "hitbox_sync": lambda rule: _hitbox(rule, facts, by_metric),
        "clip_health": lambda rule: _findings(rule, True, by_metric),
    }
    out = []
    for rule in rubric.static:
        value, verdict, detail, listed = makers[rule.id](rule)
        out.append(_metric(rule, value, verdict, detail, listed))
    return out


def _metric(
    rule: MetricRule, value: object, verdict: MetricVerdict | None, detail: str, listed: list[str]
) -> Metric:
    if verdict is None:
        verdict = verdict_of(rule, value if isinstance(value, bool | int | float) else None)
    scalar = value if isinstance(value, bool | int | float) else None
    return Metric(
        rule.id,
        verdict,
        None if scalar is None else round(scalar, 4) if isinstance(scalar, float) else scalar,
        rule.unit,
        rule_text(rule),
        rule.source,
        detail=detail,
        findings=listed[:20],
    )


Made = tuple[object, MetricVerdict | None, str, list[str]]


def _count(rule: MetricRule, base: Sequence[str], by_metric: dict[str, list[Finding]]) -> Made:
    errors = [finding for finding in by_metric.get(rule.id, []) if finding.level == "error"]
    listed = [*base, *(str(finding) for finding in errors)]
    return len(listed), None, "; ".join(listed[:3]), listed


def _tear_text(facts: Facts) -> str:
    return "no edge crosses the fork" if not facts.fork_tear else ""


def _skin(facts: Facts) -> Made:
    if facts.skin is None:
        return None, "n/a", "the skin was not compared", []
    scores = facts.skin
    detail = (
        f"{scores.wrong_set} of {scores.vertices} vertices on other joints, "
        f"worst weight error {scores.max_error:.6f}"
    )
    return scores.wrong_set, "pass" if scores.ok else "fail", detail, []


def _tip(facts: Facts) -> Made:
    if facts.tip is None:
        return None, None, "no host PAC to check against", []
    return facts.tip.ok, None, facts.tip.detail, []


def _findings(rule: MetricRule, applies: bool, by_metric: dict[str, list[Finding]]) -> Made:
    if not applies:
        return None, "n/a", rule.applies and f"needs {rule.applies}", []
    found = [finding for finding in by_metric.get(rule.id, []) if finding.level != "info"]
    codes = Counter(finding.code for finding in found)
    detail = ", ".join(f"{code} {count}" for code, count in sorted(codes.items()))
    return (
        len(found),
        finding_verdict(by_metric.get(rule.id, [])),
        detail,
        [str(item) for item in found],
    )


def _own_moves(rule: MetricRule, facts: Facts, by_metric: dict[str, list[Finding]]) -> Made:
    value, verdict, detail, listed = _count(rule, [], by_metric)
    assert isinstance(value, int)
    if facts.own_total > moves.SLOTS:
        value += facts.own_total - moves.SLOTS
        detail = f"{facts.own_total} own moves, the framework holds {moves.SLOTS}; {detail}"
    return value, None, detail, listed


def _own_motion(facts: Facts) -> Made:
    if not facts.own_total:
        return None, "n/a", "no own moves", []
    followed = 100.0 * (facts.own_total - facts.own_flagged) / facts.own_total
    return followed, None, f"{facts.own_flagged} of {facts.own_total} own moves flagged", []


def _volumes(facts: Facts) -> Made:
    if not facts.volumes:
        return None, "n/a", "no own move takes an attack from the donor", []
    worst = min(facts.volumes, key=lambda share: share.overlap)
    detail = (
        f"{len(facts.volumes)} windows, the worst {worst.move}: donor record {worst.record} on "
        f"host record {worst.host}, {worst.overlap:.0%}"
    )
    mean = statistics.fmean(share.overlap for share in facts.volumes)
    return 100.0 * mean, None, detail, []


def _hitbox(rule: MetricRule, facts: Facts, by_metric: dict[str, list[Finding]]) -> Made:
    value, verdict, detail, listed = _findings(rule, True, by_metric)
    if facts.unsynced:
        note = "no own hit tables: the hitboxes are the host's"
        detail = f"{note}; {detail}" if detail else note
        if verdict == "pass":
            verdict = "warn"
    return value, verdict, detail, listed
