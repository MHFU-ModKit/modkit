# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The gizmo on hitboxes and hurtboxes, driven with synthetic pointers over the synthetic port."""

from __future__ import annotations

import numpy as np
import pytest
from mhfu_studio.monster.render.hitboxes import HitboxOverlay
from mhfu_studio.monster.tools import HIT, HURT, SIZE, End
from mhfu_studio.monster.workspace import HOST, PORT, MonsterWorkspace
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.manipulator import ARM_PX, Handle, hit, world_per_px
from mhfu_studio.shell.overlay import Recorder
from mhfu_studio.shell.workspace import Gesture

VIEW = (320, 240)
ScreenPoint = tuple[float, float]


def pointer_event(kind: str, position: ScreenPoint, mods: Mod = Mod.NONE) -> Pointer:
    held = Button.LEFT if kind in ("press", "move") else Button.NONE
    changed = Button.NONE if kind == "move" else Button.LEFT
    return Pointer(kind, position[0], position[1], VIEW, button=changed, buttons=held, mods=mods)  # type: ignore[arg-type]


def picked(workspace: MonsterWorkspace, which: str = HIT, index: int = 0) -> HitboxOverlay:
    """`index` of `which`, yours, shown and picked; the clip paused where it is."""
    assert workspace.viewport is not None
    if which == HIT:
        workspace.show_attacks, workspace.attacks_source = True, PORT
        workspace.sync()
        workspace.select_attack_volume(index)
    else:
        workspace.show_parts, workspace.parts_source = True, PORT
        workspace.sync()
        workspace.select_volume(index)
    workspace.viewport.playback.pause()
    overlay = workspace.tools.overlay(which)
    assert overlay is not None
    return overlay


def screen(workspace: MonsterWorkspace, point: np.ndarray) -> ScreenPoint:
    assert workspace.viewport is not None
    x, y, _ = workspace.viewport.camera.project(np.asarray(point, np.float64), VIEW)[0]
    return float(x), float(y)


def grip(
    workspace: MonsterWorkspace, handle: Handle, end: End = "near"
) -> tuple[ScreenPoint, np.ndarray]:
    """A point on handle `handle` of the gizmo at `end`, and the handle's world direction."""
    target = workspace.tools.target()
    assert target is not None and workspace.viewport is not None
    pose = workspace.tools._poses(target[3], target[2])[end]
    cam = workspace.viewport.camera
    pivot = pose[:3, 3]
    direction = pose[:3, handle.axis or 0] / np.linalg.norm(pose[:3, handle.axis or 0])
    arm = ARM_PX * world_per_px(cam, pivot, VIEW[1])
    operation = "scale" if workspace.tools.tool == SIZE else "translate"
    for fraction in np.linspace(0.95, 0.4, 12):
        position = screen(workspace, pivot + direction * arm * fraction)
        if hit(cam, VIEW, pose, operation, *position, local=True) == handle:
            return position, direction
    raise AssertionError(f"no {handle} on screen")


def drag(
    workspace: MonsterWorkspace, start: ScreenPoint, end: ScreenPoint, mods: Mod = Mod.NONE
) -> list[Gesture]:
    got = [workspace.pointer(pointer_event("press", start, mods))]
    got.append(
        workspace.pointer(
            pointer_event("move", ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2), mods)
        )
    )
    got.append(workspace.pointer(pointer_event("move", end, mods)))
    got.append(workspace.pointer(pointer_event("release", end, mods)))
    return got


def along(
    position: ScreenPoint,
    workspace: MonsterWorkspace,
    direction: np.ndarray,
    pixels: float,
    origin: np.ndarray,
) -> ScreenPoint:
    """`position` moved `pixels` points along the screen image of world direction `direction` at
    `origin`."""
    start, end = (
        np.array(screen(workspace, origin)),
        np.array(screen(workspace, origin + direction)),
    )
    unit_direction = (end - start) / np.linalg.norm(end - start)
    return position[0] + unit_direction[0] * pixels, position[1] + unit_direction[1] * pixels


@pytest.mark.parametrize("which", [HIT, HURT])
def test_move_drags_the_offset_in_bone_space(workspace: MonsterWorkspace, which: str) -> None:
    monster_workspace = workspace
    overlay = picked(monster_workspace, which)
    assert monster_workspace.doc is not None and not monster_workspace.doc.can_undo()
    first_volume = overlay.volumes[0]
    frame = overlay.frame(first_volume)
    position, direction = grip(monster_workspace, Handle("axis", 0))
    end_point = along(position, monster_workspace, direction, 40.0, overlay.place(first_volume)[0])
    monster_workspace.pointer(pointer_event("press", position))
    monster_workspace.pointer(pointer_event("move", end_point))
    moved = overlay.volumes[0]
    assert moved.offset != first_volume.offset, "the overlay previews the drag"
    vols = (
        monster_workspace.manifest.hurtboxes
        if which == HURT
        else monster_workspace.manifest.hitboxes
    )  # type: ignore[union-attr]
    assert list(vols[0].offset or (0, 0, 0)) == list(first_volume.offset), (
        "nothing is written mid-drag"
    )
    assert monster_workspace.pointer(pointer_event("release", end_point)) == Gesture.ALL
    vols = (
        monster_workspace.manifest.hurtboxes
        if which == HURT
        else monster_workspace.manifest.hitboxes
    )  # type: ignore[union-attr]
    new = np.array(vols[0].offset)
    step = new - np.array(first_volume.offset)
    assert step[0] > 1.0 and np.allclose(step[1:], 0.0), "the X arrow is the bone's x"
    world = frame[:3, :3] @ step
    assert np.allclose(world / np.linalg.norm(world), direction, atol=1e-3)
    monster_workspace.doc.undo()
    assert not monster_workspace.doc.can_undo(), "one drag, one undo step"
    monster_workspace.frame(0.0)
    vols = (
        monster_workspace.manifest.hurtboxes
        if which == HURT
        else monster_workspace.manifest.hitboxes
    )  # type: ignore[union-attr]
    assert list(vols[0].offset or (0, 0, 0)) == list(first_volume.offset)


def test_size_drags_the_radius(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    overlay = picked(monster_workspace)
    assert monster_workspace.key(Key("R")) and monster_workspace.tools.tool == SIZE
    assert "drag a box to resize it" in monster_workspace.hint()
    centre = screen(monster_workspace, overlay.place(overlay.volumes[0])[0])
    drag(monster_workspace, centre, (centre[0] + ARM_PX, centre[1]))
    assert monster_workspace.manifest is not None and monster_workspace.manifest.hitboxes[
        0
    ].radius == pytest.approx(60.0)
    position, _ = grip(monster_workspace, Handle("axis", 1))
    offset = np.array(position) - np.array(centre)
    drag(monster_workspace, position, (centre[0] + offset[0] * 0.5, centre[1] + offset[1] * 0.5))
    assert monster_workspace.manifest.hitboxes[0].radius == pytest.approx(30.0, rel=0.1), (
        "an arm halves it"
    )


def test_capsule_far_end_has_its_own(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.edit_volume(HIT, 0, shape="capsule", far=[0.0, 0.0, 40.0])
    overlay = picked(monster_workspace)
    rec = Recorder(VIEW)
    monster_workspace.paint(rec)
    assert len(monster_workspace.tools._poses(overlay, overlay.volumes[0])) == 2
    start_before, end_before = overlay.volumes[0].offset, overlay.volumes[0].far
    position, direction = grip(monster_workspace, Handle("axis", 1), "far")
    drag(
        monster_workspace,
        position,
        along(position, monster_workspace, direction, 30.0, overlay.place(overlay.volumes[0])[1]),
    )  # type: ignore[arg-type]
    hitbox_before = monster_workspace.manifest.hitboxes[0]  # type: ignore[union-attr]
    assert list(hitbox_before.offset or (0, 0, 0)) == list(
        start_before
    ) and hitbox_before.far != list(end_before or ())
    assert (
        hitbox_before.far is not None and hitbox_before.far[1] > 1.0 and hitbox_before.far[0] == 0.0
    )
    overlay = monster_workspace.tools.overlay(HIT)
    assert overlay is not None
    volume = overlay.volumes[0]
    position, direction = grip(monster_workspace, Handle("axis", 2))
    drag(
        monster_workspace,
        position,
        along(position, monster_workspace, direction, 30.0, overlay.place(volume)[0]),
        Mod.SHIFT,
    )
    hitbox_after = monster_workspace.manifest.hitboxes[0]  # type: ignore[union-attr]
    delta = np.subtract(hitbox_after.offset or (0, 0, 0), hitbox_before.offset or (0, 0, 0))
    assert delta[2] > 1.0 and np.allclose(
        np.subtract(hitbox_after.far or (), hitbox_before.far), delta
    ), "Shift moves both"


def test_the_base_monsters_are_pickable_not_draggable(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    assert monster_workspace.viewport is not None
    monster_workspace.show_attacks, monster_workspace.attacks_source = True, HOST
    monster_workspace.select_set(2)
    monster_workspace.sync()
    overlay = monster_workspace.tools.overlay(HIT)
    assert overlay is not None
    index = next(index for index in range(len(overlay.volumes)) if overlay.shows(index))
    centre = screen(monster_workspace, overlay.place(overlay.volumes[index])[0])
    monster_workspace.pointer(pointer_event("press", centre))
    monster_workspace.pointer(pointer_event("release", centre))
    assert monster_workspace.selected_attack_volume == index and overlay.selected_volume == index, (
        "picked and lit"
    )
    assert (
        monster_workspace.tools.target() is None
        and "Edit yours in Hitboxes" in monster_workspace.hint()
    )
    rec = Recorder(VIEW)
    monster_workspace.turn.shown = False
    monster_workspace.paint(rec)
    assert not rec.calls, "no gizmo"
    assert monster_workspace.key(Key("W")) and "read only" in monster_workspace.message
    before = monster_workspace.doc.manifest if monster_workspace.doc else None
    assert drag(monster_workspace, centre, (centre[0] + 40, centre[1])) == [Gesture.NONE] * 4, (
        "the camera keeps it"
    )
    assert monster_workspace.doc is not None and monster_workspace.doc.manifest is before


def test_escape_drops_the_drag_then_the_pick(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    overlay = picked(monster_workspace)
    first_volume = overlay.volumes[0]
    position, direction = grip(monster_workspace, Handle("axis", 0))
    monster_workspace.pointer(pointer_event("press", position))
    monster_workspace.pointer(
        pointer_event(
            "move",
            along(position, monster_workspace, direction, 40.0, overlay.place(first_volume)[0]),
        )
    )
    assert monster_workspace.tools.dragging and overlay.volumes[0] != first_volume
    assert (
        monster_workspace.key(Key("Escape"))
        and not monster_workspace.tools.dragging
        and overlay.volumes[0] == first_volume
    )
    monster_workspace.pointer(pointer_event("release", position))
    assert monster_workspace.doc is not None and not monster_workspace.doc.can_undo()
    assert monster_workspace.key(Key("Escape")) and monster_workspace.selected_attack_volume is None
    assert not monster_workspace.key(Key("Escape"))


def test_hint_names_the_keys(workspace: MonsterWorkspace) -> None:
    monster_workspace = workspace
    picked(monster_workspace)
    assert "hitbox 0 of hit group 2: drag the arrows to move it" in monster_workspace.hint()
    assert "R size" in monster_workspace.hint() and "Esc deselect" in monster_workspace.hint()
    assert {shortcut.keys[0] for shortcut in monster_workspace.shortcuts()} >= {
        "W",
        "R",
        "F",
        "Escape",
    }
    assert monster_workspace.key(Key("F"))
