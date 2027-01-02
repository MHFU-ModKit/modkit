# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""em_vhook's brain on the host with the real move player: own moves played by slot when asked,
after the move before, or by a rule; the rules entering pairs; their conditions, effects and
signals on the board; the tail cut holding them for its drop; and the tail tip after the species
brain. One AI frame per call (mhfu_em_host_frame: the brain, then the C step), against
em_host.cpp's engine."""

import ctypes
import math
import struct
from collections.abc import Callable, Sequence

import pytest
from mhfu import addresses, steering
from mhfu.steering import Lunge
from mhfu.testing import struct_type
from mhfu_port import layout, manifest, moves, travel
from mhfu_port.manifest import Swing
from mhfu_port.moves import Pools
from modkit_testing.host_entity import BASE, ENT, HostEntity, bind_host, clip_steps

PMO = BASE + 0x3900
JOINTS = BASE + 0x4000
CLIP_END = 20.0
SPEED = 2.0
NO_VALUE = ANY = 0xFF
UNLIMITED = 0xFFFF_FFFF
CLIP, BACK, PAIR, STOPPED = 1, 2, 3, 4
PLAYING, DONE = 2, 4
KIND = addresses.MONSTER_EVENT_KIND.number
NOTICED, FLINCH, BROKEN, TAIL = (
    KIND("noticed"),
    KIND("flinch"),
    KIND("part_broken"),
    KIND("tail_cut"),
)
ENRAGED, CALMED = KIND("enraged"), KIND("calmed")
ENTERED = KIND("combat_entered")
NO_PLAY = 4  # MHFU_EM_RULE_NO_PLAY
RULES = addresses.EM_CFG.RULES.count or 0
MOVES = addresses.EM_MOVES.MOVES.count or 0
COMBOS = addresses.EM_MOVES.COMBOS.count or 0


Move = struct_type("MOVE")


Operation = struct_type("EM_OP")


def cond(name: str, arg: int = 0, value: int = 0) -> Operation:
    return Operation(addresses.EM_COND.number(name), arg, value)


def effect(name: str, arg: int = 0, value: int = 0) -> Operation:
    return Operation(addresses.EM_EFFECT.number(name), arg, value)


class Rule(ctypes.Structure):
    _fields_ = [
        ("from_mask", ctypes.c_uint8),
        ("from_sub", ctypes.c_uint8),
        ("to_main", ctypes.c_uint8),
        ("to_sub", ctypes.c_uint8),
        ("mode", ctypes.c_uint8),
        ("flags", ctypes.c_uint8),
        ("from_move", ctypes.c_uint8),
        ("play_move", ctypes.c_uint8),
        ("min_frames", ctypes.c_uint32),
        ("dist_lo", ctypes.c_float),
        ("dist_hi", ctypes.c_float),
        ("cooldown", ctypes.c_uint32),
        ("count", ctypes.c_uint32),
        ("on", ctypes.c_uint8),
        ("part", ctypes.c_uint8),
        ("force", ctypes.c_uint8),
        ("signal", ctypes.c_uint8),
        ("conds", Operation * (addresses.EM_RULE.CONDS.count or 0)),
        ("effects", Operation * (addresses.EM_RULE.EFFECTS.count or 0)),
    ]


class Status(ctypes.Structure):
    """mhfu_em_status_t."""

    _fields_ = [
        *[(name, ctypes.c_uint32) for name in ("installed", "ai_ticks", "act_enters", "last_pair")],
        ("frames", ctypes.c_uint32),
        ("dist", ctypes.c_float),
        *[
            (name, ctypes.c_uint32)
            for name in ("sub_hits", "sub_landed", "sub_last_in", "brain_fires")
        ],
        *[
            (name, ctypes.c_uint32)
            for name in ("req_pending", "req_done", "req_result", "ring_idx")
        ],
        ("ring", ctypes.c_uint32 * 8),
        ("rule_fired", ctypes.c_uint32 * RULES),
        ("rule_left", ctypes.c_uint32 * RULES),
        ("sub_left", ctypes.c_uint32 * 4),
        *[
            (name, ctypes.c_uint32)
            for name in (
                "events_muted",
                "tip_pairs",
                "tip_copies",
                "look_joints",
                "look_frames",
                "cut_waits",
            )
        ],
        ("vars", ctypes.c_int32 * (addresses.EM_BOARD.VARS.count or 0)),
        ("broken", ctypes.c_uint32),
        ("sever_pct", ctypes.c_int32),
        ("gate_refused", ctypes.c_uint32),
        ("natural_rage", ctypes.c_uint32),
        ("own_enters", ctypes.c_uint32),
        ("own_last", ctypes.c_uint32),
    ]


class FatStatus(ctypes.Structure):
    """mhfu_fatigue_status_t."""

    _fields_ = [
        ("armed", ctypes.c_uint32),
        ("stamina", ctypes.c_int32),
        ("tired", ctypes.c_uint32),
        ("left", ctypes.c_uint32),
        ("charges", ctypes.c_uint32),
        ("spells", ctypes.c_uint32),
        ("gauge", ctypes.c_int32),
    ]


class ChgStatus(ctypes.Structure):
    """mhfu_charge_status_t."""

    _fields_ = [
        ("armed", ctypes.c_uint32),
        ("charged", ctypes.c_uint32),
        ("gauge", ctypes.c_int32),
        ("durability", ctypes.c_int32),
        ("cooldown", ctypes.c_int32),
        *[
            (name, ctypes.c_uint32)
            for name in ("up_starts", "transforms", "discharges", "hits", "asked")
        ],
    ]


class Game(HostEntity):
    def __init__(self, lib: ctypes.CDLL) -> None:
        super().__init__(lib, 0x8000)

    def frame(self) -> None:
        """One AI frame: the brain and the step, then each playing clip advances."""
        self.lib.mhfu_em_host_frame(ENT)
        self.advance_clips(SPEED)

    def frames(self, count: int) -> None:
        for _ in range(count):
            self.frame()

    def move(self, field: str, fmt: str = "I") -> int:
        base = int(self.lib.mhfu_move_state())
        return int(
            struct.unpack_from(
                "<" + fmt, ctypes.string_at(base + getattr(addresses.MOVE_STATE, field), 4)
            )[0]
        )

    def moves(self, field: str) -> int:
        base = int(self.lib.mhfu_em_moves())
        return int(
            struct.unpack_from(
                "<I", ctypes.string_at(base + getattr(addresses.EM_MOVES, field), 4)
            )[0]
        )

    def own(
        self,
        slot: int,
        entry: int,
        after: int = NO_VALUE,
        keys: Sequence[int] = (),
        *,
        turn: int = 0,
        window: tuple[int, int] = (0, 0),
        samples: Sequence[tuple[int, int]] = (),
        lunge: tuple[int, int, float, float, float, float] | None = None,
        turns: Sequence[int] = (),
        extras: Sequence[int] = (),
        speeds: Sequence[tuple[int, int]] = (),
        along: int = 0,
        settles: int = 0,
        slides: Sequence[tuple[int, int, int]] = (),
        right: int = NO_VALUE,
        ahead: tuple[int, int] = (NO_VALUE, 0),
        hand: bytes = bytes(8),
        **kwargs: int,
    ) -> int:
        """Own move `slot`; `keys` are its turn keys, `turn` and `window` its steer's (a hunter
        turn at rate 64), `samples` its travel in sample units, `lunge` (lo, hi, near, span,
        base, range), `turns` its code turn, `extras` the rates of more hunter turns, `speeds`
        its clip's (frame, percent) and `slides` (from, x, z) in sample units; `after`, `right` and
        `ahead` (AHEAD, WITHIN) are its EM_THEN."""
        move = Move(entry=entry, carrier_main=0, carrier_sub=2, back_main=NO_VALUE)
        for field, value in kwargs.items():
            setattr(move, field, value)
        spec = ctypes.create_string_buffer(addresses.STEER_SPEC.size)
        self.lib.mhfu_steer_init_spec(spec)
        struct.pack_into("<H", spec, addresses.STEER_SPEC.KEY_COUNT, len(keys))
        struct.pack_into(f"<{len(keys)}H", spec, addresses.STEER_SPEC.KEYS, *keys)
        steer_offset = addresses.STEER_SPEC.STEER
        struct.pack_into("<BBH", spec, steer_offset + addresses.STEER_PARAMS.TURN, turn, 0, 64)
        struct.pack_into("<HH", spec, steer_offset + addresses.STEER_PARAMS.WIN_FROM, *window)
        struct.pack_into("<H", spec, addresses.STEER_SPEC.SAMPLE_COUNT, len(samples))
        for index, sample in enumerate(samples):
            struct.pack_into("<hh", spec, int(addresses.STEER_SPEC.SAMPLES) + 4 * index, *sample)
        if lunge:
            struct.pack_into("<HHffff", spec, addresses.STEER_SPEC.LUNGE, *lunge)
        struct.pack_into("<H", spec, addresses.STEER_SPEC.TURN_COUNT, len(turns))
        struct.pack_into(f"<{len(turns)}h", spec, addresses.STEER_SPEC.TURNS, *turns)
        fields, params = addresses.STEER_SPEC, addresses.STEER_PARAMS
        struct.pack_into("<BBB", spec, fields.ALONG, along, len(extras), len(speeds))
        for index, rate in enumerate(extras):
            offset = fields.EXTRAS + index * int(params.size or 0)
            struct.pack_into("<BBH", spec, offset + params.TURN, 1, 0, rate)
        for index, key in enumerate(speeds):
            struct.pack_into("<HH", spec, int(fields.SPEEDS) + 4 * index, *key)
        struct.pack_into("<B", spec, fields.SETTLES, settles)
        for index, slide in enumerate(slides):
            offset = int(fields.SLIDES) + index * int(addresses.STEER_SLIDE.size or 0)
            struct.pack_into("<Hhh", spec, offset, *slide)
        follow = bytes([after, right, *ahead]) + hand
        return int(self.lib.mhfu_em_move(slot, ctypes.byref(move), spec, follow))

    def combo(
        self,
        number: int,
        first: int,
        then: int,
        right: int = NO_VALUE,
        ahead: tuple[int, int] = (NO_VALUE, 0),
    ) -> int:
        return int(self.lib.mhfu_em_combo(number, first, bytes([then, right, *ahead])))

    def slot(self, slot: int, field: str, fmt: str = "B") -> int:
        """A field of the registry's own move `slot`."""
        base = (
            int(self.lib.mhfu_em_moves())
            + addresses.EM_MOVES.MOVES
            + slot * int(addresses.EM_OWN.size or 0)
        )
        size = struct.calcsize("<" + fmt)
        return int(
            struct.unpack_from(
                "<" + fmt, ctypes.string_at(base + getattr(addresses.EM_OWN, field), size)
            )[0]
        )

    def flinch(self, parts: int, sub: int = 1) -> None:
        """A host step whose REACTION_CHECK flinched `parts` and entered (4, sub); the next AI
        frame, after which the mask is cleared again."""
        self.poke(addresses.ENTITY.FLINCH_MASK, "B", parts)
        self.lib.mhfu_em_host_reaction(ENT, 4, sub)
        self.frame()
        self.poke(addresses.ENTITY.FLINCH_MASK, "B", 0)

    def rule(
        self,
        slot: int,
        conds: list[Operation] | None = None,
        effects: list[Operation] | None = None,
        signal: int | None = None,
        no_play: bool = False,
        **kwargs: float,
    ) -> None:
        """Rule `slot`; `signal` is the board index (the C field holds it plus one)."""
        rule = Rule(from_sub=0xFE, dist_hi=1.0e9, count=UNLIMITED, part=ANY)
        for field, value in kwargs.items():
            setattr(rule, field, value)
        for index, operation in enumerate(conds or []):
            rule.conds[index] = operation
        for index, operation in enumerate(effects or []):
            rule.effects[index] = operation
        rule.signal = 0 if signal is None else signal + 1
        rule.flags |= NO_PLAY if no_play else 0
        self.lib.mhfu_em_rule(slot, ctypes.byref(rule))

    def var(self, index: int, value: int | None = None) -> int:
        if value is not None:
            self.lib.mhfu_em_set_var(index, value)
        return int(self.lib.mhfu_em_var(index))

    def board(self, field: str, fmt: str = "B", offset: int = 0) -> int:
        """A field of the board; `offset` the byte offset into it, for an array."""
        base = int(self.lib.mhfu_em_board()) + getattr(addresses.EM_BOARD, field) + offset
        return int(struct.unpack_from("<" + fmt, ctypes.string_at(base, 4))[0])

    def run_frame(self, pair: tuple[int, int] = (1, 3)) -> list[tuple[int, int]]:
        """One AI frame from `pair`: the pairs it entered."""
        self.pair = pair
        self.calls()
        self.frame()
        return self.entered()

    def status(self) -> "Status":
        status = Status()
        self.lib.mhfu_em_status(ctypes.byref(status))
        return status

    def fatigue(
        self,
        *,
        max: int = 1000,
        starts: tuple[int, int] = (400, 600),
        tired: int = 5,
        refill: int = 500,
        low_hp: int = 0,
        calm: int = 0,
        pairs: tuple[tuple[int, int, int], ...] = (),
        own: dict[int, int] | None = None,
    ) -> int:
        """mhfu_em_fatigue with these settings; what it returned."""
        struct_layout = addresses.FATIGUE_CFG
        buffer = ctypes.create_string_buffer(int(struct_layout.size or 0))
        struct.pack_into(
            "<i2iiIBBH",
            buffer,
            struct_layout.MAX,
            max,
            *starts,
            refill,
            tired,
            low_hp,
            calm,
            len(pairs),
        )
        for index, row in enumerate(pairs):
            struct.pack_into("<BBh", buffer, int(struct_layout.PAIRS) + 4 * index, *row)
        for slot, cost in (own or {}).items():
            struct.pack_into("<h", buffer, int(struct_layout.OWN) + 2 * slot, cost)
        return int(self.lib.mhfu_em_fatigue(buffer))

    def fat(self) -> FatStatus:
        status = FatStatus()
        self.lib.mhfu_em_fatigue_status(ctypes.byref(status))
        return status

    def gauge(self, value: int | None = None) -> int:
        """ENTITY.GAUGE_A, set first when given."""
        if value is not None:
            self.poke(addresses.ENTITY.GAUGE_A, "i", value)
        return int(self.peek(addresses.ENTITY.GAUGE_A, "i")[0])

    def charge(
        self,
        *,
        transform: int = 2,
        ups: dict[int, tuple[int, int, int, int]] | None = None,
        pairs: tuple[tuple[int, int], ...] = (),
        chip_gauge: int = 0,
        chip_durability: int = 0,
        up: int = 420,
        out: int = 900,
        grid: int = 0,
    ) -> int:
        """mhfu_em_charge with these settings (an up gains 100 at any HP unless told); what it
        returned."""
        ups = {0: (100, 100, 100, 100)} if ups is None else ups
        struct_layout = addresses.CHARGE_CFG
        buffer = ctypes.create_string_buffer(int(struct_layout.size or 0))
        counts = (transform, len(ups), len(pairs), grid)
        struct.pack_into("<4B", buffer, struct_layout.TRANSFORM, *counts)
        struct.pack_into(
            "<hhHH", buffer, struct_layout.CHIP_GAUGE, chip_gauge, chip_durability, up, out
        )
        for index, (slot, gain) in enumerate(ups.items()):
            struct.pack_into("<Bxhhhh", buffer, int(struct_layout.UPS) + 10 * index, slot, *gain)
        for index, (main, sub) in enumerate(pairs):
            struct.pack_into("<BB", buffer, int(struct_layout.PAIRS) + 2 * index, main, sub)
        return int(self.lib.mhfu_em_charge(buffer))

    def chg(self) -> ChgStatus:
        status = ChgStatus()
        self.lib.mhfu_em_charge_status(ctypes.byref(status))
        return status

    def ask(self, arg: int, ent: int = ENT) -> int:
        """The species' query as the stub answers it."""
        return int(self.lib.mhfu_em_host_query(ent, arg))

    def set_health(self, health: int) -> None:
        self.poke(addresses.ENTITY.HP, "H", health)

    def until(self, done: Callable[[], bool], limit: int = 60) -> int:
        """AI frames until done(); asserts it comes."""
        for frame_count in range(limit + 1):
            if done():
                return frame_count
            self.frame()
        raise AssertionError(f"not in {limit} frames")


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib(
        "modules/monster-ai/src/em_vhook.cpp",
        "modules/monster-ai/src/move.cpp",
        "src/core/steer.cpp",
        "modules/monster-ai/src/monster_events.cpp",
        "modules/monster-ai/tests/em_host.cpp",
    )
    bind_host(lib)
    for name in ("mhfu_move_state", "mhfu_em_moves"):
        getattr(lib, name).restype = ctypes.c_void_p
    lib.host_reset.argtypes = [ctypes.c_float]
    lib.mhfu_em_host_frame.argtypes = [ctypes.c_uint32]
    lib.mhfu_em_play.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_int]
    lib.mhfu_em_combo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p]
    lib.mhfu_em_move.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
    lib.mhfu_em_rule.argtypes = [ctypes.c_int, ctypes.c_void_p]
    lib.mhfu_steer_init_spec.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_host_reaction.argtypes = [ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint8]
    lib.mhfu_em_host_brain.argtypes = [ctypes.c_uint32]
    lib.mhfu_em_host_latch.argtypes = [ctypes.c_uint32]
    lib.mhfu_em_host_latches.argtypes = [ctypes.c_uint32]
    lib.host_target.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_int]
    lib.host_big.argtypes = [ctypes.c_uint32]
    lib.host_own.argtypes = [ctypes.c_int, ctypes.c_uint32]
    lib.mhfu_em_host_spawn.argtypes = [ctypes.c_uint32]
    lib.mhfu_em_var.argtypes = [ctypes.c_int]
    lib.mhfu_em_set_var.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.mhfu_em_signal.argtypes = [ctypes.c_int]
    lib.mhfu_em_board.restype = ctypes.c_void_p
    lib.mhfu_em_status.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_rage.argtypes = [ctypes.c_int]
    lib.mhfu_em_natural_rage.argtypes = [ctypes.c_int]
    lib.mhfu_em_sever_gate.argtypes = [ctypes.c_int]
    lib.mhfu_em_host_gate.argtypes = [ctypes.c_uint32]
    lib.host_gate.argtypes = [ctypes.c_uint32]
    lib.mhfu_em_tip.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.mhfu_em_look.argtypes = [ctypes.c_void_p]
    lib.mhfu_host_enter.argtypes = [ctypes.c_uint32] * 4
    lib.mhfu_em_fatigue.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_fatigue_status.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_charge.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_charge_status.argtypes = [ctypes.c_void_p]
    lib.mhfu_em_host_query.restype = ctypes.c_uint32
    lib.mhfu_em_host_query.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    return lib


@pytest.fixture
def game(lib: ctypes.CDLL) -> Game:
    lib.host_reset(ctypes.c_float(CLIP_END))
    lib.mhfu_em_init()
    lib.mhfu_em_host_spawn(ENT)
    game = Game(lib)
    game.pair = (1, 3)
    game.hunter_at(500.0, 0.0)
    return game


def test_play_asked_starts_that_frame(game: Game) -> None:
    assert game.own(0, 46) and game.lib.mhfu_em_play(ENT, 0, 0)
    game.frame()
    assert game.entered() == [(0, 2)] and game.lib.mhfu_em_playing() == 0
    game.frame()
    assert ("X", ENT, 46, 0, 0) in game.calls() and game.moves("PLAYS") == 1
    assert game.lib.mhfu_em_play(ENT, 1, 0) == 0  # an empty slot


def test_a_slots_start_and_stop_reach_the_move(game: Game) -> None:
    assert game.own(0, 46, start=6, stop=14) and game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2)
    assert ("X", ENT, 46, 0, 6) in game.calls()
    game.until(lambda: game.move("STATE", "B") == DONE)
    assert game.move("END", "B") == BACK and game.move("END_FRAME") == 4  # (14 - 6) / SPEED


def test_after_on_the_same_carrier_plays_in_the_frame_the_move_ends(game: Game) -> None:
    """The carrier is not entered again: the next entry goes to the executor in the AI frame the
    clip ends, before the host step."""
    game.own(0, 46, after=1)
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 0, 0)
    frames = game.frames_calls(2 + clip_steps(CLIP_END, SPEED))
    flat = [call for frame in frames for call in frame]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 2)]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 53] and (
        "X",
        ENT,
        53,
        0,
        0,
    ) in frames[-1]
    assert (game.moves("CHAINED"), game.moves("PLAYS"), game.lib.mhfu_em_playing()) == (1, 2, 1)
    assert game.move("STATE", "B") == PLAYING and game.move("FRAMES") == 0


def test_after_on_another_carrier_goes_through_the_carrier(game: Game) -> None:
    """A successor on another carrier takes the old way: the first ends into its carrier, and the
    next is entered on its own, a frame on."""
    game.own(0, 46, after=1)
    game.own(1, 53, carrier_sub=3)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2 + clip_steps(CLIP_END, SPEED))
    assert game.move("END", "B") == BACK and game.entered() == [(0, 2), (0, 2)]
    flat = [call for frame in game.frames_calls(2) for call in frame]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 3)] and (
        "X",
        ENT,
        53,
        0,
        0,
    ) in flat
    assert (game.moves("CHAINED"), game.lib.mhfu_em_playing()) == (1, 1)


def test_after_does_not_follow_a_reaction(game: Game) -> None:
    game.own(0, 46, after=1)
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(4)
    game.pair = (4, 1)
    game.frames(3)
    assert game.move("END", "B") == PAIR and game.moves("CHAINED") == 0


def test_a_back_pair_given_is_kept(game: Game) -> None:
    game.own(0, 46, after=1, back_main=0, back_sub=3)
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2 + clip_steps(CLIP_END, SPEED))
    assert game.entered()[-1] == (0, 3)


def test_an_after_chain_runs_through_in_place(game: Game) -> None:
    """Three moves, each handing over in place: the entries in order, the carrier entered once."""
    game.own(0, 46, after=1)
    game.own(1, 53, after=2)
    game.own(2, 59)
    game.lib.mhfu_em_play(ENT, 0, 0)
    flat = [
        call
        for frame in game.frames_calls(3 * (clip_steps(CLIP_END, SPEED) + 1) + 2)
        for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 53, 59]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 2)]
    assert game.moves("CHAINED") == 2


PAIRING = 5  # a combo's number
COMBO = int(addresses.EM_COMBO_ID) + PAIRING  # and what a play names it by


def clips_of(game: Game) -> list[tuple[int, int]]:
    """The executor's (entry, blend) from a play to the frame after the first move's end."""
    flat = [call for frame in game.frames_calls(2 + clip_steps(CLIP_END, SPEED)) for call in frame]
    return [(call[2], call[3]) for call in flat if call[0] == "X"]


def settled(game: Game) -> tuple[int, int, int]:
    """What the running move turns and slides by, x and z, in an AI frame it stands."""
    base = int(game.lib.mhfu_move_state()) + int(addresses.MOVE_STATE.STEER)
    at_settle = base + int(addresses.STEER_STATE.SETTLE)
    turn, slide_x, slide_z = struct.unpack("<hhh", ctypes.string_at(at_settle, 6))
    return turn, slide_x, slide_z


def settle_of(game: Game) -> int:
    return settled(game)[0]


def test_a_combo_plays_first_then_then_in_place(game: Game) -> None:
    """The enter of a combo's id files its play: the first move, and in the AI frame it ends the
    second, the carrier not entered between them."""
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    frames = game.frames_calls(2 + clip_steps(CLIP_END, SPEED) + 2)
    flat = [call for frame in frames for call in frame]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 2)]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 53]
    assert ("X", ENT, 53, 0, 0) in frames[
        2 + clip_steps(CLIP_END, SPEED) - 1
    ]  # the frame the first ends
    assert (game.moves("PLAYS"), game.moves("CHAINED"), game.lib.mhfu_em_playing()) == (2, 1, 1)
    assert game.moves("TAG_THEN") & 0xFF == NO_VALUE  # nothing follows the second's play
    game.frames(clip_steps(CLIP_END, SPEED))
    assert game.move("END", "B") == CLIP and game.moves("PLAYS") == 2


def test_only_the_play_of_a_combo_is_followed(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING, 0, 1)
    assert game.lib.mhfu_em_play(ENT, 0, 1)  # the slot itself, no combo
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46] and game.moves("CHAINED") == 0


@pytest.mark.parametrize("side", [-300.0, 300.0])
def test_a_near_end_of_the_pair_is_followed_by_none(game: Game, side: float) -> None:
    """Wherever the target is, and after a combo that picked by its side."""
    near = dict(near_frames=(10, 0, 0), near=2000, near_how=1)
    game.own(0, 46)
    game.own(1, 53, after=2, **near)  # type: ignore[arg-type]
    game.own(2, 59)
    aim_at(game, side, 0.0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    frames = 2 + 3 * clip_steps(CLIP_END, SPEED)
    assert game.combo(PAIRING, 1, 2, right=0)
    for asked, plays in ((1, [53]), (COMBO, [53, 46 if side < 0 else 59]), (1, [53])):
        assert game.lib.mhfu_em_play(ENT, asked, 1)
        flat = [call for frame in game.frames_calls(frames) for call in frame]
        assert [call[2] for call in flat if call[0] == "X"] == plays


def test_a_combos_then_follows_the_firsts_after_chain(game: Game) -> None:
    game.own(0, 46, after=2)
    game.own(1, 53)
    game.own(2, 59)
    assert game.combo(PAIRING, 0, 1)
    assert game.lib.mhfu_em_play(ENT, COMBO, 1)
    flat = [
        call
        for frame in game.frames_calls(2 + 3 * (clip_steps(CLIP_END, SPEED) + 1))
        for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 59, 53]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 2)] and game.moves(
        "CHAINED"
    ) == 2
    assert game.lib.mhfu_em_play(ENT, 0, 1)  # played alone: its own after only
    flat = [
        call for frame in game.frames_calls(2 + 3 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 59]


@pytest.mark.parametrize(("over", "plays"), [(0, [46, 59, 53]), (1, [46, 53])])
def test_a_near_end_of_the_pair_skips_the_moves_after(
    game: Game, over: int, plays: list[int]
) -> None:
    """The combo's then still plays; an end of the move alone keeps its after."""
    near = dict(near_frames=(10, 0, 0), near=2000, near_how=over)
    game.own(0, 46, after=2, **near)  # type: ignore[arg-type]
    game.own(1, 53)
    game.own(2, 59)
    aim_at(game, 0.0, 300.0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    frames = game.frames_calls(2 + 3 * (clip_steps(CLIP_END, SPEED) + 1))
    clips = [
        (call[2], index) for index, calls in enumerate(frames) for call in calls if call[0] == "X"
    ]
    assert [entry for entry, _ in clips] == plays
    assert clips[1][1] - clips[0][1] == 10 / SPEED


@pytest.mark.parametrize(("ends", "plays"), [(0, [46, 53]), (1, [46])])
def test_a_walk_that_is_over_skips_what_goes_on_with_it(
    game: Game, ends: int, plays: list[int]
) -> None:
    covers, keeps = 8, 16
    game.own(0, 46, after=2, near_how=covers)
    game.own(2, 59, after=1, near_how=covers | keeps | ends)
    game.own(1, 53)
    aim_at(game, 0.0, 0.0)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    flat = [call for frame in game.frames_calls(20) for call in frame]
    assert [call[2] for call in flat if call[0] == "X"] == plays


@pytest.mark.parametrize(("further", "frames"), [(-300, 1), (0, clip_steps(CLIP_END, SPEED))])
def test_a_walk_goes_on_from_a_move_that_covers_none(game: Game, further: int, frames: int) -> None:
    """`near` counts from where the target was as that move started."""
    covers, keeps = 8, 16
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.own(0, 46, after=2)
    game.own(2, 59, after=1, near_how=covers | keeps, near=further & 0xFFFF)
    game.own(1, 53)
    aim_at(game, 0.0, 300.0)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    calls = game.frames_calls(2 + 3 * (clip_steps(CLIP_END, SPEED) + 1))
    began = {call[2]: at for at, frame in enumerate(calls) for call in frame if call[0] == "X"}
    assert began[53] - began[59] == frames


@pytest.mark.parametrize(("pace", "rounds"), [(20.0, 4), (1.0, 1), (-5.0, 1)])
def test_a_walk_that_goes_round_ends_where_it_gets_nowhere(
    game: Game, pace: float, rounds: int
) -> None:
    """A wall that holds the monster off, or pushes it back, leaves the way left as long."""
    covers, keeps, ends = 8, 16, 1
    frames = clip_steps(CLIP_END, SPEED)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    game.own(0, 46, after=2, near_how=covers)
    game.own(2, 59, after=2, near_how=covers | keeps | ends)
    way_left = 4.5 * 20.0 * frames
    aim_at(game, 0.0, way_left)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    clips = []
    for frame in range(8 * frames):
        game.poke(addresses.ENTITY.POSITION, "fff", 0.0, 0.0, pace * frame)
        clips += [call[2] for call in game.frames_calls(1)[0] if call[0] == "X"]
    assert clips == [46, *[59] * rounds]


def test_a_combos_then_has_its_own_after_chain(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53, after=2)
    game.own(2, 59)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    flat = [
        call
        for frame in game.frames_calls(2 + 3 * (clip_steps(CLIP_END, SPEED) + 1))
        for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46, 53, 59]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 2)] and game.moves(
        "CHAINED"
    ) == 2


def test_a_combos_then_on_another_carrier_goes_through_it(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53, carrier_sub=3)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    game.frames(2 + clip_steps(CLIP_END, SPEED))
    assert game.move("END", "B") == BACK and game.entered() == [(0, 2), (0, 2)]
    flat = [call for frame in game.frames_calls(2) for call in frame]
    assert [(call[2], call[3]) for call in flat if call[0] == "E"] == [(0, 3)] and (
        "X",
        ENT,
        53,
        0,
        0,
    ) in flat
    assert (game.moves("CHAINED"), game.lib.mhfu_em_playing()) == (1, 1)


def test_a_reaction_drops_the_combos_then(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    game.frames(4)
    game.pair = (4, 1)
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert game.move("END", "B") == PAIR and ("X", ENT, 53, 0, 0) not in flat
    assert game.moves("CHAINED") == 0
    assert game.lib.mhfu_em_play(ENT, 0, 1)  # the first alone again: the dropped then does not come
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [46] and game.moves("CHAINED") == 0


def test_a_stop_or_a_replacement_drops_the_combos_then(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53)
    game.own(2, 59)
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    game.frames(5)
    game.lib.mhfu_move_stop()
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert ("X", ENT, 53, 0, 0) not in flat and game.move("END", "B") == STOPPED
    assert game.combo(PAIRING, 0, 1) and game.lib.mhfu_em_play(ENT, COMBO, 1)
    game.frames(5)
    game.calls()
    assert game.lib.mhfu_em_play(ENT, 2, 1)  # replaced by another slot's play
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [59] and game.moves("CHAINED") == 0


def test_a_script_enter_of_a_combo_plays_both(game: Game) -> None:
    """`enter 17 5 0` as the slot-32 stub turns it: the hub entered, the id filed; the script's
    next pair waits until the second move ends."""
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING, 0, 1)
    game.lib.mhfu_host_enter(ENT, *HUB, 1)
    assert game.lib.mhfu_em_play(ENT, COMBO, 1)
    game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 0)
    game.calls()
    seen = []
    for _ in range(4 + 2 * clip_steps(CLIP_END, SPEED)):
        seen += script_frame(game)
    assert [x[2] for x in seen if x[0] == "X"] == [46, 53]
    assert ("E", ENT, *SCRIPT_PAIR, 1) not in seen and game.moves("CHAINED") == 1


def file_play(game: Game, ident: int) -> None:
    """What the slot-32 stub stores for an enter of `ident`, whether anything is there or not."""
    base = int(game.lib.mhfu_em_moves())
    for off, value in (
        (addresses.EM_MOVES.REQ_SLOT, ident),
        (addresses.EM_MOVES.REQ_FORCE, 1),
        (addresses.EM_MOVES.REQ_ENT, ENT),
    ):
        ctypes.memmove(base + int(off), struct.pack("<I", value), 4)


@pytest.mark.parametrize("ident", [COMBO, MOVES, COMBO + COMBOS, 3, NO_VALUE])
def test_a_filed_id_with_no_combo_or_move_plays_nothing(game: Game, ident: int) -> None:
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING + 1, 0, 1)
    file_play(game, ident)
    game.frames(6)
    assert game.moves("PLAYS") == 0 and game.lib.mhfu_em_playing() == -1


def test_a_combo_that_is_not_there_is_refused(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53)
    game.own(2, 59, carrier_sub=3)
    assert game.combo(PAIRING, 0, 1) == 1
    assert [game.combo(number, 0, 1) for number in (COMBOS, COMBO, -1)] == [0] * 3
    assert game.combo(PAIRING, 5, 1) == 0 and game.combo(PAIRING, 0, 5) == 0  # empty
    assert game.combo(PAIRING, 2, 1) == 0  # its first rides another carrier
    assert game.combo(PAIRING, 0, MOVES) == 0 and game.combo(PAIRING, -1, 1) == 0
    assert game.lib.mhfu_em_play(ENT, COMBO + 1, 1) == 0  # no combo there
    assert game.lib.mhfu_em_play(ENT, MOVES, 1) == 0 and game.lib.mhfu_em_play(ENT, -1, 1) == 0
    assert game.combo(PAIRING, 0, 2) == 1  # its second may ride another


@pytest.mark.parametrize("side", [600.0, -600.0])
@pytest.mark.parametrize("paired", [False, True])
def test_the_targets_side_picks_what_follows(game: Game, side: float, paired: bool) -> None:
    """SLOT with the target to the left (+x at yaw 0) as the move ends, RIGHT to its right; so does
    a combo's then."""
    game.own(1, 53)
    game.own(2, 59)
    if paired:
        assert game.own(0, 46) and game.combo(PAIRING, 0, 1, 2)
    else:
        assert game.own(0, 46, after=1, right=2)
    aim_at(game, side, 1.0)
    assert game.lib.mhfu_em_play(ENT, COMBO if paired else 0, 1)
    assert clips_of(game) == [(46, 0), (53 if side > 0 else 59, 0)]


@pytest.mark.parametrize(("degrees", "clip"), [(66, 61), (-66, 61), (69, 53), (-69, 59), (180, 59)])
@pytest.mark.parametrize("paired", [False, True])
def test_a_target_ahead_picks_its_own(game: Game, degrees: int, clip: int, paired: bool) -> None:
    """AHEAD within 48/256 of a turn (67.5 degrees) on either side, else by the side."""
    for slot, entry in ((1, 53), (2, 59), (3, 61)):
        game.own(slot, entry)
    if paired:
        assert game.own(0, 46) and game.combo(PAIRING, 0, 1, 2, (3, 48))
        assert not game.combo(PAIRING + 1, 0, 1, 2, (4, 48))  # an empty slot
    else:
        assert game.own(0, 46, after=1, right=2, ahead=(3, 48))
    aim_at(game, 600 * math.sin(math.radians(degrees)), 600 * math.cos(math.radians(degrees)))
    assert game.lib.mhfu_em_play(ENT, COMBO if paired else 0, 1)
    assert clips_of(game) == [(46, 0), (clip, 0)]


@pytest.mark.parametrize(("degrees", "clip"), [(66, 61), (69, 53), (-69, 59)])
def test_a_combo_with_no_first_picks_at_once(game: Game, degrees: int, clip: int) -> None:
    for slot, entry in ((1, 53), (2, 59), (3, 61)):
        game.own(slot, entry)
    assert game.combo(PAIRING, NO_VALUE, 1, 2, (3, 48))
    aim_at(game, 600 * math.sin(math.radians(degrees)), 600 * math.cos(math.radians(degrees)))
    assert game.lib.mhfu_em_play(ENT, COMBO, 1)
    assert clips_of(game) == [(clip, 0)]


@pytest.mark.parametrize(
    ("angle", "share", "percent", "blend"),
    [(80, 3, 100, 3), (-80, 3, 100, 3), (150, 9, 100, 9), (5, 1, 100, 1), (80, 3, 75, 4)],
)
def test_the_angle_left_sets_the_next_moves_blend_and_what_it_turns(
    game: Game, angle: int, share: int, percent: int, blend: int
) -> None:
    """The move before hands over a share by the angle to the target: the next stands (n + 1) /
    clip speed - 1/2 AI frames and turns 1/n of the angle in each."""
    hand = bytearray(b"\xff" * 8)
    index = int(abs(angle) / 11.25)
    hand[index // 2] = share << 4 | 0xF if index % 2 else 0xF0 | share
    game.own(0, 46, after=1, hand=bytes(hand))
    game.own(1, 53, settles=1, speeds=((0, percent),) if percent != 100 else ())
    aim_at(game, 600 * math.sin(math.radians(angle)), 600 * math.cos(math.radians(angle)))
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    assert clips_of(game) == [(46, 0), (53, 2 * blend)]
    assert settle_of(game) == pytest.approx(angle * 0x10000 / 360 / share, abs=2)


@pytest.mark.parametrize(("share", "turned"), [(3, 0), (4, 90 * 0x10000 // 360 // 4)])
def test_a_short_blend_leaves_the_angle(game: Game, share: int, turned: int) -> None:
    """A move that settles from n = 4 on only blends in below it."""
    game.own(0, 46, after=1, hand=bytes([share * 0x11] * 8))
    game.own(1, 53, settles=4)
    aim_at(game, 600.0, 0.0)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    assert clips_of(game) == [(46, 0), (53, 2 * share)]
    assert settle_of(game) == pytest.approx(turned, abs=2)


SLIDES = ((0x4001, 20, -30), (0x5556, 90, 10))


def test_the_step_after_one_that_settles_goes_on_turning_as_it_blends(game: Game) -> None:
    """Without a table of its own the step before hands on what it was handed, slide and all."""
    game.own(0, 46, after=1, hand=bytes([0x55] * 8))
    game.own(1, 53, after=2, settles=4, slides=SLIDES)
    game.own(2, 59, settles=4, blend=2)
    aim_at(game, 600.0, -100.0)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    assert clips_of(game) == [(46, 0), (53, 10)]
    left = settled(game)
    assert left[0] > 0x4000 // 5 and left[1:] == SLIDES[0][1:]
    assert (59, 2) in clips_of(game) and settled(game) == left


@pytest.mark.parametrize("share", [3, 5])
@pytest.mark.parametrize(
    ("angle", "slide"),
    [(80, (0, 0)), (100, (20, -30)), (-100, (20, -30)), (130, (90, 10)), (-130, (90, 10))],
)
def test_the_angle_left_sets_the_slide(
    game: Game, share: int, angle: int, slide: tuple[int, int]
) -> None:
    """By its size, whichever side, and in a blend too short to turn."""
    game.own(0, 46, after=1, hand=bytes([share * 0x11] * 8))
    game.own(1, 53, settles=4, slides=SLIDES)
    aim_at(game, 600 * math.sin(math.radians(angle)), 600 * math.cos(math.radians(angle)))
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    assert clips_of(game) == [(46, 0), (53, 2 * share)]
    turn, *slid = settled(game)
    assert tuple(slid) == slide and bool(turn) == (share >= 4)


@pytest.mark.parametrize(("own", "blend"), [(2, 10), (-2, -10)])
def test_a_move_that_does_not_settle_only_blends_by_the_angle(
    game: Game, own: int, blend: int
) -> None:
    """In its own way: one that stands still while it blends in does so for as long."""
    game.own(0, 46, after=1, hand=bytes([0x55] * 8))
    game.own(1, 53, blend=own)
    aim_at(game, 600.0, 0.0)
    assert game.lib.mhfu_em_play(ENT, 0, 1)
    assert clips_of(game) == [(46, 0), (53, blend & 0xFFFFFFFF)] and settle_of(game) == 0


def test_clearing_the_moves_clears_the_combos(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 53)
    assert game.combo(PAIRING, 0, 1)
    game.lib.mhfu_em_moves_clear()
    assert game.lib.mhfu_em_play(ENT, COMBO, 1) == 0
    game.own(0, 46)
    game.own(1, 53)
    assert game.lib.mhfu_em_play(ENT, COMBO, 1) == 0  # the combo went with the moves


def test_rule_from_a_pair_plays_an_own_move(game: Game) -> None:
    game.own(2, 46)
    game.rule(0, from_mask=1 << 1, min_frames=3, dist_hi=600.0, play_move=3)
    game.frames(3)
    assert game.entered() == []
    game.frame()  # the pair has stood 3 frames: the move starts in that AI frame
    assert game.entered() == [(0, 2)] and game.lib.mhfu_em_playing() == 2


def test_rule_out_of_its_distance_waits(game: Game) -> None:
    game.own(2, 46)
    game.rule(0, from_mask=1 << 1, dist_hi=400.0, play_move=3)
    game.frames(5)
    assert game.entered() == []
    game.hunter_at(300.0, 0.0)
    game.frame()
    assert game.entered() == [(0, 2)]


def test_rule_from_an_own_move(game: Game) -> None:
    """While own move 0 has played 5 frames, rule 1 plays own move 1 over it."""
    game.own(0, 46)
    game.own(1, 53)
    game.rule(1, from_move=1, min_frames=5, play_move=2)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2 + 5)
    assert game.lib.mhfu_em_playing() == 0
    game.frame()
    assert game.move("STARTED") == 2 and game.lib.mhfu_em_playing() == 1


def test_pair_rules_wait_while_a_move_plays(game: Game) -> None:
    game.own(0, 46)
    game.rule(0, from_mask=1, to_main=3, to_sub=6)  # main 0: the carrier's
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2 + clip_steps(CLIP_END, SPEED) - 1)
    assert (3, 6) not in game.entered()
    game.frames(3)
    assert (3, 6) in game.entered()


def test_rule_enters_a_pair(game: Game) -> None:
    game.rule(0, from_mask=1 << 1, from_sub=3, min_frames=2, to_main=3, to_sub=6, mode=1, count=1)
    game.frames(4)
    assert [call for call in game.calls() if call[0] == "E"] == [("E", ENT, 3, 6, 1)]
    game.pair = (1, 3)
    game.frames(5)
    assert game.entered() == []  # its one fire is spent


def test_a_pair_a_rule_entered_has_stood_a_frame_at_the_next(game: Game) -> None:
    """The dwell counts from the pair the AI frame ended in, rules done, as the stub keeps it."""
    game.rule(0, from_mask=1 << 1, from_sub=3, to_main=3, to_sub=6, count=1)
    game.rule(1, from_mask=1 << 3, from_sub=6, min_frames=1, to_main=2, to_sub=9, count=1)
    game.frames(2)
    assert game.entered() == [(3, 6), (2, 9)]


def test_one_fire_a_frame(game: Game) -> None:
    game.rule(0, from_mask=1 << 1, to_main=3, to_sub=6)
    game.rule(1, from_mask=1 << 1, to_main=2, to_sub=9)
    game.frame()
    assert game.entered() == [(3, 6)]


def test_receding_and_cooldown(game: Game) -> None:
    game.rule(0, from_mask=0xFF, flags=1, cooldown=10, to_main=1, to_sub=3)
    game.frames(12)
    assert game.entered() == []  # cooling down from the start, then the hunter stands
    game.hunter_at(600.0, 0.0)
    game.frame()
    assert game.entered() == [(1, 3)]
    for x in (700.0, 800.0, 900.0):
        game.hunter_at(x, 0.0)
        game.frame()
    assert game.entered() == []  # cooling down


def yaws(game: Game, frames: int) -> list[tuple[float, int]]:
    """(the move player's clip cursor, YAW change) of each of `frames` AI frames."""
    base = int(game.lib.mhfu_move_state()) + addresses.MOVE_STATE.STEER
    out = []
    for _ in range(frames):
        before = int(game.peek(addresses.ENTITY.YAW, "H")[0])
        game.frame()
        (cursor,) = struct.unpack_from(
            "<f", ctypes.string_at(base + addresses.STEER_STATE.CURSOR, 4)
        )
        out.append((cursor, int(game.peek(addresses.ENTITY.YAW, "H")[0]) - before))
    return out


@pytest.mark.parametrize(("window", "turning"), [((6, 12), range(6, 12)), ((0, 0), range(0, 99))])
def test_an_own_moves_hunter_turn_keeps_to_its_steer_window(
    game: Game, window: tuple[int, int], turning: range
) -> None:
    """The registry carries the window to the move player: it turns toward the hunter, 64 a frame,
    only on the frames that leave a clip cursor in [from, to); no window turns on all of them."""
    struct.pack_into(
        "<fff", game.hunter, addresses.ENTITY.POSITION, 500.0, 0.0, 0.0
    )  # the steer reads this
    assert game.own(0, 46, turn=1, window=window) and game.lib.mhfu_em_play(ENT, 0, 1)
    seen = [
        (cursor, delta)
        for cursor, delta in yaws(game, 2 + clip_steps(CLIP_END, SPEED))
        if cursor > 0
    ]
    assert len(seen) >= 8
    assert [delta for _, delta in seen] == [
        64 if cursor - SPEED in turning else 0 for cursor, _ in seen
    ]
    assert any(delta for _, delta in seen)


TARGET = BASE + 0x2000  # a second entity in em_host.cpp's memory: what the monster aims at


def aim_at(game: Game, x: float, z: float) -> None:
    """ENTITY.TARGET points at an entity standing at (x, z)."""
    struct.pack_into("<fff", game.mem, TARGET - BASE + addresses.ENTITY.POSITION, x, 0.0, z)
    game.poke(addresses.ENTITY.TARGET, "I", TARGET)


def test_the_distance_is_measured_to_the_target(game: Game) -> None:
    """The hunter is 500 away; the target, a comrade, 300: the rules' window reads the target's."""
    aim_at(game, 0.0, 300.0)
    game.frame()
    assert game.status().dist == pytest.approx(300.0)
    game.rule(0, from_mask=1 << 1, dist_lo=250.0, dist_hi=350.0, to_main=3, to_sub=6)
    assert game.run_frame() == [(3, 6)]
    game.poke(addresses.ENTITY.TARGET, "I", 0)  # without one it is the hunter's
    game.frame()
    assert game.status().dist == pytest.approx(500.0)
    game.rule(0, from_mask=1 << 1, dist_lo=250.0, dist_hi=350.0, to_main=3, to_sub=6)
    assert game.run_frame() == []


def test_the_side_is_the_targets(game: Game) -> None:
    """The hunter stands to the monster's left, the target ahead."""
    face(game, 0)
    game.hunter_at(500.0, 0.0)
    aim_at(game, 0.0, 500.0)
    game.rule(0, from_mask=1 << 1, to_main=3, to_sub=6, conds=[cond("side", 1)])
    assert game.run_frame() == [(3, 6)]
    game.poke(addresses.ENTITY.TARGET, "I", 0)
    game.rule(0, from_mask=1 << 1, to_main=3, to_sub=6, conds=[cond("side", 1)])
    assert game.run_frame() == []


def test_keys_have_room(game: Game) -> None:
    cap = addresses.EM_MOVES.KEYS.count
    for slot, start in enumerate(range(0, cap, 256)):
        assert game.own(slot, 46, keys=[slot] * min(256, cap - start))
    full = slot + 1
    assert game.moves("KEY_TOP") == cap and not game.own(full, 46, keys=[full])
    assert game.own(full, 46, keys=[0] * 7)  # held already: no room needed
    game.lib.mhfu_em_moves_clear()
    assert game.own(full, 46, keys=[full] * 256) and game.moves("KEY_TOP") == 256


def test_turns_have_room(game: Game) -> None:
    cap, most = addresses.EM_MOVES.TURNS.count, addresses.STEER_SPEC.TURNS.count
    for slot, start in enumerate(range(0, cap, most)):
        assert game.own(slot, 46, turns=[slot + 1] * min(most, cap - start))
    full = slot + 1
    assert game.moves("TURN_TOP") == cap and not game.own(full, 46, turns=[full + 100])
    assert game.own(full, 46, turns=[1] * 7)  # held already: no room needed
    game.lib.mhfu_em_moves_clear()
    assert game.moves("TURN_TOP") == 0
    assert game.own(full, 46, turns=[full] * most) and game.moves("TURN_TOP") == most


def base_of(game: Game) -> int:
    """The move player's own yaw, the base a code turn moves."""
    address = (
        int(game.lib.mhfu_move_state()) + addresses.MOVE_STATE.STEER + addresses.STEER_STATE.BASE
    )
    return int(struct.unpack("<H", ctypes.string_at(address, 2))[0])


def test_the_registry_hands_a_slots_code_turn_to_the_move_player(game: Game) -> None:
    """Each slot plays its own code turn out of the shared pool (a run held twice once); with
    turn = aim it is scaled to the angle to the target, the hunter 0x4000 to the monster's left."""
    assert game.own(0, 46, turns=(0, 1000, 2000)) and game.own(1, 46, turns=(0, 500, 4000), turn=4)
    assert game.own(2, 46, turns=(0, 1000, 2000)) and game.own(3, 46)
    assert [game.slot(index, "TURN_AT", "H") for index in range(4)] == [0, 3, 0, 0]
    assert [game.slot(index, "TURN_COUNT", "H") for index in range(4)] == [3, 3, 3, 0]
    for slot, want in ((0, 2000), (1, 0x4000), (2, 2000), (3, 0)):
        game.poke(addresses.ENTITY.YAW, "H", 0)
        assert game.lib.mhfu_em_play(ENT, slot, 1)
        game.frames(2 + clip_steps(CLIP_END, SPEED) + 2)
        assert base_of(game) == want


def test_the_registry_hands_a_slots_turns_speeds_and_along_to_the_move_player(game: Game) -> None:
    """Each slot plays its own extra turns out of the shared pool (a run held twice once), at its
    own clip speed and along its own turn; MOVE.BLEND goes with the move."""
    assert game.own(0, 46, extras=(10, 20), speeds=((0, 50),), along=1, blend=6)
    assert game.own(1, 46, extras=(20,)) and game.own(2, 46, extras=(20, 30)) and game.own(3, 46)
    assert [game.slot(index, "EXTRA_AT") for index in range(4)] == [0, 1, 2, 0]
    game.poke(addresses.ENTITY.CLIP_RATE, "f", 1.0)
    for slot, want, rate in ((0, 30, 0.5), (1, 20, 1.0), (2, 50, 1.0), (3, 0, 1.0)):
        game.poke(addresses.ENTITY.YAW, "H", 0)
        assert game.lib.mhfu_em_play(ENT, slot, 1)
        game.calls()
        game.frames(3)  # the hub, the dispatch, the first playing frame
        assert game.peek(addresses.ENTITY.YAW, "H") == (want,)
        assert game.peek(addresses.ENTITY.CLIP_RATE, "f") == (rate,)
        assert ("X", ENT, 46, 6 if slot == 0 else 0, 0) in game.calls()
        status = int(game.lib.mhfu_move_state()) + addresses.MOVE_STATE.STEER
        now = status + addresses.STEER_STATE.NOW + addresses.STEER_SPEC.ALONG
        assert ctypes.string_at(now, 1) == bytes([slot == 0])


def test_extra_turns_have_room(game: Game) -> None:
    most, held = addresses.EM_EXTRAS, addresses.STEER_EXTRAS
    slots = most // held
    for slot in range(slots):
        assert game.own(slot, 46, extras=[100 * slot + index + 1 for index in range(held)])
    assert not game.own(slots, 46, extras=(60000,)) and not game.slot(slots, "VALID")
    assert game.own(slots, 46, extras=(1, 2)) and game.own(slots + 1, 46)


def played_to_the_end(game: Game, slot: int) -> tuple[float, float]:
    """Where the monster stands after own move `slot` ran its clip out, from the origin."""
    game.poke(addresses.ENTITY.POSITION, "fff", 0.0, 0.0, 0.0)
    game.poke(addresses.ENTITY.SIZE_SCALE, "f", 1.0)
    assert game.lib.mhfu_em_play(ENT, slot, 1)
    game.frames(2 + clip_steps(CLIP_END, SPEED) + 2)
    x, _, z = game.peek(addresses.ENTITY.POSITION, "fff")
    return x, z


def test_the_registry_hands_a_slots_travel_and_lunge_to_the_move_player(game: Game) -> None:
    """Each slot plays its own samples out of the shared pool, and the lunge only the slot that
    has one: the sizes and offsets come from the table both sides read."""
    game.hunter_at(0.0, 0.0)
    struct.pack_into("<fff", game.hunter, addresses.ENTITY.POSITION, 0.0, 0.0, 800.0)
    lunge = (0, 10, 400.0, 1000.0, 0.0, 500.0)
    other = (0, 10, 400.0, 1000.0, 0.0, 600.0)
    assert game.own(0, 46, samples=steering.samples([(0, 0), (5, 20)]))
    assert game.own(1, 46, samples=steering.samples([(0, 0), (-7, 3), (-9, 9)]), lunge=lunge)
    assert game.own(2, 46, lunge=other) and game.own(3, 46)
    assert [game.slot(index, "SAMPLE_AT", "H") for index in range(4)] == [0, 2, 0, 0]
    assert [game.slot(index, "LUNGE_AT") for index in range(4)] == [NO_VALUE, 0, 1, NO_VALUE]
    assert played_to_the_end(game, 0) == pytest.approx((5.0, 20.0), abs=0.05)
    assert played_to_the_end(game, 1) == pytest.approx((-9.0, 9.0 + 200.0), abs=0.05)
    assert played_to_the_end(game, 2) == pytest.approx((0.0, 240.0), abs=0.05)
    assert played_to_the_end(game, 3) == pytest.approx((0.0, 0.0), abs=1e-6)


def test_samples_have_room(game: Game) -> None:
    cap, most = addresses.EM_MOVES.SAMPLES.count, addresses.STEER_SPEC.SAMPLES.count
    for slot, start in enumerate(range(0, cap, most)):
        assert game.own(
            slot, 46, samples=[(slot, index) for index in range(min(most, cap - start))]
        )
    full = slot + 1
    assert game.moves("SAMPLE_TOP") == cap and not game.own(full, 46, samples=[(full, 0)])
    assert game.own(full, 46) and game.own(full, 46, samples=[(0, 0), (0, 1)])  # held already
    game.lib.mhfu_em_moves_clear()
    assert game.moves("SAMPLE_TOP") == 0
    assert game.own(full, 46, samples=[(0, 0)] * 3) and game.moves("SAMPLE_TOP") == 3


def test_lunges_have_room_and_a_rewrite_adds_only_what_is_new(game: Game) -> None:
    def lunge(index: int) -> tuple[int, int, float, float, float, float]:
        return 0, 10, 400.0 + index, 1000.0, 0.0, 500.0

    for slot in range(addresses.EM_LUNGES):
        assert game.own(slot, 46, lunge=lunge(slot))
    assert (
        not game.own(addresses.EM_LUNGES, 46, lunge=lunge(99))
        and game.moves("LUNGE_TOP") == addresses.EM_LUNGES
    )
    assert (
        game.own(addresses.EM_LUNGES, 46, lunge=lunge(5))
        and game.slot(addresses.EM_LUNGES, "LUNGE_AT") == 5
    )
    assert game.own(3, 46, lunge=lunge(3)) and game.slot(3, "LUNGE_AT") == 3  # again: nothing new
    assert not game.own(3, 46, lunge=(0, 20, 1.0, 2.0, 3.0, 4.0))  # a changed one is new
    assert game.own(3, 46) and game.slot(3, "LUNGE_AT") == NO_VALUE
    game.lib.mhfu_em_moves_clear()
    assert game.moves("LUNGE_TOP") == 0 and game.own(addresses.EM_LUNGES, 46, lunge=lunge(0))


def test_the_registry_places_runs_where_pools_does(game: Game) -> None:
    """Slots with equal runs, a run inside another and equal lunges: the registry's tops and each
    slot's offsets are `Pools`' for the same moves in the same order."""
    run = [(index, -index) for index in range(1, 9)]
    lunge = (0, 20, 100.0, 400.0, -300.0, 900.0)
    spin = [10, -20, 30, -40, 50]
    spec = [
        ([1, 2, 3, 4, 5, 6], run[:5], None, spin),
        ([1, 2, 3, 4, 5, 6], run[:5], lunge, spin),
        ([3, 4, 5], run[2:5], lunge, spin[1:4]),
        ([7, 7], [], (0, 20, 100.0, 400.0, -300.0, 901.0), []),
        ([6, 7], run, lunge, [-20, 30, 99]),
        ([], [], None, []),
        ([1, 2, 3, 4, 5, 6, 7], run[:5], (0, 20, 100.0, 400.0, -300.0, 901.0), spin + [60]),
    ]
    pools = Pools()
    for slot, (keys, samples, lunge_, turns) in enumerate(spec):
        record = None if lunge_ is None else Lunge((lunge_[0], lunge_[1]), *lunge_[2:]).pack()
        rates = [64, 65, 66][slot % 3 :]
        want = pools.add(keys, samples, record, turns, [Swing("hunter", rate) for rate in rates])
        assert game.own(
            slot, 46, keys=keys, samples=samples, lunge=lunge_, turns=turns, extras=rates
        )
        got = (
            game.slot(slot, "KEY_AT", "H"),
            game.slot(slot, "SAMPLE_AT", "H"),
            game.slot(slot, "LUNGE_AT"),
            game.slot(slot, "TURN_AT", "H"),
            game.slot(slot, "EXTRA_AT"),
        )
        assert got == (*want[:2], NO_VALUE if want[2] is None else want[2], *want[3:])
    tops = (
        game.moves("KEY_TOP"),
        game.moves("SAMPLE_TOP"),
        game.moves("LUNGE_TOP"),
        game.moves("TURN_TOP"),
        game.moves("EXTRA_TOP"),
    )
    held = pools.keys, pools.samples, pools.lunges, pools.turns, pools.extras
    assert tops == tuple(len(pool) for pool in held)
    assert tops == (8, 13, 2, 14, 3)  # a run holds what is in it; a longer one is not extended


PORT = '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'


def test_the_registry_holds_what_a_ports_capacity_check_counts(game: Game) -> None:
    """A port whose own moves repeat turn keys, travel and lunges, registered slot by slot as
    `mhfu_port.lua` does: the registry's tops are those of `moves.pools`, the check's count."""
    keys = (1, 2, 3, 4, 5, 6)
    lay = layout.Layout(
        {},
        turns={
            9: travel.Turn(12, keys, 0, None),
            10: travel.Turn(6, keys[2:5], 0, None),
            11: travel.Turn(12, keys[::-1], 0, None),
        },
    )
    path = [[0, 0], [1, 2], [3, 4]]
    rows = [  # entry, travel, the lunge's range
        (9, path, 900),
        (9, path, 900),
        (10, path[1:], 900),
        (11, path + [[5, 6]], 901),
        (10, [], None),
    ]
    text = PORT
    for index, (entry, route, reach) in enumerate(rows):
        text += f"[moves.m{index}]\nanim = {entry}\ncarrier = [0, 1]\ntravel = {route}\n"
        if reach is not None:
            text += (
                f"[moves.m{index}.lunge]\nwindow = [0, 20]\nnear = 100\nspan = 400\nbase = -300\n"
            )
            text += f"range = {reach}\n"
    port_manifest = manifest.loads(text)
    assert moves.problems(port_manifest, lay) == []
    held = moves.pools(port_manifest, lay)
    for name, slot in moves.slots(port_manifest).items():
        move_def = port_manifest.moves[name]
        lng = move_def.lunge
        assert game.own(
            slot,
            46,
            keys=moves.keys_of(moves.curve(port_manifest, name, lay)),
            samples=steering.samples(move_def.travel or ()),
            lunge=None if lng is None else (*lng.window, lng.near, lng.span, lng.base, lng.range),
        )
    tops = (game.moves("KEY_TOP"), game.moves("SAMPLE_TOP"), game.moves("LUNGE_TOP"))
    assert tops == (len(held.keys), len(held.samples), len(held.lunges))
    assert tops == (12, 7, 2)  # of 24 keys, 12 samples and 4 lunges, each run held once


def test_the_registry_holds_what_the_check_counts_for_shared_turns_and_combos(game: Game) -> None:
    """A port whose own moves share code-turn runs (one inside another) and are paired into
    combos, registered as `mhfu_port.lua` does: the tops are `moves.pools`', every combo is
    accepted at the number `moves.combo_id` gives it, and playing one plays its two moves in
    order."""
    lay = layout.Layout({}, frames={9: 100})
    runs = {"a": [0, 100, 250], "b": [0, 100], "c": [0, 100, 250, 400], "d": [7, 8], "e": []}
    text = PORT
    for name, run in runs.items():
        text += f"[moves.{name}]\nanim = 9\ncarrier = [0, 2]\n"
        text += f"code_turn = {run}\n" if run else ""
    text += "[brain]\ndonor = 23\nsplice = 'x'\nentry = 'y'\n[brain.pairs]\n"
    text += "'7,1' = ['a', 'b']\n'7,2' = ['c', 'a']\n'7,3' = ['a', 'b']\n'7,4' = ['e', 'd']\n"
    text += "'7,5' = [[1, 2], 'a']\n"
    port_manifest = manifest.loads(text)
    assert moves.problems(port_manifest, lay) == []
    held = moves.pools(port_manifest, lay)
    slot_by_name = moves.slots(port_manifest)
    for name, slot in slot_by_name.items():
        assert game.own(slot, 40 + slot, turns=port_manifest.moves[name].code_turn or ())
    assert moves.combos(port_manifest) == [("a", "b"), ("c", "a"), ("e", "d")]
    for number, (first, then) in enumerate(moves.combos(port_manifest)):
        assert moves.combo_id(port_manifest, first, then) == number
        assert game.combo(number, slot_by_name[first], slot_by_name[then]) == 1
    assert game.moves("TURN_TOP") == len(held.turns) == 9  # b inside a; c is not a's run extended
    assert [game.slot(slot_by_name[label], "TURN_AT", "H") for label in "abcde"] == [0, 0, 3, 7, 0]
    number = moves.combo_id(port_manifest, "c", "a")
    assert number is not None
    assert game.lib.mhfu_em_play(ENT, addresses.EM_COMBO_ID + number, 1)
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert [call[2] for call in flat if call[0] == "X"] == [
        40 + slot_by_name["c"],
        40 + slot_by_name["a"],
    ]


def test_a_rule_on_an_event_fires_in_the_frame_it_is_seen(game: Game) -> None:
    game.own(0, 46)
    game.rule(0, on=NOTICED, play_move=1, force=1)
    game.frame()
    game.poke(addresses.ENTITY.AWARE, "B", 1)  # the notice, in the host step
    game.frame()
    assert game.entered() == [(0, 2)] and game.lib.mhfu_em_playing() == 0
    game.frames(3)
    assert game.move("STARTED") == 1  # an edge, not a level


def test_a_move_on_the_notice_waits_unless_forced(game: Game) -> None:
    game.own(0, 46, force=1)  # a slot's own FORCE is not the call's
    game.rule(0, on=NOTICED, play_move=1)
    game.frame()
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.frames(3)
    assert game.entered() == [] and game.move("WAITED") == 3


def test_play_asked_forced(game: Game) -> None:
    game.own(0, 46, after=1)
    game.own(1, 53)
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(2)
    assert game.entered() == []
    game.lib.mhfu_em_play(ENT, 0, 1)
    game.frames(2 + clip_steps(CLIP_END, SPEED))
    game.frames(2)
    assert ("X", ENT, 53, 0, 0) in game.calls()  # AFTER forced as the move before


def test_an_event_rule_keeps_its_gates(game: Game) -> None:
    game.rule(0, on=NOTICED, from_mask=1 << 3, to_main=3, to_sub=6)
    game.rule(1, on=TAIL, dist_hi=100.0, to_main=3, to_sub=7)
    game.frame()
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.poke(addresses.ENTITY.SEVERED, "B", 1)
    game.frames(2)
    assert game.entered() == []  # not in main 3, the hunter too far


def test_a_break_of_its_part_only(game: Game) -> None:
    game.rule(0, on=BROKEN, part=2, to_main=3, to_sub=6)
    game.frame()
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b001)
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.frame()
    assert game.entered() == []
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b100)
    game.poke(addresses.ENTITY.BROKEN, "H", 3)
    game.frame()
    assert game.entered() == [(3, 6)]


def test_a_flinch_rule_plays_in_place_of_the_reaction(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1, count=1)
    game.frame()  # armed for the host step that follows
    game.flinch(0b001)
    assert game.entered() == [(0, 2)]  # the carrier, never (4, 1)
    assert game.move("END", "B") == 0 and game.lib.mhfu_em_playing() == 0
    game.frame()
    assert ("X", ENT, 59, 0, 0) in game.calls() and game.move("REACTIONS") == 1
    game.frames(clip_steps(CLIP_END, SPEED))
    game.flinch(0b001)
    assert game.entered()[-1] == (4, 1)  # its one fire is spent: the host's own


def test_a_flinch_of_another_part_is_the_hosts(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1)
    game.frame()
    game.flinch(0b010)
    assert game.entered() == [(4, 1)] and game.move("STARTED") == 0


def test_flinch_rules_pick_by_part_and_keep_their_gates(game: Game) -> None:
    game.own(0, 59)
    game.own(1, 60)
    game.rule(0, on=FLINCH, part=0, play_move=1, dist_hi=100.0)
    game.rule(1, on=FLINCH, part=1, play_move=2)
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(4, 1)]  # part 0's rule: the hunter is too far
    game.frames(2)
    game.flinch(0b011)
    game.frame()
    calls = game.calls()
    assert ("E", ENT, 0, 2, 2) in calls and ("X", ENT, 60, 0, 0) in calls


def test_a_flinch_rule_ends_a_running_move(game: Game) -> None:
    game.own(0, 46)
    game.own(1, 59)
    game.rule(0, on=FLINCH, play_move=2)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frames(4)
    game.flinch(0b100)
    game.frame()
    assert game.move("STARTED") == 2 and game.lib.mhfu_em_playing() == 1
    assert ("X", ENT, 59, 0, 0) in game.calls()


def test_a_replaced_flinch_drops_the_combos_then(game: Game) -> None:
    """A flinch rule's move replaces the combo's first mid-play: its own play, nothing follows
    the first, and the flinch's move ends as any other."""
    game.own(0, 46)
    game.own(1, 53)
    game.own(2, 59)
    assert game.combo(PAIRING, 0, 1)
    game.rule(0, on=FLINCH, play_move=3)
    game.lib.mhfu_em_play(ENT, COMBO, 0)
    game.frames(4)
    game.flinch(0b100)
    game.frame()
    assert game.lib.mhfu_em_playing() == 2 and game.moves("TAG_THEN") & 0xFF == NO_VALUE
    flat = [
        call for frame in game.frames_calls(2 + 2 * clip_steps(CLIP_END, SPEED)) for call in frame
    ]
    assert ("X", ENT, 53, 0, 0) not in flat and game.moves("CHAINED") == 0


def test_a_flinch_rule_needs_an_own_move(game: Game) -> None:
    game.rule(0, on=FLINCH, to_main=3, to_sub=6)
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(4, 1)]


def test_clear_hands_the_flinch_back(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, play_move=1)
    game.frame()
    game.lib.mhfu_em_host_quest()
    game.flinch(0b001)
    assert game.entered() == [(4, 1)]


def test_every_rule_slot_holds_one(game: Game) -> None:
    rule_count = addresses.EM_CFG.RULES.count or 0
    assert rule_count >= 8
    for index in range(rule_count):
        game.rule(index, from_mask=1 << 6, to_main=3, to_sub=index)
    game.rule(rule_count - 1, from_mask=1 << 1, to_main=3, to_sub=rule_count)
    game.rule(rule_count, from_mask=1 << 1, to_main=2, to_sub=9)  # past the end: ignored
    game.frame()
    assert game.entered() == [(3, rule_count)]


def test_a_flinch_that_breaks_plays_the_break_rule(game: Game) -> None:
    game.own(0, 59)
    game.own(1, 61)
    game.rule(0, on=FLINCH, part=0, play_move=1)
    game.rule(1, on=BROKEN, play_move=2, count=1)
    game.frame()
    game.poke(addresses.ENTITY.BROKEN, "H", 2)
    game.flinch(0b001)
    game.frame()
    assert ("X", ENT, 61, 0, 0) in game.calls() and game.lib.mhfu_em_playing() == 1
    game.frames(clip_steps(CLIP_END, SPEED) + 2)
    game.flinch(0b001)
    game.frame()
    assert ("X", ENT, 59, 0, 0) in game.calls()  # no new break: the flinch rule's


# --- the tail: the cut waits for its drop, the tip follows its carriers until it


def tailed(game: Game, meshes: int = 7) -> None:
    """The monster's joints, its model's mesh count and the wrapped species' vtable."""
    game.poke(addresses.ENTITY.VTABLE, "I", int(addresses.TIGREX_VTABLE))
    game.poke(addresses.ENTITY.JOINTS, "I", JOINTS)
    game.poke(addresses.ENTITY.JOINT_COUNT, "H", 12)
    game.poke(addresses.ENTITY.PMO, "I", PMO)
    struct.pack_into("<H", game.mem, PMO - BASE + addresses.PMO.MESH_COUNT, meshes)
    game.lib.mhfu_em_host_latch(int(addresses.TIGREX_VTABLE))


def cut(game: Game, meshes: int = 7) -> None:
    tailed(game, meshes)
    game.pair = (4, 4)
    game.poke(addresses.ENTITY.SEVERED, "B", 1)


def drop(game: Game) -> None:
    game.poke(addresses.ENTITY.FLAGS, "I", 0x4000)
    game.pair = (4, 15)


def _pose_at(joint: int) -> int:
    assert addresses.JOINT.size
    return JOINTS - BASE + joint * addresses.JOINT.size + addresses.JOINT.POSE


def pose(game: Game, joint: int) -> tuple[float, ...]:
    return struct.unpack_from("<16f", game.mem, _pose_at(joint))


def set_pose(game: Game, joint: int, value: float) -> None:
    struct.pack_into("<16f", game.mem, _pose_at(joint), *[value + index for index in range(16)])


def tip(game: Game, pairs: list[tuple[int, int]]) -> int:
    arr = (ctypes.c_uint8 * (2 * max(len(pairs), 1)))(*[x for pair in pairs for x in pair])
    return int(game.lib.mhfu_em_tip(arr, len(pairs)))


def test_tip_follows_after_the_brain(game: Game) -> None:
    tailed(game)
    game.lib.host_attach(5, 1)  # the brain's ATTACH poses 5 from 1
    for joint in (1, 3, 4):
        set_pose(game, joint, 10.0 * joint)
    assert tip(game, [(5, 3), (6, 4)])
    game.lib.mhfu_em_host_brain(ENT)
    assert game.calls()[0][0] == "B"
    assert pose(game, 5) == pose(game, 3) and pose(game, 6) == pose(game, 4)


def test_tip_stops_at_the_drop(game: Game) -> None:
    tailed(game)
    tip(game, [(5, 3)])
    set_pose(game, 3, 30.0)
    drop(game)
    game.lib.mhfu_em_host_brain(ENT)
    assert pose(game, 5) == (0.0,) * 16


def test_tip_skips_other_vtables_and_joints(game: Game) -> None:
    tailed(game)
    tip(game, [(5, 3), (12, 3), (6, 12)])  # JOINT_COUNT is 12
    set_pose(game, 3, 30.0)
    game.poke(addresses.ENTITY.VTABLE, "I", int(addresses.GIADROME_VTABLE))
    game.lib.mhfu_em_host_brain(ENT)
    assert pose(game, 5) == (0.0,) * 16
    game.poke(addresses.ENTITY.VTABLE, "I", int(addresses.TIGREX_VTABLE))
    game.lib.mhfu_em_host_brain(ENT)
    assert pose(game, 5) == pose(game, 3) and pose(game, 6) == (0.0,) * 16


def test_tip_takes_up_to_eight_and_clears(game: Game) -> None:
    tailed(game)
    assert not tip(game, [(5, 3)] * 9)
    assert tip(game, [(5, 3)] * 8) and tip(game, [])
    set_pose(game, 3, 30.0)
    game.lib.mhfu_em_host_brain(ENT)
    assert pose(game, 5) == (0.0,) * 16


# --- the look: the neck turns toward the target, in the pose and in the hit volumes

QUARTER = 0x4000
REACHES = (3641, 3641, 5461)  # 20, 20 and 30 degrees
LOOK_CLIP, LOOK_RATE = 1004, 0.03


class Neck(ctypes.Structure):
    _fields_ = [("joint", ctypes.c_uint8), ("end", ctypes.c_uint8), ("reach", ctypes.c_uint16)]


class LookClip(ctypes.Structure):
    _fields_ = [("input", ctypes.c_uint32), ("rate", ctypes.c_float)]


class LookSpec(ctypes.Structure):
    """mhfu_em_look_t."""

    _fields_ = [
        ("joint_count", ctypes.c_uint32),
        ("clip_count", ctypes.c_uint32),
        ("joints", Neck * int(addresses.EM_LOOK_JOINTS)),
        ("clips", LookClip * int(addresses.EM_LOOK_CLIPS)),
    ]


def look(game: Game, *joints: tuple[int, int, int], rate: float = LOOK_RATE) -> int:
    spec = LookSpec(len(joints), 1)
    for index, joint in enumerate(joints):
        spec.joints[index] = Neck(*joint)
    spec.clips[0] = LookClip(LOOK_CLIP, rate)
    return int(game.lib.mhfu_em_look(ctypes.byref(spec)))


NECK = tuple((3 + index, 7, reach) for index, reach in enumerate(REACHES))
"""Joints 3, 4 and 5, each on the one before, with 6 on the last."""


def straighten(game: Game) -> None:
    """The pose the brain leaves: each joint 100 units ahead of the one before."""
    for joint in range(2, 9):
        for field in (addresses.JOINT.POSE, addresses.JOINT.WORLD):
            matrix = [1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 50, 100.0 * joint, 1]
            at = _pose_at(joint) - int(addresses.JOINT.POSE) + int(field)
            struct.pack_into("<16f", game.mem, at, *matrix)


def looking(game: Game, x: float = 1000.0, z: float = 300.0) -> None:
    """A fight, the clip that looks and the hunter at (x, z); joint 3 stands at (0, 300)."""
    tailed(game)
    straighten(game)
    game.poke(addresses.ENTITY.COMBAT_MODE, "B", 1)
    game.poke(addresses.ENTITY.ANIM_INPUT, "H", LOOK_CLIP)
    game.hunter_at(x, z)
    game.frame()  # the AI step that knows the monster


def heading(game: Game, joint: int, field: int | None = None) -> float:
    """The degrees `joint` is turned by."""
    at = _pose_at(joint) - int(addresses.JOINT.POSE) + int(field or addresses.JOINT.POSE)
    side, ahead = (
        struct.unpack_from("<f", game.mem, at + 32)[0],
        struct.unpack_from("<f", game.mem, at + 40)[0],
    )
    return math.degrees(math.atan2(side, ahead))


def brain_frames(game: Game, count: int) -> None:
    for _ in range(count):
        straighten(game)
        game.lib.mhfu_em_host_brain(ENT)


def test_the_neck_turns_by_its_share_and_no_further(game: Game) -> None:
    looking(game)  # 90 degrees to the left, past the neck's 70
    assert look(game, *NECK)
    brain_frames(game, 1)
    assert heading(game, 3) == pytest.approx(109 * 360 / 0x10000, abs=0.01)
    brain_frames(game, 40)
    turned = [round(heading(game, joint)) for joint in range(2, 9)]
    assert turned == [0, 20, 40, 70, 70, 0, 0]
    assert game.status().look_joints == 3 and game.status().look_frames == 41


def test_the_hit_volumes_turn_with_the_picture(game: Game) -> None:
    looking(game)
    look(game, *NECK)
    brain_frames(game, 41)
    assert heading(game, 6, int(addresses.JOINT.WORLD)) == pytest.approx(heading(game, 6))
    # joint 4 swings about joint 3, 100 units ahead of it
    x, _, z = pose(game, 4)[12:15]
    assert (x, z) == pytest.approx(
        (100 * math.sin(math.radians(20)), 300 + 100 * math.cos(math.radians(20))), abs=0.1
    )


def test_a_target_within_reach_is_shared_out(game: Game) -> None:
    looking(game, x=1000.0, z=1300.0)  # 45 degrees
    look(game, *NECK)
    brain_frames(game, 60)
    assert heading(game, 6) == pytest.approx(45, abs=0.05)
    assert heading(game, 3) == pytest.approx(45 * 20 / 70, abs=0.05)


@pytest.mark.parametrize(
    ("field", "fmt", "value"),
    [(addresses.ENTITY.ANIM_INPUT, "H", LOOK_CLIP + 1), (addresses.ENTITY.COMBAT_MODE, "B", 0)],
    ids=["another clip", "no fight"],
)
def test_the_neck_turns_back(game: Game, field: int, fmt: str, value: int) -> None:
    looking(game)
    look(game, *NECK)
    brain_frames(game, 41)
    game.poke(field, fmt, value)
    brain_frames(game, 1)
    back = sum(int(reach * 0.03) for reach in REACHES)
    assert heading(game, 6) == pytest.approx(70 - back * 360 / 0x10000, abs=0.02)
    brain_frames(game, 40)
    assert heading(game, 6) == 0


def test_a_pose_the_brain_left_alone_is_not_turned_again(game: Game) -> None:
    looking(game)
    look(game, *NECK)
    brain_frames(game, 10)
    before = pose(game, 6)
    for _ in range(5):
        game.lib.mhfu_em_host_brain(ENT)
    assert pose(game, 6) == before


def test_a_target_that_leaves_the_front_is_followed(game: Game) -> None:
    """The pose is the same in every frame, as nothing has turned it."""
    looking(game, x=0.0, z=2000.0)
    look(game, *NECK)
    brain_frames(game, 3)
    assert heading(game, 6) == 0 and game.status().look_frames == 0
    game.hunter_at(1000.0, 300.0)
    brain_frames(game, 41)
    assert heading(game, 6) == pytest.approx(70, abs=0.1)


def test_the_look_leaves_other_monsters_and_goes(game: Game) -> None:
    looking(game)
    look(game, *NECK)
    game.poke(addresses.ENTITY.VTABLE, "I", int(addresses.GIADROME_VTABLE))
    brain_frames(game, 5)
    assert heading(game, 6) == 0
    game.poke(addresses.ENTITY.VTABLE, "I", int(addresses.TIGREX_VTABLE))
    assert game.lib.mhfu_em_look(None) == 1
    brain_frames(game, 5)
    assert heading(game, 6) == 0


@pytest.mark.parametrize(
    ("joints", "rate"),
    [((), LOOK_RATE), (((3, 3, 100),), LOOK_RATE), (((3, 7, QUARTER),), LOOK_RATE), (NECK, 1.5)],
    ids=["no joint", "an empty run", "a reach too far", "a rate past 1"],
)
def test_a_look_it_cannot_run_is_refused(
    game: Game, joints: tuple[tuple[int, int, int], ...], rate: float
) -> None:
    tailed(game)
    assert look(game, *joints, rate=rate) == 0 and game.status().look_joints == 0


def test_the_cut_holds_a_rule_until_the_drop(game: Game) -> None:
    game.rule(0, from_mask=0xFF, to_main=3, to_sub=6)
    cut(game)
    game.frames(5)
    assert game.entered() == []
    drop(game)
    game.frame()
    assert game.entered() == [(3, 6)]


def test_the_cut_holds_a_request(game: Game) -> None:
    cut(game)
    assert game.lib.mhfu_em_request(3, 6, 1)
    game.frames(3)
    assert game.entered() == []
    drop(game)
    game.frame()
    assert [call for call in game.calls() if call[0] == "E"] == [("E", ENT, 3, 6, 1)]


def test_the_cut_holds_a_play_forced_or_not(game: Game) -> None:
    game.own(0, 46)
    cut(game)
    game.lib.mhfu_em_play(ENT, 0, 1)
    game.frames(3)
    assert game.entered() == []
    drop(game)
    game.frame()
    assert game.entered() == [(0, 2)] and game.lib.mhfu_em_playing() == 0


def test_the_tail_cut_event_reaches_its_rule_after_the_drop(game: Game) -> None:
    game.rule(0, on=TAIL, to_main=3, to_sub=6, count=1)
    game.frame()
    cut(game)  # SEVERED rises with (4, 4)
    game.frames(4)
    assert game.entered() == []
    drop(game)
    game.frame()
    assert game.entered() == [(3, 6)]


def test_a_one_mesh_model_leaves_the_cut_as_before(game: Game) -> None:
    """TAIL_SPAWN's object draws mesh 1: without it the drop must not run."""
    game.rule(0, from_mask=1 << 4, to_main=3, to_sub=6)
    cut(game, meshes=1)
    game.frame()
    assert game.entered() == [(3, 6)]


# --- conditions, effects, signals and the board

PLAY = {"from_mask": 1 << 1, "to_main": 3, "to_sub": 6}  # from the fixture's pair, enter (3, 6)
VARS = addresses.EM_BOARD.VARS.count or 0
SIGNALS = addresses.EM_BOARD.SIGNALS.count or 0


def set_health(game: Game, now: int, full: int = 1000) -> None:
    game.poke(addresses.ENTITY.MAX_HP, "H", full)
    game.poke(addresses.ENTITY.HP, "H", now)


def test_hp_conditions(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("hp_below", 0, 30)])
    set_health(game, 300)
    assert game.run_frame() == []  # 30 percent is not below 30
    set_health(game, 299)
    assert game.run_frame() == [(3, 6)]
    game.rule(0, **PLAY, conds=[cond("hp_at_least", 0, 30)])
    assert game.run_frame() == []
    set_health(game, 300)
    assert game.run_frame() == [(3, 6)]
    set_health(game, 65535, 65535)  # the products stay within 32 bits
    game.rule(0, **PLAY, conds=[cond("hp_at_least", 0, 100)])
    assert game.run_frame() == [(3, 6)]


def test_broken_conditions_follow_the_latch(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("broken", 2)])
    game.rule(1, **PLAY | {"to_sub": 7}, conds=[cond("not_broken", 2)])
    assert game.run_frame() == [(3, 7)]
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b100)
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.pair = (3, 7)
    game.frame()  # part 2 broke
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0)
    assert game.board("BROKEN") == 0b100
    assert game.run_frame() == [(3, 6)]  # it stays latched after the flinch


def test_a_break_without_a_flinching_part_latches_nothing(game: Game) -> None:
    game.frame()
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.frame()
    assert game.board("BROKEN") == 0


def test_enraged_and_calm(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("enraged")])
    game.rule(1, **PLAY | {"to_sub": 7}, conds=[cond("calm")])
    assert game.run_frame() == [(3, 7)]
    game.poke(addresses.ENTITY.FLAGS, "I", 0x20 | 0x8000)
    assert game.run_frame() == [(3, 6)]


def face(game: Game, yaw: float, forward: float = 1.0, left: float = 1.0) -> None:
    """ENTITY.ROTATION as the engine builds it from YAW: row 2 forward, row 0 the monster's left,
    each row scaled as given."""
    angle = math.radians(yaw)
    rows = [0.0] * 12
    rows[0], rows[2] = left * math.cos(angle), -left * math.sin(angle)
    rows[5] = 1.0
    rows[8], rows[10] = forward * math.sin(angle), forward * math.cos(angle)
    game.poke(addresses.ENTITY.ROTATION, "12f", *rows)


SIDES = {"front": 1, "left": 2, "right": 4, "behind": 8}


def side_at(game: Game, x: float, z: float, yaw: float = 0.0, forward: float = 1.0) -> str:
    """The sector the hunter at (x, z) stands in, by which single-side rule fires."""
    face(game, yaw, forward)
    game.hunter_at(x, z)
    sides = []
    for name, mask in SIDES.items():
        game.rule(0, **PLAY, conds=[cond("side", mask)])
        if game.run_frame():
            sides.append(name)
    assert len(sides) == 1
    return sides[0]


@pytest.mark.parametrize(
    ("yaw", "x", "z", "want"),
    [
        (0, 0, 500, "front"),
        (0, 500, 0, "left"),  # YAW grows toward +x, the monster's left
        (0, -500, 0, "right"),
        (0, 0, -500, "behind"),
        (90, 500, 0, "front"),
        (90, 0, -500, "left"),
        (90, 0, 500, "right"),
        (90, -500, 0, "behind"),
        (0, 500, 400, "left"),  # the sectors are 90 degrees
        (0, 400, 500, "front"),
        (180, 0, -500, "front"),
    ],
)
def test_side_sectors(game: Game, yaw: float, x: float, z: float, want: str) -> None:
    assert side_at(game, x, z, yaw) == want


def test_side_ignores_the_rows_scale(game: Game) -> None:
    assert side_at(game, 500, 400, forward=3.0) == "left"
    assert side_at(game, 400, 500, forward=0.25) == "front"


def test_side_masks_combine(game: Game) -> None:
    face(game, 0)
    game.rule(0, **PLAY, conds=[cond("side", SIDES["front"] | SIDES["behind"])])
    for x, z, want in ((0, 500, True), (0, -500, True), (500, 0, False), (-500, 0, False)):
        game.hunter_at(x, z)
        assert bool(game.run_frame()) is want


def test_chance_of_all_and_none(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("chance", 0, 100)])
    assert all(game.run_frame() for _ in range(20))
    game.rule(0, **PLAY, conds=[cond("chance", 0, 0)])
    assert not any(game.run_frame() for _ in range(20))


def test_chance_is_a_fraction(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("chance", 0, 50)])
    assert 120 < sum(bool(game.run_frame()) for _ in range(400)) < 280


def test_chance_is_rolled_last(game: Game) -> None:
    """Only a rule whose other conditions and gates hold rolls its chance."""
    set_health(game, 500)
    game.rule(0, **PLAY, conds=[cond("chance", 0, 50), cond("hp_below", 0, 1)])
    game.rule(1, **PLAY, cooldown=10_000, conds=[cond("chance", 0, 50)])
    game.frame()  # seeds the board
    rng = game.board("RNG", "I")
    game.frames(10)
    assert game.board("RNG", "I") == rng
    game.hunter_at(5000.0, 0.0)
    game.rule(1, **PLAY, dist_hi=100.0, conds=[cond("chance", 0, 50)])
    game.frames(10)
    assert game.board("RNG", "I") == rng


@pytest.mark.parametrize(
    ("condition", "var", "want"),
    [
        ("var_at_least", 1, False),
        ("var_at_least", 2, True),
        ("var_at_least", 3, True),
        ("var_below", 2, False),
        ("var_below", 1, True),
        ("var_below", -1, True),
        ("var_equal", 2, True),
        ("var_equal", 3, False),
    ],
)
def test_var_conditions(game: Game, condition: str, var: int, want: bool) -> None:
    game.rule(0, **PLAY, conds=[cond(condition, 3, 2 if var > 0 else 0)])
    game.var(3, var)
    assert bool(game.run_frame()) is want


def test_every_condition_must_hold(game: Game) -> None:
    set_health(game, 100)
    game.rule(0, **PLAY, conds=[cond("hp_below", 0, 50), Operation(0), cond("var_equal", 0, 1)])
    assert game.run_frame() == []
    game.var(0, 1)
    assert game.run_frame() == [(3, 6)]
    set_health(game, 900)
    assert game.run_frame() == []


def test_effects_run_each_fire(game: Game) -> None:
    game.rule(0, **PLAY, effects=[effect("var_add", 1, 5), effect("var_set", 2, 9)])
    for _ in range(3):
        game.run_frame()
    assert (game.var(1), game.var(2)) == (15, 9)
    game.rule(0, **PLAY, count=1, effects=[effect("var_add", 1, 1)])
    for _ in range(3):
        game.run_frame()
    assert game.var(1) == 16


def test_var_add_saturates(game: Game) -> None:
    game.rule(0, **PLAY, effects=[effect("var_add", 0, 20000)])
    game.run_frame()
    game.run_frame()
    assert game.var(0) == 32767
    game.rule(0, **PLAY, effects=[effect("var_add", 0, -20000)])
    for _ in range(4):
        game.run_frame()
    assert game.var(0) == -32768


def test_a_play_that_fails_applies_no_effect(game: Game) -> None:
    game.rule(0, **PLAY | {"play_move": 5}, effects=[effect("var_add", 0, 1)])  # an empty slot
    game.run_frame()
    assert game.var(0) == 0


def test_a_flinch_take_applies_effects(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1, effects=[effect("var_add", 0, 1)])
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(0, 2)] and game.var(0) == 1


def test_a_flinch_rule_keeps_its_conditions(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, play_move=1, conds=[cond("var_at_least", 0, 1)])
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(4, 1)]  # the counter is 0: the host's reaction
    game.var(0, 1)
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(0, 2)]


def test_a_flinch_rule_with_a_chance_decides_before_the_flinch(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1, conds=[cond("chance", 0, 100)])
    game.rule(1, on=FLINCH, part=1, play_move=1, conds=[cond("chance", 0, 0)])
    game.frame()
    game.flinch(0b010)
    assert game.entered() == [(4, 1)]  # part 1's rule never rolls a hit
    game.frames(2)
    game.flinch(0b001)
    assert game.entered() == [(0, 2)]


def test_a_no_play_rule_goes_on_to_the_next(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, effects=[effect("var_add", 0, 1)])
    game.rule(1, **PLAY)
    assert game.run_frame() == [(3, 6)] and game.var(0) == 1


def test_a_no_play_rule_does_not_stop_the_scan_or_restart_the_dwell(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, effects=[effect("var_add", 0, 1)])
    game.rule(1, **PLAY, min_frames=3)
    game.frames(3)
    assert game.entered() == []
    game.frame()  # the pair has stood 3 frames, however often rule 0 fired
    assert game.entered() == [(3, 6)] and game.var(0) == 4


def test_a_no_play_rule_counts_its_fires(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, count=2, effects=[effect("var_add", 0, 1)])
    game.frames(5)
    status = game.status()
    assert game.var(0) == 2 and (status.rule_fired[0], status.rule_left[0]) == (2, 0)
    game.rule(1, **PLAY, no_play=True, cooldown=3, effects=[effect("var_add", 1, 1)])
    game.frames(9)
    assert game.var(1) == 3


def test_a_no_play_rule_takes_no_play_target(game: Game) -> None:
    game.own(0, 46)
    game.rule(0, **PLAY, no_play=True, play_move=1)
    game.frames(2)
    assert game.entered() == [] and game.lib.mhfu_em_playing() == -1


def test_a_no_play_flinch_rule_leaves_the_reaction(game: Game) -> None:
    game.rule(0, on=FLINCH, no_play=True, effects=[effect("var_add", 0, 1)])
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(4, 1)] and game.var(0) == 1
    game.flinch(0b100)
    assert game.var(0) == 2


def test_a_no_play_flinch_rule_counts_a_replaced_flinch(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, no_play=True, effects=[effect("var_add", 0, 1)])
    game.rule(1, on=FLINCH, part=0, play_move=1)
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(0, 2)] and game.var(0) == 1


def test_a_no_play_rule_counts_while_a_request_takes_the_frame(game: Game) -> None:
    game.rule(0, on=NOTICED, no_play=True, effects=[effect("var_add", 0, 1)])
    game.frame()
    game.lib.mhfu_em_request(3, 6, 1)
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.frame()
    assert (3, 6) in game.entered() and game.var(0) == 1


def test_a_counter_then_a_rule_on_it_in_one_frame(game: Game) -> None:
    """on flinch +1, then at two flinches a rule plays: the scan runs in slot order."""
    game.rule(0, on=FLINCH, no_play=True, effects=[effect("var_add", 0, 1)])
    game.rule(1, from_mask=1 << 4, to_main=3, to_sub=6, conds=[cond("var_at_least", 0, 2)])
    game.frame()
    game.flinch(0b001)
    assert game.var(0) == 1 and (3, 6) not in game.entered()
    game.flinch(0b001)
    assert game.var(0) == 2 and (3, 6) in game.entered()


def test_a_counter_runs_before_the_rules_that_play_wherever_it_sits(game: Game) -> None:
    game.rule(0, from_mask=1 << 4, to_main=3, to_sub=6, conds=[cond("var_at_least", 0, 2)])
    game.rule(1, on=FLINCH, no_play=True, effects=[effect("var_add", 0, 1)])
    game.frame()
    game.flinch(0b001)
    assert game.var(0) == 1 and (3, 6) not in game.entered()
    game.flinch(0b001)
    assert (
        game.var(0) == 2 and (3, 6) in game.entered()
    )  # counted this frame, the rule above saw it


def test_a_playing_rule_does_not_starve_the_rules_that_count(game: Game) -> None:
    """A re-notice raises noticed and combat_entered in one frame: the rule on the notice plays,
    and the counter on combat_entered below it in the slots still counts."""
    game.rule(0, on=NOTICED, **{"to_main": 3, "to_sub": 6})
    game.rule(1, on=ENTERED, no_play=True, effects=[effect("var_set", 0, 1)])
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8)  # the eye's own condition
    game.frame()
    game.poke(addresses.ENTITY.AWARE, "B", 1)
    game.poke(addresses.ENTITY.COMBAT_MODE, "B", 1)
    game.frame()
    assert (3, 6) in game.entered() and game.var(0) == 1


def test_a_break_that_flinches_is_counted_whatever_plays(game: Game) -> None:
    game.rule(0, on=BROKEN, to_main=3, to_sub=6)
    game.rule(1, on=FLINCH, no_play=True, effects=[effect("var_add", 0, 1)])
    game.frame()
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b001)
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.frame()
    assert (3, 6) in game.entered() and game.var(0) == 1


def test_a_signal_fires_once(game: Game) -> None:
    game.rule(0, signal=2, to_main=3, to_sub=6)
    game.frame()
    assert game.entered() == []
    assert game.lib.mhfu_em_signal(2) == 1
    game.frame()
    assert game.entered() == [(3, 6)]
    game.frame()
    assert game.entered() == []


def test_a_signal_is_taken_even_when_its_gates_fail(game: Game) -> None:
    game.rule(0, signal=0, dist_hi=100.0, to_main=3, to_sub=6)
    game.lib.mhfu_em_signal(0)
    game.frame()
    assert game.board("SIGNALS") == 0
    game.hunter_at(50.0, 0.0)
    game.frame()
    assert game.entered() == []


def test_a_signal_reaches_every_rule_on_it(game: Game) -> None:
    game.rule(0, signal=1, no_play=True, effects=[effect("var_add", 0, 1)])
    game.rule(1, signal=1, to_main=3, to_sub=6)
    game.rule(2, signal=1, to_main=3, to_sub=7)
    game.lib.mhfu_em_signal(1)
    game.frame()
    assert game.entered() == [(3, 6)] and game.var(0) == 1


def test_a_signal_with_gates_and_conditions(game: Game) -> None:
    game.rule(0, signal=0, **PLAY, conds=[cond("var_at_least", 0, 1)])
    game.lib.mhfu_em_signal(0)
    assert game.run_frame() == []
    game.var(0, 1)
    game.lib.mhfu_em_signal(0)
    assert game.run_frame() == [(3, 6)]
    game.lib.mhfu_em_signal(0)
    assert game.run_frame((2, 2)) == []  # not in its pair


def test_the_cut_holds_a_signal(game: Game) -> None:
    game.rule(0, signal=1, to_main=3, to_sub=6)
    cut(game)
    game.lib.mhfu_em_signal(1)
    game.frames(2)
    game.lib.mhfu_em_signal(1)
    game.frames(2)
    assert game.entered() == [] and game.board("SIGNALS", offset=1) == 1  # held on the board
    drop(game)
    game.frame()
    assert game.entered() == [(3, 6)]
    game.frame()
    assert game.entered() == []


def test_the_cut_holds_a_counter(game: Game) -> None:
    game.rule(0, from_mask=0xFF, no_play=True, effects=[effect("var_add", 0, 1)])
    cut(game)
    game.frames(3)
    assert game.var(0) == 0
    drop(game)
    game.frame()
    assert game.var(0) == 1


ENT2 = BASE + 0x2000


def test_the_board_belongs_to_one_monster(game: Game) -> None:
    game.var(3, 7)
    game.frame()
    assert game.var(3) == 7 and game.board("ENTITY", "I") == ENT  # its spawn started the board
    game.lib.mhfu_em_signal(5)
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 1)
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.frame()
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0)
    assert game.var(3) == 7 and game.board("BROKEN") == 1
    game.lib.mhfu_em_signal(5)
    game.lib.mhfu_em_host_frame(ENT2)  # a second monster of the species shares it
    assert game.var(3) == 7 and game.board("ENTITY", "I") == ENT
    game.lib.mhfu_em_host_spawn(ENT2)  # a new monster starts it afresh
    assert (game.var(3), game.board("SIGNALS", offset=5), game.board("BROKEN")) == (0, 0, 0)
    assert game.board("ENTITY", "I") == ENT2 and game.board("RNG", "I") != 0


def test_each_monster_of_the_species_keeps_its_own_dwell(game: Game) -> None:
    """Two monsters in different pairs, their AI frames taking turns; the status shows the
    board's."""
    game.rule(0, from_mask=1 << 1, min_frames=3, to_main=3, to_sub=6, count=1)
    struct.pack_into("<BB", game.mem, ENT2 - BASE + addresses.ENTITY.MAIN_STATE, 2, 0)
    for _ in range(3):
        game.frame()
        game.lib.mhfu_em_host_frame(ENT2)
    assert game.entered() == [] and game.status().frames == 2
    game.frame()
    assert game.entered() == [(3, 6)]


def test_the_first_monster_seen_owns_an_unclaimed_board(game: Game) -> None:
    game.lib.mhfu_em_host_quest()  # no monster owns it
    game.var(3, 7)
    game.frame()
    assert game.var(3) == 0 and game.board("ENTITY", "I") == ENT


def test_the_quest_clears_the_board_and_reseeds_the_roll(game: Game) -> None:
    game.rule(0, **PLAY, conds=[cond("chance", 0, 50)])
    seed = game.board("RNG", "I")
    for _ in range(5):
        game.run_frame()
    assert game.board("RNG", "I") != seed
    game.var(1, 4)
    game.lib.mhfu_em_host_quest()
    game.frame()
    assert game.var(1) == 0 and game.board("RNG", "I") == seed


def test_the_status_carries_the_board(game: Game) -> None:
    game.frame()
    game.var(2, -5)
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 0b10)
    game.poke(addresses.ENTITY.BROKEN, "H", 1)
    game.frame()
    status = game.status()
    assert (status.vars[2], status.broken) == (-5, 0b10)


def test_a_bad_board_index_is_ignored(game: Game) -> None:
    game.var(VARS, 5)
    game.var(-1, 5)
    assert game.var(VARS) == 0 and game.var(-1) == 0
    assert game.lib.mhfu_em_signal(SIGNALS) == 0 and game.lib.mhfu_em_signal(-1) == 0
    game.var(0, 40_000)
    assert game.var(0) == 32767


def test_enraged_and_calmed_reach_their_rules(game: Game) -> None:
    game.rule(0, on=ENRAGED, to_main=3, to_sub=6)
    game.rule(1, on=CALMED, to_main=3, to_sub=7)
    game.frame()
    game.poke(addresses.ENTITY.FLAGS, "I", 0x20)
    game.frame()
    assert game.entered() == [(3, 6)]
    game.frame()
    assert game.entered() == []  # an edge, not a level
    game.poke(addresses.ENTITY.FLAGS, "I", 0)
    game.frame()
    assert game.entered() == [(3, 7)]


def test_a_monster_first_seen_enraged_raises_nothing(game: Game) -> None:
    game.poke(addresses.ENTITY.FLAGS, "I", 0x20)
    game.rule(0, on=ENRAGED, to_main=3, to_sub=6)
    game.frames(2)
    assert game.entered() == []


@pytest.mark.parametrize(
    "bad",
    [
        {"conds": [Operation(99)]},
        {"effects": [Operation(99)]},
        {"conds": [cond("var_at_least", VARS)]},
        {"effects": [effect("var_add", VARS, 1)]},
        {"conds": [cond("side", 0)]},
        {"conds": [cond("broken", 8)]},
        {"signal": SIGNALS},
        {"signal": 0, "on": NOTICED},
        {"from_mask": 0},
    ],
)
def test_a_rule_that_cannot_hold_is_refused(game: Game, bad: dict[str, object]) -> None:
    game.rule(0, **{**PLAY, **bad})  # type: ignore[arg-type]
    assert game.run_frame() == [] and game.status().rule_left[0] == 0


def test_the_last_rule_and_move_slots_work(game: Game) -> None:
    assert RULES > 32 and MOVES > 32  # past a 32-bit mask
    assert game.own(MOVES - 1, 59) and not game.own(MOVES, 59)
    game.rule(RULES - 1, on=FLINCH, part=0, play_move=MOVES)
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(0, 2)]
    game.frame()
    assert ("X", ENT, 59, 0, 0) in game.calls() and game.lib.mhfu_em_playing() == MOVES - 1


# --- rage and the tail cut's gate

ENRAGED_FLAG, START_FLAG = 0x20, 0x400


def flags(game: Game) -> int:
    return int(game.peek(addresses.ENTITY.FLAGS, "I")[0])


def timer(game: Game) -> int:
    return int(game.peek(addresses.ENTITY.RAGE_TIMER, "h")[0])


def threshold(game: Game) -> int:
    return int(game.peek(addresses.ENTITY.ANGER_THRESHOLD, "h")[0])


def test_the_enrage_effect_sets_the_start_pending(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, count=1, effects=[effect("enrage")])
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8000)
    game.frame()
    assert flags(game) == 0x8000 | START_FLAG


def test_the_enrage_effect_never_sets_it_while_enraged(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, effects=[effect("enrage", 99)])
    game.poke(addresses.ENTITY.FLAGS, "I", 0x8000 | ENRAGED_FLAG)
    game.frames(3)
    assert flags(game) == 0x8000 | ENRAGED_FLAG
    assert game.status().rule_fired[0] == 3  # a counter-free effect takes any arg


def test_the_calm_effect_leaves_one_frame_of_rage(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, effects=[effect("calm")])
    game.poke(addresses.ENTITY.RAGE_TIMER, "h", 2400)
    game.frame()
    assert timer(game) == 2400  # not enraged: nothing to end
    game.poke(addresses.ENTITY.FLAGS, "I", ENRAGED_FLAG)
    game.frame()
    assert timer(game) == 1 and flags(game) == ENRAGED_FLAG  # the engine's own end clears the flag


def test_rage_effects_ride_with_a_counter(game: Game) -> None:
    game.rule(0, **PLAY, no_play=True, count=1, effects=[effect("var_add", 2, 1), effect("enrage")])
    game.frame()
    assert game.var(2) == 1 and flags(game) & START_FLAG


def test_a_flinch_take_applies_the_rage_effect(game: Game) -> None:
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1, effects=[effect("enrage")])
    game.frame()
    game.flinch(0b001)
    assert game.entered() == [(0, 2)] and flags(game) & START_FLAG


def test_lua_queues_the_rage_for_the_brain(game: Game) -> None:
    assert game.lib.mhfu_em_rage(1) == 1
    assert flags(game) == 0  # the caller's thread writes nothing
    game.frame()
    assert flags(game) == START_FLAG and game.board("RAGE") == 0
    game.poke(addresses.ENTITY.FLAGS, "I", 0)
    game.frame()
    assert flags(game) == 0  # asked once
    game.poke(addresses.ENTITY.FLAGS, "I", ENRAGED_FLAG)
    assert game.lib.mhfu_em_rage(0) == 1
    game.frame()
    assert timer(game) == 1


def test_the_last_rage_request_wins(game: Game) -> None:
    game.lib.mhfu_em_rage(1)
    game.lib.mhfu_em_rage(0)
    game.frame()
    assert flags(game) == 0


def test_the_cut_holds_a_rage_request(game: Game) -> None:
    cut(game)
    game.lib.mhfu_em_rage(1)
    game.frames(3)
    assert not flags(game) & START_FLAG
    drop(game)
    game.poke(addresses.ENTITY.FLAGS, "I", 0x4000)
    game.frame()
    assert flags(game) & START_FLAG


def test_a_new_monster_drops_the_queued_rage(game: Game) -> None:
    game.lib.mhfu_em_rage(1)
    game.lib.mhfu_em_host_spawn(ENT2)
    game.frame()
    assert flags(game) == 0


def test_natural_rage_is_on_by_default(game: Game) -> None:
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 600)
    game.frames(3)
    assert threshold(game) == 600 and game.status().natural_rage == 1


def test_natural_rage_off_raises_the_threshold_once(game: Game) -> None:
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 600)
    game.lib.mhfu_em_natural_rage(0)
    assert threshold(game) == 600  # the brain writes it, in its next frame
    game.frame()
    assert threshold(game) == 32767 and game.status().natural_rage == 0
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 500)
    game.frames(3)
    assert threshold(game) == 500  # not maintained


def test_natural_rage_on_restores_the_species_value(game: Game) -> None:
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 600)
    game.lib.mhfu_em_natural_rage(0)
    game.frame()
    game.lib.mhfu_em_natural_rage(0)  # again: the saved value is the species', not ours
    game.frame()
    game.lib.mhfu_em_natural_rage(1)
    game.frame()
    assert threshold(game) == 600
    game.lib.mhfu_em_natural_rage(1)
    game.frame()
    assert threshold(game) == 600


def test_natural_rage_off_reaches_each_new_monster(game: Game) -> None:
    game.lib.mhfu_em_natural_rage(0)
    game.frame()
    struct.pack_into("<h", game.mem, ENT2 - BASE + addresses.ENTITY.ANGER_THRESHOLD, 800)
    game.lib.mhfu_em_host_spawn(ENT2)
    game.lib.mhfu_em_host_frame(ENT2)

    def read() -> int:
        return struct.unpack_from("<h", game.mem, ENT2 - BASE + addresses.ENTITY.ANGER_THRESHOLD)[0]

    assert read() == 32767
    game.lib.mhfu_em_natural_rage(1)
    game.lib.mhfu_em_host_frame(ENT2)
    assert read() == 800


def test_clear_sets_natural_rage_back_on(game: Game) -> None:
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 600)
    game.lib.mhfu_em_natural_rage(0)
    game.frame()
    game.lib.mhfu_em_clear()
    game.frame()
    assert threshold(game) == 600 and game.status().natural_rage == 1


def gate(game: Game, ent: int = ENT) -> int:
    return int(game.lib.mhfu_em_host_gate(ent))


def gate_asked(game: Game) -> int:
    return sum(1 for call in game.calls() if call[0] == "G")


def test_the_gate_refuses_at_or_above_the_percent(game: Game) -> None:
    tailed(game)
    assert game.lib.mhfu_em_sever_gate(50) == 1
    for now in (1000, 500):
        set_health(game, now)
        assert gate(game) == 0
    assert gate_asked(game) == 0 and game.status().gate_refused == 2
    set_health(game, 499)
    assert gate(game) == 1 and gate_asked(game) == 1


def test_the_gate_keeps_the_species_own_refusals(game: Game) -> None:
    tailed(game)
    game.lib.mhfu_em_sever_gate(50)
    set_health(game, 100)
    game.lib.host_gate(0)
    assert gate(game) == 0 and gate_asked(game) == 1
    game.lib.host_gate(1)
    assert gate(game) == 1


def test_the_gate_passes_other_species_through(game: Game) -> None:
    tailed(game)
    game.lib.mhfu_em_sever_gate(50)
    struct.pack_into(
        "<I", game.mem, ENT2 - BASE + addresses.ENTITY.VTABLE, int(addresses.GIADROME_VTABLE)
    )
    struct.pack_into("<HH", game.mem, ENT2 - BASE + addresses.ENTITY.MAX_HP, 1000, 0)
    struct.pack_into("<H", game.mem, ENT2 - BASE + addresses.ENTITY.HP, 1000)
    assert gate(game, ENT2) == 1 and gate_asked(game) == 1
    assert game.status().gate_refused == 0


def test_the_gate_off_asks_the_species_only(game: Game) -> None:
    tailed(game)
    set_health(game, 1000)
    assert gate(game) == 1 and gate_asked(game) == 1  # never set
    game.lib.mhfu_em_sever_gate(50)
    assert gate(game) == 0
    assert game.lib.mhfu_em_sever_gate(0) == 1
    assert gate(game) == 1 and gate_asked(game) == 1


def test_the_gate_needs_a_max_hp(game: Game) -> None:
    tailed(game)
    game.lib.mhfu_em_sever_gate(1)
    set_health(game, 0, 0)
    assert gate(game) == 1 and gate_asked(game) == 1


def test_the_gate_can_refuse_every_cut(game: Game) -> None:
    tailed(game)
    assert game.lib.mhfu_em_sever_gate(-1) == 1 and game.status().sever_pct == -1
    set_health(game, 1)
    assert gate(game) == 0 and gate_asked(game) == 0


def test_the_gate_takes_a_percent_only(game: Game) -> None:
    tailed(game)
    assert game.lib.mhfu_em_sever_gate(101) == 0 and game.lib.mhfu_em_sever_gate(-2) == 0
    assert game.status().sever_pct == 0
    assert game.lib.mhfu_em_sever_gate(100) == 1 and game.status().sever_pct == 100
    set_health(game, 1000)
    assert gate(game) == 0  # at 100 percent of the HP and above


def test_clear_lifts_the_gate(game: Game) -> None:
    tailed(game)
    game.lib.mhfu_em_sever_gate(50)
    game.lib.mhfu_em_clear()
    set_health(game, 1000)
    assert gate(game) == 1 and game.status().sever_pct == 0


def test_the_second_foreleg_break_reaches_its_rule(game: Game) -> None:
    """Both forelegs break at their first flinch with one BREAK_ID: ENTITY.BROKEN gains no bit for
    the second, and only the part that reached its count counts as broken."""
    game.lib.host_break_row(0, 0x4B, 4, 1, 1)
    game.lib.host_break_row(1, 0x4B, 6, 1, 1)
    game.poke(addresses.ENTITY.SPECIES, "B", 0x4B)
    game.rule(0, on=BROKEN, part=4, to_main=3, to_sub=6)
    game.rule(1, on=BROKEN, part=6, to_main=3, to_sub=7)
    game.frame()
    game.flinch_part(4, 1)
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", 1 << 4)
    game.poke(addresses.ENTITY.BROKEN, "H", 0b10)
    game.frame()
    assert game.entered() == [(3, 6)] and game.board("BROKEN") == 1 << 4
    game.flinch_part(4, 2)
    game.flinch_part(6, 1)
    game.poke(addresses.ENTITY.FLINCH_MASK, "B", (1 << 4) | (1 << 6))
    game.frame()
    assert game.entered() == [(3, 7)] and game.board("BROKEN") == (1 << 4) | (1 << 6)


TIGREX_ID, POPO_ID = 0x4B, 0x46


def latches(game: Game, species: int) -> int:
    game.poke(addresses.ENTITY.SPECIES, "B", species)
    return int(game.lib.mhfu_em_host_latches(ENT))


def test_only_a_target_species_latches(game: Game) -> None:
    game.lib.host_target(0, TIGREX_ID, 1)
    assert latches(game, TIGREX_ID) == 1 and latches(game, POPO_ID) == 0


def test_the_second_group_of_a_pair_counts(game: Game) -> None:
    game.lib.host_target(0, TIGREX_ID, 1)
    game.lib.host_target(1, 0x4D, 1)
    assert latches(game, 0x4D) == 1 and latches(game, POPO_ID) == 0


@pytest.mark.parametrize("members", [0, -1])
def test_a_group_without_monsters_does_not_count(game: Game, members: int) -> None:
    game.lib.host_target(1, POPO_ID, members)  # stale
    assert latches(game, POPO_ID) == 0


def test_a_host_spawned_under_another_target_latches(game: Game) -> None:
    game.lib.host_target(0, 0x4D, 1)  # a swap's record names the replaced species
    game.lib.host_big(1)
    assert latches(game, TIGREX_ID) == 1
    game.lib.host_big(0)
    assert latches(game, POPO_ID) == 0


def test_a_quest_without_groups_asks_the_species_list(game: Game) -> None:
    game.lib.host_big(1)
    assert latches(game, TIGREX_ID) == 1
    game.lib.host_big(0)
    assert latches(game, POPO_ID) == 0


OWN_ID = int(addresses.OWN_SPECIES)


@pytest.mark.parametrize("first", [TIGREX_ID, OWN_ID], ids=["native_first", "port_first"])
def test_in_a_quest_with_the_claimed_number_only_it_latches(game: Game, first: int) -> None:
    """Whatever spawns first; a later wave's port alike, as the list is the quest's."""
    game.lib.host_target(0, TIGREX_ID, 1)
    game.lib.host_big(1)
    game.lib.host_own(1, 0)
    order = [first, TIGREX_ID, OWN_ID]
    assert [latches(game, species) for species in order] == [species == OWN_ID for species in order]


def test_without_the_claimed_number_in_the_list_the_first_big_one_latches(game: Game) -> None:
    game.lib.host_target(0, TIGREX_ID, 1)
    game.lib.host_big(1)
    game.lib.host_own(0, 0)
    assert latches(game, TIGREX_ID) == 1


HUB, SCRIPT_PAIR = (0, 2), (1, 3)  # the carrier of g.own; the pair the AI script enters next


def script_frame(game: Game) -> list[tuple[str, int, int, int, int]]:
    """An AI frame with the engine's SCRIPT_TICK after the host step: a set wake runs the script,
    which enters SCRIPT_PAIR (mode 1) and has its wake cleared after the run. Returns the calls."""
    game.frame()
    if game.peek(addresses.ENTITY.SCRIPT_WAKE, "B")[0]:
        game.lib.mhfu_host_enter(ENT, *SCRIPT_PAIR, 1)
        game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 0)
    return game.calls()


def script_enters(game: Game, slot: int) -> None:
    """`enter 16 slot 0` as the slot-32 stub turns it (test_em_vhook_stubs.py runs the stub): the
    carrier in mode 1, the forced play filed, and the wake the hub raised cleared by SCRIPT_TICK."""
    game.lib.mhfu_host_enter(ENT, *HUB, 1)
    assert game.lib.mhfu_em_play(ENT, slot, 1)
    game.poke(addresses.ENTITY.SCRIPT_WAKE, "B", 0)


def test_a_script_enter_plays_the_move_to_its_end(game: Game) -> None:
    """The play starts the AI frame after the enter, past the notice, and the script, woken by the
    hub twice, does not enter its pair until the carrier hands back."""
    game.own(2, 46)
    game.poke(addresses.ENTITY.AWARE, "B", 1)  # the notice runs: an unforced move would wait
    game.calls()
    script_enters(game, 2)
    assert game.calls() == [("E", ENT, *HUB, 1)]
    seen = script_frame(game)
    assert seen == [("E", ENT, *HUB, 0)] and game.lib.mhfu_em_playing() == 2
    for _ in range(2 + clip_steps(CLIP_END, SPEED)):
        seen += script_frame(game)
    assert game.move("END", "B") == CLIP and game.moves("PLAYS") == 1
    assert ("X", ENT, 46, 0, 0) in seen and ("E", ENT, *SCRIPT_PAIR, 1) not in seen
    game.poke(
        addresses.ENTITY.SCRIPT_WAKE, "B", 1
    )  # the carrier hands back: the hub wakes the script
    assert script_frame(game) == [("E", ENT, *SCRIPT_PAIR, 1)]


def test_a_script_enter_follows_its_after_chain(game: Game) -> None:
    game.own(0, 46, after=1)
    game.own(1, 53)
    script_enters(game, 0)
    seen = []
    for _ in range(4 + 2 * clip_steps(CLIP_END, SPEED)):
        seen += script_frame(game)
    assert [x[2] for x in seen if x[0] == "X"] == [46, 53]
    assert ("E", ENT, *SCRIPT_PAIR, 1) not in seen and game.moves("CHAINED") == 1


# --- fatigue

GAUGE_MAX = 120_000  # em75's gauge A
LOW = GAUGE_MAX * 30 // 100  # if_gauge_a_low: at or below it


def gauge_of(stamina: int, max: int = 1000) -> int:
    """Gauge A for a stamina that is not tired."""
    return LOW + 1 + (GAUGE_MAX - LOW - 1) * stamina // max


def armed(game: Game, **kwargs: object) -> None:
    """The helper armed on a monster at full HP with a full gauge A, and its first AI step taken."""
    game.poke(addresses.ENTITY.GAUGE_A_MAX, "i", GAUGE_MAX)
    game.gauge(GAUGE_MAX)
    game.poke(addresses.ENTITY.HP, "H", 100)
    game.poke(addresses.ENTITY.MAX_HP, "H", 100)
    assert game.fatigue(**kwargs)  # type: ignore[arg-type]
    game.frame()


def test_fatigue_starts_by_the_boards_roll_and_shows_gauge_a(game: Game) -> None:
    seen = set()
    for index in range(24):
        armed(game, starts=(400, 600), tired=100 + index)  # a new setting starts afresh, and rolls
        status = game.fat()
        seen.add(status.stamina)
        assert status.stamina in (400, 600) and game.gauge() == status.gauge == gauge_of(
            status.stamina
        )
    assert seen == {400, 600}


def test_a_pair_entered_is_charged_once(game: Game) -> None:
    armed(game, starts=(500, 500), pairs=((2, 10, 15), (4, 1, 50)))
    assert (game.fat().stamina, game.fat().charges) == (500, 0)  # the pair it starts in is free
    game.run_frame((2, 10))
    game.frames(5)  # standing in it
    assert (game.fat().stamina, game.fat().charges) == (485, 1)
    game.run_frame((1, 3))  # not in the table
    game.run_frame((2, 10))
    game.run_frame((4, 1))
    assert (game.fat().stamina, game.fat().charges) == (485 - 15 - 50, 3)
    assert game.gauge() == game.fat().gauge == gauge_of(420)


def test_costs_halve_at_low_hp(game: Game) -> None:
    armed(game, starts=(500, 500), low_hp=25, pairs=((2, 10, 20),))
    game.poke(addresses.ENTITY.HP, "H", 26)
    game.run_frame((2, 10))
    assert game.fat().stamina == 480
    game.poke(addresses.ENTITY.HP, "H", 25)
    game.run_frame((1, 3))
    game.run_frame((2, 10))
    assert game.fat().stamina == 470


def test_nothing_is_charged_while_enraged(game: Game) -> None:
    armed(game, starts=(500, 500), pairs=((2, 10, 20), (2, 11, 600)))
    game.poke(addresses.ENTITY.FLAGS, "I", ENRAGED_FLAG)
    game.run_frame((2, 10))
    game.run_frame((2, 11))
    assert (game.fat().stamina, game.fat().charges, game.fat().tired) == (500, 0, 0)
    game.poke(addresses.ENTITY.FLAGS, "I", 0)
    game.run_frame((1, 3))
    game.run_frame((2, 11))  # a cost past the stamina: 0, and the spell begins
    assert (game.fat().stamina, game.fat().tired, game.fat().spells) == (0, 1, 1)


def test_a_tired_spell_waits_for_the_rage_to_end(game: Game) -> None:
    game.poke(addresses.ENTITY.FLAGS, "I", ENRAGED_FLAG)
    armed(game, starts=(0, 0))
    assert game.fat().tired == 0 and game.gauge() > LOW
    game.poke(addresses.ENTITY.FLAGS, "I", 0)
    game.frame()
    assert game.fat().tired == 1 and 1 <= game.gauge() <= LOW


def test_the_tired_spell(game: Game) -> None:
    """Gauge A reads low for `tired` AI frames, never 0, then the stamina is the refill."""
    armed(game, starts=(500, 500), tired=5, refill=500, pairs=((2, 10, 1000),))
    game.run_frame((2, 10))
    status = game.fat()
    assert (status.stamina, status.tired, status.left, status.spells) == (0, 1, 5, 1)
    assert 1 <= game.gauge() <= LOW
    states = []
    for _ in range(6):
        game.frame()
        states.append((game.fat().tired, 1 <= game.gauge() <= LOW, game.gauge() > LOW))
    assert states == [(1, True, False)] * 4 + [(0, False, True)] * 2
    status = game.fat()
    assert (status.stamina, status.spells, game.gauge()) == (500, 1, gauge_of(500))
    game.run_frame((1, 3))
    game.run_frame((2, 10))  # nothing is charged while tired; here it is not tired again at once
    assert game.fat().tired == 1 and game.fat().spells == 2


def test_nothing_is_charged_in_a_tired_spell(game: Game) -> None:
    armed(game, starts=(500, 500), tired=50, pairs=((2, 10, 1000), (2, 11, -300)))
    game.run_frame((2, 10))
    game.run_frame((2, 11))  # a refill does not reach a tired monster either
    assert (game.fat().stamina, game.fat().charges) == (0, 1)


def test_calm_keeps_the_species_anger_off_while_tired(game: Game) -> None:
    game.poke(addresses.ENTITY.ANGER_THRESHOLD, "h", 600)
    armed(game, starts=(500, 500), calm=1, tired=3, pairs=((2, 10, 1000),))
    assert game.status().natural_rage == 1
    game.run_frame((2, 10))
    game.frame()  # the brain takes the threshold the frame after
    assert game.status().natural_rage == 0 and game.peek(addresses.ENTITY.ANGER_THRESHOLD, "h") == (
        32767,
    )
    game.frames(3)
    assert game.status().natural_rage == 1 and game.peek(addresses.ENTITY.ANGER_THRESHOLD, "h") == (
        600,
    )


def test_calm_leaves_a_setting_lua_made(game: Game) -> None:
    game.lib.mhfu_em_natural_rage(0)
    armed(game, starts=(500, 500), calm=1, tired=3, pairs=((2, 10, 1000),))
    game.run_frame((2, 10))
    game.frames(6)
    assert game.fat().spells == 1 and game.fat().tired == 0 and game.status().natural_rage == 0


def test_a_tired_spell_without_calm_leaves_the_anger(game: Game) -> None:
    armed(game, starts=(500, 500), tired=3, pairs=((2, 10, 1000),))
    game.run_frame((2, 10))
    assert game.fat().tired == 1 and game.status().natural_rage == 1


def test_an_own_move_started_is_charged_by_its_slot(game: Game) -> None:
    armed(game, starts=(500, 500), own={0: 40, 1: 25})
    game.own(0, 46, after=1)
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frame()  # the move player takes slot 0
    assert (game.fat().stamina, game.fat().charges) == (460, 1)
    game.frames(2 + clip_steps(CLIP_END, SPEED) + 2)  # its end, then AFTER's slot 1
    assert (game.fat().stamina, game.fat().charges) == (435, 2)
    assert game.gauge() == gauge_of(435)


def test_an_own_move_in_place_of_a_flinch_is_charged(game: Game) -> None:
    armed(game, starts=(500, 500), own={0: 30})
    game.own(0, 59)
    game.rule(0, on=FLINCH, part=0, play_move=1, count=1)
    game.frame()
    game.flinch(0b001)
    assert game.fat().stamina == 470


def test_an_own_move_at_low_hp_halves_and_a_free_slot_costs_nothing(game: Game) -> None:
    armed(game, starts=(500, 500), low_hp=50, own={0: 40})
    game.poke(addresses.ENTITY.HP, "H", 50)
    game.own(0, 46)
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 0, 0)
    game.frame()
    assert game.fat().stamina == 480
    game.lib.mhfu_em_moves_clear()
    game.own(1, 53)
    game.lib.mhfu_em_play(ENT, 1, 1)
    game.frame()
    assert (game.fat().stamina, game.fat().charges) == (480, 1)


def test_arming_again_with_the_same_settings_keeps_the_stamina(game: Game) -> None:
    kwargs = {"starts": (500, 500), "pairs": ((2, 10, 15),)}
    armed(game, **kwargs)
    game.run_frame((2, 10))
    assert game.fatigue(**kwargs) == 1  # type: ignore[arg-type]
    game.frame()
    assert (game.fat().stamina, game.fat().armed) == (485, 1)
    assert game.fatigue(max=900, starts=(300, 300)) == 1  # other settings start afresh
    game.frame()
    assert game.fat().stamina == 300 and game.gauge() == gauge_of(300, 900)


def test_a_refused_setting_arms_nothing(game: Game) -> None:
    assert (
        game.fatigue(max=0) == 0 and game.fatigue(refill=2000) == 0 and game.fatigue(tired=0) == 0
    )
    assert game.fatigue(starts=(2000, 1)) == 0 and game.fatigue(low_hp=101) == 0
    assert game.fat().armed == 0
    armed(game)
    assert game.fatigue(max=0) == 0 and game.fat().armed == 1  # a refusal leaves the armed ones


def test_the_helper_ends_with_none_a_clear_or_the_quest(game: Game) -> None:
    for end in (
        lambda: game.lib.mhfu_em_fatigue(None),
        game.lib.mhfu_em_clear,
        game.lib.mhfu_em_host_quest,
    ):
        armed(game, starts=(500, 500))
        assert game.fat().armed == 1
        end()
        assert game.fat().armed == 0
        game.gauge(777)
        game.frames(2)
        assert game.gauge() == 777 and game.fat().stamina == 0  # nothing writes, nothing charges


def test_a_new_monster_starts_afresh(game: Game) -> None:
    armed(game, starts=(500, 500), pairs=((2, 10, 15),))
    game.run_frame((2, 10))
    game.lib.mhfu_em_host_spawn(ENT2)
    status = game.fat()
    assert (status.stamina, status.charges, status.armed) == (0, 0, 1)
    struct.pack_into("<ii", game.mem, ENT2 - BASE + addresses.ENTITY.GAUGE_A, 0, 0)
    struct.pack_into("<i", game.mem, ENT2 - BASE + addresses.ENTITY.GAUGE_A_MAX, GAUGE_MAX)
    game.lib.mhfu_em_host_frame(ENT2)
    assert game.fat().stamina == 500
    (written,) = struct.unpack_from("<i", game.mem, ENT2 - BASE + addresses.ENTITY.GAUGE_A)
    assert written == gauge_of(500)


def test_only_the_boards_monster_is_charged_and_shown(game: Game) -> None:
    armed(game, starts=(500, 500), pairs=((2, 10, 15),))
    struct.pack_into("<i", game.mem, ENT2 - BASE + addresses.ENTITY.GAUGE_A_MAX, GAUGE_MAX)
    struct.pack_into("BB", game.mem, ENT2 - BASE + addresses.ENTITY.MAIN_STATE, 1, 3)
    game.lib.mhfu_em_host_frame(ENT2)
    struct.pack_into("BB", game.mem, ENT2 - BASE + addresses.ENTITY.MAIN_STATE, 2, 10)
    game.lib.mhfu_em_host_frame(ENT2)
    assert (game.fat().stamina, game.fat().charges) == (500, 0)
    assert struct.unpack_from("<i", game.mem, ENT2 - BASE + addresses.ENTITY.GAUGE_A) == (0,)


def test_a_gauge_the_engine_refilled_is_written_back(game: Game) -> None:
    armed(game, starts=(500, 500))
    game.gauge(0)  # a spawn refill, or anything else
    game.frame()
    assert game.gauge() == gauge_of(500)


def test_a_monster_without_gauge_a_is_left_alone(game: Game) -> None:
    game.poke(addresses.ENTITY.GAUGE_A_MAX, "i", 0)
    game.gauge(0)
    assert game.fatigue(starts=(500, 500))
    game.frames(3)
    assert game.gauge() == 0 and game.fat().stamina == 500


def test_the_gauge_is_never_0_through_a_fight(game: Game) -> None:
    """Costs, tired spells and refills in a row: the gauge is above 0 after every AI frame, and
    low exactly while tired."""
    armed(game, starts=(500, 500), tired=4, refill=300, pairs=((2, 10, 200), (2, 11, 100)))
    for index in range(60):
        game.pair = (2, 10) if index % 3 == 0 else (2, 11) if index % 3 == 1 else (1, 3)
        game.frame()
        assert game.gauge() >= 1
        assert (game.gauge() <= LOW) == bool(game.fat().tired)
    assert game.fat().spells >= 2


# --- charge

CHARGED_Q, COOLDOWN_Q = int(addresses.CHARGE_QUERY_CHARGED), int(addresses.CHARGE_QUERY_COOLDOWN)
UP_A, UP_B, XFORM = 0, 1, 2  # own-move slots: two charge-ups and the transform
XFORM_ENTRY = 59


def charge_armed(game: Game, **kwargs: object) -> None:
    """Three own moves, the helper armed on a monster at full HP, and its first AI step taken."""
    game.own(UP_A, 46)
    game.own(UP_B, 53)
    game.own(XFORM, XFORM_ENTRY)
    game.poke(addresses.ENTITY.MAX_HP, "H", 100)
    game.set_health(100)
    assert game.charge(**kwargs)  # type: ignore[arg-type]
    game.frame()


def start(game: Game, slot: int) -> None:
    """The move player takes own move `slot` in the next AI frame, as for the script's enter."""
    assert game.lib.mhfu_em_play(ENT, slot, 1)
    game.frame()


def charged(game: Game, **kwargs: object) -> None:
    """Armed and charged: one charge-up that fills the gauge, then the transform."""
    charge_armed(game, **kwargs)
    start(game, UP_A)
    game.until(lambda: game.chg().charged == 1)
    game.calls()


def test_charge_answers_for_nobody_before_the_first_ai_step(game: Game) -> None:
    game.own(UP_A, 46)
    assert game.charge() == 1 and game.chg().armed == 1
    assert [game.ask(index) for index in range(8)] == [0] * 8 and game.chg().asked == 0
    game.frame()
    assert game.chg().armed == 1 and game.ask(CHARGED_Q) == 0 and game.chg().asked == 1


def test_a_charge_up_raises_the_gauge_by_hp_and_starts_the_cooldown(game: Game) -> None:
    ups = {UP_A: (20, 15, 10, 5), UP_B: (40, 30, 25, 5)}
    for health, gain in (
        (100, 20),
        (95, 20),
        (94, 15),
        (75, 15),
        (74, 10),
        (40, 10),
        (39, 5),
        (1, 5),
    ):
        game.lib.mhfu_em_host_quest()
        game.lib.mhfu_em_init()
        game.lib.mhfu_em_host_spawn(ENT)
        charge_armed(game, ups=ups)
        game.set_health(health)
        game.frame()  # a hit, which the gauge's chip (0) does not mind
        start(game, UP_A)
        status = game.chg()
        assert (status.gauge, status.cooldown, status.up_starts) == (gain, 420, 1), health
        assert (game.ask(COOLDOWN_Q), game.ask(CHARGED_Q)) == (1, 0)


def test_the_cooldown_runs_down_every_ai_frame(game: Game) -> None:
    charge_armed(game, ups={UP_A: (10, 10, 10, 10)}, up=5)
    assert game.ask(COOLDOWN_Q) == 0
    start(game, UP_A)
    seen = []
    for _ in range(6):
        seen.append((game.chg().cooldown, game.ask(COOLDOWN_Q)))
        game.frame()
    assert seen == [(5, 1), (4, 1), (3, 1), (2, 1), (1, 1), (0, 0)]


def test_a_full_gauge_plays_the_transform_after_the_charge_up(game: Game) -> None:
    charge_armed(game)
    start(game, UP_A)
    assert game.chg().gauge == 100 and game.lib.mhfu_em_playing() == UP_A
    seen = []
    for _ in range(40):
        game.frame()
        seen += game.calls()
        if game.chg().charged:
            break
    played = [call[2] for call in seen if call[0] == "X"]
    assert played[:1] == [46]  # the transform waited for the up to end
    status = game.chg()
    assert (status.charged, status.gauge, status.durability, status.transforms) == (1, 100, 100, 1)
    assert (game.ask(CHARGED_Q), game.ask(COOLDOWN_Q)) == (1, 1)
    seen = []
    for _ in range(30):
        game.frame()
        seen += game.calls()
    assert [call[2] for call in seen if call[0] == "X"] == [XFORM_ENTRY]  # asked once, and played
    assert game.chg().transforms == 1 and game.lib.mhfu_em_playing() == -1


def test_the_transform_waits_for_the_chain_of_the_move_before(game: Game) -> None:
    charge_armed(game)
    game.own(UP_A, 46, after=UP_B)
    start(game, UP_A)
    game.calls()
    seen = []
    for _ in range(80):
        game.frame()
        seen += game.calls()
    assert [call[2] for call in seen if call[0] == "X"] == [
        46,
        53,
        XFORM_ENTRY,
    ]  # the chain, then ours
    assert game.chg().charged == 1


def test_no_transform_slot_never_plays_one(game: Game) -> None:
    charge_armed(game, transform=0xFF)
    start(game, UP_A)
    seen = []
    for _ in range(40):
        game.frame()
        seen += game.calls()
    assert (game.chg().gauge, game.chg().charged) == (100, 0)
    assert XFORM_ENTRY not in [call[2] for call in seen if call[0] == "X"]


def test_hits_wear_the_gauge_then_the_durability(game: Game) -> None:
    charge_armed(game, ups={UP_A: (50, 50, 50, 50)}, chip_gauge=8, chip_durability=40)
    start(game, UP_A)
    assert game.chg().gauge == 50
    game.set_health(90)
    game.frame()
    assert (game.chg().gauge, game.chg().hits) == (42, 1)
    game.set_health(95)  # healing is no hit
    game.frame()
    game.frame()
    assert (game.chg().gauge, game.chg().hits) == (42, 1)
    game.set_health(60)  # several hits in one AI frame count once
    game.frame()
    assert (game.chg().gauge, game.chg().hits) == (34, 2)


def test_a_charged_monster_is_discharged_by_hits(game: Game) -> None:
    charged(game, chip_gauge=8, chip_durability=40, out=700)
    assert game.chg().durability == 100
    for left, health in ((60, 90), (20, 80)):
        game.set_health(health)
        game.frame()
        status = game.chg()
        assert (status.charged, status.durability, status.gauge) == (1, left, 100)
    game.set_health(70)
    game.frame()
    status = game.chg()
    assert (status.charged, status.gauge, status.durability, status.cooldown) == (0, 0, 0, 700)
    assert (status.discharges, status.hits) == (1, 3)
    assert (game.ask(CHARGED_Q), game.ask(COOLDOWN_Q)) == (0, 1)
    game.frames(700)
    assert game.ask(COOLDOWN_Q) == 0


def test_the_charge_picks_the_damage_grid_over_the_species(game: Game) -> None:
    def shown(species_wrote: int) -> int:
        game.poke(addresses.ENTITY.HITZONE_STATE, "b", species_wrote)
        game.lib.mhfu_em_host_brain(ENT)
        return int(game.peek(addresses.ENTITY.HITZONE_STATE, "b")[0])

    charge_armed(game, grid=1)
    assert (shown(0), shown(1)) == (0, 0)  # enraged, not charged
    start(game, UP_A)
    game.until(lambda: game.chg().charged == 1)
    assert (shown(0), shown(1)) == (1, 1)
    assert game.charge() and (shown(0), shown(1)) == (0, 1)  # the species' own choice again


def test_the_cooldown_stands_while_charged(game: Game) -> None:
    charged(game, up=500)
    cooldown = game.chg().cooldown
    game.frames(25)
    assert game.chg().cooldown == cooldown and game.ask(COOLDOWN_Q) == 1


def test_a_discharge_pair_discharges_a_charged_monster_at_once(game: Game) -> None:
    charged(game, pairs=((11, 0), (11, 1)))
    game.run_frame((2, 10))
    assert game.chg().charged == 1
    game.run_frame((11, 1))
    status = game.chg()
    assert (status.charged, status.gauge, status.cooldown, status.discharges) == (0, 0, 900, 1)
    assert game.ask(CHARGED_Q) == 0


def test_the_transform_is_refused_in_a_discharge_pair(game: Game) -> None:
    charge_armed(game, pairs=((11, 0),))
    start(game, UP_A)
    game.pair = (11, 0)  # the knockout: it ends the move, the helper must not transform
    seen = []
    for _ in range(40):
        game.frame()
        seen += game.calls()
    assert game.chg().charged == 0 and XFORM_ENTRY not in [
        call[2] for call in seen if call[0] == "X"
    ]
    game.pair = (1, 3)
    game.until(lambda: game.chg().charged == 1, 10)


def test_the_state_stays_across_an_area_change(game: Game) -> None:
    charged(game, chip_durability=30)
    game.set_health(95)
    game.frame()
    before = game.chg()
    for section, pair in ((0x0102, (2, 10)), (0x0103, (1, 3)), (0x0104, (2, 11))):
        game.poke(
            addresses.ENTITY.SECTION, "H", section
        )  # the monster moves to the player's next area
        game.run_frame(pair)
        game.frames(3)
        status = game.chg()
        assert (status.charged, status.durability, status.gauge) == (1, before.durability, 100)
        assert (game.ask(CHARGED_Q), game.ask(COOLDOWN_Q)) == (1, 1 if status.cooldown else 0)


def test_a_new_monster_starts_afresh_and_keeps_the_settings(game: Game) -> None:
    charged(game)
    game.lib.mhfu_em_host_spawn(ENT2)
    status = game.chg()
    assert (status.armed, status.charged, status.gauge, status.up_starts, status.transforms) == (
        1,
        0,
        0,
        0,
        0,
    )
    assert game.ask(CHARGED_Q) == 0 and game.ask(CHARGED_Q, ENT2) == 0  # nobody owns it yet
    struct.pack_into("<HH", game.mem, ENT2 - BASE + addresses.ENTITY.HP, 100, 0)
    game.lib.mhfu_em_host_frame(ENT2)
    assert game.chg().armed == 1 and game.chg().charged == 0


def test_only_the_boards_monster_is_tracked_and_answered(game: Game) -> None:
    charged(game, chip_durability=10)
    struct.pack_into("<H", game.mem, ENT2 - BASE + addresses.ENTITY.HP, 100)
    game.lib.mhfu_em_host_frame(ENT2)
    struct.pack_into("<H", game.mem, ENT2 - BASE + addresses.ENTITY.HP, 10)
    game.lib.mhfu_em_host_frame(ENT2)
    assert (game.chg().hits, game.chg().durability) == (0, 100)
    assert (game.ask(CHARGED_Q), game.ask(CHARGED_Q, ENT2), game.ask(COOLDOWN_Q, ENT2)) == (1, 0, 0)


def test_the_query_answers_nothing_but_the_two(game: Game) -> None:
    charged(game, chip_durability=10)
    assert [game.ask(index) for index in range(12)] == [1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]


def test_the_charge_ends_with_none_a_clear_or_the_quest(game: Game) -> None:
    for end in (
        lambda: game.lib.mhfu_em_charge(None),
        game.lib.mhfu_em_clear,
        game.lib.mhfu_em_host_quest,
    ):
        game.lib.mhfu_em_host_quest()
        charged(game)
        assert game.ask(CHARGED_Q) == 1
        end()
        status = game.chg()
        assert (status.armed, status.charged, status.gauge) == (0, 0, 0)
        assert game.ask(CHARGED_Q) == 0 and game.ask(COOLDOWN_Q) == 0
        game.set_health(10)
        game.frames(2)
        assert game.chg().hits == 0  # nothing counts


def test_arming_again_with_the_same_settings_keeps_the_state(game: Game) -> None:
    charged(game)
    assert game.charge() == 1
    assert (game.chg().charged, game.chg().transforms) == (1, 1)
    assert game.charge(chip_gauge=1) == 1  # other settings start afresh
    game.frame()
    assert (game.chg().charged, game.chg().armed) == (0, 1)


def test_a_refused_setting_arms_nothing_and_leaves_the_armed_ones(game: Game) -> None:
    slots = addresses.EM_MOVES.MOVES.count or 0
    assert game.charge(transform=slots) == 0 and game.charge(ups={slots: (1, 1, 1, 1)}) == 0
    assert game.charge(ups={0: (1, 1, 1, 101)}) == 0 and game.charge(chip_gauge=-1) == 0
    assert game.charge(chip_durability=101) == 0
    assert game.chg().armed == 0
    charge_armed(game)
    assert game.charge(chip_gauge=-1) == 0 and game.chg().armed == 1


def test_a_transform_started_from_anywhere_charges(game: Game) -> None:
    charge_armed(game)
    start(game, XFORM)  # the script, a rule or Lua plays it with the gauge low
    status = game.chg()
    assert (status.charged, status.gauge, status.durability, status.transforms) == (1, 100, 100, 1)


def test_a_charge_up_a_rule_or_the_script_plays_counts(game: Game) -> None:
    charge_armed(game, ups={UP_A: (30, 30, 30, 30), UP_B: (5, 5, 5, 5)})
    game.rule(0, from_mask=1 << 1, min_frames=2, play_move=UP_B + 1, count=1)
    game.frames(3)
    assert game.chg().gauge == 5
    game.until(lambda: game.lib.mhfu_em_playing() == -1, 40)
    script_enters(game, UP_A)
    script_frame(game)
    assert (game.chg().gauge, game.chg().up_starts) == (35, 2)


def test_a_charged_monster_gains_nothing_from_a_charge_up(game: Game) -> None:
    charged(game)
    cooldown = game.chg().cooldown
    start(game, UP_A)
    status = game.chg()
    assert (status.up_starts, status.cooldown) == (1, cooldown)


def test_a_dead_monster_does_not_transform(game: Game) -> None:
    charge_armed(game)
    start(game, UP_A)
    game.set_health(0)
    game.frames(40)
    assert (game.chg().charged, game.chg().gauge) == (0, 100)


def test_the_transform_waits_for_the_tail_cut(game: Game) -> None:
    charge_armed(game)
    start(game, UP_A)
    game.until(lambda: game.lib.mhfu_em_playing() == -1, 40)
    cut(game)  # em75's tail cut, the drop to come
    seen = []
    for _ in range(3):
        game.frame()
        seen += game.calls()
    assert game.chg().charged == 0 and XFORM_ENTRY not in [
        call[2] for call in seen if call[0] == "X"
    ]
    drop(game)
    game.until(lambda: game.chg().charged == 1, 20)


def test_the_numbers_copied_vtable_is_a_big_monsters(game: Game) -> None:
    copy, band = 0x09F00004, int(addresses.VTABLE_BAND)  # noaddr
    game.lib.host_own(1, copy)
    assert game.lib.mhfu_em_host_in_band(copy) and game.lib.mhfu_em_host_in_band(band)
    assert not game.lib.mhfu_em_host_in_band(copy + 4)
    assert not game.lib.mhfu_em_host_in_band(int(addresses.VTABLE_BAND_END))


def test_a_species_left_unwrapped_is_told_once(game: Game) -> None:
    told = [game.lib.mhfu_em_host_first_skip(species) for species in (70, 71, 70, 71, 6, 38)]
    assert told == [1, 1, 0, 0, 1, 1]
