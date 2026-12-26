# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Send to game: the map workspace's push job, read back by the push command, no game run."""

import io
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from mhfu.files import Extracted
from mhfu_map_edit import live
from mhfu_map_edit.atlas import Atlas
from mhfu_map_edit.document import MapDocument
from mhfu_map_edit.live import QUEST_CATCH
from mhfu_studio.cli import main, parser
from mhfu_studio.map.stage_commands import read_list
from mhfu_studio.map.workspace import MapWorkspace
from mhfu_studio.shell.studio import Studio
from mhfu_studio.shell.workspace import Job

MOVE = {"op": "move", "sub": 0, "group": 0, "vertices": [0, 1, 2], "by": [0, 40, 0]}
CLIMB = {"op": "collision", "group": None, "chunk": 0, "tri": 0, "flags": {"material": 9}}


def loaded(game: Extracted, atlas: Atlas, stage: int = 139) -> MapWorkspace:
    workspace = MapWorkspace(game, atlas)
    assert workspace.load_stage(stage)
    return workspace


def stdin(monkeypatch: pytest.MonkeyPatch, job: Job) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(job.stdin.decode()))


def test_blockers(game: Extracted, atlas: Atlas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    assert (MapWorkspace().send_blocker() or "").startswith("no game files: ")
    workspace = MapWorkspace(game, atlas)
    assert workspace.send_blocker() == "no area loaded" == workspace.push_blocker(restore=True)
    workspace.load_stage(139)
    assert (
        workspace.send_blocker() == "no edits to Pokke village yet"
        and workspace.push_blocker(restore=True) is None
    )
    assert workspace.session is not None
    workspace.session.ops.append({"op": "bogus"})
    assert (workspace.send_blocker() or "").startswith("Edit 1 has an error: `bogus` is not an op")
    workspace.session.ops[:] = [MOVE]
    assert workspace.send_blocker() is None
    studio = Studio([workspace])
    studio.job = Job("x", ())
    assert studio.send_blocker() == "busy: x"
    with pytest.raises(ValueError, match="no edits"):
        loaded(game, atlas).send()


def climb_sent(game: Extracted, atlas: Atlas, stage: int) -> tuple[MapWorkspace, Job]:
    workspace = loaded(game, atlas, stage)
    assert workspace.session is not None
    workspace.perform("climb", workspace.session.set_climbable, [(0, 1)], True, 10)
    return workspace, workspace.send()


def test_a_climb_needs_the_area_to_load(game: Extracted) -> None:
    """The game reads a climbable wall only as the area loads: written is not yet climbable."""
    workspace, job = climb_sent(game, Atlas(game, [(139,), (98,)]), 98)
    walk = "Walk out of the area and back in"
    assert [step.text for step in workspace.next_steps()][3:] == ["Send to game", walk]
    workspace.heard(job, live.hold_notice(120))
    assert [step.done for step in workspace.next_steps()][3:] == [True, False]
    assert "walk out of the area and back in" in workspace.message
    workspace.ended(job, True)
    assert "no wall is climbable yet" in workspace.message
    assert [step.done for step in workspace.next_steps()][3:] == [True, False]

    job = workspace.send()
    workspace.heard(job, live.hold_notice(120))
    workspace.heard(job, f"collision: {live.REAPPLIED} its new address")
    assert "try the wall" in workspace.message
    assert [step.done for step in workspace.next_steps()][3:] == [True, True]
    workspace.ended(job, True)
    assert workspace.message == "Snowy base camp is in the game: changed 1 wall triangle: climbable"


def test_a_stopped_hold_leaves_the_edit_in(game: Extracted) -> None:
    workspace, job = climb_sent(game, Atlas(game, [(139,), (98,)]), 98)
    workspace.heard(job, live.hold_notice(120))
    said = workspace.message
    workspace.ended(job, False)
    assert workspace.message == said and workspace.next_steps()[3].done


def test_the_village_takes_no_climb(game: Extracted, atlas: Atlas) -> None:
    workspace, job = climb_sent(game, atlas, 139)
    assert len(workspace.next_steps()) == 4
    workspace.ended(job, True)
    assert workspace.message.endswith("the game reads the village only once")


def test_job_round_trips(
    game: Extracted,
    atlas: Atlas,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = loaded(game, atlas)
    assert (
        workspace.session is not None
        and workspace.session.push([MOVE])
        and workspace.doc.directory is None
    )
    job = workspace.send()
    assert job.title == "send Pokke village to the game" and job.argv[:2] == ("map", "push")
    args = parser().parse_args(list(job.argv))
    assert (args.stage, args.catch, args.hold, args.base) == (139, 0.0, 0.0, None)
    assert args.data == game.root and not (args.mesh or args.collision or args.textures)
    stdin(monkeypatch, job)
    assert read_list(args) == (workspace.session.ops, Path("."))
    stdin(monkeypatch, job)
    assert main([*job.argv, "--dry"]) == 0
    assert "sub 0: 1 runs" in capsys.readouterr().out


def test_job_follows_the_section(game: Extracted, doc_dir: Path) -> None:
    workspace = loaded(game, Atlas(game, [(139,), (98,)]), 98)
    assert (
        workspace.catch == QUEST_CATCH
        and not workspace.in_village()
        and workspace.session is not None
    )
    workspace.session.ops += [MOVE, CLIMB]
    argv = workspace.push_job().argv
    assert argv[argv.index("--catch") + 1] == "120" and argv[-2:] == ("--hold", "120")
    workspace.catch = 30
    mesh = workspace.push_job(("mesh",))
    assert mesh.title == "send Snowy base camp's mesh to the game" and "--hold" not in mesh.argv
    assert mesh.argv[mesh.argv.index("--catch") + 1] == "30" and "--mesh" in mesh.argv
    workspace.doc.save(doc_dir)
    argv = workspace.push_job(("collision",)).argv
    assert argv[argv.index("--base") + 1] == str(doc_dir) and argv[-2:] == ("--hold", "30")
    back = workspace.push_job(restore=True)
    assert back.title == "restore Snowy base camp in the game" and back.argv[-1] == "--restore"
    assert back.stdin == b"" and "--ops" not in back.argv
    workspace.load_stage(139)
    assert workspace.catch == 0 and workspace.in_village()


def test_every_route_shares_the_undo(
    game: Extracted, atlas: Atlas, doc_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mhfu import memory
    from ppsspp_debug import Client

    @contextmanager
    def connect(port: int | None = None) -> Iterator[str]:
        yield "client"

    undos: list[bool] = []

    def run(client: str, mem: str, push_plan: live.Push, **kwargs: Any) -> None:
        undos.append(kwargs["keep_undo"])

    monkeypatch.setattr(Client, "connect", staticmethod(connect))
    monkeypatch.setattr(memory, "Live", lambda client: "mem")
    monkeypatch.setattr(live, "pac_address", lambda mem, stage: 0x1000)
    monkeypatch.setattr(live, "run", run)
    workspace = loaded(game, atlas)
    assert workspace.session is not None
    workspace.session.ops.append(MOVE)
    job = workspace.send()
    stdin(monkeypatch, job)
    assert main(list(job.argv)) == 0
    doc = MapDocument("t", 0, doc_dir)
    doc.ensure_stage(139).ops.append(MOVE)
    doc.save()
    data = ["--data", str(game.root), "--catch", "0"]  # no map table to find the village in
    assert main(["map", "inject", str(doc_dir), *data]) == 0
    ops = tmp_path / "elsewhere" / "st139.json"
    ops.parent.mkdir()
    ops.write_text(json.dumps([MOVE]))
    assert main(["map", "push", "--stage", "139", "--ops", str(ops), *data]) == 0
    assert undos == [True] * 3


def test_no_ppsspp_is_a_plain_refusal(
    game: Extracted,
    atlas: Atlas,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ppsspp_debug import Client

    def connect(port: int | None = None) -> None:
        raise ConnectionError("no PPSSPP debugger")

    monkeypatch.setattr(Client, "connect", staticmethod(connect))
    workspace = loaded(game, atlas)
    assert workspace.session is not None
    workspace.session.ops.append(MOVE)
    job = workspace.send()
    stdin(monkeypatch, job)
    assert main(list(job.argv)) == 1
    assert capsys.readouterr().err.strip() == "studio map: no PPSSPP debugger"
    assert main(list(workspace.push_job(restore=True).argv)) == 1
