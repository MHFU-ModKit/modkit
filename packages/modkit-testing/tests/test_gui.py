# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hunt's invariants and rules, against a scripted driver: no Qt, no app."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from hypothesis.stateful import run_state_machine_as_test
from modkit_testing.gui import (
    Bug,
    Hunt,
    Profile,
    ci_settings,
    dumps,
    loads,
    machine,
    replay,
)
from ui_driver.protocol import METHODS, DriverError, Reply

IDLE = {"ok": True, "ms": 1, "busy": []}


def node(path: str, role: str, **state: Any) -> dict[str, Any]:
    """A tree node as the Qt backend gives it."""
    name = path.rpartition("/")[2]
    shown = {"enabled": True, "visible": True, **state}
    return {
        "path": path,
        "ref": "w1",
        "name": name,
        "role": role,
        "class": "Thing",
        "text": name,
        "state": shown,
        "geometry": [0, 0, 80, 40],
        "children": [],
    }


class Scripted:
    """A driver over a fixed tree; `react` turns an action into its events or an error."""

    def __init__(
        self,
        controls: list[dict[str, Any]] | None = None,
        react: Callable[[str, dict[str, Any]], dict[str, Any] | DriverError | None] | None = None,
    ) -> None:
        body = controls if controls is not None else [node("studio/go", "button")]
        self.root = {**node("studio", "window"), "children": body}
        self.react = react or (lambda method, params: None)
        self.log: list[tuple[str, dict[str, Any]]] = []
        self.modal: str | None = None
        self.tree_seconds = 0.0
        #: windows beside the main one
        self.others: list[dict[str, Any]] = []

    def calls(self) -> Counter[str]:
        """How many requests of each method came in."""
        return Counter(method for method, _ in self.log)

    def call(self, method: str, params: dict[str, Any] | None = None, **more: Any) -> Reply:
        got = {**(params or {}), **more}
        self.log.append((method, got))
        if method == "tree":
            time.sleep(self.tree_seconds)
            return Reply([self.root, *self.others])
        if method == "state":
            return Reply(
                {"shortcuts": [{"keys": "Ctrl+S"}, {"keys": "wheel"}], "modal": self.modal}
            )
        if method == "find":
            return Reply(self.found(got))
        if method == "items":
            return Reply({"count": 3})
        if not METHODS[method].action:
            return Reply({})
        events: dict[str, Any] = {"errors": [], "warnings": [], "modal": None}
        answer = None if method == "reset" else self.react(method, got)
        if isinstance(answer, DriverError):
            raise answer
        events.update(answer or {})
        self.modal = events["modal"] or self.modal
        return Reply({}, {**IDLE, **events.pop("idle", {})}, events)

    def found(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        """Nodes by role; a dialog's buttons for a `within`."""
        if "within" in query:
            return [node("dialog/cancel", "button"), node("dialog/Open", "button")]
        return [
            child
            for child in self.root["children"]
            if child["role"] == query.get("role", child["role"])
        ]


def hunt(scripted: Scripted, **over: Any) -> Hunt:
    session = Hunt(scripted, Profile(**over))
    session.start()
    return session


def test_a_refusal_is_no_bug() -> None:
    session = hunt(Scripted(react=lambda method, params: DriverError("hidden", "gone")))
    assert session.step("click", target="studio/go") is None
    assert session.refused == {"hidden": 1}


@pytest.mark.parametrize("code", ["internal", "timeout", "protocol"])
def test_a_fault_of_the_driver_is_a_bug(code: str) -> None:
    session = hunt(Scripted(react=lambda method, params: DriverError(code, "broke")))
    with pytest.raises(Bug) as caught:
        session.step("click", target="studio/go")
    assert caught.value.kind == code
    assert '"target":"studio/go"' in str(caught.value)


def test_a_dead_app_is_an_exception() -> None:
    def die(method: str, params: dict[str, Any]) -> None:
        raise ConnectionError("closed")

    with pytest.raises(Bug, match="exception: the app is gone") as caught:
        hunt(Scripted(react=die)).step("click", target="studio/go")
    assert caught.value.kind == "exception"


def test_an_error_event_is_an_exception() -> None:
    errors = {"errors": [{"source": "app", "message": "add item: boom"}]}
    with pytest.raises(Bug, match="add item: boom") as caught:
        hunt(Scripted(react=lambda method, params: errors)).step("click", target="studio/go")
    assert caught.value.kind == "exception"


def test_an_input_the_driver_could_not_deliver_is_a_refusal() -> None:
    nobody = {"errors": [{"source": "driver", "message": "no control has the keyboard"}]}
    session = hunt(Scripted(react=lambda method, params: nobody))
    assert session.step("key", keys="Escape") is not None
    assert session.refused == {"driver": 1}


def test_an_app_that_never_settles_is_stuck() -> None:
    busy = {"idle": {"ok": False, "ms": 5000, "busy": ["opening a.toml"]}}
    with pytest.raises(Bug, match="opening a.toml") as caught:
        hunt(Scripted(react=lambda method, params: busy)).step("click", target="studio/go")
    assert caught.value.kind == "stuck"


def test_a_warning_fails_only_a_strict_profile() -> None:
    warned = {"warnings": ["QObject: something"]}
    lax = hunt(Scripted(react=lambda method, params: warned))
    lax.step("click", target="studio/go")
    assert lax.warnings == ["QObject: something"]
    with pytest.raises(Bug) as caught:
        hunt(Scripted(react=lambda method, params: warned), strict=True).step(
            "click", target="studio/go"
        )
    assert caught.value.kind == "warning"


def test_a_control_without_a_name_is_a_bug() -> None:
    nameless = {**node("studio/x", "button"), "path": None, "name": None}
    with pytest.raises(Bug, match="unnamed control") as caught:
        hunt(Scripted([nameless]))
    assert caught.value.kind == "unnamed control"


def test_text_to_read_needs_no_name() -> None:
    log = {**node("studio/log", "field", read_only=True), "path": None, "name": None}
    assert hunt(Scripted([log])).nodes == []


def test_a_menu_bar_and_a_docks_tab_bar_need_no_name() -> None:
    bar = {**node("studio/bar", "menu"), "path": None, "name": None, "class": "QMenuBar"}
    tabs = {**node("studio/tabs", "tab"), "path": None, "name": None, "class": "QTabBar"}
    assert hunt(Scripted([bar, tabs])).nodes
    inner = {**node("studio/panel", "dock"), "children": [tabs]}
    with pytest.raises(Bug, match="unnamed control: QTabBar"):
        hunt(Scripted([inner]))


def test_a_dialog_of_qt_is_not_held_to_names() -> None:
    nameless = {**node("x", "button"), "path": None, "name": None}
    scripted = Scripted()
    scripted.others = [{**node("box", "dialog"), "name": None, "children": [nameless]}]
    assert hunt(scripted).nodes


def test_a_slow_tree_is_no_answer() -> None:
    scripted = Scripted()
    scripted.tree_seconds = 0.05
    with pytest.raises(Bug) as caught:
        hunt(scripted, answer=0.01)
    assert caught.value.kind == "no answer"


def test_escape_closes_a_dialog() -> None:
    scripted = Scripted()

    def ask(method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if method == "key":
            scripted.modal = None
            return None
        return {"modal": "revert"}

    scripted.react = ask
    session = hunt(scripted)
    session.step("click", target="studio/go")
    assert session.steps[-1] == {"method": "key", "params": {"keys": "Escape"}}


def test_the_reject_button_closes_what_escape_cannot() -> None:
    scripted = Scripted()

    def stubborn(method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        target = params.get("target")
        if method == "click" and isinstance(target, dict) and target["text"] == "cancel":
            scripted.modal = None
            return None
        return {"modal": "ask"} if method == "click" else None

    scripted.react = stubborn
    session = hunt(scripted)
    session.step("click", target="studio/go")
    assert session.steps[-1] == {
        "method": "click",
        "params": {"target": {"within": "ask", "role": "button", "text": "cancel"}},
    }
    assert scripted.modal is None


def test_a_dialog_that_stays_is_a_bug() -> None:
    scripted = Scripted(
        react=lambda method, params: {"modal": "ask"} if method == "click" else None
    )
    with pytest.raises(Bug, match="dialog cannot be closed") as caught:
        hunt(scripted).step("click", target="studio/go")
    assert caught.value.kind == "dialog cannot be closed"


def test_only_named_enabled_unique_visible_controls_are_acted_on() -> None:
    controls = [
        node("studio/ok", "button"),
        node("studio/off", "button", enabled=False),
        node("studio/twin", "button"),
        node("studio/twin", "button"),
        node("studio/hidden", "button", visible=False),
        node("studio/send", "button"),
        node("studio/row", "list"),
    ]
    session = hunt(Scripted(controls), skip=("send$",))
    assert [found["path"] for found in session.acts(frozenset({"button"}))] == ["studio/ok"]


def test_a_found_sequence_round_trips_and_replays() -> None:
    steps = [
        {"method": "click", "params": {"target": "studio/go"}},
        {"method": "type", "params": {"target": "studio/f", "text": "ab"}},
    ]
    assert loads(dumps(steps)) == steps
    scripted = Scripted()
    replay(scripted, Profile(), steps)
    assert scripted.calls()["reset"] == 1 and scripted.calls()["type"] == 1


def test_a_replay_meets_the_bug_again() -> None:
    errors = {"errors": [{"source": "app", "message": "boom"}]}
    scripted = Scripted(react=lambda method, params: errors)
    with pytest.raises(Bug):
        replay(scripted, Profile(), [{"method": "click", "params": {"target": "studio/go"}}])


@pytest.mark.parametrize("line", ["nope", '{"method": "dance"}', '{"method":"click","params":1}'])
def test_a_bad_line_is_refused(line: str) -> None:
    with pytest.raises(ValueError, match="line 1"):
        loads(line)


CONTROLS = [
    node("studio/go", "button"),
    node("studio/note", "field"),
    node("studio/count", "number", range=[0, 9]),
    node("studio/ratio", "number", range=[0.0, 1.0]),
    node("studio/kind", "choice"),
    node("studio/canvas", "canvas"),
    node("studio/menu_file/save", "action"),
]


def test_the_machine_uses_every_kind_of_step() -> None:
    scripted = Scripted(CONTROLS)
    run_state_machine_as_test(
        machine(scripted, Profile(texts=("sample",), keys=("Ctrl+K",))),
        settings=ci_settings(examples=30, steps=20),
    )
    assert set(scripted.calls()) >= {"click", "type", "select", "key", "drag", "scroll", "find"}
    typed = [params["text"] for method, params in scripted.log if method == "type"]
    assert any(text.lstrip("-").isdigit() for text in typed)
    assert "wheel" not in [params.get("keys") for _, params in scripted.log]


def test_the_machine_finds_a_planted_bug_and_shrinks_it() -> None:
    def bomb(method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if params.get("target") == "studio/bomb":
            return {"errors": [{"source": "app", "message": "boom"}]}
        return None

    scripted = Scripted([*CONTROLS, node("studio/bomb", "button")], react=bomb)
    with pytest.raises(Bug) as caught:
        run_state_machine_as_test(machine(scripted, Profile()), settings=ci_settings(100, 20))
    assert caught.value.kind == "exception"
    assert caught.value.steps[-1] == {"method": "click", "params": {"target": "studio/bomb"}}
    assert len(caught.value.steps) <= 4  # shrunk from up to 20
