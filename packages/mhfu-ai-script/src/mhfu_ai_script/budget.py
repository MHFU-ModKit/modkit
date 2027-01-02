# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The most instructions a script runs between two yields, counted as the game counts them.

    b = budget.Budget(prog)
    b.worst                 # the longest Run: count, entry, path (node ids), how it ends
    b.runs["base_0"]        # per entry: base and interrupt routines, resume points
    b.new["base_0"]         # the longest run through new code, where there is one

How AI_SCRIPT counts (read from its code, then run on synthetic scripts and random entity state):
its loop counter, at AI_SCRIPT + 0x60 and in the loop tail (+ 0x1AE4), is bumped before every
dispatch, and the loop leaves at 1000 without dispatching and without storing a resume address.
A run holds 999 dispatches at most; the next wake starts from the old resume address again. A
dispatch is one instruction or one marker the pc lands on:

- the `nop` `asm` puts in front of an opener (`walk.swallowed`) is 1;
- a block opener is 1. The marker a failed condition or a chosen arm steps over is not counted:
  a false if with no else is just its opener, a chosen random branch or case starts in its body;
- a body that falls through lands on the next marker, 1 more, and an arm marker (else, case,
  default, branch) jumps past the block's end marker: a block costs opener + body + 1;
- a repeat is its opener, then each pass its body and its end marker;
- `end` is 1; the byte past a routine's end is 1 (no opcode: the run ends, no resume address);
- only `enter` yields (`wait` does not). `end base`, `goto_base` and `goto 0` restart base[0] in
  the same run, `end return` and `end return2` go to the call's return address, and an
  interrupt's own `end` restarts base[0] too.

Calls keep three return slots (call, call_deep, call_ret) and a depth: `call` saves its return at
depth 0 and else only sets depth 1, `call_deep` saves at depth 1 and sets depth 2, `end return`
sets depth 0 and `end return2` depth 1. These and a repeat's passes left persist across runs, so
a resume point is explored with the stack it was reached with, less the returns no run from there
reads any more. The route ops (`walk`,
`route_run`, `call_spot`) are taken as calling every candidate routine once, or none when no
route is armed.

Worst cases follow every branch: a path is possible when the conditions allow it, so the count is
an upper bound. Base[0] may restart once in a run (a second restart ends the path); an
interrupt's end is a restart of its own, so its run adds the longest run of base[0].
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

from mhfu_ai_script import ir
from mhfu_ai_script.draw import nested
from mhfu_ai_script.opcodes import END_KINDS, LISTS, SLOTS, STEPS_DRAW, Flow, Shape, slot
from mhfu_ai_script.walk import swallowed

__all__ = [
    "CALL_SLOT",
    "RETURN_SLOT",
    "LIMIT",
    "ROUTE_LISTS",
    "WARN",
    "Budget",
    "Draw",
    "Restart",
    "Run",
    "Stall",
    "call_saves",
    "contexts",
    "needs",
]

LIMIT = 999
"""Dispatches in one run: the 1000th is not made."""
WARN = 900
_NO_RETURN = -1
RETURN_SLOT = {"return": 0, "return2": 1, "return_ret": 2}
_ROUTE_RETURNS = frozenset({"route", "route2", "loop_next", "walk_step", "walk_loop"})
_INTERRUPT_ENDS = frozenset(
    {"forget", "notice"} | {kind for kind in END_KINDS.values() if "int_" in kind}
)
CALL_SLOT = {"call": 0, "call_deep": 1, "call_ret": 2, "walk": 3, "route_run": 3, "call_spot": 3}
_CALL_LABEL = {"call": "call", "call_ret": "ret", "call_deep": "deep", "walk": "walk"}
ROUTE_LISTS = {"route_run": "loop", "call_spot": "node"}
_SITE = {"enter": "enter", "goto": "goto", "goto_base": "restart", "end": "end"}
_CHANNELS = range(4)


def call_saves(slot_index: int, depth: int) -> tuple[bool, int]:
    """Whether a call that returns through slot `slot_index` saves its return at `depth`, and the
    depth after it: `call` (0) saves at 0, `call_deep` (1) at 1, the others always."""
    if slot_index < 2:
        return depth == slot_index, slot_index + 1
    return True, depth


def _returns_through(end: ir.Insn) -> int:
    """The slot an `end` goes back through, _NO_RETURN for one that does not."""
    code = end.args.get("kind")
    kind = END_KINDS.get(code) if isinstance(code, int) else None
    return RETURN_SLOT.get(kind or "", 3 if kind in _ROUTE_RETURNS else _NO_RETURN)


@dataclass(frozen=True)
class Run:
    """The longest run from an entry."""

    entry: str
    """The routine it starts in, or `after <id>` for the resume point behind an enter."""
    header: str
    count: int
    """Dispatches, the yielding enter and the markers included."""
    own: int
    """The same without the run of base[0] that an interrupt's `end` goes on into."""
    path: tuple[str, ...]
    """The ids of the nodes it dispatches in order, a repeated node once per dispatch."""
    ends: str
    """enter, end, reset (falls off a routine, or calls an empty slot), loop (a second restart),
    int (an interrupt's end) or unbounded (a path that can go round without yielding)."""
    new: bool
    """Whether the path touches new or edited code."""
    unbounded: bool = False


@dataclass(frozen=True)
class Restart:
    """A path from base[0] that restarts base[0] with no yield, at a new or edited node."""

    node: str
    header: str
    path: tuple[str, ...]
    forced: bool
    """No condition or random on the path: it restarts every time."""


@dataclass(frozen=True)
class Draw:
    """A new or edited random that can run after another draw in the same run."""

    node: str
    header: str


@dataclass(frozen=True)
class Stall:
    """A new or edited random that can lead back to base[0] without a move, where the run goes round
    until the game stops it."""

    node: str
    """A branch that always does, with the draw that takes it again; or the random, when every one
    of its branches can."""
    header: str
    whole: bool


@dataclass(slots=True)
class _Site:
    kind: str
    """op, open, marker, rep_open, rep_end, enter, goto, restart, call, end or fall."""
    id: str
    new: bool
    dirty: bool = False
    """An opener whose block or one of its arms is new: its distribution is new or edited."""
    next: int = _NO_RETURN
    targets: tuple[int, ...] = ()
    node: ir.Insn | None = None
    arg: int = 0
    """A repeat's count; 1 on an opener that draws."""
    nested: bool = False
    """A random that is the first node of a branch of a random: it reads that draw."""
    arms: tuple[str, ...] = ()
    """The ids of a random's branches, as `targets` has them."""


class _State(NamedTuple):
    site: int
    rets: tuple[int, int, int, int]
    depth: int
    rem: int
    """The passes a repeat has left."""
    again: bool
    """A restart has been taken in this run."""


class _Step(NamedTuple):
    leaf: str
    """Empty when the run goes on to `nxt`; else how it ends here."""
    nxt: tuple[_State, ...]
    resume: _State | None = None
    restart: bool = False


class _Val:
    """The longest paths from a state in four channels: 0 any path to a leaf, 1 any path to an
    interrupt's end, 2 and 3 the same through new code."""

    __slots__ = ("lengths", "unb", "via")

    def __init__(self) -> None:
        self.lengths: list[int | None] = [None] * 4
        self.via: list[tuple[_State, int] | None] = [None] * 4
        self.unb: _State | None = None
        """A state on a cycle with no yield, or the next one on the way to it."""


class _Cont(NamedTuple):
    ops: int
    path: tuple[str, ...]


class _Graph:
    """A program's routines as sites: a site is one dispatch, and its `next` or `targets` the sites
    it can go to. Where a block falls through to a marker, the marker is a site."""

    def __init__(self, program: ir.Program) -> None:
        self.program = program
        self.sites: list[_Site] = []
        self.entry: dict[str, int] = {}
        self.nested: set[int] = set()
        for routine in program.routines():
            self.nested |= nested(routine.body).keys()
        self.padded: set[int] = set()
        for routine in program.routines():
            self.padded |= {id(block) for block in swallowed(routine.body)}
            fall = self._add(_Site("fall", "", routine.address is None))
            self.entry[routine.name] = self._list(routine.body, fall)

    def _add(self, site: _Site) -> int:
        self.sites.append(site)
        return len(self.sites) - 1

    def _list(self, nodes: Sequence[ir.Node], after: int) -> int:
        cur = after
        for node in reversed(nodes):
            cur = self._insn(node, cur) if isinstance(node, ir.Insn) else self._block(node, cur)
            if id(node) in self.padded:
                cur = self._add(_Site("op", node.id, node.pc is None, next=cur))
        return cur

    def _insn(self, insn: ir.Insn, nxt: int) -> int:
        name = insn.opcode.name
        kind = _SITE.get(name, "call" if name in CALL_SLOT else "op")
        return self._add(_Site(kind, insn.id, insn.pc is None, next=nxt, node=insn))

    def _block(self, block: ir.Block, after: int) -> int:
        new, shape = block.pc is None, block.opcode.shape
        dirty = new or any(arm.pc is None for arm in block.arms)
        if shape is Shape.REPEAT:
            count = block.args.get("count")
            end = self._add(_Site("rep_end", block.id, new, next=after))
            body = self._list(block.head, end)
            self.sites[end].targets = (body,)
            repeats = count if isinstance(count, int) and count >= 1 else 1
            return self._add(_Site("rep_open", block.id, new, dirty, next=body, arg=repeats))
        mark = self._add(_Site("marker", block.id, new, next=after))
        branch_targets = [self._list(block.head, mark)] if shape is Shape.IF_ELSE else []
        arms = (
            [arm for arm in block.arms if arm.args.get("weight") != 0]
            if shape is Shape.RANDOM
            else block.arms
        )
        branch_targets += [self._list(arm.body, mark) for arm in arms]
        skips = shape is Shape.SWITCH or (shape is Shape.IF_ELSE and not block.arms)
        if skips and not any(arm.sub == 2 for arm in block.arms):
            branch_targets.append(after)
        draws, inside = int(shape is Shape.RANDOM), id(block) in self.nested
        return self._add(
            _Site(
                "open",
                block.id,
                new,
                dirty,
                targets=tuple(branch_targets),
                arg=draws,
                nested=inside,
                arms=tuple(arm.id for arm in arms) if draws else (),
            )
        )


class _Walk:
    """The states one header's lists lead to: their steps, and the longest run from each."""

    def __init__(self, graph: _Graph, header: ir.Header) -> None:
        self.graph, self.header = graph, header
        self.tables = graph.program.tables()
        base = self.names(0)
        self.base0 = graph.entry.get(base[0] or "") if base else None
        self.memo: dict[_State, _Val] = {}
        self.found: list[tuple[_State, str]] = []
        """The resume points met, with the id of the enter that makes each."""
        self._seen: set[_State] = set()
        self._reads = self._slots_read()

    def names(self, field: int) -> list[str | None]:
        table_name = self.header.fields[field] if field < len(self.header.fields) else None
        if not isinstance(table_name, str) or table_name not in self.tables:
            return []
        return [
            slot_name if isinstance(slot_name, str) else None
            for slot_name in self.tables[table_name].slots
        ]

    def root(self, name: str) -> _State:
        return _State(self.graph.entry[name], (_NO_RETURN,) * 4, 0, 0, False)

    def entries(self) -> Iterator[tuple[str, _State]]:
        """The routines a run starts in: the base list and the first of each interrupt list."""
        for field_index in (
            0,
            *(slot_index for slot_index, slot_info in enumerate(SLOTS) if slot_info.interrupt),
        ):
            for index, name in enumerate(self.names(field_index)):
                if name in self.graph.entry and (field_index == 0 or index == 0):
                    yield name, self.root(name)

    def _targets(self, insn: ir.Insn) -> list[int]:
        if insn.opcode.name in ROUTE_LISTS:
            names = self.names(LISTS[ROUTE_LISTS[insn.opcode.name]])
        else:
            want = insn.opcode.name if insn.opcode.name in ("walk", "goto") else "call"
            names = [
                self.graph.program.entry(self.header, ref, self.tables)
                for ref in ir.refs(insn)
                if ref.kind == want
            ]
        return [self.graph.entry[x] for x in dict.fromkeys(names) if x in self.graph.entry]

    def _slots_read(self) -> list[int]:
        """Per site the return slots, as bits, that a run from it may go back through before a
        call fills them anew."""
        sites = self.graph.sites
        reads = [0] * len(sites)
        leads: list[list[tuple[int, int]]] = [[] for _ in sites]
        for index, site in enumerate(sites):
            restarts = site.kind in ("goto", "restart", "end")
            for target in (self.base0,) if restarts else (*site.targets, site.next):
                if target is not None and target != _NO_RETURN:
                    leads[target].append((index, 0))
            if site.node is not None and site.kind in ("goto", "call"):
                slot_index = CALL_SLOT.get(site.node.opcode.name, 0)
                filled = 1 << slot_index if slot_index > 1 else 0  # the others not at every depth
                for target in self._targets(site.node):
                    leads[target].append((index, filled))
            if site.node is not None and site.kind == "end":
                returns = _returns_through(site.node)
                reads[index] = 0 if returns == _NO_RETURN else 1 << returns
        todo = [index for index, mask in enumerate(reads) if mask]
        while todo:
            index = todo.pop()
            for before, filled in leads[index]:
                if more := reads[index] & ~filled & ~reads[before]:
                    reads[before] |= more
                    todo.append(before)
        return reads

    def _lean(self, state: _State) -> _State:
        """`state` without the returns no run from it reads: two that differ in nothing else are
        one."""
        live, todo = 0, self._reads[state.site]
        while todo:
            slot_index = (todo & -todo).bit_length() - 1
            live |= 1 << slot_index
            back = state.rets[slot_index]
            if back != _NO_RETURN:
                todo |= self._reads[back]
            todo &= ~live
        first, second, third, fourth = (
            back if live >> slot_index & 1 else _NO_RETURN
            for slot_index, back in enumerate(state.rets)
        )
        return state._replace(rets=(first, second, third, fourth))

    def step(self, state: _State) -> _Step:
        """What `state` does and the states it goes on to."""
        site = self.graph.sites[state.site]
        match site.kind:
            case "op" | "marker":
                return _Step("", (state._replace(site=site.next),))
            case "open":
                return _Step("", tuple(state._replace(site=target) for target in site.targets))
            case "rep_open":
                return _Step("", (state._replace(site=site.next, rem=site.arg - 1),))
            case "rep_end":
                if state.rem > 0:
                    return _Step("", (state._replace(site=site.targets[0], rem=state.rem - 1),))
                return _Step("", (state._replace(site=site.next),))
            case "enter":
                resume = _State(site.next, state.rets, state.depth, state.rem, False)
                return _Step("enter", (), self._lean(resume))
            case "fall":
                return _Step("reset", ())
            case "restart":
                return self._restart(state)
        assert site.node is not None
        match site.kind:
            case "goto":
                made = self._goto(state, site.node)
            case "call":
                made = self._call(state, site.node, site.next)
            case _:
                made = self._end(state, site.node)
        return made._replace(nxt=tuple(map(self._lean, made.nxt)))

    def _restart(self, state: _State) -> _Step:
        if self.base0 is None:
            return _Step("reset", ())
        if state.again:
            return _Step("loop", (), restart=True)
        return _Step("", (state._replace(site=self.base0, again=True),), restart=True)

    def _goto(self, state: _State, insn: ir.Insn) -> _Step:
        (ref,) = ir.refs(insn)  # a resolved goto names one routine
        if ref.index == 0:
            return self._restart(state)
        into = tuple(state._replace(site=target) for target in self._targets(insn))
        return _Step("", into) if into else _Step("reset", ())

    def _call(self, state: _State, insn: ir.Insn, back: int) -> _Step:
        rets_index = CALL_SLOT[insn.opcode.name]
        rets = list(state.rets)
        saves, depth = call_saves(rets_index, state.depth)
        if saves:
            rets[rets_index] = back
        into = state._replace(rets=(rets[0], rets[1], rets[2], rets[3]), depth=depth)
        out = tuple(into._replace(site=target) for target in self._targets(insn))
        if rets_index == 3:  # a route that is not armed is passed over
            out += (state._replace(site=back),)
        return _Step("", out) if out else _Step("reset", ())

    def _end(self, state: _State, insn: ir.Insn) -> _Step:
        kind_code = insn.args.get("kind")
        kind = END_KINDS.get(kind_code) if isinstance(kind_code, int) else None
        if kind == "base":
            return self._restart(state)
        if kind in _INTERRUPT_ENDS:
            return _Step("int", ())
        rets_index = _returns_through(insn)
        if rets_index == _NO_RETURN or state.rets[rets_index] == _NO_RETURN:
            return _Step("end", ())
        depth = {0: 0, 1: 1}.get(rets_index, state.depth)
        rets = tuple(
            _NO_RETURN if index == rets_index else return_site
            for index, return_site in enumerate(state.rets)
        )
        return _Step("", (state._replace(site=state.rets[rets_index], rets=rets, depth=depth),))  # type: ignore[arg-type]

    def solve(self, root: _State) -> _Val:
        """The longest paths from `root`, memoised; a walk with no recursion."""
        memo, sites = self.memo, self.graph.sites
        if root in memo:
            return memo[root]
        onstack: set[_State] = set()
        frames: list[tuple[_State, _Step, list[int]]] = []

        def push(state: _State) -> None:
            stp = self.step(state)
            if stp.resume is not None and stp.resume not in self._seen:
                self._seen.add(stp.resume)
                self.found.append((stp.resume, sites[state.site].id))
            frames.append((state, stp, [0]))
            onstack.add(state)

        push(root)
        while frames:
            state, stp, cursor = frames[-1]
            if cursor[0] < len(stp.nxt):
                next_site = stp.nxt[cursor[0]]
                cursor[0] += 1
                if next_site not in memo and next_site not in onstack:
                    push(next_site)
                continue
            frames.pop()
            onstack.discard(state)
            memo[state] = self._combine(state, stp, sites[state.site])
        return memo[root]

    def _combine(self, state: _State, stp: _Step, site: _Site) -> _Val:
        out = _Val()
        if not stp.nxt:
            lead = 1 if stp.leaf == "int" else 0
            out.lengths[lead] = 1
            out.lengths[lead + 2] = 1 if site.new else None
            return out
        for next_site in stp.nxt:
            next_value = self.memo.get(next_site)
            if next_value is None:  # still being walked: a cycle
                out.unb = out.unb or next_site
                continue
            if next_value.unb is not None:
                out.unb = out.unb or next_site
            for channel in _CHANNELS:
                src = channel & 1 if site.new else channel
                got, best = next_value.lengths[src], out.lengths[channel]
                if got is not None and (best is None or got + 1 > best):
                    out.lengths[channel], out.via[channel] = got + 1, (next_site, src)
        return out

    def path(self, state: _State, channel: int) -> tuple[tuple[str, ...], str, bool]:
        """The ids along the longest path of a channel, how it ends and whether it is new."""
        sites, ids, new = self.graph.sites, [], False
        while True:
            site = sites[state.site]
            if site.id:
                ids.append(site.id)
            new = new or site.new
            ptr = self.memo[state].via[channel]
            if ptr is None:
                return tuple(ids), self.step(state).leaf, new
            state, channel = ptr

    def cycle(self, state: _State) -> tuple[tuple[str, ...], bool]:
        """The ids from `state` to where a cycle with no yield closes, and whether it is new."""
        sites, ids, new, seen = self.graph.sites, [], False, set()
        while state not in seen:
            seen.add(state)
            site = sites[state.site]
            if site.id:
                ids.append(site.id)
            new = new or site.new
            nxt = self.memo[state].unb
            if nxt is None:
                break
            state = nxt
        return tuple(ids), new


class Budget:
    """The longest runs of a resolved program, per entry."""

    def __init__(self, program: ir.Program) -> None:
        self.graph = _Graph(program)
        self.walks = [_Walk(self.graph, header) for header in program.headers()]
        self.runs: dict[str, Run] = {}
        """The longest run per entry: each base and interrupt routine, and `after <id>` for the
        resume point behind each enter."""
        self.new: dict[str, Run] = {}
        """The same, through new or edited code only; entries with no such path are left out."""
        self._roots: list[dict[_State, str]] = []
        self._conts: list[tuple[_Cont | None, _Cont | None]] = []
        for walk in self.walks:
            self._header(walk)

    @property
    def worst(self) -> Run | None:
        return max(self.runs.values(), key=lambda run: run.count, default=None)

    def _header(self, walk: _Walk) -> None:
        roots: dict[_State, str] = {}
        self._solve(walk, [(state, name) for name, state in walk.entries()], roots)
        cont = self._cont(walk)
        for state, label in roots.items():
            self._report(walk, state, label, cont)
        self._roots.append(roots)
        self._conts.append(cont)

    @staticmethod
    def _solve(
        walk: _Walk, starts: list[tuple[_State, str]], roots: dict[_State, str]
    ) -> list[_State]:
        """Solve the starts and the resume points they lead to; the new roots, in order."""
        out: list[_State] = []
        todo = deque(starts)
        taken = len(walk.found)
        while todo:
            state, label = todo.popleft()
            if state in roots:
                continue
            roots[state] = label
            out.append(state)
            walk.solve(state)
            todo.extend((root, f"after {eid}") for root, eid in walk.found[taken:])
            taken = len(walk.found)
        return out

    @staticmethod
    def _cont(walk: _Walk) -> tuple[_Cont | None, _Cont | None]:
        """The longest run from base[0], which an interrupt's end restarts in the same run: any,
        and through new code."""
        if walk.base0 is None:
            return None, None
        state = walk.root(walk.names(0)[0] or "")
        solution = walk.solve(state)
        best: list[_Cont | None] = [None, None]
        for index, chans in enumerate(((0, 1), (2, 3))):
            got = [
                (value, channel)
                for channel in chans
                if (value := solution.lengths[channel]) is not None
            ]
            if got:
                value, channel = max(got)
                best[index] = _Cont(value, walk.path(state, channel)[0])
        return best[0], best[1]

    def _report(
        self, walk: _Walk, state: _State, label: str, cont: tuple[_Cont | None, _Cont | None]
    ) -> None:
        for out, new in ((self.runs, False), (self.new, True)):
            floor = out[label].count if label in out else -1
            if run := self._run(walk, state, label, cont, new, floor):
                out[label] = run

    @cached_property
    def direct(self) -> dict[str, Run]:
        """The longest run per entry with no restart of base[0] in it."""
        out: dict[str, Run] = {}
        for walk, roots, cont in zip(self.walks, self._roots, self._conts, strict=True):
            for state, label in roots.items():
                state = state._replace(again=True)
                walk.solve(state)
                floor = out[label].count if label in out else -1
                if run := self._run(walk, state, label, cont, False, floor):
                    out[label] = run
        return out

    @staticmethod
    def _run(
        walk: _Walk,
        state: _State,
        label: str,
        cont: tuple[_Cont | None, _Cont | None],
        new: bool,
        floor: int,
    ) -> Run | None:
        """The longest run from `state`, or with `new` the longest through new code; None unless it
        is longer than `floor`."""
        solution = walk.memo[state]
        if solution.unb is not None:
            if floor > LIMIT:
                return None
            ids, touched = walk.cycle(solution.unb)
            if new and not touched:
                return None
            return Run(
                label, walk.header.name, LIMIT + 1, LIMIT + 1, ids, "unbounded", touched, True
            )
        any_, new_ = cont
        values = solution.lengths
        cands: list[tuple[int, int | None, _Cont | None]] = (
            [(2, values[2], None), (3, values[3], any_), (1, values[1], new_)]
            if new
            else [(0, values[0], None), (1, values[1], any_)]
        )
        best: tuple[int, int, _Cont | None] | None = None
        for channel, got, tail in cands:
            if got is None or (new and channel == 1 and tail is None):
                continue
            op_count = got + (tail.ops if tail else 0)
            if best is None or op_count > best[0]:
                best = (op_count, channel, tail)
        if best is None or best[0] <= floor:
            return None
        op_count, channel, tail = best
        ids, ends, touched = walk.path(state, channel)
        own = solution.lengths[channel]
        assert own is not None
        if tail:
            ids += tail.path
        return Run(
            label,
            walk.header.name,
            op_count,
            own,
            ids,
            "int" if channel in (1, 3) else ends,
            new or touched,
        )

    @cached_property
    def restarts(self) -> list[Restart]:
        """Where base[0] can restart itself with no yield through a new or edited node."""
        found: dict[str, Restart] = {}
        sites = self.graph.sites
        if not any(site.new and site.kind in ("restart", "goto", "end") for site in sites):
            return []
        for walk in self.walks:
            if walk.base0 is None:
                continue
            key0 = (walk.root(walk.names(0)[0] or ""), False)
            parent: dict[tuple[_State, bool], tuple[_State, bool] | None] = {key0: None}
            todo = deque([key0])
            while todo:
                key = todo.popleft()
                state, decided = key
                site = sites[state.site]
                stp = walk.step(state)
                if stp.restart:
                    if site.new and site.id not in found:
                        ids = []
                        chain_key: tuple[_State, bool] | None = key
                        while chain_key is not None:
                            ids.append(sites[chain_key[0].site].id)
                            chain_key = parent[chain_key]
                        path = tuple(site_id for site_id in reversed(ids) if site_id)
                        found[site.id] = Restart(site.id, walk.header.name, path, not decided)
                    continue
                decided = decided or site.kind == "open"
                for next_site in stp.nxt:
                    if (next_site, decided) not in parent:
                        parent[(next_site, decided)] = key
                        todo.append((next_site, decided))
        return list(found.values())

    @cached_property
    def draws(self) -> list[Draw]:
        """The new or edited randoms that can run after another draw in the same run, with no
        restart of base[0] between (`stalls` is about those). A random that is the first node of a
        branch of a random reads its parent's draw, not a later one, and is not among them."""
        found: dict[str, Draw] = {}
        sites = self.graph.sites
        if not any(site.dirty and site.arg for site in sites):
            return []
        for walk, roots in zip(self.walks, self._roots, strict=True):
            seen: set[tuple[_State, bool]] = set()
            todo = deque((root, False) for root in roots)
            while todo:
                key = todo.popleft()
                if key in seen:
                    continue
                seen.add(key)
                state, drew = key
                site = sites[state.site]
                if site.kind == "open" and site.arg:
                    if drew and site.dirty and not site.nested and site.id not in found:
                        found[site.id] = Draw(site.id, walk.header.name)
                    drew = True
                stp = walk.step(state)
                if not stp.restart:
                    todo.extend((next_site, drew) for next_site in stp.nxt)
        return list(found.values())

    @cached_property
    def stalls(self) -> list[Stall]:
        """Where a new or edited random can keep base[0] restarting with no yield."""
        found: dict[str, Stall] = {}
        sites = self.graph.sites
        if not any(site.dirty and site.arms for site in sites):
            return []
        for walk in self.walks:
            if walk.base0 is None:
                continue
            todo = deque([(walk.root(walk.names(0)[0] or ""), False)])
            seen = set(todo)
            while todo:
                state, stepped = todo.popleft()
                site = sites[state.site]
                stp = walk.step(state)
                if stp.restart:
                    continue
                if site.dirty and site.arms:
                    ways = [self._ways(walk, branch, stepped) for branch in stp.nxt]
                    if all(back or bare for _, back, bare in ways):
                        found[site.id] = Stall(site.id, walk.header.name, True)
                    for arm, (leaves, _, bare) in zip(site.arms, ways, strict=True):
                        if bare and not leaves:
                            found.setdefault(arm, Stall(arm, walk.header.name, False))
                stepped = stepped or _steps_draw(site)
                for key in ((next_site, stepped) for next_site in stp.nxt):
                    if key not in seen:
                        seen.add(key)
                        todo.append(key)
        return list(found.values())

    def _ways(self, walk: _Walk, start: _State, stepped: bool) -> tuple[bool, bool, bool]:
        """Whether a run from `start` can end, and whether it can restart base[0] with the draw
        stepped and as it was; `stepped` is what it comes with."""
        ends = back = bare = False
        seen, todo = {(start, stepped)}, [(start, stepped)]
        while todo:
            state, stepped = todo.pop()
            stp = walk.step(state)
            if stp.restart:
                back, bare = back or stepped, bare or not stepped
                continue
            ends = ends or bool(stp.leaf)
            stepped = stepped or _steps_draw(self.graph.sites[state.site])
            for key in ((next_site, stepped) for next_site in stp.nxt):
                if key not in seen:
                    seen.add(key)
                    todo.append(key)
        return ends, back, bare


def _steps_draw(site: _Site) -> bool:
    return site.node is not None and site.node.opcode.name in STEPS_DRAW


_NEEDS = {
    "base": "base",
    "return": "call",
    "return2": "deep",
    "return_ret": "ret",
    "route": "node",
    "route2": "node",
    "loop_next": "loop",
    "walk_step": "walk",
    "walk_loop": "walk",
    "forget": "int_0x20",
    "notice": "int_0x20",
    **{kind: kind for kind in END_KINDS.values() if kind.startswith("int_")},
}
"""The context an end kind belongs to: the label of the list its routine runs from."""
_ENTRY_LABELS = frozenset({"base", *(slot_info.name for slot_info in SLOTS if slot_info.interrupt)})


def needs(kind: int) -> str | None:
    """The context label the end kind `kind` needs, None for a kind the game ignores."""
    name = END_KINDS.get(kind)
    return _NEEDS.get(name) if name else None


def contexts(program: ir.Program) -> dict[str, frozenset[str]]:
    """What each routine can run as, by the labels `needs` names: the lists it is in (`base`,
    `call`, `ret`, `walk`, `loop`, `node`, an interrupt's name, `deep` for any call_deep list),
    and what reaches it: a call gives the callee its own label and the caller's `base` or
    interrupt, a goto gives everything. A routine nothing reaches has none."""
    tables = program.tables()
    lab: dict[str, set[str]] = {routine.name: set() for routine in program.routines()}
    edges: dict[str, list[tuple[str, str | None]]] = {
        routine.name: [] for routine in program.routines()
    }
    for header in program.headers():
        for field_index, table_name in enumerate(header.fields):
            slot_info = slot(field_index)
            if (
                not isinstance(table_name, str)
                or table_name not in tables
                or slot_info.kind == "data"
            ):
                continue
            for slot_name in tables[table_name].slots:
                if isinstance(slot_name, str) and slot_name in lab:
                    lab[slot_name].add(
                        "deep" if slot_info.name.startswith("deep") else slot_info.name
                    )
        for routine in program.routines():
            for node in ir.walk(routine.body):
                if isinstance(node, ir.Insn):
                    edges[routine.name] += _calls(program, header, node, tables)
    todo = list(lab)
    while todo:
        name = todo.pop()
        for dst, how in edges[name]:
            if dst not in lab:  # a slot that holds data
                continue
            want = lab[name] if how is None else (lab[name] & _ENTRY_LABELS) | {how}
            if not want <= lab[dst]:
                lab[dst] |= want
                todo.append(dst)
    return {context: frozenset(names) for context, names in lab.items()}


def _calls(
    program: ir.Program, header: ir.Header, insn: ir.Insn, tables: dict[str, ir.Table]
) -> list[tuple[str, str | None]]:
    """The routines an instruction goes to under header `header`, each with the label a call gives
    it, None for a goto."""
    name = insn.opcode.name
    out: list[tuple[str, str | None]] = []
    if name in ROUTE_LISTS:
        field_index = LISTS[ROUTE_LISTS[name]]
        table_name = header.fields[field_index] if field_index < len(header.fields) else None
        for slot_name in (
            tables[table_name].slots if isinstance(table_name, str) and table_name in tables else []
        ):
            if isinstance(slot_name, str):
                out.append((slot_name, ROUTE_LISTS[name]))
    elif insn.opcode.flow in (Flow.GOTO, Flow.CALL):
        for ref in ir.refs(insn):
            found = program.entry(header, ref, tables)
            if found and ref.kind in ("goto", "call", "walk"):
                out.append((found, None if insn.opcode.flow is Flow.GOTO else _CALL_LABEL[name]))
    return out
