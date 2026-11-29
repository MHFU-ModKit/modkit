# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The section's visible mesh, textured and lit by its vertex colour.

One interleaved buffer for the section (position, UV, colour, group ordinal) and one index
batch per (texture slot, backdrop). The backdrop is a skybox pass: first, depth test off, so
it can never stand in front of the section. Slots whose image carries alpha are drawn last
with depth writes off. Per-group state is an R8 texture, the per-vertex highlight a small
dynamic buffer; neither touches the static geometry.
"""

from __future__ import annotations

from collections.abc import Iterable

import moderngl
import numpy as np
from mhfu_map_edit.scene import Array, Key, MapScene

from mhfu_studio.shell.camera import Bounds, Mat, gl_bytes
from mhfu_studio.shell.shaders import uniform

from .shaders import mesh_program

MODES = ("textured", "vertex colour", "texture only", "by group", "flat")
FLAG_HIDDEN, FLAG_BACKDROP, FLAG_SELECTED = 1, 2, 4
HL_NONE, HL_HOVER, HL_SELECTED = 0.0, 1.0, 2.0
FOCUS = (3, 97)
"""Percentiles of the near-field vertex cloud the camera frames: where the detail is."""
Batch = tuple[int | None, bool]
"""(texture slot, backdrop)."""
_STRIDE = 10


class StageMesh:
    def __init__(self, ctx: moderngl.Context, scene: MapScene) -> None:
        self.ctx = ctx
        self.scene = scene
        self.prog = mesh_program(ctx)
        self.mode = 0
        #: texture x vertex colour; 1.0 a plain modulate, the PSP's "double" would be 2.0
        self.gain = 1.0
        self.alpha = 1.0
        self.backdrop_alpha = 1.0
        self.alpha_cut = 0.5
        self.show_backdrop = True
        groups = [group for group in scene.groups if group.vertex_count]
        self._ordinal = {group.key: index for index, group in enumerate(groups)}
        self._range: dict[Key, tuple[int, int]] = {}
        cursor = 0
        for group in groups:
            self._range[group.key] = (cursor, cursor + group.vertex_count)
            cursor += group.vertex_count
        self.vertex_count = cursor
        cpu = np.zeros((max(cursor, 1), _STRIDE), np.float32)
        for group in groups:
            self._fill(cpu, group.key)
            low, high = self._range[group.key]
            cpu[low:high, 9] = float(self._ordinal[group.key])
        self._cpu = cpu
        self._static = ctx.buffer(cpu.tobytes())
        self._highlights = np.zeros(max(cursor, 1), np.float32)
        self._flags = ctx.buffer(self._highlights.tobytes(), dynamic=True)
        self._textures = _upload(ctx, scene)
        self._alpha_slots = _alpha_slots(scene)
        self._vaos: dict[Batch, moderngl.VertexArray] = {}
        self._ibos: dict[Batch, moderngl.Buffer] = {}
        self._build_batches()
        self._gflags = np.zeros(max(len(groups), 1), np.uint8)
        for group in groups:
            if group.backdrop:
                self._gflags[self._ordinal[group.key]] |= FLAG_BACKDROP
        self._gtex = ctx.texture((len(self._gflags), 1), 1, self._gflags.tobytes())
        self._gtex.filter = (ctx.NEAREST, ctx.NEAREST)
        self._gtex.repeat_x = self._gtex.repeat_y = False
        near = [group for group in groups if not group.backdrop] or groups
        zero = Bounds.from_points(np.zeros((1, 3)))
        self.bounds = (
            Bounds.union(*[Bounds.from_points(group.positions) for group in near]) if near else zero
        )
        self.full_bounds = (
            Bounds.union(*[Bounds.from_points(group.positions) for group in groups])
            if groups
            else self.bounds
        )
        if near:
            cloud = np.concatenate([group.positions for group in near])
            low, high = (np.percentile(cloud, percentile, axis=0) for percentile in FOCUS)
            self.focus = Bounds(low, high)
        else:
            self.focus = self.bounds

    def _fill(self, cpu: Array, key: Key) -> None:
        low, high = self._range[key]
        group = self.scene.group(*key)
        cpu[low:high, 0:3] = group.positions
        if group.uvs is not None:  # no v-flip: the bank is uploaded top row first, as the game's v
            cpu[low:high, 3:5] = group.uvs
        cpu[low:high, 5:9] = (
            1.0 if group.colours is None else group.colours.astype(np.float32) / 255.0
        )

    def _build_batches(self) -> None:
        self._release_batches()
        parts: dict[Batch, list[Array]] = {}
        for key, (face_start, _) in self._range.items():
            group = self.scene.group(*key)
            if group.face_count:
                parts.setdefault((group.texture, group.backdrop), []).append(
                    group.triangles.astype(np.int64) + face_start
                )
        for batch, prims in parts.items():
            ibo = self.ctx.buffer(np.concatenate(prims).astype("i4").tobytes())
            self._ibos[batch] = ibo
            self._vaos[batch] = self.ctx.vertex_array(
                self.prog,
                [
                    (self._static, "3f 2f 4f 1f", "in_pos", "in_uv", "in_color", "in_group"),
                    (self._flags, "1f", "in_flag"),
                ],
                ibo,
            )

    def _release_batches(self) -> None:
        for vao in self._vaos.values():
            vao.release()
        for ibo in self._ibos.values():
            ibo.release()
        self._vaos, self._ibos = {}, {}

    # per-group state

    def range_of(self, key: Key) -> tuple[int, int]:
        return self._range[key]

    def _set_gflag(self, key: Key, bit: int, enabled: bool) -> None:
        index = self._ordinal.get(key)
        if index is None:
            return
        flag_bits = int(self._gflags[index])
        flag_bits = (flag_bits | bit) if enabled else (flag_bits & ~bit & 0xFF)
        if flag_bits != self._gflags[index]:
            self._gflags[index] = flag_bits
            self._gtex.write(self._gflags.tobytes())

    def hide_group(self, key: Key, hidden: bool) -> None:
        self._set_gflag(key, FLAG_HIDDEN, hidden)

    def is_hidden(self, key: Key) -> bool:
        index = self._ordinal.get(key)
        return bool(index is not None and self._gflags[index] & FLAG_HIDDEN)

    def select_group(self, key: Key | None) -> None:
        """Tints one whole group, or none."""
        for other_key in self._ordinal:
            self._set_gflag(other_key, FLAG_SELECTED, other_key == key)

    # live edits

    def _upload(self, key: Key) -> None:
        low, high = self._range[key]
        self._static.write(self._cpu[low:high].tobytes(), offset=low * _STRIDE * 4)

    def update_positions(self, key: Key) -> None:
        """One group's positions from the scene, after a preview; a resized group waits for
        `rebuild`."""
        low, high = self._range[key]
        group = self.scene.group(*key)
        if group.vertex_count == high - low:
            self._cpu[low:high, 0:3] = group.positions
            self._upload(key)

    def update_group(self, key: Key) -> None:
        """Positions, UVs and colours: a `pack` may rewrite any of them."""
        low, high = self._range[key]
        if self.scene.group(*key).vertex_count == high - low:
            self._fill(self._cpu, key)
            self._upload(key)

    def sync(self, dirty: set[Key]) -> None:
        """Uploads every group in `dirty` (a session's) and clears it."""
        for key in list(dirty):
            if key in self._range:
                self.update_positions(key)
        dirty.clear()

    def rebuild(self, subs: Iterable[int]) -> None:
        """After a re-decode: those subs' groups whole, and the batches (a `pack` changes the
        faces, a `material` op the texture that draws them)."""
        subs = set(subs)
        for key in self._range:
            if key[0] in subs:
                self.update_group(key)
        self._build_batches()

    def reload_textures(self) -> None:
        for tex in self._textures.values():
            tex.release()
        self._textures = _upload(self.ctx, self.scene)
        self._alpha_slots = _alpha_slots(self.scene)
        self._build_batches()

    # per-vertex highlight

    def clear_highlight(self, kind: float | None = None) -> None:
        if kind is None:
            self._highlights[:] = HL_NONE
        else:
            self._highlights[self._highlights == kind] = HL_NONE
        self._flags.write(self._highlights.tobytes())

    def highlight(
        self, key: Key, vertices: Iterable[int], kind: float, *, replace: bool = True
    ) -> None:
        """Marks vertices of a group HL_HOVER or HL_SELECTED; a selection outranks a hover."""
        if replace:
            self._highlights[self._highlights == kind] = HL_NONE
        low, _ = self._range[key]
        ids = low + np.asarray(list(vertices), dtype=np.int64)
        if len(ids):
            cur = self._highlights[ids]
            self._highlights[ids] = np.maximum(cur, kind) if kind == HL_HOVER else kind
        self._flags.write(self._highlights.tobytes())

    # drawing

    def render(self, mvp: Mat, *, wireframe: bool = False) -> None:
        program, ctx = self.prog, self.ctx
        uniform(program, "u_mvp").write(gl_bytes(mvp))
        uniform(program, "u_mode").value = int(self.mode)
        uniform(program, "u_gain").value = float(self.gain)
        uniform(program, "u_alpha").value = float(self.alpha)
        uniform(program, "u_backdrop_alpha").value = (
            self.backdrop_alpha if self.show_backdrop else 0.0
        )
        uniform(program, "u_alpha_cut").value = float(self.alpha_cut)
        uniform(program, "u_n_groups").value = len(self._gflags)
        uniform(program, "u_tex").value = 0
        uniform(program, "u_group_flags").value = 1
        self._gtex.use(1)
        was = ctx.wireframe
        ctx.wireframe = wireframe
        try:
            keys = list(self._vaos)
            opaque = [key for key in keys if not key[1] and key[0] not in self._alpha_slots]
            blended = [key for key in keys if not key[1] and key[0] in self._alpha_slots]
            backdrop = [key for key in keys if key[1]] if self.show_backdrop else []
            if backdrop:
                ctx.disable(ctx.DEPTH_TEST)
                ctx.depth_mask = False  # type: ignore[attr-defined]  # not in the stubs
                for key in backdrop:
                    self._draw(key)
                ctx.depth_mask = True  # type: ignore[attr-defined]
                ctx.enable(ctx.DEPTH_TEST)
            for key in opaque:
                self._draw(key)
            if blended:
                ctx.depth_mask = False  # type: ignore[attr-defined]
                for key in blended:
                    self._draw(key)
                ctx.depth_mask = True  # type: ignore[attr-defined]
        finally:
            ctx.wireframe = was

    def _draw(self, batch: Batch) -> None:
        image = self._textures.get(batch[0]) if batch[0] is not None else None
        uniform(self.prog, "u_has_tex").value = int(image is not None)
        if image is not None:
            image.use(0)
        self._vaos[batch].render()

    def gl_texture(self, slot: int) -> moderngl.Texture | None:
        """The uploaded texture of a bank slot, for a thumbnail."""
        return self._textures.get(slot)

    def release(self) -> None:
        self._release_batches()
        for tex in self._textures.values():
            tex.release()
        for resource in (self._gtex, self._static, self._flags):
            resource.release()
        self._textures = {}

    def __repr__(self) -> str:
        vertex_count, batches = self.vertex_count, len(self._vaos)
        return f"<StageMesh st{self.scene.stage:03d}: {vertex_count} verts, {batches} batches>"


def _upload(ctx: moderngl.Context, scene: MapScene) -> dict[int, moderngl.Texture]:
    out = {}
    for texture in scene.textures:
        tex = ctx.texture(
            (texture.width, texture.height),
            4,
            np.ascontiguousarray(texture.rgba, np.uint8).tobytes(),
        )
        tex.build_mipmaps()
        tex.repeat_x = tex.repeat_y = True
        tex.anisotropy = 4.0
        out[texture.index] = tex
    return out


def _alpha_slots(scene: MapScene) -> set[int]:
    """Slots whose image has a transparent pixel."""
    return {texture.index for texture in scene.textures if (texture.rgba[:, :, 3] < 250).any()}
