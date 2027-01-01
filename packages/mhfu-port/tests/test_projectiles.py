# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from typing import get_args

import pytest
import rabbitizer
from mhfu import addresses, hitbox, hitzone
from mhfu.files import GAME_TASK
from mhfu.memory import Image
from mhfu_port import hit_tables, manifest, p3projectiles, projectiles
from mhfu_port.brain import records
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


def _own(port_manifest: manifest.Manifest, name: str = "orb") -> bytes:
    game_task = Image(bytes(0x20000), 0x09BF0000)  # noaddr: empty tables
    return projectiles._own(port_manifest, name, game_task, {"orb": 7, "ring": 8})


def test_an_own_kinds_record():
    record, own = _own(_throwing(-600.0, 400.0)), addresses.OWN_PROJECTILE
    assert len(record) == own.size
    assert struct.unpack_from("<4B4H", record) == (34, 17, 0, 0, 56, 0, 7, 30)
    assert struct.unpack_from("<5f", record, own.SPEED) == (70.0, 0, 0, 0, 0)
    swings = struct.unpack_from("<4f", record, own.SWINGS)
    assert swings == pytest.approx((-62.8, 41.87, 0, 0), abs=0.01)
    assert struct.unpack_from("<2f", record, own.HEIGHT) == (350.0, 120.0)
    drawn = projectiles.drawn(_throwing())["orb"][0]
    white = 0xFFFFFF
    assert [*struct.iter_unpack("<I4H", record[own.SPLASHES : own.TRAIL])] == [
        (white | 9 << 24, 8, 0x80, 0x200, 0),
        (white | 10 << 24, 7, 0, round(drawn * 0x100), 0),
        (0, 0, 0, 0, 0),
    ]
    assert struct.unpack_from("<I", record, own.TINT) == (white,)
    attack = hitbox.Attack(Image(record, 0), int(own.RECORD), 0)
    assert (attack.power, attack.kind) == (30, 2)
    walked = hitzone.walk_set(Image(record.ljust(256, b"\0"), 0), int(own.VOLUME))
    assert walked is not None and [(each.bone, each.radius) for each in walked.volumes] == [
        (126, 100.0)
    ]


def test_an_own_kinds_blow():
    port_manifest = _throwing()
    port_manifest.projectile_kinds["orb"].blow = manifest.Blow(
        "fire", "poison", 3, 15, 20, -45, True
    )
    attack = hitbox.Attack(Image(_own(port_manifest), 0), int(addresses.OWN_PROJECTILE.RECORD), 0)
    assert (attack.element, attack.status, attack.amount, attack.stun) == (5, 2, 3, 15)
    assert (attack.tag, attack.angle, attack.family, attack.deadly) == (20, -45, 0xC0, 0)


def test_a_blow_left_out_is_the_games(game):
    like = projectiles.RECORD_LIKE
    at = addresses.PROJECTILE_KIND_RECORD + 2 * like
    game_task, step = game.overlay(GAME_TASK), addresses.ATTACK_RECORD.step
    number = int.from_bytes(game_task.read(at, 2), "little")
    held = game_task.read(addresses.PROJECTILE_RECORDS + step * number, step)
    assert hit_tables.struck(held, manifest.Blow()) == held


TRAIL = """
[projectile_kinds.orb.trail]
mesh = {mesh}
every = 6
life = 11
start = 0.5
end = 2.0
tint = "0A8CFF"
opacity = 0.5
glow = {glow}
"""


@pytest.mark.parametrize(
    ("mesh", "glow", "packed"),
    [
        ('"ring"', "true", (8, 0x80, 0x200, 6, 11, 2, 0, 0, 1)),
        ("77", "false", (77, 0x80, 0x200, 6, 11, 1, 1, 0, 1)),
    ],
)
def test_a_trails_record(mesh, glow, packed):
    own = addresses.OWN_PROJECTILE
    record = _own(manifest.loads(KINDS + TRAIL.format(mesh=mesh, glow=glow)))
    assert len(record) == own.size
    assert struct.unpack("<I3H6B", record[own.TRAIL : own.TINT]) == (0x80FF8C0A, *packed)
    assert not any(_own(_throwing())[own.TRAIL : own.TINT])


def test_a_trail_of_a_mesh_the_game_draws_bigger():
    trail = TRAIL.format(mesh='"orb"', glow="false")
    record, factor = _own(manifest.loads(KINDS + trail)), projectiles.drawn(_throwing())["orb"][0]
    sizes = struct.unpack_from("<2H", record, addresses.OWN_PROJECTILE.TRAIL + 6)
    assert sizes == (round(0.5 * factor * 0x100), round(2 * factor * 0x100))


TINTED = "[effect_meshes.blue]\nsource = 1\ntint = '0A8CFF'\n"


def test_a_tint_is_red_first():
    tinted = manifest.loads(KINDS + TINTED)
    assert projectiles.tint(tinted, "blue") == 0xFF8C0A
    assert projectiles.tint(tinted, "ring") == projectiles.tint(tinted, None) == 0xFFFFFF


@pytest.mark.parametrize(
    ("kind", "shaded"), [("", False), ("life = 5", True), ("look = 'tumbling'", True)]
)
def test_what_flies_has_its_tint_in_itself(kind, shaded):
    text = f"[projectile_kinds.shot]\nspeed = 1.0\nradius = 9.0\nmesh = 'blue'\n{kind}\n"
    port = manifest.loads(KINDS + TINTED + text)
    assert projectiles.flying(port) == {"orb": True, "blue": shaded}
    assert projectiles.tint(port, "blue") == 0xFFFFFF


STRIKES = """
[projectile_kinds.bolt]
speed = 0.0
mesh = "ring"
fuse = 20
waits = 5
lasts = 5
turns = true
[[moves.throw.projectile]]
frame = 5
bone = 1
kind = "bolt"
strikes = [{ frame = 9, distance = 400.0, angle = -90.0 }, { frame = 12, distance = 1.4 }]
[[moves.throw.projectile]]
frame = 6
bone = 1
kind = "bolt"
strikes = [{ frame = 9, distance = 7.0 }]
"""


TREMOR = """
[projectile_kinds.quake]
speed = 0.0
power = 0
hits = "tremor"
fuse = 1
lasts = 5
[[moves.throw.projectile]]
frame = 5
bone = 1
kind = "quake"
strikes = [{ frame = 9, distance = 0.0 }]
"""


def test_a_tremor_shows_nothing():
    record, own = _own(manifest.loads(KINDS + TREMOR), "quake"), addresses.OWN_PROJECTILE
    assert struct.unpack_from("<H", record, own.SWING_FRAMES) == (0,)
    hit, struck = own.RECORD, addresses.ATTACK_RECORD
    assert struct.unpack_from("<B", record, hit + struck.POWER) == (0,)
    assert record[hit + struck.KIND] == 20


def test_a_strikes_record_and_its_patterns():
    port_manifest = manifest.loads(KINDS + STRIKES)
    record, own = _own(port_manifest, "bolt"), addresses.OWN_PROJECTILE
    fuse, turns, life, hits = struct.unpack_from("<2B2H", record, own.FUSE)
    assert (fuse, turns, hits, life) == (20, 1, 25, 29)
    assert struct.unpack_from("<4H", record, own.PATTERNS) == (own.step, own.step + 18, 0, 0)
    assert list(struct.iter_unpack("<3H", record[own.step :])) == [
        (9, 0xC000, 400),
        (12, 0, 1),
        (0xFFFF, 0, 0),
        (9, 0, 7),
        (0xFFFF, 0, 0),
    ]
    shots = port_manifest.moves["throw"].projectiles
    assert [projectiles.variant(port_manifest, shot) for shot in shots] == [4, 5]
    assert projectiles.places(port_manifest) == 3  # the orb, the bolt and its patterns
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("fuse = 20\nwaits = 5", "", "speed is over 0"),
        ("speed = 0.0", "speed = 1.0\nhover = 9.0", "not a strike's"),
        ('speed = 0.0\nmesh = "ring"', "speed = 0.0", "needs a mesh"),
        ("frame = 12", "frame = 8", "frames rise"),
        ("distance = 7.0", "distance = -7.0", "distance is 0 or more"),
        ("fuse = 20\nwaits = 5\nlasts", "life", "speed is over 0"),
        ('speed = 0.0\nmesh = "ring"\nfuse = 20\nwaits = 5', "speed = 9.0", "need a fuse"),
    ],
)
def test_a_strike_that_cannot_be_is_said(old, new, why):
    assert old in STRIKES
    with pytest.raises(manifest.ManifestError, match=why):
        manifest.loads(KINDS + STRIKES.replace(old, new))


def test_a_swing_is_the_projectiles_variant():
    port_manifest = _throwing(400.0, 0.0, -600.0, 400.0)
    shots = port_manifest.moves["throw"].projectiles
    assert [projectiles.variant(port_manifest, shot) for shot in shots] == [5, 0, 4, 5]


def test_a_variant_reads_a_record_the_game_has(game):
    game_task, record = game.overlay(GAME_TASK), addresses.ATTACK_RECORD
    for index in range(projectiles.PLACES * addresses.OWN_PROJECTILE_PARTS):
        at = addresses.PROJECTILE_RECORDS + record.step * (projectiles.RECORD + index)
        held = game_task.read(at, record.step)
        assert any(held) and held[record.VOLUME_SET] < addresses.PROJECTILE_SETS.count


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


def test_a_donors_flights(p3rd):
    flights = p3projectiles.read(p3rd)
    ball = flights["5,49"]
    assert ball.leaves() == pytest.approx(12.53, abs=0.01)
    assert ball.gravity < 0 and ball.volumes[0].shape == "sphere"
    thrown = {key: records.blow(flights[key].record) for key in ("5,49", "5,50", "40,2", "40,15")}
    assert thrown == {
        "5,49": manifest.Blow("ice", stun=15, guard=35, angle=0),
        "5,50": manifest.Blow(None, "paralysis", 3, 15, 20, 0),
        "40,2": manifest.Blow("thunder", stun=20, guard=30, angle=0),
        "40,15": manifest.Blow("thunder", stun=20, guard=30, angle=0),
    }
    assert (ball.effects, flights["5,13"].effects) == ((0,), (8, 9))
    assert all(each.record.length and each.volumes for each in flights.values())


def test_a_donors_tremors(p3rd):
    short, wind = (p3projectiles.read(p3rd)[key] for key in ("3,13", "3,0"))
    assert (short.fuse, short.record.start, short.record.length) == (1, 0, 10)
    assert (short.record.power, short.record.kind, wind.record.kind) == (0, 18, 6)
    assert [each.radius for each in short.volumes] == [600]
    assert wind.fuse == 7


def test_a_donors_orbs(p3rd):
    thunder = {key: flight for key, flight in p3projectiles.read(p3rd).items() if key[:3] == "40,"}
    strike = thunder.pop("40,15")
    orbs = thunder
    assert (strike.fuse, strike.ahead, strike.record.power) == (20, 0, 80)
    assert (strike.record.start, strike.record.length) == (50, 10)
    assert [each.radius for each in strike.volumes] == [200]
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
        assert orb.effects == (17,)
        assert orb.record.power == 50 and [each.radius for each in orb.volumes] == [130]
