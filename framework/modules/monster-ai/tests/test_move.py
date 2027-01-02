# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The move player's step (move.cpp) on the host, one AI frame per call, against a host engine
(move_host.cpp) that lands pairs, installs clips and replaces reactions as em_vhook does; each
frame then advances the clip."""

import ctypes
import math
import struct
from collections.abc import Callable, Iterable

import pytest
from mhfu import addresses, steering
from mhfu.testing import struct_type
from modkit_testing.host_entity import BASE, ENT, HostEntity, bind_host, clip_steps

CLIP_END = 228.0
SPEED = 2.0
NO_PAIR = 0xFF
CLIP, BACK, PAIR, STOPPED, REPLACED, REFUSED, LOST = range(1, 8)
REACTION = 10
ENTERING, DONE = 1, 4
NEVER = 0xFFFF_FFFF
NODE6 = BASE + 0x3000 + 0x600  # move_host.cpp's node for attack 6


Move = struct_type("MOVE")


class Game(HostEntity):
    def __init__(self, lib: ctypes.CDLL) -> None:
        super().__init__(lib)
        self.speed = SPEED

    def block(self, part: int) -> int:
        assert addresses.CLIP_BLOCK.size
        return int(addresses.ENTITY.CLIP_BLOCKS) + part * addresses.CLIP_BLOCK.size

    def frame(self) -> int:
        """One AI frame: the step, then the clip advances at `speed`, held while the blend
        counts down, and stops at its end."""
        skip = int(self.lib.host_frame(ENT))
        self.advance_clips(self.speed)
        return skip

    def state(self, field: str, fmt: str = "I") -> tuple[float, ...]:
        base = int(self.lib.mhfu_move_state())
        size = struct.calcsize("<" + fmt)
        return struct.unpack_from(
            "<" + fmt, ctypes.string_at(base + getattr(addresses.MOVE_STATE, field), size)
        )

    def end_counts(self) -> dict[int, int]:
        """END_COUNTS by reason: the nonzero ones."""
        counts = self.state("END_COUNTS", "I" * len(addresses.MOVE_END.names))
        return {reason + 1: int(count) for reason, count in enumerate(counts) if count}

    def steer_state(self, field: str, fmt: str = "f") -> tuple[float, ...]:
        base = int(self.lib.mhfu_move_state()) + addresses.MOVE_STATE.STEER
        return struct.unpack_from(
            "<" + fmt, ctypes.string_at(base + getattr(addresses.STEER_STATE, field), 8)
        )

    def play(self, entry: int = 46, **kwargs: int) -> None:
        move = Move(entry=entry, carrier_main=0, carrier_sub=1, back_main=NO_PAIR)
        for name, value in kwargs.items():
            if name == "attacks":
                continue
            setattr(move, name, value)
        for index, (frame, id_, *rest) in enumerate(kwargs.get("attacks", ())):  # type: ignore[attr-defined]
            attack = move.attacks[index]
            attack.frame, attack.id = frame, id_
            attack.end, attack.bone, attack.yaw = (*rest, 0, 0, 0)[:3]
            move.attack_count = index + 1
        assert self.lib.mhfu_move_play(ENT, ctypes.byref(move)) == 1

    def react(self, entry: int = 59, steering_spec: "Spec | None" = None) -> None:
        move = Move(entry=entry, carrier_main=0, carrier_sub=2, back_main=NO_PAIR)
        spec = steering_spec or spec_of(self)
        self.lib.mhfu_move_react_arm(ENT, 0xFF, move.carrier_main, move.carrier_sub)
        self.lib.mhfu_move_react_take(ctypes.byref(move), ctypes.byref(spec))


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib(
        "modules/monster-ai/src/move.cpp",
        "src/core/steer.cpp",
        "modules/monster-ai/src/monster_events.cpp",
        "modules/monster-ai/tests/move_host.cpp",
    )
    bind_host(lib)
    lib.host_frame.restype = ctypes.c_uint32
    lib.host_frame.argtypes = [ctypes.c_uint32]
    lib.host_set.argtypes = [ctypes.c_int, ctypes.c_float]
    lib.host_blend.argtypes = [ctypes.c_int]
    lib.mhfu_move_state.restype = ctypes.c_void_p
    lib.mhfu_move_play.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    lib.mhfu_move_steer.argtypes = [ctypes.c_void_p]
    lib.mhfu_steer_init_spec.argtypes = [ctypes.c_void_p]
    lib.mhfu_move_react_arm.argtypes = [ctypes.c_uint32] + [ctypes.c_uint8] * 3
    lib.mhfu_move_react_take.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.host_react_enter.argtypes = [ctypes.c_uint32] * 3
    lib.host_chain.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    lib.host_settle.argtypes = [ctypes.c_int] * 3
    lib.mhfu_steer_bearing.restype = ctypes.c_uint16
    lib.mhfu_steer_bearing.argtypes = [ctypes.c_float, ctypes.c_float]
    lib.mhfu_move_target_pos.restype = ctypes.c_uint32
    lib.mhfu_move_target_pos.argtypes = [ctypes.c_uint32]
    return lib


@pytest.fixture
def game(lib: ctypes.CDLL) -> Game:
    lib.mhfu_move_init()
    lib.host_set(1, ctypes.c_float(CLIP_END))
    lib.host_settle(0, 0, 0)
    game = Game(lib)
    ctypes.memset(ctypes.addressof(game.mem), 0, 0x4000)
    ctypes.memset(ctypes.addressof(game.hunter), 0, 0x300)
    game.pair = (1, 3)
    return game


def test_enters_the_carrier_then_plays_the_entry(game: Game) -> None:
    game.play(46)
    game.frame()
    assert game.calls() == [("E", ENT, 0, 1, 0), ("M", ENT, 0, 0, 0)] and game.pair == (0, 1)
    game.frame()
    assert game.calls() == [("X", ENT, 46, 0, 0)]
    assert game.state("STATE", "B") == (2,)


def test_clip_end_hands_off_and_reads_the_successor(game: Game) -> None:
    game.play(46)
    frames = 0
    while game.state("STATE", "B")[0] != 3:
        game.frame()
        frames += 1
    assert frames == 2 + clip_steps(CLIP_END, SPEED)
    game.pair = (2, 2)  # what the carrier's handler picked
    game.frame()
    assert game.state("STATE", "B") == (DONE,) and game.state("END", "B") == (CLIP,)
    assert game.state("END_PAIR", "H") == (0x0202,)
    assert game.end_counts() == {CLIP: 1}
    game.frame()
    assert game.end_counts() == {CLIP: 1}  # the hand-off is counted once
    assert game.state("PEAK", "fff") == (CLIP_END,) * 3
    assert game.lib.host_has_step()  # it stays, for the monster events


def test_the_engine_draws_every_frame_up_to_the_end(game: Game) -> None:
    """Its cursor stops at END, and draws that, once a step passes END: not while the move plays."""
    block = game.block(0) + addresses.CLIP_BLOCK.PHASE, "f"
    end = game.block(0) + addresses.CLIP_BLOCK.END, "f"
    game.speed = 5.0
    game.play(46)
    cursors = []
    while game.state("STATE", "B")[0] != 3:
        game.frame()
        cursors.append(game.peek(*block)[0])
    assert cursors[-3:-1] == [225.0, 230.0], "230: drawn at 225, then over"
    assert game.peek(*end) == (CLIP_END,) and game.peek(*block) == (CLIP_END,)
    assert game.state("CLIP_END", "fff") == (CLIP_END,) * 3


def test_attack_spawns_when_the_cursor_crosses_its_frame(game: Game) -> None:
    game.play(46, attacks=[(56, 6)])  # type: ignore[arg-type]
    for _ in range(40):
        game.frame()
    spawns = [call for call in game.calls() if call[0] == "S"]
    assert spawns == [("S", int(addresses.TIGREX_ATTACK_SPAWN), ENT, 6, 0)]
    assert game.state("SPAWN_FRAME") == (28,) and game.state("SPAWN_CURSOR", "f") == (56.0,)
    assert game.state("SPAWN_NODE") == (NODE6,)
    assert game.state("ENDED_FRAME") == (NEVER,)  # no end frame: the node's own life


def test_projectiles_and_flames_leave_their_bones(game: Game) -> None:
    fireball = (56, 11 | 2 << 8, 0x1C72, 34, -19)
    flame = (60, 2 | addresses.MOVE_FLAME << 8, 0, 36)
    game.play(46, attacks=[fireball, flame])  # type: ignore[arg-type]
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    calls = [call for call in game.calls() if call[0] in "PFSK"]
    assert calls == [
        ("P", ENT, 34, 11 | 2 << 8, 0x1C72 << 16 | (-19 * 0x100 & 0xFFFF)),
        ("F", ENT, 36, 2, 0),
    ]
    assert game.state("SPAWN_FRAME", "II") == (28, 30)
    assert game.state("ENDED_FRAME", "II") == (NEVER, NEVER), "the pitch is no end frame"


def test_a_projectile_leaves_without_the_clips_own_turn(game: Game) -> None:
    game.poke(addresses.ENTITY.YAW, "H", 0xF000)
    steer(game, keys=tuple(100 * index for index in range(int(CLIP_END) // 2 + 1)))
    game.play(46, attacks=[(56, 11, 0, 34, 8)])  # type: ignore[arg-type]
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    (shot,) = [call for call in game.calls() if call[0] == "P"]
    assert shot[4] == 0xF800 and yaw(game) != 0xF000


def test_a_reaction_ends_the_move(game: Game) -> None:
    game.play(46)
    for _ in range(10):
        game.frame()
    game.pair = (4, 1)
    game.frame()
    assert game.state("END", "B") == (PAIR,) and game.state("END_PAIR", "H") == (0x0401,)
    assert game.end_counts() == {PAIR: 1}


def test_skip_takes_the_frame_except_on_a_hit(game: Game) -> None:
    game.play(46, skip=1)
    assert [game.frame() for _ in range(4)] == [0, 0, 1, 1]
    game.poke(addresses.ENTITY.HIT_PENDING, "B", 1)
    assert game.frame() == 0
    game.poke(addresses.ENTITY.HIT_PENDING, "B", 0)
    assert game.frame() == 1


@pytest.mark.parametrize("hold", [0, 1])
def test_the_back_pair_clears_the_wake_when_a_move_follows(game: Game, hold: int) -> None:
    """The hub's entry at the end wakes the AI script (here: it stays set); with hold_script the
    move player clears it, so the script cannot pick a pair before the next move starts."""
    game.play(46, length=10, back_main=0, back_sub=2, hold_script=hold)
    for _ in range(20):
        game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 1)
        game.frame()
        if ("E", ENT, 0, 2, 0) in game.calls():
            break
    else:
        raise AssertionError("the back pair was never entered")
    assert game.peek(addresses.ENTITY.SCRIPT_WAKE, "B") == (1 - hold,)


def test_length_enters_the_back_pair(game: Game) -> None:
    game.play(46, length=10, back_main=0, back_sub=2, back_mode=0)
    for _ in range(12):
        game.frame()
    assert ("E", ENT, 0, 2, 0) in game.calls()
    assert game.state("END", "B") == (BACK,) and game.state("END_FRAME") == (10,)
    assert game.end_counts() == {BACK: 1}


def test_start_is_the_executors_a3(game: Game) -> None:
    game.play(46, start=24)
    game.frame()
    game.frame()
    assert game.calls() == [("E", ENT, 0, 1, 0), ("M", ENT, 0, 0, 0), ("X", ENT, 46, 0, 24)]
    cursors = {game.peek(game.block(index) + addresses.CLIP_BLOCK.PHASE, "f") for index in range(3)}
    assert cursors == {(24.0 + SPEED,)}  # every part on the dispatch frame's step


SPANS = [(0, 60, 0, 2.0), (24, 86, 4, 2.0), (24, 86, 4, 2.8), (42, 102, 3, 2.8)]


@pytest.mark.parametrize(("start", "stop", "blend", "speed"), SPANS)
def test_stop_ends_the_move_at_a_clip_frame(
    game: Game, start: int, stop: int, blend: int, speed: float
) -> None:
    game.lib.host_blend(blend)
    game.speed = speed
    game.play(46, start=start, stop=stop)
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    held = blend + math.ceil((stop - start) / speed)  # the AI frame the cursor reaches stop
    assert game.state("END", "B") == (BACK,) and game.state("END_FRAME") == (held,)
    assert game.pair == (0, 1)  # the carrier again: its handler hands back


def test_stop_comes_before_a_longer_length_and_the_clips_end(game: Game) -> None:
    game.play(46, start=0, stop=100, length=200)
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    assert game.state("END_FRAME") == (50,)
    game.play(46, stop=300)  # past the clip's end
    while game.state("STATE", "B")[0] != 3:
        game.frame()
    assert game.state("END", "B") == (CLIP,)


def ended(game: Game, stop: int = 0) -> float:
    """The AI frame clip 46 is over in."""
    game.play(46, stop=stop)
    game.frame()
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    return game.state("END_FRAME")[0]


@pytest.mark.parametrize(("past", "holds"), [(1, 0), (3, 1), (15, 7)])
def test_a_stop_past_the_clip_holds_its_last_pose(game: Game, past: int, holds: int) -> None:
    assert ended(game, stop=int(CLIP_END) + past) - ended(game, stop=int(CLIP_END)) == holds + 1


def test_an_attack_before_start_never_spawns(game: Game) -> None:
    game.lib.host_blend(2)
    game.play(46, start=24, attacks=[(10, 3), (24, 5), (56, 6)])  # type: ignore[arg-type]
    for _ in range(30):
        game.frame()
    assert [call[3] for call in game.calls() if call[0] == "S"] == [5, 6]
    # the one at START on the first playing frame, with the cursor still held there
    assert game.state("SPAWN_FRAME", "III") == (NEVER, 1, 18)
    assert game.state("SPAWN_CURSOR", "fff") == (-1.0, 24.0, 56.0)


def test_carrier_that_does_not_land_is_refused(game: Game) -> None:
    game.lib.host_set(0, ctypes.c_float(CLIP_END))
    game.play(46)
    game.frame()
    assert game.state("END", "B") == (REFUSED,) and game.state("END_PAIR", "H") == (0x0103,)
    assert game.end_counts() == {REFUSED: 1}


def test_a_lost_clip_ends_the_move(game: Game) -> None:
    game.play(46)
    for _ in range(5):
        game.frame()
    game.poke(game.block(0) + addresses.CLIP_BLOCK.NODE, "I", 0x5001)
    game.frame()
    assert game.state("END", "B") == (LOST,) and game.end_counts() == {LOST: 1}


def test_stop_and_replace(game: Game) -> None:
    game.play(46)
    for _ in range(5):
        game.frame()
    game.play(53)
    game.frame()
    assert game.state("END", "B") == (0,) and game.state("STARTED") == (2,)
    assert game.end_counts() == {REPLACED: 1}
    game.lib.mhfu_move_stop()
    game.frame()
    assert game.state("END", "B") == (STOPPED,)
    assert game.end_counts() == {REPLACED: 1, STOPPED: 1}


def test_counts_sum_to_the_moves_started_less_the_one_running(game: Game) -> None:
    for entry in (46, 53, 59):
        game.play(entry)
        for _ in range(8):
            game.frame()
    assert game.state("STARTED") == (3,) and game.state("STATE", "B") == (2,)
    assert sum(game.end_counts().values()) == 2
    for _ in range(clip_steps(CLIP_END, SPEED) + 2):
        game.frame()
    assert sum(game.end_counts().values()) == 3


def test_window_ends_the_node_at_its_end_frame(game: Game) -> None:
    game.play(46, attacks=[(56, 6, 80)])  # type: ignore[arg-type]
    for _ in range(60):
        game.frame()
    ends = [call for call in game.calls() if call[0] == "K"]
    assert ends == [("K", NODE6, 0x1234, 0, 0)]
    assert game.state("ENDED_FRAME") == (40,) and game.state("ENDED_STATE", "B") == (2,)


def test_window_still_open_ends_with_the_move(game: Game) -> None:
    game.play(46, attacks=[(56, 6, 200)])  # type: ignore[arg-type]
    for _ in range(40):
        game.frame()
    game.pair = (4, 1)
    game.frame()
    assert [call[0] for call in game.calls()].count("K") == 1
    assert game.state("ENDED_FRAME") == (39,)


def test_node_that_ended_itself_is_left_alone(game: Game) -> None:
    game.play(46, attacks=[(56, 6, 80)])  # type: ignore[arg-type]
    for _ in range(35):
        game.frame()
    game.mem[NODE6 - BASE + addresses.ATTACK_NODE.STATE] = 0
    for _ in range(10):
        game.frame()
    assert not [call for call in game.calls() if call[0] == "K"]
    assert game.state("ENDED_STATE", "B") == (0,)


def test_node_no_longer_ours_is_left_alone(game: Game) -> None:
    game.play(46, attacks=[(56, 6, 80)])  # type: ignore[arg-type]
    for _ in range(35):
        game.frame()
    struct.pack_into("<I", game.mem, NODE6 - BASE, 0x5678)  # freed: the base class's vtable
    for _ in range(10):
        game.frame()
    assert not [call for call in game.calls() if call[0] == "K"]
    assert game.state("ENDED_STATE", "B") == (0xFF,)


def test_host_events_are_muted_while_the_move_plays(game: Game) -> None:
    game.play(46)
    while game.state("STATE", "B")[0] != 3:
        game.frame()
    mutes = [call[1] for call in game.calls() if call[0] == "M"]
    assert mutes == [ENT, 0]


def test_host_attacks_keeps_them(game: Game) -> None:
    game.play(46, host_attacks=1)
    for _ in range(5):
        game.frame()
    game.pair = (4, 1)
    game.frame()
    assert [call[1] for call in game.calls() if call[0] == "M"] == [0]  # only the end's clear


WALL, STUCK = 8, 9


Lunge = struct_type("STEER_LUNGE")
Sample = struct_type("TRAVEL_SAMPLE")
Spec = struct_type("STEER_SPEC", ("steer",))

Point = steering.Point


def spec_of(
    game: Game,
    keys: tuple[int, ...] = (),
    samples: tuple[Point, ...] = (),
    lunge: tuple[float, ...] | None = None,
    turns: tuple[int, ...] = (),
    **kwargs: int,
) -> Spec:
    """A spec: turn `keys`, travel `samples` (world units), a `lunge` as (lo, hi, near, span, base,
    range, sight, at), a code turn `turns` (YAW units, cumulative) and steer fields by name."""
    spec = Spec()
    game.lib.mhfu_steer_init_spec(ctypes.byref(spec))
    for name, value in kwargs.items():
        setattr(spec, name, value)
    spec.key_count = len(keys)
    for index, value in enumerate(keys):
        spec.keys[index] = value & 0xFFFF
    spec.sample_count = len(samples)
    for index, (x, z) in enumerate(samples):
        spec.samples[index].x, spec.samples[index].z = steering.sample(x), steering.sample(z)
    if lunge:
        spec.lunge = Lunge(*lunge)
    spec.turn_count = len(turns)
    for index, value in enumerate(turns):
        spec.turns[index] = value
    return spec


def steer(
    game: Game,
    keys: tuple[int, ...] = (),
    samples: tuple[Point, ...] = (),
    lunge: tuple[float, ...] | None = None,
    turns: tuple[int, ...] = (),
    **kwargs: int,
) -> None:
    """The spec the next move takes (spec_of's arguments)."""
    game.lib.mhfu_move_steer(ctypes.byref(spec_of(game, keys, samples, lunge, turns, **kwargs)))


def yaw(game: Game) -> int:
    return int(game.peek(addresses.ENTITY.YAW, "H")[0])


def test_yaw_follows_the_clip_turn(game: Game) -> None:
    """A move that starts on a host clip sets base to YAW; YAW is base plus the curve at the
    cursor (no blend: no ramp), a loop's turn kept."""
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    steer(game, keys=tuple(100 * index for index in range(int(CLIP_END) // 2 + 1)))
    game.play(46)
    game.frame()
    game.frame()  # the dispatch
    game.frame()  # first playing frame: the cursor reads 2
    assert yaw(game) == 0x1000 + 100 and game.steer_state("BASE", "H") == (0x1000,)
    for _ in range(10):
        game.frame()
    assert yaw(game) == 0x1000 + 11 * 100
    state_address = int(game.lib.mhfu_move_state()) + addresses.MOVE_STATE.STEER
    assert struct.unpack_from(
        "<H", ctypes.string_at(state_address + addresses.STEER_STATE.YAW0, 2)
    ) == (0x1000,)


def test_yaw_turns_with_the_whole_frame_the_pose_is_of(game: Game) -> None:
    steer(game, keys=tuple(100 * index for index in range(int(CLIP_END) // 2 + 1)))
    game.speed = 1.5
    game.play(46)
    seen = []
    for _ in range(6):
        game.frame()
        seen.append(yaw(game))
    assert seen == [0, 0, 50, 150, 200, 300], "clip frames 0, 1.5, 3, 4.5 and 6"


def test_fixed_turn_spreads_its_total(game: Game) -> None:
    game.poke(addresses.ENTITY.YAW, "H", 0xF000)
    steer(game, turn=3, total=0x2000, frames=20)
    game.play(46)
    for _ in range(2 + 25):
        game.frame()
    assert yaw(game) == 0x1000


def test_a_wall_ahead_ends_the_move(game: Game) -> None:
    steer(game, walls=1)
    game.play(46)
    for _ in range(6):
        game.frame()
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x40000000)
    game.frame()
    game.frame()
    assert game.state("END", "B") == (WALL,) and game.state("STATE", "B") == (DONE,)
    assert game.end_counts() == {WALL: 1}


def test_a_class_2_wall_enters_the_stuck_pair_and_quiets_the_script(game: Game) -> None:
    steer(game, walls=1)
    game.play(46)
    for _ in range(6):
        game.frame()
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x00000001)
    game.poke(addresses.ENTITY.STUCK_WALL, "B", 1)
    game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 1)
    game.calls()
    game.frame()
    assert ("E", ENT, 0, 6, 1) in game.calls() and game.pair == (0, 6)
    assert game.state("END", "B") == (STUCK,) and game.peek(addresses.ENTITY.SCRIPT_WAKE, "B") == (
        0,
    )
    assert game.end_counts() == {STUCK: 1}


def test_walls_off_or_beside_do_not_end_it(game: Game) -> None:
    steer(game, walls=1)
    game.play(46)
    for _ in range(6):
        game.frame()
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x00000100)  # beside, not ahead
    for _ in range(4):
        game.frame()
    assert game.state("STATE", "B") == (2,)


def notice(game: Game, combat: int) -> None:
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.poke(addresses.ENTITY.COMBAT_MODE, "B", combat)


def test_a_move_waits_for_the_notice(game: Game) -> None:
    notice(game, 0)
    game.play(46)
    for _ in range(5):
        game.frame()
    assert game.calls() == [] and game.state("WAITED") == (5,)
    notice(game, 1)
    game.frame()
    assert game.calls()[0] == ("E", ENT, 0, 1, 0)


def test_a_move_waits_for_the_cut_forced_or_not(game: Game) -> None:
    game.lib.host_cut(1)
    game.play(46, force=1)
    for _ in range(5):
        game.frame()
    assert game.calls() == [] and game.state("WAITED") == (0,)
    game.lib.host_cut(0)
    game.frame()
    assert game.calls()[0] == ("E", ENT, 0, 1, 0)


def test_a_forced_move_does_not_wait(game: Game) -> None:
    notice(game, 0)
    game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 1)
    game.play(46, force=1)
    game.frame()
    assert game.calls()[0] == ("E", ENT, 0, 1, 0)
    assert game.peek(addresses.ENTITY.SCRIPT_WAKE, "B") == (
        0,
    )  # the notice's pair would cut the carrier


@pytest.mark.parametrize("carrier_sub", [2, 17])  # em75's hub, em01's
def test_the_script_is_quieted_in_combat(game: Game, carrier_sub: int) -> None:
    """A hub's entry after a reaction wakes the script, which would cut the carrier at once."""
    notice(game, 1)
    game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 1)
    game.play(46, carrier_sub=carrier_sub)
    game.frame()
    assert game.calls()[0] == ("E", ENT, 0, carrier_sub, 0)
    assert game.peek(addresses.ENTITY.SCRIPT_WAKE, "B") == (0,)


def test_the_wait_has_an_end(game: Game) -> None:
    notice(game, 0)
    game.play(46)
    for _ in range(450):  # MHFU_MOVE_WAIT
        game.frame()
    assert game.calls() == []
    game.frame()
    assert game.calls()[0] == ("E", ENT, 0, 1, 0)


def flinch(game: Game, sub: int = 1, mask: int = 1) -> None:
    """The engine's flinch: REACTION_CHECK set FLINCH_MASK, then its reaction's enter-action ran
    and the host step ran the entered pair's phase 0."""
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", mask)
    game.lib.host_react_enter(ENT, 4, sub)
    game.poke(addresses.ENTITY.PHASE, "B", 1)


def test_a_replaced_flinch_plays_the_move_next_frame(game: Game) -> None:
    game.react(59)
    game.play(46)
    for _ in range(5):
        game.frame()
    game.calls()
    flinch(game)
    assert game.pair == (0, 2)
    game.frame()
    assert game.calls() == [
        ("E", ENT, 0, 2, 2),
        ("M", 0, 0, 0, 0),
        ("M", ENT, 0, 0, 0),
        ("X", ENT, 59, 0, 0),
    ]
    assert game.state("END", "B") == (0,) and game.state("STATE", "B") == (2,)
    assert game.state("REACTIONS") == (1,) and game.state("REACT_PAIR") == (0x20401,)
    assert game.state("REACT_PARTS", "B") == (1,)


def test_a_reaction_ends_the_move_it_replaces(game: Game) -> None:
    game.react(59)
    game.play(46)
    for _ in range(5):
        game.frame()
    flinch(game)
    game.poke(addresses.ENTITY.PHASE, "B", 0)  # the carrier's phase 0 still to run
    game.frame()
    assert game.state("STATE", "B") == (1,) and game.state("STARTED") == (2,)
    assert game.end_counts() == {REACTION: 1}
    game.frame()
    assert ("X", ENT, 59, 0, 0) in game.calls() and game.state("STATE", "B") == (2,)


def test_a_flinch_frame_is_needed(game: Game) -> None:
    game.react(59)
    flinch(game, mask=0)
    assert game.pair == (4, 1)
    flinch(game, sub=4)  # the tail cut keeps its own reaction
    assert game.pair == (4, 4)


def test_react_off(game: Game) -> None:
    game.react(59)
    game.lib.mhfu_move_react_arm(0, 0, 0, 0)
    flinch(game)
    assert game.pair == (4, 1)


def test_a_replaced_flinch_takes_its_steering(game: Game) -> None:
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    game.react(59, spec_of(game, turn=3, total=0x2000, frames=20))
    flinch(game)
    for _ in range(30):
        game.frame()
    assert yaw(game) == 0x3000


def test_a_quest_start_disarms_the_reaction(game: Game) -> None:
    game.react(59)
    game.lib.mhfu_move_host_quest()
    flinch(game)
    assert game.pair == (4, 1) and game.state("REACT_ENTITY") == (0,)


CURVE: tuple[Point, ...] = ((1.5, 4), (-2, 10), (-3.25, 30), (0, 60), (4, 100.5), (6, 140))
"""x, z in the monster's frame as its clip starts, every STEER_KEY_STEP clip frames."""


def world(yaw0: int, x: float, z: float) -> Point:
    """A vector in the frame of YAW `yaw0` as world axes: z forward, x its left."""
    angle = yaw0 / 0x10000 * math.tau
    return x * math.cos(angle) + z * math.sin(angle), -x * math.sin(angle) + z * math.cos(angle)


def entity_position(game: Game) -> Point:
    x, _, z = game.peek(addresses.ENTITY.POSITION, "fff")
    return x, z


def clocks(cursors: Iterable[float], start: float) -> list[float]:
    """The move's clock at each cursor the step saw, the first where the clip starts: the clip
    frames since `start`, and STEER_KEY_STEP for each AI frame after that the clip stood there."""
    out, stood = [], -steering.STEP
    for cursor in cursors:
        stood += steering.STEP * (cursor == start)
        out.append(cursor - start + stood)
    return out


def settle(game: Game, frames: int) -> list[tuple[float, Point]]:
    """(the cursor the step saw, the position it left) of each of `frames` AI frames from the one
    that starts the clip; the frames before it leave the position alone."""
    out = []
    before = entity_position(game)
    for _ in range(frames):
        game.frame()
        if game.state("STATE", "B")[0] == ENTERING:
            assert entity_position(game) == before
            continue
        (cursor,) = game.steer_state("CURSOR")
        out.append((cursor, entity_position(game)))
    return out


TRAVELS = [
    (2.0, 0, 1.0, 0, 0),
    (2.8, 0, 1.0, 0, 0),
    (2.0, 3, 1.5, 0x4000, 0),
    (2.8, 4, 0.75, 0xC123, 0),
    (2.0, 2, 1.25, 0x2000, 24),
    (2.8, 5, 1.0, 0x8000, 42),
]


@pytest.mark.parametrize(("speed", "blend", "size", "yaw0", "start"), TRAVELS)
def test_travel_is_the_curves_change_turned_and_scaled(
    game: Game, speed: float, blend: int, size: float, yaw0: int, start: int
) -> None:
    """After every frame the monster is where the curve at the clock, turned by YAW as it was when
    the move began and scaled by its size, puts it; the clock runs on while the blend holds the
    cursor."""
    game.lib.host_blend(blend)
    game.speed = speed
    game.poke(addresses.ENTITY.YAW, "H", yaw0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", size)
    game.poke(addresses.ENTITY.POSITION, "fff", 100.0, 7.0, -50.0)
    steer(game, samples=CURVE)
    game.play(46, start=start)
    seen = settle(game, 2 + blend + clip_steps(CLIP_END - start, speed))
    assert len(seen) > 8
    for clock, (_, got) in zip(clocks((cursor for cursor, _ in seen), start), seen, strict=True):
        delta_x, delta_z = world(yaw0, *steering.point_at(CURVE, clock))
        assert got == pytest.approx((100.0 + delta_x * size, -50.0 + delta_z * size), abs=0.02)
    assert sum(cursor == start for cursor, _ in seen) == 1 + blend
    assert game.peek(addresses.ENTITY.POSITION + 4, "f") == (7.0,)  # y is the floor's


def test_travel_turns_by_the_first_frames_yaw_not_the_live_one(game: Game) -> None:
    """The move's own turn changes YAW as it plays; the curve stays in the first frame's."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=((0, 0), (0, 100)), turn=3, total=0x4000, frames=10)
    game.play(46)
    seen = settle(game, 12)
    assert game.peek(addresses.ENTITY.YAW, "H")[0] == 0x4000
    assert seen[-1][1] == pytest.approx((0.0, 100.0), abs=0.02)  # along world +z, not the turn


def test_travel_keeps_the_resolution(game: Game) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=((0, 0), (0.25, -0.75)))
    game.play(46)
    settle(game, 8)
    assert entity_position(game) == pytest.approx((0.25, -0.75), abs=1e-6)


def test_a_wall_ahead_stops_the_travel_that_frame(game: Game) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=CURVE, walls=1)
    game.play(46)
    seen = settle(game, 8)
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x40000000)
    game.frame()
    assert entity_position(game) == seen[-1][1] and game.state("END", "B") == (WALL,)


def test_a_loop_carries_the_curve_on(game: Game) -> None:
    """A clip that loops back to its loop start does not undo the travel: the rest of the curve
    is travelled, then the part from the loop start again."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=((0, 0), (0, 10), (0, 20), (0, 30)))
    game.play(46)
    settle(game, 6)
    block = game.block(0)
    game.poke(block + addresses.CLIP_BLOCK.PHASE, "f", 0.0)  # the engine wrapped the cursor
    game.poke(block + addresses.CLIP_BLOCK.LOOP_START, "f", 0.0)
    game.frame()
    assert entity_position(game) == pytest.approx((0.0, 30.0), abs=0.02)
    game.frame()
    assert entity_position(game)[1] == pytest.approx(
        30.0 + 10.0, abs=0.02
    )  # the cursor is at 2 again


def test_the_frame_that_ends_a_clip_travels_on(game: Game) -> None:
    """The engine draws a clip's last frame and stands there: the AI frame after it still moves the
    monster by the samples past the clip's end."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=((0, 0), (0, 10), (0, 20), (0, 50)))
    game.play(46, start=int(CLIP_END) - 4)
    settle(game, 3)
    game.poke(game.block(0) + addresses.CLIP_BLOCK.FLAGS, "H", 1)  # the last frame is still to draw
    game.frame()
    assert entity_position(game)[1] == pytest.approx(20.0, abs=0.02)
    game.frame()
    assert entity_position(game)[1] == pytest.approx(50.0, abs=0.02)
    assert game.state("END", "B") != (0,)


LUNGE = (10, 40, 400.0, 1800.0, -700.0, 1800.0)
"""window (lo, hi], near, span, base, range: MHP3rd's stamp jump."""


def lunge_total(distance: float, size: float = 1.0) -> float:
    """The lunge's length at distance d: its four numbers are times the size."""
    low, high, near, span, base, rng = LUNGE
    near, span = near * size, span * size
    return 0.0 if distance < near else (base + rng * min((distance - near) / span, 1)) * size


@pytest.mark.parametrize("distance", [150.0, 300.0, 399.0, 400.0, 1300.0, 2200.0, 3500.0])
@pytest.mark.parametrize(
    ("bearing", "yaw0", "size"), [(0.4, 0, 1.0), (-2.5, 0x6000, 2.0), (1.1, 0x2000, 0.5)]
)
def test_lunge_is_the_distances_length_along_the_bearing(
    game: Game, distance: float, bearing: float, yaw0: int, size: float
) -> None:
    """Spread over its window by the cursor, along the bearing to the hunter as the clip starts, in
    world axes, whatever YAW is; near, span, base and range times the size."""
    monster_x, monster_z = 10.0, -20.0
    unit_x, unit_z = math.sin(bearing), math.cos(bearing)
    game.poke(addresses.ENTITY.POSITION, "fff", monster_x, 0.0, monster_z)
    game.poke(addresses.ENTITY.YAW, "H", yaw0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", size)
    struct.pack_into(
        "<fff",
        game.hunter,
        addresses.ENTITY.POSITION,
        monster_x + unit_x * distance,
        0.0,
        monster_z + unit_z * distance,
    )
    steer(game, lunge=LUNGE)
    game.play(46)
    seen = settle(game, 2 + clip_steps(CLIP_END, SPEED))
    total, (low, high, *_) = lunge_total(distance, size), LUNGE
    for cursor, (x, z) in seen:
        share = min(max((cursor - low) / (high - low), 0.0), 1.0)
        assert (x, z) == pytest.approx(
            (monster_x + unit_x * total * share, monster_z + unit_z * total * share), abs=0.02
        )
    assert (
        abs(seen[0][1][0] - monster_x) + abs(seen[0][1][1] - monster_z) < 1e-3
    )  # nothing before the window
    assert seen[-1][0] > high


def test_lunge_takes_the_hunter_where_the_move_began(game: Game) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.poke(addresses.ENTITY.POSITION, "fff", 0.0, 0.0, 0.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 1000.0)
    steer(game, lunge=LUNGE)
    game.play(46)
    settle(game, 3)
    struct.pack_into(
        "<fff", game.hunter, addresses.ENTITY.POSITION, 1000.0, 0.0, 0.0
    )  # steps aside
    settle(game, 40)
    total = lunge_total(1000.0)
    assert entity_position(game) == pytest.approx((0.0, total), abs=0.02)


@pytest.mark.parametrize("at", [0, 10])
def test_a_lunge_takes_the_hunter_as_the_cursor_comes_to_its_frame(game: Game, at: int) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.hunter_at(0.0, 1000.0)
    steer(game, lunge=(*LUNGE, 0, at))
    game.play(46)
    settle(game, 3)
    game.hunter_at(2000.0, 0.0)
    settle(game, 5)
    game.hunter_at(-500.0, 0.0)
    settle(game, 35)
    want = (lunge_total(2000.0), 0.0) if at else (0.0, lunge_total(1000.0))
    assert entity_position(game) == pytest.approx(want, abs=0.02)


@pytest.mark.parametrize("speed", [2.0, 2.8])
def test_travel_and_lunge_add(game: Game, speed: float) -> None:
    game.speed = speed
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 2.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 1300.0)
    steer(game, samples=CURVE, lunge=LUNGE)
    game.play(46)
    settle(game, 2 + clip_steps(CLIP_END, speed))
    x, z = world(0, *CURVE[-1])
    assert entity_position(game) == pytest.approx(
        (x * 2.0, z * 2.0 + lunge_total(1300.0, 2.0)), abs=0.05
    )


FIXED_WINDOW = (10, 40)


@pytest.mark.parametrize("speed", [2.0, 2.8])
@pytest.mark.parametrize("total", [0x2000, -0x2A55, 7])
def test_fixed_turn_spreads_across_its_window_by_the_cursor(
    game: Game, speed: float, total: int
) -> None:
    """None before the window, the share of it the cursor has covered inside, all of it after:
    the cumulative rounding makes the sum exact whatever the cursor's step."""
    low, high = FIXED_WINDOW
    game.speed = speed
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    steer(game, turn=3, total=total, win_from=low, win_to=high)
    game.play(46)
    for _ in range(2 + clip_steps(CLIP_END, speed)):
        game.frame()
        if int(game.state("FRAMES")[0]) == 0:
            continue
        (cursor,) = game.steer_state("CURSOR")
        share = min(max((cursor - low) / (high - low), 0.0), 1.0)
        turned = (int(game.peek(addresses.ENTITY.YAW, "H")[0]) - 0x1000 + 0x8000) % 0x10000 - 0x8000
        assert abs(turned - total * share) <= 1
    assert yaw(game) == (0x1000 + total) % 0x10000


def test_fixed_turn_without_a_window_still_runs_over_its_frames(game: Game) -> None:
    game.poke(addresses.ENTITY.YAW, "H", 0)
    steer(game, turn=3, total=0x1000, frames=8)
    game.play(46)
    for _ in range(2 + 6):
        game.frame()
    assert 0 < yaw(game) < 0x1000
    for _ in range(10):
        game.frame()
    assert yaw(game) == 0x1000


def test_a_move_without_travel_leaves_the_entity_as_it_was(game: Game) -> None:
    """Samples or a lunge past their counts are never read: the entity's bytes are what a spec
    without them leaves."""

    def run(junk: bool) -> bytes:
        game.lib.host_set(1, ctypes.c_float(CLIP_END))
        ctypes.memset(ctypes.addressof(game.mem), 0, 0x4000)
        game.pair = (1, 3)
        game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.5)
        game.poke(addresses.ENTITY.POSITION, "fff", 5.0, 6.0, 7.0)
        struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 300.0, 0.0, 400.0)
        spec = Spec()
        game.lib.mhfu_steer_init_spec(ctypes.byref(spec))
        spec.turn, spec.rate, spec.walls = 1, 64, 1
        spec.key_count = 3
        spec.keys[:3] = (0, 0x400, 0x800)
        if junk:
            for index in range(addresses.STEER_SAMPLES):
                spec.samples[index].x, spec.samples[index].z = 1000 + index, -2000
            spec.lunge.lo, spec.lunge.near, spec.lunge.span = 1, 1.0, 1.0
            spec.lunge.base = spec.lunge.range = 900.0
        game.lib.mhfu_move_steer(ctypes.byref(spec))
        game.play(46)
        for _ in range(40):
            game.frame()
        return bytes(game.mem[ENT - BASE : ENT - BASE + 0x800])

    assert run(False) == run(True)


def test_the_lunge_halves_at_half_the_size(game: Game) -> None:
    """Far past its span the length is base + range, in world units times the size."""

    def lunged(size: float) -> float:
        game.lib.host_set(1, ctypes.c_float(CLIP_END))
        ctypes.memset(ctypes.addressof(game.mem), 0, 0x4000)
        game.pair = (1, 3)
        game.poke(addresses.ENTITY.SIZE_SCALE, "f", size)
        struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 9000.0)
        steer(game, lunge=LUNGE)
        game.play(46)
        settle(game, 2 + clip_steps(CLIP_END, SPEED))
        return entity_position(game)[1]

    full, half = lunged(1.0), lunged(0.5)
    assert full == pytest.approx(1100.0, abs=0.05) and half == pytest.approx(full / 2, abs=0.05)


# --- the target

TARGET = BASE + 0x2000  # a second entity in move_host.cpp's memory: what the monster aims at
HUNTER_POS = int(addresses.PLAYER_ENTITY) + int(addresses.ENTITY.POSITION)
TARGET_POS = TARGET + int(addresses.ENTITY.POSITION)


def aim_at(game: Game, x: float, z: float) -> None:
    """ENTITY.TARGET points at an entity standing at (x, z)."""
    struct.pack_into("<fff", game.mem, TARGET - BASE + addresses.ENTITY.POSITION, x, 0.0, z)
    game.poke(addresses.ENTITY.TARGET, "I", TARGET)


def test_the_aim_is_the_target(game: Game) -> None:
    aim_at(game, 5.0, 6.0)
    assert game.lib.mhfu_move_target_pos(ENT) == TARGET_POS


@pytest.mark.parametrize("kind", [2, 9])
def test_the_aim_is_the_stop_on_the_way_out(game: Game, kind: int) -> None:
    aim_at(game, 5.0, 6.0)
    game.poke(addresses.SCRIPT_TARGET.KIND, "H", kind)
    stop = ENT + int(addresses.ENTITY.PURSUIT)
    assert game.lib.mhfu_move_target_pos(ENT) == (stop if kind == 9 else TARGET_POS)


@pytest.mark.parametrize("pointer", [0, 0x1234, int(addresses.USER_RAM_END)])
def test_the_aim_falls_back_to_the_hunter(game: Game, pointer: int) -> None:
    """No target, or one that is not game memory."""
    game.poke(addresses.ENTITY.TARGET, "I", pointer)
    assert game.lib.mhfu_move_target_pos(ENT) == HUNTER_POS


def test_the_turn_follows_the_target_every_frame(game: Game) -> None:
    """The hunter is ahead; the target to the left, then to the right: it turns after whoever
    ENTITY.TARGET holds that frame, the way the donor's turn refreshes its target."""
    game.hunter_at(0.0, 1000.0)
    steer(game, turn=1, rate=0x400)
    game.play(46)
    aim_at(game, 1000.0, 0.0)
    for _ in range(2 + 0x4000 // 0x400):
        game.frame()
    assert yaw(game) == 0x4000
    aim_at(game, -1000.0, 0.0)
    for _ in range(0x8000 // 0x400):
        game.frame()
    assert yaw(game) == 0xC000
    game.poke(addresses.ENTITY.TARGET, "I", 0)  # the target is gone: the hunter, ahead
    for _ in range(0x4000 // 0x400):
        game.frame()
    assert yaw(game) == 0


def test_the_lunge_goes_to_the_target(game: Game) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.hunter_at(0.0, 3000.0)
    aim_at(game, 3000.0, 0.0)
    steer(game, lunge=LUNGE)
    game.play(46)
    settle(game, 3)
    aim_at(game, 0.0, -3000.0)  # read at the first frame only
    settle(game, 40)
    assert entity_position(game) == pytest.approx((lunge_total(3000.0), 0.0), abs=0.02)


# --- the turn and its rate


@pytest.mark.parametrize(("speed", "rate"), [(2.0, 1000), (2.8, 1400), (1.0, 500)])
def test_the_turn_rate_is_the_donors_at_clip_speed_1(game: Game, speed: float, rate: int) -> None:
    """A move's rate is its units a frame at speed 1; the move player times it by the clip's
    speed / 2 (1.0 calm, 1.4 enraged)."""
    game.speed = speed
    game.hunter_at(1000.0, 0.0)  # 0x4000 to the left
    steer(game, turn=1, rate=1000)
    game.play(46)
    steps = []
    last = 0
    for _ in range(2 + 0x4000 // rate + 3):
        game.frame()
        steps.append(yaw(game) - last)
        last = yaw(game)
    turning = [step for step in steps if step]
    assert turning[:-1] == [rate] * (len(turning) - 1) and 0 < turning[-1] <= rate
    assert yaw(game) == 0x4000


def test_the_hunter_turn_turns_base_and_the_curve_rides_on_top(game: Game) -> None:
    """The entity's own YAW is what turns toward the target; the clip's facing is added to it, so
    the body ends facing the target plus the clip's last key."""
    keys = tuple(0x80 * index for index in range(int(CLIP_END) // 2 + 1))
    game.hunter_at(1000.0, 1000.0)  # 0x2000
    steer(game, keys=keys, turn=1, rate=0x400)
    game.play(46)
    for _ in range(2 + clip_steps(CLIP_END, SPEED)):
        game.frame()
    assert game.steer_state("BASE", "H") == (0x2000,)
    assert yaw(game) == 0x2000 + keys[-1]


# --- a chain in place


def chained(game: Game, entry: int = 53, times: int = 1, **kwargs: int) -> None:
    """The next `times` ends are handed over in place to a move on `entry` (em_vhook's choke
    point), the move player's other arguments steer's."""
    move = Move(entry=entry, carrier_main=0, carrier_sub=1, back_main=NO_PAIR)
    fields = {field for field, _ in Move._fields_}
    for name, value in kwargs.items():
        if name in fields:
            setattr(move, name, value)
    spec = spec_of(game, **{name: value for name, value in kwargs.items() if name not in fields})  # type: ignore[arg-type]
    game.lib.host_chain(ctypes.byref(move), ctypes.byref(spec), times)


ENDS = [{"length": 10}, {"stop": 30}, {}]
"""How the first step ends: its AI frames, a clip frame, its clip."""


@pytest.mark.parametrize("end", ENDS)
def test_a_chain_dispatches_the_successor_in_the_frame_the_first_ends(
    game: Game, end: dict[str, int]
) -> None:
    """No carrier is entered between the two: the executor goes to the second entry in the frame
    the first step ends, and the second's frames count from there."""
    game.play(46, **end)
    chained(game, 53)
    frames = game.frames_calls(2 + clip_steps(CLIP_END, SPEED) + 1)
    flat = [call for frame in frames for call in frame]
    assert [call for call in flat if call[0] == "E"] == [("E", ENT, 0, 1, 0)]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 53]
    when = next(index for index, frame in enumerate(frames) if ("X", ENT, 53, 0, 0) in frame)
    assert [call[:2] for call in frames[when] if call[0] == "M"] == [("M", 0), ("M", ENT)]
    assert game.state("STARTED") == (2,) and game.state("END", "B") == (0,)
    assert game.state("STATE", "B") == (2,)


@pytest.mark.parametrize(("sight", "kept"), [("start", False), ("kept", True), ("now", False)])
def test_a_kept_lunge_goes_where_the_target_stood_a_step_before(
    game: Game, sight: steering.Sight, kept: bool
) -> None:
    """Its length is by the distance as its own clip starts either way."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 1000.0)
    steer(game)
    game.play(46, length=10)
    chained(game, 53, lunge=(*LUNGE, steering.SIGHTS.index(sight)))
    game.frames_calls(6)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 2000.0, 0.0, 0.0)
    settle(game, 40)
    total = lunge_total(2000.0)
    assert entity_position(game) == pytest.approx((0, total) if kept else (total, 0), abs=0.02)


def test_a_lunge_ahead_goes_by_the_facing_as_far_as_the_target_is(game: Game) -> None:
    steer(game, lunge=(*LUNGE, steering.SIGHTS.index("ahead")))
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 2000.0, 0.0, 0.0)
    game.play(46, length=40)
    settle(game, 40)
    assert entity_position(game) == pytest.approx((0, lunge_total(2000.0)), abs=0.02)


def test_a_lunge_along_the_bearing_of_now_follows_the_target(game: Game) -> None:
    """Its length stays the one its clip started with."""
    steer(game, lunge=(*LUNGE, steering.SIGHTS.index("now")))
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 2000.0)
    game.play(46, length=40)
    settle(game, 4)
    for _ in range(30):
        x_now, z_now = entity_position(game)
        struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, x_now + 50, 0.0, z_now)
        game.frame()
    assert entity_position(game) == pytest.approx((lunge_total(2000.0), 0), abs=0.1)


def test_a_chain_restarts_the_frame_count_and_the_attacks(game: Game) -> None:
    game.play(46, length=6, attacks=[(2, 6, 4)])  # type: ignore[arg-type]
    chained(game, 53)
    game.frames_calls(2 + 6)
    assert game.state("FRAMES") == (0,) and game.state("SPAWN_FRAME", "I") == (NEVER,)
    game.frames_calls(1)
    assert game.state("FRAMES") == (1,)


def test_a_chain_ends_the_windowed_attacks_of_the_step_before(game: Game) -> None:
    game.play(46, length=8, attacks=[(4, 6, 200)])  # type: ignore[arg-type]
    chained(game, 53)
    flat = [call for frame in game.frames_calls(2 + 8) for call in frame]
    assert [call[0] for call in flat].count("S") == 1 and [call[0] for call in flat].count("K") == 1


def test_a_class_2_wall_and_a_reaction_do_not_chain(game: Game) -> None:
    steer(game, walls=1)
    game.play(46)
    chained(game, 53, times=2)
    game.frames_calls(6)
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x00000001)
    game.poke(addresses.ENTITY.STUCK_WALL, "B", 1)
    flat = [call for frame in game.frames_calls(2) for call in frame]
    assert game.state("END", "B") == (STUCK,) and ("X", ENT, 53, 0, 0) not in flat
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0)
    game.pair = (1, 3)
    game.play(46)
    game.frames_calls(6)
    game.pair = (4, 1)
    flat = [call for frame in game.frames_calls(2) for call in frame]
    assert game.state("END", "B") == (PAIR,) and ("X", ENT, 53, 0, 0) not in flat


def test_a_wall_ends_into_the_successor_in_place(game: Game) -> None:
    steer(game, walls=1)
    game.play(46)
    chained(game, 53)
    game.frames_calls(6)
    game.poke(addresses.ENTITY.WALL_SECTORS, "I", 0x40000000)
    flat = [call for frame in game.frames_calls(2) for call in frame]
    assert ("X", ENT, 53, 0, 0) in flat and game.state("STARTED") == (2,)


FIRST_CURVE = tuple(100 * index for index in range(int(CLIP_END) // 2 + 1))
SECOND_CURVE = tuple(0x2000 + 30 * index for index in range(int(CLIP_END) // 2 + 1))
"""The two steps' turn curves: the second starts 0x2000 off where the first left YAW."""


def signed(value: int) -> int:
    """A YAW difference as a signed 16-bit."""
    value &= 0xFFFF
    return value - 0x10000 if value >= 0x8000 else value


def curve_at(keys: tuple[int, ...], cursor: float) -> int:
    """The keys every STEER_KEY_STEP clip frames, joined by straight lines."""
    index = min(int(cursor / 2), len(keys) - 1)
    if index >= len(keys) - 1:
        return keys[-1]
    return keys[index] + round((keys[index + 1] - keys[index]) * (cursor / 2 - index))


def two_steps(game: Game, blend: int) -> tuple[int, int]:
    """Step one (turn curve FIRST_CURVE, to clip frame 40) hands over to step two (SECOND_CURVE) in
    place; runs to the AI frame that starts the second: (base, the ramp's start)."""
    game.lib.host_blend(blend)
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    steer(game, keys=FIRST_CURVE)
    game.play(46, stop=40)
    chained(game, 53, keys=SECOND_CURVE)
    while game.state("STARTED")[0] != 2:
        game.frame()
    return int(game.steer_state("BASE", "H")[0]), int(game.steer_state("RAMP", "h")[0])


def weight(left: int, blend: int) -> float:
    """What the engine blends the clip's pose in by, `left` of `blend` still to count down."""
    share = (blend - left + 1) / blend
    return share * share * (3 - 2 * share)


def test_a_chained_step_keeps_the_base_and_ramps_the_jump_out(game: Game) -> None:
    """YAW = base + curve + ramp; the ramp starts where YAW is continuous and falls to 0 as the
    pose blends in, the blend read after the dispatch."""
    blend = 4
    base, ramp = two_steps(game, blend)
    assert base == 0x1000  # kept: the first step's base, not YAW
    assert game.state("STARTED") == (2,) and game.steer_state("KEEP", "B") == (0,)  # taken
    (blend_count,) = game.steer_state("BLEND", "H")
    assert blend_count == blend + 1
    assert curve_at(SECOND_CURVE, 0) + ramp == curve_at(FIRST_CURVE, 40.0)
    for left in range(int(blend_count), -3, -1):
        (cursor,) = game.steer_state("CURSOR")
        rest = 1 - weight(left, int(blend_count)) if left > 0 else 0
        want = base + curve_at(SECOND_CURVE, cursor) + round(ramp * rest)
        assert yaw(game) == want & 0xFFFF
        game.frame()


def test_what_a_step_starts_with_shows_as_its_clip_does(game: Game) -> None:
    """The first sample and code turn count in the AI frame the clip starts in, after what the step
    before left: its last travel, along its own yaw."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=((0, 0), (0, 10), (0, 20)))
    game.play(46, stop=4)
    chained(game, 53, turns=(0x4000,), samples=((0, 100), (0, 103)))
    game.frames_calls(3)
    assert (yaw(game), entity_position(game)) == (0, pytest.approx((0.0, 10.0), abs=0.02))
    game.frame()
    assert game.state("STARTED") == (2,) and yaw(game) == 0x4000
    assert entity_position(game) == pytest.approx((0.0, 120.0), abs=0.02)
    game.frame()
    assert yaw(game) == 0x4000
    assert entity_position(game) == pytest.approx((0.0, 123.0), abs=0.02)


@pytest.mark.parametrize("still", [False, True])
def test_a_lead_moves_the_monster_while_the_clip_blends_in(game: Game, still: bool) -> None:
    """By the pose's weight along its yaw, at the clip's speed and its size, the engine left out;
    whole in the last AI frame with a negative blend."""
    blend, lead = 3, (steering.sample(4.0), steering.sample(-20.0))
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.5)
    game.poke(addresses.ENTITY.YAW, "H", 0x4000)
    steer(game)
    game.speed = 3.0
    for part in range(addresses.ENTITY.CLIP_BLOCKS.count or 0):
        game.poke(game.block(part) + addresses.CLIP_BLOCK.SPEED, "f", game.speed)
    sign = -1 if still else 1
    game.play(46, start=10, blend=sign * 2 * blend, lead=Sample(*lead), leads=1)
    calls = [call for frame in game.frames_calls(2) for call in frame]
    assert ("X", ENT, 46, -2 * blend & 0xFFFFFFFF, 10) in calls
    path = [entity_position(game)]
    for _ in range(blend + 2):
        game.frame()
        path.append(entity_position(game))
    shares = [weight(left, blend + 1) for left in range(blend + 1, 0, -1)]
    if still:
        shares = [0.0] * blend + [1.0]
    full = 1.5 * game.speed / steering.STEP
    reach = [full * sum(shares[:count]) for count in range(1, blend + 2)]
    want = [(-20.0 * far, -4.0 * far) for far in (*reach, reach[-1], reach[-1])]
    assert path == [pytest.approx(point, abs=0.05) for point in want]


def test_a_chained_step_without_a_blend_has_no_ramp(game: Game) -> None:
    base, _ = two_steps(game, 0)
    assert game.steer_state("BLEND", "H") == (0,)
    assert yaw(game) == (base + SECOND_CURVE[0]) & 0xFFFF


def test_a_step_that_starts_on_a_host_clip_takes_the_entitys_yaw_as_base(game: Game) -> None:
    game.lib.host_blend(3)
    game.poke(addresses.ENTITY.YAW, "H", 0x1234)
    steer(game, keys=SECOND_CURVE)
    game.play(46)
    game.frames_calls(3)
    assert game.steer_state("BASE", "H") == (0x1234,)
    (ramp,) = game.steer_state("RAMP", "h")
    assert ramp == signed(-SECOND_CURVE[0])  # YAW continuous at the switch
    assert yaw(game) != 0x1234 + SECOND_CURVE[0]  # the jump is still being ramped out


def test_the_hunter_turn_carries_over_a_chain_through_base(game: Game) -> None:
    """The base the first step turned is the one the second starts from."""
    game.hunter_at(1000.0, 1000.0)
    steer(game, turn=1, rate=0x200)
    game.play(46, stop=24)
    chained(game, 53, keys=SECOND_CURVE)
    while game.state("STARTED")[0] != 2:
        game.frame()
    (base,) = game.steer_state("BASE", "H")
    game.frame()
    assert 0 < base < 0x2000 and game.steer_state("BASE", "H") == (base,)


def test_a_step_that_settles_turns_out_what_the_last_one_left(game: Game) -> None:
    """Its base turns by the hand-over's share in each AI frame it stands, and its code turn and
    travel begin where the blend ends."""
    game.lib.host_blend(3)
    game.lib.host_settle(0x400, 0, 0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    game.play(46, stop=24)
    chained(game, 53, settles=1, turns=(0, 0x100), samples=((0, 0), (0, 100)))
    while game.state("STARTED")[0] != 2:
        game.frame()
    start, bases, places = entity_position(game), [], []
    for _ in range(5):
        game.frame()
        bases.append(game.steer_state("BASE", "H")[0])
        places.append(entity_position(game))
    assert bases == [0x1400, 0x1800, 0x1C00, 0x1D00, 0x1D00]
    assert places[2] == start and places[3] != start
    game.play(46)
    game.frames_calls(2)
    assert game.steer_state("SETTLE", "h") == (0,)  # only a chain hands an angle over


@pytest.mark.parametrize(("size", "speed"), [(1.0, SPEED), (1.2, 1.5)])
def test_a_step_that_settles_slides_along_the_worlds_axes(
    game: Game, size: float, speed: float
) -> None:
    """Whichever way it faces, in the AI frames it stands alone: by its size and clip speed."""
    game.lib.host_blend(3)
    game.lib.host_settle(0x400, 80, -40)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", size)
    game.poke(addresses.ENTITY.YAW, "H", 0x4000)
    game.speed = speed
    game.play(46, stop=24)
    chained(game, 53, settles=1)
    while game.state("STARTED")[0] != 2:
        game.frame()
    start, places = entity_position(game), []
    for _ in range(5):
        game.frame()
        places.append(entity_position(game))
    reach = size * speed / (addresses.STEER_KEY_STEP * addresses.STEER_TRAVEL_SCALE)
    ways = [(x - start[0], z - start[1]) for x, z in places]
    for way, frames in zip(ways, (1, 2, 3, 3, 3), strict=True):
        assert way == pytest.approx((80 * reach * frames, -40 * reach * frames), abs=1e-3)


def test_a_chained_steps_travel_goes_along_base_not_the_drawn_yaw(game: Game) -> None:
    """The first clip ends with a facing key, so the drawn YAW is off base when the second step
    starts; its travel is in the entity's own frame, the base."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    steer(game, keys=FIRST_CURVE)
    game.play(46, stop=40)
    chained(game, 53, keys=SECOND_CURVE, samples=((0, 0), (0, 100)))
    while game.state("STARTED")[0] != 2:
        game.frame()
    start = entity_position(game)
    game.frame()
    assert abs(signed(yaw(game) - 0x1000)) > 0x400  # drawn well off base
    for _ in range(clip_steps(CLIP_END, SPEED)):
        game.frame()
    delta_x, delta_z = world(0x1000, 0, 100)
    assert entity_position(game) == pytest.approx(
        (start[0] + delta_x, start[1] + delta_z), abs=0.02
    )


# --- the code turn and aim

TURN = 0x10000


def turn_curve(turns: tuple[int, ...], cursor: float, start: int = 0) -> float:
    """The code turn at clip frame `cursor`: straight lines every STEER_KEY_STEP frames, held past
    the last value."""
    position = (cursor - start) / steering.STEP
    if position <= 0:
        return float(turns[0])
    if position >= len(turns) - 1:
        return float(turns[-1])
    index = int(position)
    return turns[index] + (turns[index + 1] - turns[index]) * (position - index)


def round_away(value: float) -> int:
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def base_of(game: Game) -> int:
    return int(game.steer_state("BASE", "H")[0])


def playing(game: Game, frames: int) -> list[tuple[float, int]]:
    """(the cursor the step saw, base) after each of `frames` AI frames from the one that starts
    the clip."""
    out = []
    for _ in range(frames):
        game.frame()
        if game.state("STATE", "B")[0] == ENTERING:
            continue
        out.append((game.steer_state("CURSOR")[0], base_of(game)))
    return out


CODE_TURN = (120, 300, 900, 2400, 5000, 8000, 9000, 9100)


@pytest.mark.parametrize(
    ("speed", "blend", "start"), [(2.0, 0, 0), (2.8, 0, 0), (2.0, 3, 0), (2.0, 0, 6)]
)
def test_the_code_turn_moves_base_along_its_curve(
    game: Game, speed: float, blend: int, start: int
) -> None:
    """Scale 1: base is where the curve puts it at the clock, whatever the cursor's rate, the
    blend's hold and the start; the keys ride on top and are not part of it."""
    game.lib.host_blend(blend)
    game.speed = speed
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    steer(game, turns=CODE_TURN, keys=FIRST_CURVE)
    game.play(46, start=start)
    seen = playing(game, 2 + blend + clip_steps(CLIP_END - start, speed))
    assert len(seen) > 8
    for clock, (_, base) in zip(clocks((cursor for cursor, _ in seen), start), seen, strict=True):
        assert base == (0x1000 + round_away(turn_curve(CODE_TURN, clock))) & 0xFFFF
    assert seen[-1][1] == (0x1000 + CODE_TURN[-1]) & 0xFFFF
    assert sum(cursor == start for cursor, _ in seen) == 1 + blend


def test_a_code_turn_goes_on_past_half_a_turn(game: Game) -> None:
    """Its values wrap; between two it goes the short way."""
    game.speed = 1.0
    steer(game, turns=(0, 0x5000, -0x6000, -0x1000))
    game.play(46)
    seen = [base for _, base in playing(game, 9)]
    assert seen[-8:-1] == [0, 0x2800, 0x5000, 0x7800, 0xA000, 0xC800, 0xF000]


def test_a_loop_carries_the_code_turn_on(game: Game) -> None:
    steer(game, turns=(0, 100, 200, 300))
    game.play(46)
    playing(game, 6)
    block = game.block(0)
    game.poke(block + addresses.CLIP_BLOCK.PHASE, "f", 0.0)  # the engine wrapped the cursor
    game.poke(block + addresses.CLIP_BLOCK.LOOP_START, "f", 0.0)
    game.frame()
    assert base_of(game) == 300  # the rest of the curve, then the part from the loop start
    game.frame()
    assert base_of(game) == 300 + 100  # the cursor is at 2 again


def bearing_of(game: Game, x: float, z: float) -> int:
    return int(game.lib.mhfu_steer_bearing(x, z))


SHAPE = (0, 3, 20, 55, 90, 100)
"""How a code turn grows, in percent of its total."""


@pytest.mark.parametrize("degrees", [30, -30, 150, -150])
@pytest.mark.parametrize("total", [0x4000, -0x2000, 0x7FFF])
def test_aim_turns_exactly_the_angle_to_the_target(game: Game, degrees: int, total: int) -> None:
    """s is the angle to the target on the first frame over the curve's total: any curve (its shape,
    size and sign) turns the move exactly that, and the target moving later changes nothing."""
    turns = tuple(total * index // 100 for index in SHAPE)
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    angle = math.radians(degrees) + 0x1000 / TURN * math.tau
    x, z = 1000 * math.sin(angle), 1000 * math.cos(angle)
    aim_at(game, x, z)
    steer(game, turns=turns, turn=4)
    game.play(46)
    playing(game, 3)
    aim_at(game, -z, x)  # read on the first frame only
    seen = playing(game, 2 + clip_steps(CLIP_END, SPEED))
    want = bearing_of(game, x, z)
    assert base_of(game) == want and seen[-1][1] == want
    assert abs(signed(base_of(game) - 0x1000) - round(degrees * TURN / 360)) <= 1
    assert game.steer_state("TURN_SCALE")[0] == pytest.approx(
        signed(want - 0x1000) / (turns[-1] - turns[0]), rel=1e-6
    )


AIM_WINDOW = (10, 22)


@pytest.mark.parametrize(
    ("degrees", "most", "turned"),
    [(40, 120, 40), (-40, 120, -40), (170, 120, 120), (-170, 120, -120), (170, 180, 170)]
    + [(40, 360, 40), (-40, 360, 320), (-40, -360, -40), (40, -360, -320), (10, -200, -200)],
)
def test_aim_spreads_the_angle_across_its_window(
    game: Game, degrees: int, most: int, turned: int
) -> None:
    """The angle on the first frame, whatever the target does later, by the cursor: the short way
    up to `most`, or past half a turn always to the side of its sign."""
    low, high = AIM_WINDOW
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    angle = math.radians(degrees) + 0x1000 / TURN * math.tau
    x, z = 1000 * math.sin(angle), 1000 * math.cos(angle)
    aim_at(game, x, z)
    steer(game, turn=4, total=most * TURN // 360, win_from=low, win_to=high)
    game.play(46)
    playing(game, 3)
    aim_at(game, -z, x)
    for cursor, base in playing(game, 2 + clip_steps(CLIP_END, SPEED)):
        share = min(max((cursor - low) / (high - low), 0.0), 1.0)
        assert abs(signed(base - 0x1000 - round(turned * TURN / 360 * share))) <= 2
    assert game.steer_state("TURN_SCALE") == (1.0,)


def test_an_aim_that_starts_inside_its_window_turns_the_rest_of_it(game: Game) -> None:
    aim_at(game, 1000.0, 0.0)  # 0x4000
    steer(game, turn=4, total=TURN // 2, win_from=0, win_to=20)
    game.play(46, start=15)
    playing(game, 20)
    assert base_of(game) == 0x1000


def test_aim_follows_the_curve_in_proportion(game: Game) -> None:
    turns = tuple(100 * index for index in SHAPE)
    aim_at(game, 1000.0, 0.0)  # 0x4000
    steer(game, turns=turns, turn=4)
    game.play(46)
    for cursor, base in playing(game, 2 + clip_steps(CLIP_END, SPEED)):
        assert base == round_away(0x4000 * turn_curve(turns, cursor) / turns[-1]) & 0xFFFF


@pytest.mark.parametrize("turns", [(0, 0, 0), ()])
def test_aim_with_no_total_turns_nothing(game: Game, turns: tuple[int, ...]) -> None:
    game.poke(addresses.ENTITY.YAW, "H", 0x1000)
    aim_at(game, 1000.0, 0.0)
    steer(game, turns=turns, turn=4)
    game.play(46)
    playing(game, 20)
    assert base_of(game) == 0x1000 and game.steer_state("TURN_SCALE")[0] == 0.0


def test_aim_at_a_target_on_the_monster_turns_nothing(game: Game) -> None:
    game.poke(addresses.ENTITY.POSITION, "fff", 5.0, 0.0, 6.0)
    aim_at(game, 5.0, 6.0)
    steer(game, turns=(0, 1000, 2000), turn=4)
    game.play(46)
    playing(game, 10)
    assert base_of(game) == 0


def test_the_aim_is_the_target_not_the_hunter(game: Game) -> None:
    game.hunter_at(0.0, 1000.0)
    aim_at(game, 1000.0, 0.0)
    steer(game, turns=(0, 4000, 8000), turn=4)
    game.play(46)
    playing(game, 12)
    assert base_of(game) == 0x4000


# --- the blend, more than one turn, the clip's speed, travel along the turn


@pytest.mark.parametrize("blend", [1, 12, -6])
def test_the_blend_goes_to_the_executor(game: Game, blend: int) -> None:
    """MOVE.BLEND is the executor's a2, on a chain head and on a step started in place."""
    game.play(46, stop=20, blend=blend)
    chained(game, 53, blend=blend)
    calls = [call for frame in game.frames_calls(30) for call in frame]
    assert [call for call in calls if call[0] == "X"] == [
        ("X", ENT, 46, blend & 0xFFFFFFFF, 0),
        ("X", ENT, 53, blend & 0xFFFFFFFF, 0),
    ]


def turns_seen(game: Game, frames: int) -> list[tuple[float, int]]:
    """(the cursor an AI frame leaves, what base turned in it) from the second playing frame."""
    seen = playing(game, frames)
    return [
        (last_cursor, signed(base - last_base))
        for (last_cursor, last_base), (_, base) in zip(seen, seen[1:], strict=False)
    ]


def extra(spec: ctypes.Structure, *turns: dict[str, int]) -> None:
    """More turns for `spec`, STEER_PARAMS fields by name."""
    spec.extra_count = len(turns)
    for index, turn in enumerate(turns):
        for name, value in turn.items():
            setattr(spec.extras[index], name, value)


def test_each_turn_keeps_to_its_own_window(game: Game) -> None:
    """One toward the target in [4, 8), one away from it in [12, 16) at another rate, and a fixed
    one across (20, 24], in one move."""
    aim_at(game, 1000.0, 0.0)
    spec = spec_of(game, turn=1, rate=100, win_from=4, win_to=8)
    away = {"turn": 2, "rate": 300, "win_from": 12, "win_to": 16}
    extra(spec, away, {"turn": 3, "total": -500, "win_from": 20, "win_to": 24})
    game.lib.mhfu_move_steer(ctypes.byref(spec))
    game.play(46)
    want = {4.0: 100, 6.0: 100, 12.0: -300, 14.0: -300, 20.0: -250, 22.0: -250}
    seen = turns_seen(game, 20)
    assert seen[-1][0] > 24 and {cursor: turn for cursor, turn in seen if turn} == want


@pytest.mark.parametrize(("hold", "want"), [(0, (4, 3)), (1, (0, 3)), (2, (4, 0))])
def test_a_turn_while_the_clip_stands(game: Game, hold: int, want: tuple[int, int]) -> None:
    """Turns toward the target in the 4 AI frames the clip stands at its start, and in the window
    [0, 6): by HOLD both, only the window's, or only those."""
    aim_at(game, 1000.0, 0.0)
    steer(game, turn=1, rate=100, win_from=0, win_to=6, hold=hold)
    game.play(46, blend=8)
    seen = playing(game, 20)
    assert [cursor for cursor, _ in seen[:6]] == [0.0] * 5 + [2.0]
    assert (seen[4][1] // 100, (seen[-1][1] - seen[4][1]) // 100) == want


ENRAGED = 0x20


@pytest.mark.parametrize(("flags", "base"), [(0, 1.0), (ENRAGED, 1.4)])
def test_the_clips_speed_follows_its_keys_and_ends_with_the_move(
    game: Game, flags: int, base: float
) -> None:
    """ENTITY.CLIP_RATE by the cursor, on top of the rage's, which the engine writes every frame;
    the engine's own back at the end. A calm monster's nobody writes."""
    game.poke(addresses.ENTITY.FLAGS, "I", flags)
    game.poke(addresses.ENTITY.CLIP_RATE, "f", 1.0)
    spec = spec_of(game, speed_count=2)
    for index, key in enumerate(((0, 50), (10, 150))):
        spec.speeds[index].frame, spec.speeds[index].percent = key
    game.lib.mhfu_move_steer(ctypes.byref(spec))
    game.play(46, stop=20)
    rates = {}
    for _ in range(14):
        if flags:
            game.poke(addresses.ENTITY.CLIP_RATE, "f", base)
        game.frame()
        rates[game.steer_state("CURSOR")[0]] = game.peek(addresses.ENTITY.CLIP_RATE, "f")[0]
    assert game.state("STATE", "B") == (DONE,)
    assert {cursor: round(rate / base, 3) for cursor, rate in rates.items()} == {
        **dict.fromkeys((0.0, 2.0, 4.0, 6.0, 8.0), 0.5),
        **dict.fromkeys((10.0, 12.0, 14.0, 16.0, 18.0), 1.5),
        20.0: 1.0,
    }


def test_a_move_without_speeds_leaves_the_rate_alone(game: Game) -> None:
    game.poke(addresses.ENTITY.CLIP_RATE, "f", 0.8)
    game.play(46, stop=20)
    for _ in range(14):
        game.frame()
        assert game.peek(addresses.ENTITY.CLIP_RATE, "f") == pytest.approx((0.8,))


@pytest.mark.parametrize(("along", "want"), [("facing", (10.0, -10.0)), ("faced", (10.0, 10.0))])
def test_travel_along_the_turn(game: Game, along: steering.Along, want: Point) -> None:
    """Each AI frame's travel goes along the yaw it was turned to, or the one it had before."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    way = steering.ALONG.index(along)
    steer(game, samples=((0, 0), (0, 10), (0, 20)), turn=3, total=0x8000, frames=2, along=way)
    game.play(46)
    settle(game, 8)
    assert entity_position(game) == pytest.approx(want, abs=0.02)


@pytest.mark.parametrize(
    ("along", "yaw_word", "keeps"),
    [("target", 0, (1, 1)), ("target", 0x4000, (1, 1)), ("target_z", 0x4000, (0, 1))],
)
def test_travel_toward_where_the_hunter_stood(
    game: Game, along: str, yaw_word: int, keeps: tuple[int, int]
) -> None:
    """z goes to where the hunter stands as the move starts, whatever the yaw and wherever he goes
    after; TARGET_Z keeps the world's z of it alone, a lunge's too."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.poke(addresses.ENTITY.YAW, "H", yaw_word)
    game.hunter_at(600.0, 800.0)
    start = entity_position(game)
    steer(
        game,
        samples=((0, 0), (0, 50), (0, 100)),
        lunge=(4, 8, 0.0, 1000.0, 40.0, 0.0),
        along=steering.ALONG.index(along),  # type: ignore[arg-type]
    )
    game.play(46)
    settle(game, 3)
    game.hunter_at(-900.0, 0.0)
    settle(game, 8)
    want = [start[0] + 0.6 * 140 * keeps[0], start[1] + 0.8 * 140 * keeps[1]]
    assert entity_position(game) == pytest.approx(want, abs=0.5)


def ends_near(game: Game, away: Callable[[int], float], how: int = 0, loops: float = 0.0) -> int:
    """The AI frame a move with near frames 20, 30 and 40 ends in, 40 being where its clip ends or
    goes back to `loops`, with the target `away` by the AI frame; 0 where it plays 60 of them."""
    game.play(46, near_frames=(20, 30, 40), near=100, near_how=how, length=60)
    for frame in range(62):
        x, z = entity_position(game)
        aim_at(game, x, z + away(frame - 1))
        game.frame()
        if game.state("STATE", "B")[0] == DONE:
            break
        block = game.block(0)
        if loops and game.peek(block + addresses.CLIP_BLOCK.PHASE, "f")[0] > 40.0:
            game.poke(block + addresses.CLIP_BLOCK.LOOP_START, "f", loops)
            game.poke(block + addresses.CLIP_BLOCK.PHASE, "f", loops - 1.0)
    ended = int(game.state("END_FRAME")[0])
    return 0 if ended == 60 else ended


ONCE, PASS = 2, 0x10
NEARS = [
    (lambda frame: 99.0, 0, 10),
    (lambda frame: 100.0, 0, 0),
    (lambda frame: 99.0 if frame > 10 else 500.0, 0, 15),
    (lambda frame: 99.0 if frame < 5 else 500.0, 0, 0),
    (lambda frame: 99.0 if frame < 5 else 500.0, ONCE, 10),
    (lambda frame: 99.0, PASS, 15),
    (lambda frame: 99.0, 2 * PASS, 20),
    (lambda frame: 99.0 if 11 < frame < 14 else 500.0, ONCE | PASS, 20),
]


@pytest.mark.parametrize(("away", "how", "ended"), NEARS)
def test_a_move_ends_early_with_the_target_near(
    game: Game, away: Callable[[int], float], how: int, ended: int
) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    assert ends_near(game, away, how) == ended


def test_near_is_scaled_by_the_size(game: Game) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 2.0)
    assert ends_near(game, lambda frame: 199.0) == 10


@pytest.mark.parametrize(
    ("ending", "ended"), [({}, 20), ({"length": 50}, 50), ({"near_how": 8}, 0)]
)
def test_a_loop_plays_on_where_something_else_ends_it(
    game: Game, ending: dict[str, int], ended: int
) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.hunter_at(0.0, 5000.0)
    game.play(46, **ending)
    flags = game.block(0) + addresses.CLIP_BLOCK.FLAGS
    for frame in range(60):
        game.frame()
        if frame == 21 and ended != 20:
            assert game.peek(flags, "H")[0] == 3  # nor does the carrier see it end
        game.poke(flags, "H", 2 if frame == 20 else 3)
        game.poke(game.block(0) + addresses.CLIP_BLOCK.PHASE, "f", 2.0 * (frame % 20))
    assert game.state("END_FRAME")[0] == ended


@pytest.mark.parametrize(("since", "ended"), [(0, 10), (11, 15), (21, 27)])
def test_a_loop_comes_to_the_near_frames_again(game: Game, since: int, ended: int) -> None:
    """But not to the one it goes on from."""
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    away = lambda frame: 99.0 if frame >= since else 500.0  # noqa: E731
    assert ends_near(game, away, loops=20.0) == ended


@pytest.mark.parametrize(("how", "ended"), [(0, 0), (4, 15)])
def test_near_is_past_where_the_target_stood_too(game: Game, how: int, ended: int) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=tuple((0, 25 * at) for at in range(31)))  # past 300 at frame 25
    assert ends_near(game, lambda frame: 300.0, how=how) == ended


@pytest.mark.parametrize(("first", "ended"), [(0, 4), (20, 22)])
def test_a_walk_goes_as_far_as_the_target_was_at_its_first_frame(
    game: Game, first: int, ended: int
) -> None:
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    steer(game, samples=tuple((0, 25 * at) for at in range(31)))
    x, z = entity_position(game)
    aim_at(game, x, z - 100.0)
    game.play(46, near_frames=(first,), near=0, near_how=8, length=60)
    while game.state("STATE", "B")[0] != DONE:
        game.frame()
    assert game.state("END_FRAME")[0] == ended
