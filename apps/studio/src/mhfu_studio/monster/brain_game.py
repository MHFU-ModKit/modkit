# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live side of the Brain tab: Follow the game and Count.

`mhfu_live.script` reads a monster's script state; `Follow` is the state of the tab's toggle: it
asks for a read at most once a second (every memory request stalls the emulator about 10 ms) and
turns what it got into marks on the rows of the view shown, the game's own script or a build
(`built`; one without edits is the game's own until the monster runs it). `Count` is a timed
per-node execution count from a debugger trace; Follow waits while it runs. No toolkit.

    follow.poll(view, heads, running, ask, built)   # ask(row, known) -> Task[Read], on a worker
    count = Count(follow)
    count.start(built, run)                         # run(entity, seconds) -> Task[Trace]
    count.poll(built)                               # counts.nodes, .taken, .routines, .never
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from mhfu import addresses
from mhfu.memory import Memory
from mhfu.species import name as shown_name
from mhfu.species import read_block
from mhfu.structs import port_monsters
from mhfu_ai_script import Shape, asm, edit, graph, ir
from mhfu_ai_script.build import Built
from mhfu_ai_script.container import Container
from mhfu_live import script, script_push
from mhfu_live.script import CONTEXTS, ScriptState, Trace, slot
from ppsspp_debug import DebuggerError

from mhfu_studio.monster import species
from mhfu_studio.monster.brain import BrainView, Variant
from mhfu_studio.shell.workers import Task

if TYPE_CHECKING:
    from mhfu_live.session import Session

PERIOD, RETRY = 1.0, 10.0
"""Seconds: between two reads, and between two tries once the game has no such monster or did not
answer."""
SECONDS = 30.0
"""Emulated seconds one Count runs."""
NEXT, PLAYING, PARKED = "next", "playing", "parked"
KINDS = (NEXT, PLAYING, PARKED)
"""The kinds of mark, in the order a line shows them."""
BUILD, NATIVE, OTHER = "build", "native", "other"
"""What the followed monster runs: the build the view shows, the game's own script, or something
else."""
NO_GAME = "no game running"
READING = "reading the game…"
PUSHED = "runs pushed code this view does not show"
NOT_SHOWN = "runs a script this view does not show"
PORT_SCRIPT = "runs its own script, which this view does not show"
OWN = "runs the game's own script"
NOT_BUILT = "your edits do not build yet"
NOT_FOLLOWING = "follow a running monster first"
NO_LIFT = "the game's own script is not at hand to count against"
BLOCK_END = "at the end of this block"
DOT = "·"
PUSH_AREA = range(int(addresses.SCRIPT_PUSH), int(addresses.SCRIPT_PUSH) + script_push.PUSH_SIZE)
"""Where a pushed container sits."""

Native = Callable[[int], int | None]
"""A resume address of the monster's script as an address of the game's own script."""
Seen = dict[int, Container | None]
"""What `locate` found, by script header address."""


def other_build(id_: int) -> str:
    return f"runs another build of your edits (id {id_:08X}): Send"


def replaced(what: str) -> str:
    return f"a quest load replaced your script with {what}: Send again"


class Mark(NamedTuple):
    kind: str
    """One of `KINDS`."""
    label: str
    """What to add after the line; empty for none."""


Marks = dict[int, tuple[Mark, ...]]


class Read(NamedTuple):
    """What one read of the game brought."""

    row: int
    monsters: dict[int, ScriptState]
    """The live monsters of the species row, by registry slot."""
    box: Container | None
    """The container the followed monster's script header lies in: found by `locate` when `fetch`
    has `seen`, else the one at SCRIPT_PUSH."""
    port: str = ""
    """The name of the port the followed monster is, on the tab of the species it stands in for
    too; empty for the game's own."""


class Target(NamedTuple):
    """The monster Follow follows and what it runs."""

    entity: int
    runs: str
    """One of `BUILD`, `NATIVE`, `OTHER`."""
    id: int | None
    """The container's id; None for the game's own script and for one nothing identifies."""
    load: int | None
    """Where the container's image sits."""
    port: str = ""
    """`Read.port`."""


def locate(mem: Memory, header: int, seen: Seen) -> Container | None:
    """The container whose image holds the script header `header` (`script_push.around`); None
    for the game's own script. `seen` keeps the last per header address, so a container is checked
    by its head alone, and a miss, which costs a scan to prove, is kept too, except in the push
    area, where a container can come back."""
    known = seen.get(header)
    if known is None and header in seen and header not in PUSH_AREA:
        return None
    box = script_push.around(mem, header, known)
    if box is not None or header not in PUSH_AREA:
        seen[header] = box
    return box


def fetch(
    attach: Callable[[], AbstractContextManager[Session]],
    row: int,
    known: Container | None = None,
    seen: Seen | None = None,
    port: bool = False,
) -> Read:
    """Attaches to the game and reads the monsters of species `row`, with `port` those a port on
    it goes by (`port_monsters`), and their container: with
    `seen` (`Follow.seen`) the one around the followed monster's header, wherever it sits; without,
    the one pushed at SCRIPT_PUSH (`known`, the last read's, is not read again). The seam the tests
    fake; it runs on a worker."""
    with attach() as session:
        live = script.monsters(session.mem)
        wanted = (
            port_monsters(live.values(), row)
            if port
            else [monster for monster in live.values() if monster.species == row]
        )
        found = {key: monster for key, monster in live.items() if monster in wanted}
        if not found:
            return Read(row, found, None)
        first = found[min(found)]
        if seen is None:
            box = script_push.pushed(session.mem, known)
        else:
            box = locate(session.mem, first.header, seen)
        return Read(row, found, box, _port_name(session.mem, first.species, row))


def _port_name(mem: Memory, number: int, row: int) -> str:
    """The port a monster of `number` is on the tab of species `row`, empty for that species."""
    if number == row and read_block(mem, number) is None:
        return ""
    return shown_name(number, mem=mem)


def context_words(context: int) -> str:
    return "the base routine" if context == CONTEXTS[0] else f"interrupt 0x{context:02X}"


def row_at(view: BrainView, address: int | None) -> tuple[int, str] | None:
    """The row of the line at the native address `address`, and a word when it is the end of a block
    (which has no line: it answers with its opener); None when the view has nothing there."""
    if address is None:
        return None
    if (row := view.rows_by_address.get(address)) is not None:
        return row, ""
    if (row := view.closes.get(address)) is not None:
        return row, BLOCK_END
    return None


def instead(view: BrainView, pair: tuple[int, int]) -> str:
    """What the monster plays when it is not the move the script asked for, as an `enter` of it
    in this script names it."""
    named = next(
        (
            view.labels[row]
            for row, entered_pair in view.enters.items()
            if entered_pair == pair and row in view.labels
        ),
        "",
    )
    return f"plays {pair[0]} {pair[1]} instead" + (f" ({named})" if named else "")


class Spot(NamedTuple):
    """Where a resume address stands in a view."""

    row: int
    word: str = ""
    """BLOCK_END when it is the end of a block, which answers with its opener's row."""
    played: int | None = None
    """The row of the `enter` that ended here."""


Find = Callable[[int], Spot | None]
"""A live resume address as a place in the view."""


def native_find(view: BrainView, native: Native) -> Find:
    """Places by the game's own addresses, `native` mapping the live ones."""

    def find(pc: int) -> Spot | None:
        address = native(pc)
        found = row_at(view, address)
        if address is None or found is None:
            return None
        return Spot(found[0], found[1], view.ends.get(address))

    return find


class Layout:
    """An edited build's image against the view that shows it, so a live address is a node id and
    then a row: what `edit.ids_by_offset` gives, for new nodes as for native ones."""

    def __init__(self, view: BrainView, image: asm.Image) -> None:
        self.size = len(image.data)
        self.items = image.items
        row_of = view.row_of
        self.rows_by_offset = {
            off: row_of[node_id]
            for off, node_id in edit.ids_by_offset(image).items()
            if node_id in row_of
        }
        self.rows_by_offset |= {  # a run can resume at the `nop` in front of an opener
            off: row_of[block_id] for block_id, off in image.pads.items() if block_id in row_of
        }
        self.closes = {
            off: row_of[block_id] for block_id, off in image.closes.items() if block_id in row_of
        }
        self.ends: dict[int, int] = {}
        for row in view.enters:
            where = image.nodes.get(view.lines[row].node or "")
            if where is not None:
                self.ends[where[0] + where[1]] = row

    def find(self, off: int) -> Spot | None:
        """The place at image offset `off`."""
        if (row := self.rows_by_offset.get(off)) is not None:
            return Spot(row, "", self.ends.get(off))
        if (row := self.closes.get(off)) is not None:
            return Spot(row, BLOCK_END, self.ends.get(off))
        return None

    def header(self, off: int, names: set[str]) -> str | None:
        """The header, of `names`, whose words sit at image offset `off`."""
        return next(
            (
                node_id
                for node_id, (offset, _) in self.items.items()
                if offset == off and node_id in names
            ),
            None,
        )


def spot_marks(view: BrainView, state: ScriptState, find: Find) -> tuple[int | None, Marks]:
    """The row the running context resumes at, and every mark of `state` on `view`: NEXT where it
    resumes, PLAYING on the `enter` that saved that address (labelled when the monster plays
    another move), PARKED where each other context waits."""
    out: dict[int, list[Mark]] = {}
    here = find(state.pc)
    if here is not None:
        out.setdefault(here.row, []).append(Mark(NEXT, here.word))
        if here.played is not None:
            label = "" if view.enters[here.played] == state.pair else instead(view, state.pair)
            out.setdefault(here.played, []).append(Mark(PLAYING, label))
    parked: dict[int, list[int]] = {}
    running = slot(state.context)
    for index, (context, pc) in enumerate(zip(CONTEXTS, state.pcs, strict=True)):
        if index != running and (where := find(pc)) is not None:
            parked.setdefault(where.row, []).append(context)
    for row, contexts in parked.items():
        words = ", ".join(context_words(context_kind) for context_kind in contexts)
        out.setdefault(row, []).append(Mark(PARKED, f"parked in {words}"))
    ordered = {
        row: tuple(sorted(marks, key=lambda mark: KINDS.index(mark.kind)))
        for row, marks in out.items()
    }
    return (None if here is None else here.row), ordered


def marks_of(view: BrainView, state: ScriptState, native: Native) -> tuple[int | None, Marks]:
    """`spot_marks` for the game's own script, or a container mapped back through `native`."""
    return spot_marks(view, state, native_find(view, native))


class Follow:
    """The state of Follow the game. `marks` (a row's marks, in `KINDS` order) and `status` say
    what the tab shows; `header` is the header the monster runs, which the view shown should be,
    `next_row` the line it resumes at and `next_node` that line's node id. `target` is the monster
    and what it runs, which `Count` counts."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.enabled = False
        self.paused = False
        self.status = ""
        self.marks: Marks = {}
        self.header: str | None = None
        self.next_row: int | None = None
        self.next_node: str | None = None
        self.target: Target | None = None
        self.seen: Seen = {}  # for `fetch`, which runs on a worker; cleared with the rest
        self._read: Read | None = None
        self._why = ""
        self._job: Task[Read] | None = None
        self._asked = self._lost = float("-inf")
        self._held: tuple[int, bool] | None = None
        """The build the view shows that a monster ran, and whether it was pushed."""
        self._layout: tuple[BrainView, asm.Image, Layout] | None = None

    def set(self, enabled: bool) -> None:
        self.enabled = enabled
        self.reset()

    def reset(self) -> None:
        """Forgets what was read: another script, or the toggle changed."""
        self._drop()
        self._read, self._why = None, ""
        self.marks, self.header, self.next_row, self.next_node = {}, None, None, None
        self.target, self._held, self._layout = None, None, None
        self.seen.clear()
        self.status = READING if self.enabled else ""
        self._asked = self._lost = float("-inf")

    def hold(self, enabled: bool) -> None:
        """Stops the reads while a trace has the debugger's log (it goes to the newest
        connection), or lets them go on: a read in flight is dropped."""
        if enabled == self.paused:
            return
        self.paused = enabled
        if not enabled:
            self._drop()
            self._asked = self._lost = float("-inf")

    def _drop(self) -> None:
        """The read in flight, if any, is nobody's."""
        if self._job is not None:
            self._job.drop()
            self._job = None

    def poll(
        self,
        view: BrainView | None,
        heads: Sequence[Variant],
        running: bool,
        ask: Callable[[int, Container | None], Task[Read]],
        built: Built | None = None,
    ) -> bool:
        """Takes a finished read, and asks for the next when `PERIOD` has passed (`ask` runs it
        on a worker, told the species row and the container read last). `built` is the build the
        view shows, when it shows an edited one. True when what the tab shows changed."""
        if not self.enabled or view is None or self.paused:
            return False
        before = self._shown()
        if self._job is not None and not self._job.done():
            return False
        if self._job is not None:
            job, self._job = self._job, None
            self._took(job)
        now = self.clock()
        if not running:
            self.reset()
            self._why = NO_GAME
        else:
            if self._why == NO_GAME:
                self._why = ""
            if now - self._asked >= PERIOD and now - self._lost >= RETRY:
                self._asked = now
                self._job = ask(view.row, None if self._read is None else self._read.box)
        self._place(view, heads, built)
        return before != self._shown()

    def place(
        self, view: BrainView | None, heads: Sequence[Variant], built: Built | None = None
    ) -> bool:
        """Marks `view` from what was read last, for a view, header or build that came after the
        read. True when what the tab shows changed."""
        before = self._shown()
        if self.enabled and view is not None:
            self._place(view, heads, built)
        return before != self._shown()

    def _shown(self) -> tuple[object, ...]:
        return self.marks, self.status, self.header, self.next_row, self.next_node, self.target

    def _took(self, job: Task[Read]) -> None:
        try:
            got = job.result()
        except (LookupError, OSError, ValueError, DebuggerError) as error:
            self._read, self._why = None, f"the game did not answer: {error}"
            self._lost = self.clock()
            return
        self._read, self._why = got, ""
        if not got.monsters:
            self._lost = self.clock()

    def _place(self, view: BrainView, heads: Sequence[Variant], built: Built | None) -> None:
        self.marks, self.header, self.next_row, self.next_node = {}, None, None, None
        self.target = None
        got = self._read
        if self._why:
            self.status = self._why
        elif got is None or got.row != view.row:
            self.status = READING
        elif not got.monsters:
            self.status = f"no {species.label(got.row)} in the game"
        else:
            self._follow(view, heads, got, built)
            if self.next_row is not None:
                self.next_node = view.lines[self.next_row].node

    def _follow(
        self, view: BrainView, heads: Sequence[Variant], got: Read, built: Built | None
    ) -> None:
        first = min(got.monsters)
        state = got.monsters[first]
        who = " ".join(filter(None, ("following", got.port, DOT, f"slot {first}")))
        if len(got.monsters) > 1:
            who += f" {DOT} first of {len(got.monsters)}"
        runs = got.box is not None and state.header in got.box.head.addresses
        box = got.box if runs else None
        sent = box is not None and built is not None and box.head.id == built.id
        if built is None or (built.edits.is_empty() and not sent):
            self._game(view, heads, state, box, who, got.port)
        else:
            self._edited(view, heads, state, box, who, built, got.port)

    def _game(
        self,
        view: BrainView,
        heads: Sequence[Variant],
        state: ScriptState,
        box: Container | None,
        who: str,
        port: str,
    ) -> None:
        """A view of the game's own script: the monster's, or a container's mapped back to it."""
        native: Native = (lambda position: position) if box is None else box.native
        header = native(state.header)
        want = next(
            (head.header for head in heads if head.address is not None and head.address == header),
            None,
        )
        why = NOT_SHOWN if box is None else PUSHED
        if box is not None and port:
            why = PORT_SCRIPT
        if box is not None:
            self.target = Target(state.entity, OTHER, box.head.id, box.load, port)
        else:
            self.target = Target(state.entity, OTHER if want is None else NATIVE, None, None, port)
        if want is None:
            self.status = f"{who} {DOT} {why}"
            return
        self.header, self.status = want, who
        if view.header == want:  # else the tab switches to it next
            self.next_row, self.marks = marks_of(view, state, native)
            if self.next_row is None:
                self.status += f" {DOT} {why}"

    def _edited(
        self,
        view: BrainView,
        heads: Sequence[Variant],
        state: ScriptState,
        box: Container | None,
        who: str,
        built: Built,
        port: str,
    ) -> None:
        """A view of an edited build: marks only while the monster runs that very build."""
        entity = state.entity
        held = self._held if self._held is not None and self._held[0] == built.id else None
        pushed = held is not None and held[1]
        if built.id is None or built.image is None:
            self.target = Target(entity, OTHER, None, None, port)
            self.status = f"{who} {DOT} {NOT_BUILT}"
        elif box is None and any(
            head.address is not None and head.address == state.header for head in heads
        ):
            self.target = Target(entity, NATIVE, None, None, port)
            self.status = f"{who} {DOT} " + (replaced("the game's own script") if pushed else OWN)
        elif box is None:
            self.target = Target(entity, OTHER, None, None, port)
            self.status = f"{who} {DOT} {NOT_SHOWN}"
        elif box.head.id != built.id and port:
            self.target = Target(entity, OTHER, box.head.id, box.load, port)
            self.status = f"{who} {DOT} {PORT_SCRIPT}"
        elif box.head.id != built.id:
            self.target = Target(entity, OTHER, box.head.id, box.load)
            then = box.load not in PUSH_AREA and pushed
            say = replaced(f"the stick's build (id {box.head.id:08X})") if then else None
            self.status = f"{who} {DOT} {say or other_build(box.head.id)}"
        else:
            self.target = Target(entity, BUILD, built.id, box.load, port)
            self._held = (built.id, box.load in PUSH_AREA)
            self._on_build(view, heads, state, box, who, built.image)

    def _on_build(
        self,
        view: BrainView,
        heads: Sequence[Variant],
        state: ScriptState,
        box: Container,
        who: str,
        image: asm.Image,
    ) -> None:
        if self._layout is None or self._layout[0] is not view or self._layout[1] is not image:
            self._layout = (view, image, Layout(view, image))
        lay = self._layout[2]
        want = lay.header(state.header - box.load, {head.header for head in heads})
        if want is None:
            self.status = f"{who} {DOT} {NOT_SHOWN}"
            return
        self.header, self.status = want, who
        if view.header == want:
            load = box.load
            self.next_row, self.marks = spot_marks(
                view,
                state,
                lambda position: (
                    lay.find(position - load) if 0 <= position - load < lay.size else None
                ),
            )
            if self.next_row is None:
                self.status += f" {DOT} {NOT_SHOWN}"


# ---- Count


Runner = Callable[[int, float], Task[Trace]]
"""Runs `script.trace(session, entity, seconds)` on a worker."""
IMPLICIT = "{}#implicit"
"""The key of a block's implicit port (an if's missing else, a switch's missing default), by the
block's id."""


def port_key(block: str, port: graph.Port) -> str:
    """The key of a block's port in `Counted.taken`: the arm's id, `graph.head_key` for a head,
    `IMPLICIT` for an implicit port."""
    return port.scope if port.scope is not None else IMPLICIT.format(block)


class Total(NamedTuple):
    starts: int
    """Times the routine was entered at its first node."""
    ops: int
    """Instructions run in it."""


@dataclass(frozen=True)
class Counted:
    """What one trace came to, by node id of the script it ran."""

    entity: int
    seconds: float
    id: int | None
    """The container's id the node ids belong to; None for the game's own script."""
    steps: int
    """Instructions the monster ran."""
    outside: int
    """Of them, run outside the script: the monster left it."""
    dropped: int
    """Log lines lost, which leaves the counts low."""
    nodes: dict[str, int]
    """Executions of each instruction and block opener that ran."""
    taken: dict[str, int]
    """Times each port of the blocks that ran was taken (`port_key`): the count of the first node
    of its body; an empty port of an if, switch or random is the opener's count less the others'.
    Left out: an empty port beside another empty one, which no count tells apart."""
    routines: dict[str, Total]
    """By routine, for those that ran."""
    never: frozenset[str]
    """The instructions and block openers that did not run."""


@dataclass(frozen=True)
class Basis:
    """The script a trace is read against."""

    program: ir.Program
    id: int | None
    image: asm.Image | None = None
    """The build's image, at `load`; None for the game's own script, whose nodes have addresses."""
    load: int = 0

    def starts(self) -> dict[int, str]:
        """The node id at each live address a node starts at."""
        if self.image is None:
            return {node.pc: node.id for node in self.program.nodes() if node.pc is not None}
        return {self.load + off: nid for off, nid in edit.ids_by_offset(self.image).items()}

    @property
    def extent(self) -> range:
        if self.image is None:
            return range(self.program.base, self.program.end or 1 << 32)
        return range(self.load, self.load + len(self.image.data))


def tally(trace: Trace, basis: Basis) -> Counted:
    """`trace` as counts per node of `basis`, and what follows from them."""
    starts, extent = basis.starts(), basis.extent
    stmts: dict[str, list[str]] = {}
    for routine in basis.program.routines():
        stmts[routine.name] = [
            node.id for node in ir.walk(routine.body) if isinstance(node, ir.Insn | ir.Block)
        ]
    ids = {nid for names in stmts.values() for nid in names}
    hits: Counter[str] = Counter()
    outside = 0
    for pc, node_id in trace.counts.items():
        if pc not in extent:
            outside += node_id
        else:
            nid = starts.get(pc)
            if nid is not None and nid in ids:  # a marker's pc is inside, and no statement
                hits[nid] += node_id
    routines = {}
    for routine in basis.program.routines():
        ops = sum(hits[nid] for nid in stmts[routine.name])
        if ops:
            routines[routine.name] = Total(hits[routine.body[0].id] if routine.body else 0, ops)
    return Counted(
        trace.entity,
        trace.seconds,
        basis.id,
        len(trace.steps),
        outside,
        trace.dropped,
        dict(hits),
        _taken(basis.program, hits),
        routines,
        frozenset(ids - hits.keys()),
    )


def _taken(program: ir.Program, hits: Counter[str]) -> dict[str, int]:
    """The ports of the blocks that ran, by `port_key`, from the first node of each port's body."""
    out: dict[str, int] = {}
    head = next((header.name for header in program.headers()), None)
    proj = graph.Projection(program)
    for routine in program.routines():
        ran = [
            node.id
            for node in ir.walk(routine.body)
            if isinstance(node, ir.Block) and hits[node.id]
        ]
        if not ran:
            continue
        routine_graph = proj.routine(routine.name, head)
        for bid in ran:
            block = routine_graph.nodes[bid]
            if not isinstance(block, graph.Stmt):
                continue
            firsts = [
                routine_graph.scopes[x.scope].body if x.scope is not None else ()
                for x in block.ports
            ]
            counts = [hits[first[0]] if first else None for first in firsts]
            empty = [position for position, count in enumerate(counts) if count is None]
            if len(empty) == 1 and block.opcode.shape in (
                Shape.IF_ELSE,
                Shape.SWITCH,
                Shape.RANDOM,
            ):
                rest = hits[bid] - sum(count for count in counts if count is not None)
                counts[empty[0]] = max(rest, 0)
            out |= {
                port_key(bid, x): count
                for x, count in zip(block.ports, counts, strict=True)
                if count is not None
            }
    return out


def basis_of(target: Target, built: Built | None, lift: ir.Program | None) -> Basis | str:
    """The script the monster `target` runs, as far as it can be counted against; else why not."""
    if built is not None and built.image is not None and target.load is not None:
        if built.id == target.id:
            return Basis(built.program, built.id, built.image, target.load)
    if target.runs == BUILD:
        return "the monster runs an older build than the view shows: Send, then count"
    if target.port and target.runs == OTHER:
        what = "there is nothing here to count it against" if built is None else "Send, then count"
        return f"{target.port} {PORT_SCRIPT}: {what}"
    program = lift or (None if built is None else built.lift)
    if target.runs == NATIVE:
        return NO_LIFT if program is None else Basis(program, None)
    if target.id is not None:
        return f"the monster runs another build (id {target.id:08X}): Send, then count"
    return "the monster runs a script this view does not show"


class Count:
    """A timed per-node count of the followed monster: `start` asks for a trace, `poll` takes it.
    Follow does not read while it runs. `result` is the last count and `status` says what it is,
    or why there is none; it never raises."""

    def __init__(self, follow: Follow) -> None:
        self.follow = follow
        self.result: Counted | None = None
        self._note = ""
        self._job: Task[Trace] | None = None
        self._basis: Basis | None = None
        self._dropped = False
        self._now: int | None = None

    @property
    def busy(self) -> bool:
        return self._job is not None

    @property
    def stale(self) -> bool:
        """The counts are of a build the view no longer shows."""
        result = self.result
        return result is not None and result.id is not None and result.id != self._now

    @property
    def status(self) -> str:
        if self.stale and self.result is not None:
            old = f"these counts belong to an older build (id {self.result.id:08X})"
            return f"{self._note} {DOT} {old}"
        return self._note

    def start(
        self,
        built: Built | None,
        run: Runner,
        seconds: float = SECONDS,
        lift: ir.Program | None = None,
    ) -> bool:
        """Counts what the followed monster runs for `seconds` emulated seconds, when that is the
        build `built` or the game's own script (`lift`, else the build's). False, and `status`
        says why, when it is not, or a count is running."""
        if self.busy:
            return False
        self.result, self._now = None, None if built is None else built.id
        target = self.follow.target
        if target is None:
            self._note = NOT_FOLLOWING
            return False
        basis = basis_of(target, built, lift)
        if isinstance(basis, str):
            self._note = basis
            return False
        self._basis = basis
        self._job = run(target.entity, seconds)
        self.follow.hold(True)
        self._note = f"counting {seconds:g} s…"
        return True

    def poll(self, built: Built | None = None) -> bool:
        """Takes a finished trace; `built` is the build the view shows now, which says whether the
        counts are still of it. True when what the tab shows changed."""
        before = (self._note, self.result, self.stale)
        self._now = None if built is None else built.id
        if self._job is not None and self._job.done():
            job, self._job = self._job, None
            self.follow.hold(False)
            if self._dropped:
                self._dropped = False
                job.drop()
            else:
                self._took(job)
        return before != (self._note, self.result, self.stale)

    def reset(self) -> None:
        """Forgets the count, and drops one in flight (Follow waits until it is over)."""
        self.result, self._note, self._basis = None, "", None
        self._dropped = self._job is not None

    def _took(self, job: Task[Trace]) -> None:
        basis, self._basis = self._basis, None
        try:
            got = job.result()
        except TimeoutError as error:
            self._note = f"the count timed out: {error}; is the game paused?"
        except DebuggerError as error:
            self._note = f"the debugger failed the count: {error}"
        except (LookupError, OSError, ValueError) as error:
            self._note = f"the game did not answer: {error}"
        else:
            if basis is not None:
                self._count(got, basis)

    def _count(self, trace: Trace, basis: Basis) -> None:
        if not trace.steps:
            self._note = (
                f"no instruction ran in {trace.seconds:g} s: the monster left,"
                " or is out of the hunter's section"
            )
            return
        got = tally(trace, basis)
        if got.outside == got.steps:
            self._note = "the monster left this script during the count"
            return
        self.result = got
        self._note = f"counted {got.steps} instructions in {got.seconds:g} s"
        if got.dropped:
            self._note += f" {DOT} {got.dropped} log lines were lost, so the counts are low"
