# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from typing import get_args

import pytest
import rabbitizer
from mhfu import addresses
from mhfu.files import GAME_TASK
from mhfu_port import manifest, p3projectiles, projectiles
from mhfu_port.manifest import Impact, Look


def test_every_name_has_a_kind_of_the_game():
    assert set(projectiles.LOOKS) == {*get_args(Look)}
    assert set(projectiles.IMPACTS) == {*get_args(Impact)}


KINDS = """
schema = 2
[port]
name = "orbs"
host_species = 75
pac = "orbs.bin"
[source]
model = 1
[clips.a]
slot = 7
[effect_meshes.orb]
source = 1
[effect_meshes.ring]
source = 2
size = 0.5
[projectile_kinds.orb]
speed = 70.0
mesh = "orb"
look = "tumbling"
life = 56
height = 350.0
hover = 120.0
swing_frames = 30
[[projectile_kinds.orb.splash]]
mesh = "ring"
frames = 9
start = 0.5
end = 2.0
[[projectile_kinds.orb.splash]]
mesh = "orb"
[moves.throw]
clip = "a"
"""


def _throwing(*swings: float) -> manifest.Manifest:
    shots = "".join(
        f"[[moves.throw.projectile]]\nframe = 5\nbone = 3\nkind = 'orb'\nswing = {swing}\n"
        for swing in swings
    )
    return manifest.loads(KINDS + shots)


def _own(port_manifest: manifest.Manifest) -> bytes:
    return projectiles._own(port_manifest, "orb", {"orb": 7, "ring": 8})


def test_an_own_kinds_record():
    record, own = _own(_throwing(-600.0, 400.0)), addresses.OWN_PROJECTILE
    assert len(record) == own.size
    assert struct.unpack_from("<4B2H", record) == (0, 34, 17, 0, 56, 30)
    swings = struct.unpack_from("<4f", record, own.SWINGS)
    assert swings == pytest.approx((-62.8, 41.87, 0, 0), abs=0.01)
    assert struct.unpack_from("<2f", record, own.HEIGHT) == (350.0, 120.0)
    drawn = projectiles.drawn(_throwing())["orb"][0]
    splashes = struct.iter_unpack("<2H2f", record[own.SPLASHES :])
    assert [pytest.approx(each) for each in splashes] == [
        (8, 9, 0.5, 2.0),
        (7, 10, 0.0, drawn),
        (0, 0, 0.0, 0.0),
    ]


def test_a_swing_is_the_projectiles_variant():
    port_manifest = _throwing(400.0, 0.0, -600.0, 400.0)
    shots = port_manifest.moves["throw"].projectiles
    assert [projectiles.variant(port_manifest, shot) for shot in shots] == [5, 0, 4, 5]


def test_a_variant_reads_a_record_the_game_has(game):
    most = manifest.SPLASHES + manifest.SWINGS
    game_task = game.overlay(GAME_TASK)
    size = int(addresses.ATTACK_RECORD.size or 0)
    for place in projectiles.PLACES:
        for index in range(place.record + 1, place.record + most + 1):
            assert any(game_task.read(addresses.PROJECTILE_RECORDS + size * index, size))


def test_snow_ends_before_the_splinters(game):
    game_task = game.overlay(GAME_TASK)
    snow, none = (
        game_task.u32(addresses.PROJECTILE_IMPACT_CASES + 4 * projectiles.IMPACTS[name])
        for name in ("snow", "none")
    )
    code = [rabbitizer.Instruction(game_task.u32(at), at) for at in range(snow, none, 4)]
    text = [" ".join(one.disassemble().split()) for one in code]
    ours = text.index(f"addiu $v1, $zero, 0x{projectiles.IMPACTS['snow']:X}")
    assert code[ours + 1].getBranchVramGeneric() == none
    assert not any("func_9B73670" in line for line in text[:ours])  # noaddr: throws a splinter


def test_the_places_are_apart_from_the_games_kinds(game):
    game_task = game.overlay(GAME_TASK)
    records = [
        struct.unpack("<h", game_task.read(addresses.PROJECTILE_KIND_RECORD + 2 * kind, 2))[0]
        for kind in range(addresses.PROJECTILE_KIND_SPEED.count)
    ]
    for place in projectiles.PLACES:
        assert records[place.kind] == place.record and records.count(place.record) == 1
        pointer = addresses.PROJECTILE_SETS + 4 * place.set
        assert game_task.u32(pointer) == 0
    assert not any(game_task.read(addresses.PROJECTILE_RECORDS, addresses.ATTACK_RECORD.size))


def test_a_donors_flights(p3rd):
    flights = p3projectiles.read(p3rd)
    ball = flights["5,49"]
    assert ball.leaves() == pytest.approx(12.53, abs=0.01)
    assert ball.gravity < 0 and ball.volumes[0].shape == "sphere"
    assert flights["5,50"].status and not ball.status
    assert all(each.record.length and each.volumes for each in flights.values())


def test_a_donors_orbs(p3rd):
    orbs = {key: flight for key, flight in p3projectiles.read(p3rd).items() if key[:3] == "40,"}
    assert {key: (orb.swing, orb.yaw) for key, orb in orbs.items()} == {
        "40,2": (-600, 6372),
        "40,3": (-400, 364),
        "40,4": (-600, 62805),
        "40,5": (600, 60075),
        "40,6": (400, 546),
        "40,7": (600, 3641),
    }
    for orb in orbs.values():
        assert (orb.ahead, orb.rise, orb.gravity) == (70, -30, 0)
        assert (orb.height, orb.hover, orb.life, orb.swing_frames) == (350, 120, 56, 30)
        assert orb.record.power == 50 and [each.radius for each in orb.volumes] == [130]
