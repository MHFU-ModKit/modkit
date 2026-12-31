# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import numpy as np
import pytest
from mhfu_port import effects
from mhfu_port.games.frontier.monster import texture
from mhfu_port.manifest import EffectMesh, ManifestError
from mhfu_port.mesh import GLOW_BLEND, Part, rigid_group
from mhfu_port.model import EFFECT_MODEL, EFFECT_TEXTURES
from mhp_formats import Pac, Pmo, Tmh, pmo
from mhp_formats.psp.color import Color, from_rgba, to_rgba
from mhp_formats.psp.ge import Opcode
from mhp_formats.tmh import TmhImage
from PIL import Image

FLAT = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 0.0, 10.0)]
UPWARD = [(0.0, 1.0, 0.0)] * 3
CORNERS = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]


def part(positions=FLAT, normals=UPWARD, uvs=CORNERS, texture=0) -> Part:
    return Part(list(positions), list(normals), list(uvs), [], [(0, 1, 2)], [], texture)


def image(red: int) -> TmhImage:
    return texture(Image.new("RGBA", (16, 16), (red, 0, 0, 255)))


def host(meshes: int = 2) -> Pac:
    scale = (20.0, 20.0, 20.0)
    own = [pmo.Mesh([rigid_group(part(), scale)], [0]) for _ in range(meshes)]
    model = pmo.Pmo(own, [pmo.Material()], scale, 20.0)
    return Pac([b""] * EFFECT_MODEL + [model.to_bytes(), Tmh([image(1)]).to_bytes()])


def donated(*parts: Part, images: int = 1) -> effects.Effects:
    return effects.Effects({4: parts or [part()]}, [image(10 + index) for index in range(images)])


def built(placed: effects.Placed) -> tuple[Pmo, Tmh]:
    entries = placed.pac.entries
    return Pmo.from_bytes(entries[EFFECT_MODEL]), Tmh.from_bytes(entries[EFFECT_TEXTURES])


def test_nothing_asked_nothing_changed():
    given = Pac([b"abc"])
    assert effects.put(given, {}, None) == (given, {})


def test_slots():
    wanted = {"a": EffectMesh(4), "b": EffectMesh(4, slot=1), "c": EffectMesh(4)}
    assert effects.slots(wanted, 3) == {"a": 3, "b": 1, "c": 4}
    assert effects.slots({**wanted, "d": EffectMesh(4, slot=6)}, 3) == {
        "a": 7,
        "b": 1,
        "c": 8,
        "d": 6,
    }


def test_append():
    placed = effects.put(host(), {"ball": EffectMesh(4)}, donated())
    model, bank = built(placed)
    assert placed.slots == {"ball": 2} and len(model.meshes) == 3
    assert np.allclose(model.positions(2), FLAT, atol=0.01)
    assert model.triangles(2) == [(0, 1, 2)]
    assert model.material(2).texture == 1 and len(bank.images) == 2
    assert bank.images[1].decode()[0] == 10


def test_what_the_game_draws_bigger_is_made_smaller():
    drawn = {"ball": (4.0, 4.0, 1.0)}
    placed = effects.put(host(), {"ball": EffectMesh(4, size=2)}, donated(), drawn)
    want = np.array(FLAT) * (0.5, 0.5, 2.0)
    assert np.allclose(built(placed)[0].positions(2), want, atol=0.01)


def test_replace_and_fill_the_gap():
    wanted = {"ball": EffectMesh(4, slot=0), "far": EffectMesh(4, slot=4, glow=True)}
    model, bank = built(effects.put(host(), wanted, donated()))
    assert [len(mesh.groups) for mesh in model.meshes] == [1, 1, 0, 0, 1]
    assert model.meshes[4].blend == GLOW_BLEND != model.meshes[0].blend
    assert len(bank.images) == 2


def test_a_tint_is_the_materials():
    wanted = {"ball": EffectMesh(4), "blue": EffectMesh(4, tint="0A8CFF")}
    model, bank = built(effects.put(host(), wanted, donated()))
    assert [model.material(index).shadow for index in (2, 3)] == [0xFFFFFF, 0xFF8C0A]
    assert len(bank.images) == 2


def flying(shaded: bool, *parts: Part) -> tuple[Pmo, Tmh]:
    """An untinted mesh and one that flies in half its colours."""
    wanted = {"ball": EffectMesh(4), "dim": EffectMesh(4, tint="808080")}
    return built(effects.put(host(), wanted, donated(*parts), None, {"dim": shaded}))


def test_what_flies_has_its_tint_in_its_vertices():
    model, bank = flying(False)
    ball, dim = (model.meshes[index].groups[0].block.vertices for index in (2, 3))
    assert not ball.colors() and dim.colors() == [(0x80, 0x80, 0x80, 0xFF)] * 3
    assert model.material(3).shadow == 0xFFFFFF and len(bank.images) == 2


def test_vertices_that_have_colours_take_the_tint_too():
    given = part()
    given.colors = [(0xFF, 0xFF, 0xFF, 0), (100, 50, 0, 0xFF), (0, 0, 0, 0xFF)]
    model, bank = flying(True, given)
    shown = model.meshes[3].groups[0].block.vertices.colors()
    assert shown == [(0x80, 0x80, 0x80, 0), (50, 25, 0, 0xFF), (0, 0, 0, 0xFF)]
    assert len(bank.images) == 2


def test_what_is_shaded_as_it_flies_has_its_tint_in_its_texture():
    model, bank = flying(True)
    assert not model.meshes[3].groups[0].block.vertices.colors()
    assert [model.material(index).texture for index in (2, 3)] == [1, 2]
    assert [bank.images[index].decode()[0] for index in (1, 2)] == [10, 5]


@pytest.mark.parametrize("mode", [Color.ABGR8888, Color.ABGR4444])
def test_a_tint_of_a_texture_without_a_palette(mode):
    plain = TmhImage(int(mode), 1, 1, from_rgba(bytes((0xFF, 0xFF, 0xFF, 0x88)), mode))
    shown = effects._dyed(plain, "FF8800")
    assert to_rgba(shown.pixels, mode) == bytes((0xFF, 0x88, 0, 0x88))


def test_only_a_glowing_mesh_writes_no_depth():
    wanted = {"ball": EffectMesh(4), "fire": EffectMesh(4, glow=True)}
    model, _ = built(effects.put(host(), wanted, donated()))
    ball, fire = (model.meshes[index].groups[0].block.commands for index in (2, 3))
    masks = [at for at, command in enumerate(fire) if command.opcode == Opcode.ZWRITEDISABLE]
    prims = [at for at, command in enumerate(fire) if command.opcode == Opcode.PRIM]
    assert masks == [prims[0] - 1, prims[-1] + 1] and [fire[at].arg for at in masks] == [1, 0]
    assert [command for at, command in enumerate(fire) if at not in masks] == ball


def test_a_bigger_mesh_leaves_the_hosts_as_it_was():
    model, _ = built(effects.put(host(), {"ball": EffectMesh(4, size=30.0)}, donated()))
    assert model.scale == pytest.approx((300.03, 20.0, 300.03)) and model.clip >= 300
    assert np.allclose(model.positions(0), FLAT, atol=0.02)
    assert np.allclose(model.positions(2), np.array(FLAT) * 30, atol=0.02)


def test_texture_coordinates_past_the_range():
    wide = [(-1.5, 0.25), (3.5, 0.25), (0.0, 1.0)]
    model, _ = built(effects.put(host(), {"ball": EffectMesh(4)}, donated(part(uvs=wide))))
    mesh = model.meshes[2]
    shown = np.array(mesh.groups[0].block.vertices.uvs()) * mesh.uv_scale
    assert np.allclose(shown - wide, [(2.0, 0.0)] * 3, atol=0.001)


def test_a_shift_moves_the_texture():
    wide = [(-0.5, 0.25), (0.25, 0.25), (0.0, 1.0)]
    wanted = {"bolt": EffectMesh(4, shift=[0.0, 0.5])}
    model, _ = built(effects.put(host(), wanted, donated(part(uvs=wide))))
    mesh = model.meshes[2]
    shown = np.array(mesh.groups[0].block.vertices.uvs()) * mesh.uv_scale
    assert np.allclose(shown - wide, [(1.0, 0.5)] * 3, atol=0.001)


def test_two_textures():
    model, bank = built(
        effects.put(host(), {"ball": EffectMesh(4)}, donated(part(), part(texture=1), images=2))
    )
    assert [model.material(index).texture for index in (2, 3)] == [1, 2]
    assert len(bank.images) == 3


def test_colours_are_kept():
    faded = [(255, 255, 255, 0), (85, 85, 85, 255), (221, 238, 255, 255)]
    given = part(normals=[])
    given.colors = faded
    model, _ = built(effects.put(host(), {"ball": EffectMesh(4)}, donated(given)))
    vertices = model.meshes[2].groups[0].block.vertices
    assert vertices.colors() == faded and not vertices.normals()
    assert not model.meshes[2].lighting & 1


@pytest.mark.parametrize(
    ("given", "source", "donor", "why"),
    [
        (Pac([b""] * 7), 4, donated(), "the host's PAC has no effect model"),
        (host(), 4, None, "the donor has no effect model"),
        (host(), 5, donated(), "ball: the donor's effect model has no mesh 5"),
    ],
)
def test_refused(given, source, donor, why):
    with pytest.raises(ManifestError, match=why):
        effects.put(given, {"ball": EffectMesh(source)}, donor)


def test_a_donor_without_an_effect_model():
    assert effects.from_p3rd(Pac([b""] * 7)) is effects.from_p3rd(Pac([b"abc"])) is None
