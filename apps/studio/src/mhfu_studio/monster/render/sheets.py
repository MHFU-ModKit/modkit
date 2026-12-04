# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Donor and port side by side, one sheet per populated slot: what `studio render sheets` writes
and the render judge scores.

Both are drawn as the game plays the port. The build takes a clip's starting facing out of it
(`mhfu_port.travel.carry`) and YAW turns the monster from there, so the donor is turned by the
port's starting facing; travel is held by keeping the fork joint over the origin, height kept;
and a lifted slot (a derived jump) lifts the donor too. Read that way, donor and port agree
joint for joint, so what differs on a sheet is the build.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import moderngl
import numpy as np
import numpy.typing as npt
from mhfu.codec import from_json, to_json
from mhfu_live.scenario.run import ensure_out_dir
from mhfu_port import travel
from mhfu_port.layout import Layout
from mhfu_port.model import Clip
from mhfu_port.pose import IDLE
from PIL import Image, ImageDraw

from mhfu_studio.harness.render import Image8, contact_sheet, offscreen
from mhfu_studio.monster.core.pose import Pose
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.shell.camera import Bounds, OrbitCamera
from mhfu_studio.shell.target import SAMPLES, write_png

from .playback import Carry, pose_at, travel_joints, turn_of
from .shots import Options, configure
from .viewport import MonsterViewport

CELL = (320, 200)
"""One cell's size in pixels."""
FRACTIONS = (0.0, 0.25, 0.5, 0.75, 1.0)
"""The columns: shares of the clip's frames."""
VIEWS = ("side", "three")
"""The row blocks, each a camera view (`shell.camera.VIEWS`)."""
MASK_ALPHA = 128
"""The alpha a pixel of the mask pass needs to count as the monster's."""
FOLDER = "sheets"
"""The folder under the output directory the sheets go to."""
INDEX = "sheets.json"
"""The `Index` written beside the sheets."""
IOU_FLOOR = 0.95
"""The `silhouette_iou` below which a sheet warns: donor and port no longer agree in outline."""
HEADER = 34
"""Pixels of header text above the cells."""
FILL = 0.92
"""The share of a cell's half width or half height the framed box may reach."""

Mask = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Sheet:
    """One sheet written: the clip it shows and how far the donor's silhouette and the port's
    agree."""

    file: str
    """The PNG's name in `FOLDER`."""
    clip: str
    slot: int
    donor: int | None
    """The donor's MHP3rd clip id; None where the slot holds no donor clip."""
    frames: int
    loop: bool
    severed: bool = False
    iou: tuple[float, ...] = ()
    """Silhouette IoU of donor against port, per cell pair: each view, each column."""

    @property
    def silhouette_iou(self) -> float | None:
        """The lowest cell pair's IoU; None without a donor row."""
        return min(self.iou) if self.iou else None


@dataclass(frozen=True)
class Index:
    """`INDEX`: the sheets of one build."""

    port: str
    build: str
    sheets: list[Sheet] = field(default_factory=list)


@dataclass(frozen=True)
class _Row:
    """One monster on a sheet: its clip, posed per column."""

    side: str
    scene: Scene
    poses: list[Pose]


def write_sheets(
    port: Scene,
    donor: Scene,
    placed: Layout,
    out: Path,
    *,
    samples: int = SAMPLES,
    ctx: moderngl.Context | None = None,
) -> Index:
    """A sheet per populated slot of `port` (a built port, named by its manifest), its donor
    clip from `donor` where `placed` puts one, and the severed idle; PNGs and `INDEX` into `out`'s
    `FOLDER`, refused when a git work tree does not ignore it."""
    out = folder(out)
    build = port.build_id or port.name
    sheets: list[Sheet] = []
    with (
        offscreen(lambda context: MonsterViewport(context, CELL, samples), ctx) as donor_view,
        offscreen(
            lambda context: MonsterViewport(context, CELL, samples), donor_view.ctx
        ) as port_view,
    ):
        _bind(donor_view, donor)
        _bind(port_view, port)
        views = {"donor": donor_view, "port": port_view}
        for clip in port.clips:
            frames = _columns(clip)
            source = placed.entries.get(clip.slot)
            rows = [_Row("port", port, [sheet_pose(port, clip, frame) for frame in frames])]
            if source is not None:
                rows.insert(0, _donor_row(port, donor, placed, clip, source, frames))
            name = f"{clip.slot:03d}_{clip.name}.png"
            image, iou = _sheet(rows, views, frames)
            title = f"{clip.name}  slot {clip.slot}  donor clip {'-' if source is None else source}"
            sheets.append(
                Sheet(name, clip.name, clip.slot, source, clip.frames, clip.loop, iou=iou)
            )
            write_png(out / name, _headed(image, port.name, build, title, clip))
        severed = _severed(port, port_view, out, build)
        if severed is not None:
            sheets.append(severed)
    index = Index(port.name, build, sheets)
    (out / INDEX).write_text(to_json(index), encoding="utf-8")
    return index


def folder(out: Path) -> Path:
    """`out`'s `FOLDER`, made; ValueError when a git work tree does not ignore it."""
    return ensure_out_dir(out / FOLDER)


def read_index(out: Path) -> Index:
    """The `Index` `write_sheets` wrote under `out`; ValueError when it does not load."""
    problems: list[str] = []
    path = out / FOLDER / INDEX
    index = from_json(Index, path.read_text(encoding="utf-8"), str(path), problems)
    if index is None:
        raise ValueError("; ".join(problems))
    return index


def sheet_pose(scene: Scene, clip: Clip, frame: float, yaw: float = 0.0, rise: float = 0.0) -> Pose:
    """`pose_at` turned `yaw` radians the way YAW grows, its fork joint held over the origin and
    raised `rise`."""
    turned = pose_at(scene, clip, frame, carry=Carry(yaw))
    fork_x, _, fork_z = turned.joints[travel_joints(scene)[-1]]
    shift = np.eye(4)
    shift[:3, 3] = (-fork_x, rise, -fork_z)
    return Pose(scene.rig, turned.frame, shift @ turned.world, turned.slot)


def iou(first: Mask, second: Mask) -> float:
    """Intersection over union of two masks; 1.0 when both are empty."""
    union = int(np.logical_or(first, second).sum())
    return 1.0 if union == 0 else int(np.logical_and(first, second).sum()) / union


def _bind(viewport: MonsterViewport, scene: Scene) -> None:
    viewport.set_scene(scene, frame_camera=False, posed=False)
    configure(viewport, Options(bones=False))


def _columns(clip: Clip) -> list[int]:
    return [round(clip.frames * share) for share in FRACTIONS]


def _donor_row(
    port: Scene, donor: Scene, placed: Layout, clip: Clip, source: int, frames: Sequence[int]
) -> _Row:
    """The donor's clip `source` as slot `clip.slot` plays it: from its cut's start, turned by
    the port's starting facing, lifted as the slot is."""
    start = placed.cuts.get(clip.slot, (0, 0))[0]
    lift = placed.lifts.get(clip.slot, ())
    turn = turn_of(port, clip)
    yaw = 0.0 if turn is None else -turn.keys[0] / travel.TURN * math.tau
    played = donor.clip(source)
    poses = [
        sheet_pose(
            donor, played, start + frame, yaw, lift[min(frame, len(lift) - 1)] if lift else 0.0
        )
        for frame in frames
    ]
    return _Row("donor", donor, poses)


def _sheet(
    rows: Sequence[_Row], views: dict[str, MonsterViewport], frames: Sequence[int]
) -> tuple[Image8, tuple[float, ...]]:
    """The cells, row block per view, a row per monster, a column per frame; the IoU of each
    donor cell against the port's below it."""
    points = np.concatenate([pose.skin(row.scene.merged) for row in rows for pose in row.poses])
    cells: dict[tuple[str, str, int], tuple[Image8, Mask]] = {}
    for view in VIEWS:
        for row in rows:
            viewport = views[row.side]
            mesh = viewport.mesh
            assert mesh is not None
            _fit(viewport.camera, points, view)
            for column, pose in enumerate(row.poses):
                mesh.set_pose(pose)
                cells[row.side, view, column] = _draw(viewport)
    tiles, labels, scores = [], [], []
    for view in VIEWS:
        for row in rows:
            for column, frame in enumerate(frames):
                tiles.append(cells[row.side, view, column][0])
                labels.append(f"{row.side} {view} f{frame}")
        if len(rows) == 2:
            scores += [
                iou(cells["donor", view, column][1], cells["port", view, column][1])
                for column in range(len(frames))
            ]
    return contact_sheet(tiles, labels, columns=len(frames)), tuple(scores)


def _fit(camera: OrbitCamera, points: npt.NDArray[np.float64], view: str) -> None:
    """`view` of the box around `points`, dollied until the points reach FILL of the cell."""
    camera.frame(Bounds.from_points(points)).look(view)
    for _ in range(3):
        pixels = camera.project(points, CELL)
        reach = max(
            float(np.abs(pixels[:, 0] * 2.0 / CELL[0] - 1.0).max()),
            float(np.abs(pixels[:, 1] * 2.0 / CELL[1] - 1.0).max()),
        )
        camera.distance *= reach / FILL


def _draw(viewport: MonsterViewport) -> tuple[Image8, Mask]:
    """The cell as drawn, and the monster's mask from a pass with no ground on a clear of 0."""
    viewport.draw()
    image = viewport.target.read()
    background, ground = viewport.background, viewport.show_ground
    viewport.background, viewport.show_ground = (0.0, 0.0, 0.0, 0.0), False
    try:
        viewport.draw()
        mask = viewport.target.read()[:, :, 3] >= MASK_ALPHA
    finally:
        viewport.background, viewport.show_ground = background, ground
    return image, mask


def _severed(port: Scene, viewport: MonsterViewport, out: Path, build: str) -> Sheet | None:
    """The idle with the tail cut, port only; None without an idle or a tail tip."""
    if IDLE not in {clip.slot for clip in port.clips} or not port.tip_groups():
        return None
    clip = port.clip(IDLE)
    frames = _columns(clip)
    port.severed = True
    try:
        _bind(viewport, port)
        rows = [_Row("port", port, [sheet_pose(port, clip, frame) for frame in frames])]
        image, _ = _sheet(rows, {"port": viewport}, frames)
    finally:
        port.severed = False
    name = f"{clip.slot:03d}_{clip.name}_severed.png"
    title = f"{clip.name}  slot {clip.slot}  SEVERED: the tail is cut"
    write_png(out / name, _headed(image, port.name, build, title, clip))
    return Sheet(name, clip.name, clip.slot, None, clip.frames, clip.loop, severed=True)


def _headed(image: Image8, port: str, build: str, title: str, clip: Clip) -> Image8:
    """`image` under a header: port, build, the clip, its frames and loop."""
    loop = "loops" if clip.loop else "one-shot"
    lines = [f"{port}  {build}", f"{title}  {clip.frames} frames  {loop}"]
    height, width = image.shape[:2]
    sheet = Image.new("RGBA", (width, height + HEADER), (24, 26, 30, 255))
    sheet.paste(Image.fromarray(np.ascontiguousarray(image)), (0, HEADER))
    draw = ImageDraw.Draw(sheet)
    for number, line in enumerate(lines):
        draw.text((6, 4 + number * 14), line, fill=(235, 238, 245, 255))
    return np.asarray(sheet, dtype=np.uint8).copy()
