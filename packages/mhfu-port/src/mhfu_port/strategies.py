# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hypothesis strategies that build valid port manifests and MHP3rd AI scripts, kept small.

Needs the `strategies` extra. A manifest a strategy draws validates and loads back equal from
its TOML; a routine encodes to bytes that decode back to the same tree."""

from collections.abc import Sequence
from operator import itemgetter
from typing import Literal, NamedTuple, get_args

from hypothesis import strategies as st
from mhfu import hitzone, steering
from mhfu.hitbox import ELEMENTS, STATUSES
from mhfu.steering import Hold
from mhfu_ai_script import vars as script_vars

from .behaviour import MAIN_STATES, PARTS, Behaviour
from .brain import p3, p3ops
from .brain.p3ops import CASE, ELSE, ENDS, OPS, Kind, P3Op
from .manifest import (
    BYTE,
    HANDS,
    MAKES,
    MOST_BLEND,
    OWN,
    ROWS,
    SHARED_MESHES,
    TRAIL_HOLDS,
    TURNS,
    UNCOUNTED,
    Attack,
    AttackWindow,
    Blow,
    Brain,
    Build,
    Claim,
    Clip,
    Effect,
    Hitbox,
    HitzoneState,
    Hurtbox,
    Impact,
    Look,
    Manifest,
    Move,
    Part,
    Plays,
    Port,
    ProjectileKind,
    Shot,
    Source,
    Steer,
    Swing,
    Target,
    Trail,
    Turn,
)

__all__ = ["manifests", "p3_brains", "p3_routines"]

_BYTE = st.integers(0, 0xFF)
_NUMBER = st.floats(-1e4, 1e4, allow_nan=False)
_TEXT = st.text(max_size=10)
_NAME = st.from_regex(r"[a-z][a-z0-9_]{0,7}", fullmatch=True)
_ID = st.integers(0, 0xFFFF)
_VEC3 = st.lists(_NUMBER, min_size=3, max_size=3)
_MAIN = st.sampled_from(MAIN_STATES)
_PAIR = st.tuples(_MAIN, _BYTE)
_BONE = st.none() | st.integers(1, 0xFF)
_LOOK, _IMPACT = (st.sampled_from(get_args(names)) for names in (Look, Impact))
_TRAIL = st.builds(
    Trail,
    st.integers(0, SHARED_MESHES - 1),
    every=st.integers(2, 0xFF),
    life=st.integers(0, 2 * TRAIL_HOLDS),
    start=st.integers(0, 3).map(float),
    tint=st.sampled_from(("FFFFFF", "0A8CFF")),
    opacity=st.sampled_from((0.5, 1.0)),
    glow=st.booleans(),
    rides=st.booleans(),
    faces=st.booleans(),
)
_SHOT = st.builds(
    Shot,
    _BYTE,
    st.integers(0, 254),
    _BONE,
    st.integers(-90, 90),
    st.integers(-179, 179),
) | st.builds(Shot, bone=_BONE, look=_LOOK, impact=_IMPACT, trail=st.none() | _TRAIL)
_FLIGHT_FRAMES = st.integers(0, 0x7FFF)
_BLOW = st.builds(
    Blow,
    st.none() | st.sampled_from([*ELEMENTS]),
    st.none() | st.sampled_from([*STATUSES]),
    st.integers(0, 0x7F),
    _BYTE,
    _BYTE,
    st.none() | st.integers(-0x80, 0x7F),
    st.booleans(),
).filter(lambda blow: blow.amount > 0 or blow.status in UNCOUNTED)
_PROJECTILE_KIND = st.builds(
    ProjectileKind,
    st.integers(1, 400).map(float),
    st.integers(-40, 0).map(float),
    st.integers(1, 400).map(float),
    _BYTE,
    st.sampled_from(["hit", "weak"]),
    st.integers(1, 0xFF),
    st.none() | st.lists(st.integers(-200, 200).map(float), min_size=3, max_size=3),
    look=_LOOK,
    impact=_IMPACT,
    life=_FLIGHT_FRAMES,
    height=st.integers(0, 400).map(float),
    hover=st.integers(0, 400).map(float),
    swing_frames=_FLIGHT_FRAMES,
    trail=st.none() | _TRAIL,
    blow=_BLOW,
)
_BREAK = 3


# ---- MHP3rd AI scripts


def _plain_ops() -> list[P3Op]:
    return [
        operation
        for operation in OPS.values()
        if operation.kind is Kind.PLAIN and operation.code not in ENDS
    ]


_PLAIN = _plain_ops()
_BLOCKS = {
    kind: [operation for operation in OPS.values() if operation.kind is kind]
    for kind in Kind
    if kind is not Kind.PLAIN
}


def _args(operation: P3Op) -> st.SearchStrategy[dict[str, int]]:
    return st.fixed_dictionaries({name: _BYTE for name in operation.operands})


@st.composite
def _p3_nodes(draw: st.DrawFn, depth: int, stack: tuple[P3Op, ...]) -> list[p3.Node]:
    """Nodes of one list; `stack` is the blocks the list sits in, innermost last."""
    nodes: list[p3.Node] = []
    leavable = [
        operation
        for operation in dict.fromkeys(stack[:-1])
        if operation.kind is Kind.LOOP
        and sum(other is operation for other in stack) == 1
        and operation is not stack[-1]
    ]
    for _ in range(draw(st.integers(0, 3))):
        kinds = ["plain", *(["block"] if depth else []), *(["leave"] if leavable else [])]
        choice = draw(st.sampled_from(kinds))
        if choice == "plain":
            operation = draw(st.sampled_from(_PLAIN))
            nodes.append(p3.Insn(operation, draw(_args(operation))))
        elif choice == "leave":
            nodes.append(p3.Leave(draw(st.sampled_from(leavable)), _BREAK))
        else:
            nodes.append(draw(_p3_block(depth - 1, stack)))
    return nodes


@st.composite
def _p3_block(draw: st.DrawFn, depth: int, stack: tuple[P3Op, ...]) -> p3.Block:
    operation = draw(st.sampled_from(draw(st.sampled_from(list(_BLOCKS.values())))))
    inner = (*stack, operation)
    head: list[p3.Node] = []
    arms: list[p3.Arm] = []
    if operation.kind in (Kind.IF_ELSE, Kind.LOOP, Kind.BRACKET):
        head = draw(_p3_nodes(depth, inner))
    if operation.kind is Kind.IF_ELSE:
        subs = draw(st.sampled_from([[], [ELSE]]))
    elif operation.kind in (Kind.SWITCH, Kind.RANDOM):
        subs = [CASE] * draw(st.integers(0, 3))
        if operation.kind is Kind.SWITCH:
            subs += draw(st.sampled_from([[], [ELSE]]))
    else:
        subs = []
    for sub in subs:
        value = draw(_BYTE) if sub == CASE else None
        arms.append(p3.Arm(sub, value, draw(_p3_nodes(depth, inner))))
    return p3.Block(operation, draw(_args(operation)), head, arms)


@st.composite
def p3_routines(draw: st.DrawFn, name: str = "base_0", address: int = 0x100) -> p3.Routine:
    """A routine that ends at an end instruction at depth 0, as the game's do."""
    end = p3.Insn(OPS[draw(st.sampled_from(ENDS))], {})
    return p3.Routine(name, address, [*draw(_p3_nodes(2, ())), end])


@st.composite
def p3_brains(draw: st.DrawFn) -> p3.Brain:
    """A species' brain of one to three routines, each in a slot of the base list."""
    routines = {
        f"base_{index}": draw(p3_routines(f"base_{index}", 0x100 * (index + 1)))
        for index in range(draw(st.integers(1, 3)))
    }
    listed = p3.List(p3ops.BASE, 0, list(routines))
    lists: list[p3.List | None] = [listed, *[None] * (len(p3ops.LISTS) - 1)]
    return p3.Brain(draw(st.integers(0, 90)), draw(st.integers(0, 3)), "m0", 0, lists, routines)


# ---- manifests


@st.composite
def _clips(draw: st.DrawFn) -> dict[str, Clip]:
    slots = draw(st.lists(_BYTE, unique=True, max_size=4))
    return {
        f"clip{number}": Clip(
            slot,
            frames=draw(st.none() | st.integers(1, 400)),
            loop=draw(st.none() | st.booleans()),
            impact_frame=draw(st.none() | st.integers(0, 400)),
            turn=draw(st.none() | _NUMBER),
            label=draw(_TEXT),
            labelled_build=draw(st.none() | _TEXT),
        )
        for number, slot in enumerate(slots)
    }


@st.composite
def _attack_windows(draw: st.DrawFn) -> list[AttackWindow]:
    out = []
    for _ in range(draw(st.integers(0, 3))):
        frame = draw(st.integers(0, 300))
        end = draw(st.none() | st.integers(frame + 1, 400))
        out.append(AttackWindow(draw(_ID), frame, end, draw(_TEXT)))
    return out


_SPEED = st.tuples(st.integers(0, 900), st.integers(1, 400))
"""A clip speed: from a frame on, percent."""


@st.composite
def _swing(draw: st.DrawFn, turns: Sequence[Turn]) -> Swing:
    turn = draw(st.sampled_from(turns))
    window = draw(st.tuples(st.integers(0, 90), st.integers(91, 400)))
    return Swing(
        turn,
        draw(st.none() | st.integers(1, 0xFFFF)),
        angle=float(draw(st.integers(-359, 359))) if turn == "fixed" else None,
        window=window if turn in ("fixed", "aim") else None,
        hold=draw(st.sampled_from(get_args(Hold))) if turn in ("hunter", "away") else "turns",
    )


@st.composite
def _steer(draw: st.DrawFn) -> Steer:
    return Steer(
        **vars(draw(_swing(TURNS))),
        walls=draw(st.booleans()),
        dir=draw(_NUMBER),
        extras=draw(st.lists(_swing(MAKES), max_size=2)),
        settles=draw(st.integers(0, 0xF)),
    )


@st.composite
def _near(draw: st.DrawFn) -> steering.Near:
    """Frames any clip of `_clips` has."""
    frames = draw(st.lists(st.integers(1, 3), min_size=1, max_size=3, unique=True).map(sorted))
    ends, once, past = (draw(st.booleans()) for _ in range(3))
    lets_pass = draw(st.integers(0, 0xF))
    return steering.Near(tuple(frames), draw(st.integers(1, 0x7FFF)), ends, once, past, lets_pass)


@st.composite
def _moves(draw: st.DrawFn, clips: Sequence[str]) -> dict[str, Move]:
    """Host pair moves and own moves; each plays a clip, or a raw a1 when the port has none."""
    moves: dict[str, Move] = {}
    claimed: set[int] = set()
    for number in range(draw(st.integers(0, 4))):
        name = f"move{number}"
        own, has_clip = draw(st.booleans()), draw(st.booleans())
        own = own and bool(clips)
        move = Move(
            clip=draw(st.sampled_from(clips)) if clips and has_clip else None,
            latch=draw(st.integers(1, 5)),
            label=draw(_TEXT),
        )
        if move.clip is None:
            move.anim = draw(_BYTE)
        if own:
            move.clip = draw(st.sampled_from(clips))
            move.anim = None
            move.after = draw(st.none() | st.sampled_from(sorted(moves)) if moves else st.none())
            move.attacks = draw(_attack_windows())
            move.steer = draw(_steer())
            move.length = draw(st.none() | st.integers(1, 900))
            move.travel = draw(st.none() | st.lists(st.tuples(_NUMBER, _NUMBER), max_size=3))
            move.code_turn = draw(st.none() | st.lists(st.integers(-0x8000, 0x7FFF), max_size=3))
            move.blend = draw(st.none() | st.integers(-MOST_BLEND, MOST_BLEND))
            move.lead = draw(st.none() | st.tuples(_NUMBER, _NUMBER)) if move.blend else None
            move.speeds = draw(
                st.none() | st.lists(_SPEED, max_size=2, unique_by=itemgetter(0)).map(sorted)
            )
            move.along = draw(st.sampled_from(steering.ALONG))
            move.hand = draw(
                st.none() | st.text("0123456789abcdef", min_size=HANDS, max_size=HANDS)
            )
            move.near = draw(st.none() | _near())
            move.carrier = draw(st.none() | _PAIR)
            move.host_attacks = draw(st.booleans())
        else:
            move.main, move.sub = draw(_MAIN), draw(_BYTE)
            move.allow_unentered = draw(st.booleans())
            main = draw(st.sampled_from(MAIN_STATES))
            if main not in claimed and draw(st.booleans()):
                claimed.add(main)
                move.claim = Claim([main], draw(st.none() | _BYTE))
        moves[name] = move
    return moves


@st.composite
def _parts(draw: st.DrawFn) -> dict[str, Part]:
    indexes = draw(st.lists(st.sampled_from(PARTS), unique=True, max_size=3))
    parts = {}
    for position, index in enumerate(indexes):
        severable = draw(st.booleans())
        gate = draw(st.none() | st.integers(1, 100)) if severable and position == 0 else None
        source = [index] if draw(st.booleans()) else []
        parts[f"part{index}"] = Part(
            index, draw(st.none() | st.sampled_from(ROWS)), severable, draw(_TEXT), gate, source
        )
    return parts


class _Volume(NamedTuple):
    """The fields a hurtbox and a hitbox share."""

    bone: int
    radius: float
    shape: Literal["sphere", "capsule"]
    offset: list[float] | None
    far: list[float] | None
    flags: int
    label: str


@st.composite
def _volume(draw: st.DrawFn) -> _Volume:
    capsule = draw(st.booleans())
    return _Volume(
        draw(st.integers(0, 130)),
        draw(_NUMBER),
        "capsule" if capsule else "sphere",
        draw(st.none() | _VEC3),
        draw(_VEC3) if capsule else None,
        draw(st.integers(0, 0xFFFF)),
        draw(_TEXT),
    )


@st.composite
def _hurtboxes(draw: st.DrawFn) -> list[Hurtbox]:
    out = []
    for _ in range(draw(st.integers(0, 2))):
        volume = draw(_volume())
        part, row = (
            draw(st.none() | st.sampled_from(PARTS)),
            draw(st.none() | st.sampled_from(ROWS)),
        )
        out.append(
            Hurtbox(
                volume.bone,
                volume.radius,
                part,
                row,
                volume.shape,
                volume.offset,
                volume.far,
                volume.flags,
                volume.label,
            )
        )
    return out


@st.composite
def _hitboxes(draw: st.DrawFn) -> list[Hitbox]:
    out = []
    for _ in range(draw(st.integers(0, 2))):
        volume, group = draw(_volume()), draw(st.integers(0, 9))
        out.append(
            Hitbox(
                volume.bone,
                volume.radius,
                group,
                volume.shape,
                volume.offset,
                volume.far,
                volume.flags,
                volume.label,
            )
        )
    return out


@st.composite
def _brain(draw: st.DrawFn, moves: dict[str, Move]) -> Brain:
    own_moves = [name for name, move in moves.items() if move.own]
    one: st.SearchStrategy[Target] = st.just(OWN) | _PAIR
    if own_moves:
        one |= st.sampled_from(own_moves)
    plays: st.SearchStrategy[Plays] = one | st.lists(one, min_size=1, max_size=3)
    keys = st.builds("{},{}".format, _BYTE, _BYTE)
    return Brain(
        draw(st.integers(1, 200)),
        draw(_NAME),
        draw(_NAME),
        draw(st.integers(0, 3)),
        draw(st.none() | st.sampled_from(sorted(script_vars.BYTE))),
        draw(st.dictionaries(keys, plays, max_size=3)),
        draw(st.dictionaries(_NAME, st.booleans(), max_size=2)),
        draw(st.dictionaries(st.integers(0, 99).map(str), st.integers(0, 99), max_size=2)),
        draw(st.booleans()),
        draw(st.booleans()),
        flinch=draw(st.booleans()),
        queries=draw(st.dictionaries(st.integers(0, 7).map(str), st.integers(0, 3), max_size=2)),
        projectiles=draw(st.dictionaries(keys, _SHOT, max_size=2)),
    )


@st.composite
def manifests(draw: st.DrawFn) -> Manifest:
    """A manifest with clips, moves, parts, volumes, damage grids, effects and a brain."""
    clips = draw(_clips())
    moves = draw(_moves(sorted(clips)))
    grid = st.lists(
        st.lists(_BYTE, min_size=hitzone.GRID_COLS, max_size=hitzone.GRID_COLS),
        min_size=len(ROWS),
        max_size=len(ROWS),
    )
    levers = st.none() | st.sampled_from(BYTE)
    return Manifest(
        Port(
            draw(_NAME),
            draw(_BYTE),
            draw(_TEXT),
        ),
        Source(
            draw(_ID),
            geo_override=draw(st.none() | _ID),
            anim_override=draw(st.none() | _ID),
        ),
        Build(
            draw(_NUMBER),
            draw(st.none() | st.integers(0, 90)),
            draw(st.none() | st.integers(0, 9)),
            draw(st.none() | st.lists(_BYTE, max_size=3)),
            draw(st.none() | st.lists(_BYTE, max_size=3)),
        ),
        clips,
        moves,
        draw(_parts()),
        draw(_hurtboxes()),
        draw(st.lists(st.builds(HitzoneState, _NAME, grid, _TEXT), max_size=1)),
        draw(_hitboxes()),
        [
            Attack(number, *draw(st.tuples(levers, levers, levers, levers, levers)), draw(_TEXT))
            for number in draw(st.sets(_ID, max_size=3))
        ],
        [
            Effect(
                draw(st.sampled_from(sorted(moves))), draw(_ID), draw(_ID), draw(_BYTE), draw(_TEXT)
            )
            for _ in range(draw(st.integers(0, 2)) if moves else 0)
        ],
        Behaviour(natural_rage=draw(st.booleans())),
        draw(st.none() | _brain(moves)),
        projectile_kinds=draw(st.dictionaries(_NAME, _PROJECTILE_KIND, max_size=2)),
    )
