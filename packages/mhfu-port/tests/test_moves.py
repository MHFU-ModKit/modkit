# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
from dataclasses import replace

import pytest
from mhfu import addresses, checkout, steering
from mhfu_port import behaviour, build, layout, manifest, moves, travel
from mhfu_port.manifest import ManifestError, Move, Swing
from mhfu_port.rig import Tip
from mhfu_port.testing import CHARGE_TIMING, FATIGUE_BASE, manifest_head, table_text

PORTS = checkout.ports()


def problems(*args):
    return [str(found) for found in moves.problems(*args)]


HEAD = (
    manifest_head()
    + table_text("clips.stamp", source=200)
    + table_text("clips.dash", slot=20)
    + table_text("clips.stop", slot=21)
    + table_text("moves.lunge", main=1, sub=4, clip="dash", claim=1)
)
OWN = """
[moves.stamp]
clip = "stamp"
after = "dash"
[[moves.stamp.attack]]
id = 6
frame = 56
end = 80
[moves.stamp.steer]
walls = false
[moves.dash]
clip = "dash"
length = 40
host_attacks = true
after = "lunge"
[moves.dash.steer]
turn = "hunter"
dir = 180.0
[moves.spin]
anim = 9
carrier = [0, 1]
[moves.spin.steer]
turn = "fixed"
angle = 90.0
frames = 50
"""


def _chain(first: int, y: int, *blocks: tuple[str, dict], play: str = "") -> str:
    """One path of the graph: blocks `b<first>` on, wired in order, the last playing `play`."""
    out = ""
    for place, (kind, params) in enumerate(blocks):
        last = place == len(blocks) - 1
        fields = {"next": [] if last else [f"b{first + place + 1}"], "play": [play] if last else []}
        out += table_text(
            f"behaviour.blocks.b{first + place}",
            kind=kind,
            at=[280 * place, y],
            **params,
            **{key: value for key, value in fields.items() if value},
        )
    return out


OWN += _chain(
    1,
    0,
    ("host_state", {"mains": [0]}),
    ("played_for", {"frames": 30}),
    ("distance", {"hi": 700}),
    ("cooldown", {"frames": 300}),
    play="stamp",
) + _chain(5, 200, ("hunter_moving", {"way": "away"}), ("limit", {"times": 2}), play="lunge")
OWN += table_text("behaviour.moves.dash", at=[0, 400], during=["b5"])
TURN = travel.Turn(4, (0, 0x2000, 0x4000), 0x4000, None)
LAYOUT = layout.Layout(
    {20: 20, 21: 21, 46: 200, 9: 9}, turns={46: TURN}, frames={46: 228, 20: 82, 21: 66, 9: 100}
)


def _manifest_with(extra: str = OWN) -> manifest.Manifest:
    return manifest.loads(HEAD + extra)


UNCUT = "sever_below = -1,"
"""What a module for a rig without a tail tip says, as most here are."""


def _body(text: str) -> list[str]:
    lines = [line.strip() for line in moves.BUILD.sub("", text).splitlines()]
    return [
        line
        for line in lines
        if line not in ("return {", "},", "}", "", UNCUT) and line[:2] != "--"
    ]


def test_build():
    text = moves.lua(_manifest_with(), LAYOUT, {6})
    built = moves.build_of(text)
    assert 0 < built < 1 << 31 and text.startswith("--") and "return {\n  build = 0x" in text
    assert moves.build_of(moves.lua(_manifest_with(), LAYOUT, {6})) == built
    assert moves.build_of(moves.lua(_manifest_with(OWN.replace("40", "41")), LAYOUT, {6})) != built
    assert moves.build_of("return {}") == 0


def test_lua():
    text = moves.lua(_manifest_with(), LAYOUT, {6})
    assert moves.module_name(_manifest_with()) == "z_moves.lua" and "GENERATED" in text
    assert _body(text) == [
        "moves = {",
        'lunge = { main = 1, sub = 4, clip = "dash", claim = { main = { 1 } } },',
        'stamp = { entry = 46, slot = 2, after = "dash", '
        'body = "{attacks={{56,6,80}},carrier={0,2},steer={walls=false,curve=@1}}" },',
        'dash = { entry = 20, slot = 0, after = "lunge", body = "{carrier={0,2},length=40,'
        'host_attacks=true,steer={walls=true,dir=180.0,turn=hunter}}" },',
        'spin = { entry = 9, slot = 1, body = "{carrier={0,1},'
        'steer={walls=true,turn=fixed,total=90.0,frames=50}}" },',
        'shared = { "000020004000" },',
        "rules = {",
        '{ play = "stamp", from_main = { 0 }, min_frames = 30, dist = { 0.0, 700.0 }, '
        "cooldown = 300 },",
        '{ play = "lunge", from = "dash", receding = true, count = 2 },',
    ]


SPAN = OWN.replace('after = "dash"\n', 'after = "dash"\nstart = 24\nstop = 86\n', 1)
"""The stamp playing its clip from frame 24 to 86, its attack at 56 to 80 inside."""


def test_start_and_stop_reach_the_module():
    text = moves.lua(_manifest_with(SPAN), LAYOUT, {6})
    assert "carrier={0,2},start=24,stop=86,steer={walls=false," in text
    assert "start=" not in moves.lua(_manifest_with(), LAYOUT, {6})


FLAME = "[[moves.stamp.flame]]\nframe = 57\nbone = 36\n"
FIRE = OWN.replace(
    "[moves.stamp.steer]",
    "[[moves.stamp.projectile]]\nframe = 60\nbone = 34\npitch = 40\nyaw = -27\n"
    + FLAME
    + "[moves.stamp.steer]",
)


def test_projectiles_and_flames_reach_the_module():
    text = moves.lua(_manifest_with(FIRE), LAYOUT, {6})
    assert (
        "{attacks={{56,6,80}},projectiles={{60,0,34,0,40,-27}},flames={{57,2,36}},carrier" in text
    )


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (FIRE.replace("frame = 60", "frame = 228"), "frame 228 is past the clip's 228"),
        (FIRE.replace("bone = 34", "bone = 34\nkind = 5"), "kind 5 is not one a port can fire"),
        (
            FIRE.replace("frame = 57", "frame = 228"),
            r"flame\[0\]: frame 228 is past the clip's 228",
        ),
    ],
)
def test_a_launch_the_game_cannot_carry(extra: str, why: str):
    with pytest.raises(ManifestError, match=why):
        moves.check(_manifest_with(extra), LAYOUT, {6})


@pytest.mark.parametrize(("kind", "needed"), [(0, 3), (11, 3), (12, 3), (13, 7), (15, 3)])
def test_a_projectile_needs_its_meshes(kind: int, needed: int):
    firing = _manifest_with(FIRE.replace("bone = 34", f"bone = 34\nkind = {kind}"))
    moves.check(firing, LAYOUT, {6}, needed)
    with pytest.raises(ManifestError, match=f"kind {kind} draws {needed} meshes"):
        moves.check(firing, LAYOUT, {6}, needed - 1)


LOOK = FIRE.replace("bone = 34", 'bone = 34\nkind = 15\nmesh = "ball"') + (
    "[effect_meshes.ball]\nsource = 1\n"
)


def test_what_a_projectile_flies_as_reaches_the_module():
    text = moves.lua(_manifest_with(LOOK), LAYOUT, {6}, effect_slots={"ball": 3})
    assert "projectile_meshes = { { 15, 3 } }," in text
    assert "projectile_meshes" not in moves.lua(_manifest_with(FIRE), LAYOUT, {6})


def test_a_fireball_takes_its_look_by_slot():
    with pytest.raises(ManifestError, match="kind 0 always draws meshes 0 and 1"):
        moves.check(_manifest_with(LOOK.replace("kind = 15", "kind = 0")), LAYOUT, {6})


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (LOOK.replace('mesh = "ball"', 'mesh = "bal"'), "no effect_meshes.bal"),
        (LOOK.replace("source = 1", "source = -1"), "source is 0 or more"),
        (LOOK.replace("source = 1", "source = 1\nsize = 0.0"), "size is over 0"),
        (LOOK.replace("source = 1", "source = 1\nslot = 256"), "slot is 0..255"),
        (
            LOOK + "slot = 2\n[effect_meshes.other]\nsource = 1\nslot = 2\n",
            "slot 2 is effect_meshes.ball",
        ),
        (
            LOOK.replace(
                FLAME, "[[moves.stamp.projectile]]\nframe = 61\nbone = 34\nkind = 15\n", 1
            ),
            "kind 15 has mesh 'ball' in another projectile",
        ),
    ],
)
def test_a_look_the_manifest_refuses(extra: str, why: str):
    with pytest.raises(ManifestError, match=why):
        _manifest_with(extra)


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        (FIRE.replace("bone = 34", "bone = 0"), "bone 1..255"),
        (FIRE.replace("pitch = 40", "pitch = 91"), "pitch is"),
        (FIRE.replace("yaw = -27", "yaw = 180"), "yaw is"),
        (FIRE.replace("yaw = -27", "yaw = 0\nvariant = 255"), "variant is"),
        (
            FIRE.replace('after = "dash"', 'after = "dash"\nstart = 24\nstop = 59', 1).replace(
                "end = 80", "end = 58"
            ),
            "frame 60 is outside start to stop",
        ),
        (
            FIRE.replace("[moves.stamp.steer]", FLAME * 2 + "[moves.stamp.steer]"),
            "4 attacks, projectiles and flames together",
        ),
        (FIRE.replace("bone = 36", "bone = 36\nkind = 3"), "kind is 1 or 2"),
    ],
)
def test_a_launch_the_manifest_refuses(extra: str, why: str):
    with pytest.raises(ManifestError, match=why):
        _manifest_with(extra)


def test_a_derived_moves_span_is_checked_here():
    """Derived moves never go through the manifest's load: `problems` is what refuses them."""
    port_manifest = _manifest_with(SPAN)
    move = port_manifest.moves["stamp"]
    assert problems(port_manifest, LAYOUT, {6}) == []
    move.start, move.stop = 90, 80
    found = problems(port_manifest, LAYOUT, {6})
    assert found == [
        "moves.stamp: stop 80 is not after start 90",
        "moves.stamp.attack[0]: frame 56 is before start 90",
    ]
    move.start, move.stop = 300, 0
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.stamp: start 300 is past the clip's 228 frames",
        "moves.stamp.attack[0]: frame 56 is before start 300",
    ]
    with pytest.raises(ManifestError, match="start 300 is past"):
        moves.check(port_manifest, LAYOUT, {6})


def test_steer_window():
    hunter = OWN.replace(
        'turn = "hunter"\ndir = 180.0', 'turn = "hunter"\nrate = 546\nwindow = [10, 40]'
    )
    text = moves.lua(_manifest_with(hunter), LAYOUT, {6})
    assert "steer={walls=true,turn=hunter,rate=546,window={10,40}}" in text
    assert "window" not in moves.lua(_manifest_with(), LAYOUT, {6})


JUMP = (
    OWN
    + """
[moves.jump]
anim = 9
carrier = [0, 1]
travel = [[0, 0], [-2.5, 40.25], [3, 100]]
[moves.jump.lunge]
window = [0, 32]
near = 400
span = 1800
base = -700
range = 1800
[moves.jump.steer]
turn = "fixed"
angle = 90.0
window = [10, 40]
"""
)


def test_travel_lunge_and_fixed_window():
    text = moves.lua(_manifest_with(JUMP), LAYOUT, {6})
    assert (
        "steer={walls=true,turn=fixed,total=90.0,window={10,40},travel=@2,"
        "lunge={window={0,32},near=400.0,span=1800.0,base=-700.0,range=1800.0}}}" in text
    )
    assert 'shared = { "000020004000", "00000000fff600a1000c0190" },' in text
    plain = moves.lua(_manifest_with(), LAYOUT, {6})
    assert "travel=" not in plain and "lunge={window" not in plain
    assert "total=90.0,frames=50}" in plain  # a fixed turn without a window: its frames


def test_travel_the_move_player_can_carry_is_not_refused():
    port_manifest = _manifest_with(JUMP)
    assert problems(port_manifest, LAYOUT, {6}) == []
    port_manifest.moves["jump"].travel = [(0.0, 0.0)] * 51  # frames 0, 2 .. 100: the clip's last
    assert problems(port_manifest, LAYOUT, {6}) == []


def _refused(**fields: object) -> list[str]:
    port_manifest = _manifest_with(JUMP)
    for key, value in fields.items():
        setattr(port_manifest.moves["jump"], key, value)
    return problems(port_manifest, LAYOUT, {6})


def test_travel_past_the_clip_is_refused():
    # one may be past it: the AI frame that ends the clip's
    found = _refused(travel=[(0.0, 0.0)] * 53)
    assert found == ["moves.jump.travel: its 53 samples reach frame 104, past the clip's 100"]
    found = _refused(travel=[(0.0, 0.0)] * 41, start=24)
    assert "moves.jump.travel: its 41 samples reach frame 104, past the clip's 100" in found


def test_travel_the_move_player_cannot_hold_is_refused():
    count = moves.SAMPLES + 1
    big = _refused(travel=[(0.0, 0.0)] * count)
    assert f"moves.jump.travel: {count} travel samples, a move holds {moves.SAMPLES}" in big
    assert "a travel sample holds" in _refused(travel=[(0.0, 9000.0)])[0]


def test_a_lunge_outside_its_moves_span_is_refused():
    lunge = _manifest_with(JUMP).moves["jump"].lunge
    assert lunge is not None
    for window, why in [((0, 101), "(0, 101) is outside [0, 100]"), ((5, 5), "not 0 <= lo < hi")]:
        assert why in _refused(lunge=dataclasses.replace(lunge, window=window))[0]
    assert "(0, 32) is outside [0, 30]" in _refused(lunge=lunge, stop=30)[0]
    assert "(0, 32) is outside [24, 100]" in _refused(lunge=lunge, start=24)[0]
    for field, value in (("span", 0.0), ("near", -1.0), ("base", float("inf"))):
        lunge = _manifest_with(JUMP).moves["jump"].lunge
        assert lunge is not None
        assert "span above 0" in _refused(lunge=dataclasses.replace(lunge, **{field: value}))[0]


def test_a_fixed_window_outside_its_moves_span_is_refused():
    port_manifest = _manifest_with(JUMP)
    move = port_manifest.moves["jump"]
    move.stop = 30
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.jump.lunge: window (0, 32) is outside [0, 30]",
        "moves.jump.steer: fixed window (10, 40) is outside [0, 30]",
    ]
    move.stop, move.start = 0, 12
    assert "fixed window (10, 40) is outside [12, 100]" in problems(port_manifest, LAYOUT, {6})[1]
    move.start = 0
    move.steer.window = (10, 101)
    assert "(10, 101) is outside [0, 100]" in problems(port_manifest, LAYOUT, {6})[0]


def test_hunter_windows_are_not_held_to_the_span():
    """Only a fixed turn's window must lie inside [start, stop]: the hunter turn's is as before."""
    port_manifest = _manifest_with(JUMP)
    move = port_manifest.moves["jump"]
    move.steer.turn, move.steer.window, move.steer.angle, move.stop = "hunter", (10, 400), None, 30
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.jump.lunge: window (0, 32) is outside [0, 30]"
    ]


def test_pools_of_samples_and_lunges():
    lay = layout.Layout({}, frames={9: 400})
    count = moves.SAMPLE_POOL // moves.SAMPLES + 1
    many = "".join(
        f"[moves.t{index}]\nanim = 9\ncarrier = [0, 1]\ntravel = "
        f"{[[index + 1, 0]] * moves.SAMPLES}\n"
        for index in range(count)
    )
    assert problems(_manifest_with(many), lay, {6}) == [
        f"moves: the own moves' travel needs {moves.SAMPLES * count} samples, the framework holds "
        f"{moves.SAMPLE_POOL}"
    ]
    lunge_count = moves.LUNGES + 1
    lunging = "".join(
        f"[moves.l{index}]\nanim = 9\ncarrier = [0, 1]\n[moves.l{index}.lunge]\nwindow = [0, 9]\n"
        f"near = {index + 1}\nspan = 1\nbase = 0\nrange = 1\n"
        for index in range(lunge_count)
    )
    assert problems(_manifest_with(lunging), lay, {6}) == [
        f"moves: {lunge_count} lunges, the framework holds {moves.LUNGES}"
    ]


def test_runs_the_registry_holds_twice_count_once():
    lay = layout.Layout({}, frames={9: 400})
    count = max(moves.SAMPLE_POOL // moves.SAMPLES, moves.LUNGES) + 1
    same = "".join(
        f"[moves.t{index}]\nanim = 9\ncarrier = [0, 1]\ntravel = {[[1, 2]] * moves.SAMPLES}\n"
        f"[moves.t{index}.lunge]\nwindow = [0, 9]\nnear = 1\nspan = 1\nbase = 0\nrange = 1\n"
        for index in range(count)
    )
    assert problems(_manifest_with(same), lay, {6}) == []
    held = moves.pools(_manifest_with(same), lay)
    assert (len(held.samples), len(held.lunges)) == (moves.SAMPLES, 1)


def test_pools_place_a_run_where_the_pool_holds_it():
    pools = moves.Pools()
    one, two = Swing("hunter", 1), Swing("hunter", 2)
    for _ in range(2):
        first = pools.add([1, 2, 3], [(0, 0), (1, 1)], b"a", [5, 6, 7], [one, two])
        assert first == (0, 0, 0, 0, 0)
    assert pools.add([2, 3], [(1, 1)], b"b", [6, 7], [two]) == (1, 1, 1, 1, 1)
    assert pools.add([3, 4], [(0, 0), (2, 2)], None, [7, 8], [two, one]) == (3, 2, None, 3, 2)
    assert pools.add([3], [(2, 2)], b"a") == (2, 3, 0, 0, 0)
    assert pools.add([], []) == (0, 0, None, 0, 0)
    assert pools.extras == [one, two, two, one]
    assert (pools.keys, pools.samples, pools.lunges, pools.turns) == (
        [1, 2, 3, 3, 4],
        [(0, 0), (1, 1), (0, 0), (2, 2)],
        [b"a", b"b"],
        [5, 6, 7, 7, 8],
    )


AIMED = (
    OWN
    + """
[moves.turn]
anim = 9
carrier = [0, 2]
blend = 6
speeds = [[0, 90], [59, 80]]
along = "target"
hand = "3333366799a99999"
after = "dash"
travel = [[0.0, 0.0], [1.0, -2.0]]
code_turn = [0, 3000, -2, 32767, -32768]
[moves.turn.steer]
turn = "aim"
settles = 4
slides = [[16385, 6.25, -14.5], [21846, 30.0, 4.25]]
[[moves.turn.steer.extra]]
turn = "hunter"
rate = 64
window = [12, 24]
hold = "stands"
[[moves.turn.steer.extra]]
turn = "away"
hold = "only"
"""
)
CODE = "code_turn = [0, 3000, -2, 32767, -32768]\n"
PER = steering.SCALE // 4
"""Sample units in a quarter of a world unit."""


def test_what_a_derived_move_says_reaches_the_module():
    text = moves.lua(_manifest_with(AIMED), LAYOUT, {6})
    [line] = [line for line in _body(text) if line.startswith("turn = ")]
    for part in (
        "blend=6",
        "hand=@2",
        'after = "dash"',
        "speeds={{0,90},{59,80}}",
        "along=target",
        "settles=4",
        f"slides={{{{16385,{25 * PER},{-58 * PER}}},{{21846,{120 * PER},{17 * PER}}}}}",
        "turn=aim",
        "code_turn=@4",
        "extras={{turn=hunter,rate=64,window={12,24},hold=stands},{turn=away,hold=only}}",
    ):
        assert part in line, line
    shared = '"3333366799a99999", "000000000004fff8", "00000bb8fffe7fff8000" },'
    assert f'shared = {{ "000020004000", {shared}' in text
    plain = moves.lua(_manifest_with(), LAYOUT, {6})
    for word in ("code_turn", "blend", "hand=", "speeds", "along", "settles", "extras", "=aim"):
        assert word not in plain


@pytest.mark.parametrize(
    ("arcs", "names", "line"),
    [
        ([[0, 127, "dash"], [128, 255, "stamp"]], 2, 'after = "dash", after_right = "stamp",'),
        (
            [[0, 47, "o"], [48, 127, "dash"], [128, 207, "stamp"], [208, 255, "o"]],
            3,
            'after = "dash", after_right = "stamp", after_ahead = "o", ahead = 48,',
        ),
    ],
)
def test_a_picker_that_follows_is_its_slots(arcs, names, line):
    """An own move goes on with the variant for the target's side, or for one ahead."""
    text = f"{OWN}[moves.side]\npick = {arcs}\n[moves.o]\nanim = 9\ncarrier = [0, 2]\n"
    port_manifest = _manifest_with(text + "[moves.p]\nanim = 9\ncarrier = [0, 2]\nafter = 'side'\n")
    assert moves.follows(port_manifest, "side") == ("dash", "stamp", "o")[:names]
    assert moves.follows(port_manifest, "dash") == ("dash",)
    assert line in moves.lua(port_manifest, LAYOUT, {6})


def test_an_aim_across_a_window_reaches_the_module():
    aim = 'turn = "aim"\n'
    text = AIMED.replace(CODE, "").replace(aim, aim + "window = [10, 22]\nangle = 120\n")
    out = moves.lua(_manifest_with(text), LAYOUT, {6})
    assert "turn=aim,total=120.0,window={10,22}" in out and "code_turn" not in out


def test_aim_needs_a_code_turn():
    with pytest.raises(ManifestError, match="moves.turn.steer: turn = aim needs a code_turn"):
        _manifest_with(AIMED.replace(CODE, ""))
    port_manifest = _manifest_with(AIMED)
    port_manifest.moves["turn"].code_turn = None  # a derived move never went through the load
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.turn.steer: turn = aim needs a code_turn or a window"
    ]


def test_code_turn_values_are_shorts():
    port_manifest = _manifest_with(AIMED)
    port_manifest.moves["turn"].code_turn = [0, 40000]
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.turn.code_turn: 40000 is past the +-32768 YAW units a code-turn value holds",
    ]


def test_the_player_holds_so_many_extra_turns_and_speeds():
    port_manifest = _manifest_with(AIMED)
    move = port_manifest.moves["turn"]
    move.steer.extras = [Swing("hunter", rate) for rate in range(1, steering.MOST_EXTRAS + 2)]
    move.speeds = [(frame, 90) for frame in range(steering.MOST_SPEEDS + 1)]
    found = problems(port_manifest, LAYOUT, {6})
    assert len(found) == 2 and all("moves.turn" in text for text in found)


def test_code_turn_past_the_clip_or_the_move_player_is_refused():
    port_manifest = _manifest_with(AIMED)
    move = port_manifest.moves["turn"]
    move.code_turn = [0] * 52  # frames 0, 2 .. 100, the clip's last, and the one that ends it
    assert problems(port_manifest, LAYOUT, {6}) == []
    move.code_turn = [0] * 53
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.turn.code_turn: its 53 values reach frame 104, past the clip's 100"
    ]
    move.start = 24
    move.code_turn = [0] * 41
    assert (
        "its 41 values reach frame 104, past the clip's 100"
        in problems(port_manifest, LAYOUT, {6})[0]
    )
    move.start, move.code_turn = 0, [0] * (moves.TURNS + 1)
    found = problems(port_manifest, LAYOUT, {6})
    assert f"moves.turn.code_turn: {moves.TURNS + 1} code-turn values, a move holds" in found[0]


def test_pool_of_code_turns():
    lay = layout.Layout({}, frames={9: 400})
    count = moves.TURN_POOL // moves.TURNS + 1
    many = "".join(
        f"[moves.t{index}]\nanim = 9\ncarrier = [0, 1]\ncode_turn = {[index + 1] * moves.TURNS}\n"
        for index in range(count)
    )
    assert problems(_manifest_with(many), lay, {6}) == [
        f"moves: the own moves' code turns need {moves.TURNS * count} values, the framework holds "
        f"{moves.TURN_POOL}"
    ]
    same = "".join(
        f"[moves.t{index}]\nanim = 9\ncarrier = [0, 1]\ncode_turn = {[7] * moves.TURNS}\n"
        for index in range(count)
    )
    assert problems(_manifest_with(same), lay, {6}) == []
    assert len(moves.pools(_manifest_with(same), lay).turns) == moves.TURNS


PAIRS = """
[brain]
donor = 23
splice = 'base_3'
entry = 'base_12'
[brain.pairs]
'7,13' = ['stamp', 'spin']
'7,15' = ['dash', 'stamp']
'7,16' = ['stamp', 'spin']
'7,17' = [[1, 2], 'stamp']
'7,18' = ['dash', [1, 4]]
'7,19' = 'stamp'
'7,20' = ['dash', 'stamp', 'spin']
"""


def test_combos_are_the_pairs_lists_of_two_own_moves():
    """Both moves own and with a slot: a host pair or a list of three is none, a pair listed twice
    is one combo; sorted, its number is its place."""
    port_manifest = _manifest_with(OWN + PAIRS)
    assert moves.combos(port_manifest) == [("dash", "stamp"), ("stamp", "spin")]
    assert moves.combo_id(port_manifest, "dash", "stamp") == 0
    assert moves.combo_id(port_manifest, "stamp", "spin") == 1
    assert [
        moves.combo_id(port_manifest, *combo)
        for combo in (("spin", "stamp"), ("dash", "lunge"), ("a", "b"))
    ] == [None] * 3
    assert problems(port_manifest, LAYOUT, {6}) == []
    text = moves.lua(port_manifest, LAYOUT, {6})
    listed = '{ 0, "dash", "stamp" }, { 1, "stamp", "spin" }'
    assert f"  combos = {{ {listed} }},\n  rules = {{" in text
    assert (
        "combos" not in moves.lua(_manifest_with(), LAYOUT, {6})
        and moves.combos(_manifest_with()) == []
    )


def test_a_derived_move_is_a_combos_member():
    """`own` stands for the move the build derives from the pair, here p3_7_21: an own move of the
    manifest the module is written from."""
    text = OWN + "[moves.p3_7_21]\nanim = 9\n" + PAIRS + "'7,21' = ['own', 'stamp']\n"
    assert ("p3_7_21", "stamp") in moves.combos(_manifest_with(text))


def test_a_turn_out_of_an_area_is_a_combo_without_a_first():
    port_manifest = _manifest_with(OWN + PAIRS)
    side = manifest.sided("stamp", "spin")
    port_manifest.moves[side] = manifest.Move(pick=[(0, 127, "stamp"), (128, 255, "spin")])
    assert port_manifest.brain is not None
    port_manifest.brain.leaving = manifest.Leaving("walk_0", 25, [], [side, "gone"])
    assert moves.combos(port_manifest)[0] == ("", side) and len(moves.combos(port_manifest)) == 3
    assert problems(port_manifest, LAYOUT, {6}) == []
    assert '{ 0, "", "stamp", "spin" }' in moves.lua(port_manifest, LAYOUT, {6})


def test_a_combos_first_rides_the_hub():
    port_manifest = _manifest_with(OWN + PAIRS)
    port_manifest.brain.pairs["7,13"] = ["spin", "stamp"]  # type: ignore[union-attr]  # spin rides (0, 1)
    assert ("spin", "stamp") in moves.combos(port_manifest)
    assert problems(port_manifest, LAYOUT, {6}) == [
        "moves.spin: the first of combo (spin, stamp) rides (0, 1), a combo's first rides the hub "
        "(0, 2)"
    ]


def test_more_combos_than_the_table_holds_are_refused():
    names = [f"m{index:02}" for index in range(14)]
    own = "".join(f"[moves.{name}]\nanim = 9\ncarrier = [0, 2]\n" for name in names)
    every = [
        (first_move, second_move)
        for first_move in names
        for second_move in names
        if first_move != second_move
    ][: moves.COMBOS + 1]
    pairs = "".join(
        f"'7,{index}' = ['{first_move}', '{second_move}']\n"
        for index, (first_move, second_move) in enumerate(every)
    )
    port_manifest = manifest.loads(
        HEAD + own + PAIRS.split("[brain.pairs]")[0] + "[brain.pairs]\n" + pairs
    )
    lay = layout.Layout({}, frames={9: 400})
    assert len(moves.combos(port_manifest)) == moves.COMBOS + 1
    assert problems(port_manifest, lay, {6}) == [
        f"moves: {moves.COMBOS + 1} combos, the framework holds {moves.COMBOS}"
    ]
    last = moves.combos(port_manifest)[-1]
    assert (
        moves.combo_id(port_manifest, *last) is None
        and moves.combo_id(port_manifest, *moves.combos(port_manifest)[0]) == 0
    )


TIP = Tip(((46, 42), (47, 42), (48, 43)), (0.0, 0.0, -705.0))


def test_tip():
    body = _body(moves.lua(_manifest_with(), LAYOUT, {6}, TIP))
    assert body[-1] == "tip = { { 46, 42 }, { 47, 42 }, { 48, 43 } },"
    assert not any(
        line.startswith("tip") for line in _body(moves.lua(_manifest_with(), LAYOUT, {6}))
    )


def test_look():
    look = {"joints": ((33, 39, 3641),), "clips": [(1001, 0.02)]}
    text = moves.lua(_manifest_with(), LAYOUT, {6}, None, None, None, look)
    assert _body(text)[-1] == (
        "look = { joints = { { 33, 39, 3641 } }, clips = { { 1001, 0.02 } } },"
    )


def test_fatigue():
    table = {**FATIGUE_BASE, "pairs": [[3, 3, 5]], "own": {"stamp": 15}}
    text = moves.lua(_manifest_with(), LAYOUT, {6}, None, table)
    assert _body(text)[-1] == (
        "fatigue = { max = 1000, starts = { 400, 600 }, tired = 2250, refill = 500, low_hp = 15, "
        "calm = true, pairs = { { 3, 3, 5 } }, own = { stamp = 15 } },"
    )
    plain = moves.lua(_manifest_with(), LAYOUT, {6})
    assert not any(line.startswith("fatigue") for line in _body(plain))
    assert moves.build_of(text) != moves.build_of(plain)


def test_charge():
    table = {
        "ups": {"stamp": [25, 35, 40, 55]},
        "transform": "dash",
        **CHARGE_TIMING,
    }
    text = moves.lua(_manifest_with(), LAYOUT, {6}, None, None, table)
    assert _body(text)[-1] == (
        'charge = { ups = { stamp = { 25, 35, 40, 55 } }, transform = "dash", chip_gauge = 5, '
        "chip_durability = 4, cooldown_up = 420, cooldown_out = 900, "
        "discharge = { { 4, 16 }, { 4, 30 } } },"
    )
    plain = moves.lua(_manifest_with(), LAYOUT, {6})
    assert not any(line.startswith("charge") for line in _body(plain))
    assert moves.build_of(text) != moves.build_of(plain)
    both = moves.lua(_manifest_with(), LAYOUT, {6}, None, {"max": 1000}, table)
    assert [line.split(" = ")[0] for line in _body(both)[-2:]] == ["fatigue", "charge"]


def test_graph_makes_the_same_module():
    port_manifest = _manifest_with()
    again = manifest.loads(manifest.dumps(port_manifest))
    assert again.behaviour.blocks and moves.lua(again, LAYOUT, {6}) == moves.lua(
        port_manifest, LAYOUT, {6}
    )


def test_rules_follow_the_canvas():
    port_manifest = _manifest_with()
    assert [rule.play for rule in behaviour.compile(port_manifest)] == ["stamp", "lunge"]
    port_manifest.behaviour.blocks["b1"].position = (0.0, 9999.0)
    text = moves.lua(port_manifest, LAYOUT, {6})
    assert _body(text)[-2].startswith('{ play = "lunge"')
    assert _body(text)[-1].startswith('{ play = "stamp"')


def test_curve_is_the_turns_module_entry():
    """The keys an own move turns by are the turns module's for its entry."""
    turns = layout.turns_lua(_manifest_with(), LAYOUT)
    assert f'[46] = "{moves.curve(_manifest_with(), "stamp", LAYOUT)}"' in turns
    assert moves.curve(_manifest_with(), "dash", LAYOUT) is None  # its entry does not turn


@pytest.mark.parametrize("turn", ["clip", "still", "hunter", "away", "fixed"])
def test_a_move_plays_its_clips_facing_whatever_its_turn_is(turn):
    """The clip's facing was taken out of its pose, so YAW has to play it in every mode."""
    port_manifest = _manifest_with()
    port_manifest.moves["stamp"].steer = manifest.Steer(
        turn=turn, angle=90.0 if turn == "fixed" else None, frames=20 if turn == "fixed" else None
    )
    text = moves.lua(port_manifest, LAYOUT, {6})
    (line,) = [x for x in _body(text) if x.startswith("stamp = ")]
    assert "curve=@1" in line and f'shared = {{ "{TURN.lua()}" }}' in text
    assert turn in ("clip", "still") or f"turn={turn}," in line


def test_slots_are_the_sorted_names():
    port_manifest = _manifest_with()
    assert moves.slots(port_manifest) == {"dash": 0, "spin": 1, "stamp": 2}
    port_manifest.moves["alpha"] = manifest.Move(anim=1)
    assert moves.slots(port_manifest) == {
        "alpha": 0,
        "dash": 1,
        "spin": 2,
        "stamp": 3,
    }  # a pair move has none


def test_slots_stop_at_the_registry():
    port_manifest = _manifest_with()
    for index in range(moves.SLOTS):
        port_manifest.moves[f"o{index:02}"] = manifest.Move(anim=index)
    assert (
        len(moves.slots(port_manifest)) == moves.SLOTS
        and max(moves.slots(port_manifest).values()) == moves.SLOTS - 1
    )
    assert (
        f"{moves.SLOTS + 3} own moves, the framework holds {moves.SLOTS}"
        in problems(port_manifest, LAYOUT, {6})[0]
    )


def test_hub():
    for species, pair in ((75, (0, 2)), (1, (0, 17))):
        port_manifest = manifest.loads(HEAD.replace("= 75", f"= {species}") + OWN)
        assert moves.carrier(port_manifest, "stamp") == pair
    port_manifest = manifest.loads(HEAD.replace("host_species = 75", "host_species = 2") + OWN)
    with pytest.raises(ManifestError, match="moves.stamp: no carrier, and species 2 has no row"):
        moves.check(port_manifest, LAYOUT)
    assert moves.carrier(port_manifest, "spin") == (0, 1)


def test_a_move_on_the_rathian():
    """Her hub, her attack spawner, and the action id that plays the clip's entry."""
    port_manifest = manifest.loads(HEAD.replace("host_species = 75", "host_species = 1") + OWN)
    lay = layout.Layout({20: 20, 21: 21, 5: 200, 9: 9}, turns={}, frames={5: 228, 20: 82})
    port_manifest.clips["stamp"].slot = 5
    text = moves.lua(port_manifest, lay, {6}, spawns=0x44)
    assert "stamp = { entry = 6, " in text and "carrier={0,17}" in text
    assert text.count("spawner=68") == 1  # the stamp's, the one with an attack


def test_spawner(data):
    assert moves.spawner(data.mhfu, 75) is None
    assert moves.spawner(data.mhfu, 1) == addresses.ATTACK_SPAWNERS


@pytest.mark.parametrize(
    ("extra", "lay", "known", "why"),
    [
        (
            OWN,
            layout.Layout({20: 20, 9: 9}),
            None,
            "moves.stamp: clip 'stamp' has no executor entry",
        ),
        (OWN, LAYOUT, {7}, r"moves.stamp.attack\[0\]: host species 75 has no attack record 6"),
        (
            OWN.replace("frame = 56\nend = 80", "frame = 228\nend = 240"),
            LAYOUT,
            None,
            "frame 228 is past the clip's 228",
        ),
        (
            OWN.replace("anim = 9\n", "anim = 9\nstart = 100\n"),
            LAYOUT,
            None,
            "spin: start 100 is past",
        ),
        (
            SPAN.replace("stop = 86", "stop = 293"),
            LAYOUT,
            None,
            "stop 293 is over 64 past the clip's",
        ),
        (SPAN.replace("stop = 86", "stop = 24"), LAYOUT, None, "stop 24 is not after start 24"),
        (
            SPAN.replace("start = 24", "start = 60"),
            LAYOUT,
            None,
            r"attack\[0\]: frame 56 is before",
        ),
        (SPAN.replace("stop = 86", "stop = 70"), LAYOUT, None, "lasts to 80, past stop 70"),
        (OWN, replace(LAYOUT, capacity=46), None, "entry 46 is past the host's 46"),
        (
            OWN,
            layout.Layout(LAYOUT.entries, turns={46: travel.Turn(600, (0,) * 301, 0, None)}),
            None,
            "the clip's turn has 301 keys, a move holds 256",
        ),
        (
            OWN
            + _chain(10, 400, ("on_flinch", {}), play="stamp")
            + _chain(11, 600, ("on_flinch", {}), play="spin"),
            LAYOUT,
            None,
            "ride 2 carriers",
        ),
    ],
)
def test_check(extra, lay, known, why):
    with pytest.raises(ManifestError, match=why):
        moves.lua(_manifest_with(extra), lay, known)


def test_pool():
    count = moves.POOL // 251 + 1
    lay = layout.Layout(
        {},
        capacity=100 + count,
        turns={100 + index: travel.Turn(500, (index,) * 251, 0, None) for index in range(count)},
    )
    many = "".join(
        f"[moves.s{index}]\nanim = {100 + index}\ncarrier = [0, 1]\n" for index in range(count)
    )
    with pytest.raises(
        ManifestError, match=f"need {251 * count} keys, the framework holds {moves.POOL}"
    ):
        moves.check(_manifest_with(many), lay)
    twice = "".join(f"[moves.s{index}]\nanim = 100\ncarrier = [0, 1]\n" for index in range(count))
    moves.check(_manifest_with(twice), lay)  # one turn run, held once


def test_manifest_limits():
    count = manifest.OWN_MOVES + 1
    many = "".join(f"[moves.o{index}]\nanim = {index}\n" for index in range(count))
    with pytest.raises(ManifestError, match=f"{count} own moves, the framework"):
        _manifest_with(many)


def test_mode_is_a_pairs():
    path = _chain(10, 400, ("host_state", {"mains": [1]}), ("mode", {"mode": 1}), play="spin")
    port_manifest = _manifest_with(OWN + path)
    with pytest.raises(ManifestError, match="mode is a pair's"):
        behaviour.compile(port_manifest)
    assert "mode is a pair's" in problems(port_manifest, LAYOUT, {6})[0]


def test_zinogre(data):
    port_manifest = manifest.load(PORTS / "zinogre.toml")
    built = build.build(port_manifest, data)
    text = moves.lua(port_manifest, built.layout, moves.records(data.mhfu, 75), built.rig.tip)
    assert "  tip = { { 46, 42 }, { 47, 42 }, { 48, 43 }, { 49, 44 }, { 50, 45 } },\n" in text
    own = {
        name: moves.entry(port_manifest, name, built.layout)
        for name, move in port_manifest.moves.items()
        if move.own
    }
    assert own == {
        "stamp": 46,
        "dash": 20,
        "dash_stop": 21,
        "turn_left_90": 9,
        "flinch_head": 101,
        "break_howl": 112,
        "notice_howl": 2,
        "topple_left": 103,
        "topple_left_2": 118,
        "topple_left_3": 108,
        "topple_right": 104,
        "topple_right_2": 117,
        "topple_right_3": 107,
    }
    assert built.layout.frames[46] == 228 and 6 in moves.records(data.mhfu, 75)
    curves = next(line for line in _body(text) if line.startswith("shared = "))
    assert f'"{built.layout.turns[46].lua()}"' in curves
    slots_by_name = moves.slots(port_manifest)
    assert sorted(slots_by_name.values()) == list(range(len(own))) and slots_by_name["stamp"] == 5
    assert 'stamp = { entry = 46, slot = 5, body = "{attacks={{56,6,80}},carrier={0,2},' in text
    assert "turn=fixed,total=90.0,frames=50" in text and "claim" not in text
    dash = next(line for line in text.splitlines() if line.strip().startswith("dash = {"))
    assert "after" not in dash, "the brain's pairs end the dash themselves"
    assert '{ play = "flinch_head", on = "part_broken", part = 0' in text
    assert '{ play = "topple_left", on = "part_broken", part = 4' in text
    assert "signal = 0" in text and "enrage" not in text and "var_add" not in text
    assert "  sever_below = 50,\n  tip = " in text and "natural_rage" not in text
    assert '{ no_play = true, on = "combat_entered", effects = { { "var_set", 0, 1 } }' in text
    assert "  vars = { in_combat = 0 },\n  signals = { roar = 0 },\n  sever_below" in text
    assert '{ play = "notice_howl", on = "noticed", force = true' in text
    assert "length=78,steer={walls=false" in text and 'after = "topple_left_2"' in text


def test_lua_key():
    assert [moves.lua_key(name) for name in ("stamp", "end", "a b", "repeat_")] == [
        "stamp",
        '["end"]',
        '["a b"]',
        "repeat_",
    ]


def test_events_and_force_reach_the_module():
    extra = OWN + _chain(10, 400, ("on_flinch", {"part": 0}), ("limit", {"times": 3}), play="stamp")
    extra += _chain(12, 600, ("on_noticed", {}), ("force", {}), play="stamp")
    body = _body(moves.lua(_manifest_with(extra), LAYOUT))
    assert body[-2:] == [
        '{ play = "stamp", on = "flinch", part = 0, count = 3 },',
        '{ play = "stamp", on = "noticed", force = true },',
    ]


def _board() -> manifest.Manifest:
    def blk(kind, y, nxt=(), play=(), **params):
        return behaviour.Block(kind, (0.0, y), params, list(nxt), list(play))

    port_manifest = _manifest_with()
    port_manifest.behaviour = behaviour.Behaviour(
        {
            "b1": blk("on_flinch", 0, ["b2"]),
            "b2": blk("counter_add", 0, counter="hits", by=2),
            "b3": blk("idle", 100, ["b4"]),
            "b4": blk("counter_is", 100, ["b5"], counter="hits", value=3),
            "b5": blk("flag_set", 100, play=["stamp"], flag="end"),
            "b6": blk("on_signal", 200, ["b7"], name="roar"),
            "b7": blk("hunter_side", 200, ["b8"], sides=["left", "behind"]),
            "b8": blk("monster_hp", 200, play=["dash"], lo=10, hi=60),
        }
    )
    return port_manifest


def test_the_board_reaches_the_module():
    body = _body(moves.lua(_board(), LAYOUT, {6}))
    assert body[-6:] == [
        "rules = {",
        '{ no_play = true, on = "flinch", effects = { { "var_add", 1, 2 } } },',
        '{ play = "stamp", from_main = { 0 }, conds = { { "var_at_least", 1, 3 } }, '
        'effects = { { "var_set", 0, 1 } } },',
        '{ play = "dash", signal = 0, conds = { { "side", 10, 0 }, { "hp_at_least", 0, 10 }, '
        '{ "hp_below", 0, 60 } } },',
        'vars = { ["end"] = 0, hits = 1 },',
        "signals = { roar = 0 },",
    ]


def test_the_gate_and_natural_rage_reach_the_module():
    port_manifest = _board()
    port_manifest.parts["tail"] = manifest.Part(3, severable=True, sever_below=50)
    port_manifest.behaviour.natural_rage = False
    body = _body(moves.lua(port_manifest, LAYOUT, {6}, TIP))
    assert body[-3:-1] == ["sever_below = 50,", "natural_rage = false,"]
    assert moves.sever_below(port_manifest, TIP) == 50


def test_the_defaults_leave_both_out():
    port_manifest = _manifest_with()
    port_manifest.parts["tail"] = manifest.Part(3, severable=True)
    body = _body(moves.lua(port_manifest, LAYOUT, {6}, TIP))
    assert not any(line.startswith(("sever_below", "natural_rage")) for line in body)


def test_a_rig_without_a_tip_is_never_cut():
    port_manifest = _manifest_with()
    assert UNCUT in moves.lua(port_manifest, LAYOUT, {6})
    assert UNCUT not in moves.lua(port_manifest, LAYOUT, {6}, TIP)
    port_manifest.parts["tail"] = manifest.Part(3, severable=True)
    with pytest.raises(ValueError, match="parts.tail is severable"):
        moves.lua(port_manifest, LAYOUT, {6})


def test_a_module_without_the_board_has_no_tables():
    body = _body(moves.lua(_manifest_with(), LAYOUT, {6}))
    assert not any(line.startswith(("vars", "signals")) for line in body)
    assert not any("conds" in line or "effects" in line or "no_play" in line for line in body)


def test_the_board_is_checked_with_the_rest():
    port_manifest = _board()
    for index in range(behaviour.BOARD_SIGNALS):
        name = f"s{index}"
        port_manifest.behaviour.blocks[name] = behaviour.Block(
            "on_signal", (0.0, 400.0 + index), {"name": name}, [], ["dash"]
        )
    count = behaviour.BOARD_SIGNALS + 1
    assert problems(port_manifest, LAYOUT, {6}) == [
        f"behaviour: {count} signals, the board holds 16"
    ]


def test_problems_lists_every_one():
    bad = OWN.replace("frame = 56\nend = 80", "frame = 228\nend = 240")
    found = problems(_manifest_with(bad), layout.Layout({20: 20, 9: 9}), {7})
    assert found == ["moves.stamp: clip 'stamp' has no executor entry in this build"]
    found = problems(_manifest_with(bad), LAYOUT, {7})
    assert [line.split(":")[0] for line in found] == ["moves.stamp.attack[0]"] * 2
    assert problems(_manifest_with(), LAYOUT, {6}) == []


def test_a_problem_says_rule_and_place_as_data():
    bad = OWN.replace("frame = 56\nend = 80", "frame = 228\nend = 240")
    port_manifest = _manifest_with(bad)
    port_manifest.moves["dash"].blend = 99
    port_manifest.moves["spin"].steer.turn = "aim"
    found = moves.problems(port_manifest, LAYOUT, {7})
    assert {(problem.code, problem.path) for problem in found} >= {
        ("MOVE_ATTACK_UNKNOWN", ("moves", "stamp", "attack", 0)),
        ("MOVE_ATTACK_PAST_CLIP", ("moves", "stamp", "attack", 0)),
        ("MOVE_MOTION", ("moves", "dash", "blend")),
        ("MOVE_MOTION", ("moves", "spin", "steer")),
    }


def _picked() -> manifest.Manifest:
    text = (
        OWN
        + PAIRS
        + """
[moves.turn_left]
anim = 9
[moves.turn_right]
anim = 8
[moves.turn]
pick = [[0, 127, "turn_left"], [128, 255, "turn_right"]]
"""
    )
    port_manifest = _manifest_with(text)
    port_manifest.brain.pairs["7,23"] = ["turn", "stamp"]  # type: ignore[union-attr]
    port_manifest.brain.pairs["7,24"] = ["turn", "dash"]  # type: ignore[union-attr]
    return port_manifest


def test_a_picker_has_no_slot_and_is_no_part_of_the_module():
    port_manifest = _picked()
    assert "turn" not in moves.slots(port_manifest) and {"turn_left", "turn_right"} <= set(
        moves.slots(port_manifest)
    )
    assert moves.picks(port_manifest) == {"turn": port_manifest.moves["turn"]}
    lay = layout.Layout(
        {20: 20, 21: 21, 46: 200, 9: 9, 8: 8},
        turns={46: TURN},
        frames={8: 100, 9: 100, 46: 228, 20: 82, 21: 66},
    )
    assert problems(port_manifest, lay, {6}) == []
    text = moves.lua(port_manifest, lay, {6})
    assert "turn_left = " in text and "turn_right = " in text and "    turn = " not in text
    assert "pick" not in text


def test_a_list_of_a_picker_and_an_own_move_is_a_combo_of_each_variant():
    port_manifest = _picked()
    assert [
        combo for combo in moves.combos(port_manifest) if "stamp" in combo or "dash" in combo
    ] == [
        ("dash", "stamp"),
        ("stamp", "spin"),
        ("turn_left", "dash"),
        ("turn_left", "stamp"),
        ("turn_right", "dash"),
        ("turn_right", "stamp"),
    ]
    ids = moves.combo_ids(port_manifest)
    assert ids == {
        combo: moves.combo_id(port_manifest, *combo) for combo in moves.combos(port_manifest)
    }
    assert ids["turn_left", "stamp"] < ids["turn_right", "dash"]
    assert sorted(ids.values()) == [*range(len(ids))]


def test_what_follows_a_picker_is_a_combo_of_each_variant():
    """A picker's own `after` in the brain, here a picker of two halves itself."""
    port_manifest = _picked()
    port_manifest.moves["side"] = Move(pick=[(0, 127, "dash"), (128, 255, "stamp")])
    port_manifest.moves["turn"].after = "side"
    port_manifest.brain.pairs = {"7,1": "turn"}  # type: ignore[union-attr]
    assert moves.combos(port_manifest) == [("turn_left", "side"), ("turn_right", "side")]
    lay = dataclasses.replace(LAYOUT, frames={**LAYOUT.frames, 8: 100})
    listed = '{ 0, "turn_left", "dash", "stamp" }, { 1, "turn_right", "dash", "stamp" }'
    assert f"combos = {{ {listed} }}" in moves.lua(port_manifest, lay, {6})
