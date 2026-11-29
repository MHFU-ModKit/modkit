# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The view's hands on hitboxes and hurtboxes: a click picks one, the shell's gizmo drags yours.

A volume's numbers are in its bone's space, so the gizmo's pose is the bone's world matrix moved
to the volume: its arrows are the bone's axes, the form's x, y and z. A drag previews in the
overlay and commits once, on release, through `MonsterWorkspace.edit_volume`, where the forms'
edits go too. A capsule's far end has a gizmo of its own.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from mhfu_studio.shell.camera import Mat
from mhfu_studio.shell.input import Button, Key, Mod, Pointer
from mhfu_studio.shell.manipulator import Manipulation, Manipulator, Operation
from mhfu_studio.shell.overlay import Overlay
from mhfu_studio.shell.workspace import Gesture, Shortcut

if TYPE_CHECKING:
    from mhfu_studio.monster.render.hitboxes import HitboxOverlay, Volume
    from mhfu_studio.monster.workspace import MonsterWorkspace

#: a table's source: the base monster's, or the port's own (the panels' switch)
PORT, HOST = "port", "host"
#: the overlays: the Parts panel's hurtboxes and the Hitboxes panel's hitboxes
HURT, HIT = "hitboxes", "attacks"
NOUN = {HURT: "hurtbox", HIT: "hitbox"}
PANEL = {HURT: "Parts", HIT: "Hitboxes"}
MOVE, SIZE = "move", "size"
OPS: dict[str, Operation] = {MOVE: "translate", SIZE: "scale"}
MOVE_KEY = Shortcut(("W",), "The picked hitbox or hurtbox gets arrows to move it")
SIZE_KEY = Shortcut(("R",), "The picked hitbox or hurtbox gets boxes to resize it")
FRAME = Shortcut(("F",), "Points the camera at the picked hitbox or hurtbox")
DESELECT = Shortcut(("Escape",), "Lets go of the picked hitbox or hurtbox, or drops a drag")
KEYS = (MOVE_KEY, SIZE_KEY, FRAME, DESELECT)
#: points a click may travel and still pick, not orbit
CLICK_SLOP = 4.0
#: what the form shows; a drag commits no finer
DECIMALS = 1
MIN_RADIUS = 0.1
End = Literal["near", "far"]


def describe(fields: dict[str, Any]) -> str:
    """`radius=300.0, bone=4`: an edit for the status line."""
    return ", ".join(f"{key}={value}" for key, value in fields.items())


def _point(values: Any) -> tuple[float, float, float]:
    x, y, z = (round(float(component), DECIMALS) + 0.0 for component in values)  # + 0.0: no -0.0
    return x, y, z


@dataclass(frozen=True)
class _Drag:
    which: str
    index: int
    end: End
    operation: Operation
    #: the volume, its bone's world matrix and the gizmo's pose at the press
    start: Volume
    frame: Mat
    pose: Mat
    #: Shift on the near end: the far end comes along
    both: bool


class VolumeTools:
    """Picking, the gizmo, the keys and the status hint for volumes in the monster's view."""

    def __init__(self, workspace: MonsterWorkspace) -> None:
        self.workspace = workspace
        self.near, self.far = Manipulator(), Manipulator()
        self.reset()

    def reset(self) -> None:
        self.tool = MOVE
        #: the overlay picked last: its volume gets the gizmo
        self.last = HIT
        self._drag: _Drag | None = None
        self._press: tuple[float, float] | None = None
        self.near.cancel()
        self.far.cancel()

    # what is picked

    def overlay(self, which: str) -> HitboxOverlay | None:
        viewport = self.workspace.viewport
        if viewport is None or not (
            self.workspace.show_attacks if which == HIT else self.workspace.show_parts
        ):
            return None
        return viewport.attacks if which == HIT else viewport.hitboxes

    def selected(self, which: str) -> int | None:
        return (
            self.workspace.selected_attack_volume
            if which == HIT
            else self.workspace.selected_volume
        )

    def select(self, which: str, index: int | None) -> None:
        if which == HIT:
            self.workspace.select_attack_volume(index)
        else:
            self.workspace.select_volume(index)

    def editable(self, which: str) -> bool:
        """Yours, not the base monster's."""
        return (
            self.workspace.attacks_source if which == HIT else self.workspace.parts_source
        ) == PORT

    def picked(self) -> tuple[str, int, Volume, HitboxOverlay] | None:
        """The picked volume the view shows, the last picked first."""
        for which in (self.last, HURT if self.last == HIT else HIT):
            overlay, index = self.overlay(which), self.selected(which)
            if overlay is not None and index is not None and overlay.shows(index):
                return which, index, overlay.volumes[index], overlay
        return None

    def target(self) -> tuple[str, int, Volume, HitboxOverlay] | None:
        """The picked volume when it is yours: the one the gizmo drags."""
        got = self.picked()
        return got if got is not None and self.editable(got[0]) else None

    # the view's hooks

    def pointer(self, event: Pointer) -> Gesture:
        """The gizmo first; else a left click that does not travel picks."""
        target = self.target()
        if target is None:
            self.cancel()
        elif event.kind != "wheel":
            got = self._gizmo(event, *target)
            if got.consumed or got.done or got.over:
                self._press = None
                return got.consumed
        if event.kind == "press" and event.button == Button.LEFT:
            self._press = event.pos
        elif event.kind == "release" and event.button == Button.LEFT and self._press is not None:
            (x, y), self._press = self._press, None
            if abs(event.x - x) + abs(event.y - y) <= CLICK_SLOP:
                self.click(event.x, event.y, event.size)
        return Gesture.NONE

    def key(self, event: Key) -> bool:
        if event.mods & (Mod.CTRL | Mod.ALT):
            return False
        got = self.picked()
        if event.name == DESELECT.keys[0]:
            if self._drag is not None:
                self.cancel()
            elif got is not None:
                self.select(got[0], None)
            return got is not None
        if got is None:
            return False
        which, index = got[0], got[1]
        tools = {MOVE_KEY.keys[0]: MOVE, SIZE_KEY.keys[0]: SIZE}
        if event.name in tools:
            if not self.editable(which):
                self.workspace.message = (
                    f"the base monster's {NOUN[which]} is {self.read_only(which)}"
                )
            elif self.tool != tools[event.name]:
                self.cancel()
                self.tool = tools[event.name]
            return True
        if event.name == FRAME.keys[0]:
            self.frame(which, index)
            return True
        return False

    def hint(self) -> str:
        """The picked volume and the keys that act on it; empty with none picked."""
        got = self.picked()
        if got is None:
            return ""
        which, index, volume, _ = got
        name = f"{NOUN[which]} {index}" + (f" of hit group {volume.group}" if which == HIT else "")
        if not self.editable(which):
            return f"the base monster's {NOUN[which]}: {self.read_only(which)} \u00b7 F frame"
        if self.tool == SIZE:
            does = "drag a box to resize it"
        elif volume.far is not None:
            does = "drag the arrows at either end to move it; Shift moves both ends"
        else:
            does = "drag the arrows to move it"
        other = "W move" if self.tool == SIZE else "R size"
        return f"{name}: {does} \u00b7 {other} \u00b7 F frame \u00b7 Esc deselect"

    @staticmethod
    def read_only(which: str) -> str:
        return f"read only. Edit yours in {PANEL[which]} to change it"

    def paint(self, canvas: Overlay) -> None:
        target, viewport = self.target(), self.workspace.viewport
        if target is None or viewport is None:
            return
        _, _, volume, overlay = target
        operation = OPS[self.tool]
        for end, pose in self._poses(overlay, volume).items():
            gizmo = self.near if end == "near" else self.far
            gizmo.paint(canvas, viewport.camera, canvas.size, pose, operation, local=True)

    # picking

    def click(self, x: float, y: float, size: tuple[int, int]) -> None:
        """Selects the volume under `(x, y)` (a hitbox over a hurtbox), else the joint; a second
        click lets go."""
        viewport = self.workspace.viewport
        if viewport is None or viewport.skeleton is None:
            return
        for which in (HIT, HURT):
            overlay = self.overlay(which)
            volume = None if overlay is None else overlay.pick(viewport.camera, size, x, y)
            index = None if overlay is None or volume is None else overlay.index_of(volume)
            if index is not None:
                self.select(which, None if self.selected(which) == index else index)
                return
        hit = viewport.skeleton.pick(viewport.camera, size, x, y)
        if hit is not None:
            viewport.select_joint(None if viewport.selected_joint == hit else hit)

    def frame(self, which: str, index: int | None) -> None:
        """Points the camera at volume `index` of `which`, as the pose places it."""
        viewport, overlay = self.workspace.viewport, self.overlay(which)
        if (
            viewport is None
            or overlay is None
            or index is None
            or not 0 <= index < len(overlay.volumes)
        ):
            return
        near_point, far_point = overlay.place(overlay.volumes[index])
        viewport.camera.fly_to(near_point if far_point is None else (near_point + far_point) * 0.5)

    # the gizmo

    def _poses(self, overlay: HitboxOverlay, volume: Volume) -> dict[End, Mat]:
        """The bone's matrix at the near end and a capsule's far end; sizing, at its middle."""
        frame = overlay.frame(volume)
        near_point, far_point = overlay.place(volume)
        if self.tool == SIZE:
            positions = {
                "near": near_point if far_point is None else (near_point + far_point) * 0.5
            }
        else:
            positions = (
                {"near": near_point}
                if far_point is None
                else {"far": far_point, "near": near_point}
            )
        out: dict[End, Mat] = {}
        for end, position in positions.items():
            matrix = np.array(frame, np.float64)
            matrix[:3, 3] = position
            out[end] = matrix  # type: ignore[index]
        return out

    def _gizmo(
        self, event: Pointer, which: str, index: int, volume: Volume, overlay: HitboxOverlay
    ) -> Manipulation:
        viewport = self.workspace.viewport
        assert viewport is not None
        poses = self._poses(overlay, volume)
        drag = self._drag
        if drag is not None and (drag.which, drag.index) != (which, index):
            self.cancel()
            drag = None
        got = Manipulation(np.eye(4), False, False)
        taken: End | None = None if drag is None else drag.end
        for end, pose in poses.items():
            gizmo = self.near if end == "near" else self.far
            heard = event if taken in (None, end) else _leave(event)
            out = gizmo.pointer(heard, viewport.camera, pose, OPS[self.tool], local=True)
            if heard is event and taken is None and (out.using or out.over):
                taken = end
            if taken == end:
                got = out
        if taken is None:
            return got
        if got.using and self._drag is None:  # the press that took a handle
            self._drag = _Drag(
                which,
                index,
                taken,
                OPS[self.tool],
                volume,
                overlay.frame(volume).copy(),
                poses[taken].copy(),
                taken == "near" and Mod.SHIFT in event.mods,
            )
            viewport.playback.pause()  # a volume riding a playing clip runs from the pointer
        elif got.using and self._drag is not None:
            overlay.preview(index, self._moved(self._drag, got.matrix))
        elif got.done and self._drag is not None:
            self._commit(self._drag, self._moved(self._drag, got.matrix), overlay)
        return got

    def _moved(self, drag: _Drag, matrix: Mat) -> Volume:
        """The volume after the gizmo went to `matrix`, in its bone's numbers."""
        volume = drag.start
        if drag.operation == "scale":
            # an even drag scales by f, an axis drag by f along it: f is the odd eigenvalue
            lin = np.asarray(matrix, np.float64)[:3, :3] @ np.linalg.inv(drag.pose[:3, :3])
            eigenvalues = np.linalg.eigvalsh(0.5 * (lin + lin.T))
            factor = float(eigenvalues[np.argmax(np.abs(eigenvalues - 1.0))])
            return dataclasses.replace(
                volume, radius=max(round(volume.radius * factor, DECIMALS), MIN_RADIUS)
            )
        point = _point((np.linalg.inv(drag.frame) @ np.append(np.asarray(matrix)[:3, 3], 1.0))[:3])
        if drag.end == "far":
            return dataclasses.replace(volume, far=point)
        far_point = volume.far
        if drag.both and far_point is not None:
            far_point = _point(np.add(far_point, np.subtract(point, volume.offset)))
        return dataclasses.replace(volume, offset=point, far=far_point)

    def _commit(self, drag: _Drag, volume: Volume, overlay: HitboxOverlay) -> None:
        self._drag = None
        fields: dict[str, Any] = {}
        if volume.radius != drag.start.radius:
            fields["radius"] = volume.radius
        if volume.offset != drag.start.offset:
            fields["offset"] = list(volume.offset)
        if volume.far != drag.start.far and volume.far is not None:
            fields["far"] = list(volume.far)
        if not fields or not self.workspace.edit_volume(drag.which, drag.index, **fields):
            overlay.preview(drag.index, None)

    def cancel(self) -> None:
        """Drops a drag under way: the volume goes back."""
        drag, self._drag = self._drag, None
        self.near.cancel()
        self.far.cancel()
        overlay = None if drag is None else self.overlay(drag.which)
        if drag is not None and overlay is not None and 0 <= drag.index < len(overlay.volumes):
            overlay.preview(drag.index, None)

    @property
    def dragging(self) -> bool:
        return self._drag is not None


def _leave(event: Pointer) -> Pointer:
    """`event` as a leave: a gizmo another one took the pointer from lets go of its hover."""
    return dataclasses.replace(event, kind="leave")
