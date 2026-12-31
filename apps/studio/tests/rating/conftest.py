# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic runs for the rater's tests: results, series and censuses, no game and no lane."""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mhfu import checkout
from mhfu.scenario import Result, dumps_result
from mhfu.scenario.result import (
    BuildRef,
    ClockRef,
    EmulatorRef,
    GuardReport,
    ScenarioRef,
    StartRef,
)
from mhfu_live import hits
from mhfu_live.scenario.run import CENSUS_FILE, SERIES_FILE
from mhfu_port.fixtures import data as data
from mhfu_studio.rating import live
from mhfu_studio.rating.live import Run

BASE = 0x9400000  # noaddr
STICK = {checkout.PRX_NAME: "p" * 64, "mods/lib/mhfu_port.lua": "r" * 64}


def staged(path: Path, port: Path | None) -> Mapping[str, str]:
    """The stick a fake build stages: the same for every file, port or none."""
    return STICK


def make_result(
    verdict: str = "pass",
    *,
    minutes: float = 5.0,
    moves: int | None = 10,
    guards: Sequence[str] = (),
    prx: str = "p" * 64,
    scenario: str = "f" * 64,
    stick: Mapping[str, str] = STICK,
) -> Result:
    """A result of one run of `minutes` emulated minutes."""
    return Result(
        scenario=ScenarioRef("scenarios/port_fights.toml", scenario, "port_fights"),
        build=BuildRef(dict(stick), prx),
        emulator=EmulatorRef("lane", 2, "e" * 40, "s" * 12),
        save_sha256="v" * 64,
        start=StartRef("state", "k", 1.0),
        clock=ClockRef(minutes * 60, 1.0, 100),
        verdict=verdict,  # type: ignore[arg-type]
        guards=[GuardReport(code, "tripped") for code in guards],
        metrics={} if moves is None else {"moves": moves},
    )


def pair(held: Sequence[float], *, hits: int = 0, damage: int = 0, spawns: int = 0) -> dict:
    """A census row: the durations of the entries."""
    return {
        "entries": len(held),
        "durations_s": list(held),
        "hits": hits,
        "damage": damage,
        "spawns": spawns,
    }


def make_run(
    seed: int = 1,
    verdict: str = "pass",
    *,
    series: list[dict[str, Any]] | None = None,
    census: dict[str, Any] | None = None,
    folder: Path = Path("run"),
    **fields: Any,
) -> Run:
    """A run in memory."""
    return Run(seed, folder, make_result(verdict, **fields), series or [], census)


def census(pairs: dict[str, dict]) -> dict[str, Any]:
    return {"label": "port", "format": hits.FORMAT, "seconds": 300.0, "pairs": pairs}


def row(seconds: float, **values: Any) -> dict[str, Any]:
    """A series row; `clearance` stands for `port.clearance` and so on."""
    names = {
        "clearance": "port.clearance",
        "clip": "port.clip_player",
        "pac": "port.pac",
        "drawn": "port.drawn",
        "ends": "moves.end_counts",
        "tag": "own.tag_slot",
        "severed": "port.severed",
        "cut": "port.cut_counter",
    }
    return {"t": seconds, **{names[key]: value for key, value in values.items()}}


def write_run(out: Path, seed: int, run: Run) -> None:
    """`out/seed-N/` as the runner leaves it."""
    folder = out / f"seed-{seed}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result.json").write_text(dumps_result(run.result), encoding="utf-8")
    if run.series:
        lines = "\n".join(json.dumps(item) for item in run.series)
        (folder / SERIES_FILE).write_text(lines + "\n", encoding="utf-8")
    if run.census is not None:
        (folder / CENSUS_FILE).write_text(json.dumps(run.census), encoding="utf-8")


MOVED = [row(0.0, cut=1, severed=False), row(3.0, cut=0, severed=True)]
STUCK = [row(0.0, cut=1, severed=False)] * 2


class Fake:
    """A stand-in for `suite.run_seeds`: writes one run per seed the way the runner does."""

    def __init__(
        self,
        moves: Callable[[int], int],
        sever: Callable[[int], list] | None = None,
        stick: live.Staged = staged,
    ):
        self.moves = moves
        self.sever = sever or (lambda seed: MOVED)
        self.stick = stick
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, path: Path, seeds: Sequence[int], lanes: Sequence[int], out: Path, *, port=None
    ) -> dict[int, Result]:
        self.calls.append({"file": path.stem, "seeds": list(seeds), "port": port, "out": out})
        results = {}
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        stick = self.stick(path, port)
        for seed in seeds:
            if path.stem == live.SEVER.removesuffix(".toml"):
                run = make_run(seed, series=self.sever(seed), scenario=sha, stick=stick)
            else:
                moves = 150 if port is None else self.moves(seed)
                run = make_run(seed, moves=moves, scenario=sha, stick=stick)
            write_run(out, seed, run)
            results[seed] = run.result
        return results
