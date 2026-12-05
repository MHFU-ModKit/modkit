# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mhfu_studio.shell import places
from mhfu_studio.shell.studio import Studio, doc_name
from mhfu_studio.shell.testing import FakeDocument, FakeWorkspace
from mhfu_studio.shell.workspace import Job


@pytest.fixture
def studio() -> Studio:
    return Studio([FakeWorkspace("map", ".toml"), FakeWorkspace("monster", ".pac")])


def dirty(studio: Studio, name: str = "map", path: Path | None = None) -> FakeWorkspace:
    workspace = studio.workspace(name)
    assert isinstance(workspace, FakeWorkspace)
    workspace.doc = FakeDocument(path)
    workspace.doc.edit("x")
    return workspace


def answer(studio: Studio, got: str) -> list[list[str]]:
    asked: list[list[str]] = []
    studio.ask_discard = lambda names: asked.append(names) or got
    return asked


def doc_file(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.write_text("a b")
    return path


def test_open_asks_for_the_target(studio: Studio, tmp_path: Path) -> None:
    dirty(studio, "monster")
    asked = answer(studio, "cancel")
    assert studio.open(doc_file(tmp_path, "a.toml")) and asked == []
    workspace = dirty(studio)
    assert not studio.open(doc_file(tmp_path, "b.toml")) and studio.message == ""
    assert asked == [["untitled map"]] and workspace.doc is not None and workspace.doc.path is None


def test_open_discards(studio: Studio, tmp_path: Path) -> None:
    dirty(studio)
    answer(studio, "discard")
    assert studio.open(doc_file(tmp_path, "a.toml"))
    assert doc_name(studio.active) == "a.toml"


def test_open_saves_first(studio: Studio, tmp_path: Path) -> None:
    workspace = dirty(studio)
    old = workspace.doc
    answer(studio, "save")
    assert not studio.open(doc_file(tmp_path, "a.toml"))  # untitled, and nobody to ask
    assert "not saved" in studio.message and workspace.doc is old
    studio.ask_path = lambda workspace: None
    assert not studio.open(doc_file(tmp_path, "a.toml")) and studio.message == ""
    studio.ask_path = lambda workspace: tmp_path / f"{workspace.name}.toml"
    assert studio.open(doc_file(tmp_path, "a.toml"))
    assert old is not None and old.saved_to == [tmp_path / "map.toml"]


def test_discard_ok_names_every_dirty_one(studio: Studio, tmp_path: Path) -> None:
    assert studio.discard_ok(*studio.workspaces)
    dirty(studio, "map", tmp_path / "m.toml")
    dirty(studio, "monster", tmp_path / "k.pac")
    assert studio.discard_ok(*studio.workspaces)  # no hook: nobody to ask
    asked = answer(studio, "save")
    assert studio.discard_ok(*studio.workspaces)
    assert asked == [["m.toml", "k.pac"]]
    assert not any(
        workspace.document is not None and workspace.document.dirty
        for workspace in studio.workspaces
    )


def test_revert(studio: Studio, tmp_path: Path) -> None:
    workspace = dirty(studio, "map", doc_file(tmp_path, "a.toml"))
    asked: list[str] = []
    studio.ask_revert = lambda name: asked.append(name) or False
    studio.revert()
    assert asked == ["a.toml"] and workspace.doc is not None and workspace.doc.dirty
    assert workspace.doc.saved_to == [] and studio.message == ""
    studio.ask_revert = lambda name: True
    studio.revert()
    assert (
        workspace.doc is not None
        and workspace.doc.history.value == ["a", "b"]
        and not workspace.doc.dirty
    )
    assert studio.message == "back to the saved a.toml" and not studio.can_revert()


def test_revert_unasked(studio: Studio, tmp_path: Path) -> None:
    workspace = dirty(studio, "map", doc_file(tmp_path, "a.toml"))
    discard = answer(studio, "save")
    studio.revert()
    assert workspace.doc is not None and not workspace.doc.dirty and discard == []


def test_revert_needs_edits_and_a_file(studio: Studio) -> None:
    dirty(studio)
    asked: list[str] = []
    studio.ask_revert = lambda name: asked.append(name) or True
    studio.revert()
    assert not studio.can_revert() and studio.message == "nothing to revert" and asked == []


def test_save_asks_for_a_path(studio: Studio, tmp_path: Path) -> None:
    workspace = dirty(studio)
    studio.ask_path = lambda workspace: tmp_path / "x.toml"
    assert studio.save() and workspace.doc is not None and workspace.doc.path == tmp_path / "x.toml"


def test_workspace_message(studio: Studio) -> None:
    workspace = studio.active
    studio.act("edit", lambda: setattr(workspace, "message", "move refused: too far"))()
    assert studio.message == "move refused: too far"
    studio.message = "saved"
    studio.changed()
    assert studio.message == "saved"
    studio.act("clear", lambda: setattr(workspace, "message", ""))()
    assert studio.message == "saved"
    other = studio.workspace("monster")
    other.message = "elsewhere"
    studio.changed()
    assert studio.message == "saved"
    studio.switch("monster")
    assert studio.message == "elsewhere"
    studio.switch("map")
    assert studio.message == "saved"


class Noisy(FakeWorkspace):
    def open(self, path: Path) -> None:
        super().open(path)
        self.message = "no intel for em75"


def test_open_message(tmp_path: Path) -> None:
    studio = Studio([FakeWorkspace("map", ".toml"), Noisy("monster", ".pac")])
    studio.open(doc_file(tmp_path, "a.toml"))
    assert studio.message == f"opened {tmp_path / 'a.toml'}"
    studio.workspace("monster").message = "stale"
    studio.open(doc_file(tmp_path, "b.pac"))
    assert studio.message == "no intel for em75"
    studio.switch("map")
    assert studio.message.startswith("opened")


def test_repeated_refusal_shows(studio: Studio) -> None:
    workspace = studio.active
    refuse = studio.act("move", lambda: setattr(workspace, "message", "move refused: too far"))
    refuse()
    studio.save()
    assert studio.message == "nothing to save"
    refuse()
    assert studio.message == "move refused: too far" and workspace.said == 2


class Sender(FakeWorkspace):
    def __init__(self, job: Job | None, why: str | None = None) -> None:
        super().__init__("map")
        self.job, self.why = job, why

    def send_blocker(self) -> str | None:
        return self.why

    def send(self) -> Job | None:
        if self.job is None:
            self.message = "sent"
        return self.job


class Runner:
    def __init__(self) -> None:
        self.started: list[tuple[list[str], bytes]] = []

    def start(self, argv: list[str], stdin: bytes) -> None:
        self.started.append((argv, stdin))

    def stop(self) -> None:
        pass


def test_send_blocked() -> None:
    studio = Studio([Sender(None, why="no section")])
    studio.send()
    assert studio.message == "no section"


def test_send_in_process() -> None:
    studio = Studio([Sender(None)])
    studio.send()
    assert studio.message == "sent"


def test_send_job_runs_through_the_runner() -> None:
    studio = Studio([Sender(Job("push st139", ("map", "push"), b"[]"))])
    studio.runner = runner = Runner()
    studio.send()
    assert runner.started[0][0][-2:] == ["map", "push"] and runner.started[0][1] == b"[]"
    assert studio.send_blocker() == "busy: push st139"
    studio.heard("ok")
    studio.ended(0)
    assert studio.job is None and studio.message == "push st139: done" and "ok" in studio.log


def test_a_failed_job_counts_as_a_failure_and_a_stopped_or_good_one_does_not() -> None:
    studio = Studio([Sender(Job("push st139", ("map", "push")))])
    studio.runner = Runner()
    studio.send()
    studio.ended(1)
    assert studio.failures == 1 and studio.message == "push st139: failed (1), see the log"
    studio.send()
    studio.ended(0)
    studio.send()
    studio.stop()
    studio.ended(-15)
    assert studio.failures == 1


def test_busy_while_a_job_runs() -> None:
    studio = Studio([Sender(Job("push st139", ("map", "push")))])
    studio.runner = Runner()
    assert studio.busy() == []
    studio.send()
    assert studio.busy() == ["job push st139"]
    studio.ended(0)
    assert studio.busy() == []


def test_guard_counts_every_failure(studio: Studio) -> None:
    def fail() -> None:
        raise ValueError("bad")

    studio.guard("load", fail)()
    studio.guard("load", fail)()
    assert studio.failures == 2 and [label for label, _ in studio.errors] == ["load"]


def test_send_job_inline() -> None:
    studio = Studio([Sender(Job("help", ("--help",)))])
    studio.send()
    assert studio.job is None and studio.message == "help: done" and studio.log[-1] == "[exit 0]"


def test_job_outcome_goes_to_its_workspace() -> None:
    studio = Studio([Sender(Job("push st139", ("map", "push"))), FakeWorkspace("monster")])
    studio.runner = Runner()
    studio.send()
    studio.switch("monster")
    studio.stop()
    studio.ended(-1)
    assert studio.message == ""
    studio.switch("map")
    assert studio.message == "push st139: stopped"


def test_remember_looks_again(
    studio: Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    looked: list[str] = []
    for workspace in studio.workspaces:
        monkeypatch.setattr(
            workspace, "locate", lambda target=workspace: looked.append(target.name)
        )
    (tmp_path / "g" / "data_files").mkdir(parents=True)
    assert studio.remember(places.MHFU, tmp_path / "g") and looked == ["map", "monster"]
    assert studio.message.startswith("MHFU extraction:") and "(chosen)" in studio.message
    assert not studio.remember(places.MHFU, tmp_path / "nope")
    assert studio.message.startswith("not used:") and looked == ["map", "monster"]


def test_jobs_get_the_places(
    studio: Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    got: dict[str, str] = {}

    def run(argv: list[str], **kwargs: Any) -> Any:
        got.update(kwargs["env"])
        return SimpleNamespace(stdout=b"", stderr=b"", returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.delenv("MHFU_DATA", raising=False)
    (tmp_path / "g" / "data_files").mkdir(parents=True)
    places.remember(places.MHFU, tmp_path / "g")
    studio.start(Job("x", ("map", "x")))
    assert got["MHFU_DATA"] == str(tmp_path / "g")


def test_undo_and_revert_run_in_the_view_context(studio: Studio, tmp_path: Path) -> None:
    """A refresh after undo, redo or revert may rebuild GL objects: it runs in `gl_current`."""
    from contextlib import contextmanager

    inside: list[bool] = []
    current = [False]

    @contextmanager
    def gl_scope() -> Any:
        current[0] = True
        try:
            yield
        finally:
            current[0] = False

    studio.gl_current = gl_scope
    workspace = dirty(studio, "map", doc_file(tmp_path, "a.toml"))
    workspace.refresh = lambda: inside.append(current[0])  # type: ignore[method-assign]
    workspace.revert = lambda: inside.append(current[0])  # type: ignore[method-assign]
    studio.undo()
    studio.redo()
    studio.ask_revert = lambda name: True
    studio.revert()
    assert inside == [True, True, True]
