# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu.files import Extracted
from mhfu_studio.harness.render import Shots
from mhfu_studio.harness.stats import compare_all, load_golden, measure
from mhfu_studio.map.core.atlas import Atlas
from mhfu_studio.map.core.edit import EditSession, Selection, compose
from mhfu_studio.map.core.scene import MapScene
from mhfu_studio.map.render.headless import Layers, tiles, views
from mhfu_studio.map.render.stage_mesh import HL_SELECTED
from mhfu_studio.map.render.viewport import EYE_HEIGHT, MapViewport, hunter
from mhfu_studio.shell.camera import Bounds, OrbitCamera

GOLDEN = Path(__file__).parent / "golden"
VIEWS = ("iso", "top", "hunter")
SIZE = (320, 200)


def coverage(img: np.ndarray, rgba: tuple[float, ...]) -> float:
    background = np.round(np.asarray(rgba[:3]) * 255)
    return float((np.abs(img[:, :, :3].astype(int) - background).max(axis=2) > 12).mean())


def changed(before: np.ndarray, after: np.ndarray) -> float:
    return float((np.abs(before.astype(int) - after.astype(int)).max(axis=2) > 8).mean())


def matches(shots: Any, golden: Path) -> list[str]:
    stats = {
        name: measure(image, shots.clear, shots.renderer) for name, image in shots.images.items()
    }
    return [
        str(finding)
        for finding in compare_all(stats, load_golden(golden))
        if finding.level != "info"
    ]


def test_hunter():
    cam = OrbitCamera().frame(Bounds(np.zeros(3), np.array([1000.0, 300.0, 1000.0])))
    hunter(cam, (100.0, 50.0, 200.0), 0.0)
    assert np.allclose(cam.eye, (100.0, 50.0 + EYE_HEIGHT, 200.0))
    assert np.allclose(cam.forward, (0.0, 0.0, 1.0)) and cam.pitch == 0.0
    hunter(cam, (0.0, 0.0, 0.0), 90.0)
    assert np.allclose(cam.forward, (1.0, 0.0, 0.0), atol=1e-9)


def test_layers_change_pixels(gl_context: Any, scene: MapScene, synth: Any):
    arrivals = [(98, synth.EXITS[0])]
    with MapViewport(gl_context, SIZE, samples=0) as viewport:
        viewport.set_scene(scene, arrivals)
        assert viewport.clear_color()[:3] == tuple(channel / 255 for channel in synth.FOG[:3])
        viewport.camera.look("iso")
        viewport.draw()
        base = viewport.target.read()
        assert coverage(base, viewport.clear_color()) > 0.2
        for flip in ("show_mesh", "show_collision", "show_lattice", "show_bounds", "show_axes"):
            setattr(viewport, flip, not getattr(viewport, flip))
            viewport.draw()
            assert changed(base, viewport.target.read()) > 0, flip
            setattr(viewport, flip, not getattr(viewport, flip))
        assert viewport.mesh is not None
        viewport.mesh.hide_group((0, 0), True)
        viewport.draw()
        assert changed(base, viewport.target.read()) > 0.01
        viewport.mesh.hide_group((0, 0), False)
        for group in scene.terrain:
            viewport.mesh.highlight(
                group.key, range(group.vertex_count), HL_SELECTED, replace=False
            )
        viewport.draw()
        assert changed(base, viewport.target.read()) > 0.01
        viewport.mesh.clear_highlight()
        viewport.mesh.select_group((0, 1))
        viewport.draw()
        assert changed(base, viewport.target.read()) > 0.001
        viewport.mesh.select_group(None)
        viewport.draw()
        assert changed(base, viewport.target.read()) == 0
        assert [label.kind for label in viewport.labels()] == ["exit", "arrival", "sphere"]
        viewport.show_labels = False
        assert viewport.labels() == []
        assert viewport.stand_at_entry() and viewport.camera.pitch == 0.0
        assert np.allclose(viewport.camera.eye, (10.0, EYE_HEIGHT, 10.0))


def test_edits_reach_the_gpu(gl_context: Any, scene: MapScene, tmp_path: Path):
    from mhfu_studio.map.core.edit import EditSession, Selection, compose

    with MapViewport(gl_context, SIZE, samples=0) as viewport:
        viewport.set_scene(scene)
        viewport.camera.look("top")
        viewport.draw()
        base = viewport.target.read()
        sess = EditSession(scene, base_dir=tmp_path)
        sess.apply_now(Selection.object(scene, (0, 1), 1), compose(by=(0, 0, -900)))
        assert viewport.mesh is not None and viewport.collision is not None
        viewport.mesh.rebuild(sess.rebuilt)
        viewport.draw()
        assert changed(base, viewport.target.read()) > 0.001
        sess.import_texture(0, rgb=(255, 0, 0))
        viewport.mesh.reload_textures()
        viewport.draw()
        red = viewport.target.read()
        assert changed(base, red) > 0.1
        sess.collision_delete([(1, 0)])
        viewport.show_collision = True
        viewport.collision.rebuild()
        viewport.collision.select([(1, 1)])
        viewport.collision.hover((1, 2))
        viewport.collision.set_class("floor", False)
        viewport.draw()
        assert viewport.mesh.gl_texture(0) is not None and "StageMesh" in repr(viewport.mesh)


LAYERS = {
    "collision": Layers(collision=True, mesh=False, markers=False),
    "markers": Layers(mesh=False),
}
"""Layers also drawn alone: over the mesh their thin lines move too few pixels to be seen go."""
COVERAGE_ONLY = tuple(f"_{name}" for name in LAYERS)
"""Images checked on coverage alone across renderers: a translucent fill sits on one colour,
and a level's difference moves the whole fill to another histogram bin."""


def golden_shots(scene: MapScene, arrivals: Any, ctx: Any = None) -> Shots:
    """The synthetic golden: the section from each view, and each layer of `LAYERS` alone."""
    shots = views(scene, VIEWS, arrivals=arrivals, size=SIZE, ctx=ctx)
    images = dict(shots.images)
    for name, layers in LAYERS.items():
        alone = views(
            scene,
            ("iso", "top"),
            arrivals=arrivals,
            layers=layers,
            size=SIZE,
            ctx=ctx,
            label=lambda view, name=name: f"{view}_{name}",
        )
        images |= alone.images
    return Shots(images, shots.renderer, shots.clear)


def errors(shots: Shots, renderer: str | None = None) -> list[str]:
    """The golden's errors; with `renderer`, as statistics measured on another renderer."""
    stats = {
        name: measure(image, shots.clear, renderer or shots.renderer)
        for name, image in shots.images.items()
    }
    golden = load_golden(GOLDEN / "synthetic.json")
    return [
        f"{finding.where} {finding.code}"
        for finding in compare_all(stats, golden)
        if finding.level == "error"
        and not (finding.where.endswith(COVERAGE_ONLY) and finding.code in ("mean", "histogram"))
    ]


def test_synthetic_golden(gl_context: Any, scene: MapScene, synth: Any):
    assert errors(golden_shots(scene, [(98, synth.EXITS[0])], gl_context)) == []


def test_golden_sees_a_shift(gl_context: Any, game: Extracted, synth: Any):
    """Statistics alone, as on a renderer the golden was not written on, still fail a moved
    mesh, a missing overlay or a deleted collision triangle."""
    other = "another renderer"
    arrivals = [(98, synth.EXITS[0])]
    assert errors(golden_shots(synth.build(game), arrivals, gl_context), other) == []
    moved = synth.build(game)
    EditSession(moved).apply_now(Selection.group(moved, (0, 0)), compose(by=(500, 0, 0)))
    assert "iso cells" in errors(golden_shots(moved, arrivals, gl_context), other)
    bare = synth.build(game)
    bare.exits = []
    found = errors(golden_shots(bare, arrivals, gl_context), other)
    assert {"iso_markers cells", "top_markers cells"} <= set(found)
    holed = synth.build(game)
    EditSession(holed).collision_delete([(1, 0), (1, 1)])
    found = errors(golden_shots(holed, arrivals, gl_context), other)
    assert {"iso_collision cells", "top_collision cells"} <= set(found)


def test_tiles(gl_context: Any, game: Extracted, synth: Any):
    scenes = [(synth.build(game, stage), []) for stage in (synth.STAGE, synth.OTHER)]
    shots = tiles(scenes, "iso", layers=Layers(collision=True), size=(160, 100), ctx=gl_context)
    assert list(shots.images) == ["st139", "st098"] and shots.clear[:3] == (0.10, 0.11, 0.13)


@pytest.mark.parametrize("stage", [98, 139])
def test_shipped_golden(gl_context: Any, shipped: Extracted, stage: int):
    from mhfu_studio.map.core.scene import open_stage

    shots = views(
        open_stage(shipped, stage),
        VIEWS,
        arrivals=Atlas(shipped).arrivals(stage),
        size=SIZE,
        ctx=gl_context,
        label=lambda view: f"st{stage:03d}_{view}",
    )
    assert coverage(next(iter(shots.images.values())), shots.clear) > 0.5
    assert matches(shots, GOLDEN / f"st{stage:03d}.json") == []
