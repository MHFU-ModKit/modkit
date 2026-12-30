# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live part: fights and sever runs of a port against the native host, as the rubric's metrics.

    evidence = collect(Plan(...), run_seeds, rubric)        # runs the scenarios, reads them back
    part = score_part(rubric, "live", metrics(rubric, evidence, cap=False))

`collect` takes `run_seeds` (the suite's, the one that holds the lanes) as a parameter, so a test
hands it a fake; `metrics` is plain data over what the runs wrote.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
from mhfu.em.intel import MIN_DWELL_TICKS
from mhfu.scenario import Result, load_result
from mhfu_ai_script.check import OWN_MAINS
from mhfu_live import hits
from mhfu_live.scenario.run import CENSUS_FILE, SERIES_FILE
from mhfu_port.rating.model import Metric, MetricVerdict, Scalar
from mhfu_port.rating.rubric import MetricRule, Rubric
from mhfu_port.rating.score import rule_text, verdict_of

from mhfu_studio.rating import flow, original
from mhfu_studio.rating.stats import summarise, verdict_over_runs

__all__ = [
    "Evidence",
    "Plan",
    "Run",
    "collect",
    "metrics",
    "native_key",
    "played",
    "read_run",
    "runs_under",
    "undecided",
]

FIGHTS = "port_fights.toml"
SEVER = "port_sever.toml"
NATIVE_RUNS = 5
SEVER_RUNS = 3
TICK_HZ = 2.0
HELD_SECONDS = MIN_DWELL_TICKS / TICK_HZ
"""An entry of a host pair counts as held at this many seconds (3 ticks of the 2 Hz brain)."""
CRASH_GUARDS = frozenset({"G3", "G4", "G5"})
"""The guards a crash trips: heartbeat, inert hook, debugger timeout."""
SINK_PERCENTILE = 5
PLAYED_ENDS = ("clip", "back")
"""MOVE_END reasons that mean the own move played through."""
RESTART = 1e-3
"""A clip phase that falls by more than this restarted the clip."""
CAP_STEP = 2
"""Runs added when a metric is undecided."""
RunSeeds = Callable[..., dict[int, Result]]
Staged = Callable[[Path, Path | None], Mapping[str, str]]
"""What a run of a scenario file puts on the stick now, a port riding or none: path -> sha256."""


@dataclass(frozen=True)
class Run:
    """One run's evidence: its result and the series and census it wrote."""

    seed: int
    folder: Path
    result: Result
    series: list[dict[str, Any]] = field(default_factory=list)
    census: dict[str, Any] | None = None

    @property
    def minutes(self) -> float:
        return self.result.clock.emulated / 60.0

    @property
    def valid(self) -> bool:
        return self.result.verdict in ("pass", "fail")

    @property
    def crashed(self) -> bool:
        guards = {trip.guard for trip in self.result.guards}
        return self.result.verdict == "error" or bool(guards & CRASH_GUARDS)


@dataclass(frozen=True)
class Evidence:
    """Everything the live metrics are made of."""

    fights: list[Run]
    sever: list[Run]
    native_fights: list[Run] = field(default_factory=list)
    native_sever: list[Run] = field(default_factory=list)
    pac_size: int = 0
    own_total: int = 0
    """Own moves the manifest declares."""
    sources: Mapping[str, str] = field(default_factory=dict)
    """Scenario file name -> its sha256: what a comparison needs to know the runs are alike."""
    port: flow.Monster | None = None
    host: flow.Monster | None = None
    """What the clips of the port's and of the native fights are read with."""
    originals: Sequence[original.Shown] = ()
    """Recorded fights of the original."""


def read_run(out: Path, seed: int, result: Result | None = None) -> Run:
    """The run of `seed` under `out`: `seed-N`, or its retry, which is the result then."""
    folder = out / f"seed-{seed}"
    if (retry := out / f"seed-{seed}.retry").is_dir():
        folder = retry
    result = result or load_result(folder / "result.json")
    series_path, census_path = folder / SERIES_FILE, folder / CENSUS_FILE
    series = (
        [json.loads(line) for line in series_path.read_text("utf-8").splitlines() if line]
        if series_path.is_file()
        else []
    )
    census = json.loads(census_path.read_text("utf-8")) if census_path.is_file() else None
    return Run(seed, folder, result, series, census)


def native_key(result: Result) -> str:
    """What the native baseline is filed under: the emulator, the PRX, the save and the file."""
    text = "|".join(
        [
            result.emulator.commit,
            result.emulator.patch_stamp,
            result.build.prx_sha256 or "",
            result.save_sha256,
            result.scenario.sha256,
        ]
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# per-run measures


def _column(run: Run, name: str) -> list[Any]:
    return [row[name] for row in run.series if row.get(name) is not None]


def _drawn(run: Run) -> float:
    """Seconds to drawn; the run's length when it never was."""
    for row in run.series:
        if row.get("port.drawn"):
            return float(row["t"])
    return float(run.result.clock.emulated)


def _per_minute(run: Run, metric: str) -> float | None:
    count = run.result.metrics.get(metric)
    return None if count is None or not run.minutes else float(count) / run.minutes


def _census_total(run: Run, key: str) -> int | None:
    if run.census is None:
        return None
    return int(sum(pair[key] for pair in run.census["pairs"].values()))


def _census_rate(run: Run, key: str) -> float | None:
    total = _census_total(run, key)
    return None if total is None or not run.minutes else total / run.minutes


def _hit_share(run: Run) -> float | None:
    spawns, hits = _census_total(run, "spawns"), _census_total(run, "hits")
    return None if not spawns or hits is None else 100.0 * hits / spawns


def _pairs_held(run: Run) -> float | None:
    """Host pair entries held at least `HELD_SECONDS`, percent; own moves' pairs are not host's."""
    if run.census is None:
        return None
    durations = [
        seconds
        for key, pair in run.census["pairs"].items()
        if int(key.split(",")[0]) not in OWN_MAINS
        for seconds in pair["durations_s"]
    ]
    held = sum(seconds >= HELD_SECONDS for seconds in durations)
    return 100.0 * held / len(durations) if durations else None


def _own_played(run: Run) -> float | None:
    """Own moves that ended on clip or back, over every move that ended; 0 when none ended."""
    rows = _column(run, "moves.end_counts")
    if len(rows) < 2:
        return None
    ended = {name: rows[-1][name] - rows[0][name] for name in rows[0]}
    total = sum(ended.values())
    return 100.0 * sum(ended.get(name, 0) for name in PLAYED_ENDS) / total if total > 0 else 0.0


def _clip_nodes(run: Run) -> list[tuple[int, int, int]]:
    """The node of each clip part 0's samples show, in order, with where the model PAC lay then:
    a clip ends where the node changes or the phase restarts."""
    nodes: list[tuple[int, int, int]] = []
    last = 0.0
    for sample in run.series:
        if sample.get("port.clip_player") is None or sample.get("port.pac") is None:
            continue
        node, phase = sample["port.clip_player"][:2]
        if not node:
            continue
        if not nodes or nodes[-1][0] != node or phase < last - RESTART:
            nodes.append((node, *sample["port.pac"]))
        last = phase
    return nodes


def _clip_provenance(run: Run, pac_size: int) -> float | None:
    """Clip nodes inside the port's PAC, percent; a resident PAC of another size is not it."""
    nodes = _clip_nodes(run)
    inside = sum(start <= node < end and end - start == pac_size for node, start, end in nodes)
    return 100.0 * inside / len(nodes) if nodes and pac_size else None


def _clearance(run: Run) -> list[float]:
    return [float(value) for value in _column(run, "port.clearance")]


def _sink(run: Run) -> float | None:
    values = _clearance(run)
    return float(np.percentile(values, SINK_PERCENTILE)) if values else None


def _stand(run: Run) -> float | None:
    values = _clearance(run)
    return float(statistics.median(values)) if values else None


def _own_variety(runs: Sequence[Run], own_total: int) -> float | None:
    """Distinct own moves seen playing over all runs, percent of the manifest's."""
    if not own_total:
        return None
    seen = {slot for run in runs for slot in _column(run, "own.tag_slot") if slot != 0xFF}
    return 100.0 * len(seen) / own_total


def played(runs: Sequence[Run], pac: bytes) -> Counter[int]:
    """Samples per executor entry whose clip part 0 was playing in `runs` of the port `pac`.
    ValueError as `flow.entries_at` raises it."""
    nodes = Counter(row[0] for run in runs for row in _column(run, "port.clip_player") if row[0])
    entries = flow.entries_at(nodes, pac)
    return Counter({entries[node]: count for node, count in nodes.items() if node in entries})


Measure = Callable[[Run], float | None]
MEASURES: dict[str, Measure] = {
    "drawn": _drawn,
    "moves_rate": lambda run: _per_minute(run, "moves"),
    "pairs_held": _pairs_held,
    "own_played": _own_played,
    "hits_rate": lambda run: _census_rate(run, "hits"),
    "damage_rate": lambda run: _census_rate(run, "damage"),
    "hit_share": _hit_share,
    "sink": _sink,
    "stand": _stand,
}
"""The statistical metrics a native run has too; `clip_provenance` needs the port's PAC size."""
FLOW: dict[str, Callable[[flow.Fight], float | None]] = {
    "join_jump": flow.join_jump,
    "cut_short": flow.cut_short,
    "hit_window": flow.hit_window,
    "silent_attack": flow.silent_attack,
}
"""The metrics of the clips a census logged; all but `join_jump` need own moves."""


def _fights(runs: Sequence[Run], monster: flow.Monster | None) -> list[flow.Fight]:
    """The clips of every valid run whose census logged clip starts."""
    return [
        monster.fight(run.census)
        for run in runs
        if monster is not None and run.valid and run.census and run.census.get("events")
    ]


def _values(runs: Sequence[Run], measure: Measure) -> list[float]:
    return [value for run in runs if run.valid and (value := measure(run)) is not None]


def _reference(rule: MetricRule, evidence: Evidence) -> float | None:
    if rule.scale == "absolute" or rule.id not in MEASURES:
        return None
    values = _values(evidence.native_fights, MEASURES[rule.id])
    return float(statistics.median(values)) if values else None


# the metrics


def metrics(rubric: Rubric, evidence: Evidence, *, cap: bool = False) -> list[Metric]:
    """One metric per live rule; `cap` is true once the most runs were made, which turns an
    undecided metric into a warn."""
    out = []
    for rule in rubric.live:
        text = rule_text(rule)
        out.append(replace(_metric(rule, evidence, cap), rule=text, source=rule.source))
    return out


def _metric(rule: MetricRule, evidence: Evidence, cap: bool) -> Metric:
    fights = evidence.fights
    if rule.id == "no_crash":
        return _crashes(rule, [*fights, *evidence.sever])
    if rule.id == "valid_runs":
        bad = [run for run in fights if not run.valid]
        verdict = verdict_of(rule, len(bad), runs=len(fights)) if fights else "absent"
        return Metric(rule.id, verdict, len(bad), rule.unit, samples=len(fights))
    if rule.id == "sever":
        return _sever(rule, evidence)
    if rule.id == "own_variety":
        value = _own_variety(fights, evidence.own_total)
        return Metric(rule.id, "n/a", value, rule.unit, samples=len(fights))
    if rule.id == "clip_provenance":
        return _statistical(
            rule, _values(fights, lambda run: _clip_provenance(run, evidence.pac_size)), None, cap
        )
    if rule.id in FLOW:
        return _flow(rule, evidence, cap)
    if rule.id in original.MEASURES:
        return _likeness(rule, evidence, cap)
    if rule.id == "own_played" and not evidence.own_total:
        return Metric(rule.id, "n/a", unit=rule.unit, detail="the port declares no own moves")
    values = _values(fights, MEASURES[rule.id])
    if rule.id == "drawn":
        return _drawn_metric(rule, values, len(fights))
    return _statistical(rule, values, _reference(rule, evidence), cap)


def _flow(rule: MetricRule, evidence: Evidence, cap: bool) -> Metric:
    if rule.id != "join_jump" and evidence.port is not None and not evidence.port.own:
        return Metric(rule.id, "n/a", unit=rule.unit, detail="the port declares no own moves")
    measure = FLOW[rule.id]
    fights = _fights(evidence.fights, evidence.port)
    values, native = (
        [value for fight in found if (value := measure(fight)) is not None]
        for found in (fights, _fights(evidence.native_fights, evidence.host))
    )
    reference = statistics.median(native) if native and rule.scale != "absolute" else None
    metric = _statistical(rule, values, reference, cap)
    if rule.id != "join_jump" or not values:
        return metric
    worst = ", ".join(flow.worst_joins(fights))
    return replace(metric, detail=f"{metric.detail}; most from entries {worst}".lstrip("; "))


def _likeness(rule: MetricRule, evidence: Evidence, cap: bool) -> Metric:
    if len(evidence.originals) < original.FEWEST:
        why = f"needs {original.FEWEST} recorded fights of the original"
        return Metric(rule.id, "n/a", unit=rule.unit, detail=why)
    fights = [original.shown(fight) for fight in _fights(evidence.fights, evidence.port)]
    if not fights:
        return _statistical(rule, [], None, cap)
    found = original.likeness(rule.id, fights, evidence.originals)
    return replace(_statistical(rule, found.values, None, cap), detail=found.detail)


def _crashes(rule: MetricRule, runs: Sequence[Run]) -> Metric:
    crashed = [run for run in runs if run.crashed]
    minutes = sum(run.minutes for run in runs)
    detail = f"{len(runs)} runs, {minutes:.0f} emulated minutes"
    if crashed:
        detail += "; crashed: " + ", ".join(f"seed {run.seed}" for run in crashed)
    verdict: MetricVerdict = verdict_of(rule, len(crashed)) if runs else "absent"
    return Metric(rule.id, verdict, len(crashed), rule.unit, samples=len(runs), detail=detail)


def _drawn_metric(rule: MetricRule, values: list[float], runs: int) -> Metric:
    """Seconds to drawn in every run: the slowest one decides."""
    if not values:
        return Metric(rule.id, "absent", unit=rule.unit, samples=runs)
    return Metric(
        rule.id,
        verdict_of(rule, max(values)),
        max(values),
        rule.unit,
        runs=[round(value, 2) for value in values],
        samples=len(values),
        detail="the slowest run",
    )


def _statistical(
    rule: MetricRule, values: list[float], reference: float | None, cap: bool
) -> Metric:
    """The median over the runs and its interval; the verdict of the interval's ends."""
    if not values:
        return Metric(rule.id, "absent", unit=rule.unit, detail="no run measured it")
    spread = summarise(values)
    verdict = verdict_over_runs(rule, values, reference=reference, cap=cap)
    detail = "" if reference is None else f"native median {reference:.3g}"
    return Metric(
        rule.id,
        verdict,
        round(spread.median, 4),
        rule.unit,
        runs=[round(value, 4) for value in values],
        interval=(round(spread.low, 4), round(spread.high, 4)),
        samples=len(values),
        detail=detail,
    )


def _sever(rule: MetricRule, evidence: Evidence) -> Metric:
    """Every sever run held its steps; a run whose cut counter never moved is a miss, no fail."""
    runs = [run for run in evidence.sever if run.valid]
    if not runs:
        return Metric(rule.id, "absent", unit=rule.unit)
    missed = [run for run in runs if _missed(run)]
    decided = [run for run in runs if run not in missed]
    held = [run.result.verdict == "pass" for run in decided]
    detail = f"held in {sum(held)} of {len(decided)} runs"
    if missed:
        detail += f"; {len(missed)} never moved the cut counter"
    verdict: MetricVerdict = "undecided" if not decided else "pass" if all(held) else "fail"
    return Metric(
        rule.id,
        verdict,
        bool(held) and all(held),
        rule.unit,
        runs=list[Scalar](held),
        samples=len(runs),
        detail=detail,
    )


def _missed(run: Run) -> bool:
    """The cut counter never changed and the tail was never cut: the run measured nothing."""
    counter = set(_column(run, "port.cut_counter"))
    return len(counter) <= 1 and not any(_column(run, "port.severed"))


def undecided(metrics_: Sequence[Metric]) -> bool:
    """Whether another pair of runs could settle a statistical metric."""
    return any(metric.verdict == "undecided" and metric.id != "sever" for metric in metrics_)


# running


@dataclass(frozen=True)
class Plan:
    """What `collect` runs: the files, the manifest, the lanes and the counts."""

    manifest: Path
    scenarios: Path
    lanes: Sequence[int | None]
    out: Path
    """The rating's `live/` folder: `<file>/seed-N/` under it."""
    native: Path
    """The native baselines' folder: `<key>/<file>/seed-N/` under it."""
    staged: Staged
    """A run on another stick than this gives is not reused."""
    runs: int = NATIVE_RUNS
    max_runs: int = 9
    pac_size: int = 0
    own_total: int = 0
    port: flow.Monster | None = None
    host: flow.Monster | None = None
    """`flow.fighters`: what the fights' clips are read with."""
    originals: Sequence[original.Shown] = ()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fresh(run: Run, stick: Mapping[str, str], source: str) -> bool:
    """A run of the scenario file of sha256 `source` on `stick`, its census as it is written now:
    nothing but the seed to repeat."""
    return (
        run.result.scenario.sha256 == source
        and run.result.build.manifest == stick
        and (run.census is None or run.census.get("format") == hits.FORMAT)
    )


def _runs_of(
    plan: Plan,
    run_seeds: RunSeeds,
    path: Path,
    out: Path,
    seeds: Sequence[int],
    *,
    port: Path | None,
) -> list[Run]:
    """The runs of `seeds` under `out`, `port` riding (none: the native host): those already
    there and fresh are kept, the rest run."""
    stick, source = dict(plan.staged(path, port)), _sha(path)
    have = {
        seed: run
        for seed, run in runs_under(out).items()
        if seed in seeds and _fresh(run, stick, source)
    }
    missing = [seed for seed in seeds if seed not in have]
    for seed in missing:
        for stale in (f"seed-{seed}", f"seed-{seed}.retry"):
            shutil.rmtree(out / stale, ignore_errors=True)
    if missing:
        results = run_seeds(path, missing, plan.lanes, out, port=port)
        have |= {seed: read_run(out, seed, result) for seed, result in results.items()}
    return [have[seed] for seed in sorted(have)]


def runs_under(out: Path) -> dict[int, Run]:
    """The runs already under `out`."""
    found = {}
    for folder in sorted(out.glob("seed-*")) if out.is_dir() else []:
        if folder.name.endswith(".retry"):
            continue
        seed = int(folder.name.split("-")[1])
        if (folder / "result.json").is_file() or (
            out / f"seed-{seed}.retry" / "result.json"
        ).is_file():
            found[seed] = read_run(out, seed)
    return found


def _identity(runs: Sequence[Run]) -> tuple[str, str, str, str]:
    """What every run must share: PRX, emulator, patch stamp and save."""
    seen = {
        (
            run.result.build.prx_sha256 or "",
            run.result.emulator.commit,
            run.result.emulator.patch_stamp,
            run.result.save_sha256,
        )
        for run in runs
    }
    if len(seen) > 1:
        raise ValueError("the runs disagree on PRX, emulator or save: rerun them together")
    return next(iter(seen))


def collect(plan: Plan, run_seeds: RunSeeds, rubric: Rubric) -> Evidence:
    """Run the port's fights and sever file, then the native baseline when none is filed for this
    emulator, PRX, save and file; more fights while a metric is undecided, to `plan.max_runs`. A
    run already there is reused only on the stick `plan.staged` gives now."""
    fights_path, sever_path = plan.scenarios / FIGHTS, plan.scenarios / SEVER
    fights_out, sever_out = plan.out / fights_path.stem, plan.out / sever_path.stem
    port = plan.manifest
    fights = _runs_of(plan, run_seeds, fights_path, fights_out, range(1, plan.runs + 1), port=port)
    sever = _runs_of(plan, run_seeds, sever_path, sever_out, range(1, SEVER_RUNS + 1), port=port)
    sever = _rerun_misses(plan, run_seeds, sever_path, sever_out, sever)
    base = native_key(fights[0].result)
    native_fights = _native(plan, run_seeds, base, fights_path, NATIVE_RUNS)
    native_sever = _native(plan, run_seeds, base, sever_path, SEVER_RUNS)
    _identity([*fights, *sever])
    evidence = Evidence(
        fights,
        sever,
        native_fights,
        native_sever,
        plan.pac_size,
        plan.own_total,
        {path.name: _sha(path) for path in (fights_path, sever_path)},
        plan.port,
        plan.host,
        plan.originals,
    )
    while undecided(metrics(rubric, evidence)) and len(evidence.fights) < plan.max_runs:
        first = len(evidence.fights) + 1
        count = min(CAP_STEP, plan.max_runs - len(evidence.fights))
        more = _runs_of(
            plan, run_seeds, fights_path, fights_out, range(first, first + count), port=port
        )
        evidence = replace(evidence, fights=[*evidence.fights, *more])
    return evidence


def _native(plan: Plan, run_seeds: RunSeeds, base: str, path: Path, count: int) -> list[Run]:
    """The native baseline of `path`, run for the seeds not filed fresh."""
    out = plan.native / base / path.stem
    return _runs_of(plan, run_seeds, path, out, range(1, count + 1), port=None)


def _rerun_misses(
    plan: Plan, run_seeds: RunSeeds, path: Path, out: Path, sever: list[Run]
) -> list[Run]:
    """A sever run that never moved the cut counter is run once more, with a seed of its own."""
    missed = [run for run in sever if run.valid and _missed(run)]
    if not missed:
        return sever
    first = max(run.seed for run in sever) + 1
    more = _runs_of(
        plan, run_seeds, path, out, range(first, first + len(missed)), port=plan.manifest
    )
    return [*[run for run in sever if run not in missed], *more]
