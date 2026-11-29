# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `map push` and `map edit` commands over the small stage and a fake PPSSPP."""

import io
import json
from pathlib import Path

import pytest
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu_map_edit import live
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.testing import (
    OPS,
    PAC,
    offline,
    walk,
)
from mhfu_studio.cli import main


def test_push_command(
    ppsspp,
    stage_file: StageFile,
    small_game: Extracted,
    assets: Path,
    capsys,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_game, client, mem = ppsspp
    ops = assets / "st001.json"
    ops.write_text(json.dumps(OPS))
    base = ["map", "push", "--stage", "1", "--data", str(small_game.root)]
    port = ["--port", str(fake_game.fake.port)]
    pristine = mem.read(PAC, len(stage_file.data))
    assert main([*base, "--ops", str(ops), "--catch", "0", "--dry"]) == 0
    assert mem.read(PAC, len(stage_file.data)) == pristine and "runs" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(OPS)))
    assert main([*base, "--ops", "-", "--base", str(assets), *port, "--catch", "0"]) == 0
    out = capsys.readouterr().out
    undo = live.undo_path(1)
    assert "verified True" in out and f"undo in {undo}" in out and undo.is_file()
    prepared = live.prepare(stage_file, OPS, assets)
    assert all(piece.verify(mem, PAC) for piece in [*prepared.mesh, prepared.textures])
    assert walk(mem, stage_file) == offline(prepared.collision.plan)
    assert main([*base, *port, "--undo", str(undo)]) == 0
    assert walk(mem, stage_file) == walk(Image(pristine, PAC), stage_file)
    assert main([*base, *port, "--restore"]) == 0
    assert mem.read(PAC, len(stage_file.data)) == pristine
    assert main(base) == 1 and "--ops" in capsys.readouterr().err


def test_push_reads_stdin(small_game: Extracted, capsys, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("sys.stdin", io.StringIO('[{"op": "bogus"}]'))
    argv = ["map", "push", "--stage", "1", "--ops", "-", "--data", str(small_game.root), "--dry"]
    assert main(argv) == 1 and "stdin has errors" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin", io.StringIO("[{"))
    assert main(argv) == 1 and "stdin:" in capsys.readouterr().err


def test_edit_command(small_game: Extracted, assets: Path, capsys):
    ops = assets / "st001.json"
    ops.write_text(json.dumps(OPS))
    out = assets / "out"
    assert (
        main(
            [
                "map",
                "edit",
                "1",
                "--ops",
                str(ops),
                "--data",
                str(small_game.root),
                "--out",
                str(out),
            ]
        )
        == 0
    )
    names = sorted(path.name for path in out.iterdir())
    assert names == ["st001_collision.json", "st001_sub0.bin", "st001_sub1.bin"]
    assert "resident-safe" in capsys.readouterr().out
    ops.write_text(json.dumps([{"op": "add", "group": 0, "obj": "quad.obj"}]))
    assert main(["map", "edit", "1", "--ops", str(ops), "--data", str(small_game.root)]) == 1
    assert "retired-op" in capsys.readouterr().out
