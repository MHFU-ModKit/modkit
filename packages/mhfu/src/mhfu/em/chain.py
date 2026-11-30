# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What a big monster does after an action: the enter-action call a pair's handler makes when it
ends, resolved to the pair it enters, with the guards on the path.

    from mhfu.em.chain import Chain
    from mhfu.em.moveset import Moveset
    ch = Chain(Moveset(game.species_overlay(75)))    # the species byte is the overlay's own unless
    given ch.pairs[1, 4].next                 # Edge(site, kind, main, id, mode, via, to, guards,
    alts) ch.enter.resolve(1, 4)              # the pairs enter(1, 4) lands in
    ch.enter.table()                    # {main: {id: pairs}} over each translator's switch
    ch.brain                            # {function: edges} for enter calls outside the handlers
    ch.predecessors()                   # {pair: pairs that hand off to it}

A handler ends by calling the species' enter-action, vtable slot ENTER_SLOT, directly, through
ENTER_ACTION or through a small helper, often as a tail call. Enter-action switches on the main
into a per-main translator that calls ACT_SET with the pair. Both hops are walked with the
species byte, the pair's own MAIN_STATE and SUB_STATE and its case arguments fixed, so the
successor is read from the code, not from a table.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property

from .. import addresses
from ..mips import Gpr, Switch
from .moveset import Facts, Moveset, Site, Walker, known, pair_facts, seed_of

__all__ = ["Chain", "Edge", "Pair", "simplify"]

ENTER_SLOT = 0x88
"""Vtable offset of the species' enter-action(entity, main, id, mode)."""
ACT_SETS = frozenset([addresses.ACT_SET, addresses.SET_AI_STATE, addresses.SET_AI_STATE_ALERT])
"""Calls that set a pair directly."""
PREDICATES = {
    addresses.CLIP_CURSOR_CROSSES: "cursor crosses {frame}",
    addresses.CLIP_CURSOR_REACHED: "cursor reached {frame}",
    addresses.BUDGET_STEP: "budget spent",
}
"""Guard names for the calls handlers branch on; `frame` is the $f12 literal."""
LOCAL_PREDICATES = {75: {addresses.EM75_COLLIDED: "collided"}}
"""Per overlay species: predicates that live in that overlay."""
Pair = tuple[int, int]


@dataclass(frozen=True)
class Edge:
    """One call that sets the next pair, with every guard set it is reached under."""

    site: int
    kind: str
    """"enter" (through enter-action) or "act_set" (the pair directly)."""
    main: int | None
    id: int | None
    mode: int | None
    via: tuple[int, ...]
    """Helpers the call sits in, outermost first."""
    targets: tuple[Pair, ...]
    """The pairs it lands in; empty when it is computed or its id enters nothing."""
    guards: tuple[str, ...]
    """The plainest guard set that reaches the call."""
    alts: tuple[tuple[str, ...], ...]
    """The other guard sets that reach it."""
    computed: bool = False
    """Where it lands is not a literal: main or id, or a pair the translator sets."""


@dataclass(frozen=True)
class Link:
    """A pair's handler and where it hands off."""

    handler: int
    args: Mapping[str, int]
    next: tuple[Edge, ...]


class Enter:
    """The species' enter-action and the translators it switches into."""

    def __init__(self, moveset: Moveset, cells: Mapping[int, int]) -> None:
        self.moveset, self.code = moveset, moveset.code
        self.cells = dict(cells)
        """Byte cells every walk takes as given: the species byte."""

    @cached_property
    def translators(self) -> frozenset[int]:
        """Functions that call ACT_SET or SET_AI_STATE themselves."""
        code = self.code
        return frozenset(
            code.function(call.site).start
            for call in code.calls
            if call.target in ACT_SETS and call.site in code.text
        )

    @cached_property
    def function(self) -> int | None:
        """The function that calls the most translators, at least two; with one translator
        and no such caller, that translator switches on the main itself."""
        callers: dict[int, set[int]] = {}
        for call in self.code.calls:
            if call.target in self.translators:
                function_start = self.code.function(call.site).start
                if function_start != call.target:
                    callers.setdefault(function_start, set()).add(call.target)
        found = sorted(
            (-len(call_sites), function_start)
            for function_start, call_sites in callers.items()
            if len(call_sites) >= 2
        )
        if found:
            return found[0][1]
        return next(iter(self.translators)) if len(self.translators) == 1 else None

    @property
    def functions(self) -> frozenset[int]:
        return frozenset() if self.function is None else frozenset([self.function])

    @cached_property
    def switch(self) -> Switch | None:
        """The switch on main in enter-action."""
        return None if self.function is None else self.moveset.switch_in(self.function)

    @cached_property
    def _walker(self) -> Walker:
        watch = dict.fromkeys(ACT_SETS, "act_set")
        return Walker(self.code, watch, depth=2, facts=known(self.cells))

    def landings(
        self, main: int, id: int, mode: int | None = None, facts: Facts | None = None
    ) -> list[Site]:
        """The ACT_SET calls enter(main, id, mode) reaches, with the guards on each path;
        `facts` are what the caller's path knows of entity cells."""
        if self.function is None:
            return []
        seed = {Gpr.a1: main, Gpr.a2: id} | ({} if mode is None else {Gpr.a3: mode})
        return self._walker.run(self.function, seed, facts)

    def resolve(
        self, main: int, id: int, mode: int | None = None, facts: Facts | None = None
    ) -> tuple[Pair, ...] | None:
        """The pairs enter(main, id, mode) can set, none for an id that enters nothing;
        None when one is not a literal."""
        pairs = set()
        for landing in self.landings(main, id, mode, facts):
            main_action, sub = landing.args[0], landing.args[1]
            if main_action is None or sub is None:
                return None
            pairs.add((main_action, sub))
        return tuple(sorted(pairs))

    def table(self) -> dict[int, dict[int, tuple[Pair, ...] | None]]:
        """{main: {id: pairs}} for the mains whose translator switches on the id."""
        out: dict[int, dict[int, tuple[Pair, ...] | None]] = {}
        if self.switch is None:
            return out
        for index, label in enumerate(self.switch.targets):
            call = self.moveset.case_call(label)
            if call is None or call.target not in self.translators:
                continue
            switch = self.moveset.switch_in(call.target)
            if switch is None:
                continue
            main = index + self.switch.first
            ids = range(switch.first, switch.first + len(switch.targets))
            out[main] = {attack_id: self.resolve(main, attack_id) for attack_id in ids}
        return out


class Chain:
    """The successor graph of one em overlay."""

    def __init__(self, moveset: Moveset, species: int | None = None) -> None:
        self.moveset, self.code = moveset, moveset.code
        self.species = moveset.ovl.species if species is None else species
        self.cells = {} if self.species is None else {addresses.ENTITY.SPECIES: self.species}
        self.enter = Enter(moveset, self.cells)

    @cached_property
    def wrappers(self) -> frozenset[int]:
        """Functions that make an enter or act_set call, or tail-call a function that does."""
        code = self.code
        found = {
            code.function(call.site).start
            for call in code.calls
            if call.target in ACT_SETS
            or call.target == addresses.ENTER_ACTION
            or call.slot == ENTER_SLOT
        }
        tails = [
            (code.function(call.site).start, code.function(call.target).start)
            for call in code.calls
            if not call.link and call.target is not None and call.target in code.text
        ]
        grew = True
        while grew:
            before = len(found)
            found |= {function_start for function_start, target in tails if target in found}
            grew = len(found) > before
        return frozenset(found)

    @cached_property
    def helpers(self) -> frozenset[int]:
        """The wrappers a handler's walk descends into: not the translators or enter-action."""
        return self.wrappers - self.enter.translators - self.enter.functions

    @cached_property
    def walker(self) -> Walker:
        names = dict(PREDICATES) | LOCAL_PREDICATES.get(self.moveset.ovl.species or -1, {})
        watch = dict.fromkeys(ACT_SETS, "act_set") | {addresses.ENTER_ACTION: "enter"}
        return Walker(
            self.code,
            watch,
            methods={ENTER_SLOT: "enter"},
            follow=self.helpers,
            depth=2,
            facts=known(self.cells),
            names=names,
        )

    def hands_off(self, function_start: int) -> bool:
        """Whether `function_start` makes an enter call itself or calls a helper that does."""
        code = self.code
        where = code.function(function_start)
        return where.start in self.wrappers or any(
            call.target is not None
            and call.target in code.text
            and code.function(call.target).start in self.helpers
            for call in code.calls
            if call.site in where
        )

    @cached_property
    def pairs(self) -> dict[Pair, Link]:
        """Every pair with a handler; `next` is empty when the handler never hands off."""
        out = {}
        for key, pair in sorted(self.moveset.pairs.items()):
            if pair.handler is None:
                continue
            sites: list[Site] = []
            if self.hands_off(pair.handler):
                sites = self.walker.run(pair.handler, seed_of(pair.args), pair_facts(pair))
            out[key] = Link(pair.handler, pair.args, self.edges(sites))
        return out

    @cached_property
    def brain(self) -> dict[int, tuple[Edge, ...]]:
        """Enter calls in functions that are neither handlers, translators nor enter-action."""
        handlers = {pair.handler for pair in self.moveset.pairs.values()}
        skip = handlers | self.enter.translators | self.enter.functions
        found = {
            function_start: self.edges(self.walker.run(function_start))
            for function_start in sorted(self.wrappers - skip)
        }
        return {function_start: edges for function_start, edges in found.items() if edges}

    def predecessors(self) -> dict[Pair, list[Pair]]:
        """{pair: the pairs whose handlers can land in it}."""
        out: dict[Pair, list[Pair]] = {}
        for key, link in self.pairs.items():
            for edge in link.next:
                for target in edge.targets:
                    if key not in out.setdefault(target, []):
                        out[target].append(key)
        return {pair: sorted(sources) for pair, sources in out.items()}

    def edges(self, sites: Iterable[Site]) -> tuple[Edge, ...]:
        """One edge per (site, landing pairs); the shortest guard set leads, the rest are alts."""
        found: dict[tuple[int, tuple[Pair, ...] | None], tuple[Site, list[tuple[str, ...]]]] = {}
        for call_site in sites:
            main, id, mode = call_site.args
            landings: tuple[Pair, ...] | None = None
            if main is not None and id is not None:
                if call_site.kind == "enter":
                    landings = self.enter.resolve(main, id, mode, dict(call_site.facts))
                else:
                    landings = ((main, id),)
            guards = simplify(call_site.guards)
            _, sets = found.setdefault((call_site.site, landings), (call_site, []))
            if guards not in sets:
                sets.append(guards)
        out = []
        for (site, landings), (call_site, sets) in found.items():
            sets.sort(key=len)
            main, id, mode = call_site.args
            alts = tuple(sets[1:])
            edge = Edge(
                site,
                call_site.kind,
                main,
                id,
                mode,
                call_site.via,
                landings or (),
                sets[0],
                alts,
                landings is None,
            )
            out.append(edge)
        return tuple(out)


def simplify(guards: Iterable[str]) -> tuple[str, ...]:
    """A path's guards, readable: a subject pinned with `==` drops its `!=` tests, and repeats
    go. A bare cell test stays."""
    guards = list(guards)
    pinned = {guard.split("==")[0] for guard in guards if "==" in guard}
    out: list[str] = []
    for guard in guards:
        if "!=" in guard and guard.split("!=")[0] in pinned:
            continue
        if guard not in out:
            out.append(guard)
    return tuple(out)
