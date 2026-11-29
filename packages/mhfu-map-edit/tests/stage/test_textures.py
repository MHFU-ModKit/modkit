# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

from mhfu.files import Extracted
from mhfu_map_edit import textures
from mhfu_map_edit.file import TEXTURES, StageFile
from mhp_formats.tmh import Tmh, TmhImage
from PIL import Image


def _images(data: bytes) -> list[TmhImage]:
    return Tmh.from_bytes(data).images


def test_rgb_keeps_alpha(stage_file: StageFile, assets: Path):
    texture_edit = textures.build(
        stage_file, [{"op": "texture", "slot": 0, "rgb": [255, 0, 255]}], assets
    )
    assert (
        len(texture_edit.data) == len(texture_edit.original)
        and texture_edit.applied == 1
        and not texture_edit.findings
    )
    before = _images(texture_edit.original)[0].decode()
    after = _images(texture_edit.data)[0].decode()
    assert after[3::4] == before[3::4]
    assert set(zip(after[0::4], after[1::4], after[2::4], strict=True)) == {(255, 0, 255)}
    assert _images(texture_edit.data)[1] == _images(texture_edit.original)[1]


def test_png_is_fitted(stage_file: StageFile, assets: Path):
    Image.new("RGBA", (4, 4), (10, 200, 30, 255)).save(assets / "green.png")
    texture_edit = textures.build(
        stage_file, [{"op": "texture", "slot": 1, "png": "green.png"}], assets
    )
    img = _images(texture_edit.data)[1]
    assert (img.width, img.height) == (32, 8)
    assert set(zip(*(img.decode()[channel::4] for channel in range(4)), strict=True)) == {
        (10, 200, 30, 255)
    }


def test_keep_palette(stage_file: StageFile, assets: Path):
    Image.new("RGBA", (16, 8), (3, 3, 250, 255)).save(assets / "blue.png")
    operation = {"op": "texture", "slot": 0, "png": "blue.png", "keep_palette": True}
    texture_edit = textures.build(stage_file, [operation], assets)
    old, new = _images(texture_edit.original)[0], _images(texture_edit.data)[0]
    assert new.clut == old.clut and new.pixels != old.pixels
    assert "palette kept" in texture_edit.log[0]


def test_from_another_stage(stage_file: StageFile, small_game: Extracted, assets: Path):
    texture_edit = textures.build(
        stage_file, [{"op": "texture", "slot": 0, "from": {"stage": 2, "slot": 0}}], assets
    )
    donor = _images(StageFile.read(small_game, 2).entry(TEXTURES))[0]
    assert _images(texture_edit.data)[0].decode() == donor.decode()
    lone = StageFile(1, stage_file.data)
    refused = textures.build(
        lone, [{"op": "texture", "slot": 0, "from": {"stage": 2, "slot": 0}}], assets
    )
    assert refused.findings[0].code == "refused" and refused.data == refused.original


def test_refusals(stage_file: StageFile, assets: Path):
    ops = [
        {"op": "texture", "slot": 5, "rgb": [1, 2, 3]},
        {"op": "texture", "slot": 0, "png": "none.png"},
        {"op": "texture", "slot": 1, "rgb": [1, 2, 3]},
        {"op": "move", "group": 0, "vertices": [0], "by": [1, 1, 1]},
    ]
    texture_edit = textures.build(stage_file, ops, assets)
    assert [(finding.code, finding.target) for finding in texture_edit.findings] == [
        ("refused", (1, 0)),
        ("refused", (1, 1)),
    ]
    assert texture_edit.applied == 1 and texture_edit.data != texture_edit.original
    assert textures.build(stage_file, ops[3:], assets).data == stage_file.entry(TEXTURES)


def test_usage(stage_file: StageFile):
    use = textures.usage(stage_file)
    assert use[0].groups == [(0, 0), (0, 2), (2, 0)] and use[1].groups == [(0, 1)]
    assert use[1].triangles == 3 * 2 * 3 + 1


def test_export(stage_file: StageFile, tmp_path: Path):
    paths = textures.export(stage_file, tmp_path / "out")
    assert [path.name for path in paths] == ["st001_tex00.png", "st001_tex01.png"]
    with Image.open(paths[1]) as image:
        assert image.size == (32, 8)
    assert len(textures.export(stage_file, tmp_path / "one", slot=1)) == 1


def test_verify(small_game: Extracted):
    verdict = textures.verify(small_game, [1, 2])
    assert (verdict.stages, verdict.images, verdict.exact, verdict.pixels, verdict.failed) == (
        2,
        4,
        4,
        4,
        [],
    )
