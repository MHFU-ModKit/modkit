# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A move the framework's move player runs on a live big monster (`framework/include/mhfu/move.h`),
and what came of it: each body part's clip, each attack's spawn, the hunter's HP writes against
the clip's phase, and the pairs the monster went through after.

    with Rig.attach() as rig:
        r = play(rig.session, Move(46, attacks=(Attack(6, 56, 90),)))
        r.parts[0].played, r.spawns[0].spawned, r.hits

It asks through the debug bridge (`cli_bridge.lua`, CMD 4), so the game needs the framework,
the bridge and a monster whose vtable em_vhook wrapped: a cold boot (`clips.ride`). `watch`
follows a move something else starts, a port's own move from Lua or a rule among them;
`play_own` asks the riding port for one of its own moves by name.
"""

from __future__ import annotations

import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from .. import addresses, steering
from ..entries import entry_clip
from ..views import View, f32, f32s, ptr, ptrs, s16, u8, u8s, u16, u32, u32s
from .clips import Pack, bridge, monster
from .session import Session
from .shell_anim import STALLED, Bridge, Opcode

NO_PAIR = 0xFF
DONE = 4
"""MOVE_STATE.STATE once the move is over."""
NEVER = 0xFFFF_FFFF
WORDS = {
    "clip": "clip done",
    "back": "back pair",
    "pair": "pair changed",
    "refused": "carrier refused",
    "lost": "clip lost",
    "wall": "a wall ahead",
    "stuck": "a class-2 wall: stuck",
    "reaction": "a reaction's move",
}
"""How a MOVE_END name reads, where its name alone does not say it."""
ENDS: dict[int, str] = {
    addresses.MOVE_END.number(name): WORDS.get(name, name) for name in addresses.MOVE_END.names
}
"""MOVE_STATE.END in words."""
TURNS = ("still", "hunter", "away", "fixed", "aim")
"""STEER_PARAMS.TURN by name."""
FULL_TURN = 0x10000
"""ENTITY.YAW units in a turn."""
SPEED = 2.0
"""Clip frames a forced clip's cursor moves per AI frame (CLIP_BLOCK.SPEED)."""
POLL = 0.2
OWN, FORCE = 1, 2
"""CLI_BRIDGE.ARG bits with CMD 4: play the riding port's own move CLI_BRIDGE.NAME instead of
MOVE, past the monster's notice."""
WRAP = 1 << 32
"""The emulated clock a log line carries is cut to 32 bits."""

Pair = tuple[int, int]


@dataclass(frozen=True)
class Attack:
    """Attack record `id` spawned at clip frame `frame`, its node ended at clip frame `end`;
    without `end` the node lives as long as its record says."""

    id: int
    frame: int
    end: int | None = None


@dataclass(frozen=True)
class Move:
    """What `mhfu_move_t` holds: an entry, its attacks, the carrier
    pair it rides, the pair entered at the end (None: the carrier hands off itself). The
    default carrier (0,2) is em75's alert hub: one dispatch, then the brain once the clip ends;
    (0,1) is not entered as itself when ENTITY+0x4B9 is set (the translator makes it (0,2))."""

    entry: int
    attacks: tuple[Attack, ...] = ()
    carrier: Pair = (0, 2)
    back: tuple[int, int, int] | None = None
    length: int = 0
    skip: bool = False
    part: int = 0
    spawner: int = 0
    host_attacks: bool = False
    """Keep the host entry's own attacks and effects (MONSTER_VTABLE.ANIM_EVENTS)."""
    force: bool = False
    """Start while the monster's notice runs instead of waiting for combat (MOVE.FORCE)."""
    start: int = 0
    """Clip frame the clip starts at, every part (MOVE.START); 0: the row's own, frame 0 on em75."""
    stop: int = 0
    """Clip frame `part`'s cursor ends the move at, whatever the blend and the rate (MOVE.STOP);
    0: none."""
    aim_out: int = 0
    """AI frames (MOVE.AIM_OUT): a hand-over in place spreads the angle still to turn to the target
    over the successor's first that many AI frames; 0: none."""

    @classmethod
    def unpack(cls, raw: bytes) -> Move:
        """struct MOVE, as the move player holds it."""
        fields = addresses.MOVE
        entry, length = struct.unpack_from("<HH", raw, fields.ENTRY)
        carrier_main, carrier_sub, branch_main, branch_sub, bmode = struct.unpack_from(
            "<BBBBB", raw, fields.CARRIER_MAIN
        )
        skip, part, attack_count = struct.unpack_from("<BBB", raw, fields.SKIP)
        assert addresses.MOVE_ATTACK.size
        attacks = []
        for index in range(min(attack_count, addresses.MOVE.ATTACKS.count or 0)):
            offset = fields.ATTACKS + index * addresses.MOVE_ATTACK.size
            frame, id_ = struct.unpack_from("<HH", raw, offset + addresses.MOVE_ATTACK.FRAME)
            (end,) = struct.unpack_from("<H", raw, offset + addresses.MOVE_ATTACK.END)
            attacks.append(Attack(id_, frame, end or None))
        (spawner,) = struct.unpack_from("<I", raw, fields.SPAWNER)
        start, stop = struct.unpack_from("<HH", raw, fields.START)
        return cls(
            entry,
            tuple(attacks),
            (carrier_main, carrier_sub),
            None if branch_main == NO_PAIR else (branch_main, branch_sub, bmode),
            length,
            bool(skip),
            part,
            spawner,
            bool(raw[fields.HOST_ATTACKS]),
            bool(raw[fields.FORCE]),
            start,
            stop,
            raw[fields.AIM_OUT],
        )

    def pack(self) -> bytes:
        """struct MOVE."""
        fields = addresses.MOVE
        most = addresses.MOVE.ATTACKS.count or 0
        if len(self.attacks) > most:
            raise ValueError(f"at most {most} attacks")
        assert addresses.MOVE.size and addresses.MOVE_ATTACK.size
        out = bytearray(addresses.MOVE.size)
        back = self.back or (NO_PAIR, 0, 0)
        struct.pack_into("<HH", out, fields.ENTRY, self.entry, self.length)
        struct.pack_into("<BBBBB", out, fields.CARRIER_MAIN, *self.carrier, *back)
        struct.pack_into("<BBB", out, fields.SKIP, int(self.skip), self.part, len(self.attacks))
        for index, atk in enumerate(self.attacks):
            offset = fields.ATTACKS + index * addresses.MOVE_ATTACK.size
            struct.pack_into("<HH", out, offset + addresses.MOVE_ATTACK.FRAME, atk.frame, atk.id)
            struct.pack_into("<H", out, offset + addresses.MOVE_ATTACK.END, atk.end or 0)
        struct.pack_into("<I", out, fields.SPAWNER, self.spawner)
        struct.pack_into("<BB", out, fields.HOST_ATTACKS, int(self.host_attacks), int(self.force))
        struct.pack_into("<HH", out, fields.START, self.start, self.stop)
        struct.pack_into("<B", out, fields.AIM_OUT, self.aim_out)
        return bytes(out)


@dataclass(frozen=True)
class Lunge:
    """`mhfu_steer_lunge_t`: over the clip frames `window` (lo, hi] the monster travels
    `base + range * min((d - near) / span, 1)` units along the bearing to its target, nothing
    while the target's distance `d` at the move's first playing frame is under `near`; `near`,
    `span`, `base` and `range` are scaled by the monster's size."""

    window: tuple[int, int]
    near: float
    span: float
    base: float
    range: float

    def pack(self) -> bytes:
        """struct STEER_LUNGE."""
        fields = addresses.STEER_LUNGE
        assert fields.size
        out = bytearray(fields.size)
        struct.pack_into("<HH", out, fields.LO, *self.window)
        struct.pack_into("<ffff", out, fields.NEAR, self.near, self.span, self.base, self.range)
        return bytes(out)

    @classmethod
    def unpack(cls, raw: bytes) -> Lunge | None:
        """struct STEER_LUNGE; None where it has no window (its HI is 0)."""
        fields = addresses.STEER_LUNGE
        low, high = struct.unpack_from("<HH", raw, fields.LO)
        near, span, base, rng = struct.unpack_from("<ffff", raw, fields.NEAR)
        return cls((low, high), near, span, base, rng) if high else None


@dataclass(frozen=True)
class Steer:
    """What `mhfu_steer_spec_t` holds: the clip's turn curve (`curve`, YAW every 2 clip frames:
    a port's turns module, `turns_of`), a turn mode on top, whether a wall ends the move, a
    class-2 one into `stuck`, and the move's own travel: `travel`, the monster's (x, z) every
    `steering.STEP` clip frames from the move's start, a `lunge` toward the target, and its code
    turn: `code_turn`, the entity's own yaw every `steering.STEP` clip frames, cumulative (turn
    "aim" scales it to the angle to the target)."""

    curve: tuple[int, ...] = ()
    turn: str = "still"
    rate: int = 64
    """YAW units an AI frame at clip speed 1 toward or away from the target (the move player
    multiplies it by the clip's speed / 2)."""
    total: float = 0.0
    """Degrees "fixed" turns over `frames`, or across `window`, the way YAW grows."""
    frames: int = 1
    walls: bool = False
    dir: float = 0.0
    """Degrees of the travel against YAW: which wall sectors count as ahead."""
    stuck: tuple[int, int, int] = (0, 6, 1)
    window: tuple[int, int] = (0, 0)
    """Clip frames [from, to) the target and away turns apply in, a fixed turn spreads across;
    0, 0 the whole move."""
    travel: tuple[steering.Point, ...] = ()
    lunge: Lunge | None = None
    code_turn: tuple[int, ...] = ()

    def pack(self) -> bytes:
        """struct STEER_SPEC."""
        fields, params = addresses.STEER_SPEC, addresses.STEER_PARAMS
        most = addresses.STEER_SPEC.KEYS.count or 0
        if len(self.curve) > most:
            raise ValueError(f"at most {most} curve keys")
        assert fields.size and addresses.TRAVEL_SAMPLE.size
        out = bytearray(fields.size)
        total = round(self.total * FULL_TURN / 360)
        struct.pack_into(
            "<BBH", out, fields.STEER + params.TURN, TURNS.index(self.turn), self.walls, self.rate
        )
        struct.pack_into(
            "<iHH", out, fields.STEER + params.TOTAL, total, self.frames, _yaw(self.dir)
        )
        struct.pack_into("<HH", out, fields.STEER + params.WIN_FROM, *self.window)
        struct.pack_into("<HBBB", out, fields.KEY_COUNT, len(self.curve), *self.stuck)
        struct.pack_into(
            f"<{len(self.curve)}H",
            out,
            fields.KEYS,
            *(key_index & 0xFFFF for key_index in self.curve),
        )
        held = steering.samples(self.travel)
        struct.pack_into("<H", out, fields.SAMPLE_COUNT, len(held))
        for index, point in enumerate(held):
            struct.pack_into(
                "<hh", out, fields.SAMPLES + index * addresses.TRAVEL_SAMPLE.size, *point
            )
        if self.lunge:
            raw = self.lunge.pack()
            out[fields.LUNGE : fields.LUNGE + len(raw)] = raw
        turns = steering.turn_values(self.code_turn)
        struct.pack_into("<H", out, fields.TURN_COUNT, len(turns))
        struct.pack_into(f"<{len(turns)}h", out, fields.TURNS, *turns)
        return bytes(out)

    @classmethod
    def unpack(cls, raw: bytes) -> Steer:
        """struct STEER_SPEC; `dir` comes back in [0, 360)."""
        fields, params = addresses.STEER_SPEC, addresses.STEER_PARAMS
        assert addresses.TRAVEL_SAMPLE.size
        turn, walls, rate = struct.unpack_from("<BBH", raw, fields.STEER + params.TURN)
        total, frames, dir_ = struct.unpack_from("<iHH", raw, fields.STEER + params.TOTAL)
        window = struct.unpack_from("<HH", raw, fields.STEER + params.WIN_FROM)
        key_count, *stuck = struct.unpack_from("<HBBB", raw, fields.KEY_COUNT)
        (count,) = struct.unpack_from("<H", raw, fields.SAMPLE_COUNT)
        (turn_count,) = struct.unpack_from("<H", raw, fields.TURN_COUNT)
        held = [
            struct.unpack_from("<hh", raw, fields.SAMPLES + index * addresses.TRAVEL_SAMPLE.size)
            for index in range(min(count, steering.MOST))
        ]
        return cls(
            struct.unpack_from(f"<{key_count}H", raw, fields.KEYS),
            TURNS[turn],
            rate,
            total * 360 / FULL_TURN,
            frames,
            bool(walls),
            dir_ * 360 / FULL_TURN,
            (stuck[0], stuck[1], stuck[2]),
            (window[0], window[1]),
            steering.path_of(held),
            Lunge.unpack(raw[fields.LUNGE : fields.LUNGE + (addresses.STEER_LUNGE.size or 0)]),
            struct.unpack_from(f"<{min(turn_count, steering.MOST_TURNS)}h", raw, fields.TURNS),
        )


def _yaw(degrees: float) -> int:
    return round(degrees * FULL_TURN / 360) & 0xFFFF


def turns_of(module: str) -> dict[int, tuple[int, ...]]:
    """Entry -> its turn curve, from a clips module's text (`mhfu-port build` writes it)."""
    return {
        int(entry): tuple(
            int(hex_text[offset : offset + 4], 16) for offset in range(0, len(hex_text), 4)
        )
        for entry, hex_text in re.findall(r'\[(\d+)\] = "([0-9a-f]*)"', module)
    }


NO_STEER = Steer()
"""No turn, no walls."""


class SteerState(View):
    """The move player's steering (struct STEER_STATE) in its block."""

    struct = addresses.STEER_STATE
    yaw_base = u16(addresses.STEER_STATE.BASE)
    wall = u8(addresses.STEER_STATE.WALL)
    yaw0 = u16(addresses.STEER_STATE.YAW0)
    yaw = u16(addresses.STEER_STATE.YAW)
    lunge_x = f32(addresses.STEER_STATE.LUNGE_X)
    lunge_z = f32(addresses.STEER_STATE.LUNGE_Z)
    keep = u8(addresses.STEER_STATE.KEEP)
    blend = u16(addresses.STEER_STATE.BLEND)
    ramp = s16(addresses.STEER_STATE.RAMP)
    turn_scale = f32(addresses.STEER_STATE.TURN_SCALE)
    out_total = s16(addresses.STEER_STATE.OUT_TOTAL)
    out_frames = u16(addresses.STEER_STATE.OUT_FRAMES)


class MoveState(View):
    """The move player's block (struct MOVE_STATE)."""

    struct = addresses.MOVE_STATE
    magic = u32(addresses.MOVE_STATE.MAGIC)
    started = u32(addresses.MOVE_STATE.STARTED)
    pending = u32(addresses.MOVE_STATE.PENDING)
    state = u8(addresses.MOVE_STATE.STATE)
    end = u8(addresses.MOVE_STATE.END)
    entity = ptr(addresses.MOVE_STATE.ENTITY)
    frames = u32(addresses.MOVE_STATE.FRAMES)
    skipped = u32(addresses.MOVE_STATE.SKIPPED)
    end_pair = u16(addresses.MOVE_STATE.END_PAIR)
    end_frame = u32(addresses.MOVE_STATE.END_FRAME)
    node = ptrs(addresses.MOVE_STATE.NODE)
    clip_end = f32s(addresses.MOVE_STATE.CLIP_END)
    peak = f32s(addresses.MOVE_STATE.PEAK)
    spawn_frame = u32s(addresses.MOVE_STATE.SPAWN_FRAME)
    spawn_cursor = f32s(addresses.MOVE_STATE.SPAWN_CURSOR)
    spawn_node = ptrs(addresses.MOVE_STATE.SPAWN_NODE)
    ended_frame = u32s(addresses.MOVE_STATE.ENDED_FRAME)
    ended_state = u8s(addresses.MOVE_STATE.ENDED_STATE)


@dataclass(frozen=True)
class Part:
    part: int
    asked: tuple[int, int]
    """(stream, slot) the entry names for this part."""
    held: tuple[tuple[int, int], ...]
    """Every (stream, slot) holding the clip the dispatch put in."""
    end: float
    peak: float

    @property
    def played(self) -> bool:
        """It played the entry's clip to its last frame."""
        return self.asked in self.held and self.peak >= self.end - SPEED


@dataclass(frozen=True)
class Spawn:
    id: int
    frame: int
    """The clip frame it was asked for."""
    spawned: int | None
    """AI frame after the dispatch; None if it never spawned."""
    cursor: float
    node: int
    """The attack node; 0 when the spawner refused (out of section)."""
    end: int | None = None
    """The clip frame it was to be ended at."""
    ended: int | None = None
    """AI frame the move ended it; None if it did not."""
    ended_state: int = 0
    """ATTACK_NODE.STATE then: 1 or 2 ended by the move, 0 it had ended itself, 0xFF gone."""


@dataclass(frozen=True)
class HpWrite:
    """A CPU write to the hunter's HP: what it read just before, the timing part's cursor and
    the move's AI frame (MOVE_STATE.FRAMES) then."""

    time: float
    """Seconds after the ask, emulated."""
    pc: int
    ra: int
    health: int
    phase: float
    pair: Pair
    frame: int


@dataclass(frozen=True)
class Played:
    move: Move
    end: int
    """MOVE_STATE.END."""
    end_pair: Pair
    frames: int
    """AI frames from the dispatch to the end."""
    skipped: int
    parts: tuple[Part, ...]
    spawns: tuple[Spawn, ...]
    hits: tuple[HpWrite, ...]
    pairs: tuple[tuple[float, Pair], ...]
    """Each pair the monster entered, emulated seconds after the ask, at the poll's grain."""
    end_time: float
    hp_after: int
    """The hunter's HP once the watch was over."""
    start: int
    """The emulated clock at the ask, in microseconds cut to 32 bits: the zero of every `time`."""
    steer: Steer = NO_STEER
    yaw0: int = 0
    """The entity's own yaw (BASE) on the move's first playing frame."""
    yaw: int = 0
    """YAW as the move's last step left it."""

    @property
    def reason(self) -> str:
        return ENDS.get(self.end, f"end {self.end}")

    def damage(self) -> list[tuple[HpWrite, int]]:
        """HP writes that lowered it, with the drop: each write's reading against the next
        one's, the last against `hp_after`. Only right while nothing but the CPU writes HP."""
        after = [hit.health for hit in self.hits[1:]] + [self.hp_after]
        return [
            (hit, hit.health - nxt)
            for hit, nxt in zip(self.hits, after, strict=False)
            if hit.health > nxt
        ]


def _pair(word: int) -> Pair:
    return word >> 8, word & 0xFF


def _usec(session: Session) -> int:
    return session.client.evaluate("usec")


def _parse(message: str | None, start: int, part: int = 0) -> HpWrite | None:
    """A `_hp_format` line; `part`'s cursor is the phase."""
    try:
        usec, pc, ra, *phases, health, pair, frame = (
            int(field, 16) for field in (message or "").split()
        )
        phase = phases[part]
    except (ValueError, IndexError):
        return None
    (cursor,) = struct.unpack("<f", struct.pack("<I", phase & 0xFFFF_FFFF))
    # the logged pair is the u16 at MAIN_STATE: main in the low byte
    seconds = ((usec - start) % WRAP) / 1e6
    return HpWrite(seconds, pc, ra, health, cursor, (pair & 0xFF, pair >> 8), frame)


def block(session: Session) -> MoveState:
    """The move player's block, as cli_bridge.lua published it."""
    block_address = session.mem.u32(addresses.CLI_BRIDGE_BLOCK + addresses.CLI_BRIDGE.MOVE_STATE)
    if not block_address:
        raise ConnectionError("no move player: cli_bridge.lua has not published its block")
    return MoveState(session.mem, block_address)


def ask(
    session: Session, move: Move, slot: int, link: Bridge, state: MoveState, steer: Steer = NO_STEER
) -> None:
    """Write `move` into the bridge and `steer` into the block, and have it played on `slot`'s
    monster."""
    before = state.started
    session.mem.write(
        state.base + addresses.MOVE_STATE.STEER + addresses.STEER_STATE.NEXT, steer.pack()
    )
    session.mem.write(addresses.CLI_BRIDGE_BLOCK + addresses.CLI_BRIDGE.MOVE, move.pack())
    if not link.request(session, Opcode.MOVE, slot)[1]:
        raise TimeoutError("no ack: the game is paused or cli_bridge.lua is not loaded")
    if not state.pending and state.started == before:
        raise RuntimeError("move refused: no big monster vtable is wrapped (em_vhook)")


class Stale(LookupError):
    """The port's moves module is not the build asked for: the game has not re-run the module
    sent, or could not compile it (framework.log says which)."""


STALE = 2
"""CLI_BRIDGE.RESULT for a moves module of another build."""
RELOAD_WAIT = 10.0
"""Seconds a module just written takes at most to reach the port: lua_host's 2 Hz scan, its
compile and the relink on the next tick."""


def play_own(
    session: Session,
    name: str,
    slot: int | None = None,
    force: bool = False,
    build: int = 0,
    wait: float = RELOAD_WAIT,
) -> bool:
    """Ask the port riding `slot`'s monster (else the first big monster's) to play its own move
    `name` (`mhfu_port`'s `port:move`, through the bridge); `force` plays it while the monster's
    notice runs instead of waiting for combat; `build` (not 0, `mhfu_port.moves.build_of`) only
    from that moves module, asked again for `wait` seconds until the port runs it, else `Stale`.
    False when no port rides it or it has no such own move; raises like `play` when the bridge
    does not answer."""
    try:
        slot_index, _ = monster(session, slot)
    except LookupError:
        return False
    raw = name.encode("utf-8")
    size = addresses.CLI_BRIDGE.NAME.count or 0
    if not raw or len(raw) >= size or b"\0" in raw:
        return False
    link = bridge(session)
    session.mem.write(
        addresses.CLI_BRIDGE_BLOCK + addresses.CLI_BRIDGE.NAME, raw.ljust(size, b"\0")
    )
    until = time.monotonic() + wait
    while True:
        if not link.request(session, Opcode.MOVE, slot_index, OWN | (FORCE if force else 0), build)[
            1
        ]:
            raise TimeoutError(f"no ack: {STALLED}")
        result = session.mem.u32(addresses.CLI_BRIDGE_BLOCK + addresses.CLI_BRIDGE.RESULT)
        if result != STALE:
            return result == 1
        if time.monotonic() >= until:
            raise Stale(f"the port does not run moves module build {build:08X}: see framework.log")
        time.sleep(0.25)


def play(
    session: Session,
    move: Move,
    *,
    slot: int | None = None,
    after: float = 8.0,
    timeout: float = 30.0,
    link: Bridge | None = None,
    steer: Steer = NO_STEER,
) -> Played:
    """Play `move` on a big monster (`slot`'s, else the first) and watch it to its end and
    `after` seconds more, the hunter's HP writes logged throughout without stopping the game."""
    slot_index, _ = monster(session, slot)
    link = link or bridge(session)
    state = block(session)
    played = watch(
        session,
        lambda: ask(session, move, slot_index, link, state, steer),
        slot=slot,
        after=after,
        timeout=timeout,
    )
    return replace(played, steer=steer)


def watch(
    session: Session,
    start: Callable[[], object],
    *,
    slot: int | None = None,
    after: float = 8.0,
    timeout: float = 30.0,
) -> Played:
    """Call `start`, then follow the next move the move player starts on a big monster (`slot`'s,
    else the first) to its end and `after` seconds more, as `play` does; the move is read back
    from the block."""
    _, big_monster = monster(session, slot)
    pack = Pack.read(session.mem, big_monster.action_table)
    health_address = addresses.PLAYER_ENTITY + addresses.ENTITY.HP
    cells = big_monster.base + addresses.ENTITY.MAIN_STATE
    state = block(session)
    frames = state.base + addresses.MOVE_STATE.FRAMES
    assert addresses.CLIP_BLOCK.size
    pairs: list[tuple[float, Pair]] = []
    raw: list[str | None] = []
    before = state.started
    phase = 0
    with session.client.trace(
        writes=[(health_address, 2)], log_format=_hp_format(big_monster.base, 0, cells, frames)
    ) as trace:
        start_time = _usec(session)

        def note() -> int:
            now = _usec(session)
            pair = (big_monster.main_state, big_monster.sub_state)
            if not pairs or pairs[-1][1] != pair:
                pairs.append((((now - start_time) % WRAP) / 1e6, pair))
            return now

        note()
        start()
        session.wait(
            lambda: state.started != before and not state.pending, timeout, "the move's start"
        )
        move = Move.unpack(
            session.mem.read(state.base + addresses.MOVE_STATE.MOVE, addresses.MOVE.size or 0)
        )
        phase = move.part
        deadline = session.now() + timeout
        while state.state != DONE and session.now() < deadline:
            note()
            session.sleep(POLL)
        end_time = ((note() - start_time) % WRAP) / 1e6
        stop_at = session.now() + after
        while session.now() < stop_at:
            note()
            session.sleep(POLL)
        while True:
            try:
                raw.append(trace.next(0.5).message)
            except TimeoutError:
                break
    hits = tuple(hit for hit in (_parse(row, start_time, phase) for row in raw) if hit is not None)
    parts = tuple(
        Part(index, entry_clip(move.entry, index), pack.holding(node), end, peak)
        for index, (node, end, peak) in enumerate(
            zip(state.node, state.clip_end, state.peak, strict=True)
        )
    )
    spawns = tuple(
        Spawn(
            atk.id,
            atk.frame,
            None if spawn_frame == NEVER else spawn_frame,
            cur,
            node,
            atk.end,
            None if ended == NEVER else ended,
            how,
        )
        for atk, spawn_frame, cur, node, ended, how in zip(
            move.attacks,
            state.spawn_frame,
            state.spawn_cursor,
            state.spawn_node,
            state.ended_frame,
            state.ended_state,
            strict=False,
        )
    )
    sst = SteerState(session.mem, state.base + addresses.MOVE_STATE.STEER)
    return Played(
        move,
        state.end,
        _pair(state.end_pair),
        state.end_frame,
        state.skipped,
        parts,
        spawns,
        hits,
        tuple(pairs),
        end_time,
        session.mem.u16(health_address),
        start_time,
        NO_STEER,
        sst.yaw0,
        sst.yaw,
    )


def _hp_format(ent: int, part: int, cells: int, frames: int) -> str:
    """A HP write's log line: the clock, pc, ra, every part's cursor, HP, the pair, FRAMES."""
    block = addresses.CLIP_BLOCK
    assert block.size
    cursors = " ".join(
        f"{{[{ent + addresses.ENTITY.CLIP_BLOCKS + index * block.size + block.PHASE:#x},4]}}"
        for index in range(addresses.ENTITY.CLIP_BLOCKS.count or 0)
    )
    health_address = addresses.PLAYER_ENTITY + addresses.ENTITY.HP
    return (
        f"{{usec}} {{pc}} {{ra}} {cursors} {{[{health_address:#x},2]}} {{[{cells:#x},2]}} "
        f"{{[{frames:#x},4]}}"
    )


def stop(session: Session, slot: int | None = None) -> bool:
    """End the running move (the bridge's CLEAR, which also ends a hold); False without an ack."""
    slot_index, _ = monster(session, slot)
    return bridge(session).request(session, Opcode.CLEAR, slot_index)[1]
