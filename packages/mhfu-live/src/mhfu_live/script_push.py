# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""An assembled AI script in the running game: the plan of writes, `push`, `restore`, `status`.

    img = asm.assemble(prog)
    script_push.push(session, prog, img)    # container to SCRIPT_PUSH, row and monsters on it
    script_push.status(session.mem)
    script_push.restore(session, prog.row)  # the game's own script back
    script_push.around(session.mem, header)  # the container a header is in: pushed or stick

A push lasts until the next quest load re-reads the species' overlay.
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass

from mhfu import addresses
from mhfu.files import SPECIES_ROWS
from mhfu.memory import Memory, Unmapped
from mhfu.writes import Plan, Pushed, Refused, Write, apply
from mhfu_ai_script import asm, ir
from mhfu_ai_script import container as container_file
from mhfu_ai_script.container import HEAD, IMAGE_OFF, MAGIC, Container, ContainerError, Head
from mhfu_ai_script.disasm import VARIANTS
from ppsspp_debug import Client, Disconnected

from mhfu_live import script as live_script
from mhfu_live.script import ScriptState
from mhfu_live.session import Session

__all__ = [
    "GUARD",
    "Monster",
    "NEEDS_64",
    "PUSH_SIZE",
    "SCAN",
    "Status",
    "TIMEOUT",
    "around",
    "plan",
    "plan_restore",
    "push",
    "pushed",
    "restore",
    "status",
]

GUARD = 16
"""Bytes at SCRIPT_PUSH a plan guards: a container's first fields, or zeros."""
PUSH_SIZE = addresses.CLI_BRIDGE_BLOCK - addresses.SCRIPT_PUSH
TIMEOUT = 5.0
"""Seconds `push` waits for a monster of the species to tick before it pauses the CPU."""
NEEDS_64 = (
    "SCRIPT_PUSH is outside the emulator's memory: a push needs PPSSPP's 64 MB mode (memory=64)"
)

SCAN = 0x10000
"""Bytes below a header that `around` looks for its container in."""
_CHUNK = 0x1000
_WORD = 4

_E = addresses.ENTITY
_PLAIN = (
    _E.SCRIPT_HEADER,
    *live_script.INTERRUPT_STARTS.values(),
    *live_script.RETURN_WORDS,
)
_NAMES = {
    **{int(member): str(member.name) for member in _PLAIN},
    **{
        int(_E.SCRIPT_PCS) + 4 * index: f"SCRIPT_PCS[{index}]"
        for index in range(len(live_script.CONTEXTS))
    },
}
"""The entity's script words by offset."""


# --- the plan


@dataclass(frozen=True)
class _Route:
    """One move of script words: which are the script's, where each goes."""

    headers: frozenset[int]
    mine: Callable[[int], bool]
    remap: Callable[[int], int | None]
    entry: Callable[[int], int | None]
    """The routine a restarted entity begins at, by its new header."""


def _words(state: ScriptState) -> dict[int, int]:
    """The entity's script words by offset."""
    out = {
        int(_E.SCRIPT_HEADER): state.header,
        int(_E.SCRIPT_CALL_RETURN): state.call_return,
        int(_E.SCRIPT_RET_RETURN): state.ret_return,
        int(_E.SCRIPT_ROUTE): state.route,
        int(_E.SCRIPT_DEEP_RETURN): state.deep_return,
        int(_E.SCRIPT_LOOP_RETURN): state.loop_return,
        int(_E.SCRIPT_SPOT_RETURN): state.spot_return,
    }
    out |= {
        int(field_index): state.interrupts[bit]
        for bit, field_index in live_script.INTERRUPT_STARTS.items()
    }
    out |= {int(_E.SCRIPT_PCS) + 4 * index: pc for index, pc in enumerate(state.pcs)}
    return dict(sorted(out.items()))


def _runs(
    parts: Sequence[tuple[int, bytes, str]],
) -> list[tuple[int, tuple[tuple[bytes, str], ...]]]:
    """Adjacent parts as one run each, with the label of every part."""
    out: list[tuple[int, list[tuple[bytes, str]]]] = []
    for address, data, label in sorted(parts):
        if out and out[-1][0] + sum(len(data) for data, _ in out[-1][1]) == address:
            out[-1][1].append((data, label))
        else:
            out.append((address, [(data, label)]))
    return [(address, tuple(pieces)) for address, pieces in out]


def _bind(route: _Route, state: ScriptState) -> tuple[list[Write], str]:
    """The writes that move one entity's script onto `route`, and a note on how."""
    old = _words(state)
    new = dict(old)
    stuck = []
    for off, word in old.items():
        if word == 0 or not route.mine(word):
            continue
        if (moved := route.remap(word)) is None:
            stuck.append(off)
        else:
            new[off] = moved
    context, base = state.context, state.base
    who = f"entity 0x{state.entity:08X}"
    if not stuck:
        note = f"{who} rebased"
    else:
        header = route.remap(state.header)
        entry = None if header is None else route.entry(header)
        if header is None or entry is None:
            raise Refused(f"{who} needs a restart and its script has no base routine to start at")
        new[int(_E.SCRIPT_HEADER)] = header
        new |= {int(_E.SCRIPT_PCS) + 4 * index: entry for index in range(len(state.pcs))}
        context = base = 0
        bad = stuck[0]
        more = f" and {len(stuck) - 1} more" if len(stuck) > 1 else ""
        note = (
            f"{who} restarted: {_NAMES[bad]} 0x{old[bad]:08X}{more} has no place in the new script"
        )
    entity_address = state.entity
    guards = [
        (entity_address + off, word.to_bytes(4, "little"), _NAMES[off]) for off, word in old.items()
    ] + [
        (entity_address + int(_E.SCRIPT_CONTEXT), bytes([state.context]), "SCRIPT_CONTEXT"),
        (entity_address + int(_E.SCRIPT_BASE), state.base.to_bytes(2, "little"), "SCRIPT_BASE"),
    ]
    changes = [
        (
            entity_address + off,
            word.to_bytes(4, "little"),
            f"{_NAMES[off]} 0x{old[off]:08X} -> 0x{word:08X}",
        )
        for off, word in new.items()
        if word != old[off]
    ]
    if context != state.context:
        label = f"SCRIPT_CONTEXT 0x{state.context:02X} -> 0x{context:02X}"
        changes.append((entity_address + int(_E.SCRIPT_CONTEXT), bytes([context]), label))
    if base != state.base:
        label = f"SCRIPT_BASE {state.base} -> {base}"
        changes.append((entity_address + int(_E.SCRIPT_BASE), base.to_bytes(2, "little"), label))
    if not changes:
        return [], f"{who} unchanged"
    held = tuple((run_at, b"".join(data for data, _ in pieces)) for run_at, pieces in _runs(guards))
    runs = _runs(changes)
    guarded = Write(f"{who}: script words", *runs[0], held)
    return [guarded, *(Write(f"{who}: script words", *run) for run in runs[1:])], note


def _old(home: bytes, row: int) -> Container | None:
    """The container `home` holds, None for zeros; a refusal for anything else, or for another
    row's, whose words and monsters a second script would strand."""
    if len(home) < GUARD:
        raise ValueError(f"home is the bytes at SCRIPT_PUSH, at least {GUARD} of them")
    if not any(home[:GUARD]):
        return None
    if home[:4] != MAGIC:
        raise Refused("SCRIPT_PUSH holds something that is no script container; it is not free")
    try:
        old = Container.read(home)
    except ContainerError as error:
        raise Refused(f"the container at SCRIPT_PUSH does not read ({error})") from None
    if old.row != row:
        raise Refused(
            f"SCRIPT_PUSH has row {old.row}'s script, not row {row}'s; restore row {old.row} first"
        )
    return old


@dataclass(frozen=True)
class Beside:
    """Another row that can run this script, a port's number or the species': its header words and
    live monsters, which a push or restore leaves where they are."""

    row: int
    words: Sequence[int]
    live: Sequence[ScriptState]


def _left(box: Container | None, beside: Sequence[Beside]) -> None:
    """Refused while another row leads into `box`, the pushed container."""
    if box is None:
        return
    for other in beside:
        held = (*other.words, *(script_state.header for script_state in other.live))
        if any(word in box.head.addresses for word in held):
            flag = " --port" if other.row == addresses.OWN_SPECIES else ""
            raise Refused(
                f"row {other.row} runs the script at SCRIPT_PUSH; restore it first "
                f"(mhfu brain restore {box.row}{flag})"
            )


def _placed(program: ir.Program, source: asm.Image | Container) -> bytes:
    """The container written for an image at SCRIPT_PUSH."""
    load = int(addresses.SCRIPT_PUSH) + IMAGE_OFF
    if isinstance(source, Container):
        if source.row != program.row:
            raise ValueError(
                f"the container is row {source.row}'s, the program row {program.row}'s"
            )
        return source.place(load)
    return container_file.container(program, source, load)


def _row_write(row: int, words: Sequence[int], moved: Sequence[int], what: str) -> Write:
    address = int(addresses.SCRIPT_HEADERS) + row * addresses.SPECIES.stride
    pieces = tuple(
        (struct.pack("<I", new), f"map type {index}: 0x{old:08X} -> 0x{new:08X}")
        for index, (old, new) in enumerate(zip(words, moved, strict=True))
    )
    return Write(what, address, pieces, ((address, struct.pack(f"<{len(words)}I", *words)),))


def _check_row(row: int, words: Sequence[int]) -> None:
    if len(words) != VARIANTS:
        raise ValueError(f"a row has {VARIANTS} header words, not {len(words)}")


def plan(
    program: ir.Program,
    source: asm.Image | Container,
    live: Sequence[ScriptState],
    row_words: Sequence[int],
    home: bytes,
    staged: Sequence[Container] = (),
    onto: int | None = None,
    beside: Sequence[Beside] = (),
) -> Plan:
    """The writes that put `source` at SCRIPT_PUSH, point the row at it and rebind the live
    monsters running it. `row_words` are the row's header words and `home` the bytes at
    SCRIPT_PUSH (the whole container if there is one) as the game holds them; `staged` the stick
    containers they point into (`around`), whose monsters restart on `source` (no maps). `onto`
    names the row that runs it where that is not the script's own: a port's number. `beside` are
    the other rows that may run it: `Refused` while one leads into the pushed container."""
    row = program.row if onto is None else onto
    _check_row(row, row_words)
    old = _old(home, program.row)
    _left(old, beside)
    data = _placed(program, source)
    if len(data) > PUSH_SIZE:
        raise Refused(f"the container is {len(data)} bytes; SCRIPT_PUSH holds {PUSH_SIZE}")
    new = Container.read(data)
    region = range(program.base, program.end or program.base + len(new.image))
    boxes = [box for box in (old, *staged) if box is not None and box.row == program.row]

    def owner(word: int) -> Container | None:
        return next((box for box in boxes if word in box.head.addresses), None)

    def mine(word: int) -> bool:
        return word in region or owner(word) is not None

    def remap(word: int) -> int | None:
        box = owner(word)
        native = word if box is None else box.native(word)
        return None if native is None else new.rebase(native)

    headers = frozenset(new.headers) | {header for box in boxes for header in box.headers.values()}
    hits = [word in headers for word in row_words]
    if not any(hits):
        raise Refused(
            f"none of row {row}'s header words is this script's (not in a quest, or another game)"
        )
    moved = [remap(word) if hit else word for word, hit in zip(row_words, hits, strict=True)]
    if None in moved:
        raise Refused(f"a header word of row {row} has no place in the new script")
    route = _Route(headers, mine, remap, new.entry)
    push_address = int(addresses.SCRIPT_PUSH)
    label = f"container 'MHAI' row {program.row} id {new.head.id:08X}"
    writes = [
        Write("container", push_address, ((data, label),), ((push_address, bytes(home[:GUARD])),)),
        _row_write(
            row, row_words, [word for word in moved if word is not None], f"row {row} headers"
        ),
    ]
    notes = []
    targets = [script_state for script_state in live if script_state.header in headers]
    for script_state in targets:
        more, note = _bind(route, script_state)
        writes += more
        notes.append(note)
    if not targets:
        notes.append(f"no live monster runs row {row}'s script")
    return Plan(tuple(writes), tuple(notes))


def plan_restore(
    row: int,
    live: Sequence[ScriptState],
    row_words: Sequence[int],
    home: bytes,
    entry: Callable[[int], int | None],
    onto: int | None = None,
    beside: Sequence[Beside] = (),
) -> Plan:
    """The writes that put the game's own script back: the row's header words and the monsters
    running the container at SCRIPT_PUSH, which is then cleared. `entry(header)` is the routine
    in slot 0 of the base list of a native header, where a restarted monster begins. `row` is the
    script's; `onto` and `beside` as `plan` takes them."""
    script_row, row = row, row if onto is None else onto
    _check_row(row, row_words)
    old = _old(home, script_row)
    if old is None:
        raise Refused("nothing is pushed: SCRIPT_PUSH holds no container")
    _left(old, beside)
    headers = frozenset(old.headers.values())
    route = _Route(headers, old.head.addresses.__contains__, old.native, entry)
    hits = [word in headers for word in row_words]
    moved = [old.native(word) if hit else word for word, hit in zip(row_words, hits, strict=True)]
    if None in moved:
        raise Refused(f"a header word of row {row} has no native header")
    writes: list[Write] = []
    notes = []
    if any(hits):
        writes.append(
            _row_write(
                row, row_words, [word for word in moved if word is not None], f"row {row} headers"
            )
        )
    else:
        notes.append(f"no header word of row {row} pointed into the container")
    for script_state in (script_state for script_state in live if script_state.header in headers):
        more, note = _bind(route, script_state)
        writes += more
        notes.append(note)
    push_address = int(addresses.SCRIPT_PUSH)
    writes.append(
        Write(
            "container",
            push_address,
            ((bytes(old.head.extent), "cleared"),),
            ((push_address, bytes(home[:GUARD])),),
        )
    )
    return Plan(tuple(writes), tuple(notes))


# --- the running game


@dataclass(frozen=True)
class _Snapshot:
    live: list[ScriptState]
    row_words: tuple[int, ...]
    home: bytes
    beside: tuple[Beside, ...]


def _row_at(row: int) -> int:
    return int(addresses.SCRIPT_HEADERS) + row * int(addresses.SPECIES.stride)


def _home(mem: Memory) -> bytes:
    """The container at SCRIPT_PUSH if there is one, else its first bytes."""
    head = mem.read(addresses.SCRIPT_PUSH, HEAD)
    if head[:4] != MAGIC:
        return head
    try:
        size = Head.parse(head).extent
    except ContainerError:
        return head
    return mem.read(addresses.SCRIPT_PUSH, size) if HEAD < size <= PUSH_SIZE else head


def pushed(mem: Memory, known: Container | None = None) -> Container | None:
    """The container at SCRIPT_PUSH, `known` while its header reads the same; None when there is
    none, it does not read, or the address is outside the emulator's memory."""
    try:
        head = mem.read(addresses.SCRIPT_PUSH, HEAD)
        if head[:4] != MAGIC:
            return None
        if known is not None and Head.parse(head) == known.head:
            return known
        return Container.read(_home(mem))
    except (Unmapped, ContainerError):
        return None


def _container_at(mem: Memory, base: int, header: int, known: Container | None) -> Container | None:
    """The container at `base` whose image holds `header`; `known` while its head reads the same."""
    if base not in addresses.RAM:
        return None
    try:
        raw = mem.read(base, HEAD)
        if raw[:4] != MAGIC:
            return None
        head = Head.parse(raw)
        if not head.load <= header < head.load + head.image[1]:
            return None
        if known is not None and head == known.head:
            return known
        if head.extent > PUSH_SIZE:  # a head that is no container's: do not read what it claims
            return None
        return Container.read(mem.read(base, head.extent))
    except (Unmapped, ContainerError):
        return None


def around(mem: Memory, header: int, known: Container | None = None) -> Container | None:
    """The container whose image holds the monster script header `header`, pushed or staged from
    the stick; None for the game's own script.

    Callers keep the result per header value and pass it back as `known`: it is tried first, its
    header offsets placing the container, and returned itself while its head reads the same.
    Otherwise the `SCAN` bytes below `header` are searched for a word-aligned magic: a few
    requests, and as many as the span has pages for a header that is the game's.
    """
    if known is not None:
        for off in sorted({off for _, off in known.patches}):
            box = _container_at(mem, header - off - known.head.image[0], header, known)
            if box is not None:
                return box
    low = -(-max(header - SCAN, addresses.RAM.start) // _WORD) * _WORD
    end = header - header % _WORD + _WORD  # the bases are words, up to the header
    while end > low:
        start = max((end - 1) // _CHUNK * _CHUNK, low)  # a chunk never spans a page
        try:
            data = mem.read(start, end - start)
        except Unmapped:
            return None
        position = len(data)
        while (position := data.rfind(MAGIC, 0, position)) >= 0:
            if (start + position) % _WORD == 0:
                box = _container_at(mem, start + position, header, known)
                if box is not None:
                    return box
        end = start
    return None


def _species(mem: Memory, row: int) -> list[ScriptState]:
    return [
        script_state
        for script_state in live_script.monsters(mem).values()
        if script_state.species == row
    ]


def _row_words(mem: Memory, row: int) -> tuple[int, ...]:
    return struct.unpack(f"<{VARIANTS}I", mem.read(_row_at(row), 4 * VARIANTS))


def _snapshot(mem: Memory, row: int, script_row: int | None = None) -> _Snapshot:
    """`row`'s state, and that of the other rows that can run `script_row`'s (default its own)
    script."""
    script_row = row if script_row is None else script_row
    others = [script_row]
    if script_row == addresses.OWN_SPECIES_FAMILY:
        others.append(addresses.OWN_SPECIES)
    beside = tuple(
        Beside(other, _row_words(mem, other), _species(mem, other))
        for other in others
        if other != row
    )
    return _Snapshot(_species(mem, row), _row_words(mem, row), _home(mem), beside)


def _stop(client: Client, entities: Sequence[int], timeout: float) -> str:
    """Stop the game where no entity is inside the script: at SCRIPT_TICK of one of `entities`,
    else after `timeout` s wherever it is (a monster out of the hunter's section may not tick)."""
    if entities:
        condition = " || ".join(f"a0 == {entity:#x}" for entity in entities)
        with client.breakpoint(addresses.SCRIPT_TICK, condition=condition) as hits:
            try:
                hits.next(timeout)
                return "the game, stopped at SCRIPT_TICK"
            except TimeoutError:
                pass
    client.pause()
    return "the game, paused"


def _act(
    session: Session,
    row: int,
    script_row: int,
    timeout: float,
    build: Callable[[_Snapshot], Plan],
) -> Pushed:
    """Stop the game, read what a plan needs, apply it and let the game run."""
    mem, client = session.mem, session.client
    try:
        mem.read(addresses.SCRIPT_PUSH, GUARD)
    except Unmapped:
        raise Refused(NEEDS_64) from None
    entities = [monster.entity for monster in _species(mem, row)]
    try:
        where = _stop(client, entities, timeout)
        return apply(mem, build(_snapshot(mem, row, script_row)), where)
    finally:
        with suppress(Disconnected):
            if client.status().stepping:
                client.resume()


def push(
    session: Session,
    program: ir.Program,
    img: asm.Image,
    *,
    timeout: float = TIMEOUT,
    onto: int | None = None,
) -> Pushed:
    """Put `img` into the running game: the container at SCRIPT_PUSH, the row's (or `onto`'s)
    header words and every monster of that row on it. Written in one stop at SCRIPT_TICK, which no
    entity is inside; with no monster to wait for, or none ticking within `timeout`, with the CPU
    paused."""
    return _act(
        session,
        program.row if onto is None else onto,
        program.row,
        timeout,
        lambda snapshot: plan(
            program,
            img,
            snapshot.live,
            snapshot.row_words,
            snapshot.home,
            _staged(session.mem, program, snapshot),
            onto,
            snapshot.beside,
        ),
    )


def _staged(mem: Memory, program: ir.Program, snapshot: _Snapshot) -> list[Container]:
    """The stick containers of `program`'s row that its header words and monsters point into."""
    known = range(program.base, program.end or program.base)
    home = range(int(addresses.SCRIPT_PUSH), int(addresses.SCRIPT_PUSH) + PUSH_SIZE)
    found: list[Container] = []
    for word in dict.fromkeys(
        (*snapshot.row_words, *(script_state.header for script_state in snapshot.live))
    ):
        if (
            not word
            or word in known
            or word in home
            or any(word in box.head.addresses for box in found)
        ):
            continue
        box = around(mem, word)
        if box is not None and box.row == program.row:
            found.append(box)
    return found


def restore(
    session: Session, row: int, *, timeout: float = TIMEOUT, onto: int | None = None
) -> Pushed:
    """Put the game's own script back: the row's (or `onto`'s) header words and the monsters on
    the container,
    which is cleared. A restarted monster begins at the first base routine of the game's header."""
    mem = session.mem

    def first(header: int) -> int | None:
        try:
            return mem.u32(mem.u32(header)) or None
        except Unmapped:
            return None

    return _act(
        session,
        row if onto is None else onto,
        row,
        timeout,
        lambda snapshot: plan_restore(
            row, snapshot.live, snapshot.row_words, snapshot.home, first, onto, snapshot.beside
        ),
    )


@dataclass(frozen=True)
class Monster:
    """A big monster's script state beside the pushed container."""

    slot: int
    entity: int
    species: int
    pushed: bool
    """Whether its header is in the container, not the game's own."""
    context: int
    pc: int | None
    """Where the running context resumes."""
    container: Head | None = None
    """The container its header is in: the pushed one, or a stick one when `status` was given a
    `find`."""


@dataclass(frozen=True)
class Status:
    """What `status` found at SCRIPT_PUSH and in the species rows."""

    mapped: bool
    """False when SCRIPT_PUSH is outside the emulator's memory."""
    container: Head | None
    foreign: bool
    """SCRIPT_PUSH holds something that is no container."""
    rows: dict[int, tuple[int, ...]]
    """The rows whose header words point into the container, with their map types."""
    monsters: tuple[Monster, ...]


def status(mem: Memory, find: Callable[[int], Container | None] | None = None) -> Status:
    """What is pushed: the container, the rows and monsters that run it. With `find`, such as
    `around` with the caller's cache, each other monster's `container` is `find(its header)`."""
    found = live_script.monsters(mem)
    try:
        head = mem.read(addresses.SCRIPT_PUSH, HEAD)
    except Unmapped:
        return Status(False, None, False, {}, _seen(found, None, find))
    box: Head | None = None
    if any(head[:GUARD]):
        try:
            box = Head.parse(head)
        except ContainerError:
            pass
    rows: dict[int, tuple[int, ...]] = {}
    if box:
        stride = addresses.SPECIES.stride
        raw = mem.read(addresses.SCRIPT_HEADERS, (SPECIES_ROWS - 1) * stride + 4 * VARIANTS)
        for row in range(SPECIES_ROWS):
            words = struct.unpack_from(f"<{VARIANTS}I", raw, row * stride)
            if hit := tuple(index for index, word in enumerate(words) if word in box.addresses):
                rows[row] = hit
    foreign = box is None and any(head[:GUARD])
    return Status(True, box, foreign, rows, _seen(found, box, find))


def _seen(
    found: Mapping[int, ScriptState],
    box: Head | None,
    find: Callable[[int], Container | None] | None,
) -> tuple[Monster, ...]:
    out = []
    for slot, script_state in found.items():
        held = box if box is not None and script_state.header in box.addresses else None
        pushed = held is not None
        if not pushed and find is not None and (other := find(script_state.header)) is not None:
            held = other.head
        out.append(
            Monster(
                slot,
                script_state.entity,
                script_state.species,
                pushed,
                script_state.context,
                script_state.pc,
                held,
            )
        )
    return tuple(out)
