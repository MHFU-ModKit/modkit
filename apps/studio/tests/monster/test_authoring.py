# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Own moves through the workspace's commands, over the synthetic port."""

from __future__ import annotations

import math

import pytest
from mhfu_port import manifest
from mhfu_port.manifest import MOVE_ATTACKS, AttackWindow, ManifestError, Move, Steer
from mhfu_studio.monster import authoring
from mhfu_studio.monster.workspace import MonsterWorkspace


def own(monster_workspace: MonsterWorkspace, name: str = "stamp") -> Move:
    """The synthetic port's walk (anim 1, 10 frames) made an own move, selected."""
    monster_workspace.play_slot(1)
    monster_workspace.new_move(name)
    move = monster_workspace.own_move()
    assert move is not None and monster_workspace.move == name
    return move


def drag(monster_workspace: MonsterWorkspace, lane: int, start: float, end: float) -> bool:
    assert monster_workspace.press_window(lane, start)
    monster_workspace.windows.move((start + end) / 2)
    return monster_workspace.windows.release(end)


def test_authored_through_the_commands(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.doc is not None
    states = [monster_workspace.manifest]
    own(monster_workspace)
    states.append(monster_workspace.manifest)
    monster_workspace.next_window_id = 6
    assert drag(monster_workspace, 0, 2.0, 5.2)
    states.append(monster_workspace.manifest)
    monster_workspace.next_window_id = 7
    assert drag(monster_workspace, 1, 9.0, 6.0), "drawn backwards"
    states.append(monster_workspace.manifest)
    assert monster_workspace.set_steer(turn="fixed")
    states.append(monster_workspace.manifest)
    assert monster_workspace.set_steer(angle=90.0)
    states.append(monster_workspace.manifest)
    assert monster_workspace.set_move(after="charge")
    states.append(monster_workspace.manifest)
    path = monster_workspace.doc.save()
    want = Move(
        clip="walk",
        attacks=[AttackWindow(6, 2, 5), AttackWindow(7, 6, 9)],
        steer=Steer("fixed", angle=90.0, frames=5),
        after="charge",
    )
    assert manifest.load(path).moves["stamp"] == want
    for state in reversed(states[:-1]):
        monster_workspace.doc.undo()
        monster_workspace.refresh()
        assert monster_workspace.manifest == state
    assert not monster_workspace.doc.can_undo() and monster_workspace.move is None, (
        "the move went with its undo"
    )
    for state in states[1:]:
        monster_workspace.doc.redo()
        monster_workspace.refresh()
        assert monster_workspace.manifest == state


def test_new_move_names_and_selects(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    monster_workspace.play_slot(1)
    monster_workspace.new_move()
    monster_workspace.play_slot(1)
    monster_workspace.new_move()
    port_manifest = monster_workspace.manifest
    assert (
        port_manifest is not None
        and port_manifest.moves["walk"] == Move(clip="walk")
        and "walk_2" in port_manifest.moves
    )
    assert monster_workspace.move == "walk_2" and monster_workspace.pair is None
    monster_workspace.play_slot(2)
    monster_workspace.new_move()
    assert (
        monster_workspace.manifest is not None
        and monster_workspace.manifest.moves["clip_02"].clip == "clip_02"
    ), "named"


def test_rename_delete_and_users(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.rename_move("stomp")
    assert (
        monster_workspace.move == "stomp"
        and monster_workspace.manifest is not None
        and "stomp" in monster_workspace.manifest.moves
    )
    monster_workspace.select_move("charge")
    assert monster_workspace.pair == (1, 4) and monster_workspace.own_move() is None
    monster_workspace.set_move(after="stomp")
    assert "own move" in monster_workspace.message
    assert monster_workspace.doc is not None
    monster_workspace.doc.edit(
        lambda port_manifest: port_manifest.moves.__setitem__(
            "follow", Move(clip="walk", after="stomp")
        )
    )
    monster_workspace.select_move("stomp")
    monster_workspace.delete_move()
    assert (
        "still used by moves.follow" in monster_workspace.message
        and monster_workspace.move == "stomp"
    )
    monster_workspace.doc.edit(
        lambda port_manifest: setattr(port_manifest.moves["follow"], "after", None)
    )
    monster_workspace.delete_move()
    assert monster_workspace.move is None and "stomp" not in monster_workspace.manifest.moves  # type: ignore[union-attr]


def test_steer_fields_go_together(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    assert monster_workspace.set_steer(turn="hunter", rate=64)
    assert monster_workspace.own_move().steer == Steer("hunter", rate=64)  # type: ignore[union-attr]
    assert monster_workspace.set_steer(turn="fixed")
    steer = monster_workspace.own_move().steer  # type: ignore[union-attr]
    assert (steer.angle, steer.frames, steer.rate) == (0.0, 5, None), (
        "the clip's AI frames, no rate"
    )
    assert monster_workspace.set_steer(turn="away")
    steer = monster_workspace.own_move().steer  # type: ignore[union-attr]
    assert (steer.angle, steer.frames) == (None, None)
    assert (
        not monster_workspace.set_steer(angle=10.0)
        and "angle goes with turn = fixed" in monster_workspace.message
    )


def test_window_edges_and_span(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.next_window_id = 6
    drag(monster_workspace, 0, 2.0, 6.0)
    drag(monster_workspace, 0, 2.0, 0.4)
    assert monster_workspace.own_move().attacks == [AttackWindow(6, 0, 6)]  # type: ignore[union-attr]
    drag(monster_workspace, 0, 6.0, 30.0)
    assert monster_workspace.own_move().attacks[0].end == 10, "the end stays in the clip"  # type: ignore[union-attr]
    drag(monster_workspace, 0, 5.0, 3.0)
    assert monster_workspace.own_move().attacks == [AttackWindow(6, 0, 10)], "no room to move"  # type: ignore[union-attr]
    drag(monster_workspace, 0, 10.0, 4.0)
    drag(monster_workspace, 0, 2.0, 7.0)
    assert monster_workspace.own_move().attacks == [AttackWindow(6, 5, 9)], "the span moves whole"  # type: ignore[union-attr]
    drag(monster_workspace, 0, 9.0, 2.0)
    assert monster_workspace.own_move().attacks == [AttackWindow(6, 5, 6)], (
        "the end stays after the start"
    )  # type: ignore[union-attr]


def test_a_click_adds_an_open_window(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.next_window_id = 7
    assert monster_workspace.press_window(0, 4.2) and monster_workspace.windows.release(4.2)
    move = monster_workspace.own_move()
    assert (
        move is not None
        and move.attacks == [AttackWindow(7, 4)]
        and monster_workspace.picked_window == 0
    )
    assert authoring.live(move.attacks, 3.9) == [] and authoring.live(move.attacks, 9.0) == [0]
    drag(monster_workspace, 0, 10.0, 8.0)
    assert monster_workspace.own_move().attacks == [AttackWindow(7, 4, 8)], (
        "its open end takes an end"
    )  # type: ignore[union-attr]


def test_the_move_player_holds_four(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    for index in range(MOVE_ATTACKS):
        drag(monster_workspace, index, index, index + 1)
    assert not monster_workspace.press_window(MOVE_ATTACKS, 2.0)
    assert f"holds {MOVE_ATTACKS} attacks" in monster_workspace.message
    assert monster_workspace.doc is not None
    with pytest.raises(ManifestError, match="holds"):
        authoring.add_window(monster_workspace.doc, "stamp", AttackWindow(6, 1))


def test_id_and_remove(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    assert monster_workspace.window_id() == 6, "the base monster's first record with a hit"
    drag(monster_workspace, 0, 1.0, 3.0)
    assert monster_workspace.set_window(0, id=7) and monster_workspace.window_id() == 7
    assert monster_workspace.remove_window() and monster_workspace.own_move().attacks == []  # type: ignore[union-attr]


def test_live_attack_lights_its_group(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.next_window_id = 6
    drag(monster_workspace, 0, 2.0, 6.0)
    monster_workspace.show_attacks = True
    monster_workspace.sync()
    assert monster_workspace.viewport is not None and monster_workspace.viewport.attacks is not None
    assert monster_workspace.pair_sets() == [2] and monster_workspace.visible_sets() == [2]
    monster_workspace.seek(4.0)
    monster_workspace.light_live()
    assert (
        monster_workspace.live_windows() == [0]
        and monster_workspace.viewport.attacks.selected_group == 2
    )
    monster_workspace.seek(8.0)
    monster_workspace.light_live()
    assert (
        monster_workspace.live_windows() == []
        and monster_workspace.viewport.attacks.selected_group is None
    )


def test_fixed_steer_turns_the_preview(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.set_steer(turn="fixed")
    monster_workspace.set_steer(angle=90.0)
    assert monster_workspace.viewport is not None and monster_workspace.viewport.actor is not None
    assert monster_workspace.viewport.actor.steer == Steer("fixed", angle=90.0, frames=5)
    monster_workspace.select_move("charge")
    assert monster_workspace.viewport.actor.steer is None, "a pair's move turns as its clip does"


def test_copy_lua_leaves_own_moves_out(workspace: MonsterWorkspace) -> None:
    from mhfu_studio.monster import actions

    monster_workspace = workspace
    own(monster_workspace)
    assert monster_workspace.manifest is not None
    lua = actions.lua_moves(monster_workspace.manifest)
    assert "charge = " in lua and "stamp" not in lua and "None" not in lua


def test_reveal_selects_an_own_move(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    own(monster_workspace)
    monster_workspace.select_move("charge")
    monster_workspace.reveal(("moves", "stamp"))
    assert monster_workspace.move == "stamp" and monster_workspace.take_focus() == "Moves"
    assert math.isclose(monster_workspace.viewport.playback.phase, 0.0)  # type: ignore[union-attr]
