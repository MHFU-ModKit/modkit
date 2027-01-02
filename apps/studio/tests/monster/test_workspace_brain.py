# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The workspace over a brain file: opening, builds and the debounce, gestures, findings, Send,
Follow and Count. Offscreen, with fakes for the game; the em75 tests need MHFU_DATA."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses, files, inject
from mhfu.em.intel import SpeciesIntel
from mhfu.files import Extracted
from mhfu.findings import worst
from mhfu.testing import write_game
from mhfu.writes import Plan, Pushed
from mhfu_ai_script import brainfile, build, container, ir
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.testing import first_enter
from mhfu_live.script import Step, Trace
from mhfu_port.data import Data
from mhfu_studio.monster import brain as brain_module
from mhfu_studio.monster import brain_edit, brain_game, brain_graph, errands, hunt
from mhfu_studio.monster import workspace as monster_workspace
from mhfu_studio.monster.brain import BrainView
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.sends import SEND_BRAIN, SEND_HITBOXES
from mhfu_studio.monster.workspace import READS, MonsterWorkspace
from mhfu_studio.shell import places
from mhfu_studio.shell.document import Document
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.testing import Clock, Inline
from mhfu_studio.shell.workers import Task

from .conftest import await_errand, end, enter, header, routine, warm_up
from .test_brain_game import STAGE, Attached, Space, monster, with_block, world

PAC = f"file_{files.monster_pac(75):05d}.bin"


BASE = addresses.USER_RAM + 0x200000
HEADER = BASE + 0x1000


def lift(row: int = 75) -> ir.Program:
    """One routine, `enter 3 0`, as a game's row; its nodes lie inside the program's region."""
    items: list[ir.Item] = [
        routine("r_a", enter(3, 0), end(), address=BASE),
        ir.Table("base_l", ["r_a"], BASE + 0x100),
        replace(header("h0", tuple(range(17)), base="base_l"), address=HEADER),
    ]
    program = ir.Program(row, BASE, items, BASE + 0x100)
    program.sha1 = "ab" * 20
    for index, node in enumerate(program.nodes()):
        node.id, node.pc = f"{row}:{BASE + 4 * index:08X}", BASE + 4 * index
    return program


HUB = f"75:{BASE:08X}"


@pytest.fixture
def game(tmp_path: Path, synthetic_pac: bytes) -> Extracted:
    """An extraction with Tigrex's, its sibling 76's and a small monster's model PAC."""
    write_game(
        tmp_path, {files.monster_pac(species_id): synthetic_pac for species_id in (75, 76, 5)}
    )
    return Extracted(tmp_path)


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test finds the owner's memory stick (`stick` makes one) or writes their cache."""
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "no-stick"),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


@pytest.fixture
def brain_workspace(
    game: Extracted, intel75: SpeciesIntel, clock: Clock, synthetic_pac: bytes
) -> Iterator[MonsterWorkspace]:
    """The Tigrex PAC open on an empty brain file, over a fake decode of rows 75 and 76."""
    workspace = MonsterWorkspace(Data(game, game))
    workspace.intel_cache[75] = intel75
    workspace.decode_brain = lambda game, row: lift(row)
    workspace.scan_brain = lambda game: {75: 75, 76: 75}
    workspace.clock = clock
    workspace.open(game.path(files.monster_pac(75)))
    yield workspace
    workspace.close()


def settle(workspace: MonsterWorkspace, clock: Clock, row: int = 75) -> Any:
    """What `brain_built` gives once nothing is pending: the panel's timer, until the worker is
    done; the clock runs past the debounce each turn."""
    stop = time.monotonic() + 20
    while True:
        built = workspace.brain_built(row)
        if built is not None and not workspace.brain_pending(row):
            return built
        assert time.monotonic() < stop, "the worker did not finish"
        clock.time += monster_workspace.DEBOUNCE
        time.sleep(0.002)


def pair(workspace: MonsterWorkspace, main: int, sub: int) -> bool:
    return workspace.edit_brain(brain_edit.set_pair(HUB, main, sub))


# ---- opening


def test_a_monster_pac_takes_its_overlays_file(
    brain_workspace: MonsterWorkspace, game: Extracted
) -> None:
    species_doc = brain_workspace.species_doc
    assert (
        species_doc is not None
        and species_doc.overlay == 75
        and species_doc.path == places.brain_file(75)
    )
    assert (
        not species_doc.dirty and species_doc.brainfile.rows == {} and not species_doc.path.exists()
    )  # empty, in memory
    assert (
        brain_workspace.document is species_doc
        and brain_workspace.doc is None
        and brain_workspace.manifest is None
    )
    assert (
        isinstance(brain_workspace.document, monster_workspace.SpeciesDocument)
        and brain_workspace.brain_species == 75
    )
    doc: Document = brain_workspace.document  # the shell's protocol: undo, save, dirty
    assert doc.findings() == []
    assert brain_workspace.send_label == SEND_BRAIN and brain_workspace.take_focus() == "Brain"
    assert brain_workspace.shown() == (
        species_doc.path,
        brain_workspace.scene.name if brain_workspace.scene else "",
    ) and brain_workspace.status().endswith("brain")


def test_the_overlays_file_is_read_when_there_is_one(
    game: Extracted, tmp_path: Path, intel75: SpeciesIntel
) -> None:
    brain_file = brainfile.new(75, "Tigrex")
    brain_file.pairs[3, 0] = "roar"
    brainfile.save(brain_file, places.brain_file(75))
    workspace = MonsterWorkspace(Data(game, game))
    workspace.scan_brain = lambda game: {75: 75, 76: 75}
    try:
        workspace.open(game.path(files.monster_pac(76)))  # a sibling row is served by em75
        assert workspace.species_doc is not None and workspace.species_doc.brainfile.pairs == {
            (3, 0): "roar"
        }
        assert (
            workspace.brain_species == 76
            and workspace.brain_editable(76)
            and workspace.brain_editable(75)
        )
        assert not workspace.brain_editable(1)
    finally:
        workspace.close()


def test_a_monster_nothing_serves_has_no_file(game: Extracted) -> None:
    workspace = MonsterWorkspace(Data(game, game))
    workspace.scan_brain = lambda game: {75: 75}
    try:
        workspace.open(game.path(files.monster_pac(5)))
        assert (
            workspace.species_doc is None
            and workspace.document is None
            and workspace.send_label == SEND_HITBOXES
        )
        assert not workspace.brain_editable(5) and workspace.brain_built(5) is None
    finally:
        workspace.close()


def test_a_file_that_does_not_read_leaves_the_monster(game: Extracted) -> None:
    path = places.brain_file(75)
    path.parent.mkdir(parents=True)
    path.write_text('schema = 1\noverlay = "x"\n')
    workspace = MonsterWorkspace(Data(game, game))
    workspace.scan_brain = lambda game: {75: 75}
    try:
        workspace.open(game.path(files.monster_pac(75)))
        assert workspace.species_doc is None and workspace.scene is not None
        assert "its brain file was not read" in workspace.message and "overlay" in workspace.message
    finally:
        workspace.close()


def test_a_species_file_opens_on_its_monster(game: Extracted, intel75: SpeciesIntel) -> None:
    path = places.brain_file(75)
    brainfile.save(brainfile.new(75), path)
    workspace = MonsterWorkspace(Data(game, game))
    try:
        assert workspace.can_open(path)
        workspace.open(path)
        assert (
            workspace.species_doc is not None
            and workspace.species_doc.path == path
            and workspace.doc is None
        )
        assert workspace.scene is not None and workspace.scene.path == game.path(
            files.monster_pac(75)
        )
        assert workspace.brain_species == 75 and workspace.take_focus() == "Brain"
    finally:
        workspace.close()


def test_what_a_brain_file_is(tmp_path: Path, ports: Path) -> None:
    workspace = MonsterWorkspace()
    odd = tmp_path / "map.toml"
    odd.write_text("[stage]\nn = 1\n")
    broken = tmp_path / "em75.toml"
    broken.write_text("schema = 1\noverlay = 75\n[row\n")
    assert not workspace.can_open(odd) and not workspace.can_open(broken)
    bad = tmp_path / "em01.toml"
    bad.write_text('schema = 1\noverlay = "one"\n')
    assert workspace.can_open(bad) and workspace.can_open(ports / "zinogre.toml")
    assert (
        monster_workspace.toml_kind(bad) == "brain"
        and monster_workspace.toml_kind(ports / "zinogre.toml") == "port"
    )


def test_the_warmup_reads_the_file_off_the_gui_thread(
    game: Extracted, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = MonsterWorkspace(Data(game, game))
    scans: list[threading.Thread] = []

    def scan(game_files: Extracted) -> dict[int, int]:
        scans.append(threading.current_thread())
        return {75: 75}

    workspace.scan_brain = scan
    pac = game.path(files.monster_pac(75))
    try:
        warm_up(workspace, pac)
        monkeypatch.setattr(Scene, "from_path", None)  # open reads nothing more
        monkeypatch.setattr(workspace, "scan_brain", None)
        workspace.open(pac)
        assert workspace.species_doc is not None and len(scans) == 1
        assert workspace.brain_rows() == {75: 75}  # the scan is kept
        assert workspace.warmup(game.path(files.monster_pac(5)).with_name("x.pac")) is None
    finally:
        workspace.close()


def test_a_port_keeps_its_own_document(
    brain_workspace: MonsterWorkspace, port_doc: Any, synthetic_pac: bytes
) -> None:
    brain_workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    assert (
        brain_workspace.species_doc is None
        and brain_workspace.document is port_doc
        and brain_workspace.send_label == SEND_HITBOXES
    )
    assert not brain_workspace.brain_editable(75) and brain_workspace.brain_built(75) is None
    assert (
        not brain_workspace.edit_brain(brain_edit.set_pair(HUB, 1, 4))
        and "no brain file" in brain_workspace.message
    )


def test_the_monsters_on_the_start_page(game: Extracted, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MHFU_DATA", str(game.root))
    *_, shelf = MonsterWorkspace().start()
    assert shelf.title == "Monsters" and len(shelf.choices) == len(files.EM_SPECIES)
    tigrex = next(choice for choice in shelf.choices if choice.label == "Tigrex")
    assert tigrex.path == game.path(files.monster_pac(75)) and tigrex.detail == "em75"
    assert [choice.label for choice in shelf.choices] == sorted(
        choice.label for choice in shelf.choices
    )
    monkeypatch.delenv("MHFU_DATA")
    *_, empty = MonsterWorkspace().start()
    assert empty.choices == () and "MHFU extraction" in empty.note and empty.needs


# ---- builds


def test_the_first_build_starts_at_once(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    assert brain_workspace.brain_built(75) is None and brain_workspace.brain_pending(
        75
    )  # the decode, on the worker
    built = settle(brain_workspace, clock)
    assert built.ok and built.row == 75 and built.lift is brain_workspace.brain_lift(75)
    assert brain_workspace.brain_built(75) is built and not brain_workspace.brain_pending(75)
    view = brain_workspace.brain_view(75)
    assert isinstance(view, BrainView) and view.header == "h0" and view.edited == frozenset()
    assert (
        brain_workspace.brain_view(75) is view and brain_workspace.brain_view(75, "h9") is view
    )  # one per build
    assert view.labels and brain_workspace.brain_error(75) == ""


def test_a_row_the_file_does_not_edit_shows_the_games(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    assert not brain_workspace.brain_editable(88) and brain_workspace.brain_built(88) is None
    assert brain_workspace.brain_view(88) is None  # the native view: started
    assert (
        brain_workspace.brain_projection(88) is None and brain_workspace.brain_outline(88) is None
    )


def test_a_gesture_builds_once_after_the_debounce(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = settle(brain_workspace, clock)
    runs: list[tuple[Any, Any]] = []
    real = build.compile

    def counting(*args: Any, **kwargs: Any) -> Any:
        runs.append((kwargs["lift"], kwargs["intel"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(build, "compile", counting)
    for sub in (1, 2, 4):  # a change under the debounce is no reason to build
        assert pair(brain_workspace, 1, sub), brain_workspace.message
        clock.time += monster_workspace.DEBOUNCE / 3
        assert brain_workspace.brain_built(75) is first and brain_workspace.brain_pending(75)
    assert runs == []
    clock.time += monster_workspace.DEBOUNCE
    brain_workspace.brain_built(75)  # due: the build is asked
    got = settle(brain_workspace, clock)
    assert got is not first and got.id != first.id
    assert len(runs) == 1  # the same lift and intel objects as the first build's
    assert runs[0][0] is first.lift and runs[0][1] is brain_workspace.intel_cache[75]
    assert brain_workspace.brain_view(75).edited
    assert brain_workspace.brain_projection(75) is brain_workspace.brain_projection(75)


def test_the_latest_build_shows_while_the_next_computes(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = settle(brain_workspace, clock)
    view = brain_workspace.brain_view(75)
    gate, started = threading.Event(), threading.Event()
    real = build.compile

    def slow(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert gate.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(build, "compile", slow)
    assert pair(brain_workspace, 1, 4)
    clock.time += 2 * monster_workspace.DEBOUNCE
    assert brain_workspace.brain_built(75) is first
    assert started.wait(10)
    for _ in range(3):  # computing: the build before stays
        assert (
            brain_workspace.brain_built(75) is first
            and brain_workspace.brain_view(75) is view
            and brain_workspace.brain_pending(75)
        )
    gate.set()
    got = settle(brain_workspace, clock)
    assert got is not first and brain_workspace.brain_view(75) is not view


def test_a_change_of_another_row_or_the_pairs_builds_nothing(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    built = settle(brain_workspace, clock)
    assert brain_workspace.species_doc is not None
    brain_workspace.species_doc.edit(
        lambda brain_file: brain_file.pairs.__setitem__((3, 0), "roar")
    )
    clock.time += 1
    assert brain_workspace.brain_built(75) is built and not brain_workspace.brain_pending(75)
    assert (
        brain_workspace.brain_pairs()[3, 0] == "roar"
        and brain_workspace.brain_pairs()[1, 4] == "anim 1"
    )
    proj = brain_workspace.brain_projection(75)
    assert proj is not None and proj.words == brain_workspace.brain_words(75)
    assert proj.words.pairs == brain_workspace.brain_pairs()


def test_names_rename_without_a_build(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    built = settle(brain_workspace, clock)
    assert brain_workspace.edit_brain(brain_edit.name_var(4, "in_hunt_area"), 75)
    assert brain_workspace.edit_brain(brain_edit.name_range(cat.BEYOND, "out of reach"), 75)
    clock.time += 1
    assert brain_workspace.brain_built(75) is built and not brain_workspace.brain_pending(75)
    words = brain_workspace.brain_words(75)
    assert (words.vars, words.ranges) == ({4: "in_hunt_area"}, {cat.BEYOND: "out of reach"})
    proj = brain_workspace.brain_projection(75)
    assert proj is not None and proj.words == words
    assert (
        not brain_workspace.edit_brain(brain_edit.name_var(10, "x"), 75)
        and "vars: 10" in brain_workspace.message
    )
    assert (
        not brain_workspace.edit_brain(brain_edit.name_var(4, "x" * 41), 75)
        and "one line" in brain_workspace.message
    )


def test_an_undone_edit_is_the_build_before(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    first = settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    second = settle(brain_workspace, clock)
    assert second is not first and second.id != first.id
    assert brain_workspace.species_doc is not None
    brain_workspace.species_doc.undo()
    brain_workspace.refresh()
    assert brain_workspace.brain_pending(75)
    assert (
        settle(brain_workspace, clock).id == first.id
    )  # the empty edit set builds the game's bytes


def test_a_failed_build_says_why_and_is_not_retried(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = settle(brain_workspace, clock)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("the intel is another species'")

    monkeypatch.setattr(build, "compile", broken)
    assert pair(brain_workspace, 1, 4)
    settle_end = time.monotonic() + 10
    while brain_workspace.brain_pending(75):
        clock.time += 1
        brain_workspace.brain_built(75)
        assert time.monotonic() < settle_end
        time.sleep(0.002)
    assert brain_workspace.brain_built(75) is first
    assert (
        "building the script failed (the intel is another species')"
        in brain_workspace.brain_error(75)
    )
    assert [finding.code for finding in brain_workspace.document.findings()] == ["BUILD"]


def test_the_budget_is_worked_out_when_asked(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    def budget() -> str:
        stop = time.monotonic() + 10
        while (ready_budget := brain_workspace.brain_budget(75)) is None:
            assert time.monotonic() < stop
            time.sleep(0.002)
        return brain_module.budget_text(ready_budget)

    built = settle(brain_workspace, clock)
    assert built.runs is None  # nothing edited, nothing computed yet
    assert brain_workspace.brain_budget(75) is None  # asked: on the worker
    assert budget().endswith(" of 999") and built.runs is not None  # the worker made it
    assert pair(brain_workspace, 1, 4)
    settle(brain_workspace, clock)
    assert budget().endswith(" of 999") and brain_workspace.brain_budget(88) is None


# ---- gestures


def test_a_gesture_is_one_undo_step(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    doc = brain_workspace.species_doc
    assert doc is not None and not doc.can_undo()
    assert (
        pair(brain_workspace, 1, 4)
        and brain_workspace.message == brain_edit.set_pair(HUB, 1, 4).label
        and doc.dirty
    )
    edits = doc.brainfile.edits(75)
    assert edits is not None and edits.nodes[HUB].args == {"main": 1, "sub": 4}
    assert doc.can_undo() and not doc.can_redo()
    doc.undo()
    assert doc.brainfile.edits(75) is None and not doc.dirty and doc.can_redo()
    doc.redo()
    edits = doc.brainfile.edits(75)
    assert edits is not None and edits.nodes[HUB].args == {"main": 1, "sub": 4}
    doc.undo()
    assert not doc.can_undo()  # exactly one step


def test_a_refused_gesture_commits_nothing(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    doc = brain_workspace.species_doc
    assert doc is not None
    before = brainfile.dumps(doc.brainfile)
    version = doc.version
    assert not brain_workspace.edit_brain(brain_edit.delete("75:DEADBEEF"))
    assert "no node 75:DEADBEEF" in brain_workspace.message and brain_workspace.message.startswith(
        "Delete"
    )
    with pytest.raises(EditError):
        brain_edit.delete("75:DEADBEEF").edit(doc.brainfile.copy(), 75, lift())
    assert brainfile.dumps(doc.brainfile) == before
    assert not doc.dirty and not doc.can_undo() and doc.version == version


def test_a_gesture_that_changes_nothing_commits_nothing(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    doc = brain_workspace.species_doc
    assert doc is not None
    assert not pair(brain_workspace, 3, 0)  # the game's own pair
    assert brain_workspace.message == f"{brain_edit.set_pair(HUB, 3, 0).label}: nothing changes"
    assert not doc.dirty and not doc.can_undo() and doc.brainfile.edits(75) is None
    assert pair(brain_workspace, 1, 4) and not pair(brain_workspace, 1, 4)
    doc.undo()
    assert not doc.can_undo() and not doc.dirty


def test_a_gesture_over_new_code_waits_for_the_view(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    assert brain_workspace.edit_brain(
        brain_edit.insert_entry(brain_edit.Place.after(HUB), brain_edit.PALETTE["Moves"][0])
    )
    assert brain_workspace.brain_pending(75)
    doc = brain_workspace.species_doc
    assert doc is not None
    version = doc.version
    assert not pair(
        brain_workspace, 1, 4
    )  # the view lags and the file has new code: the ids may move
    assert "still building" in brain_workspace.message and doc.version == version
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    assert (
        not brain_workspace.edit_brain(brain_edit.delete(HUB), row=1)
        and "no brain file" in brain_workspace.message
    )


def test_names_come_from_the_file_not_the_build(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    assert brain_workspace.edit_brain(brain_edit.rename_routine("r_a", "Opening"))
    assert brain_workspace.edit_brain(brain_edit.set_note(HUB, "a roar"))
    assert brain_workspace.brain_names(75) == {"r_a": "Opening"} and brain_workspace.brain_notes(
        75
    ) == {HUB: "a roar"}
    outline = brain_workspace.brain_outline(75)  # still the build before: the names are the file's
    assert outline is not None and outline.rows("r_a")[0].label == "Opening"
    plan = brain_workspace.brain_plan(75, "r_a")
    assert plan is not None and plan.crumbs[0].label == "Opening (r_a)"
    assert (
        brain_workspace.brain_plan(75, "nope") is None
        and brain_workspace.brain_plan(75, "r_a", "nope") is None
    )
    graph = brain_workspace.brain_routine_graph(75, "r_a")
    assert graph is not None and brain_workspace.brain_routine_graph(75, "nope") is None


def test_the_bar_of_a_node(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    bar = brain_workspace.brain_bar(75, HUB)
    assert bar is not None and {control.name for control in bar.controls} >= {"main", "sub"}
    assert any("anim 1" in pair.text for pair in bar.pairs)  # the labels are the intel's
    assert pair(brain_workspace, 1, 4) and brain_workspace.brain_bar(75, "75:NOPE") is None
    assert brain_workspace.brain_lift(75) is not None and brain_workspace.brain_bar(88, HUB) is None


# ---- findings


def test_findings_come_from_the_build_and_reveal_lands_on_the_node(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 7, 7)  # a pair the species' intel has no record of
    settle(brain_workspace, clock)
    found = brain_workspace.document.findings()
    (finding,) = [finding for finding in found if finding.code == "PAIR_UNKNOWN"]
    assert finding.level == "warning" and finding.target == ("node", HUB) and finding.where == "r_a"
    assert finding.fix == monster_workspace.FIXES["PAIR_UNKNOWN"] and "(7, 7)" in finding.message
    assert worst(found) == "warning"
    brain_workspace.reveal(finding.target, finding.focus)
    assert (
        brain_workspace.brain_focus == HUB
        and brain_workspace.brain_routine == "r_a"
        and brain_workspace.brain_header == "h0"
    )
    assert brain_workspace.brain_scope == brain_graph.scope_of(
        brain_workspace.brain_routine_graph(75, "r_a"), HUB
    )
    assert brain_workspace.take_focus() == "Brain" and brain_workspace.brain_focused == 1
    brain_workspace.reveal(("routine", "r_a"))
    assert (
        brain_workspace.brain_focus is None
        and brain_workspace.brain_routine == "r_a"
        and brain_workspace.brain_focused == 2
    )
    brain_workspace.reveal(("node", "u9.9"))  # not in this script: nothing moves
    assert brain_workspace.brain_focused == 2 and "not in this script" in brain_workspace.message
    doc = brain_workspace.species_doc
    assert doc is not None
    doc.undo()
    brain_workspace.refresh()
    settle(brain_workspace, clock)
    assert [finding.code for finding in doc.findings()] == []


def test_findings_read_the_cache_only(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 7, 7)
    settle(brain_workspace, clock)
    monkeypatch.setattr(build, "compile", None)  # a build here would raise
    monkeypatch.setattr(monster_workspace.script_graph.Projection, "overview", None)
    assert [finding.code for finding in brain_workspace.document.findings()] == ["PAIR_UNKNOWN"]


# ---- Send and Push


@pytest.fixture
def stick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "PSP"
    (root / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(root),))
    return root


def test_send_writes_both_files(
    brain_workspace: MonsterWorkspace, clock: Clock, stick: Path
) -> None:
    assert "still building" in (brain_workspace.send_blocker() or "")
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    assert "still building" in (brain_workspace.send_blocker() or "")
    built = settle(brain_workspace, clock)
    assert brain_workspace.send_blocker() is None
    assert not brain_workspace.next_steps()[3].done
    assert brain_workspace.steps_on("Brain") and not brain_workspace.steps_on("Behaviour")
    brain_workspace.send()
    await_errand(brain_workspace)
    box = stick / inject.BRAIN_SUBDIR / inject.brain_filename(75)
    mod = stick / inject.MODS_SUBDIR / inject.brain_module(75)
    assert brain_workspace.message == "On the memory stick: the next quest runs it"
    assert box.read_bytes() == built.container
    assert f"{built.id:08X}" in mod.read_text()
    assert [step.done for step in brain_workspace.next_steps()] == [True, True, False, True]
    assert pair(brain_workspace, 1, 5)
    settle(brain_workspace, clock)
    assert not brain_workspace.next_steps()[3].done  # a later build is not the sent one


def test_nothing_goes_while_the_build_has_errors(
    brain_workspace: MonsterWorkspace, clock: Clock, stick: Path
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 9, 0)  # main past 0..7
    built = settle(brain_workspace, clock)
    assert not built.ok
    why = brain_workspace.send_blocker()
    assert why is not None and why.startswith("the script has errors") and "main 9" in why
    brain_workspace.send()
    assert brain_workspace.message.startswith("not sent: the script has errors")
    assert not (stick / inject.BRAIN_SUBDIR).exists()
    assert [finding.level for finding in brain_workspace.document.findings()][0] == "error"


def test_send_needs_a_stick(
    brain_workspace: MonsterWorkspace, clock: Clock, tmp_path: Path
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    settle(brain_workspace, clock)
    why = brain_workspace.send_blocker()
    assert why is not None and "memory stick" in why
    brain_workspace.send()
    assert brain_workspace.message.startswith("not sent:")


def test_send_reaches_a_hunt_without_a_stick(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    built = settle(brain_workspace, clock)
    answer = hunt.Told(True, "Tigrex runs it now")
    asked: list[Any] = []
    monkeypatch.setattr(hunt, "put", lambda *args: asked.append(args) or answer)
    brain_workspace.game_running = lambda: True
    assert brain_workspace.send_blocker() is None
    brain_workspace.send()
    assert brain_workspace.message.startswith("sending the brain") and not asked[1:]
    await_errand(brain_workspace)
    assert asked == [(brain_workspace.game_session, brain_workspace.push_script, built, "")]
    assert brain_workspace.message.startswith("In the hunt: Tigrex runs it now")
    assert brain_workspace.next_steps()[3].done
    assert pair(brain_workspace, 1, 5)
    settle(brain_workspace, clock)
    answer = hunt.Told(False, "no Tigrex in the running game")
    brain_workspace.send()
    await_errand(brain_workspace)
    assert brain_workspace.message.startswith("send failed: no memory stick")
    assert brain_workspace.message.endswith("no Tigrex in the running game")
    assert not brain_workspace.next_steps()[3].done


def test_send_waits_for_a_count(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    brain_workspace.game_running = lambda: True
    assert brain_workspace.send_blocker() is None
    brain_workspace.count._job = Task(Future())
    assert brain_workspace.send_blocker() == monster_workspace.COUNTING


class Hunt:
    """A game with a Tigrex in it; its push waits for `gate`. What went in, by species number."""

    def __init__(self, workspace: MonsterWorkspace) -> None:
        self.gate, self.inside = threading.Event(), threading.Event()
        self.pushed: list[int] = []
        workspace.game_running = lambda: True
        workspace.game_session = Attached(world(monster(75)))  # type: ignore[assignment]
        workspace.push_script = self

    def __call__(self, session: Any, program: Any, image: Any, *, onto: int) -> Pushed:
        self.inside.set()
        assert self.gate.wait(20)
        self.pushed.append(onto)
        return Pushed(Plan(()), 0.0)


@pytest.fixture
def hunting(brain_workspace: MonsterWorkspace, clock: Clock, stick: Path) -> Iterator[Hunt]:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    settle(brain_workspace, clock)
    game = Hunt(brain_workspace)
    yield game
    game.gate.set()


SENT = "On the memory stick, for every quest from now on; in the hunt Tigrex runs it now"


def test_the_stick_goes_before_the_hunt(
    brain_workspace: MonsterWorkspace, hunting: Hunt, stick: Path
) -> None:
    brain_workspace.send()
    assert hunting.inside.wait(20)
    built = brain_workspace.brain_built(75)
    box = stick / inject.BRAIN_SUBDIR / inject.brain_filename(75)
    assert built is not None and box.read_bytes() == built.container and hunting.pushed == []
    hunting.gate.set()
    await_errand(brain_workspace)
    assert brain_workspace.message == SENT and hunting.pushed == [75]


def test_a_stick_that_refuses_keeps_it_from_the_hunt(
    brain_workspace: MonsterWorkspace, hunting: Hunt, stick: Path
) -> None:
    (stick / inject.MODS_SUBDIR / f"{inject.brain_module(75)}.tmp").mkdir()
    brain_workspace.send()
    await_errand(brain_workspace)
    assert brain_workspace.message.startswith("send failed: ")
    assert not any((stick / inject.BRAIN_SUBDIR).iterdir()) and not hunting.inside.is_set()


def test_what_is_on_its_way_out_is_not_taken_back(
    brain_workspace: MonsterWorkspace, hunting: Hunt, tmp_path: Path, synthetic_pac: bytes
) -> None:
    brain_workspace.send()
    assert hunting.inside.wait(20)
    other = tmp_path / "other.pac"
    other.write_bytes(synthetic_pac)
    brain_workspace.open(other)
    assert brain_workspace.message == "opened other.pac; still sending the brain"
    hunting.gate.set()
    await_errand(brain_workspace)
    assert brain_workspace.message == SENT and hunting.pushed == [75]


def test_a_game_started_meanwhile_gets_it(brain_workspace: MonsterWorkspace, hunting: Hunt) -> None:
    hunting.gate.set()
    running = [False]
    brain_workspace.game_running = lambda: running[0]
    first = threading.Event()
    brain_workspace.workers.submit(errands.POOL, "a splice", first.wait)
    brain_workspace.send()
    running[0] = True
    first.set()
    await_errand(brain_workspace)
    assert brain_workspace.message == SENT


def test_a_count_waits_for_a_send(brain_workspace: MonsterWorkspace, hunting: Hunt) -> None:
    brain_workspace.follow.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    brain_workspace.send()
    assert not brain_workspace.count_brain()
    assert brain_workspace.message == "not counted: busy: sending the brain"
    hunting.gate.set()
    await_errand(brain_workspace)
    assert brain_workspace.count_brain()


# ---- Follow and Count


def staged(built: build.Built) -> bytes:
    """`built` as the stick's container, which the framework put at STAGE."""
    assert built.image is not None
    load = STAGE + container.HEAD
    return container.container(built.program, built.image, load, origin=False)


def runs(built: build.Built | None, port: str = "") -> Space:
    """A game whose Tigrex runs `built`, None for the game's own script; `port` stands in for
    it."""
    if built is None:
        mem = world(monster(75, SCRIPT_HEADER=HEADER))
    else:
        raw = staged(built)
        head = next(iter(container.Container.read(raw).headers.values()))
        at = STAGE + container.HEAD
        mem = world(monster(75, SCRIPT_HEADER=head, SCRIPT_PCS=(at,) * 4), staged=(STAGE, raw))
    return with_block(mem, port, 75) if port else mem


def hunt_line(workspace: MonsterWorkspace, clock: Clock, mem: Space) -> str:
    """What the table's page says once Follow has read that game."""
    workspace.workers.pools[READS] = Inline()
    workspace.game_running = lambda: True
    workspace.game_session = Attached(mem)  # type: ignore[assignment]
    workspace.follow.clock = clock
    workspace.follow.set(False)
    workspace.follow.set(True)
    view = workspace.brain_view(75)
    for _ in range(2):
        clock.time += 20
        workspace.poll_follow(view)
    return workspace.hunt_line(75)


TABLES = "The Tigrex in the hunt runs these tables"
YET = "The Tigrex in the hunt does not run these tables yet: Send puts them in"


def test_the_hunt_line_is_of_what_the_monster_runs(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def line(mem: Space) -> str:
        return hunt_line(brain_workspace, clock, mem)

    unedited = settle(brain_workspace, clock)
    native = runs(None)
    assert line(native) == line(runs(unedited)) == TABLES, "a sent file without edits too"
    assert brain_game.PUSHED not in brain_workspace.follow.status, "followed by its own build"
    job: Future[Trace] = Future()
    brain_workspace._run_trace = lambda *_: Task(job)
    assert brain_workspace.count_brain(), brain_workspace.message
    job.set_result(Trace(1, 30.0, (Step(0, STAGE + container.HEAD, 5),), 0))
    assert brain_workspace.poll_count() and brain_workspace.table_counts(75) is not None
    assert line(world(monster(75, SCRIPT_HEADER=HEADER + 0x40))) == YET, "a script nobody knows"
    assert pair(brain_workspace, 1, 4)
    edited = settle(brain_workspace, clock)
    assert line(native) == line(runs(unedited)) == YET and line(runs(edited)) == TABLES
    monkeypatch.setattr(addresses, "OWN_SPECIES_FAMILY", 5)  # as for a port on another base
    other = "The espinas in the hunt runs a script of its own, not these tables"
    assert line(runs(unedited, "espinas")) == line(runs(None, "espinas")) == other


def test_a_build_with_errors_is_nobody_s(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    got = brain_game.Counted(1, 1.0, None, 0, 0, 0, {}, {}, {}, frozenset())
    brain_workspace.count.result = got
    assert brain_workspace.table_counts(75) is got
    assert pair(brain_workspace, 9, 0)  # main past 0..7
    assert settle(brain_workspace, clock).id is None
    assert brain_workspace.table_counts(75) is None
    why = "The Tigrex in the hunt does not run these tables: your edits do not build yet"
    assert hunt_line(brain_workspace, clock, runs(None)) == why


def test_follow_reads_through_seen_and_marks_the_edited_build(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    settle(brain_workspace, clock)
    asked: list[Any] = []

    def read(attach: Any, row: int, known: Any, seen: Any, port: bool) -> brain_game.Read:
        asked.append((row, known, seen, port))
        return brain_game.Read(row, {}, None)

    brain_workspace.workers.pools[READS] = Inline()
    brain_workspace.read_follow = read
    brain_workspace.game_running = lambda: True
    brain_workspace.follow.clock = clock
    brain_workspace.follow.set(True)
    seen_by: list[Any] = []
    real_poll, real_place = brain_workspace.follow.poll, brain_workspace.follow.place
    monkeypatch.setattr(
        brain_workspace.follow,
        "poll",
        lambda *args, **kwargs: seen_by.append(("poll", args[-1])) or real_poll(*args, **kwargs),
    )
    monkeypatch.setattr(
        brain_workspace.follow,
        "place",
        lambda *args, **kwargs: seen_by.append(("place", args[-1])) or real_place(*args, **kwargs),
    )
    view = brain_workspace.brain_view(75)
    brain_workspace.poll_follow(view)
    assert (
        asked == [(75, None, brain_workspace.follow.seen, False)]  # no port is open
        and asked[0][2] is brain_workspace.follow.seen
    )
    unedited = brain_workspace.brain_built(75)
    assert unedited is not None and seen_by[-1] == ("poll", unedited)
    brain_workspace.place_follow(view)
    assert seen_by[-1] == ("place", unedited)
    assert pair(brain_workspace, 1, 4)
    edited = settle(brain_workspace, clock)
    edited_view = brain_workspace.brain_view(75)
    assert edited_view is not view
    clock.time += 5
    brain_workspace.poll_follow(edited_view)
    assert seen_by[-1][0] == "poll" and seen_by[-1][1] is edited
    brain_workspace.place_follow(edited_view)
    assert seen_by[-1][1] is edited
    brain_workspace.place_follow(view)  # the view before marks by its own build
    assert seen_by[-1] == ("place", unedited)
    brain_workspace.place_follow(None)
    assert seen_by[-1] == ("place", None)


def test_follow_asks_for_the_port_on_its_hosts_tab_only(
    brain_workspace: MonsterWorkspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    settle(brain_workspace, clock)
    asked: list[tuple[int, bool]] = []

    def read(attach: Any, row: int, known: Any, seen: Any, port: bool) -> brain_game.Read:
        asked.append((row, port))
        return brain_game.Read(row, {}, None)

    brain_workspace.workers.pools[READS] = Inline()
    brain_workspace.read_follow = read
    brain_workspace.game_running = lambda: True
    brain_workspace.follow.clock = clock
    brain_workspace.follow.set(True)
    views = []
    for row in (75, 76):
        settle(brain_workspace, clock, row)
        views.append(brain_workspace.brain_view(row))
    monkeypatch.setattr(MonsterWorkspace, "host_species", 75)
    monkeypatch.setattr(MonsterWorkspace, "manifest", object())
    for view in views:
        clock.time += 5
        brain_workspace.poll_follow(view)
    assert asked[0] == (75, True)
    assert all(port is (row == 75) for row, port in asked)


def counted(workspace: MonsterWorkspace) -> list[Any]:
    """A trace of the Tigrex' `enter` three times, on the first node's address."""
    program = workspace.brain_lift(75)
    assert program is not None
    hub = next(node for node in program.nodes() if node.id == HUB)
    assert hub.pc is not None
    return [Step(10 * index, hub.pc, 0x30) for index in range(3)]


def test_count_runs_on_the_followers_worker(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    assert (
        isinstance(brain_workspace.count, brain_game.Count)
        and brain_workspace.count.follow is brain_workspace.follow
    )
    assert (
        not brain_workspace.count_brain(5)
        and "follow a running monster first" in brain_workspace.message
    )
    brain_workspace.follow.target = brain_game.Target(0x1234, brain_game.NATIVE, None, None)
    traced: list[Any] = []
    threads: list[threading.Thread] = []
    brain_workspace.game_session = lambda: nullcontext("session")

    def trace(session: Any, entity: int, seconds: float) -> Trace:
        traced.append((session, entity, seconds))
        threads.append(threading.current_thread())
        return Trace(entity, seconds, tuple(counted(brain_workspace)), 0)

    brain_workspace.trace_script = trace
    assert brain_workspace.count_brain(5)
    assert brain_workspace.follow.paused and brain_workspace.count.busy
    stop = time.monotonic() + 10
    while brain_workspace.count.busy and not brain_workspace.poll_count():
        assert time.monotonic() < stop
        time.sleep(0.002)
    assert traced == [("session", 0x1234, 5)] and threading.main_thread() not in threads
    assert not brain_workspace.follow.paused
    got = brain_workspace.count.result
    assert got is not None and got.nodes[HUB] == 3 and got.id is None
    brain_workspace.browse_brain(76)  # going somewhere else drops the count
    assert brain_workspace.count.result is None


def test_a_count_of_an_edited_build_needs_that_build_running(
    brain_workspace: MonsterWorkspace, clock: Clock
) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    built = settle(brain_workspace, clock)
    brain_workspace.follow.target = brain_game.Target(0x1234, brain_game.BUILD, built.id, 0x4000)
    brain_workspace.game_session = lambda: nullcontext("session")
    brain_workspace.trace_script = lambda session, entity, sec: Trace(entity, sec, (), 0)
    assert brain_workspace.count_brain(5)
    stop = time.monotonic() + 10
    while brain_workspace.count.busy and not brain_workspace.poll_count():
        assert time.monotonic() < stop
        time.sleep(0.002)
    assert "no instruction ran" in brain_workspace.count.status
    brain_workspace.follow.target = brain_game.Target(
        0x1234, brain_game.BUILD, (built.id or 0) + 1, 0x4000
    )
    assert not brain_workspace.count_brain(5) and "older build" in brain_workspace.message


def test_a_new_document_forgets_the_count(
    brain_workspace: MonsterWorkspace, game: Extracted
) -> None:
    brain_workspace.count.result = brain_game.Counted(
        1, 1.0, None, 0, 0, 0, {}, {}, {}, frozenset()
    )
    brain_workspace.open(game.path(files.monster_pac(76)))
    assert brain_workspace.count.result is None and brain_workspace.brain_focus is None


# ---- save and revert


def test_save_and_revert(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    assert pair(brain_workspace, 1, 4)
    path = places.brain_file(75)
    assert not path.exists()
    brain_workspace.save()
    assert (
        path.is_file()
        and brain_workspace.message == f"saved {path}"
        and not brain_workspace.document.dirty
    )
    assert pair(brain_workspace, 1, 5)
    brain_workspace.revert()
    assert (
        brain_workspace.message == "back to the file on disk" and not brain_workspace.document.dirty
    )
    edits = brain_workspace.species_doc.brainfile.edits(75)
    assert edits is not None and edits.nodes[HUB].args == {"main": 1, "sub": 4}


def test_the_shell_drives_the_document(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    studio = Studio([brain_workspace])
    settle(brain_workspace, clock)
    studio.act("pair", lambda: pair(brain_workspace, 7, 7))()
    doc = brain_workspace.species_doc
    assert doc is not None and doc.dirty and studio.message == brain_edit.set_pair(HUB, 7, 7).label
    settle(brain_workspace, clock)
    assert [finding.code for finding in studio.findings.get(brain_workspace.document)] == [
        "PAIR_UNKNOWN"
    ]
    studio.undo()
    assert not doc.dirty and studio.message == "undo"
    studio.redo()
    assert doc.dirty and studio.can_revert()
    assert studio.save() and not doc.dirty and doc.path is not None and doc.path.is_file()
    assert not studio.can_revert()
    studio.undo()
    assert doc.dirty and studio.can_revert()
    studio.ask_revert = lambda name: True
    studio.revert()
    assert not doc.dirty and "em75.toml" in studio.message


# ---- the real Tigrex


def real(shipped: Extracted, intel75: SpeciesIntel, clock: Clock) -> MonsterWorkspace:
    workspace = MonsterWorkspace(Data(shipped, shipped))
    workspace.intel_cache[75] = intel75
    workspace.clock = clock
    return workspace


def test_em75_opens_edits_finds_and_sends(
    shipped: Extracted, intel75: SpeciesIntel, clock: Clock, stick: Path
) -> None:
    workspace = real(shipped, intel75, clock)
    try:
        pac = shipped.path(files.monster_pac(75))
        warm_up(workspace, pac)
        workspace.open(pac)
        species_doc = workspace.species_doc
        assert (
            species_doc is not None
            and species_doc.overlay == 75
            and not species_doc.dirty
            and species_doc.path == places.brain_file(75)
        )
        assert workspace.brain_rows() is not None and workspace.brain_editable(76)
        first = settle(workspace, clock)
        view = workspace.brain_view(75)
        assert view is not None and len(view.lines) > 1000 and not view.edited
        program = workspace.brain_lift(75)
        assert program is not None
        hub = first_enter(program)
        assert workspace.edit_brain(brain_edit.set_pair(hub.id, 7, 7))
        assert not workspace.edit_brain(brain_edit.set_pair(hub.id, 7, 7))  # already so
        built = settle(workspace, clock)
        edited = workspace.brain_view(75)
        assert edited is not None and edited is not view and edited.row_of[hub.id] in edited.edited
        (finding,) = [
            finding for finding in species_doc.findings() if finding.code == "PAIR_UNKNOWN"
        ]
        assert finding.target == ("node", hub.id)
        workspace.reveal(finding.target)
        assert workspace.brain_focus == hub.id and workspace.brain_routine == "base_0"
        arm = next(
            x
            for routine_node in program.routines()
            for x in ir.walk(routine_node.body)
            if isinstance(x, ir.Arm)
        )
        bar = workspace.brain_bar(75, arm.id)
        assert (
            bar is not None
            and bar.title.endswith("arm")
            and workspace.brain_bar(75, hub.id) is not None
        )
        outline = workspace.brain_outline(75)
        assert outline is not None and outline.rows("base_0")[0].edited
        proj = workspace.brain_projection(75)
        assert proj is not None and proj is workspace.brain_projection(75)
        assert workspace.send_blocker() is None
        workspace.send()
        await_errand(workspace)
        assert workspace.message == "On the memory stick: the next quest runs it"
        assert (
            stick / inject.BRAIN_SUBDIR / inject.brain_filename(75)
        ).read_bytes() == built.container
        species_doc.undo()
        assert not species_doc.can_undo()  # the second set_pair was no step
        workspace.refresh()
        assert settle(workspace, clock).id == first.id
        stop = time.monotonic() + 30
        while (ready_budget := workspace.brain_budget(75)) is None:
            assert time.monotonic() < stop
            time.sleep(0.01)
        assert (
            brain_module.budget_text(ready_budget).endswith(" of 999")
            and ready_budget.worst is not None
        )
    finally:
        workspace.close()


# a move in miniature


def test_a_move_node_names_its_pair(brain_workspace: MonsterWorkspace, clock: Clock) -> None:
    settle(brain_workspace, clock)
    assert brain_workspace.brain_move(75, HUB) == (3, 0)
    assert brain_workspace.brain_move(75, f"75:{BASE + 4:08X}") is None, "the end"
    assert (
        brain_workspace.brain_move(75, "nowhere") is None
        and brain_workspace.brain_move(5, HUB) is None
    )


def test_a_reel_is_the_actions_anims_on_the_rows_model(
    brain_workspace: MonsterWorkspace, species: Any, make_pair: Any
) -> None:
    brain_workspace.intel_cache[75] = species(
        [make_pair(1, 4, a1=[2, 1, 9]), make_pair(0, 6, a1=[])]
    )
    reel = brain_workspace.move_reel(75, 1, 4)
    assert reel.title.startswith("(1, 4)") and reel.scene is brain_workspace.scene
    assert [clip.slot for clip in reel.clips] == [2, 1] and reel.missing == (9,)
    assert brain_workspace.move_reel(75, 0, 6).why.startswith("Names no anim")
    sibling = brain_workspace.move_reel(76, 1, 4).scene
    assert sibling is not None and sibling is not brain_workspace.scene, "76 plays on its own model"
    assert brain_workspace.move_reel(76, 0, 6).scene is sibling, "read once"
    assert brain_workspace.move_reel(77, 1, 4).why.startswith("No model for")
