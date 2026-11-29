# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Actions on Blender's two APIs: slotted (4.4 on, the only one from 5.0) and the legacy
`Action.fcurves` (4.2, 4.3). An imported clip's Action has one slot, named after its armature."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import bpy
import numpy as np
from mhfu_port.model import Model
from mhp_formats.anim import Clip

from . import curves, stored

_FREE = "FREE"
_BEZIER = "BEZIER"


def slotted(action: Any) -> bool:
    return hasattr(action, "layers")


def fcurves(action: Any, owner: str | None = None) -> Any:
    """The Action's F-curves: on a slotted Action its first slot's, made for `owner` (an object
    name) when given and missing; None when there are none."""
    if not slotted(action):
        return action.fcurves
    bpy_action: Any = action
    if not bpy_action.slots:
        if owner is None:
            return None
        bpy_action.slots.new(id_type="OBJECT", name=owner)
    if not bpy_action.layers or not bpy_action.layers[0].strips:
        if owner is None:
            return None
        layer = bpy_action.layers[0] if bpy_action.layers else bpy_action.layers.new("Layer")
        layer.strips.new(type="KEYFRAME")
    bag = bpy_action.layers[0].strips[0].channelbag(bpy_action.slots[0], ensure=owner is not None)
    return None if bag is None else bag.fcurves


def write(action: Any, owner: Any, items: Iterable[curves.Curve]) -> None:
    """New F-curves on `action`, grouped by bone; keys in the order given. No `FCurve.update()`:
    it merges keys on one frame, which the engine's clips have."""
    out = fcurves(action, owner.name)
    groups: dict[str, Any] = {}
    container: Any = _channelbag(action) if slotted(action) else action
    for curve in items:
        fcurve = out.new(curve.data_path, index=curve.index)
        if curve.bone not in groups:
            groups[curve.bone] = container.groups.get(curve.bone) or container.groups.new(
                curve.bone
            )
        fcurve.group = groups[curve.bone]
        point_count = len(curve.coords)
        points = fcurve.keyframe_points
        points.add(point_count)
        for name, coord_array in (
            ("co", curve.coords),
            ("handle_left", curve.left),
            ("handle_right", curve.right),
        ):
            points.foreach_set(name, coord_array.astype(np.float32).ravel())
        points.foreach_set("interpolation", [_enum("interpolation", _BEZIER)] * point_count)
        points.foreach_set("handle_left_type", [_enum("handle_left_type", _FREE)] * point_count)
        points.foreach_set("handle_right_type", [_enum("handle_right_type", _FREE)] * point_count)


def read(action: Any) -> list[curves.Curve]:
    """The pose-bone F-curves of `action`'s first slot."""
    found = fcurves(action)
    out = []
    linear = _enum("interpolation", curves.LINEAR)
    for fcurve in found or ():
        parsed = curves.parse_path(fcurve.data_path)
        if parsed is None:
            continue
        points = fcurve.keyframe_points
        point_count = len(points)
        coords, left, right = (
            _get(points, name, point_count) for name in ("co", "handle_left", "handle_right")
        )
        modes = np.zeros(point_count, dtype=np.int32)
        points.foreach_get("interpolation", modes)
        interpolation = [curves.LINEAR if mode == linear else _BEZIER for mode in modes]
        out.append(curves.Curve(*parsed, fcurve.array_index, coords, left, right, interpolation))
    return out


def to_clip(
    owner: Any, action: Any, model: Model, slot: int, bind_local: curves.Floats | None = None
) -> Clip:
    """The clip `action` plays in `slot` of `owner`'s model (`stored.model(owner)`), its
    locations against `bind_local` (default the model's bind offsets).

    Channels and tracks the Action does not reach come from the model's own clip in `slot`."""
    native = next((clip for clip in model.clips if clip.slot == slot), None)
    joints = {
        bone.name: int(bone[stored.JOINT]) for bone in owner.data.bones if stored.JOINT in bone
    }
    return curves.to_clip(
        read(action),
        joints,
        model.rig.bind_local if bind_local is None else bind_local,
        int(action.get(stored.LOOP, 0)),
        float(action.get(stored.LOOP_START, 0.0)),
        None if native is None else native.source,
        None if native is None else native.joint_tracks,
    )


def play(owner: Any, action: Any) -> None:
    """Show `action` on `owner` from the bind pose, the scene's range set to its keys.

    Blender keeps a channel the Action does not key where the last one left it; the engine
    plays it at bind, hence the reset."""
    for bone in owner.pose.bones:
        bone.location = (0.0, 0.0, 0.0)
        bone.rotation_euler = (0.0, 0.0, 0.0)
        bone.scale = (1.0, 1.0, 1.0)
    data = owner.animation_data or owner.animation_data_create()
    data.action = action
    bpy_action: Any = action
    if slotted(action) and bpy_action.slots and data.action_slot != bpy_action.slots[0]:
        data.action_slot = bpy_action.slots[0]
    scene: Any = bpy.context.scene
    scene.frame_start = 0
    scene.frame_end = max(1, round(action.frame_range[1]))


def _get(points: Any, name: str, point_count: int) -> curves.Floats:
    flat = np.zeros(2 * point_count, dtype=np.float32)
    points.foreach_get(name, flat)
    out: curves.Floats = flat.astype(np.float64).reshape(point_count, 2)
    return out


def _channelbag(action: Any) -> Any:
    bpy_action: Any = action
    return bpy_action.layers[0].strips[0].channelbag(bpy_action.slots[0])


def _enum(prop: str, name: str) -> int:
    rna: Any = bpy.types.Keyframe.bl_rna
    value: int = rna.properties[prop].enum_items[name].value
    return value
