# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import math
import struct

import numpy as np
import pytest
from mhfu import hitzone, inject
from mhfu.files import Extracted, monster_pac
from mhfu_port import build, hit_tables, manifest, moves
from mhfu_port.brain import frontier_hits
from mhfu_port.brain.frontier import Client
from mhfu_port.cli import main
from mhfu_port.data import Data
from mhfu_port.games.frontier import LIBRARY, monster, unpacked
from mhfu_port.manifest import EffectMesh, ManifestError
from mhfu_port.mesh import GLOW_BLEND, GLOW_LIGHTING, PALETTE, rigid_group
from mhp_formats import Pac, Pmo, Tmh, fu, pmo
from mhp_formats.anim import Channel, Clip, Keyframe, Track
from mhp_formats.frontier import Anim, Fmod, WideChannel
from mhp_formats.skeleton import Bone, Skeleton
from mhp_formats.testing import fmod, fmod_mesh
from PIL import Image

HOST, TABLES = 1, "mhfemd.bin.decd.bin"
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
    """A host's PAC with a clip in slots 0, 1 and 5, and bytes after its last entry."""
    rig = Skeleton([Bone(parent=parent) for parent in parents], [0, 2])
    clip = host_clip()
    anim = fu.Anim([[clip, clip, None, None, None, clip]])
    return Pac([rig.to_bytes(), b"old", b"old", anim.to_bytes(), b"kept"], tail=b"tail")


@pytest.fixture
def given(folder, tmp_path):
    """The folders a build of the port reads, by variable."""
    extracted = tmp_path / "data_files"
    extracted.mkdir()
    (extracted / f"file_{monster_pac(HOST):05d}.bin").write_bytes(frame().to_bytes())
    return {"MHFU_DATA": extracted, "MHFZ_UNPACKED": tmp_path}


def built(given, host=None, glow="", **changes):
    if host is not None:
        (given["MHFU_DATA"] / f"file_{monster_pac(HOST):05d}.bin").write_bytes(host.to_bytes())
    port = manifest.loads(PORT if glow else PORT.replace("glow = [1]\nglow_enraged = true\n", ""))
    for name, value in changes.items():
        setattr(port, name, value)
    return build.build(port, Data.find(given))


def test_build(given):
    made = built(given)
    pac = Pac.from_bytes(made.pac)
    skeleton, model, bank, anim, kept = pac.entries
    assert kept == b"kept" and pac.tail == b"" and len(Skeleton.from_bytes(skeleton).bones) == 2
    (only,) = Pmo.from_bytes(model).meshes
    assert len(only.groups) == 2 and made.glow_mesh is None
    shown = Pmo.from_bytes(model)
    assert np.allclose(shown.positions(0), SQUARE, atol=0.01)
    assert shown.triangles(0) == [(0, 1, 2), (2, 1, 3)]
    assert [shown.material(index).texture for index in (0, 1)] == [0, 1]
    red, blue = Tmh.from_bytes(bank).images
    assert red.decode()[:4] == b"\xff\0\0\xff"
    assert (blue.width, blue.height, blue.decode()[3]) == (512, 32, 0)
    first, second, *rest, last = fu.Anim.from_bytes(anim).streams[0]
    assert first.tracks[0].channels[0].keyframes == [Keyframe(32, 0), Keyframe(48, 8)]
    assert second.tracks[0].channels[0].keyframes == [Keyframe(7, 0)] and last == second
    assert rest == [None] * 3
    assert (made.summary.clips, made.summary.placed, made.summary.streams) == (1, 3, (2,))
    assert made.layout.entries == {0: 0, 1: 1, 5: 5}
    assert made.notes == (
        "left out: stream 0 slot 2: keys of an unknown form",
        "left out: stream 0 slot 3: 1 tracks for 2 joints",
        "left out: stream 0 slot 4: keys before frame 0",
        "the host's clip: stream 0: slots 1, 5",
    )


def test_another_rig_gets_no_host_clips(given):
    made = built(given, frame(parents=(-1, 0, 1)))
    assert "never ends" in made.notes[-1] and not any("host's clip" in note for note in made.notes)
    anim = Pac.from_bytes(made.pac).entries[3]
    assert fu.Anim.from_bytes(anim).streams[0][1:] == [None] * 4


def test_the_layout_and_a_clip_without_a_build(given, folder):
    port, read = manifest.loads(PORT), monster.read(folder)
    host = build.host(port, Data.find(given))
    assert read.layout(port, host) == built(given).layout
    moveset = read.moveset(port.build)
    assert list(moveset.clips) == [0] and moveset.record_of == {0: 0, 1: 1}
    own, hosts = (read.clip(port, host, number) for number in (0, 5))
    assert own == moveset.clips[0] and hosts.tracks == host_clip().tracks
    with pytest.raises(KeyError, match="no clip 2"):
        read.clip(port, host, 2)


def test_glow(given, folder):
    made = built(given, glow="yes")
    model = Pmo.from_bytes(Pac.from_bytes(made.pac).entries[1])
    body, glow = model.meshes
    assert made.glow_mesh == 1 and (body.lighting, body.blend) == (0, 0)
    assert (glow.lighting, glow.blend) == (GLOW_LIGHTING, GLOW_BLEND)
    assert [model.material(index).texture for index in (0, 1)] == [0, 1]
    with pytest.raises(ValueError, match=r"no mesh \[2\]"):
        monster.parts(monster.read(folder), [2])


def test_effect_meshes(given, folder):
    bare = monster.read(folder)
    assert bare.effects is None and monster.effect_parts(bare, [0]) == {}
    model, images = folder / "0004_90.bin.unpacked", folder / "0005_a0.bin.unpacked"
    model.mkdir()
    images.mkdir()
    loose = [fmod_mesh(SQUARE, STRIP, []), fmod_mesh(SQUARE, STRIP, [])]
    (model / "0001_00.jkr.bin").write_bytes(fmod(loose, [0], [0]))
    Image.new("RGB", (16, 16), (0, 255, 0)).save(images / "0001_00.png")
    for name in ("0004_90.bin", "0005_a0.bin"):
        (folder / name).write_bytes(b"")
    (only,) = monster.effect_parts(monster.read(folder), [1])[1]
    old = Pmo([pmo.Mesh([rigid_group(only, (20.0, 20.0, 20.0))], [0])], [pmo.Material()])
    host = Pac([*frame().entries, old.to_bytes(), Tmh([]).to_bytes()])
    made = built(given, host, effect_meshes={"ball": EffectMesh(1)})
    entries = Pac.from_bytes(made.pac).entries
    assert made.effect_slots == {"ball": 1}
    assert np.allclose(Pmo.from_bytes(entries[5]).positions(1), SQUARE, atol=0.01)
    assert Tmh.from_bytes(entries[6]).images[0].decode()[:4] == b"\0\xff\0\xff"


def test_a_body_mesh_without_weights(folder):
    read = monster.read(folder)
    read.model = Fmod.from_bytes(fmod([fmod_mesh(SQUARE, STRIP, [])], [0], [0]))
    with pytest.raises(ValueError, match=r"meshes \[0\] ride no bone"):
        monster.parts(read)


def test_untextured(folder):
    read = monster.read(folder)
    mesh = fmod_mesh(SQUARE, STRIP, ROOT)
    read.model = Fmod.from_bytes(fmod([mesh], [None], [0]))
    with pytest.raises(ValueError, match="material 0, untextured"):
        monster.parts(read)


def test_broken_normals(folder):
    read = monster.read(folder)
    normals = read.model.root.child(0x2).children[0].child(0x80000)
    normals.data = struct.pack("<3f", math.nan, 0.0, 1.0) + normals.data[12:]
    assert monster.parts(read)[0].normals[:2] == [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def test_groups_fit_the_ge(folder):
    read = monster.read(folder)
    count = 3 * (PALETTE + 1)
    positions = [(float(index), float(index % 3), 0.0) for index in range(count)]
    strips = [(0, list(range(start, start + 3))) for start in range(0, count, 3)]
    weights = [[(vertex, 100.0)] for vertex in range(count)]
    read.model = Fmod.from_bytes(fmod([fmod_mesh(positions, strips, weights)], [0], [0]))
    groups = monster.parts(read)
    joints = [{joint for row in part.influences for joint, _ in row} for part in groups]
    assert max(map(len, joints)) <= PALETTE
    assert sorted(joint for group in joints for joint in group) == list(range(count))
    assert sum(len(part.triangles) for part in groups) == PALETTE + 1


def test_missing_folder(tmp_path):
    with pytest.raises(FileNotFoundError, match="ReFrontier"):
        monster.read(tmp_path)


def options(given):
    named = {"MHFU_DATA": "--data", "MHFZ_UNPACKED": "--frontier-unpacked"}
    named["MHFZ_DATA"] = "--frontier-data"
    return [text for env, path in given.items() for text in (named[env], str(path))]


def test_meshes_of_a_monster_without_a_port_or_mhfu(given, monkeypatch, capsys):
    monkeypatch.delenv("MHFU_DATA", raising=False)
    del given["MHFU_DATA"]
    arguments = ["meshes", "900", "--game", "frontier"]
    assert main([*arguments, *options(given)]) == 0
    assert "mesh 1: 2 triangles, textures [1]" in capsys.readouterr().out


@pytest.fixture
def port(tmp_path):
    path = tmp_path / "nine.toml"
    path.write_text(PORT)
    return path


@pytest.fixture
def hits(monkeypatch):
    """What the donor hits with, in place of the client's tables."""
    tables = hit_tables.AttackTables((b"\1" * 24,) * 6, frozenset(range(56)))
    host = hit_tables.Host(HOST, hitzone.SENTINEL, (b"g" * 72,), tables)
    grids = hit_tables.Brought((b"r" * 24,), (), (b"a" * 70, b"b" * 70))
    monkeypatch.setattr(hit_tables, "host_in", lambda game, species: host)
    monkeypatch.setattr(hitzone, "space", lambda game, species: None)
    monkeypatch.setattr(hitzone, "own_set", lambda space, overlay, species: None)
    monkeypatch.setattr(Extracted, "species_overlay", lambda game, species: None)
    monkeypatch.setattr(Client, "from_bytes", lambda raw: None)
    monkeypatch.setattr(frontier_hits, "carry", lambda port, *rest: (port, grids))
    monkeypatch.setattr(moves, "records", lambda game, species: frozenset({1}))
    monkeypatch.setattr(moves, "spawner", lambda game, species: 0x1234)


def injected(given, port, tmp_path):
    """The modules' folder on the stick of an `inject`."""
    (tmp_path / LIBRARY).write_bytes(b"")
    (tmp_path / TABLES).write_bytes(b"")
    stick, given = tmp_path / "stick", given | {"MHFZ_DATA": tmp_path}
    lib = stick / "mods" / "lib"
    places = ["--dir", str(stick / "inject"), "--lib", str(lib)]
    assert main(["inject", str(port), *places, *options(given)]) == 0
    return lib


def test_inject(given, port, hits, tmp_path, capsys):
    lib = injected(given, port, tmp_path)
    said = capsys.readouterr().out
    assert "left out: stream 0 slot 2: keys of an unknown form\n" in said
    assert "the host's clip: stream 0: slots 1, 5\n" in said
    assert inject.read_port_mod(lib.parent / "nine.lua") == (HOST, [])
    assert {path.name for path in lib.iterdir()} == {
        "mhfu_port.lua",
        "nine_clips.lua",
        "nine_hit.lua",
        "nine_moves.lua",
    }
    pac = Pac.from_bytes((tmp_path / "stick" / "inject" / "nine.bin").read_bytes())
    assert len(Pmo.from_bytes(pac.entries[1]).meshes) == 2
    text = (lib / "nine_moves.lua").read_text()
    assert "enraged = { hitzones = true, meshes = { 1 } }" in text and "attacks={{1,6}}" in text
    listed = (lib / "nine_clips.lua").read_text()
    assert "clip_00 = 0,  -- Frontier 0" in listed and "-- em900 by executor entry" in listed
    assert "block = {" in (lib / "nine_hit.lua").read_text()


def test_one_damage_grid_stays_in_rage(given, port, hits, tmp_path, monkeypatch):
    grid = hit_tables.Brought((b"r" * 24,), (), (b"a" * 70,))
    monkeypatch.setattr(frontier_hits, "carry", lambda port, *rest: (port, grid))
    text = (injected(given, port, tmp_path) / "nine_moves.lua").read_text()
    assert "enraged = { meshes = { 1 } }" in text


def test_the_last_step_of_an_unpacking_is_read(tmp_path):
    last = f"{TABLES}.again.bin"
    for name in ("mhfemd.bin", TABLES, last):
        (tmp_path / name).write_bytes(b"")
    assert unpacked(tmp_path, "mhfemd.bin", ".bin").name == last


@pytest.mark.parametrize(
    ("absent", "text"),
    [
        ("MHFZ_DATA", "no Frontier client: pass its folder with --frontier-data or set MHFZ_DATA"),
        ("MHFZ_UNPACKED", "--frontier-unpacked or set MHFZ_UNPACKED"),
        (LIBRARY, f"has no {LIBRARY}"),
        ("em900.pac.unpacked", "no em900.pac in"),
        (TABLES, "no mhfemd.bin in"),
    ],
)
def test_a_missing_file_is_one_line_and_writes_nothing(
    given, port, hits, tmp_path, monkeypatch, capsys, absent, text
):
    given = given | {"MHFZ_DATA": tmp_path}
    for name in (LIBRARY, TABLES):
        (tmp_path / name).write_bytes(b"")
    if absent in given:
        monkeypatch.delenv(absent, raising=False)
        del given[absent]
    else:
        (tmp_path / absent).rename(tmp_path / "elsewhere")
    stick = tmp_path / "stick"
    places = ["--dir", str(stick / "inject"), "--lib", str(stick / "mods" / "lib")]
    assert main(["inject", str(port), *places, *options(given)]) == 1
    said = capsys.readouterr().err
    assert text in said and said.count("\n") == 1 and not stick.exists()


def test_a_missing_folder_is_said_before_the_mod_in_the_way(
    given, port, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("MHFZ_DATA", raising=False)
    (tmp_path / LIBRARY).write_bytes(b"")
    mods = tmp_path / "mods"
    mods.mkdir()
    (mods / "nine.lua").write_text("-- written by hand\n")
    args = ["inject", str(port), "--lib", str(mods / "lib"), *options(given)]
    assert main(args) == 1 and "MHFZ_DATA" in capsys.readouterr().err
    assert main([*args, "--frontier-data", str(tmp_path)]) == 1
    assert "--no-mod" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("old", "new", "where"),
    [
        ("model = 900", "model = 900\nanim = 7", "source.anim"),
        ("[moves.bite]", "[clips.c]\nsource = 3\nslot = 4\n[moves.bite]", "clips.c"),
        ("[moves.bite]", "[clips.c]\nsource = 3\nturn = 90.0\n[moves.bite]", "clips.c"),
    ],
)
def test_a_port_file_cannot_say(old, new, where):
    manifest.loads(PORT.replace("[moves.bite]", "[clips.c]\nsource = 3\nslot = 3\n[moves.bite]"))
    with pytest.raises(ManifestError, match=where):
        manifest.loads(PORT.replace(old, new))
