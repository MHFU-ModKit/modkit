# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from mhfu_port import manifest
from mhfu_port.data import Data
from mhfu_port.layout import Layout
from mhfu_studio import cli
from mhfu_studio.harness import flags
from mhfu_studio.monster import inputs
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render import sheets
from mhfu_studio.monster.render.playback import travel_joints
from PIL import Image


def test_iou() -> None:
    left = np.zeros((4, 4), dtype=bool)
    right = left.copy()
    assert sheets.iou(left, right) == 1.0
    left[0, :2], right[0, 1:3] = True, True
    assert sheets.iou(left, right) == pytest.approx(1 / 3)


def test_sheet_pose_holds_the_fork(rig: Scene) -> None:
    fork = travel_joints(rig)[-1]
    for frame in (0, 20, 40):
        pose = sheets.sheet_pose(rig, rig.clip(1), frame, rise=50.0)
        assert np.allclose(pose.joints[fork, [0, 2]], 0.0, atol=1e-6)
        assert pose.joints[fork, 1] == pytest.approx(rig.pose(1, frame).joints[fork, 1] + 50.0)


def test_write_sheets(gl_context: Any, rig_bytes: bytes, tmp_path: Path) -> None:
    """A slot with a donor clip gets donor and port rows, one without the port's alone."""
    port, donor = Scene.from_bytes(rig_bytes, "rig"), Scene.from_bytes(rig_bytes, "rig")
    index = sheets.write_sheets(port, donor, Layout({1: 1}), tmp_path, ctx=gl_context)
    assert [(sheet.file, sheet.slot, sheet.donor) for sheet in index.sheets] == [
        ("001_clip_01.png", 1, 1),
        ("002_clip_02.png", 2, None),
    ]
    walk, strike = index.sheets
    assert len(walk.iou) == 2 * len(sheets.FRACTIONS) and walk.silhouette_iou == 1.0
    assert strike.silhouette_iou is None and sheets.read_index(tmp_path) == index
    home = tmp_path / sheets.FOLDER
    tall, short = (Image.open(home / sheet.file).size for sheet in index.sheets)
    assert tall[0] == short[0] and tall[1] > short[1], "four rows against two"


def test_refused_in_a_repository(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(flags.MOUNT_ENV, raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    args = ["render", "sheets", str(tmp_path / "port.toml"), "--out", str(tmp_path / "out")]
    assert cli.main(args) == 1
    assert "does not ignore it" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_zinogre_faces_as_its_donor(
    gl_context: Any, built: Callable[[str], bytes], games: Data, ports: Path, tmp_path: Path
) -> None:
    """The port plays a clip from its starting facing taken out; the donor row is turned to
    match, so a clip starting 120 degrees off forward agrees as an idle does."""
    port_manifest = manifest.load(ports / "zinogre.toml")
    pac = tmp_path / "zinogre.bin"
    pac.write_bytes(built("zinogre"))
    port = Scene.from_manifest(port_manifest, pac, "port", games)
    donor = Scene.from_manifest(port_manifest, side="source", data=games)
    port.clips = [port.clip("idle"), port.clip("stamp_right_claw")]
    placed = inputs.placed(port_manifest, games)
    index = sheets.write_sheets(port, donor, placed, tmp_path, ctx=gl_context)
    idle, stamp, severed = index.sheets
    assert (stamp.slot, stamp.donor) == (46, 200)
    assert min(idle.iou + stamp.iou) > 0.99
    assert severed.file == "001_idle_severed.png" and severed.severed and not severed.iou


def test_render_sheets(
    gl_context: Any,
    built: Callable[[str], bytes],
    games: Data,
    ports: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(flags.MOUNT_ENV, raising=False)
    pac = tmp_path / "brute_tigrex.bin"
    pac.write_bytes(built("brute_tigrex"))
    data = ["--data", str(games.mhfu.root), "--p3rd-data", str(games.p3rd.root)]
    args = [str(ports / "brute_tigrex.toml"), "--pac", str(pac), "--out", str(tmp_path), *data]
    assert cli.main(["render", "sheets", *args]) == 0
    out = capsys.readouterr().out
    assert "78 sheets of brute_tigrex.bin@" in out and "below" not in out
    assert len(list((tmp_path / sheets.FOLDER).glob("*.png"))) == 78
