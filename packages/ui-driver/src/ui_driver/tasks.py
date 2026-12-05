# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Task files (schema `ui-task` 1): a goal for a reviewer, how to judge it, one known path.

    task = load("apps/studio/tasks/wall_climbable.toml")
    problems(task, load_names("apps/studio/tests/ui/golden/names.txt"))   # [] when it is sound

A task names paths, species and stage numbers, never a widget's coordinates. `goal` is all a
reviewer is told; `[[step]]` is the reference path (driver requests) that `ui-driver run` replays
and counts. `{session}`, `{lane}`, `{root}` and `{port}` in a file, command or argument stand for
the session directory, the lane number, the modkit checkout and the port a `game.serve` helper
printed.
"""

from __future__ import annotations

import ast
import re
import string
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from ui_driver.protocol import DriverError, check_request

SCHEMA: Final = 1
APPS: Final = ("studio", "hud")
NEEDS: Final = ("mhfu_data", "mhp3rd_data", "lane")
PLACEHOLDERS: Final = frozenset({"session", "lane", "root", "port"})
REF: Final = re.compile(r"w\d+")
"""A tree ref: it changes between runs, so a task never names one."""
KEYED: Final = re.compile(r"\.[a-z0-9_]+$")
"""The key of a repeated control (`panel.shapes`), which a names golden folds to `panel.*`."""


class TaskError(ValueError):
    """A task file that is not a `ui-task` 1 document."""


@dataclass(frozen=True)
class Budget:
    """What a reviewer may spend: driver actions and wall minutes."""

    actions: int
    minutes: int


@dataclass(frozen=True)
class Copy:
    """A modkit file copied into the session before the app starts."""

    source: str
    target: str


@dataclass(frozen=True)
class Start:
    """How the app starts: its arguments and the files it needs in the session."""

    args: tuple[str, ...] = ()
    copy: tuple[Copy, ...] = ()


@dataclass(frozen=True)
class Game:
    """What the app talks to: a lane, the commands that bring the game to the task's start, and
    a helper (`serve`) that runs beside the app and prints its port on its first line."""

    lane: bool = False
    prepare: tuple[str, ...] = ()
    serve: tuple[str, ...] = ()


@dataclass(frozen=True)
class Success:
    """One check after the run: a file against a schema, a file holding an expression over
    `doc`, a command that exits 0, or a control's state."""

    schema: str | None = None
    file: str | None = None
    holds: str | None = None
    command: str | None = None
    node: str | None = None
    state: Mapping[str, Any] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        """`schema`, `holds`, `command` or `node`."""
        if self.command is not None:
            return "command"
        if self.node is not None:
            return "node"
        return "schema" if self.schema is not None else "holds"

    @property
    def label(self) -> str:
        """A short name for a report line."""
        if self.kind == "command":
            return f"command {self.command}"
        if self.kind == "node":
            return f"node {self.node}"
        return f"{self.kind} {self.file}"


@dataclass(frozen=True)
class Step:
    """One driver request of the reference path."""

    method: str
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Task:
    """A task file."""

    name: str
    app: str
    goal: str
    budget: Budget
    success: tuple[Success, ...]
    step: tuple[Step, ...]
    needs: tuple[str, ...] = ()
    transient: tuple[str, ...] = ()
    """Controls that exist only while shown (a dialog, the bar of the picked node), as paths or
    `name.*` patterns: steps may name them and what is under them; no names golden lists them."""
    start: Start = field(default_factory=Start)
    game: Game = field(default_factory=Game)


def _table(value: object, where: str, allowed: Collection[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TaskError(f"{where} must be a table")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise TaskError(f"{where} has no {', '.join(unknown)}")
    return value


def _text(table: Mapping[str, Any], key: str, where: str, *, required: bool = True) -> Any:
    value = table.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise TaskError(f"{where}.{key} must be a non-empty string")
    return value


def _texts(table: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(each, str) for each in value):
        raise TaskError(f"{where}.{key} must be a list of strings")
    return tuple(value)


def _count(table: Mapping[str, Any], key: str, where: str) -> int:
    value = table.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise TaskError(f"{where}.{key} must be a whole number >= 1")
    return value


def _copy(value: object, where: str) -> Copy:
    table = _table(value, where, ("source", "target"))
    return Copy(_text(table, "source", where), _text(table, "target", where))


def _success(value: object, where: str) -> Success:
    table = _table(value, where, ("schema", "file", "holds", "command", "node", "state"))
    texts = {key: _text(table, key, where, required=False) for key in table if key != "state"}
    state = table.get("state", {})
    if not isinstance(state, dict):
        raise TaskError(f"{where}.state must be a table")
    return Success(
        texts.get("schema"),
        texts.get("file"),
        texts.get("holds"),
        texts.get("command"),
        texts.get("node"),
        state,
    )


def _step(value: object, where: str) -> Step:
    table = _table(value, where, ("method", "params"))
    params = table.get("params", {})
    if not isinstance(params, dict):
        raise TaskError(f"{where}.params must be a table")
    return Step(_text(table, "method", where), params)


def parse(document: Mapping[str, Any]) -> Task:
    """A task from a loaded TOML document; TaskError names the first thing that is wrong."""
    top = _table(
        document,
        "the file",
        (
            "schema",
            "name",
            "app",
            "goal",
            "needs",
            "transient",
            "budget",
            "start",
            "game",
            "success",
            "step",
        ),
    )
    if top.get("schema") != SCHEMA:
        raise TaskError(f"schema must be {SCHEMA}, not {top.get('schema')!r}")
    budget = _table(top.get("budget"), "budget", ("actions", "minutes"))
    start = _table(top.get("start", {}), "start", ("args", "copy"))
    game = _table(top.get("game", {}), "game", ("lane", "prepare", "serve"))
    lane = game.get("lane", False)
    if not isinstance(lane, bool):
        raise TaskError("game.lane must be true or false")
    sections = {key: top.get(key, []) for key in ("success", "step")}
    for key, rows in sections.items():
        if not isinstance(rows, list):
            raise TaskError(f"[[{key}]] must be an array of tables")
    copies = start.get("copy", [])
    if not isinstance(copies, list):
        raise TaskError("start.copy must be a list of {source, to} tables")
    return Task(
        name=_text(top, "name", "the file"),
        app=_text(top, "app", "the file"),
        goal=_text(top, "goal", "the file"),
        budget=Budget(_count(budget, "actions", "budget"), _count(budget, "minutes", "budget")),
        success=tuple(
            _success(row, f"success {number}") for number, row in enumerate(sections["success"], 1)
        ),
        step=tuple(_step(row, f"step {number}") for number, row in enumerate(sections["step"], 1)),
        needs=_texts(top, "needs", "the file"),
        transient=_texts(top, "transient", "the file"),
        start=Start(
            _texts(start, "args", "start"),
            tuple(_copy(row, f"start.copy {number}") for number, row in enumerate(copies, 1)),
        ),
        game=Game(lane, _texts(game, "prepare", "game"), _texts(game, "serve", "game")),
    )


def load(path: Path | str) -> Task:
    """A task file; TaskError (a ValueError) names the file and the first fault."""
    path = Path(path)
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
        return parse(document)
    except (tomllib.TOMLDecodeError, TaskError) as error:
        raise TaskError(f"{path}: {error}") from None


def load_names(path: Path | str) -> frozenset[str]:
    """The control paths of a names golden, one per line."""
    text = Path(path).read_text(encoding="utf-8")
    return frozenset(line.strip() for line in text.splitlines() if line.strip())


def golden_of(task_file: Path | str) -> Path | None:
    """The names golden beside a task file's app (`<app>/tasks/X.toml` -> `<app>/tests/ui/golden/
    names.txt`), or None where the app has none."""
    golden = Path(task_file).resolve().parent.parent / "tests" / "ui" / "golden" / "names.txt"
    return golden if golden.is_file() else None


def placeholders(text: str) -> set[str]:
    """The `{name}` fields of `text`."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def fill(text: str, **values: object) -> str:
    """`text` with its `{session}`, `{lane}` and `{root}` fields replaced."""
    return text.format(**values)


def fill_params(value: Any, **values: object) -> Any:
    """`value` (a step's parameters) with the fields of every string in it replaced."""
    if isinstance(value, str):
        return fill(value, **values)
    if isinstance(value, dict):
        return {key: fill_params(each, **values) for key, each in value.items()}
    if isinstance(value, list):
        return [fill_params(each, **values) for each in value]
    return value


def _safe_relative(text: str, where: str) -> list[str]:
    path = Path(text)
    if path.is_absolute() or ".." in path.parts:
        return [f"{where}: {text!r} must be a relative path that stays put"]
    return []


def _paths_of(params: Mapping[str, Any]) -> list[tuple[str, object]]:
    """The control paths a step's parameters name: `target`, `root`, `within`, and a wait's."""
    found: list[tuple[str, object]] = []
    for key in ("target", "root", "within"):
        if key in params:
            found.append((key, params[key]))
    condition = params.get("for")
    if isinstance(condition, dict) and "target" in condition:
        found.append(("for.target", condition["target"]))
    return found


@dataclass(frozen=True)
class Golden:
    """What a step may name: the golden's control paths and a task's transient controls."""

    names: Collection[str]
    transient: tuple[str, ...] = ()


def _known(path: str, golden: Golden, *, container: bool) -> bool:
    """Whether `path` is a name of the golden or a transient control (or under one), or for a
    container the parent of a name."""
    names = golden.names
    folded = KEYED.sub(".*", path)
    if path in names or folded in names:
        return True
    if any(each in (path, folded) or path.startswith(each + "/") for each in golden.transient):
        return True
    return container and any(name.startswith(path + "/") for name in names)


def _path_problems(key: str, value: object, names: Golden | None) -> list[str]:
    container = key.split(".")[-1] in ("root", "within")
    if isinstance(value, dict):  # a query: its `within` is the path
        inner = value.get("within")
        return [] if inner is None else _path_problems(f"{key}.within", inner, names)
    if not isinstance(value, str):
        return [f"{key} must be a path or a query, not {value!r}"]
    if REF.fullmatch(value):
        return [f"{key} {value!r} is a ref, which changes between runs: name the path"]
    if names is not None and not _known(value, names, container=container):
        return [f"{key} {value!r} is not in the names golden"]
    return []


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [text for each in items for text in _strings(each)]


def _step_problems(number: int, step: Step, names: Golden | None) -> list[str]:
    where = f"step {number} ({step.method})"
    fields = [problem for text in _strings(step.params) for problem in _unknown_fields(where, text)]
    if fields:
        return fields
    try:
        check_request({"method": step.method, "params": dict(step.params)})
    except DriverError as error:
        return [f"{where}: {error.message}"]
    return [
        f"{where}: {problem}"
        for key, value in _paths_of(step.params)
        for problem in _path_problems(key, value, names)
    ]


def _success_problems(number: int, success: Success, names: Golden | None) -> list[str]:
    where = f"success {number}"
    given = {
        key: getattr(success, key)
        for key in ("schema", "file", "holds", "command", "node")
        if getattr(success, key) is not None
    }
    shapes = ({"schema", "file"}, {"file", "holds"}, {"command"}, {"node"})
    if set(given) not in shapes:
        return [f"{where}: give schema+file, file+holds, command, or node (got {sorted(given)})"]
    problems = []
    if success.file is not None:
        problems += _unknown_fields(where, success.file)
    if success.command is not None:
        problems += _unknown_fields(where, success.command)
    if success.holds is not None:
        try:
            ast.parse(success.holds.strip(), mode="eval")
        except SyntaxError as error:
            problems.append(f"{where}: holds is not an expression: {error.msg}")
    if success.node is not None:
        problems += [f"{where}: {each}" for each in _path_problems("node", success.node, names)]
    elif success.state:
        problems.append(f"{where}: state belongs to a node")
    return problems


def _unknown_fields(where: str, text: str) -> list[str]:
    unknown = sorted(placeholders(text) - PLACEHOLDERS)
    return [f"{where}: no field {{{name}}} in {text!r}" for name in unknown]


def problems(task: Task, names: Collection[str] | None = None) -> list[str]:
    """Everything wrong with `task`: its schema rules, every step's request and path (against
    `names` when given), and the success checks. Empty when the file is sound."""
    found: list[str] = []
    golden = None if names is None else Golden(names, task.transient)
    if task.app not in APPS:
        found.append(f"app must be one of {', '.join(APPS)}")
    found += [
        f"needs {need!r} is not one of {', '.join(NEEDS)}"
        for need in task.needs
        if need not in NEEDS
    ]
    if task.game.lane != ("lane" in task.needs):
        found.append("game.lane and needs = [..., 'lane'] go together")
    if not task.success:
        found.append("at least one [[success]]")
    if not task.step:
        found.append("at least one [[step]]")
    for entry in task.start.copy:
        found += _safe_relative(entry.target, "start.copy.target")
        found += _safe_relative(entry.source, "start.copy.source")
    for text in (*task.start.args, *task.game.prepare, *task.game.serve):
        found += _unknown_fields("start/game", text)
    if len(task.game.serve) > 1:
        found.append("game.serve takes one command")
    for number, step in enumerate(task.step, 1):
        found += _step_problems(number, step, golden)
    for number, success in enumerate(task.success, 1):
        found += _success_problems(number, success, golden)
    return found
