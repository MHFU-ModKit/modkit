# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ui_driver import report
from ui_driver.protocol import Entry, request
from ui_driver.server import Dispatcher
from ui_driver.tasks import Budget, Success, Task
from ui_driver.transport import Served, Session

OK_EVENTS = {"errors": [], "modal": None, "popup": None, "message": None, "changed": []}


def sent(at: float, ident: int, method: str, **params: Any) -> Entry:
    return Entry(at, request=request(ident, method, params))


def answered(
    at: float, ident: int, result: Any = None, events: Any = None, error: Any = None
) -> Entry:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": ident}
    body.update({"error": error} if error else {"result": result or {}})
    if events is not None:
        body["events"] = events
    return Entry(at, reply=body)


def transcript() -> list[Entry]:
    shown = {**OK_EVENTS, "changed": ["studio/save"]}
    return [
        sent(10.0, 1, "hello"),
        answered(10.1, 1),
        sent(11.0, 2, "tree"),
        answered(11.1, 2),
        sent(12.0, 3, "click", target="studio/save"),
        answered(12.2, 3, events=shown),  # an action that showed a change
        sent(13.0, 4, "click", target="studio/idle"),
        answered(13.1, 4, events=OK_EVENTS),  # silent
        sent(14.0, 5, "key", keys="Ctrl+Z"),
        answered(14.1, 5, events={**OK_EVENTS, "message": "Undone"}),
        sent(15.0, 6, "click", target="studio/menu_edit/undo"),
        answered(15.1, 6, events={**OK_EVENTS, "errors": ["boom", "bang"]}),
        sent(16.0, 7, "click", target="studio/gone"),
        answered(16.1, 7, error={"code": "not_found", "message": "no"}),
        sent(17.0, 8, "click", target="studio/gone"),
        answered(17.1, 8, error={"code": "not_found", "message": "no"}),
        sent(18.0, 9, "click", target="studio/open"),
        answered(18.1, 9, events={**OK_EVENTS, "modal": "Open"}),  # a modal is not silent
        sent(19.0, 10, "shot"),
        answered(19.1, 10, "x.png"),
        sent(20.0, 11, "state"),
        answered(20.1, 11),
        sent(21.0, 12, "wait", **{"for": "idle"}),
        answered(21.1, 12),
        sent(22.0, 13, "click", target="studio/save"),  # the app died: no reply
    ]


def test_metrics_of_a_synthetic_transcript() -> None:
    got = report.metrics(transcript())
    assert got.actions == 8  # clicks 3,4,6,7,8,9,13 and the key
    assert got.lookups == 3  # tree, shot, state
    assert got.errors == {"not_found": 2}
    assert got.app_errors == 3  # two raised, and the click the app died in
    assert got.undos == 2  # Ctrl+Z, and Edit > Undo
    assert got.silent == 2  # requests 4 and 6; a change, a message or a modal is not silent
    assert got.seconds == pytest.approx(12.0)


def test_metrics_of_nothing() -> None:
    assert report.metrics([]) == report.Metrics()


@pytest.mark.parametrize("keys", ["Ctrl+Shift+Z", "Ctrl+Y", "Z"])
def test_other_keys_are_no_undo(keys: str) -> None:
    got = report.metrics([sent(1.0, 1, "key", keys=keys), answered(2.0, 1)])
    assert got.undos == 0


def make_task(*success: Success, actions: int = 5, minutes: int = 1) -> Task:
    return Task("demo", "studio", "goal", Budget(actions, minutes), success, ())


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout whose registry knows a schema that loads any JSON object."""
    (tmp_path / "release-please-config.json").write_text(
        json.dumps(
            {
                "packages": {
                    "p": {
                        "x-modkit": {
                            "schemas": [
                                {"name": "json-object", "load": "ui_driver.report:_document"}
                            ]
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def check(success: Success, session: Path, root: Path, **more: Any) -> report.Check:
    return report.check_success(success, session=session, root=root, **more)


def test_a_schema_check_runs_the_registry_loader(tmp_path: Path, root: Path) -> None:
    (tmp_path / "doc.json").write_text('{"a": 1}', encoding="utf-8")
    good = Success(schema="json-object", file="{session}/doc.json")
    assert check(good, tmp_path, root).ok
    (tmp_path / "doc.json").write_text("{", encoding="utf-8")
    bad = check(good, tmp_path, root)
    assert not bad.ok and "JSONDecodeError" in bad.detail
    assert not check(Success(schema="nothing", file="{session}/doc.json"), tmp_path, root).ok


def test_a_holds_check_evaluates_over_the_document(tmp_path: Path, root: Path) -> None:
    (tmp_path / "ops.json").write_text(
        '[{"op": "collision", "flags": {"material": 9}}, {"op": "mesh"}]', encoding="utf-8"
    )
    (tmp_path / "doc.toml").write_text("[a]\nb = 2\n", encoding="utf-8")
    wanted = "any([o for o in doc if o['op'] == 'collision' and o['flags']['material'] in (9, 10)])"
    assert check(Success(file="{session}/ops.json", holds=wanted), tmp_path, root).ok
    assert check(Success(file="{session}/doc.toml", holds="doc['a']['b'] == 2"), tmp_path, root).ok
    false = check(Success(file="{session}/doc.toml", holds="doc['a']['b'] == 3"), tmp_path, root)
    assert not false.ok and "false" in false.detail
    assert not check(Success(file="{session}/none.json", holds="1"), tmp_path, root).ok
    assert not check(
        Success(file="{session}/doc.toml", holds="__import__('os')"), tmp_path, root
    ).ok


def test_a_command_check_is_its_exit_code(tmp_path: Path, root: Path) -> None:
    assert check(Success(command="true"), tmp_path, root).ok
    failed = check(Success(command="sh -c 'echo no >&2; exit 3'"), tmp_path, root)
    assert not failed.ok and "no" in failed.detail
    assert check(Success(command="test -d {session}"), tmp_path, root).ok
    assert not check(Success(command="no-such-program-here"), tmp_path, root).ok


class Tree:
    """A backend that answers `tree` for one node whose state a test sets."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    def info(self) -> dict[str, Any]:
        return {"app": "tree"}

    def methods(self) -> list[str]:
        return ["hello", "tree"]

    def query(self, method: str, params: Any) -> Any:
        return [{"path": params["root"], "state": self.state, "children": []}]


@pytest.fixture
def serving(short_dir: Path, pump: Any) -> Iterator[tuple[Path, Tree]]:
    backend = Tree({"enabled": True, "visible": True})
    dispatcher = Dispatcher(backend, pump)  # type: ignore[arg-type]
    served = Served(Session(short_dir).create(), dispatcher.handle).start("tree")
    yield short_dir, backend
    served.close()


def test_a_node_check_reads_the_controls_state(
    serving: tuple[Path, Tree], root: Path, tmp_path: Path
) -> None:
    session, backend = serving
    node = Success(node="studio/push", state={"enabled": True})
    client = report._connect(session)
    assert client is not None
    with client:
        assert check(node, session, root, client=client).ok
        backend.state["enabled"] = False
        wrong = check(node, session, root, client=client)
        assert not wrong.ok and "wanted" in wrong.detail
    assert check(node, session, root).detail == "the app is not running"


def test_the_report_writes_the_evidence(tmp_path: Path, root: Path) -> None:
    session = tmp_path / "session"
    (session / "shots").mkdir(parents=True)
    (session / "shots" / "a.png").write_bytes(b"png")
    lines = [entry.line() for entry in transcript()[:-1]]  # answered to the end
    (session / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (session / "ok.json").write_text("{}", encoding="utf-8")
    task = make_task(Success(file="{session}/ok.json", holds="doc == {}"), actions=5)
    out = tmp_path / "out"
    got = report.report(session, task, out, root=root)
    assert got.passed and not got.within_budget  # 7 actions against a budget of 5
    written = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert written["metrics"]["actions"] == 7 and written["passed"] and not written["within_budget"]
    assert (out / "transcript.jsonl").is_file() and (out / "shots" / "a.png").read_bytes() == b"png"


def test_a_report_without_checks_does_not_pass() -> None:
    assert not report.Report("t", report.Metrics(), [], 1, 1).passed


def test_a_slow_run_is_out_of_budget() -> None:
    slow = report.Report("t", report.Metrics(actions=1, seconds=61.0), [], 5, 1)
    assert not slow.within_budget


def test_the_out_dir_guard_refuses_a_work_tree(tmp_path: Path, root: Path) -> None:
    session = tmp_path / "s"
    session.mkdir()
    (session / "transcript.jsonl").write_text("", encoding="utf-8")
    repository = tmp_path / "repo"  # a work tree of its own: the image's mount is none
    repository.mkdir()
    subprocess.run(["git", "init", "-q", str(repository)], check=True)
    with pytest.raises(ValueError, match="git work tree"):
        report.report(session, make_task(Success(command="true")), repository / "out", root=root)
    assert not (repository / "out").exists()


def test_an_app_that_died_fails_the_run(tmp_path: Path, root: Path) -> None:
    """Each `ui-driver call` numbers its request 1, so only the order tells them apart."""
    ended = [
        sent(1.0, 1, "click", target="studio/save"),
        answered(1.1, 1, events=OK_EVENTS),
        sent(2.0, 1, "click", target="studio/send"),
    ]
    assert [request["params"] for request in report.unanswered(ended)] == [
        {"target": "studio/send"}
    ]
    closed = [*ended, answered(2.1, 1, events=OK_EVENTS), sent(3.0, 1, "quit")]
    assert report.unanswered(closed) == []
    for entries, passed in ((ended, False), (closed, True)):
        session = tmp_path / str(passed)
        session.mkdir()
        (session / "transcript.jsonl").write_text(
            "".join(entry.line() + "\n" for entry in entries), encoding="utf-8"
        )
        out = tmp_path / f"out_{passed}"
        got = report.report(session, make_task(Success(command="true")), out, root=root)
        assert got.passed is passed and got.metrics.app_errors == (not passed)


def test_errors_shown_by_a_wait_count_as_app_errors() -> None:
    got = report.metrics(
        [
            sent(1.0, 1, "wait", **{"for": "idle"}),
            answered(
                2.0, 1, result={"idle": {"ok": True}, "events": {**OK_EVENTS, "errors": ["job"]}}
            ),
        ]
    )
    assert got.app_errors == 1 and got.actions == 0 and got.silent == 0
