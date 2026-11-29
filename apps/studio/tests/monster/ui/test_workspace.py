# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell.input import Key, Mod, Pointer
from mhfu_studio.shell.overlay import Recorder
from mhfu_studio.shell.workspace import Gesture, discover
from mhfu_studio.ui import kit
from mhfu_studio.ui.testing import elsewhere, gl_or_skip
from PySide6.QtWidgets import QDockWidget

DOCKS = (
    "Actions",
    "Clips",
    "Moves",
    "Scene",
    "View",
    "Joints",
    "Hitboxes",
    "Parts",
    "Behaviour",
    "Brain",
    "Timeline",
)


def test_registers_its_docks() -> None:
    assert "monster" in discover(["monster"])
    workspace = MonsterWorkspace()
    assert [dock.label for dock in workspace.docks()] == list(DOCKS)
    shown = ["Actions", "Clips", "Hitboxes", "Timeline"]
    assert [dock.label for dock in workspace.docks() if dock.shown] == shown
    assert workspace.tool_groups() == ()


def test_nothing_open() -> None:
    workspace = MonsterWorkspace()
    recorder = Recorder()
    workspace.paint(recorder)
    assert recorder.calls == [] and not workspace.key(Key("Space")) and not workspace.animating()
    assert workspace.pointer(Pointer("press", 1, 1, (8, 8))) == Gesture.NONE
    assert (
        workspace.document is None
        and workspace.status() == ""
        and "File > Open" in workspace.hint()
    )


def test_status_names_the_scene(workspace: MonsterWorkspace) -> None:
    assert workspace.status() == "t on Tigrex (em75)"


def test_keys_drive_the_transport(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.play_slot(1)
    playback = monster_workspace.viewport.playback
    assert playback.playing and playback.phase == 0.0, "a picked clip plays from its first frame"
    assert (
        "clip 1 walk \u00b7 Space pause \u00b7 \u2190 / \u2192 step a frame"
        in monster_workspace.hint()
    )
    assert monster_workspace.key(Key("Space")) and not playback.playing
    assert (
        monster_workspace.key(Key("Right"))
        and playback.phase == playback.speed
        and monster_workspace.viewport.frame == playback.phase
    )
    assert monster_workspace.key(Key("Left")) and playback.phase == 0.0
    monster_workspace.seek(6.0)
    assert (
        monster_workspace.key(Key("Home"))
        and playback.phase == 0.0
        and monster_workspace.viewport.frame == 0.0
    )
    assert not monster_workspace.key(Key("Space", Mod.CTRL)) and not monster_workspace.key(Key("Q"))


def test_playback_animates(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.play_slot(1)
    assert monster_workspace.animating()
    for _ in range(4):
        monster_workspace.frame(1 / 30)
    assert monster_workspace.viewport.frame > 0


def test_the_host_restarts_with_the_port(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.select_pair(1, 4)
    monster_workspace.set_show_host(True)
    ref = monster_workspace.viewport.reference
    assert ref is not None
    monster_workspace.play_slot(2)  # a one-shot of 6 frames
    for _ in range(5):
        monster_workspace.frame(1 / 30)
    playback = monster_workspace.viewport.playback
    assert playback.at_end and not playback.playing and ref.playback.phase > 0
    monster_workspace.play_pause()
    assert (
        playback.playing
        and playback.phase == 0.0
        and ref.playback.phase == 0.0
        and ref.frame == 0.0
    )
    monster_workspace.frame(1 / 30)
    monster_workspace.play_slot(1)
    assert playback.phase == 0.0 and ref.playback.phase == 0.0


def test_reveal_follows_the_findings(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.doc is not None and monster_workspace.viewport is not None
    targets = {
        finding.target for finding in monster_workspace.doc.findings() if finding.target is not None
    }
    assert ("hurtbox", 1) in targets
    for target in sorted(targets, key=str):
        monster_workspace.reveal(target)
    monster_workspace.reveal(("hurtbox", 1))
    assert (
        monster_workspace.show_parts
        and monster_workspace.parts_source == "port"
        and monster_workspace.selected_volume == 1
    )
    assert monster_workspace.take_focus() == "Parts" and monster_workspace.take_focus() is None
    monster_workspace.reveal(("hitbox", 0))
    assert monster_workspace.selected_set == 2 and monster_workspace.selected_attack_volume == 0
    monster_workspace.reveal(("moves", "charge"))
    assert (
        monster_workspace.pair == (1, 4)
        and monster_workspace.viewport.clip is not None
        and monster_workspace.take_focus() == "Actions"
    )
    monster_workspace.reveal(("effect", 0))
    assert monster_workspace.viewport.selected_joint == 2
    monster_workspace.reveal(("clips", "walk"))
    assert monster_workspace.edit_slot == 1 and monster_workspace.take_focus() == "Clips"
    monster_workspace.reveal("nonsense")


def test_select_action_plays_from_the_start(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.play_slot(2)
    monster_workspace.seek(4.0)
    monster_workspace.select_action(1, 4)
    playback = monster_workspace.viewport.playback
    assert (monster_workspace.pair, monster_workspace.move, monster_workspace.graph.picked) == (
        (1, 4),
        "charge",
        (1, 4),
    )
    assert (
        monster_workspace.viewport.clip is not None
        and monster_workspace.viewport.clip.slot == 1
        and playback.phase == 0.0
        and playback.playing
    )
    monster_workspace.seek(5.0)
    monster_workspace.select_action(0, 3)
    assert (
        monster_workspace.move is None
        and monster_workspace.viewport.clip.slot == 1
        and playback.phase == 0.0
    )
    assert (
        monster_workspace.message == "anim 9 is not in this build: the game finds no clip for (0,3)"
    )
    assert [row.pair for row in monster_workspace.action_rows()][:2] == [(1, 4), (3, 9)]
    assert monster_workspace.action_rows() is monster_workspace.action_rows(), (
        "made once per manifest"
    )


def test_bind_names_the_move(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    monster_workspace.play_slot(1)
    monster_workspace.select_pair(1, 3)
    monster_workspace.bind_move("  stop ")
    assert (
        monster_workspace.manifest is not None
        and monster_workspace.manifest.moves["stop"].main == 1
    )
    monster_workspace.select_pair(0, 3)
    monster_workspace.bind_move()
    assert "move_0_3" in monster_workspace.manifest.moves and monster_workspace.move == "move_0_3"
    monster_workspace.play_slot(2)
    monster_workspace.bind_move("stop")
    assert (
        monster_workspace.manifest.moves["stop"].clip == "clip_02"
        and monster_workspace.manifest.clips["clip_02"].slot == 2
    )


def test_edit_set_opens_hitboxes(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    monster_workspace.edit_set(3)
    assert (
        monster_workspace.show_attacks
        and monster_workspace.attacks_source == "host"
        and monster_workspace.selected_set == 3
    )
    assert monster_workspace.take_focus() == "Hitboxes"
    assert monster_workspace.hint().endswith("hit group 3: pick one of its hitboxes in Hitboxes")
    monster_workspace.edit_set(2)
    assert monster_workspace.attacks_source == "port", "the port authors set 2"


def test_the_host_beside(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.select_pair(1, 4)
    monster_workspace.set_show_host(True)
    assert monster_workspace.viewport.reference is not None and monster_workspace.host_clip == 1
    monster_workspace.browse_species(7)
    assert (
        monster_workspace.viewport.reference is None
        and "no model for em07" in monster_workspace.message
    )
    monster_workspace.set_show_host(False)
    assert monster_workspace.viewport.reference is None


def test_can_open(tmp_path: Path, synthetic_pac: bytes) -> None:
    workspace = MonsterWorkspace()
    port, other, pac, junk = (tmp_path / name for name in ("a.toml", "b.toml", "c.bin", "d.bin"))
    port.write_text('[port]\nname = "x"\n')
    other.write_text("[stage]\nid = 98\n")
    pac.write_bytes(synthetic_pac)
    junk.write_bytes(b"\0" * 64)
    assert workspace.can_open(port) and workspace.can_open(pac)
    assert (
        not workspace.can_open(other)
        and not workspace.can_open(junk)
        and not workspace.can_open(tmp_path / "x.png")
    )


def test_survey_runs_in_the_background(tmp_path: Path, intel75: Any) -> None:
    (tmp_path / "em75.json").write_text(json.dumps(intel75.doc))
    workspace = MonsterWorkspace(intel_root=tmp_path)
    deadline = time.monotonic() + 10.0
    while (got := workspace.host_options()) is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert got is not None and [option.species for option in got] == [75]
    assert workspace.host_options() is got
    workspace.close()


def test_window_builds_the_docks(
    make_window: Callable[..., Any],
    port_doc: PortDocument,
    synthetic_pac: bytes,
    intel75: Any,
    tmp_path: Path,
) -> None:
    """The real window: GL from Qt, every dock of this agent's built from its panel."""
    gl_or_skip()
    from mhfu_studio.monster.panels.action import ActionsPanel
    from mhfu_studio.monster.panels.timeline import TimelinePanel

    workspace = MonsterWorkspace()
    workspace.intel_cache[75] = intel75
    scene = Scene.from_bytes(
        synthetic_pac, "t", manifest=port_doc.manifest, path=tmp_path / "t.bin"
    )
    workspace.load(scene, port_doc)
    monster_workspace = make_window(workspace)
    for label, cls in (("Timeline", TimelinePanel), ("Actions", ActionsPanel)):
        dock = monster_workspace.findChild(QDockWidget, f"monster/{label}")
        assert dock is not None and isinstance(dock.widget(), cls)
        assert kit.missing_tips(dock.widget()) == []
    actions = monster_workspace.findChild(QDockWidget, "monster/Actions")
    assert actions is not None and actions.isVisible(), "in front of Clips"
    clips = monster_workspace.findChild(QDockWidget, "monster/Clips")
    assert clips is not None and monster_workspace.tabifiedDockWidgets(actions) == [clips]
    workspace.focus("Clips")
    monster_workspace.studio.changed()
    monster_workspace.sync()
    assert clips.isVisible()


def test_window_shows_the_host(
    make_window: Callable[..., Any],
    port_doc: PortDocument,
    synthetic_pac: bytes,
    intel75: Any,
    tmp_path: Path,
) -> None:
    """Show the host beside through an action, as its tick box does, then paint."""
    gl_or_skip()
    workspace = MonsterWorkspace()
    workspace.intel_cache[75] = intel75
    scene = Scene.from_bytes(
        synthetic_pac, "t", manifest=port_doc.manifest, path=tmp_path / "t.bin"
    )
    workspace.load(scene, port_doc)
    workspace.host_scenes[75] = Scene.from_bytes(synthetic_pac, "em75")
    monster_workspace = make_window(workspace)
    monster_workspace.view.grabFramebuffer()
    assert workspace.viewport is not None
    monster_workspace.studio.act("pick", lambda: workspace.select_pair(1, 4))()
    with elsewhere():
        monster_workspace.studio.act("show host", lambda: workspace.set_show_host(True))()
    monster_workspace.view.grabFramebuffer()
    assert workspace.viewport.reference is not None and monster_workspace.studio.errors == []


def test_deploy_needs_a_stick(workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch) -> None:
    def none() -> Path:
        raise FileNotFoundError("no PPSSPP memory stick in ~/x")

    monkeypatch.setattr(MonsterWorkspace, "mods_dir", staticmethod(none))
    assert workspace.exportable() and not MonsterWorkspace().exportable()
    with pytest.raises(FileNotFoundError, match="memory stick"):
        workspace.deploy_hit()


def test_attacks_resolve_and_export(
    workspace: MonsterWorkspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = workspace.host_attacks()
    assert host is not None and [attack.id for attack in host.attacks] == [6, 7]
    assert [attack.id for attack in host.attacks_using(2)] == [6]
    workspace.select_pair(1, 4)
    assert workspace.pair_sets() == [2]
    monkeypatch.chdir(tmp_path)
    workspace.export_hit()
    assert (tmp_path / "t_hit.lua").is_file() and "t_hit.lua (id " in workspace.message
