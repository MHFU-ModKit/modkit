# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What the Add panel adds, and where: a shape and its sizes, or a copy of the selection,
`pack`ed into a group's free primitives and those of the objects it replaces."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from mhfu_map_edit import shapes
from mhfu_map_edit.edit import OBJECT, EditError, Selection
from mhfu_map_edit.scene import Array, MeshGroup

if TYPE_CHECKING:
    from .workspace import MapWorkspace

COPY = "copy"
KINDS = (*shapes.SHAPES, COPY)
#: where it goes: the selection's bottom centre, the last click, or the typed point
PLACES = ("selection", "click", "typed")
UV_MODES = ("planar", "keep", "obj")
SOLIDS: tuple[bool | str | None, ...] = (None, "box", True)


class AddForm:
    """The Add panel's values; the workspace keeps them, so a panel can come and go."""

    def __init__(self, workspace: MapWorkspace) -> None:
        self.workspace = workspace
        #: indices into KINDS, PLACES, UV_MODES and SOLIDS
        self.shape = 0
        self.at_mode = 0
        self.uv_mode = 0
        self.solid = 1
        self.size = [400.0, 300.0, 400.0]
        self.radius = 200.0
        self.height = 400.0
        self.segments = 8
        self.rings = 6
        self.divisions = 1
        self.rotate = 0.0
        self.position = [0.0, 0.0, 0.0]
        #: the target group, an index into the scene's groups
        self.group = 0
        self.replace = True
        self.colour = True
        self.copy_scale = 1.0
        #: the last add's outcome
        self.message = ""

    @property
    def kind(self) -> str:
        return KINDS[self.shape]

    def placement(self) -> Array:
        """The selection's bottom centre, the last click, or the typed point."""
        workspace = self.workspace
        if self.at_mode == 0 and not workspace.selection.empty and workspace.scene is not None:
            low, high = workspace.selection.bounds(workspace.scene)
            return np.array([(low[0] + high[0]) / 2, low[1], (low[2] + high[2]) / 2], np.float64)
        if self.at_mode == 1 and workspace.tools.last_pick is not None:
            return np.asarray(workspace.tools.last_pick.point, np.float64)
        return np.asarray(self.position, np.float64)

    def shape_args(self, kind: str) -> dict[str, Any]:
        if kind == "box" or kind == "ramp":
            return {"size": tuple(self.size)}
        if kind == "plane":
            return {"size": (self.size[0], self.size[2]), "divisions": self.divisions}
        if kind == "cylinder":
            return {"radius": self.radius, "height": self.height, "segments": self.segments}
        if kind == "sphere":
            return {"radius": self.radius, "rings": self.rings, "segments": self.segments}
        return {}

    def target(self) -> MeshGroup | None:
        """The group it goes into."""
        scene = self.workspace.scene
        if scene is None or not scene.groups:
            return None
        return scene.groups[max(0, min(self.group, len(scene.groups) - 1))]

    def sacrifice(self) -> Selection | None:
        """The selected objects whose primitives the shape may take."""
        group, sel = self.target(), self.workspace.selection
        if group is None or not self.replace or self.kind == COPY or group.key not in sel.vertices:
            return None
        return sel

    def needs(self) -> int:
        """Triangles the shape or the copy has."""
        scene = self.workspace.scene
        if self.kind == COPY:
            return self.workspace.selection.face_count(scene) if scene is not None else 0
        return shapes.triangle_count(self.kind, **self.shape_args(self.kind))

    def capacity(self) -> tuple[int, int]:
        """Triangles that fit: with the sacrifice, and in free primitives alone."""
        group, sess = self.target(), self.workspace.session
        if group is None or sess is None:
            return 0, 0
        return sess.capacity(group.key, self.sacrifice()), sess.capacity(group.key, None)

    def add(self) -> Selection | None:
        """Writes the shape into the document's assets/ and packs it; the new object, or None
        with `message` saying why not."""
        workspace = self.workspace
        scene, sess, group = workspace.scene, workspace.session, self.target()
        if scene is None or sess is None or group is None:
            return None
        if sess.base_dir is None:
            self.message = "save the document first (File > Save): the shape goes into its assets/"
            return None
        kind, position = self.kind, tuple(self.placement())
        try:
            if kind in ("cylinder", "sphere"):
                vertices, triangles, uvs = shapes.make(
                    kind, position=position, **self.shape_args(kind)
                )
                stem = kind
            elif kind != COPY:
                vertices, triangles, uvs = shapes.make(
                    kind, position=position, rotate_y=self.rotate, **self.shape_args(kind)
                )
                stem = kind
            else:
                if workspace.selection.empty:
                    self.message = "nothing selected to copy"
                    return None
                key = next(iter(workspace.selection.vertices))
                ids = workspace.selection.vertices[key]
                vertices, triangles, uvs = shapes.from_group(
                    scene, key, ids, position=position, scale=self.copy_scale, rotate_y=self.rotate
                )
                stem = f"copy_g{key[1]}"
        except (KeyError, ValueError) as error:
            self.message = f"shape: {error}"
            return None
        name = shapes.next_asset_name(sess.base_dir, stem)
        shapes.write_obj(sess.base_dir / name, vertices, triangles, uvs, stem)
        try:
            new = sess.add_mesh(
                group.key,
                name,
                len(triangles),
                sacrifice=self.sacrifice(),
                uv=UV_MODES[self.uv_mode],
                colour=self._colour(),
                solid=SOLIDS[self.solid],
            )
        except EditError as error:
            self.message = f"refused: {error}"
            (sess.base_dir / name).unlink(missing_ok=True)
            return None
        self.message = f"added {Path(name).name} ({len(triangles)} triangles) into {group.label}"
        warnings = sess.warnings()
        if warnings:
            self.message += "   [!] " + warnings[0]
        workspace.after_commit(sess.ops[-1:])
        workspace.tools.kind = OBJECT
        workspace.tools.select(new)
        return new

    def _colour(self) -> list[int] | None:
        """The selection's mean vertex colour, when asked for and there is one."""
        workspace = self.workspace
        if not self.colour or workspace.selection.empty or workspace.scene is None:
            return None
        scene = workspace.scene
        cols = [
            colours[ids]
            for key, ids in workspace.selection.vertices.items()
            if (colours := scene.group(*key).colours) is not None
        ]
        return [int(x) for x in np.concatenate(cols).mean(0).round()] if cols else None
