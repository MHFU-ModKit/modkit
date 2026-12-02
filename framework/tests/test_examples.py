# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The example mods on the simulator: their events fired, their effects asserted."""

import math
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from mhfu_sim.world import World

LUA = Path(__file__).parents[1] / "lua"
TIGREX, GIADROME, POPO = 0x4B, 0x4D, 0x46
ENT = addresses.RAM.start + 0x100000
QUEST = addresses.RAM.start + 0x200000
SPIN = 43


def load_example(world: World, name: str) -> None:
    """Loads examples/<name>.lua as a mod."""
    assert world.load(LUA / "examples" / f"{name}.lua"), world.log


def set_timer(world: World, frames: int) -> None:
    world.memory.write_u32(addresses.QUEST_SINGLETON + addresses.QUEST.TIMER, frames)


def test_action_override_pulses(world: World) -> None:
    tigrex = world.spawn("Tigrex")
    load_example(world, "action_override")

    def action() -> Any:
        return world.fire("on_bigmonster_action", entity=tigrex, type=TIGREX, action_id=5)

    set_timer(world, 90000)
    assert action() == SPIN
    set_timer(world, 90000 - 299)
    assert action() is None
    set_timer(world, 90000 - 300)
    assert action() == SPIN
    assert "[action_override] a1 5 -> 43 (spin)" in world.log


def test_action_override_leaves_the_rest(world: World) -> None:
    giadrome, tigrex = world.spawn("Giadrome"), world.spawn("Tigrex")
    load_example(world, "action_override")
    assert world.fire("on_bigmonster_action", entity=giadrome, type=GIADROME, action_id=5) is None
    tigrex.section = 1  # not the player's section
    assert world.fire("on_bigmonster_action", entity=tigrex, type=TIGREX, action_id=5) is None


def test_action_override_clears_the_freeze_gate(world: World) -> None:
    tigrex = world.spawn("Tigrex")
    load_example(world, "action_override")
    gate = tigrex.base + addresses.ENTITY.FREEZE_GATE
    world.memory.write_u32(gate, 0x10107)
    assert world.fire("on_bigmonster_action", entity=tigrex, type=TIGREX, action_id=5) == SPIN
    assert world.memory.u32(gate) == 0x7


@pytest.mark.parametrize(
    ("monsters", "done"),
    [({TIGREX}, ["add"]), ({GIADROME}, ["replace", "add"]), ({POPO}, [])],
)
def test_second_monster_adds_a_tigrex(world: World, monsters: set[int], done: list[str]) -> None:
    load_example(world, "second_monster")
    quest, did = set(monsters), []

    def replace(_quest: int, old: int, new: int) -> bool:
        quest.discard(old)
        quest.add(new)
        did.append("replace")
        return True

    def add(_quest: int, mon: int) -> bool:
        did.append("add")
        return mon == TIGREX

    world.stub("quest_has", lambda _quest, mon: mon in quest)
    world.stub("quest_replace_monster", replace)
    world.stub("quest_add_monster", add)
    world.fire("on_quest_targets_building", quest=QUEST)
    assert did == done
    assert ("[second_monster] added a second Tigrex" in world.log) == bool(done)


def test_second_monster_logs_tigrex_spawns(world: World) -> None:
    load_example(world, "second_monster")
    world.fire("on_bigmonster_spawn", ent=ENT, species=POPO, slot=1, health=100)
    world.fire("on_bigmonster_spawn", ent=ENT, species=TIGREX, slot=2, health=3200)
    assert world.log[-1] == "[second_monster] Tigrex in slot 2, hp 3200"


def test_ported_brute_reports_section_changes(world: World) -> None:
    load_example(world, "ported_brute")
    brute = world.lua.eval('require("mhfu_port").ports.brute_tigrex')
    for state in (
        {"same_section": False, "dist": 9000},
        {"same_section": True, "dist": 2000.4},
        {"same_section": True, "dist": 1500},
        {"same_section": False, "dist": 4000},
    ):
        brute._brain(world.lua.table_from(state))
    world.advance(0.5)  # the port writes its log lines on a tick
    assert [line for line in world.log if "[ported_brute]" in line] == [
        "[ported_brute] in your section, 2000 units away",
        "[ported_brute] left your section",
    ]


def test_ported_brute_loads_on_mhfu_port(world: World) -> None:
    load_example(world, "ported_brute")
    ((fid, pac, orig),) = world.calls("inject_relocate")
    assert fid == 6186
    assert pac.endswith("/brute_tigrex.bin") and orig.endswith("/file_06185.bin.orig")


def test_ported_zinogre_dashes_at_a_far_hunter(world: World) -> None:
    world.lua.execute(
        "package.loaded.zinogre_moves = { moves = { dash = { entry = 20, carrier = { 0, 2 },"
        ' steer = { walls = true }, after = "dash_stop" },'
        " dash_stop = { entry = 21 } }, rules = {} }"
    )
    load_example(world, "ported_zinogre")
    zin = world.lua.eval('require("mhfu_port").ports.zinogre')
    world.stub("em_installed", lambda: True)
    world.stub("em_play", lambda *_args: True)  # the move starts
    zin.ent, zin._native_armed = ENT, True
    state = {"native": True, "dist": 2000.0, "px": 1.0, "pz": 2.0, "tick": 100}
    zin._brain(world.lua.table_from({**state, "dist": 900.0}))
    zin._brain(world.lua.table_from(state))
    zin._brain(world.lua.table_from({**state, "tick": 110}))  # within the gap
    assert world.calls("em_play") == [(ENT, 0, False)]


PORT = Path(__file__).parents[2] / "ports" / "zinogre.toml"
FOLLOWER_CLIPS = ("idle", "start_walk_forward", "stop_walk_forward", "walk_forwards_faster")
FOLLOWER_CLIPS += ("turn_right", "turn_left")
HUNTER = int(addresses.PLAYER_ENTITY) + addresses.ENTITY.TRANSLATION  # x at +0, z at +8
HUNTER_YAW = int(addresses.PLAYER_ENTITY) + addresses.ENTITY.YAW
SIZE = 0.3  # the follower's distances scale with it
# 150 deg/s, a quarter turn in 50 frames
WALK_RATE, TURN_RATE = 910, 327
SIDE, SLIDE, ARRIVE_MIN = 500 * SIZE, 570 * SIZE, 300 * SIZE  # beside the hunter; the stop
FAR, FASTER, PACE, TURN_DIST = 1200 * SIZE, 1800 * SIZE, 800 * SIZE, 240 * SIZE
V_FAST, RUN = 650 * SIZE, 174.0  # the faster walk's loop; the hunter's run, units/s


def zinogre_clips() -> dict[str, int]:
    """The entries `mhfu-port inject` writes to zinogre_clips.lua: a pinned clip's `slot`, else
    the entry of its MHP3rd id `source`, where a clip below the host's 123 entries sits."""
    clips = tomllib.loads(PORT.read_text(encoding="utf-8"))["clips"]
    return {name: clips[name].get("slot", clips[name].get("source")) for name in FOLLOWER_CLIPS}


CLIPS = zinogre_clips()
IDLE, START, STOP, FAST = (CLIPS[name] for name in FOLLOWER_CLIPS[:4])
TURN_R, TURN_L = CLIPS["turn_right"], CLIPS["turn_left"]


def place(dist: float, off: float = 0.0, yaw: int = 0) -> tuple[float, float]:
    """A point `dist` from an NPC at the origin facing `yaw`, `off` degrees toward its left."""
    bearing = math.radians(yaw * 360 / 0x10000 + off)
    return dist * math.sin(bearing), dist * math.cos(bearing)


class Follower:
    """village_follower over a stubbed village. tick() sets what npc_status, the hunter and the
    camera read, runs one 2 Hz tick and returns the (npc_play, npc_face) calls it made; its
    npc_arrive and npc_speed calls land in `arrived` and `speeds`, the clip speed in `speed`, and
    `order` names every order of the tick."""

    def __init__(self, world: World, *, settle: bool = True) -> None:
        fields = ", ".join(f"{name} = {clip}" for name, clip in CLIPS.items())
        world.lua.execute(f"package.loaded.zinogre_clips = {{ {fields} }}")
        self.world = world
        self.status: dict[str, Any] | None = None
        self.frames = 0
        self.speed = 1.0
        self.orders: list[tuple[Any, ...]] = []
        world.stub("npc_add", lambda _pac, _opts: 0)
        world.stub("npc_status", lambda _slot: self.status)
        for name in ("npc_play", "npc_face", "npc_arrive", "npc_speed"):
            world.stub(name, self._recorder(name))
        load_example(world, "village_follower")
        self.added = world.calls("npc_add")
        if settle:
            self.tick(frames=3)

    def _recorder(self, name: str) -> Callable[..., None]:
        def record(*args: Any) -> None:
            self.orders.append((name, *args))

        return record

    def calls(self, name: str) -> list[tuple[Any, ...]]:
        """The arguments of the tick's calls to `name`."""
        return [order[1:] for order in self.orders if order[0] == name]

    def tick(
        self,
        *,
        entry: int = IDLE,
        hunter_position: tuple[float, float] = (0.0, 180.0),
        npc: tuple[float, float] = (0.0, 0.0),
        yaw: int = 0,
        hyaw: float = 0.0,
        eye: tuple[float, float] | None = None,
        frames: int | None = None,
        shown: bool = True,
        **status: Any,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        """at: the hunter, facing `hyaw` degrees; npc: the NPC, facing `yaw`; eye: the camera, by
        default 300 behind the hunter, where neither side is farther from it."""
        self.frames = self.frames + 15 if frames is None else frames
        memory = self.world.memory
        memory.write_f32(HUNTER, hunter_position[0])
        memory.write_f32(HUNTER + 8, hunter_position[1])
        memory.write_u16(HUNTER_YAW, round(hyaw * 0x10000 / 360) % 0x10000)
        if eye is None:
            angle = math.radians(hyaw)
            eye = (
                hunter_position[0] - 300 * math.sin(angle),
                hunter_position[1] - 300 * math.cos(angle),
            )
        for offset, value in enumerate((eye[0], 300.0, eye[1])):
            memory.write_f32(addresses.CAM_VIEW_EYE + 4 * offset, value)
        fields = {"object": ENT, "frames": self.frames, "entry": entry, "playing": True}
        dist = math.dist(hunter_position, npc)
        fields |= {"yaw": yaw, "x": npc[0], "y": 0.0, "z": npc[1], "dist": dist} | status
        self.status = fields if shown else None
        self.orders = []
        self.world.advance(0.5)
        self.arrived = self.calls("npc_arrive")
        self.speeds = self.calls("npc_speed")
        self.speed = self.speeds[-1][1] if self.speeds else self.speed
        return self.calls("npc_play"), self.calls("npc_face")

    def still(self, **kwargs: Any) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        """Two ticks with nothing moving; the second's calls."""
        self.tick(**kwargs)
        return self.tick(**kwargs)

    def run(
        self, ticks: int, *, hunter_position: tuple[float, float], speed: float = RUN, **kwargs: Any
    ) -> Any:
        """`ticks` ticks of a hunter running from `hunter_position` along +z; the last one's
        calls."""
        for index in range(ticks):
            out = self.tick(
                hunter_position=(hunter_position[0], hunter_position[1] + index * speed / 2),
                **kwargs,
            )
        return out


def test_follower_adds_a_small_zinogre(world: World) -> None:
    ((pac, opts),) = Follower(world, settle=False).added
    assert pac.endswith("/mhfu_framework/inject/zinogre.bin")
    assert (opts["size"], opts["right"]) == (SIZE, SIDE)


def test_follower_adds_once_per_boot(world: World) -> None:
    follower = Follower(world, settle=False)
    load_example(world, "village_follower")  # a hot reload
    assert len(world.calls("npc_add")) == 1 and follower.added
    assert world.lua.eval("type(mhfu_tick)") == "function"


def test_follower_starts_at_clip_speed_1(world: World) -> None:
    """C keeps the clip speed over a hot reload: each load sets it back."""
    Follower(world, settle=False)
    load_example(world, "village_follower")
    assert world.calls("npc_speed") == [(0, 1), (0, 1)]


@pytest.mark.parametrize("fail", ["add", "clips"])
def test_follower_failure_does_nothing(world: World, fail: str) -> None:
    if fail == "add":
        fields = ", ".join(f"{name} = 1" for name in CLIPS)
        world.lua.execute(f"package.loaded.zinogre_clips = {{ {fields} }}")
        world.stub("npc_add", lambda _pac, _opts: (None, "extra RAM is short"))
    load_example(world, "village_follower")
    assert world.lua.eval("mhfu_tick") is None
    (line,) = world.log
    assert line.startswith("[village_follower] " + ("npc_add failed" if fail == "add" else "needs"))


@pytest.mark.parametrize("gone", [{"shown": False}, {"object": 0}])
def test_follower_waits_without_an_object(world: World, gone: dict[str, Any]) -> None:
    follower = Follower(world)
    assert follower.tick(hunter_position=place(480), **gone) == ([], [])


def test_follower_stands_on_spawn(world: World) -> None:
    follower = Follower(world, settle=False)
    assert follower.tick(frames=3, entry=0, hunter_position=place(480)) == (
        [(0, IDLE, 0)],
        [(0, "still")],
    )


def stop(dist: float) -> tuple[Any, ...]:
    """The npc_arrive call that stops a walk `dist` short of its aim."""
    return (0, pytest.approx(dist, abs=0.5), STOP, 6, IDLE)


def test_follower_walks_to_a_far_hunter(world: World) -> None:
    follower = Follower(world)
    assert follower.still(hunter_position=place(420)) == (
        [(0, START, 6)],
        [(0, "hunter", SIDE, 0, WALK_RATE)],
    )
    assert (
        follower.arrived == [stop(SLIDE)] and follower.speed == 1
    )  # a still hunter: the clips' own speed
    assert world.log[-1] == "[village_follower] walk, 420 away"
    assert follower.tick(entry=START, hunter_position=place(420), npc=(0, 50)) == (
        [],
        [],
    )  # it walks on by itself
    assert follower.arrived == [stop(SLIDE)]  # the stop, re-armed for where the hunter is now


@pytest.mark.parametrize(("moved", "play"), [(0.0, None), (90.0, None), (150.0, FAST)])
def test_follower_follows_a_hunter_who_moved_off(world: World, moved: float, play: Any) -> None:
    """Inside FAR: followed once the hunter moved MOVED from where it came to rest; at 300/s, its
    aim past PACE, on the faster walk."""
    follower = Follower(world)
    follower.tick(hunter_position=(0.0, 180.0))  # at rest
    plays, _ = follower.tick(hunter_position=(0.0, 180.0 + moved), npc=(0.0, moved - 90.0))
    assert [played[1] for played in plays] == ([] if play is None else [play])


def test_follower_keeps_to_its_side(world: World) -> None:
    """On the hunter's left (they face +z, so their left is +x), it aims left of them; when they
    turn about mid-walk, it is on their right and aims there."""
    follower = Follower(world)
    assert follower.still(hunter_position=(0.0, 420.0), npc=(180.0, 0.0))[1] == [
        (0, "hunter", -SIDE, 0, WALK_RATE)
    ]
    assert follower.tick(entry=START, hunter_position=(0.0, 420.0), npc=(180.0, 60.0)) == ([], [])
    turned = follower.tick(
        entry=START, hunter_position=(0.0, 420.0), hyaw=180.0, npc=(180.0, 120.0)
    )
    assert turned == ([], [(0, "hunter", SIDE, 0, WALK_RATE)])
    assert follower.tick(
        entry=START, hunter_position=(0.0, 420.0), hyaw=180.0, npc=(24.0, 180.0)
    ) == ([], [])


@pytest.mark.parametrize(("entry", "dist"), [(IDLE, FASTER + 180), (START, FASTER + 30)])
def test_follower_walks_faster_when_very_far(world: World, entry: int, dist: float) -> None:
    plays, _ = Follower(world).still(entry=entry, hunter_position=place(dist))
    assert plays == [(0, FAST, 6)]


def test_follower_never_slows_a_fast_walk(world: World) -> None:
    assert Follower(world).still(entry=FAST, hunter_position=place(FAR)) == ([], [])


@pytest.mark.parametrize("entry", [START, FAST])
def test_follower_arrives_by_the_slide(world: World, entry: int) -> None:
    """C stops it, the slide short of a still hunter's aim; the stop clip is not Lua's."""
    follower = Follower(world)
    hunter, aim_x = (0.0, 600.0), -SIDE  # facing +z: their right is -x
    assert follower.still(entry=entry, hunter_position=hunter, npc=(aim_x, 600.0 - SLIDE + 1)) == (
        [],
        [],
    )
    assert follower.arrived == [stop(SLIDE)]
    assert follower.tick(entry=STOP, hunter_position=hunter, npc=(aim_x, 600.0 - 60)) == (
        [],
        [],
    )  # its `after`
    assert follower.arrived == []
    assert follower.tick(entry=IDLE, hunter_position=hunter, npc=(aim_x, 600.0), yaw=0x4000) == (
        [],
        [(0, "still")],
    )


@pytest.mark.parametrize(
    ("was", "dist"),
    [
        (564.0, ARRIVE_MIN),  # walking on at 72/s, its aim draws off 144: never under the floor
        (588.0, SLIDE - 48),
        (636.0, SLIDE + 144),  # walking up to it: stops sooner
    ],
)
def test_follower_arrival_leads_the_hunter(world: World, was: float, dist: float) -> None:
    follower = Follower(world)
    follower.tick(entry=START, hunter_position=(0.0, was), npc=(-SIDE, 300.0))
    assert follower.tick(entry=START, hunter_position=(0.0, 600.0), npc=(-SIDE, 420.0))[0] == []
    assert follower.arrived == [stop(dist)]


def order(follower: Follower) -> list[str]:
    """The names of the calls the last tick made, in order; npc_speed's aside."""
    return [order[0] for order in follower.orders if order[0] != "npc_speed"]


def test_follower_arms_every_walk(world: World) -> None:
    """A walk, a faster one, a change of side: each faces and arms the stop after it."""
    follower = Follower(world)
    npc = (180.0, 0.0)  # on the left of a hunter facing +z
    follower.still(hunter_position=(0.0, 420.0), npc=npc)
    assert order(follower) == ["npc_play", "npc_face", "npc_arrive"]
    follower.still(entry=START, hunter_position=(0.0, 570.0), npc=npc)
    assert order(follower) == ["npc_play", "npc_face", "npc_arrive"]
    assert follower.arrived == [stop(SLIDE)]
    follower.tick(
        entry=FAST, hunter_position=(0.0, 570.0), hyaw=180.0, npc=npc
    )  # turned about: now on their right
    assert order(follower) == ["npc_face", "npc_arrive"]


@pytest.mark.parametrize(
    ("was", "hunter_x", "walks"),
    [(344.0, 380.0, False), (416.0, 380.0, False), (420.0, 420.0, True)],
)
def test_follower_starts_no_walk_a_still_hunter_would_not(
    world: World, was: float, hunter_x: float, walks: bool
) -> None:
    """Its aim 230 away, inside PACE: walking off or up, the hunter starts no walk a still one
    would not (their turn swings the aim); 270 away, a still one does."""
    follower = Follower(world)
    follower.tick(hunter_position=(0.0, 180.0))
    follower.tick(hunter_position=(was, 0.0), yaw=0x4000)
    assert follower.tick(hunter_position=(hunter_x, 0.0), yaw=0x4000)[0] == (
        [(0, START, 6)] if walks else []
    )


def test_follower_idles_after_a_clip_that_ended_alone(world: World) -> None:
    assert Follower(world).tick(entry=STOP, playing=False)[0] == [(0, IDLE, 6)]
    assert Follower(world).tick(entry=77)[0] == [(0, IDLE, 6)]  # a clip nobody asked for


@pytest.mark.parametrize("dist", [180.0, 420.0])
@pytest.mark.parametrize(("off", "clip"), [(90.0, TURN_L), (-90.0, TURN_R), (170.0, TURN_L)])
def test_follower_turns_to_a_hunter_behind(
    world: World, dist: float, off: float, clip: int
) -> None:
    """Positive is the way YAW grows, toward the Zinogre's left, where turn_left turns."""
    follower = Follower(world)
    hunter_position = place(dist, off)
    assert follower.still(hunter_position=hunter_position) == (
        [(0, clip, 6, IDLE)],
        [(0, "hunter", 0, 0, TURN_RATE)],
    )
    faced = round(off * 0x10000 / 360) % 0x10000
    assert follower.tick(entry=clip, hunter_position=hunter_position, yaw=faced) == (
        [],
        [],
    )  # the clip plays
    walk = [(0, START, 6)] if dist > FAR else []  # its `after` took over, facing the hunter
    assert follower.tick(entry=IDLE, hunter_position=hunter_position, yaw=faced)[0] == walk


def test_follower_measures_the_turn_across_the_yaw_wrap(world: World) -> None:
    follower = Follower(world)
    assert (
        follower.still(yaw=0xF000, hunter_position=place(180, 45.0, 0xF000))[0] == []
    )  # 45 degrees off
    assert follower.still(yaw=0xF000, hunter_position=place(180, -60.0, 0xF000))[0] == [
        (0, TURN_R, 6, IDLE)
    ]
    assert follower.still(yaw=0xF000, hunter_position=place(180, 60.0, 0xF000))[0] == [
        (0, TURN_L, 6, IDLE)
    ]


@pytest.mark.parametrize(
    ("entry", "dist", "off", "play"),
    [
        (IDLE, FAR - 1, 0.0, None),
        (IDLE, FAR + 1, 0.0, START),
        (IDLE, 180.0, 49.0, None),
        (IDLE, 180.0, -51.0, TURN_R),
        (IDLE, TURN_DIST - 10, 170.0, None),  # on top of the hunter their bearing is noise
        (IDLE, 420.0, 60.0, TURN_L),  # turn first, then walk
        (START, FASTER - 1, 0.0, None),
        (START, FASTER + 1, 0.0, FAST),
    ],
)
def test_follower_thresholds(
    world: World, entry: int, dist: float, off: float, play: int | None
) -> None:
    plays, _ = Follower(world).still(entry=entry, hunter_position=place(dist, off))
    assert [played[1] for played in plays] == ([] if play is None else [play])


def test_follower_never_starts_a_walk_it_would_stop(world: World) -> None:
    """Far from a hunter who moved, but with its aim, SIDE toward it, near: no step-and-stop."""
    follower = Follower(world)
    follower.tick(hunter_position=(0.0, 180.0))
    assert follower.still(hunter_position=(390.0, 0.0), yaw=0x4000)[0] == []  # the aim is 240 away
    assert follower.still(hunter_position=(420.0, 0.0), yaw=0x4000)[0] == [(0, START, 6)]  # 270


def test_follower_does_not_flicker_between_states(world: World) -> None:
    follower = Follower(world)
    for dist in (354.0, 180.0, 270.0, 159.0, 300.0):  # a still hunter: idle holds in the band
        assert follower.still(entry=IDLE, hunter_position=place(dist))[0] == []
    for dist in (354.0, 180.0, 159.0, 270.0, 300.0):  # and a walk holds away from the aim
        assert follower.still(entry=START, hunter_position=place(dist))[0] == []


def test_follower_starts_over_on_a_respawn(world: World) -> None:
    follower = Follower(world)
    assert follower.still(hunter_position=place(420))[0] == [(0, START, 6)]
    assert follower.tick(entry=START, hunter_position=place(420))[0] == []
    assert follower.tick(object=0) == ([], [])  # the village unloaded
    assert follower.tick(frames=3, entry=START, hunter_position=place(420)) == (
        [(0, IDLE, 0)],
        [(0, "still")],
    )
    assert follower.tick(hunter_position=place(420))[0] == [(0, START, 6)]  # now it follows again
    # a load between two ticks shows only as the frame count starting over
    assert follower.tick(entry=START, frames=2, hunter_position=place(420))[0] == [(0, IDLE, 0)]


# --- keeping pace with a hunter who keeps moving --------------------------------------------------


def test_follower_walks_faster_to_keep_pace(world: World) -> None:
    """On the walk, its aim past PACE and the hunter running on: the faster walk at once."""
    follower = Follower(world)
    for index, gap in enumerate((PACE - 10, PACE - 10, PACE + 10)):
        hunter_z = 300.0 + index * RUN / 2
        plays, _ = follower.tick(
            entry=START, hunter_position=(0.0, hunter_z), npc=(-SIDE, hunter_z - gap)
        )
    assert plays == [(0, FAST, 6)]
    assert world.log[-1].startswith("[village_follower] walk faster")


def test_follower_walks_on_for_a_still_hunter_past_pace(world: World) -> None:
    assert (
        Follower(world).still(
            entry=START, hunter_position=(0.0, 600.0), npc=(-SIDE, 600.0 - PACE - 10)
        )[0]
        == []
    )


def test_follower_starts_a_runner_on_the_faster_walk(world: World) -> None:
    """From rest beside them: once their aim is past PACE, two ticks into their run."""
    follower = Follower(world)
    follower.still(hunter_position=(0.0, 0.0), npc=(-SIDE, -60.0))
    assert follower.run(3, hunter_position=(0.0, 0.0), npc=(-SIDE, -60.0))[0] == []
    assert follower.tick(hunter_position=(0.0, 1.5 * RUN), npc=(-SIDE, -60.0))[0] == [(0, FAST, 6)]


@pytest.mark.parametrize(
    ("behind", "speed"),
    [
        (SLIDE + RUN / 4, 0.9),  # its hold: their pace on the faster walk, 174 / 195
        (SLIDE + RUN / 4 + 100, 1.15),  # 50 units/s more to close 100
        (600.0, 1.4),  # never above SPEED_MAX
        (40.0, 0.7),  # nor under SPEED_MIN: the arrival stops it if it gets that close
    ],
)
def test_follower_paces_a_runner(world: World, behind: float, speed: float) -> None:
    """The faster walk `behind` its aim with the hunter running straight on."""
    follower = Follower(world)
    follower.run(2, hunter_position=(0.0, 0.0), entry=FAST, npc=(-SIDE, -behind))
    follower.tick(entry=FAST, hunter_position=(0.0, RUN), npc=(-SIDE, RUN - behind))
    assert follower.speed == pytest.approx(speed, abs=0.026)


def test_follower_slows_to_the_clips_own_speed(world: World) -> None:
    """The hunter stops: back to speed 1 on the walk; on idle as well, after the arrival."""
    follower = Follower(world)
    follower.run(3, hunter_position=(0.0, 0.0), entry=FAST, npc=(-SIDE, -400.0))
    assert follower.speed == 1.4
    follower.tick(entry=FAST, hunter_position=(0.0, RUN), npc=(-SIDE, -300.0))
    assert follower.speeds == [(0, 1)]
    follower.run(3, hunter_position=(0.0, 0.0), entry=FAST, npc=(-SIDE, -400.0))
    follower.tick(entry=IDLE, hunter_position=(0.0, RUN), npc=(-SIDE, RUN))
    assert follower.speeds == [(0, 1)]


def test_follower_turns_on_the_spot_only_for_a_still_hunter(world: World) -> None:
    """A hunter running off behind it: no turn clip, the walk's face turns it."""
    follower = Follower(world)
    follower.still(hunter_position=(0.0, -100.0))
    plays, faces = follower.run(3, hunter_position=(0.0, -100.0), speed=-RUN)
    assert plays == [(0, FAST, 6)] and faces[0][1] == "hunter"


@pytest.mark.parametrize("entry", [STOP, TURN_L])
def test_follower_stop_gives_way_to_a_runner(world: World, entry: int) -> None:
    follower = Follower(world)
    assert (
        follower.run(3, hunter_position=(0.0, 0.0), entry=entry, npc=(-SIDE, -60.0))[0] == []
    )  # aim inside PACE
    assert follower.tick(entry=entry, hunter_position=(0.0, 1.5 * RUN), npc=(-SIDE, -60.0))[0] == [
        (0, FAST, 6)
    ]
    assert Follower(world).still(entry=entry, hunter_position=(0.0, 600.0), npc=(-SIDE, 0.0)) == (
        [],
        [],
    )


def test_follower_no_pace_for_a_still_hunter(world: World) -> None:
    """Toward a still hunter it walks at the clips' own speed, however far."""
    follower = Follower(world)
    follower.still(entry=FAST, hunter_position=(0.0, 1000.0), npc=(-SIDE, 0.0))
    follower.tick(entry=FAST, hunter_position=(0.0, 1000.0), npc=(-SIDE, 100.0))
    assert follower.speeds == [] and follower.speed == 1


# a hunter at (0, 600) facing +z; their right is -x, their left +x
CAM_RIGHT = (-300.0, 600.0)  # the camera off their right: the left aim is the far one


def test_follower_prefers_the_side_away_from_the_camera(world: World) -> None:
    follower = Follower(world)
    walk = follower.still(hunter_position=(0.0, 600.0), npc=(0.0, 180.0), eye=CAM_RIGHT)
    assert walk[1] == [(0, "hunter", -SIDE, 0, WALK_RATE)]
    walk = Follower(world).still(hunter_position=(0.0, 600.0), npc=(0.0, 180.0), eye=(300.0, 600.0))
    assert walk[1] == [(0, "hunter", SIDE, 0, WALK_RATE)]


def test_follower_crosses_behind_the_hunter_to_the_far_side(world: World) -> None:
    """Over on the near side but more behind the hunter than beside them: it goes round."""
    walk = Follower(world).still(hunter_position=(0.0, 600.0), npc=(-180.0, 180.0), eye=CAM_RIGHT)
    assert walk[1] == [(0, "hunter", -SIDE, 0, WALK_RATE)]


def test_follower_keeps_the_near_side_it_is_well_over(world: World) -> None:
    """Beside the hunter on the camera's side, it never cuts across them."""
    yaw = round(math.degrees(math.atan2(420, 60)) * 0x10000 / 360)  # facing the hunter
    walk = Follower(world).still(
        hunter_position=(0.0, 600.0), npc=(-420.0, 540.0), yaw=yaw, eye=CAM_RIGHT
    )
    assert walk[1] == [(0, "hunter", SIDE, 0, WALK_RATE)]


def test_follower_side_holds_near_the_camera_line(world: World) -> None:
    """Both aims about as far from the camera, and it near the hunter's line: the side holds."""
    follower = Follower(world)
    eye = (-36.0, 300.0)  # nearly behind the hunter: the aims differ by under CAM
    assert (
        follower.still(hunter_position=(0.0, 600.0), npc=(24.0, 180.0), eye=eye)[1][-1][2] == SIDE
    )
    follower.tick(entry=START, hunter_position=(0.0, 600.0), npc=(-24.0, 240.0), eye=eye)
    assert follower.tick(entry=START, hunter_position=(0.0, 600.0), npc=(30.0, 270.0), eye=eye) == (
        [],
        [],
    )


def test_follower_side_holds_through_the_walk(world: World) -> None:
    """Gone for the far side, it does not flip back as it crosses the hunter's line."""
    follower = Follower(world)
    follower.still(hunter_position=(0.0, 600.0), npc=(-180.0, 180.0), eye=CAM_RIGHT)
    for npc in ((-120.0, 300.0), (-36.0, 420.0), (48.0, 510.0)):
        assert follower.tick(entry=START, hunter_position=(0.0, 600.0), npc=npc, eye=CAM_RIGHT) == (
            [],
            [],
        )
