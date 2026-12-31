# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The rating flow: build, static, render, live, assemble, compare, write.

    outcome = rate(Path("ports/zinogre.toml"), Options(out=Path("workspace/ratings")), games)
    raise SystemExit(outcome.exit_code)

Everything is cached by its inputs, so the loop is: rate, run the judges on `judge_request.json`,
rate again. Exit codes: 0 pass or warn, 1 a fail or a regression, 2 incomplete (without
`partial`), 3 an error (the caller's).
"""

from __future__ import annotations

import dataclasses
import hashlib
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from mhfu.scenario import Result, load
from mhfu.structs import pac_end
from mhfu_live import stick
from mhfu_live.scenario import suite
from mhfu_live.scenario.run import INJECT_DIR, builder_digest, built_port, stage
from mhfu_port import data, donors, p3files
from mhfu_port import manifest as manifest_module
from mhfu_port.continuity import donor_poses
from mhfu_port.manifest import Manifest
from mhfu_port.rating.markdown import markdown
from mhfu_port.rating.model import (
    BuildIdentity,
    ClipScore,
    JudgeRef,
    Overall,
    Part,
    PartName,
    RatingError,
    Regression,
    Scorecard,
    dumps_scorecard,
    load_scorecard,
)
from mhfu_port.rating.rubric import Rubric, default_rubric
from mhfu_port.rating.score import incomplete_part, overall, score_part
from ui_driver.outdir import outside_repos

from mhfu_studio.monster import clips, species
from mhfu_studio.monster.render import sheets as sheet_module
from mhfu_studio.rating import compare, flow, live, original, render, static

__all__ = [
    "CARD",
    "DEFAULT_OUT",
    "Filed",
    "LIVE_DIR",
    "Options",
    "Outcome",
    "PARTS",
    "exit_code",
    "filed",
    "rate",
]

PARTS: tuple[PartName, ...] = ("static", "render", "live")
DEFAULT_OUT = Path("~/.cache/modkit/ratings")
CARD = "scorecard.json"
MARKDOWN = "scorecard.md"
LIVE_DIR = "live"
NATIVE_DIR = "native"
LOCK_WAIT = 3 * 3600.0
"""Seconds to wait for the heavy lock or a lane another process holds."""
LOCK_POLL = 15.0
T = TypeVar("T")
PASS, FAIL, INCOMPLETE = 0, 1, 2


@dataclass(frozen=True)
class Options:
    """What `studio port rate` was asked."""

    parts: tuple[PartName, ...] = PARTS
    lanes: tuple[int, ...] = (4, 5)
    runs: int = 5
    max_runs: int = 9
    out: Path = DEFAULT_OUT
    against: Path | None = None
    partial: bool = False
    scenarios: Path | None = None
    intel: Path | None = None
    original: Path | None = None
    """A folder of recorded fights of the original (`original.recorded`)."""


@dataclass
class Outcome:
    """A rating done: the card, where it is and the exit code."""

    card: Scorecard
    directory: Path
    exit_code: int
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Filed:
    """A port as it is built now and where its rating goes."""

    built: Path
    pac: bytes
    build_id: str
    root: Path
    """The port's folder: one folder per build."""
    directory: Path


def filed(
    manifest_path: Path, manifest: Manifest, out: Path, build: Callable[[Path], Path]
) -> Filed:
    """Build the port of `manifest_path` and name its folder under `out`."""
    built = build(manifest_path.resolve())
    pac = (built / INJECT_DIR / manifest.port.pac).read_bytes()
    build_id = clips.build_id(manifest.port.pac, pac)
    root = outside_repos(out.expanduser() / manifest.port.name)
    return Filed(built, pac, build_id, root, outside_repos(root / build_id))


def exit_code(card: Scorecard, *, partial: bool) -> int:
    """0 for a pass or warn, 1 for a fail or a regression, 2 for an incomplete card."""
    if card.overall.verdict == "fail" or card.regressions:
        return FAIL
    if card.overall.verdict == "incomplete" and not partial:
        return INCOMPLETE
    return PASS


def _until_free(attempt: Callable[[], T], wait: float = LOCK_WAIT, poll: float = LOCK_POLL) -> T:
    """`attempt()`, tried again every `poll` seconds while the suite says a lock is busy, up to
    `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return attempt()
        except suite.SuiteBusy:
            if time.monotonic() > deadline:
                raise
            time.sleep(poll)


@contextmanager
def _heavy(wait: float = LOCK_WAIT, poll: float = LOCK_POLL) -> Iterator[None]:
    """The suite's heavy lock, waited for."""
    with ExitStack() as held:
        _until_free(lambda: held.enter_context(suite.heavy_lock()), wait, poll)
        yield


def waiting(
    run_seeds: live.RunSeeds, wait: float = LOCK_WAIT, poll: float = LOCK_POLL
) -> live.RunSeeds:
    """`run_seeds` that waits out a busy heavy lock or lane instead of failing."""

    def run(*args: Any, **kwargs: Any) -> dict[int, Result]:
        return _until_free(lambda: run_seeds(*args, **kwargs), wait, poll)

    return run


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _modkit_state(path: Path) -> str:
    """The commit of the tree `path` is in, `+dirty` when it differs; `unknown` outside git."""
    where = ["git", "-C", str(path.resolve().parent)]
    try:
        head = subprocess.run(
            [*where, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        changed = subprocess.run(
            [*where, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return head + ("+dirty" if changed else "")


def identity(
    manifest_path: Path,
    manifest: Manifest,
    games: data.Data,
    built: Path,
    pac: bytes,
    build_id: str,
) -> BuildIdentity:
    """What was rated: hashes of the manifest, the PAC, the Lua modules, the builder and every
    game file the build reads, and the tree's commit."""
    files = {
        f"mhp3rd/{file_id}": _sha(games.p3rd.read(file_id))
        for file_id in sorted(set(p3files.files(manifest.source)))
    }
    host = manifest.port.host_frame
    files[f"mhfu/{host}"] = _sha(games.mhfu.read(host))
    lua = {path.name: _sha(path.read_bytes()) for path in sorted(built.glob("**/*.lua"))}
    return BuildIdentity(
        build_id,
        _sha(manifest_path.read_bytes()),
        _sha(pac),
        lua,
        builder_digest(),
        files,
        _modkit_state(manifest_path),
    )


def _earlier(directory: Path, rubric: Rubric) -> Scorecard | None:
    """The card already filed for this build, when the same rubric made it: a rating of some parts
    keeps the others."""
    try:
        card = load_scorecard(directory / CARD)
    except (OSError, RatingError):
        return None
    return card if card.rubric == rubric.ref() else None


def _previous(root: Path, build_id: str, against: Path | None) -> Scorecard | None:
    """The newest card of the port with another build id, or `against`."""
    if against is not None:
        return load_scorecard(against)
    cards = sorted(
        (path for path in root.glob(f"*/{CARD}") if path.parent.name != build_id),
        key=lambda path: path.stat().st_mtime,
    )
    return load_scorecard(cards[-1]) if cards else None


def _live_identity_of(identity_: BuildIdentity, earlier: BuildIdentity) -> BuildIdentity:
    """`identity_` with the PRX, emulator and save of an earlier card's live runs."""
    return dataclasses.replace(
        identity_,
        prx_sha256=earlier.prx_sha256,
        emulator=earlier.emulator,
        save_sha256=earlier.save_sha256,
        scenario_sha256=earlier.scenario_sha256,
    )


def _live_identity(identity_: BuildIdentity, evidence: live.Evidence) -> BuildIdentity:
    """`identity_` with the PRX, emulator and save the runs agreed on."""
    result = evidence.fights[0].result
    return dataclasses.replace(
        identity_,
        prx_sha256=result.build.prx_sha256 or "",
        emulator=f"{result.emulator.commit} {result.emulator.patch_stamp}".strip(),
        save_sha256=result.save_sha256,
        scenario_sha256=dict(evidence.sources),
    )


def rate(
    manifest_path: Path,
    options: Options,
    games: data.Data,
    *,
    rubric: Rubric | None = None,
    build: Callable[[Path], Path] = built_port,
    run_seeds: live.RunSeeds | None = None,
    staged: live.Staged | None = None,
) -> Outcome:
    """Rate the port of `manifest_path`: its card under `options.out/<port>/<build id>/`. The
    build, static and render parts hold the heavy lock; the live part's `run_seeds` (the suite's
    by default) takes it itself, and `staged` is what its runs would put on the stick."""
    rubric = rubric or default_rubric()
    run_seeds = run_seeds or suite.run_seeds
    manifest = manifest_module.load(manifest_path)
    notes: list[str] = []
    with _heavy():
        port = filed(manifest_path, manifest, options.out, build)
        built, pac, build_id = port.built, port.pac, port.build_id
        root, directory = port.root, port.directory
        previous = _previous(root, build_id, options.against)
        who = identity(manifest_path, manifest, games, built, pac, build_id)
        prepared, derived = donors.of_port(manifest).derived(manifest, games)
        full = prepared.manifest
        parts: dict[PartName, Part] = {name: incomplete_part(rubric, name) for name in PARTS}
        judge = JudgeRef()
        artifacts: list[str] = []
        earlier = _earlier(directory, rubric)
        kept = [
            name
            for name in PARTS
            if earlier is not None
            and name not in options.parts
            and next(part for part in earlier.parts if part.name == name).verdict != "incomplete"
        ]
        if earlier is not None:
            for part in earlier.parts:
                if part.name in kept:
                    parts[part.name] = part
            if "live" in kept:
                who = _live_identity_of(who, earlier.build)
            judge = earlier.judge if "render" in kept else judge
            artifacts += earlier.artifacts
        if "static" in options.parts:
            intel = species.find(manifest.port.host_species, options.intel, None)
            facts = static.gather(manifest, games, pac, intel, (prepared, derived))
            parts["static"] = score_part(rubric, "static", static.metrics(rubric, facts))
        if "render" in options.parts:
            parts["render"], judge, drawn = _render(
                rubric, full, games, directory, built, manifest, build_id, previous
            )
            artifacts += drawn
        fighters = flow.fighters(full, games, pac) if "live" in options.parts else None
        originals = _originals(options, full, games) if fighters is not None else []
    if fighters is not None:
        plan = _plan(
            manifest_path,
            options,
            directory,
            root.parent,
            pac,
            full,
            fighters,
            originals,
            staged or _staged,
        )
        evidence = live.collect(plan, waiting(run_seeds), rubric)
        capped = len(evidence.fights) >= options.max_runs
        parts["live"] = score_part(rubric, "live", live.metrics(rubric, evidence, cap=capped))
        who = _live_identity(who, evidence)
        artifacts += _live_artifacts(directory, evidence)
    card = _assemble(
        rubric, manifest.port.name, who, judge, options, parts, [*options.parts, *kept], artifacts
    )
    if previous is not None:
        found = compare.compare(rubric, card, previous)
        card.regressions, card.against = found.regressions, previous.build.id
        notes += found.skipped
    (directory / CARD).write_text(dumps_scorecard(card), encoding="utf-8")
    (directory / MARKDOWN).write_text(markdown(card), encoding="utf-8")
    return Outcome(card, directory, exit_code(card, partial=options.partial), notes)


def _render(
    rubric: Rubric,
    full: Manifest,
    games: data.Data,
    directory: Path,
    built: Path,
    manifest: Manifest,
    build_id: str,
    previous: Scorecard | None,
) -> tuple[Part, JudgeRef, list[str]]:
    """The sheets (drawn once per build), the judgements read back, the request written."""
    index = render.cached_index(directory)
    if index is None:
        index = render.draw_sheets(
            full, games, directory, pac=built / INJECT_DIR / manifest.port.pac
        )
    sheets = render.sheet_files(directory, index)
    before = {} if previous is None else _previous_clips(previous)
    cache = [path.parent / render.JUDGEMENTS for path in directory.parent.glob(f"*/{CARD}")]
    found = render.assess(rubric, sheets, [directory / render.JUDGEMENTS, *cache], before)
    request = render.write_request(directory, rubric, manifest.port.name, build_id, sheets, found)
    names = [f"{request.name}", f"sheets/{sheet_module.INDEX}"]
    return render.scored_part(rubric, sheets, found), found.judge or JudgeRef(), names


def _previous_clips(card: Scorecard) -> dict[str, ClipScore]:
    return {clip.clip: clip for part in card.parts if part.name == "render" for clip in part.clips}


def _plan(
    manifest_path: Path,
    options: Options,
    directory: Path,
    ratings: Path,
    pac: bytes,
    full: Manifest,
    fighters: tuple[flow.Monster, flow.Monster],
    originals: Sequence[original.Shown],
    staged: live.Staged,
) -> live.Plan:
    scenarios = options.scenarios or manifest_path.resolve().parent.parent / "scenarios"
    if not (scenarios / live.FIGHTS).is_file():
        raise ValueError(f"{scenarios}: no {live.FIGHTS}; pass --scenarios")
    return live.Plan(
        manifest_path.resolve(),
        scenarios,
        list(options.lanes),
        directory / LIVE_DIR,
        ratings / NATIVE_DIR,
        staged,
        options.runs,
        options.max_runs,
        pac_end(pac),
        sum(move.played for move in full.moves.values()),
        *fighters,
        originals,
    )


def _originals(options: Options, full: Manifest, games: data.Data) -> list[original.Shown]:
    if options.original is None:
        return []
    return original.recorded(options.original, donor_poses(full, games))


def _staged(path: Path, port: Path | None) -> dict[str, str]:
    """What a run of the scenario file at `path` puts on the stick now, staged from the working
    directory as `suite.run_seeds` stages it."""
    with tempfile.TemporaryDirectory(prefix="rate-stage-") as work:
        return stick.manifest(stage(load(path), Path.cwd(), Path(work), port))


def _live_artifacts(directory: Path, evidence: live.Evidence) -> list[str]:
    runs = [*evidence.fights, *evidence.sever]
    return sorted(str((run.folder / "result.json").relative_to(directory)) for run in runs)


def _assemble(
    rubric: Rubric,
    port: str,
    who: BuildIdentity,
    judge: JudgeRef,
    options: Options,
    parts: dict[PartName, Part],
    named: Sequence[PartName],
    artifacts: Sequence[str],
) -> Scorecard:
    """The card; its overall is over the parts rated or kept, the complete ones with `partial`."""
    wanted = [
        parts[name]
        for name in PARTS
        if name in named and not (options.partial and parts[name].verdict == "incomplete")
    ]
    weights: dict[str, float] = {part.name: rubric.parts[part.name] for part in wanted}
    scoring = dataclasses.replace(rubric, parts=dict(weights))
    verdict: Overall = overall(scoring, wanted) if wanted else Overall("incomplete", None)
    created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Scorecard(
        port,
        who,
        rubric.ref(),
        judge,
        created,
        [parts[name] for name in PARTS],
        verdict,
        artifacts=list(dict.fromkeys(artifacts)),
    )


def regression_lines(found: Sequence[Regression]) -> list[str]:
    """One line per regression, for the terminal."""
    return [f"REGRESSED {item.metric}: {item.before} -> {item.now} ({item.test})" for item in found]
