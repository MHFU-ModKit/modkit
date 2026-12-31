# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
import struct

import numpy as np
import pytest
from mhfu import hitzone, inject
from mhfu.files import monster_pac
from mhfu_port import frontier, frontier_port, hit_tables, verify
from mhfu_port.cli import main
from mhfu_port.manifest import EffectMesh
from mhfu_port.mesh import GLOW_BLEND, GLOW_LIGHTING, PALETTE, rigid_group
from mhp_formats import Pac, Pmo, Tmh, fu, pmo
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.frontier import Anim, Fmod, WideChannel
from mhp_formats.skeleton import Bone, Skeleton
from mhp_formats.testing import fmod, fmod_mesh
from PIL import Image

HOST = 1
PORT = """
schema = 2
[port]
name = "nine"
host_species = 1
pac = "nine.bin"
[source]
model = 900
game = "frontier"
[build]
glow = [1]
glow_enraged = true
[moves.bite]
anim = 0
attack = [{ id = 6, frame = 1 }]
"""
SQUARE = [(0.0, 0.0, 5.0), (10.0, 0.0, 5.0), (0.0, 20.0, 5.0), (10.0, 20.0, 5.0)]
STRIP = [(0, [0, 1, 2, 3])]
EARLY = (0.0, -3.0, 0.0, 0.0)
ROOT = [[(0, 100.0)]] * 4


def moved(form=0x22, keys=((2.0, 0.0, 0.0, 0.0), (3.0, 8.0, 0.0, 0.0)), tracks=2):
    channel = WideChannel(0x40, form=form, keys=list(keys))
    return Clip([Track([channel]), *(Track() for _ in range(tracks - 1))])


@pytest.fixture
def folder(tmp_path):
    """A monster as ReFrontier unpacks it: a body, and a second mesh wearing the other texture."""
    root = tmp_path / "em900.pac.unpacked"
    body, images = root / "0001_00.bin.unpacked", root / "0002_40.bin.unpacked"
    body.mkdir(parents=True)
    images.mkdir()
    meshes = [fmod_mesh(SQUARE, STRIP, ROOT, [0]), fmod_mesh(SQUARE, STRIP, ROOT, [1])]
    (body / "0001_00.jkr.bin").write_bytes(fmod(meshes, [1, 0], [1, 0]))
    bones = [Bone(parent=-1), Bone(parent=0, position=(0.0, 5.0, 0.0))]
    (body / "0002_40.jkr.bin").write_bytes(Skeleton(bones, [0]).to_bytes())
    for name in ("0001_00.bin", "0002_40.bin"):
        (root / name).write_bytes(b"")
    Image.new("RGB", (16, 16), (255, 0, 0)).save(images / "0001_00.png")
    Image.new("RGBA", (1024, 32), (0, 0, 255, 0)).save(images / "0002_10.png")
    streams = [[moved(), None, moved(0x11, [(1, 2)]), moved(tracks=1), moved(keys=[EARLY])]]
    (root / "0003_80.jkr.bin").write_bytes(Anim(streams).to_bytes())
    return root


def host_clip():
    return Clip([Track([Channel(0x40, [Keyframe(7, 0)])]), Track()])


def frame(parents=(-1, 0)):
    """A host's PAC with a clip in slots 0, 1 and 5."""
    rig = Skeleton([Bone(parent=parent) for parent in parents], [0, 2])
    clip = host_clip()
    anim = fu.Anim([[clip, clip, None, None, None, clip]])
    return Pac([rig.to_bytes(), b"old", b"old", anim.to_bytes(), b"kept"])


def test_convert(folder):
    converted = frontier.convert(frontier.read(folder), frame())
    skeleton, model, bank, anim, kept = converted.pac.entries
    assert kept == b"kept" and len(Skeleton.from_bytes(skeleton).bones) == 2
    (only,) = Pmo.from_bytes(model).meshes
    assert len(only.groups) == 2
    built = Pmo.from_bytes(model)
    assert np.allclose(built.positions(0), SQUARE, atol=0.01)
    assert built.triangles(0) == [(0, 1, 2), (2, 1, 3)]
    assert [built.material(index).texture for index in (0, 1)] == [0, 1]
    red, blue = Tmh.from_bytes(bank).images
    assert red.decode()[:4] == b"\xff\0\0\xff"
    assert (blue.width, blue.height, blue.decode()[3]) == (512, 32, 0)
    first, second, *rest, last = fu.Anim.from_bytes(anim).streams[0]
    assert first.tracks[0].channels[0].keyframes == [Keyframe(32, 0), Keyframe(48, 8)]
    assert second.tracks[0].channels[0].keyframes == [Keyframe(7, 0)] and last == second
    assert rest == [None] * 3 and converted.clips == 1
    assert converted.filled == ["stream 0: slots 1, 5"] and not converted.parks
    assert converted.left_out == [
        "stream 0 slot 2: keys of an unknown form",
        "stream 0 slot 3: 1 tracks for 2 joints",
        "stream 0 slot 4: keys before frame 0",
    ]


def test_another_rig_gets_no_host_clips(folder):
    converted = frontier.convert(frontier.read(folder), frame(parents=(-1, 0, 1)))
    assert converted.parks and not converted.filled
    assert fu.Anim.from_bytes(converted.pac.entries[3]).streams[0][1:] == [None] * 4


def test_glow(folder):
    monster = frontier.read(folder)
    built = Pmo.from_bytes(frontier.convert(monster, frame(), [1]).pac.entries[1])
    body, glow = built.meshes
    assert (body.lighting, body.blend) == (0, 0)
    assert (glow.lighting, glow.blend) == (GLOW_LIGHTING, GLOW_BLEND)
    assert [built.material(index).texture for index in (0, 1)] == [0, 1]
    with pytest.raises(ValueError, match=r"no mesh \[2\]"):
        frontier.parts(monster, [2])


def test_effect_meshes(folder):
    monster = frontier.read(folder)
    assert monster.effects is None and frontier.effect_parts(monster, [0]) == {}
    model, images = folder / "0004_90.bin.unpacked", folder / "0005_a0.bin.unpacked"
    model.mkdir()
    images.mkdir()
    loose = [fmod_mesh(SQUARE, STRIP, []), fmod_mesh(SQUARE, STRIP, [])]
    (model / "0001_00.jkr.bin").write_bytes(fmod(loose, [0], [0]))
    Image.new("RGB", (16, 16), (0, 255, 0)).save(images / "0001_00.png")
    for name in ("0004_90.bin", "0005_a0.bin"):
        (folder / name).write_bytes(b"")
    monster = frontier.read(folder)
    (only,) = frontier.effect_parts(monster, [1])[1]
    old = Pmo([pmo.Mesh([rigid_group(only, (20.0, 20.0, 20.0))], [0])], [pmo.Material()])
    host = Pac([*frame().entries, old.to_bytes(), Tmh([]).to_bytes()])
    converted = frontier.convert(monster, host, (), {"ball": EffectMesh(1)})
    assert converted.effect_slots == {"ball": 1}
    assert np.allclose(Pmo.from_bytes(converted.pac.entries[5]).positions(1), SQUARE, atol=0.01)
    assert Tmh.from_bytes(converted.pac.entries[6]).images[0].decode()[:4] == b"\0\xff\0\xff"


def test_a_body_mesh_without_weights(folder):
    monster = frontier.read(folder)
    monster.model = Fmod.from_bytes(fmod([fmod_mesh(SQUARE, STRIP, [])], [0], [0]))
    with pytest.raises(ValueError, match=r"meshes \[0\] ride no bone"):
        frontier.parts(monster)


def test_untextured(folder):
    monster = frontier.read(folder)
    mesh = fmod_mesh(SQUARE, STRIP, ROOT)
    monster.model = Fmod.from_bytes(fmod([mesh], [None], [0]))
    with pytest.raises(ValueError, match="material 0, untextured"):
        frontier.parts(monster)


def test_broken_normals(folder):
    monster = frontier.read(folder)
    normals = monster.model.root.child(0x2).children[0].child(0x80000)
    normals.data = struct.pack("<3f", math.nan, 0.0, 1.0) + normals.data[12:]
    assert frontier.parts(monster)[0].normals[:2] == [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def test_groups_fit_the_ge(folder):
    monster = frontier.read(folder)
    count = 3 * (PALETTE + 1)
    positions = [(float(index), float(index % 3), 0.0) for index in range(count)]
    strips = [(0, list(range(start, start + 3))) for start in range(0, count, 3)]
    weights = [[(vertex, 100.0)] for vertex in range(count)]
    monster.model = Fmod.from_bytes(fmod([fmod_mesh(positions, strips, weights)], [0], [0]))
    built = frontier.parts(monster)
    joints = [{joint for row in part.influences for joint, _ in row} for part in built]
    assert max(map(len, joints)) <= PALETTE
    assert sorted(joint for group in joints for joint in group) == list(range(count))
    assert sum(len(part.triangles) for part in built) == PALETTE + 1


def test_missing_folder(tmp_path):
    with pytest.raises(FileNotFoundError, match="ReFrontier"):
        frontier.read(tmp_path)


def test_command(folder, tmp_path, capsys):
    data = tmp_path / "data_files"
    data.mkdir()
    (data / f"file_{monster_pac(HOST):05d}.bin").write_bytes(frame().to_bytes())
    out = tmp_path / "out.bin"
    assert main(["frontier", str(folder)]) == 0
    assert "mesh 1: 2 triangles, textures [1]" in capsys.readouterr().out
    assert main(["frontier", str(folder), "-o", str(out)]) == 1
    arguments = ["frontier", str(folder), "--host", str(HOST), "--glow", "1", "-o", str(out)]
    assert main([*arguments, "--data", str(data)]) == 0
    shown = capsys.readouterr().out
    assert "left out: stream 0 slot 2" in shown and "1 clips" in shown
    assert "the host's clip: stream 0: slots 1, 5" in shown and "never ends" not in shown
    assert len(verify.Port(out.read_bytes()).model.meshes) == 2


def test_command_with_a_port(folder, tmp_path, monkeypatch):
    data, enemies, out = tmp_path / "data_files", tmp_path / "enemies", tmp_path / "out"
    for directory in (data, out):
        directory.mkdir()
    (data / f"file_{monster_pac(HOST):05d}.bin").write_bytes(frame().to_bytes())
    (tmp_path / "nine.toml").write_text(PORT)
    enemies.write_bytes(b"")
    (tmp_path / "client.dll").write_bytes(b"")
    tables = hit_tables.AttackTables((b"\1" * 24,) * 6, frozenset(range(56)))
    host = hit_tables.Host(HOST, hitzone.SENTINEL, (b"g" * 72,), tables)
    grids = hit_tables.Brought((b"r" * 24,), (), (b"a" * 70, b"b" * 70))
    replaced = {
        "hit_tables.host_in": lambda game, species: host,
        "hitzone.space": lambda game, species: None,
        "hitzone.own_set": lambda space, overlay, species: None,
        "Extracted.species_overlay": lambda game, species: None,
        "Client.from_bytes": lambda raw: None,
        "frontier_hits.carry": lambda port, *rest: (port, grids),
        "moves.records": lambda game, species: frozenset({1}),
        "moves.spawner": lambda game, species: 0x1234,
    }
    for name, answer in replaced.items():
        monkeypatch.setattr(f"{frontier_port.__name__}.{name}", answer)
    arguments = ["frontier", str(folder), "--port", str(tmp_path / "nine.toml")]
    arguments += ["--data", str(data), "-o", str(out / "nine.bin")]
    assert main(arguments) == 1, "the enemies are missing"
    arguments += ["--client", str(tmp_path / "client.dll"), "--enemies", str(enemies)]
    assert main([*arguments, "--glow", "1"]) == 1
    assert main(arguments) == 0
    assert inject.read_port_mod(out / "nine.lua") == (HOST, [])
    assert (out / "mhfu_port.lua").is_file()
    assert (
        len(Pmo.from_bytes(Pac.from_bytes((out / "nine.bin").read_bytes()).entries[1]).meshes) == 2
    )
    moves = (out / "nine_moves.lua").read_text()
    assert "enraged = { hitzones = true, meshes = { 1 } }" in moves and "attacks={{1,6}}" in moves
    assert "clip_00 = 0,  -- Frontier 0" in (out / "nine_clips.lua").read_text()
    assert "block = {" in (out / "nine_hit.lua").read_text()
