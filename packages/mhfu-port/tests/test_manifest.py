# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import typing

import pytest
from mhfu import addresses, checkout, steering
from mhfu_port import behaviour, manifest, p3files
from mhfu_port.manifest import ManifestError, Swing
from mhfu_port.testing import manifest_head

PORTS = checkout.ports()

MINIMAL = manifest_head(name="x", model=100)

BODY = """
[port]
name = "x"
host_species = 75
pac = "x.bin"

[source]
model = 100
geo = 7

[build]
ground_lift = 1.5
animated = 46
skip_bones = []
drop_joints = [3, 4]

[clips.run]
slot = 6
frames = 100
loop = true
impact_frame = 62
turn = -66.5
label = "a \\"quoted\\" label\\nwith a newline"
labelled_build = "x.bin@0"

[clips.stop]
slot = 21

[moves.run]
main = 1
sub = 4
clip = "run"
claim = { main = [1, 0, 1], sub = 7 }

[moves.stop]
main = 0
sub = 3
clip = "stop"
latch = 2

[moves.raw]
main = 2
sub = 0
anim = 17
allow_unentered = true

[parts.head]
index = 1
hitzone_row = 2
severable = true

[[hurtbox]]
bone = 35
radius = 230
part = 0
hitzone_row = 6
shape = "capsule"
offset = [0, 0, 0]
to = [1.0, 2.0, 3.25]
flags = 0x101

[[hitzone]]
state = "normal"
rows = [[100, 255, 0, 0, 0, 0, 0, 0, 0, 0], [0,0,0,0,0,0,0,0,0,0], [0,0,0,0,0,0,0,0,0,0],
        [0,0,0,0,0,0,0,0,0,0], [0,0,0,0,0,0,0,0,0,0], [0,0,0,0,0,0,0,0,0,0],
        [0,0,0,0,0,0,0,0,0,1]]

[[hitbox]]
set = 2
bone = 127
radius = 600.0
offset = [-550.0, -50.0, 150.0]

[[attack]]
id = 6
power = 8
element = 0x10

[[effect]]
move = "run"
frame = 4
id = 42
bone = 33
"""

GRAPH = """
[behaviour.blocks.b1]
kind = "played_for"
at = [0, 0]
frames = 15
next = ["b2"]

[behaviour.blocks.b2]
kind = "distance"
at = [220, 0]
lo = 250
hi = 1000
next = ["b3"]

[behaviour.blocks.b3]
kind = "hunter_moving"
at = [440, 0]
way = "away"
next = ["b4"]

[behaviour.blocks.b4]
kind = "cooldown"
at = [660, 0]
frames = 30
next = ["b5"]

[behaviour.blocks.b5]
kind = "limit"
at = [880, 0]
times = 2
play = ["stop"]

[behaviour.blocks.b6]
kind = "host_state"
at = [0, 120]
mains = [1]
play = ["stop"]
label = "any run"

[behaviour.moves.run]
at = [0, 0]
during = ["b1"]
"""

FULL = "schema = 2\n" + BODY + GRAPH


def _with(extra: str) -> str:
    return MINIMAL + extra


MOVE = "[moves.m]\nmain = 1\nsub = 4\nanim = 17\n"
SEVER = "[parts.p]\nindex = 3\nseverable = true\n"
OWN = "[moves.o]\nanim = 46\n"
STAMP = (
    OWN
    + """carrier = [0, 2]
length = 90
start = 24
stop = 90
host_attacks = true
[[moves.o.attack]]
id = 6
frame = 56
end = 80
[moves.o.steer]
turn = "fixed"
angle = -90.0
frames = 20
walls = false
"""
)


def blk(block_id: str, kind: str, extra: str = "") -> str:
    return f"[behaviour.blocks.{block_id}]\nkind = '{kind}'\nat = [0, 0]\n{extra}"


BRAIN = "[brain]\ndonor = 23\nsplice = 'base_3'\nentry = 'base_12'\n"


def test_brain():
    text = BRAIN + "history = 1\n[brain.pairs]\n'2,3' = [1, 2]\n[brain.when]\nif_tired = false\n"
    port_manifest = manifest.loads(_with(text))
    assert port_manifest.brain is not None and port_manifest.brain.host_pair((2, 3)) == (1, 2)
    assert port_manifest.brain.host_pair((7, 0)) is None and port_manifest.brain.when == {
        "if_tired": False
    }
    assert manifest.loads(
        manifest.dumps(port_manifest)
    ) == port_manifest and "slot" not in manifest.dumps(port_manifest)


def test_brain_charge():
    port_manifest = manifest.loads(_with(BRAIN + "charge = true\n"))
    assert (
        port_manifest.brain is not None
        and port_manifest.brain.charge
        and "charge = true" in manifest.dumps(port_manifest)
    )
    assert not manifest.loads(_with(BRAIN)).brain.charge  # type: ignore[union-attr]
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


def test_brain_own_moves():
    own = "[moves.slam]\nanim = 40\n" + BRAIN
    text = own + "[brain.pairs]\n'7,13' = 'own'\n'7,14' = 'slam'\n'2,3' = [1, 2]\n"
    port_manifest = manifest.loads(_with(text))
    assert port_manifest.brain is not None and port_manifest.brain.target((7, 13)) == "p3_7_13"
    assert (
        port_manifest.brain.target((7, 14)) == "slam"
        and port_manifest.brain.host_pair((7, 14)) is None
    )
    assert (
        port_manifest.brain.target((2, 3)) == (1, 2)
        and manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    )
    with pytest.raises(manifest.ManifestError, match="no own move"):
        manifest.loads(_with(own + "[brain.pairs]\n'7,14' = 'bite'\n"))


SHOT = BRAIN + "[brain.projectiles.'5,49']\nkind = 15\n"


def test_brain_projectiles():
    port_manifest = manifest.loads(_with(SHOT + "yaw = -20\n"))
    assert port_manifest.brain is not None
    assert port_manifest.brain.projectiles == {"5,49": manifest.Shot(15, yaw=-20)}
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (SHOT.replace("5,49", "49"), "is class,kind"),
        (SHOT.replace("15", "256"), "kind is 0..255"),
        (SHOT + "bone = 0\n", "bone is 1..255"),
        (SHOT + "pitch = 91\n", "pitch is -90..90 degrees"),
        (SHOT + "mesh = 'ball'\n", "no effect_meshes.ball"),
        (
            SHOT + "[brain.projectiles.'5,50']\nkind = 15\nmesh = 'ball'\n"
            "[effect_meshes.ball]\nsource = 1\n",
            "it is one for the kind",
        ),
        (SHOT + "impact = 'snow'\n", "are an own kind's: leave out kind"),
        (
            SHOT.replace("kind = 15\n", "[[brain.projectiles.'5,49'.splash]]\nmesh = 'ring'\n"),
            "no effect_meshes.ring",
        ),
        (SHOT + "trail = {}\n", "are an own kind's: leave out kind"),
        (SHOT.replace("kind = 15", "trail = { mesh = 'ring' }"), "no effect_meshes.ring"),
        (SHOT.replace("kind = 15", "look = 'odd'"), "look"),
    ],
)
def test_brain_projectile_refused(text, why):
    with pytest.raises(manifest.ManifestError, match=why):
        manifest.loads(_with(text))


FLYING = "[projectile_kinds.ball]\nspeed = 90.0\nmesh = 'snow'\n"
SNOW = "[effect_meshes.snow]\nsource = 1\n"
SPLASH = "[[projectile_kinds.ball.splash]]\nmesh = 'snow'\n"
TRAIL = "[projectile_kinds.ball.trail]\n"
BLOW = "[projectile_kinds.ball.blow]\n"
THROW = (
    "[clips.a]\nslot = 7\n[moves.throw]\nclip = 'a'\n"
    "[[moves.throw.projectile]]\nframe = 5\nbone = 3\nkind = 'ball'\n"
)


def test_own_projectile_kinds():
    swinging = THROW + "swing = 9.5\n" + FLYING + "swing_frames = 30\n" + SPLASH + SNOW
    port_manifest = manifest.loads(_with(swinging))
    assert port_manifest.moves["throw"].projectiles[0].kind == "ball"
    assert manifest.swings(port_manifest, "ball") == [9.5]
    assert port_manifest.projectile_kinds["ball"].splashes == [manifest.Splash("snow")]
    assert port_manifest.projectile_kinds["ball"].impact == "none"
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (THROW, "no projectile_kinds.ball"),
        (FLYING, "no effect_meshes.snow"),
        (THROW + "mesh = 'snow'\n" + FLYING + SNOW, "the mesh of an own kind is said there"),
        (THROW + "variant = 1\n" + FLYING + SNOW, "variant is one of the game's"),
        (FLYING.replace("90.0", "0"), "speed is over 0"),
        (FLYING + "radius = 0\n", "radius is over 0"),
        (FLYING + "power = 256\n", "power is 0..255"),
        (FLYING + "lasts = 0\n", "lasts is 1..255"),
        (FLYING + "offset = [1.0]\n", "offset is x, y, z"),
        (FLYING + "life = -1\n", "life and swing_frames are 0 on"),
        (FLYING + "hover = -1\n", "height and hover are 0 or more"),
        (FLYING + SPLASH.replace("snow", "ring") + SNOW, "no effect_meshes.ring"),
        (SNOW + "tint = 'blue'\n", "tint is RRGGBB"),
        (SNOW + "tint = ''\n", "tint is RRGGBB"),
        (SNOW + "shift = [0.5]\n", "shift is u, v"),
        (FLYING + "hits = 'tremor'\n", "tremor has no power"),
        (FLYING + BLOW + "stun = 256\n", "amount, stun and guard are 0..255"),
        (FLYING + BLOW + "angle = 180\n", "angle is -128..127"),
        (FLYING + BLOW + "angle = -129\n", "angle is -128..127"),
        (FLYING + BLOW + "status = 'paralysis'\n", "the status needs an amount"),
        (FLYING + BLOW + "status = 'deadly_poison'\namount = 128\n", "amount is 0..127"),
        (FLYING + SNOW + TRAIL + "mesh = 'none'\n", "no effect_meshes.none"),
        (FLYING + SNOW + TRAIL + "mesh = 153\n", "mesh is 0..152"),
        (FLYING + SNOW + TRAIL + "every = 0\n", "every and life are 1..255"),
        (FLYING + SNOW + TRAIL + "every = 2\nlife = 17\n", "life is 16 at most"),
        (FLYING + SNOW + TRAIL + "end = 256.0\n", "under 256"),
        (FLYING + SNOW + TRAIL + "tint = 'red'\n", "tint is RRGGBB"),
        (FLYING + SNOW + TRAIL + "opacity = 0.0\n", "opacity is over 0"),
        (FLYING + "fuse = 9\n" + SNOW + TRAIL, "a strike has no trail"),
        (FLYING + SPLASH + "frames = 0\n" + SNOW, "frames is 1..255"),
        (FLYING + SPLASH + "end = -1\n" + SNOW, "start and end are 0 or more"),
        (FLYING + SPLASH * 4 + SNOW, "shows 3 splashes"),
        (THROW + "swing = 9\n" + FLYING + SNOW, "swing needs swing_frames"),
        (THROW.replace("'ball'", "15") + "swing = 9\n", "swing and strikes are an own kind's"),
        (
            FLYING + SNOW + FLYING.replace("ball", "two") + "look = 'tumbling'\n",
            "is drawn still by another kind",
        ),
    ],
)
def test_own_projectile_kind_refused(text, why):
    with pytest.raises(manifest.ManifestError, match=why):
        manifest.loads(_with(text))


def test_a_stench_needs_no_amount():
    port_manifest = manifest.loads(_with(FLYING + SNOW + BLOW + "status = 'stench'\n"))
    assert port_manifest.projectile_kinds["ball"].blow == manifest.Blow(status="stench")


def test_a_life_of_none_is_no_trail():
    port_manifest = manifest.loads(_with(FLYING + SNOW + TRAIL + "life = 0\nmesh = 'none'\n"))
    assert port_manifest.projectile_kinds["ball"].trail == manifest.Trail("none", life=0)
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


def test_an_own_kinds_swings_have_an_end():
    port_manifest = manifest.loads(_with(THROW + FLYING + "swing_frames = 30\n" + SNOW))
    (shot,) = port_manifest.moves["throw"].projectiles
    swinging = [dataclasses.replace(shot, swing=float(swing)) for swing in range(1, 6)]
    port_manifest.moves["throw"].projectiles = swinging[:4]
    manifest.loads(manifest.dumps(port_manifest))
    port_manifest.moves["bite"] = dataclasses.replace(
        port_manifest.moves["throw"], projectiles=swinging[4:]
    )
    with pytest.raises(manifest.ManifestError, match="have 5 swings, a kind 4"):
        manifest.check(port_manifest)


def test_brain_pairs_may_be_lists():
    own = "[moves.slam]\nanim = 40\n" + BRAIN
    text = (
        own
        + "[brain.pairs]\n'7,13' = [[1, 2], 'own']\n'7,14' = [[1, 2], 'slam']\n'2,3' = [[1, 2]]\n"
    )
    port_manifest = manifest.loads(_with(text))
    brain = port_manifest.brain
    assert brain is not None
    assert brain.pairs["7,13"] == [(1, 2), "own"] and brain.pairs["2,3"] == [(1, 2)]
    assert brain.targets((7, 13)) == [(1, 2), "p3_7_13"] and brain.targets((7, 14)) == [
        (1, 2),
        "slam",
    ]
    assert brain.target((7, 13)) == "p3_7_13" and brain.target((2, 3)) == (1, 2)
    assert brain.host_pair((2, 3)) == (1, 2) and brain.host_pair((7, 14)) is None
    assert brain.targets((9, 9)) == [] and brain.target((9, 9)) is None
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


def test_a_pair_plays_the_move_another_pair_derives():
    text = BRAIN + "[brain.pairs]\n'7,0' = 'own'\n'7,23' = [[1, 2], 'p3_7_0']\n'7,24' = 'p3_7_0'\n"
    brain = manifest.loads(_with(text)).brain
    assert brain is not None
    assert brain.derived() == {"p3_7_0": (7, 0)} and brain.shared() == {(7, 0)}
    assert brain.targets((7, 23)) == [(1, 2), "p3_7_0"] and brain.target((7, 24)) == "p3_7_0"
    assert manifest.loads(manifest.dumps(manifest.loads(_with(text)))) == manifest.loads(
        _with(text)
    )
    alone = manifest.loads(
        _with(BRAIN + "[brain.pairs]\n'7,0' = 'own'\n'7,1' = [[1, 2], 'own']\n")
    ).brain
    assert alone is not None and alone.shared() == set()
    assert alone.derived() == {"p3_7_0": (7, 0), "p3_7_1": (7, 1)}


def test_a_port_name_fits_the_reservation_named_after_it():
    most = "a" * manifest.NAME_MOST
    assert manifest.loads(MINIMAL.replace('"x"', f'"{most}"')).port.name == most
    with pytest.raises(ManifestError, match="port.name: over 19 bytes"):
        manifest.loads(MINIMAL.replace('"x"', f'"{most}a"'))


def test_the_pairs_that_play_a_move_follow_its_name():
    own = "[moves.slam]\nanim = 40\n" + BRAIN
    text = own + "[brain.pairs]\n'7,13' = 'slam'\n'7,14' = [[1, 2], 'slam']\n'7,15' = 'own'\n"
    brain = manifest.loads(_with(text)).brain
    assert (
        brain is not None
        and brain.users("slam") == ["7,13", "7,14"]
        and brain.users("p3_7_15") == ["7,15"]
    )
    brain.rename_move("slam", "bash")
    assert brain.pairs["7,13"] == "bash" and brain.pairs["7,14"] == [(1, 2), "bash"]
    assert brain.pairs["7,15"] == "own" and brain.users("slam") == []


DEVIATION = (
    BRAIN
    + """[brain.pairs]
'7,13' = 'own'
[[deviation]]
pair = [7, 13]
measures = ["turn", "hit_time"]
reason = "the engine has no such turn"
"""
)


def test_a_deviation_names_what_stays_wrong():
    [deviation] = manifest.loads(_with(DEVIATION)).deviations
    assert deviation.pair == (7, 13) and deviation.measures == ["turn", "hit_time"]
    assert manifest.loads(manifest.dumps(manifest.loads(_with(DEVIATION)))).deviations == [
        deviation
    ]


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ('["turn", "hit_time"]', "[]", "needs a measure"),
        ('"turn"', '"turns"', "measures"),
        ("the engine has no such turn", " ", "needs a reason"),
        ("[[deviation]]", DEVIATION[DEVIATION.index("[[dev") :] + "[[deviation]]", "one already"),
    ],
)
def test_a_deviation_is_checked(old, new, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(_with(DEVIATION.replace(old, new, 1)))


@pytest.mark.parametrize(
    ("name", "pair"),
    [("p3_7_13", (7, 13)), ("p3_7_13_2", (7, 13)), ("p3_7_1x", None), ("slam", None)],
)
def test_an_own_move_s_name_says_its_pair(name, pair):
    assert manifest.own_pair(name) == pair


def test_a_name_no_pair_derives_is_no_own_move():
    with pytest.raises(manifest.ManifestError, match="'p3_7_0' is no own move"):
        manifest.loads(_with(BRAIN + "[brain.pairs]\n'7,23' = [[1, 2], 'p3_7_0']\n"))
    with pytest.raises(manifest.ManifestError, match="'p3_7_0' is no own move"):
        manifest.loads(_with(BRAIN + "[brain.pairs]\n'7,0' = [1, 2]\n'7,23' = 'p3_7_0'\n"))


@pytest.mark.parametrize(
    ("pairs", "why"),
    [
        ("[]", "needs a target"),
        ("[[1, 2], 'bite']", "no own move"),
        ("[[8, 2], 'own']", "a host pair"),
        ("[[1, 2], [3]]", "fits none of"),
    ],
)
def test_brain_pair_lists_are_checked(pairs, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(_with(BRAIN + f"[brain.pairs]\n'7,13' = {pairs}\n"))


def test_minimal():
    port_manifest = manifest.loads(MINIMAL)
    assert port_manifest.build == manifest.Build()
    assert p3files.files(port_manifest.source) == (100, 101, 102)
    assert manifest.dumps(port_manifest).startswith(
        "schema = 2\n"
    ) and "behaviour" not in manifest.dumps(port_manifest)


def test_derived():
    port = manifest.loads(MINIMAL).port
    assert port.host_frame == 6185


def test_source_override():
    source = manifest.loads(FULL).source
    assert p3files.files(source) == (100, 7, 102)
    source.model = 200
    assert p3files.files(source) == (200, 7, 202)


def test_round_trip():
    port_manifest = manifest.loads(FULL)
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    assert port_manifest.clips["run"].label == 'a "quoted" label\nwith a newline'
    assert (port_manifest.clips["run"].turn, port_manifest.clips["stop"].turn) == (-66.5, None)
    assert port_manifest.hurtboxes[0].radius == 230.0 and port_manifest.hurtboxes[0].offset == [
        0.0,
        0.0,
        0.0,
    ]
    assert behaviour.compile(port_manifest)[0].dist == (250.0, 1000.0)
    assert port_manifest.moves["run"].claim == manifest.Claim([0, 1], sub=7)


def test_defaults_left_out():
    text = manifest.dumps(
        manifest.loads(_with("[moves.m]\nmain = 0\nsub = 0\nanim = 1\nlatch = 1\n"))
    )
    assert "latch" not in text and "[build]" not in text


def test_sever_below():
    port_manifest = manifest.loads(_with(SEVER + "sever_below = 50\n"))
    assert port_manifest.parts["p"].sever_below == 50 and "sever_below = 50" in manifest.dumps(
        port_manifest
    )
    assert manifest.loads(_with(SEVER)).parts["p"].sever_below is None
    assert "sever_below" not in manifest.dumps(manifest.loads(_with(SEVER)))
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


def test_a_donor_part_is_one_part_s_source():
    two = "[parts.{}]\nindex = {}\nsource = [{}]\n"
    good = _with(two.format("a", 0, "1, 2") + two.format("b", 1, "3"))
    assert manifest.loads(manifest.dumps(manifest.loads(good))).parts["a"].source == [1, 2]
    with pytest.raises(ManifestError, match="donor part 2 is a source twice"):
        manifest.loads(_with(two.format("a", 0, "1, 2") + two.format("b", 1, "2")))


def test_claim_shorthand():
    for claim in ("1", "{ main = 1 }", "{ main = [1] }"):
        port_manifest = manifest.loads(
            _with(f"[moves.m]\nmain = 1\nsub = 4\nanim = 17\nclaim = {claim}\n")
        )
        assert port_manifest.moves["m"].claim == manifest.Claim([1])
        assert port_manifest.moves["m"].claim.mask == 2


@pytest.mark.parametrize(
    "extra",
    [
        "typo = 1\n",
        "[build]\nhops = 1\n",
        "[build]\nreweight_undriven = false\n",
        "[clips.a]\nslot = 1\nlabl = ''\n",
        "[[hurtbox]]\nbone = 1\nradius = 1.0\nsize = 2\n",
    ],
)
def test_unknown_key(extra):
    with pytest.raises(ManifestError, match="unknown key"):
        manifest.loads(_with(extra))


@pytest.mark.parametrize("key", ["host_frame = 6185", "fid = 6186", 'orig = "a"'])
def test_derived_key_refused(key):
    with pytest.raises(ManifestError, match="unknown key"):
        manifest.loads(MINIMAL.replace('pac = "x.bin"', f'pac = "x.bin"\n{key}'))


@pytest.mark.parametrize(
    "extra",
    [
        "[build]\nanimated = true\n",
        "[build]\nanimated = 3.0\n",
        "[build]\nground_lift = '1'\n",
        "[build]\nglow_enraged = 1\n",
        "[build]\ndrop_joints = 3\n",
        "[clips.a]\nslot = '1'\n",
        "[[hurtbox]]\nbone = 1\nradius = 1.0\nshape = 'cube'\n",
        blk("b1", "cooldown", "frames = '1'\n"),
        blk("b1", "force", "next = 'b2'\n"),
        blk("b1", "force").replace("[0, 0]", "[0, 0, 0]"),
        "[behaviour.moves.m]\nat = [0, 0]\nduring = 'b1'\n",
    ],
)
def test_bad_type(extra):
    with pytest.raises(ManifestError, match="expected|is none of"):
        manifest.loads(_with(MOVE + extra))


def test_only_a_frontier_model_glows():
    with pytest.raises(ManifestError, match=r"build\.glow: is for a Frontier model"):
        manifest.loads(_with(MOVE + "[build]\nglow = [1]\n"))


def test_every_problem_names_its_key_path():
    with pytest.raises(ManifestError) as refused:
        manifest.loads(_with("[build]\nanimated = 'x'\nhops = 1\n[clips.a]\nslot = '1'\n"))
    assert str(refused.value).split("; ") == [
        "build.animated: expected int, got str 'x'",
        "build: unknown key 'hops'",
        "clips.a.slot: expected int, got str '1'",
    ]


def test_bad_section():
    with pytest.raises(ManifestError, match="clips: expected a table"):
        manifest.loads("clips = 1\n" + MINIMAL)


def test_missing():
    with pytest.raises(ManifestError, match="port.pac: missing"):
        manifest.loads(MINIMAL.replace('pac = "x.bin"', ""))
    with pytest.raises(ManifestError, match="clips.a: needs a source or a slot"):
        manifest.loads(_with("[clips.a]\nframes = 1\n"))


def test_schema():
    with pytest.raises(ManifestError, match="schema"):
        manifest.loads("schema = 3\n" + MINIMAL)


@pytest.mark.parametrize(
    "text",
    [
        "schema = 1\n" + MINIMAL,
        MINIMAL + "[[rule]]\nfrom_main = [1]\nplay = 'm'\n",
        "schema = 2\n" + MINIMAL + "[[rule]]\nplay = 'm'\n",
    ],
)
def test_schema_1_names_the_release_that_reads_it(text):
    with pytest.raises(ManifestError, match="schema: 1.*mhfu-port-v0.2.0"):
        manifest.loads(text)


@pytest.mark.parametrize(
    ("extra", "key"),
    [
        (MOVE + "after = 'o'\n" + OWN, "moves.m.after"),
        (MOVE + "hold_max = 9\n", "moves.m.hold_max"),
        (OWN + "hold_max = 9\n", "moves.o.hold_max"),
        (MOVE + "min_gap = 2\n", "moves.m.min_gap"),
        (OWN + "min_gap = 2\n", "moves.o.min_gap"),
    ],
)
def test_the_keys_that_ended_a_pair_are_refused(extra, key):
    with pytest.raises(ManifestError, match=f"{key}: is gone, delete it"):
        manifest.loads(_with(extra))


def test_bad_toml_names_path():
    with pytest.raises(ManifestError, match="p.toml"):
        manifest.loads("[port", "p.toml")


def test_block_params_are_flat():
    port_manifest = manifest.loads(FULL)
    text = manifest.dumps(port_manifest)
    assert '[behaviour.blocks.b2]\nkind = "distance"' in text and "params" not in text
    assert port_manifest.behaviour.blocks["b2"].params == {"lo": 250, "hi": 1000}
    assert port_manifest.behaviour.blocks["b2"].position == (220.0, 0.0)
    assert manifest.loads(text) == port_manifest


def test_steer_window():
    hunter = OWN + "[moves.o.steer]\nturn = 'hunter'\nrate = 546\nwindow = [10, 40]\n"
    port_manifest = manifest.loads(_with(hunter))
    assert (
        port_manifest.moves["o"].steer.window == (10, 40)
        and manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    )
    assert "window" not in manifest.dumps(manifest.loads(_with(OWN)))
    for window, why in (("[40, 10]", "0 <= from < to"), ("[-1, 4]", "0 <= from < to")):
        with pytest.raises(manifest.ManifestError, match=why):
            manifest.loads(_with(hunter.replace("[10, 40]", window)))
    with pytest.raises(manifest.ManifestError, match="goes with turn"):
        manifest.loads(_with(OWN + "[moves.o.steer]\nwindow = [1, 2]\n"))


def test_attack_levers():
    port_manifest = manifest.loads(
        _with("[[attack]]\nid = 34\npower = 18\nkind = 2\nactive = 59\nvolume = 19\n")
    )
    (attack,) = port_manifest.attacks
    assert (attack.kind, attack.active, attack.is_empty) == (2, 59, False)
    assert (
        manifest.loads(manifest.dumps(port_manifest)) == port_manifest
        and manifest.Attack(1).is_empty
    )
    assert not manifest.Attack(1, active=0).is_empty and not manifest.Attack(1, kind=1).is_empty


def test_brain_attacks():
    text = BRAIN + "[brain.pairs]\n'7,14' = 'own'\n[brain.attacks]\n'26' = 40\n"
    port_manifest = manifest.loads(_with(text))
    assert port_manifest.brain is not None and port_manifest.brain.attacks == {"26": 40}
    assert manifest.loads(
        manifest.dumps(port_manifest)
    ) == port_manifest and "attacks" not in manifest.dumps(manifest.loads(_with(BRAIN)))
    with pytest.raises(manifest.ManifestError, match="donor record id"):
        manifest.loads(_with(BRAIN + "[brain.attacks]\nlegs = 4\n"))
    with pytest.raises(manifest.ManifestError, match="0 or more"):
        manifest.loads(_with(BRAIN + "[brain.attacks]\n'26' = -1\n"))


def test_own_move():
    port_manifest = manifest.loads(_with(STAMP))
    move = port_manifest.moves["o"]
    assert (
        move.own
        and move.pair is None
        and port_manifest.moves == manifest.loads(manifest.dumps(port_manifest)).moves
    )
    assert move.attacks == [manifest.AttackWindow(6, 56, 80)] and move.steer.angle == -90.0
    assert (move.length, move.start, move.stop) == (90, 24, 90)
    assert not manifest.loads(_with(MOVE)).moves["m"].own
    text = manifest.dumps(manifest.loads(_with(OWN)))
    assert "steer" not in text and "start" not in text and "stop" not in text


def _attacks(count: int, **fields: int) -> str:
    row = "[[moves.o.attack]]\n" + "".join(f"{key} = {value}\n" for key, value in fields.items())
    return row * count


def _steer(**fields: str) -> str:
    return "[moves.o.steer]\n" + "".join(f"{key} = {value}\n" for key, value in fields.items())


def _extra(**fields: str) -> str:
    return _steer(**fields).replace("[moves.o.steer]", "[[moves.o.steer.extra]]")


SPEEDS_ARE = "moves.o: speeds are (clip frame, percent above 0) by frame"
FIXED = {"turn": "'fixed'", "angle": "5", "frames": "4"}
ANGLE_GOES = "moves.o.steer: angle goes with turn = fixed, or aim across a window"
SLIDES_ARE = "moves.o.steer: slides are (angle of 1 to 32768 YAW units, x, z) by angle"
OWN_REFUSED = [
    ("claim = 1\n", "moves.o: an own move has no claim"),
    (
        _attacks(5, id=1, frame=1),
        "moves.o: the move player holds 4 attacks, projectiles and flames together",
    ),
    (_attacks(1, id=-1, frame=0), "moves.o.attack[0]: id and frame are 0 or more"),
    (_attacks(1, id=0, frame=-1), "moves.o.attack[0]: id and frame are 0 or more"),
    (_attacks(1, id=0, frame=3, end=3), "moves.o.attack[0]: end is after frame"),
    ("length = 0\n", "moves.o: length is at least 1 AI frame"),
    ("start = 5\nstop = 5\n", "moves.o: stop 5 is not after start 5"),
    ("start = 70000\n", "moves.o: start and stop are clip frames, 0 to 65535"),
    ("carrier = [8, 0]\n", "moves.o: carrier main is a main state"),
    (_steer(angle="5"), ANGLE_GOES),
    (_steer(turn="'fixed'", frames="4"), ANGLE_GOES),
    (_steer(frames="4"), "moves.o.steer: frames goes with turn = fixed"),
    (
        _steer(**FIXED, window="[1, 2]"),
        "moves.o.steer: turn = fixed takes frames or window",
    ),
    (_steer(turn="'fixed'", angle="5"), "moves.o.steer: turn = fixed takes frames or window"),
    (_steer(**{**FIXED, "frames": "0"}), "moves.o.steer: frames is 1..32767"),
    (_steer(**{**FIXED, "frames": "32768"}), "moves.o.steer: frames is 1..32767"),
    (_steer(**{**FIXED, "angle": "360"}), "moves.o.steer: angle is under one turn"),
    (_steer(**{**FIXED, "angle": "-360"}), "moves.o.steer: angle is under one turn"),
    (_steer(rate="0"), "moves.o.steer: rate is 1..65535"),
    (_steer(rate="65536"), "moves.o.steer: rate is 1..65535"),
    (_steer(turn="'aim'"), "moves.o.steer: turn = aim needs a code_turn or a window"),
    (
        "code_turn = [1]\n" + _steer(turn="'aim'", angle="90"),
        ANGLE_GOES,
    ),
    (
        _steer(turn="'aim'", window="[1, 2]", angle="361"),
        "moves.o.steer: angle is under one turn",
    ),
    ("code_turn = [-32769]\n", "moves.o: code_turn values are signed 16 bits"),
    ("code_turn = [32768]\n", "moves.o: code_turn values are signed 16 bits"),
    ("blend = 64\n", "moves.o: blend is -63 to 63 AI frames"),
    ("blend = -64\n", "moves.o: blend is -63 to 63 AI frames"),
    ("speeds = [[4, 90], [4, 80]]\n", SPEEDS_ARE),
    ("speeds = [[0, 0]]\n", SPEEDS_ARE),
    ("speeds = [[-1, 90]]\n", SPEEDS_ARE),
    ("hand = '12'\n", "moves.o: hand is 16 hex digits"),
    ("hand = '333333667799999G'\n", "moves.o: hand is 16 hex digits"),
    (_steer(settles="17"), "moves.o.steer: settles is 0 to 16"),
    (_steer(settles="-1"), "moves.o.steer: settles is 0 to 16"),
    (_steer(slides="[[1, 0, 1]]"), "moves.o.steer: slides go with settles"),
    (_steer(settles="1", slides="[[0, 0, 1]]"), SLIDES_ARE),
    (_steer(settles="1", slides="[[32769, 0, 1]]"), SLIDES_ARE),
    (_steer(settles="1", slides="[[9, 0, 1], [9, 1, 0]]"), SLIDES_ARE),
    (_steer(turn="'still'", hold="'only'"), "moves.o.steer: hold goes with turn = hunter or away"),
    (_extra(turn="'still'"), "moves.o.steer.extra[0]: turn is hunter, away, fixed or aim"),
    (_extra(turn="'hunter'", rate="0"), "moves.o.steer.extra[0]: rate is 1..65535"),
    (_extra(turn="'aim'"), "moves.o.steer.extra[0]: turn = aim needs a code_turn or a window"),
    (_steer(window="[1, 2]"), "moves.o.steer: window goes with turn = hunter, away, fixed or aim"),
    (
        _steer(turn="'hunter'", window="[3, 3]"),
        "moves.o.steer: window is 0 <= from < to",
    ),
]
OWN_ACCEPTED = [
    _attacks(4, id=1, frame=1),
    _attacks(1, id=0, frame=0),
    _attacks(1, id=0, frame=3, end=4),
    "length = 1\n",
    "carrier = [7, 0]\n",
    _steer(**{**FIXED, "frames": "1"}),
    _steer(**{**FIXED, "frames": "32767"}),
    _steer(**{**FIXED, "angle": "359.5"}),
    _steer(**{**FIXED, "angle": "-359.5"}),
    _steer(rate="1"),
    _steer(rate="65535"),
    "code_turn = [1]\n" + _steer(turn="'aim'"),
    "code_turn = [-32768, 32767]\n",
    "blend = 0\n",
    "blend = 63\n",
    "blend = -63\n",
    "speeds = [[0, 1], [1, 65535]]\n",
    "hand = '0123456789abcdef'\n",
    _steer(settles="15"),
    _steer(settles="1", slides="[[1, 0, 1], [32768, 1.5, 0]]"),
    _steer(turn="'hunter'", hold="'only'"),
    _steer(turn="'away'", hold="'stands'"),
    _extra(turn="'hunter'", window="[1, 2]"),
    _steer(turn="'hunter'", window="[0, 3]"),
    _steer(turn="'away'", window="[0, 3]"),
]


@pytest.mark.parametrize(("extra", "message"), OWN_REFUSED)
def test_own_move_refused(extra, message):
    with pytest.raises(ManifestError) as refused:
        manifest.loads(_with(OWN + extra))
    assert str(refused.value) == message


@pytest.mark.parametrize("extra", OWN_ACCEPTED)
def test_own_move_limits(extra):
    assert manifest.loads(_with(OWN + extra)).moves["o"].own


HURT = "[[hurtbox]]\nbone = 1\nradius = 1.0\n"
HITZONE = "[[hitzone]]\nstate = 's'\n"
ZERO_ROW = [0] * 10
BYTE_ROWS = [ZERO_ROW] * 6 + [[0] * 9 + [255]]
PART_REFUSED = [
    ("[parts.p]\nindex = 8\n", "parts.p: index 8 is not a part"),
    ("[parts.p]\nindex = 3\nhitzone_row = 7\n", "parts.p: hitzone_row is not a row"),
    ("[parts.p]\nindex = 3\nsever_below = 50\n", "parts.p: sever_below goes with severable"),
    (SEVER + "sever_below = 0\n", "parts.p: sever_below is an HP percent, 1..100"),
    (SEVER + "sever_below = 101\n", "parts.p: sever_below is an HP percent, 1..100"),
    (
        SEVER + "sever_below = 5\n" + SEVER.replace("p]", "q]") + "sever_below = 6\n",
        "parts: p, q all set sever_below; the gate holds one",
    ),
    (HURT + "part = 8\n", "hurtbox[0]: part 8 is not a part"),
    (HURT + "hitzone_row = 7\n", "hurtbox[0]: hitzone_row 7 is not a row"),
    (HURT + "offset = [0, 0]\n", "hurtbox[0].offset: needs x, y, z"),
    (HURT + "to = [0, 0]\n", "hurtbox[0].to: needs x, y, z"),
    (HITZONE + "rows = [[0]]\n", "hitzone[0]: needs 7 rows"),
    (
        HITZONE + f"rows = {[ZERO_ROW] * 7}\n" + HITZONE + "rows = [[0]]\n",
        "hitzone[1]: needs 7 rows",
    ),
    (
        HITZONE + f"rows = {[ZERO_ROW] * 2 + [[0] * 9] + [ZERO_ROW] * 4}\n",
        "hitzone[0].rows[2]: raw, cut, impact, shot, fire, water, dragon, thunder, ice, ko",
    ),
    (
        HITZONE + f"rows = {[ZERO_ROW] * 6 + [[0] * 9 + [256]]}\n",
        "hitzone[0].rows[6]: a percentage is 0..255",
    ),
    (
        HITZONE + f"rows = {[ZERO_ROW] * 6 + [[0] * 9 + [-1]]}\n",
        "hitzone[0].rows[6]: a percentage is 0..255",
    ),
    (
        "[[hitbox]]\nset = 1\nbone = 1\nradius = 1.0\n"
        "[[hitbox]]\nbone = 1\nradius = 1.0\nset = -1\n",
        "hitbox[1]: set is 0 or more",
    ),
    (
        "[[hitbox]]\nset = 1\nbone = 1\nradius = 1.0\noffset = [1]\n",
        "hitbox[0].offset: needs x, y, z",
    ),
    ("[[hitbox]]\nset = 1\nbone = 1\nradius = 1.0\nto = [1]\n", "hitbox[0].to: needs x, y, z"),
    ("[[attack]]\nid = -1\n", "attack[0]: id is 0 or more"),
    ("[[attack]]\nid = 1\n[[attack]]\nid = 1\n", "attack[1]: record 1 is declared twice"),
    ("[[attack]]\nid = 1\npower = 256\n", "attack[0]: 256 is not a byte"),
    ("[[attack]]\nid = 1\nelement = -1\n", "attack[0]: -1 is not a byte"),
    ("[[attack]]\nid = 1\nvolume = 256\n", "attack[0]: 256 is not a byte"),
    ("[[attack]]\nid = 1\nkind = 256\n", "attack[0]: 256 is not a byte"),
    ("[[attack]]\nid = 1\nactive = 256\n", "attack[0]: 256 is not a byte"),
    (
        MOVE + "[[effect]]\nmove = 'm'\nframe = 1\nid = 1\nbone = 1\n"
        "[[effect]]\nmove = 'x'\nframe = 1\nid = 1\nbone = 1\n",
        "effect[1]: move 'x' is not in moves",
    ),
    (
        "[moves.pk]\nmain = 1\nsub = 2\npick = [[0, 255, 'm']]\n",
        "moves.pk: a picker is an own move",
    ),
    (
        "".join(f"[moves.o{index}]\nanim = 1\n" for index in range(manifest.OWN_MOVES + 1)),
        f"moves: {manifest.OWN_MOVES + 1} own moves, the framework holds {manifest.OWN_MOVES}",
    ),
]
PART_ACCEPTED = [
    "[parts.p]\nindex = 0\n",
    "[parts.p]\nindex = 3\nhitzone_row = 6\n",
    SEVER + "sever_below = 1\n",
    SEVER + "sever_below = 100\n",
    HITZONE + f"rows = {BYTE_ROWS}\n",
    "[[attack]]\nid = 0\npower = 255\nelement = 0\nvolume = 255\nkind = 255\nactive = 255\n",
    "".join(f"[moves.o{index}]\nanim = 1\n" for index in range(manifest.OWN_MOVES)),
]


@pytest.mark.parametrize(("extra", "message"), PART_REFUSED)
def test_manifest_refused(extra, message):
    with pytest.raises(ManifestError) as refused:
        manifest.loads(_with(extra))
    assert str(refused.value) == message


@pytest.mark.parametrize("extra", PART_ACCEPTED)
def test_manifest_limits(extra):
    manifest.loads(_with(extra))


CUT = (
    "[clips.a]\nslot = 65\nsource = 7\nstart = 0\nframes = 2\n"
    "[clips.b]\nslot = 83\nsource = 7\nstart = 2\nframes = 9\n"
)


def test_cuts_share_a_source():
    port_manifest = manifest.loads(_with(CUT))
    assert [(clip.id, clip.cut) for clip in port_manifest.clips.values()] == [
        (7, (0, 2)),
        (7, (2, 9)),
    ]
    assert (
        manifest.loads(manifest.dumps(port_manifest)) == port_manifest
        and manifest.Clip(3, frames=5).cut is None
    )


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        ("[moves.m]\nmain = 1\nsub = 4\n", "moves.m: needs clip or anim"),
        ("[moves.m]\nmain = 1\nsub = 4\nclip = 'nope'\n", "moves.m: clip 'nope' is not in clips"),
        (OWN + "after = 'nope'\n", "moves.o: after 'nope' is not in moves"),
        (OWN + "after = 'o'\n", "moves.o: after names the move itself"),
        (MOVE + "claim = 8\n", "moves.m: claim main 8 is not a main state"),
        (
            MOVE + "claim = 1\n[moves.n]\nmain = 1\nsub = 5\nanim = 1\nclaim = 1\n",
            "moves.n: claims main 1 as moves.m does",
        ),
        ("[clips.a]\nslot = 1\n[clips.b]\nslot = 1\n", "clips.b: slot 1 is clips.a"),
        ("[clips.a]\nslot = 1\nstart = 0\n", "clips.a: start needs slot and frames"),
        ("[clips.a]\nsource = 1\nstart = 0\nframes = 2\n", "clips.a: start needs slot and frames"),
        ("[clips.a]\nslot = 1\nstart = -1\nframes = 2\n", "clips.a: start is 0 or more"),
        ("[clips.a]\nslot = 1\nstart = 0\nframes = 0\n", "clips.a: frames is at least 1"),
        (CUT + "[clips.c]\nsource = 7\n", "clips.c: clip 7 is placed by clips.b too"),
        ("[clips.c]\nsource = 7\n" + CUT, "clips.a: clip 7 is placed by clips.c too"),
        ("[parts.p]\nindex = 8\n", "not a part"),
        ("[parts.p]\nindex = 3\nsever_below = 50\n", "sever_below goes with severable"),
        ("[parts.p]\nindex = 3\nsever_bellow = 5\n", "unknown key"),
        (SEVER + "sever_below = 0\n", "sever_below is an HP percent, 1..100"),
        (SEVER + "sever_below = 101\n", "sever_below is an HP percent, 1..100"),
        (SEVER + "sever_below = 5.5\n", "sever_below: expected int"),
        (
            SEVER + "sever_below = 5\n" + SEVER.replace("p]", "q]") + "sever_below = 6\n",
            "p, q all set sever_below; the gate holds one",
        ),
        ("[[hurtbox]]\nbone = 1\nradius = 1.0\npart = 8\n", "not a part"),
        ("[[hurtbox]]\nbone = 1\nradius = 1.0\nhitzone_row = 7\n", "not a row"),
        ("[[hurtbox]]\nbone = 1\nradius = 1.0\noffset = [0, 0]\n", "x, y, z"),
        ("[[hitbox]]\nbone = 1\nradius = 1.0\nset = -1\n", "set"),
        ("[[hitzone]]\nstate = 's'\nrows = [[0]]\n", "rows"),
        ("[[attack]]\nid = 1\npower = 256\n", "byte"),
        ("[[attack]]\nid = 1\nkind = 256\n", "byte"),
        ("[[attack]]\nid = 1\nactive = -1\n", "byte"),
        ("[[attack]]\nid = 1\n[[attack]]\nid = 1\n", "twice"),
        (
            "[[effect]]\nmove = 'm'\nframe = 1\nid = 1\nbone = 1\n",
            r"effect\[0\]: move 'm' is not in moves",
        ),
        ("[moves.m]\nmain = 1\nanim = 1\n", "moves.m: needs both main and sub, or neither"),
        (MOVE + "length = 9\n", "moves.m: attack, steer, length, start, stop, travel"),
        (MOVE + "start = 9\n", "for an own move"),
        (MOVE + "stop = 9\n", "for an own move"),
        (MOVE + "[[moves.m.attack]]\nid = 6\nframe = 1\n", "for an own move"),
        (OWN + "claim = 1\n", "no claim"),
        (OWN + "[[moves.o.attack]]\nid = 6\nframe = 1\n" * 5, "holds 4 attacks"),
        (OWN + "[[moves.o.attack]]\nid = 6\nframe = 9\nend = 9\n", "after frame"),
        (OWN + "length = 0\n", "length"),
        (OWN + "start = 70000\n", "start and stop are clip frames, 0 to 65535"),
        (OWN + "stop = -1\n", "start and stop are clip frames"),
        (OWN + "start = 90\nstop = 80\n", "moves.o: stop 80 is not after start 90"),
        (
            OWN + "start = 60\n[[moves.o.attack]]\nid = 6\nframe = 56\n",
            r"o.attack\[0\]: frame 56 is before",
        ),
        (
            OWN + "stop = 70\n[[moves.o.attack]]\nid = 6\nframe = 56\nend = 80\n",
            "lasts to 80, past stop 70",
        ),
        (OWN + "stop = 50\n[[moves.o.attack]]\nid = 6\nframe = 56\n", "lasts to 56, past stop 50"),
        (OWN + "carrier = [9, 0]\n", "carrier main"),
        (OWN + "[moves.o.steer]\nturn = 'fixed'\n", "angle goes with"),
        (OWN + "[moves.o.steer]\nangle = 90.0\n", "angle goes with"),
        (OWN + "[moves.o.steer]\nturn = 'spin'\n", "one of"),
        (OWN + "[moves.o.steer]\nturn = 'hunter'\nrate = 0\n", "rate"),
        (BRAIN + "history = 5\n", "script variable"),
        (BRAIN + "[brain.pairs]\n'2-3' = [1, 2]\n", "is main,sub"),
        (BRAIN + "[brain.pairs]\n'2,3' = [8, 2]\n", "a host pair"),
        (BRAIN + "[brain.pairs]\n'2,3' = [1]\n", "fits none of"),
        (BRAIN + "[brain.when]\nif_tired = 1\n", "expected bool"),
    ],
)
def test_invalid(extra, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(_with(extra))


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (blk("b1", "nope"), "kind 'nope' is not one of"),
        (blk("B1", "force"), "id is a lowercase letter"),
        (blk("a-b", "force"), "id is a lowercase letter"),
        ("[behaviour.blocks.b1]\nkind = 'force'\n", "b1.at: missing"),
        (blk("b1", "force", "frames = 3\n"), "unknown param.*frames"),
        (blk("b1", "on_noticed", "part = 0\n"), "unknown param.*part"),
        (blk("b1", "cooldown"), "b1.frames: missing"),
        (blk("b1", "cooldown", "frames = 0\n"), "0 is under 1"),
        (blk("b1", "cooldown", "frames = true\n"), "expected an integer"),
        (blk("b1", "cooldown", "frames = 1.5\n"), "expected an integer"),
        (blk("b1", "mode", "mode = 256\n"), "256 is over 255"),
        (blk("b1", "distance", "lo = -1.0\n"), "-1.0 is under 0"),
        (blk("b1", "distance", "hi = 'far'\n"), "expected a number"),
        (blk("b1", "hunter_moving"), "b1.way: missing"),
        (blk("b1", "hunter_moving", "way = 'up'\n"), "expected one of 'away', 'closer'"),
        (blk("b1", "on_flinch", "part = 8\n"), "8 is not a part"),
        (blk("b1", "host_state"), "b1.mains: missing"),
        (blk("b1", "host_state", "mains = [8]\n"), "not a list of main states"),
        (blk("b1", "host_state", "mains = []\n"), "not a list of main states"),
        (blk("b1", "host_state", "mains = 1\n"), "not a list of main states"),
        (blk("b1", "force", "next = ['b2']\n"), "'b2' is not in blocks"),
        (blk("b1", "force", "play = ['nope']\n"), "'nope' is not in moves"),
        (blk("b1", "force", "play = ['m', 'm']\n"), "names one twice"),
        (blk("b1", "force", "next = ['b1']\n"), "behaviour.blocks.b1: next leads back"),
        (
            blk("b1", "force", "next = ['b2']\n") + blk("b2", "force", "next = ['b1']\n"),
            "next leads back",
        ),
        ("[behaviour.moves.nope]\nat = [0, 0]\n", "behaviour.moves.nope: is not in moves"),
        ("[behaviour.moves.m]\n", "behaviour.moves.m.at: missing"),
        ("[behaviour.moves.m]\nat = [0, 0]\nduring = ['b9']\n", "'b9' is not in blocks"),
    ],
)
def test_invalid_block(extra, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(_with(MOVE + extra))


def test_at_is_two_numbers():
    port_manifest = manifest.loads(_with(MOVE + blk("b1", "force")))
    port_manifest.behaviour.blocks["b1"].position = (1.0,)  # type: ignore[assignment]
    with pytest.raises(ManifestError, match="b1.at: expected 2 numbers"):
        behaviour.validate(port_manifest)
    with pytest.raises(ManifestError, match="b1.at: expected 2 values"):
        manifest.check(port_manifest)


def test_rename_clip():
    port_manifest = manifest.loads(FULL)
    port_manifest.rename_clip("run", "dash")
    assert list(port_manifest.clips) == ["dash", "stop"]
    assert port_manifest.moves["run"].clip == "dash"
    manifest.check(port_manifest)
    with pytest.raises(ManifestError):
        port_manifest.rename_clip("dash", "stop")


def test_check():
    port_manifest = manifest.loads(FULL)
    port_manifest.moves["stop"].clip = "gone"
    with pytest.raises(ManifestError, match="not in clips"):
        manifest.check(port_manifest)
    port_manifest = manifest.loads(FULL)
    port_manifest.build.animated = 3.5
    with pytest.raises(ManifestError, match="build.animated: expected int"):
        manifest.check(port_manifest)


def test_save(tmp_path):
    path = tmp_path / "x.toml"
    path.write_text(FULL)
    port_manifest = manifest.load(path)
    assert port_manifest.path == path
    port_manifest.clips["run"].label = "edited"
    manifest.save(port_manifest)
    assert manifest.load(path) == port_manifest
    port_manifest.effects[0].move = "gone"
    with pytest.raises(ManifestError):
        manifest.save(port_manifest)
    assert manifest.load(path).effects[0].move == "run"
    with pytest.raises(ManifestError, match="no path"):
        manifest.save(manifest.loads(MINIMAL))


def test_discover(tmp_path):
    for name in ("b", "a"):
        (tmp_path / f"{name}.toml").write_text(MINIMAL.replace('"x"', f'"{name}"'))
    assert [port_manifest.port.name for port_manifest in manifest.discover(tmp_path)] == ["a", "b"]


@pytest.mark.parametrize("name", ["brute_tigrex", "zinogre"])
def test_ports(name):
    path = PORTS / f"{name}.toml"
    port_manifest = manifest.load(path)
    assert port_manifest.port.name == name and port_manifest.port.pac == f"{name}.bin"
    assert manifest.dumps(port_manifest) == path.read_text(encoding="utf-8")
    assert not port_manifest.hitzones


def test_rule_capacity_is_the_frameworks():
    assert manifest.SEAM_RULES == addresses.EM_CFG.RULES.count == behaviour.SEAM_RULES >= 8


def test_part_events():
    assert set(manifest.PART_EVENTS) < set(manifest.EVENTS)
    for event in manifest.EVENTS:
        text = _with(OWN + blk("b1", f"on_{event}", "part = 1\nplay = ['o']\n"))
        if event in manifest.PART_EVENTS:
            manifest.loads(text)
        else:
            with pytest.raises(ManifestError, match="unknown param"):
                manifest.loads(text)


LIFTED = (
    MINIMAL + "[clips.air]\nslot = 60\nsource = 2\nstart = 0\nframes = 2\nlift = [0.0, 1.5, 3.0]\n"
)


def test_a_lifted_copy_sits_beside_its_source_and_round_trips():
    port_manifest = manifest.loads(LIFTED + "[clips.whole]\nsource = 2\n")
    assert (
        port_manifest.clips["air"].lift == [0.0, 1.5, 3.0]
        and manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    )
    with pytest.raises(ManifestError, match="clip 2 is placed by clips.whole too"):
        manifest.loads(
            MINIMAL
            + "[clips.whole]\nsource = 2\n"
            + "[clips.cut]\nslot = 4\nsource = 2\nstart = 0\nframes = 2\n"
        )


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (
            "[clips.air]\nslot = 60\nsource = 2\nlift = [0.0]\n",
            "clips.air: lift goes with start: it is a copy of a cut",
        ),
        (
            "[clips.air]\nslot = 60\nsource = 2\nstart = 0\nframes = 2\nlift = [0.0, 1.0]\n",
            "clips.air: lift has one value per clip frame, 0 to frames",
        ),
        (
            "[clips.air]\nslot = 60\nsource = 2\nstart = 0\nframes = 1\nlift = [0.0, 9999.0]\n",
            "clips.air: lift is within 2048 units",
        ),
        (
            "[clips.air]\nslot = 60\nsource = 2\ncopy = true\n",
            "clips.air: copy goes with start: it is a cut",
        ),
    ],
)
def test_a_lifted_copy_is_checked(extra, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(MINIMAL + extra)


def test_a_host_pair_move_has_nothing_of_an_own_move():
    pair = "[moves.m]\nmain = 1\nsub = 2\nanim = 4\n"
    for extra in (
        "travel = [[0.0, 0.0], [1.0, 2.0]]\n",
        "lunge = { window = [0, 8], near = 1.0, span = 2.0, base = 3.0, range = 4.0 }\n",
        "code_turn = [0, 1]\n",
        "blend = 3\n",
        "speeds = [[0, 90]]\n",
        "along = 'target'\n",
        "hand = '0123456789abcdef'\n",
        "near = { frames = [40], distance = 1000 }\n",
    ):
        with pytest.raises(
            ManifestError, match="speeds, along, hand, lead, near, carrier and host_attacks"
        ):
            manifest.loads(MINIMAL + pair + extra)


AIMED = """[moves.t]
anim = 9
code_turn = [0, 3000, -2]
blend = 3
speeds = [[0, 90], [59, 80]]
along = "target"
hand = "3333366799a99999"
[moves.t.steer]
turn = "aim"
settles = 4
[[moves.t.steer.extra]]
turn = "hunter"
rate = 1092
window = [12, 24]
hold = "stands"
[[moves.t.steer.extra]]
turn = "away"
hold = "only"
"""


def test_what_a_derived_move_says_round_trips():
    port_manifest = manifest.loads(MINIMAL + AIMED)
    move = port_manifest.moves["t"]
    assert (move.code_turn, move.blend, move.along) == ([0, 3000, -2], 3, "target")
    assert move.speeds == [(0, 90), (59, 80)] and move.hand == "3333366799a99999"
    first, *extras = move.steer.swings
    assert first is move.steer and (first.turn, move.steer.settles) == ("aim", 4)
    assert extras == [
        Swing("hunter", 1092, window=(12, 24), hold="stands"),
        Swing("away", hold="only"),
    ]
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    plain = manifest.loads(MINIMAL + "[moves.t]\nanim = 9\n").moves["t"]
    assert (plain.code_turn, plain.blend, plain.speeds, plain.hand) == (None,) * 4
    assert plain.steer.swings == [plain.steer] and not plain.steer.settles


NEARS = "[moves.t]\nanim = 9\n[moves.t.near]\nframes = [40, 60]\ndistance = 1000\n"


def test_a_near_end_round_trips():
    port_manifest = manifest.loads(MINIMAL + NEARS + "ends = true\nlets_pass = 1\n")
    near = steering.Near((40, 60), 1000, ends=True, lets_pass=1)
    assert port_manifest.moves["t"].near == near
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("[40, 60]", "[]", "0 frames, a move holds 1 to 3"),
        ("[40, 60]", "[10, 20, 30, 40]", "4 frames, a move holds 1 to 3"),
        ("[40, 60]", "[0, 60]", "are not all in"),
        ("1000", "0", "distance is 1 to"),
        ("1000", "1000\nlets_pass = 16", "lets_pass 0 to 15"),
    ],
)
def test_a_near_end_is_checked(old, new, why):
    problems = manifest.span_problems(manifest.loads(MINIMAL + NEARS).moves["t"], 100)
    assert not problems
    with pytest.raises(ManifestError, match=why):
        manifest.loads(MINIMAL + NEARS.replace(old, new))


def test_aim_is_derived_not_picked():
    """An editor offers TURNS; aim needs a code turn only a derivation has."""
    every = set(typing.get_args(manifest.Turn))
    assert "aim" in every and "aim" not in manifest.TURNS and manifest.DERIVED_TURNS == ("aim",)
    assert set(manifest.TURNS) | set(manifest.DERIVED_TURNS) == every


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ("code_turn = [0, 3000, -2]\n", "", "turn = aim needs a code_turn"),
        ("code_turn = [0, 3000, -2]\n", "code_turn = []\n", "turn = aim needs a code_turn"),
        ("-2]", "32768]", "code_turn values are signed 16 bits"),
        ("-2]", "-32769]", "code_turn values are signed 16 bits"),
    ],
)
def test_a_code_turn_is_checked(old, new, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(MINIMAL + AIMED.replace(old, new))


PICKED = """
[moves.left]
anim = 9
[moves.right]
anim = 8
[moves.turn]
pick = [[0, 127, "left"], [128, 255, "right"]]
"""


def test_a_picker_round_trips_and_is_no_move_of_its_own():
    port_manifest = manifest.loads(MINIMAL + PICKED)
    turn = port_manifest.moves["turn"]
    assert turn.pick == [(0, 127, "left"), (128, 255, "right")]
    assert turn.picker and turn.own and not turn.played and port_manifest.moves["left"].played
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest
    assert manifest.loads(manifest.dumps(port_manifest)).moves["left"].pick is None


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ('[0, 127, "left"], ', '[0, 100, "left"], [102, 127, "left"], ', "gap or overlap at 102"),
        ("[128, 255", "[120, 255", "gap or overlap at 120"),
        ('255, "right"]', '256, "right"]', "is not within 0 to 255"),
        ('[0, 127, "left"], ', "", "gap or overlap at 128"),
        ('127, "left"', '127, "turn"', "'turn' is no own move"),
        ('127, "left"', '127, "gone"', "'gone' is no own move"),
        ('pick = [[0, 127, "left"], [128, 255, "right"]]', "pick = []", "needs an arc"),
        ("pick = [", "anim = 4\npick = [", "a picker has only pick"),
        ('[128, 255, "right"]', '[128, 254, "right"]', "end at 254, not 255"),
    ],
)
def test_a_picker_is_checked(old, new, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(MINIMAL + PICKED.replace(old, new))


THEN = PICKED + 'after = "next"\n[moves.next]\nanim = 7\n'


def test_what_follows_a_picker_or_goes_by_the_side():
    """A picker's `after` follows each variant; an own move may be followed by a picker of the two
    halves."""
    port_manifest = manifest.loads(MINIMAL + THEN + '[moves.o]\nanim = 9\nafter = "side"\n' + SIDE)
    turn, side = port_manifest.moves["turn"], port_manifest.moves["side"]
    assert turn.after == "next" and turn.ways == side.ways == ("left", "right", None, 0)
    assert port_manifest.moves["next"].ways is None
    assert manifest.loads(manifest.dumps(port_manifest)) == port_manifest


@pytest.mark.parametrize(
    ("arcs", "ways"),
    [
        ([(0, 47, "a"), (48, 127, "l"), (128, 207, "r"), (208, 255, "a")], ("l", "r", "a", 48)),
        ([(0, 47, "a"), (48, 207, "b"), (208, 255, "a")], ("b", "b", "a", 48)),
        ([(0, 255, "a")], ("a", "a", None, 0)),
        ([(0, 47, "a"), (48, 127, "l"), (128, 206, "r"), (207, 255, "a")], None),
        ([(0, 47, "a"), (48, 99, "l"), (100, 207, "r"), (208, 255, "a")], None),
        ([(0, 126, "l"), (128, 255, "r")], None),
    ],
)
def test_the_ways_a_pick_goes(arcs, ways):
    assert manifest.ways_of(arcs) == ways


@pytest.mark.parametrize(
    ("arcs", "bands"),
    [
        ([(0, 255, "a")], [(0, "a", "a")]),
        ([(0, 127, "l"), (128, 255, "r")], [(0, "l", "l"), (1, "l", "r")]),
        (
            [(184, 255, "a"), (0, 72, "a"), (73, 127, "l"), (128, 183, "r")],
            [(0, "a", "a"), (73, "l", "r")],
        ),
        (
            [(0, 42, "a"), (43, 155, "l"), (156, 213, "r"), (214, 255, "a")],
            [(0, "a", "a"), (43, "l", "r"), (101, "l", "l")],
        ),
    ],
)
def test_a_pick_by_how_far_to_the_side(arcs, bands):
    assert manifest.bands_of(arcs) == bands


SIDE = '[moves.side]\npick = [[128, 255, "right"], [0, 127, "left"]]\n'


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (
            THEN.replace("127", "99").replace("128", "100")
            + "[moves.o]\nanim = 9\nafter = 'turn'\n",
            "'turn' picks among more than left, right and ahead",
        ),
        (THEN + "[moves.o]\nanim = 9\nafter = 'turn'\n", "'turn' is a picker with an after"),
    ],
)
def test_a_picker_that_follows_is_checked(text, why):
    with pytest.raises(ManifestError, match=why):
        manifest.loads(MINIMAL + text)


def test_a_picker_does_not_count_among_the_own_moves():
    text = "".join(f"[moves.m{index}]\nanim = 9\n" for index in range(manifest.OWN_MOVES)) + PICKED
    with pytest.raises(ManifestError, match="own moves, the framework holds"):
        manifest.loads(MINIMAL + text)
    few = "".join(f"[moves.m{index}]\nanim = 9\n" for index in range(manifest.OWN_MOVES - 2))
    assert len(manifest.loads(MINIMAL + few + PICKED).moves) == manifest.OWN_MOVES + 1


def test_a_host_pair_move_has_no_pick():
    with pytest.raises(ManifestError, match="a picker is an own move"):
        manifest.loads(
            MINIMAL + PICKED + '[moves.p]\nmain = 1\nsub = 2\nanim = 4\npick = [[0, 255, "left"]]\n'
        )


@pytest.mark.parametrize(
    "extra",
    [
        "[clips.a]\nslot = 1\nstart = 0\nframes = 2\nlift = [0, 2047, -2047]\n",
        "[clips.a]\nslot = 1\nstart = 0\nframes = 4\n"
        "[clips.b]\nslot = 2\nsource = 1\nstart = 4\nframes = 4\n",
        MOVE + "claim = { main = [0, 7], sub = 1 }\n",
        MOVE + "claim = { main = [1], sub = 1 }\n"
        "[moves.n]\nmain = 2\nsub = 1\nanim = 5\nclaim = { main = [1], sub = 2 }\n",
        OWN + "after = 'n'\n[moves.n]\nmain = 2\nsub = 1\nanim = 5\n",
    ],
)
def test_bounds_pass(extra):
    manifest.loads(_with(extra))


@pytest.mark.parametrize(
    ("old", "how"),
    [
        ("[77, 75]", ": pass --replace Giadrome --replace Tigrex when you install it"),
        ("[6]", ": pass --replace 'Yian Kut-Ku' when you install it"),
        ("[]", ""),
    ],
)
def test_the_old_replace_key_is_refused_with_the_flag(old, how):
    text = manifest_head(name="x", model=100).replace("[port]\n", f"[port]\nreplace = {old}\n")
    with pytest.raises(ManifestError) as caught:
        manifest.loads(text)
    assert str(caught.value) == f"port.replace is chosen at the install now{how}; delete the key"


def test_brain_table_edits():
    text = (
        BRAIN + "[brain.combo]\nmine = ['slam', '1,2']\n"
        "[brain.cells.'58:09C70000']\nsaid = 'near'\n'58:09C70003' = 4\n"
        "'58:09C70009' = 'mine'\nmine = 4\n"
        "[brain.table.hurt]\nof = '58:09C70000'\nwhen = 'switch_hp 30'\n"
        "[brain.table.angry]\nof = '58:09C70000'\nwhen = 'if_enraged'\n"
    )
    port_manifest = manifest.loads(_with(text))
    assert port_manifest.brain.combo == {"mine": ["slam", "1,2"]}
    assert port_manifest.brain.cells == {
        "58:09C70000": {"said": "near", "58:09C70003": 4, "58:09C70009": "mine", "mine": 4}
    }
    again = manifest.loads(manifest.dumps(port_manifest))
    assert again == port_manifest and [*again.brain.table] == ["hurt", "angry"]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("[brain.table.hurt]\nat = 'x'\n", "has no at"),
        ("[brain.cells.'58:09C70000']\n'58:09C70003' = 33\n", "not 0 to 32"),
        ("[brain.cells.'58:09C70000']\n'58:09C70003' = 4.5\n", "58:09C70003"),
        ("[brain.cells.'58:09C70000']\nmine = 'slam'\n", "mine"),
        ("[brain.combo]\n'58:09C70000' = ['1,1']\n", "no name"),
        ("[brain.combo]\nmine = []\n", "no steps"),
    ],
)
def test_brain_table_edits_refused(text, why):
    with pytest.raises(manifest.ManifestError, match=why):
        manifest.loads(_with(BRAIN + text))
