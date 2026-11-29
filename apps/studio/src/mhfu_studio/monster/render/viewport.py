# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The monster viewport: the skinned animal, its bones, its volumes, and a host beside it.

It opens posed, never at bind (`mesh.default_pose`), and frames the posed extent, not the bind
box: a bind pose is a splayed T centred nowhere near the standing animal. The bind extent is
kept as the stable scale the ground and the joint size come from.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import moderngl
import numpy as np
from mhfu_port.manifest import Steer
from mhfu_port.model import Clip

from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.shell.camera import Bounds, Lens, Mat
from mhfu_studio.shell.lines import Lines, axes_geometry, bounds_geometry
from mhfu_studio.shell.target import RGBA, SAMPLES
from mhfu_studio.shell.viewport import Viewport, depth_write_off

from .ground import Ground, point_cloud_geometry
from .hitboxes import HitboxOverlay, Palette, Volume
from .mesh import SkinnedMesh, default_pose
from .playback import Carry, Playback, pose_at
from .skeleton import SkeletonOverlay

OVERLAYS: tuple[tuple[str, Palette], ...] = (("hitboxes", "part"), ("attacks", "set"))
#: low-chroma dark: a grey-brown monster and a saturated bone overlay both read on it
BACKGROUND: RGBA = (0.102, 0.110, 0.129, 1.0)


def scene_bounds(scene: Scene) -> Bounds:
    """The bind extent: the geometry, or the joints when there is none."""
    parts = [Bounds.from_points(group.positions) for group in scene.groups if group.vertex_count]
    return Bounds.union(*parts) if parts else Bounds.from_points(scene.rig.bind_joints)


def joint_size(bind: Bounds) -> float:
    return max(4.0, min(9.0, bind.radius / 160.0))


class Actor:
    """One posed monster: mesh, skeleton, its two volume overlays and its own transport.

    The port and the host reference pose through this one class, so the only difference on
    screen between them is the data."""

    def __init__(self, ctx: moderngl.Context, scene: Scene) -> None:
        self.ctx = ctx
        self.scene = scene
        self.bind_bounds = scene_bounds(scene)
        self.mesh = SkinnedMesh(ctx, scene)
        self.skeleton = SkeletonOverlay(ctx, scene)
        self.skeleton.joint_size = joint_size(self.bind_bounds)
        self.hitboxes: HitboxOverlay | None = None
        self.attacks: HitboxOverlay | None = None
        self.playback = Playback()
        #: the clip the mesh is deformed to; None is bind
        self.clip: Clip | None = None
        self.frame = 0.0
        self.strip_root = False
        #: an own move's turn instead of the clip's
        self.steer: Steer | None = None
        #: where the steps of a played sequence before this clip left the body
        self.carry: Carry | None = None

    def pose(self, clip: Clip | None, frame: float = 0.0) -> None:
        self.clip, self.frame = clip, float(frame)
        pose = pose_at(
            self.scene,
            clip,
            frame,
            strip_root=self.strip_root,
            steer=self.steer,
            speed=self.playback.speed,
            carry=self.carry,
        )
        self.mesh.set_pose(pose)  # bind included: the tail tip moves onto the tail
        self.skeleton.set_positions(pose.joints)
        for overlay in (self.hitboxes, self.attacks):
            if overlay is not None:
                overlay.set_pose(pose.world)
        if self.hitboxes is not None or self.attacks is not None:
            self.skeleton.set_driven(None if clip is None else clip.driven)

    def repose(self) -> None:
        self.pose(self.clip, self.frame)

    def play(self, clip: Clip | None, frame: float = 0.0) -> None:
        """Binds `clip` to the transport, posed at `frame`, where the clip normally starts."""
        self.carry = None
        self.playback.set_clip(clip)
        if clip is None:
            self.pose(None)
            return
        self.playback.seek(frame)
        self.pose(clip, self.playback.phase)

    def overlay(
        self, which: str, vols: Sequence[Volume] | None, palette: Palette
    ) -> HitboxOverlay | None:
        """Replaces the `hitboxes` or `attacks` overlay; empty clears it."""
        old = getattr(self, which)
        if old is not None:
            old.release()
        overlay = (
            HitboxOverlay(self.ctx, vols, self.scene.rig.joint_count, palette) if vols else None
        )
        setattr(self, which, overlay)
        if overlay is not None:
            self.repose()
        return overlay

    def tick(self, delta_time: float) -> bool:
        if self.clip is None:
            return False
        before = self.playback.phase
        self.playback.advance(delta_time)
        if self.playback.phase == before:
            return False
        self.pose(self.clip, self.playback.phase)
        return True

    @property
    def bounds(self) -> Bounds:
        return self.mesh.bounds if self.mesh.bounds.radius > 0 else self.bind_bounds

    def release(self) -> None:
        for layer in (self.mesh, self.skeleton, self.hitboxes, self.attacks):
            if layer is not None:
                layer.release()
        self.hitboxes = self.attacks = None


class Reference(Actor):
    """A second monster beside the port, along the flank axis: the host playing the action's
    own clip. Same rate as the port (the action's), each looping at its own end."""

    GAP = 0.45

    def __init__(self, ctx: moderngl.Context, scene: Scene, beside: Bounds, speed: float) -> None:
        super().__init__(ctx, scene)
        self.playback.speed = speed
        self.visible = True
        span = beside.radius + self.bind_bounds.radius
        self.offset = np.array([span * (1.0 + self.GAP), 0.0, 0.0])
        self.play(*default_pose(scene))

    @property
    def bounds(self) -> Bounds:
        base_bounds = super().bounds
        return Bounds(base_bounds.low + self.offset, base_bounds.high + self.offset)

    def model(self) -> Mat:
        matrix = np.eye(4)
        matrix[:3, 3] = self.offset
        return matrix


class MonsterViewport(Viewport):
    """Draws the port (`actor`), the host reference and the scene furniture; every `show_*`
    is a checkbox."""

    def __init__(
        self, ctx: moderngl.Context, size: tuple[int, int] = (1280, 800), samples: int = SAMPLES
    ) -> None:
        super().__init__(ctx, size, samples, Lens())
        self.background = BACKGROUND
        self.show_mesh = True
        self.show_skeleton = True
        self.show_hitboxes = False
        self.show_attacks = False
        #: volumes and bones live inside the animal: drawn through it by default
        self.hitboxes_xray = True
        self.skeleton_xray = True
        self.show_ground = True
        self.show_axes = False
        self.show_bounds = False
        self.show_points = False
        self.wireframe = False
        self.point_size = 2.0
        self.actor: Actor | None = None
        self.reference: Reference | None = None
        self.bind_bounds = Bounds.from_points(np.zeros((1, 3)))
        #: the host's own volumes for the reference, kept so a reference attached later gets
        #: them: the panels that set them and the one that attaches it run in either order
        self._ref_volumes: dict[str, list[Volume]] = {"hitboxes": [], "attacks": []}
        self._ground = Ground(ctx)
        self._axes = Lines(ctx)
        self._box = Lines(ctx)
        self._points = Lines(ctx, ctx.POINTS)

    # the port

    @property
    def scene(self) -> Scene | None:
        return None if self.actor is None else self.actor.scene

    @property
    def playback(self) -> Playback:
        if self.actor is None:
            raise RuntimeError("no scene in the viewport")
        return self.actor.playback

    @property
    def clip(self) -> Clip | None:
        return None if self.actor is None else self.actor.clip

    @property
    def frame(self) -> float:
        return 0.0 if self.actor is None else self.actor.frame

    @property
    def mesh(self) -> SkinnedMesh | None:
        return None if self.actor is None else self.actor.mesh

    @property
    def skeleton(self) -> SkeletonOverlay | None:
        return None if self.actor is None else self.actor.skeleton

    @property
    def hitboxes(self) -> HitboxOverlay | None:
        return None if self.actor is None else self.actor.hitboxes

    @property
    def attacks(self) -> HitboxOverlay | None:
        return None if self.actor is None else self.actor.attacks

    @property
    def strip_root(self) -> bool:
        return self.actor is not None and self.actor.strip_root

    @strip_root.setter
    def strip_root(self, enabled: bool) -> None:
        for actor in (self.actor, self.reference):
            if actor is not None:
                actor.strip_root = enabled
        self.repose()

    def set_scene(self, scene: Scene, *, frame_camera: bool = True, posed: bool = True) -> None:
        """Binds `scene`, posed on `default_pose` unless `posed` is False."""
        self._release_scene()
        self.actor = Actor(self.ctx, scene)
        self.bind_bounds = self.actor.bind_bounds
        self._ground.fit(self.bind_bounds)
        self._axes.set(*axes_geometry(self.bind_bounds.radius * 0.6))
        pts = [group.positions for group in scene.groups if group.vertex_count]
        cloud = np.concatenate(pts) if pts else scene.rig.bind_joints
        self._points.set(*point_cloud_geometry(cloud))
        if posed:
            self.actor.play(*default_pose(scene))
        else:
            self.actor.pose(None)
        if frame_camera:
            self.camera.frame(self.bounds()).look("three")

    def set_steer(self, steer: Steer | None) -> None:
        """The port turns as an own move's `steer` says, None as its clip does."""
        if self.actor is not None and self.actor.steer != steer:
            self.actor.steer = steer
            self.actor.repose()

    def set_carry(self, carry: Carry | None) -> None:
        """The port starts its clip where a played sequence's steps left it; the next clip played
        starts where clips start."""
        if self.actor is not None and self.actor.carry != carry:
            self.actor.carry = carry
            self.actor.repose()

    def set_pose(self, clip: Clip | None, frame: float = 0.0) -> None:
        if self.actor is not None:
            self.actor.pose(clip, frame)

    def repose(self) -> None:
        for actor in (self.actor, self.reference):
            if actor is not None:
                actor.repose()

    def play_clip(self, clip: Clip | None, frame: float = 0.0) -> None:
        """The port on `clip` at `frame`; the host beside restarts its clip there, in step."""
        if self.actor is not None:
            self.actor.play(clip, frame)
        if self.reference is not None:
            self.reference.play(self.reference.clip, frame)

    def restart(self) -> None:
        """Both animals back to frame 0."""
        for actor in (self.actor, self.reference):
            if actor is not None:
                actor.playback.rewind()
                actor.pose(actor.clip, 0.0)

    def play_pause(self) -> None:
        """The port's transport; a play from the end of a one-shot restarts both."""
        playback = self.playback
        if not playback.playing and playback.at_end:
            self.restart()
        playback.toggle()

    def tick(self, delta_time: float) -> bool:
        """Advances both transports `delta_time` real seconds; whether anything re-posed. The host
        advances whatever the port does: it is most worth watching when the port has no clip."""
        moved = False
        if self.reference is not None and self.actor is not None:
            playback, reference_playback = self.actor.playback, self.reference.playback
            reference_playback.speed, reference_playback.loop, reference_playback.playing = (
                playback.speed,
                playback.loop,
                playback.playing,
            )
            moved = self.reference.tick(delta_time)
        if self.actor is not None and self.actor.tick(delta_time):
            moved = True
        return moved

    # volumes

    def set_hitboxes(self, vols: Iterable[Volume]) -> HitboxOverlay | None:
        """The port's hurtboxes; returns the overlay, whose `orphans` must be shown."""
        return self._set("hitboxes", list(vols), "part")

    def set_attacks(self, vols: Iterable[Volume]) -> HitboxOverlay | None:
        return self._set("attacks", list(vols), "set")

    def _set(self, which: str, vols: list[Volume], palette: Palette) -> HitboxOverlay | None:
        if self.actor is None:
            return None
        overlay = self.actor.overlay(which, vols, palette)
        setattr(self, f"show_{which}", overlay is not None)
        return overlay

    def clear_hitboxes(self) -> None:
        self._clear("hitboxes")

    def clear_attacks(self) -> None:
        self._clear("attacks")

    def _clear(self, which: str) -> None:
        if self.actor is not None:
            self.actor.overlay(which, None, "part")
        setattr(self, f"show_{which}", False)
        self._ref_volumes[which] = []
        if self.reference is not None:
            self.reference.overlay(which, None, "part")

    def set_reference_hitboxes(self, vols: Iterable[Volume] | None) -> HitboxOverlay | None:
        """The host's own hurtboxes on the reference's rig, whatever the port authored."""
        return self._set_reference("hitboxes", vols, "part")

    def set_reference_attacks(self, vols: Iterable[Volume] | None) -> HitboxOverlay | None:
        return self._set_reference("attacks", vols, "set")

    def _set_reference(
        self, which: str, vols: Iterable[Volume] | None, palette: Palette
    ) -> HitboxOverlay | None:
        self._ref_volumes[which] = list(vols or [])
        if self.reference is None:
            return None
        overlay = self.reference.overlay(which, self._ref_volumes[which], palette)
        self.sync_focus(which)
        return overlay

    def sync_focus(self, which: str = "hitboxes") -> None:
        """The reference shows the same group filter and selection as the port: isolating a
        part on only one of the two animals is worse than not isolating."""
        own = getattr(self.actor, which, None)
        ref = getattr(self.reference, which, None)
        if own is None or ref is None:
            return
        ref.set_selected_group(own.selected_group)
        ref.set_visible(own.visible)

    # the host reference

    def set_reference(self, scene: Scene, *, frame_camera: bool = True) -> Reference:
        """A second monster beside this one; framed on the union so both are on screen."""
        self.clear_reference()
        speed = self.actor.playback.speed if self.actor is not None else Playback().speed
        self.reference = Reference(self.ctx, scene, self.bind_bounds, speed)
        self.reference.strip_root = self.strip_root
        self.reference.repose()
        for which, palette in OVERLAYS:
            if self._ref_volumes[which]:
                self._set_reference(which, self._ref_volumes[which], palette)
        if frame_camera:
            self.camera.frame(self.bounds())
        return self.reference

    def clear_reference(self, *, frame_camera: bool = False) -> None:
        if self.reference is not None:
            self.reference.release()
            self.reference = None
        if frame_camera:
            self.camera.frame(self.bounds())

    def play_reference_clip(self, clip: Clip | None, frame: float = 0.0) -> None:
        if self.reference is not None:
            self.reference.play(clip, frame)

    # selection

    def tag_joints(self, joints: Iterable[int]) -> None:
        if self.actor is not None:
            self.actor.mesh.tag_joints(joints)

    def select_joint(self, joint: int | None) -> None:
        if self.actor is not None:
            self.actor.skeleton.set_selected(joint)

    @property
    def selected_joint(self) -> int | None:
        return None if self.actor is None else self.actor.skeleton.selected

    # the frame

    def bounds(self) -> Bounds:
        """What is on screen now: the posed port, with the reference the union of both."""
        if self.actor is None:
            return self.bind_bounds
        own = self.actor.bounds
        if self.reference is None or not self.reference.visible:
            return own
        return Bounds.union(own, self.reference.bounds)

    def draw_scene(self, mvp: Mat) -> None:
        ctx, actor = self.ctx, self.actor
        ref = self.reference if self.reference is not None and self.reference.visible else None
        actors: list[tuple[Actor, Mat]] = [] if actor is None else [(actor, mvp)]
        if ref is not None:
            actors.append((ref, mvp @ ref.model()))
        if self.show_mesh:
            for act, matrix in actors:
                act.mesh.render(matrix, wireframe=self.wireframe)
        if self.show_skeleton:
            with _xray(ctx, self.skeleton_xray):
                for act, matrix in actors:
                    act.skeleton.render(matrix)
        if self.show_hitboxes or self.show_attacks:
            with _xray(ctx, self.hitboxes_xray):
                for which in ("hitboxes", "attacks"):
                    if getattr(self, f"show_{which}"):
                        for act, matrix in actors:
                            overlay = getattr(act, which)
                            if overlay is not None:
                                overlay.render(matrix)
        if self.show_points:
            self._points.point_size = self.point_size
            self._points.render(mvp)
        if self.show_bounds:
            self._box.set(*bounds_geometry(self.bounds()))
            self._box.render(mvp)
        if self.show_axes:
            self._axes.render(mvp)
        if self.show_ground:
            with depth_write_off(ctx):  # translucent: last, and writing no depth
                self._ground.render(mvp)

    def _release_scene(self) -> None:
        self.clear_reference()
        if self.actor is not None:
            self.actor.release()
            self.actor = None
        self._ref_volumes = {"hitboxes": [], "attacks": []}

    def release(self) -> None:
        self._release_scene()
        for layer in (self._ground, self._axes, self._box, self._points):
            layer.release()
        super().release()

    def __repr__(self) -> str:
        name = self.scene.name if self.scene is not None else "no scene"
        width, height = self.target.size
        return f"<MonsterViewport {name} {width}x{height} {self.camera!r}>"


class _xray:
    """Depth testing off inside, when `enabled`."""

    def __init__(self, ctx: moderngl.Context, enabled: bool) -> None:
        self.ctx, self.enabled = ctx, enabled

    def __enter__(self) -> None:
        if self.enabled:
            self.ctx.disable(self.ctx.DEPTH_TEST)

    def __exit__(self, *exc: object) -> None:
        if self.enabled:
            self.ctx.enable(self.ctx.DEPTH_TEST)
