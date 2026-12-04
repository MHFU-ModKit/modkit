# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A hypothesis state machine over a `ui_driver` client: random clicks, typing, keys and drags
from the live control tree, and the invariants that make a step a bug.

Tests only; shipped code never imports it. `Hunt` is one session (reset, step, check) that the
machine and `replay` share, so a found sequence checks exactly what the hunt did.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import hypothesis.strategies as st
from hypothesis import HealthCheck, Phase, settings
from hypothesis.stateful import RuleBasedStateMachine, rule, run_state_machine_as_test
from ui_driver.protocol import ERRORS, METHODS, DriverError, Reply

REFUSED = frozenset(ERRORS) - {"timeout", "protocol", "internal"}
"""Error codes where the driver refused what a user could not do either: no bug."""
PRESS = frozenset({"button", "check", "action", "menu"})
CHOOSE = frozenset({"choice", "list", "table", "tree", "tab"})
TYPE = frozenset({"field", "number"})
DRAW = frozenset({"canvas", "view"})
CONTROLS = PRESS | CHOOSE | TYPE | DRAW
"""Roles of a node a user acts on; the rest are containers."""
REJECT = ("cancel", "close", "no", "discard", "ok", "abort")
"""Button texts that dismiss a dialog, in the order tried."""
KEY = re.compile(
    r"^(?:(?:Ctrl|Shift|Alt|Meta)\+)*(?:[A-Za-z0-9]|F\d{1,2}|Del|Delete|Space|Tab|Return|Enter"
    r"|Escape|Backspace|Left|Right|Up|Down|Home|End|PgUp|PgDown|Plus|Minus)$"
)
"""A key sequence `key` takes; the rows of a shortcuts list that do not match are skipped."""
CLOSE_WAIT = 2.0
"""Seconds a dialog may stay open after Escape or its reject button."""
TEXT_SIZE = 12
"""Characters of a drawn text."""
STEPS_IN_BUG = 60
"""Steps a bug message prints at most."""


class Driver(Protocol):
    """What the machine needs of a client: `ui_driver.client.Client` and
    `ui_driver.qt.local.LocalDriver` both fit."""

    def call(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> Reply:
        """The reply to `method`; an error reply raises `DriverError`."""


@dataclass(frozen=True)
class Profile:
    """What an app tells the hunt: what never to touch, what to type, how long is too long."""

    main: str = "studio"
    """Name of the main window's root node; only its controls must be named."""
    skip: tuple[str, ...] = ()
    """Regexes on a control's path (searched): never acted on."""
    texts: tuple[str, ...] = ()
    """Texts typed beside random ones."""
    keys: tuple[str, ...] = ()
    """Shortcuts beside those the app's `state` lists."""
    skip_keys: tuple[str, ...] = ()
    """Shortcuts never sent."""
    undo: str | None = "Ctrl+Z"
    redo: str | None = "Ctrl+Shift+Z"
    reset: tuple[str, ...] = ()
    """The arguments of the `reset` that starts a session."""
    settle: float = 5.0
    """Seconds an action may take to settle before the app counts as stuck."""
    slow: str = "^$"
    """Regex on a target path: an action there may open a document and gets `slow_settle`."""
    slow_settle: float = 60.0
    answer: float = 5.0
    """Seconds `tree` may take."""
    named: bool = True
    """Every visible control of the main window must have a path."""
    unnamed_ok: tuple[tuple[str, str], ...] = (("*", "QMenuBar"), ("window", "QTabBar"))
    """(role of the parent or `*`, class) of controls that need no name: a menu bar only holds
    named menus, and a window's own tab bar is the tabbed docks'."""
    strict: bool = False
    """Qt warnings fail the step too (deep runs)."""


class Bug(AssertionError):
    """A step that broke an invariant: `kind` names it, the message holds the steps so far as
    driver requests, ready to paste into a found file."""

    def __init__(self, kind: str, detail: str, steps: Sequence[Mapping[str, Any]] = ()) -> None:
        shown = list(steps)[-STEPS_IN_BUG:]
        super().__init__(f"{kind}: {detail}\n{dumps(shown)}")
        self.kind = kind
        self.detail = detail
        self.steps = list(steps)


def dumps(steps: Iterable[Mapping[str, Any]]) -> str:
    """Steps as JSON lines, one driver request each."""
    return "\n".join(json.dumps(step, separators=(",", ":"), sort_keys=True) for step in steps)


def loads(text: str) -> list[dict[str, Any]]:
    """Steps from JSON lines; ValueError when a line is not a `method` with `params`."""
    steps = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        step = json.loads(line)
        if (
            not isinstance(step, dict)
            or step.get("method") not in METHODS
            or not isinstance(step.get("params", {}), dict)
        ):
            raise ValueError(f"line {number}: not a driver request: {line[:80]}")
        steps.append({"method": step["method"], "params": step.get("params", {})})
    return steps


def parented(
    root: Mapping[str, Any],
) -> Iterator[tuple[Mapping[str, Any] | None, Mapping[str, Any]]]:
    """Every node under `root` (itself included) with its parent, depth first."""
    stack: list[tuple[Mapping[str, Any] | None, Mapping[str, Any]]] = [(None, root)]
    while stack:
        parent, node = stack.pop()
        yield parent, node
        stack.extend((node, child) for child in reversed(node.get("children") or ()))


class Hunt:
    """One session on `driver`: steps in, and after each the invariants of the spec's 6.2."""

    def __init__(self, driver: Driver, profile: Profile) -> None:
        self.driver = driver
        self.profile = profile
        self.steps: list[dict[str, Any]] = []
        self.nodes: list[dict[str, Any]] = []
        self.shortcuts: list[str] = []
        self.refused: Counter[str] = Counter()
        self.warnings: list[str] = []
        self.skip = [re.compile(pattern) for pattern in profile.skip]
        self.slow = re.compile(profile.slow)

    # ---- session ----------------------------------------------------------------------- #

    def start(self) -> None:
        """A fresh app as the profile says, its tree and shortcuts read."""
        self.steps.clear()
        self.refused.clear()
        self.driver.call("reset", args=list(self.profile.reset), timeout=self.profile.slow_settle)
        state = self.driver.call("state").result
        self.shortcuts = [
            row["keys"]
            for row in state.get("shortcuts", ())
            if KEY.match(row["keys"]) and row["keys"] not in self.profile.skip_keys
        ]
        self.observe()

    def step(self, method: str, **params: Any) -> Reply | None:
        """One step: recorded, sent, checked. None when the driver refused it, as it would a
        user; raises `Bug` otherwise when an invariant breaks."""
        self.steps.append({"method": method, "params": dict(params)})
        wait = self.profile.settle
        if self.slow.search(str(params.get("target", ""))):
            wait = self.profile.slow_settle
        extra = {"timeout": wait} if METHODS[method].action else {}
        try:
            reply = self.driver.call(method, params, **extra)
        except DriverError as error:
            if error.code in REFUSED:
                self.refused[error.code] += 1
                return None
            raise Bug(error.code, error.message, self.steps) from None
        except ConnectionError as error:
            raise Bug("exception", f"the app is gone: {error}", self.steps) from None
        self.check(reply)
        self.observe()
        return reply

    # ---- invariants -------------------------------------------------------------------- #

    def check(self, reply: Reply) -> None:
        """Errors, a stuck app, an open dialog, warnings. An input the driver could not deliver
        (a key with no focus) is a refusal like any other, no bug of the app."""
        events = reply.events or {}
        errors = [error for error in events.get("errors") or () if error.get("source") != "driver"]
        self.refused["driver"] += len(events.get("errors") or ()) - len(errors)
        if errors:
            raise Bug("exception", json.dumps(errors, default=str), self.steps)
        warnings = list(events.get("warnings") or ())
        self.warnings += warnings
        if self.profile.strict and warnings:
            raise Bug("warning", "; ".join(warnings), self.steps)
        idle = reply.idle or {"ok": True}
        if not idle["ok"]:
            raise Bug(
                "stuck", f"not idle after {idle.get('ms')} ms: {idle.get('busy')}", self.steps
            )
        modal = events.get("modal")
        if modal is not None:
            self.close_dialog(modal)

    def close_dialog(self, modal: str) -> None:
        """Escape, then the dialog's reject button; a dialog still open after `CLOSE_WAIT` is a
        bug."""
        self.steps.append({"method": "key", "params": {"keys": "Escape"}})
        self.driver.call("key", keys="Escape", timeout=self.profile.settle)
        if self.dialog_open():
            for text in self.rejects(modal):
                target = {"within": modal, "role": "button", "text": text}
                self.steps.append({"method": "click", "params": {"target": target}})
                try:
                    self.driver.call("click", target=target, timeout=self.profile.settle)
                except DriverError:
                    continue
                if not self.dialog_open():
                    return
        if self.dialog_open():
            raise Bug("dialog cannot be closed", str(modal), self.steps)

    def dialog_open(self) -> bool:
        """Whether a modal is still up after `CLOSE_WAIT`."""
        try:
            self.driver.call("wait", {"for": "idle", "timeout": CLOSE_WAIT})
        except DriverError:
            pass  # not idle yet: the state below says whether the dialog is gone
        return bool(self.driver.call("state").result.get("modal"))

    def rejects(self, modal: str) -> list[str]:
        """The texts of the dialog's buttons that dismiss it."""
        try:
            found = self.driver.call("find", within=modal, role="button").result
        except DriverError:
            return []
        texts = {str(node.get("text") or "").strip(): None for node in found}
        return [text for word in REJECT for text in texts if text.lower().replace("&", "") == word]

    def observe(self) -> None:
        """Reads the tree (a slow answer is a bug), checks that every control of the main
        window is named, and keeps what the next step can act on."""
        start = time.monotonic()
        roots = self.driver.call("tree").result
        took = time.monotonic() - start
        if took > self.profile.answer:
            raise Bug("no answer", f"tree took {took:.1f} s", self.steps)
        nodes: list[dict[str, Any]] = []
        for root in roots:
            for parent, node in parented(root):
                state = node.get("state") or {}
                if node.get("role") not in CONTROLS or not state.get("visible"):
                    continue
                if state.get("read_only"):
                    continue  # text to read, as the names audit has it
                if (
                    self.profile.named
                    and root.get("name") == self.profile.main
                    and not node.get("path")
                    and not self.unnamed_ok(parent, node)
                ):
                    kind, text = node.get("class"), node.get("text")
                    raise Bug("unnamed control", f"{kind} {text!r}", self.steps)
                nodes.append(dict(node))
        self.nodes = nodes

    def unnamed_ok(self, parent: Mapping[str, Any] | None, node: Mapping[str, Any]) -> bool:
        """Whether the profile lets `node` go without a name."""
        role = None if parent is None else parent.get("role")
        return any(
            kind == node.get("class") and where in ("*", role)
            for where, kind in self.profile.unnamed_ok
        )

    # ---- what a step can act on -------------------------------------------------------- #

    def acts(
        self, roles: frozenset[str], nodes: Iterable[Mapping[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """Visible, enabled controls of `roles` with a path of their own, none to skip."""
        found = list(self.nodes if nodes is None else nodes)
        paths = Counter(node.get("path") for node in found)
        return [
            dict(node)
            for node in found
            if node.get("role") in roles
            and node.get("path")
            and paths[node["path"]] == 1
            and (node.get("state") or {}).get("enabled", True)
            and not any(pattern.search(node["path"]) for pattern in self.skip)
        ]

    def count_of(self, node: Mapping[str, Any]) -> int:
        """How many items a view, combo or tab bar of the tree holds."""
        items = node.get("items")
        if items is not None:
            return int(items.get("count", 0))
        try:
            found = self.driver.call("items", target=node["path"], count=1).result
        except DriverError:
            return 0
        return int(found.get("count", len(found.get("items", ()))))

    def menu_actions(self) -> list[dict[str, Any]]:
        """Every menu action, its menu open or not."""
        found = self.driver.call("find", role="action", all=True).result
        return self.acts(frozenset({"action"}), found)


def replay(driver: Driver, profile: Profile, steps: Iterable[Mapping[str, Any]]) -> Hunt:
    """`steps` on a fresh app; raises `Bug` at the first that breaks an invariant."""
    hunt = Hunt(driver, profile)
    hunt.start()
    for step in steps:
        hunt.step(step["method"], **step.get("params", {}))
    return hunt


ROLL_MAX = 2**16
"""A roll is a number below this; picks and positions are rolls scaled to what is there."""
ROLL = st.integers(0, ROLL_MAX - 1)
ROLLS = st.tuples(ROLL, ROLL, ROLL, ROLL, ROLL, ROLL)
"""Every rule draws the same six rolls whatever the app shows, so what hypothesis replays never
depends on the app's state (a draw that comes and goes with a list's length makes a flaky
strategy the moment a timer or a worker changes the list)."""


def pick(roll: int, count: int) -> int:
    """`roll` as an index below `count`."""
    return roll * count // ROLL_MAX


class GuiMachine(RuleBasedStateMachine):
    """Random user steps from the live tree; subclass through `machine`."""

    driver: Driver
    profile: Profile

    def __init__(self) -> None:
        super().__init__()
        self.hunt = Hunt(self.driver, self.profile)
        self.hunt.start()

    @rule(rolls=ROLLS)
    def press(self, rolls: tuple[int, ...]) -> None:
        """Click a button, a check box, a menu or a tab."""
        found = self.hunt.acts(PRESS | frozenset({"tab"}))
        if found:
            self.hunt.step("click", target=found[pick(rolls[0], len(found))]["path"])

    @rule(rolls=ROLLS, data=st.data())
    def edit(self, rolls: tuple[int, ...], data: st.DataObject) -> None:
        """Type a text into a field, or a number (a little out of range too) into a spin box."""
        text = data.draw(self.texts())
        found = self.hunt.acts(TYPE)
        if not found:
            return
        node = found[pick(rolls[0], len(found))]
        state = node.get("state") or {}
        if node["role"] == "number" and state.get("range"):
            low, high = state["range"]
            if isinstance(low, float) or isinstance(high, float):
                text = f"{low - 1 + rolls[1] / ROLL_MAX * (high - low + 2):.3f}"
            else:
                text = str(low - 1 + pick(rolls[1], high - low + 3))
        self.hunt.step(
            "type",
            target=node["path"],
            text=text,
            replace=rolls[2] % 2 == 0,
            submit=rolls[3] % 2 == 0,
        )

    @rule(rolls=ROLLS)
    def choose(self, rolls: tuple[int, ...]) -> None:
        """Pick an item of a combo, list, table or tree."""
        found = self.hunt.acts(CHOOSE)
        if not found:
            return
        node = found[pick(rolls[0], len(found))]
        count = self.hunt.count_of(node)
        if count:
            self.hunt.step("select", target=node["path"], item=pick(rolls[1], count))

    @rule(rolls=ROLLS)
    def menu(self, rolls: tuple[int, ...]) -> None:
        """Trigger a menu action."""
        found = self.hunt.menu_actions()
        if found:
            self.hunt.step("click", target=found[pick(rolls[0], len(found))]["path"])

    @rule(rolls=ROLLS)
    def shortcut(self, rolls: tuple[int, ...]) -> None:
        """Send a shortcut the app lists."""
        keys = [*self.hunt.shortcuts, *self.profile.keys]
        if keys:
            self.hunt.step("key", keys=keys[pick(rolls[0], len(keys))])

    @rule()
    def escape(self) -> None:
        """Escape."""
        self.hunt.step("key", keys="Escape")

    @rule()
    def undo(self) -> None:
        """Undo."""
        if self.profile.undo:
            self.hunt.step("key", keys=self.profile.undo)

    @rule()
    def redo(self) -> None:
        """Redo."""
        if self.profile.redo:
            self.hunt.step("key", keys=self.profile.redo)

    @rule(rolls=ROLLS)
    def canvas(self, rolls: tuple[int, ...]) -> None:
        """Drag, click or scroll inside a canvas or the 3D view."""
        found = [node for node in self.hunt.acts(DRAW) if node.get("geometry")]
        if not found:
            return
        node = found[pick(rolls[0], len(found))]
        width, height = node["geometry"][2:4]
        start = [pick(rolls[2], max(width, 1)), pick(rolls[3], max(height, 1))]
        end = [pick(rolls[4], max(width, 1)), pick(rolls[5], max(height, 1))]
        kind = ("drag", "click", "scroll")[pick(rolls[1], 3)]
        if kind == "drag":
            self.hunt.step("drag", target=node["path"], **{"from": start, "to": end}, steps=4)
        elif kind == "click":
            self.hunt.step("click", target=node["path"], at=start)
        else:
            delta = (-240, -120, 120, 240)[pick(rolls[2], 4)]
            self.hunt.step("scroll", target=node["path"], delta=delta)

    def texts(self) -> st.SearchStrategy[str]:
        """Printable ASCII up to `TEXT_SIZE` characters, and the profile's samples."""
        text = st.text(st.characters(min_codepoint=32, max_codepoint=126), max_size=TEXT_SIZE)
        return st.one_of(text, st.sampled_from(self.profile.texts)) if self.profile.texts else text


def machine(driver: Driver, profile: Profile) -> type[GuiMachine]:
    """The machine over `driver` and `profile`: run it with
    `hypothesis.stateful.run_state_machine_as_test`."""
    return type("Hunting", (GuiMachine,), {"driver": driver, "profile": profile})


def ci_settings(examples: int = 3, steps: int = 20, shrink: bool = True) -> settings:
    """The `ci` profile: few short examples, the same ones every run, no clock; `shrink` cuts a
    failing sequence down (each try replays it, so it takes a while)."""
    phases = [phase for phase in Phase if shrink or phase is not Phase.shrink]
    return settings(
        phases=phases,
        max_examples=examples,
        stateful_step_count=steps,
        deadline=None,
        database=None,
        derandomize=True,
        suppress_health_check=list(HealthCheck),
    )


def deep_settings(steps: int = 40) -> settings:
    """The `deep` profile: one random run of a few examples; the caller loops until its time
    is up."""
    return settings(
        max_examples=10,
        stateful_step_count=steps,
        deadline=None,
        database=None,
        suppress_health_check=list(HealthCheck),
    )


def found_bugs(error: BaseException) -> list[Bug]:
    """The `Bug`s in what hypothesis raised: itself, or a group of them (one per distinct
    bug)."""
    if isinstance(error, Bug):
        return [error]
    if isinstance(error, BaseExceptionGroup):
        return [bug for member in error.exceptions for bug in found_bugs(member)]
    return []


def hunt_until(
    connect: Callable[[], AbstractContextManager[Driver]],
    profiles: Sequence[Profile],
    seconds: float,
    out: Path,
    clock: Callable[[], float] = time.monotonic,
) -> list[Path]:
    """Deep hunting: rounds of `deep_settings`, each on a fresh app from `connect` and the
    next of `profiles`, until `seconds` are up (a round in progress finishes). Every bug's steps
    go to `out/<kind>-<number>.jsonl`; the files are returned."""
    out.mkdir(parents=True, exist_ok=True)
    end = clock() + seconds
    written: list[Path] = []
    round_number = 0
    while clock() < end:
        profile = profiles[round_number % len(profiles)]
        round_number += 1
        with connect() as driver:
            try:
                run_state_machine_as_test(machine(driver, profile), settings=deep_settings())
            except Exception as error:  # a bug is the finding; anything else is one too
                bugs = found_bugs(error) or [Bug("unexpected", f"{type(error).__name__}: {error}")]
                for bug in bugs:
                    name = f"{bug.kind.replace(' ', '-')}-{len(written) + 1}.jsonl"
                    (out / name).write_text(f"{dumps(bug.steps)}\n", encoding="utf-8")
                    (out / name).with_suffix(".txt").write_text(bug.detail + "\n", encoding="utf-8")
                    written.append(out / name)
    return written
