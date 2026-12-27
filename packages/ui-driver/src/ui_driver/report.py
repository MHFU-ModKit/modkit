# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A run's report: metrics from the transcript, the task's success checks, the evidence copied.

    entries = load_transcript(session / "transcript.jsonl")
    numbers = metrics(entries)                          # actions, lookups, errors, silent ...
    report(session, task, out, root=checkout)           # report.json, transcript and shots in out

The metrics read the transcript only, so a replay and a reviewer's run are counted alike. A
silent action is one that succeeded and showed nothing: no `changed` node, no status message, no
modal and no popup.
"""

from __future__ import annotations

import importlib
import json
import re
import shlex
import shutil
import subprocess
import tomllib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

from simpleeval import EvalWithCompoundTypes  # type: ignore[import-untyped]  # ships no stubs

from ui_driver.client import Client
from ui_driver.outdir import outside_repos
from ui_driver.protocol import LOOKUPS, METHODS, DriverError, Entry, events_in, load_transcript
from ui_driver.tasks import Success, Task, fill
from ui_driver.transport import SHOTS, TRANSCRIPT, Session

COMMAND_TIMEOUT: Final = 300.0
"""Seconds a success command may run."""
UNDO_KEYS: Final = re.compile(r"(ctrl|cmd|meta)\+z", re.IGNORECASE)
FUNCTIONS: Final[Mapping[str, Callable[..., Any]]] = {
    "any": any,
    "all": all,
    "len": len,
    "min": min,
    "max": max,
    "sum": sum,
    "abs": abs,
    "sorted": sorted,
    "set": set,
}
"""What a `holds` expression may call, beside the operators."""


@dataclass(frozen=True)
class Metrics:
    """What a transcript shows of a run."""

    actions: int = 0
    lookups: int = 0
    errors: Mapping[str, int] = field(default_factory=dict)
    """Error replies by code."""
    app_errors: int = 0
    """Errors the app itself raised during actions (`events.errors`), and `unanswered` requests."""
    undos: int = 0
    silent: int = 0
    seconds: float = 0.0


@dataclass(frozen=True)
class Check:
    """One success check's verdict."""

    label: str
    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class Report:
    """The report of one run: `report.json`."""

    task: str
    metrics: Metrics
    checks: Sequence[Check]
    budget_actions: int
    budget_minutes: int

    @property
    def passed(self) -> bool:
        """Every success check holds."""
        return bool(self.checks) and all(check.ok for check in self.checks)

    @property
    def within_budget(self) -> bool:
        """Actions and minutes are inside the task's budget."""
        return (
            self.metrics.actions <= self.budget_actions
            and self.metrics.seconds <= self.budget_minutes * 60
        )

    def json(self) -> str:
        """The report as JSON text."""
        body = asdict(self) | {"passed": self.passed, "within_budget": self.within_budget}
        return json.dumps(body, indent=1, ensure_ascii=False) + "\n"


def _is_undo(request: Mapping[str, Any]) -> bool:
    params = request.get("params", {})
    if request.get("method") == "key":
        return bool(UNDO_KEYS.fullmatch(str(params.get("keys", ""))))
    if request.get("method") in ("click", "select"):
        target = params.get("target")
        return isinstance(target, str) and target.rsplit("/", 1)[-1] == "undo"
    return False


def _silent(reply: Mapping[str, Any]) -> bool:
    events = reply.get("events") or {}
    shown = (events.get("changed"), events.get("message"), events.get("modal"), events.get("popup"))
    return "result" in reply and not any(shown)


def unanswered(entries: Sequence[Entry]) -> list[Mapping[str, Any]]:
    """The requests without a reply: the app died or hung in them. Each client counts its ids
    from 1, so replies pair off per id in order; `quit` may close the app before it answers."""
    waiting: dict[Any, list[Mapping[str, Any]]] = {}
    for entry in entries:
        if entry.request is not None:
            waiting.setdefault(entry.request.get("id"), []).append(entry.request)
        elif entry.reply is not None and (asked := waiting.get(entry.reply.get("id"))):
            asked.pop(0)
    return [
        request
        for asked in waiting.values()
        for request in asked
        if request.get("method") != "quit"
    ]


def metrics(entries: Sequence[Entry]) -> Metrics:
    """Actions, lookups, error replies by code, app errors, undos, silent actions and wall time
    of a transcript; a request that never got its reply still counts as sent."""
    requests: dict[Any, Mapping[str, Any]] = {}
    codes: Counter[str] = Counter()
    actions = lookups = app_errors = undos = silent = 0
    for entry in entries:
        if entry.request is not None:
            method = entry.request.get("method")
            requests[entry.request.get("id")] = entry.request
            known = METHODS.get(str(method))
            actions += bool(known and known.action)
            lookups += method in LOOKUPS
            undos += _is_undo(entry.request)
        elif entry.reply is not None:
            error = entry.reply.get("error")
            if isinstance(error, dict):
                codes[str(error.get("code", "internal"))] += 1
            sent = requests.get(entry.reply.get("id"), {})
            known = METHODS.get(str(sent.get("method")))
            if known and "result" in entry.reply:
                app_errors += len(events_in(entry.reply).get("errors") or [])
                silent += bool(known.action) and _silent(entry.reply)
    app_errors += len(unanswered(entries))
    seconds = entries[-1].at - entries[0].at if entries else 0.0
    return Metrics(
        actions, lookups, dict(sorted(codes.items())), app_errors, undos, silent, seconds
    )


# ---- success checks ---------------------------------------------------------------------- #


def schema_loader(name: str, root: Path) -> Callable[[Path], object]:
    """The loader of registry schema `name`, from `root`'s release-please-config.json."""
    config = json.loads((root / "release-please-config.json").read_text(encoding="utf-8"))
    for package in config.get("packages", {}).values():
        for schema in package.get("x-modkit", {}).get("schemas", []):
            if schema["name"] == name:
                module, _, attribute = schema["load"].partition(":")
                loader: Callable[[Path], object] = getattr(
                    importlib.import_module(module), attribute
                )
                return loader
    raise LookupError(f"no schema {name!r} in the registry")


def _document(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    return tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)


def _node_check(success: Success, client: Client | None) -> Check:
    if client is None:
        return Check(success.label, False, "the app is not running")
    assert success.node is not None
    try:
        nodes = client.call("tree", {"root": success.node, "depth": 0, "all": True}).result
    except DriverError as error:
        return Check(success.label, False, str(error))
    state = nodes[0]["state"]
    wrong = {key: state.get(key) for key, want in success.state.items() if state.get(key) != want}
    return Check(
        success.label, not wrong, f"state {wrong}, wanted {dict(success.state)}" if wrong else ""
    )


def check_success(
    success: Success,
    *,
    session: Path,
    root: Path,
    lane: int | None = None,
    client: Client | None = None,
    port: int | None = None,
) -> Check:
    """One success check; a missing file, a failing loader or a bad expression is a failed check
    with its reason, never an exception."""
    fields = {"session": session, "root": root, "lane": lane, "port": port}
    label = success.label
    try:
        if success.kind == "node":
            return _node_check(success, client)
        if success.kind == "command":
            assert success.command is not None
            done = subprocess.run(
                shlex.split(fill(success.command, **fields)),
                cwd=root,
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT,
                check=False,
            )
            return Check(label, done.returncode == 0, (done.stdout + done.stderr).strip()[-400:])
        assert success.file is not None
        path = Path(fill(success.file, **fields))
        if success.kind == "schema":
            assert success.schema is not None
            schema_loader(success.schema, root)(path)
            return Check(label, True)
        assert success.holds is not None
        evaluator = EvalWithCompoundTypes(names={"doc": _document(path)}, functions=dict(FUNCTIONS))
        held = bool(evaluator.eval(success.holds.strip()))
        return Check(label, held, "" if held else "the expression is false")
    except Exception as error:  # noqa: BLE001  # any failure of a check is its verdict
        return Check(label, False, f"{type(error).__name__}: {error}")


def check_all(
    task: Task,
    *,
    session: Path,
    root: Path,
    lane: int | None = None,
    client: Client | None = None,
    port: int | None = None,
) -> list[Check]:
    """Every success check of `task`, in file order."""
    return [
        check_success(each, session=session, root=root, lane=lane, client=client, port=port)
        for each in task.success
    ]


def _connect(session: Path) -> Client | None:
    try:
        return Client.session(session, timeout=0.5, reply_timeout=10.0)
    except (TimeoutError, OSError):
        return None


def report(
    session: Path,
    task: Task,
    out: Path,
    *,
    root: Path,
    lane: int | None = None,
    port: int | None = None,
    guard: Callable[[Path], Path] = outside_repos,
) -> Report:
    """Measure `session`'s transcript, check `task`'s success, and write `report.json` with a
    copy of the transcript and the shots to `out`."""
    out = guard(out)
    paths = Session(session)
    entries = load_transcript(paths.transcript)
    client = _connect(session)
    try:
        checks = check_all(task, session=session, root=root, lane=lane, client=client, port=port)
    finally:
        if client is not None:
            client.close()
    checks += [
        Check(f"reply to {request.get('method')}", False, "none: the app died or hung")
        for request in unanswered(entries)
    ]
    done = Report(task.name, metrics(entries), checks, task.budget.actions, task.budget.minutes)
    shutil.copy2(paths.transcript, out / TRANSCRIPT)
    if paths.shots.is_dir():
        shutil.copytree(paths.shots, out / SHOTS, dirs_exist_ok=True)
    (out / "report.json").write_text(done.json(), encoding="utf-8")
    return done
