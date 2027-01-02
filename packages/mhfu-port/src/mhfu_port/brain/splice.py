# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The donor's AI script spliced into a host row's: the `entry` routine and what it calls,
translated into MHFU nodes and set into the host's `splice` routine, as an edit set.

    donor = p3.lift(p3rd, 23)
    host = build.lift_row(fu, 75, 75)
    survey = vars.survey(host, fu.species_overlay(75))                       # which script
    variables are free spliced = splice.splice(donor, host, manifest.brain, survey,
    moves.slots(manifest)) built = build.Built.from_lift(host, spliced.edits)                    #
    vetted, laid out, packed

`Translator` needs no host: MHP3rd nodes in, MHFU nodes and findings out. `OPS` is the one table
that says what each MHP3rd opcode becomes. The code lands as follows:

- pasted: the entry's body, and a base routine it ends on with `call_base`, in place of the
  host routine's body (its leading plain instructions and its `end` stay);
- a new routine `p3_<name>` for each `call n` from pasted code, ending `end 1`;
- inlined: each `call n` from those, so no call goes deeper than one level.

A donor pair that `[brain.pairs]` maps to an own move becomes `enter OWN_MOVE_MAIN k 0`, `k` the
move's slot in `slots` (`moves.slots`, the one numbering the moves module and `mhfu_port.lua`
use); em_vhook plays that move in place of a host pair. A list there enters each item in turn. A
picker (`Move.pick`, `moves.picks`) becomes nested `if_target_in_arc lo hi`, one enter per
variant; with an own move after it, in the list or as the picker's `after`, each enter is the combo
of the variant and that move (`moves.combo_ids`: `enter OWN_COMBO_MAIN k 0`).

A donor `random` of more live arms than MHFU's 13 branches is split: an outer `random` over groups
of arms and an inner one per group. MHFU's `random` reads the entity's counter without advancing it
(`rng_step` only adds 1), so the inner reads the outer's draw, and its weights are laid out over the
outer's share of it (`draw.layout`): every arm keeps the share the one rounding gives it.

MHP3rd draws for every pick, MHFU only when a move starts. So a pass that plays nothing steps the
draw (`AGAIN`) before the host routine's `end base` leads back to the start: with the draw it had,
every further pass would take the same branch until the game stops the script.

A donor that walks out of an area takes the host's flights out too: `on_foot` in `leave`, with the
donor's own way to go as `WALK_OUT`.

With `[brain] fatigue` the donor's `if_tired`, and `if_stamina_low` at 0 (stamina 0 only precedes
tired), become the host's `if_gauge_a_low`, which the framework's fatigue helper drives
(`brain.fatigue`); no `[brain.when]` answer is asked for them. The host must leave gauge A alone.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum

from mhfu import addresses
from mhfu.findings import Finding, Level
from mhfu.overlay import Overlay
from mhfu_ai_script import budget, combat_edit, draw, edit, editset, ir, situations, walk
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.editset import Anchor, EditSet, Insert
from mhfu_ai_script.opcodes import END_CODES, END_KINDS, Shape

from .. import hosts, manifest
from ..manifest import Move
from ..p3species import GLOBAL_540
from ..ways_out import Ways
from . import cells, leave, p3, p3ops
from .leave import WALK_OUT
from .p3 import pair_in

__all__ = [
    "BUCKETS",
    "GROUP",
    "HOST_OPS",
    "MODES",
    "OPS",
    "QUERIES",
    "Graft",
    "Spliced",
    "Translator",
    "WHEN",
    "entered",
    "graft",
    "pair_in",
    "played",
    "splice",
]

Pair = manifest.Pair
GROUP = draw.ARMS - 1
"""Live arms of an inner random of a split one: the padding branch makes it `draw.ARMS`."""
BUCKETS = 5
"""Buckets of an MHFU switch_range."""
AGAIN = 13
"""Steps of the draw before the script starts again. An odd number, so that the passes come to every
draw; of those, the one that leaves the picks of the ports nearest to their donors'."""
MODES: Mapping[int, str] = {1: "if_mode2"}
"""MHP3rd's mode byte to the MHFU test that holds in that mode."""
WHEN = ("if_target_state", "if_tired", "if_stamina_low", "if_target_set")
"""The tests the manifest answers, in `[brain.when]`: MHFU has no state for them."""
TARGET_TESTS = {7: (True, "it is in the same area"), 9: (False, "it is fit to fight")}
"""What `if_target_state sel` comes to in a fight, and why: 7 asks for a target in the monster's
area, 9 for one that is laid up, by what."""
FACING = 127
"""The most degrees `if_pursuit_off_facing` takes."""
SIDE = (0, 127)
"""The arc `if_target_in_arc` tests for `if_target_side`: the target's bearing minus the facing in
0 to 127/256 of a turn, MHP3rd's bit 15 clear (its upper bound is the byte below the half)."""
HP_SHIFT = 1
"""MHP3rd's `switch_hp` case matches an HP percent at or below it, MHFU's below it (both compare
the truncated integer percent), so each case moves up by one."""
QUERIES = (int(addresses.CHARGE_QUERY_CHARGED), int(addresses.CHARGE_QUERY_COOLDOWN))
"""The `switch_query` args the framework answers for a port with `[brain] charge`."""
GAUGE = "if_gauge_a_low"
"""The host test the fatigue helper answers."""
GAUGE_A_OPS = (GAUGE, "refill_gauge_a")
"""The host ops that use gauge A."""
FATIGUE_TESTS = ("if_tired", "if_stamina_low")
"""The `[brain.when]` tests `[brain] fatigue` takes over."""
HOST_OPS = (
    "set_dest",
    "transit",
    "call_list2",
    "switch_area",
    "switch_map",
    "switch_prev_area",
    "walk",
    "route_step",
    "if_route_armed",
    "if_intent",
    "switch_intent",
    "if_travelling",
    "switch_class",
    "if_same_species_present",
    "if_flag_3a8",
    "if_flag_bd5_0",
    "if_flag_bd5_1",
    "switch_dist_spot",
)
"""Map and area ops: the host's roaming owns what they do."""

PASTE, CALLED, INLINE = range(3)
"""Where code lands: in the host routine, in a new routine, inlined into one."""


class Yields(Enum):
    NEVER = "never"
    ALWAYS = "always"
    MAYBE = "maybe"


@dataclass
class Body:
    """What a list of nodes has become so far."""

    out: list[ir.Node] = field(default_factory=list)
    latch: tuple[int, int] | None = None
    """Where in `out` the last set_latch fell, and its value."""


@dataclass(frozen=True)
class Where:
    level: int
    """PASTE, CALLED or INLINE."""
    item: str
    """The routine it lands in, for findings."""
    tail: bool
    """Nothing runs after the node in its routine."""
    call: int | None
    """The call index of the routine the node is in; None while pasting."""
    body: Body


def _text(node: p3.Node) -> str:
    if isinstance(node, p3.Leave):
        return node.opcode.mnemonic(node.sub)
    return " ".join([node.opcode.name, *map(str, node.args.values())])


def _item(where: Where | str) -> str:
    return where if isinstance(where, str) else where.item


def _degrees(turn: int) -> int:
    """1/256 of a turn in the degrees of MHFU's tests."""
    return (turn * 360 + 128) // 256


def _is_end(node: p3.Node) -> bool:
    return isinstance(node, p3.Insn) and node.opcode.code in p3ops.ENDS


class Graft(ABC):
    """A donor's code as MHFU nodes: `paste` the entry, and `routines` holds the new routines.
    What a donor's game does not change: the enters, the randoms, the findings."""

    def __init__(
        self,
        spec: manifest.Brain,
        slots: Mapping[str, int] | None = None,
        picks: Mapping[str, Move] | None = None,
        combos: Mapping[tuple[str, str], int] | None = None,
        stands: Mapping[str, int] | None = None,
    ) -> None:
        self.spec = spec
        self.slots: Mapping[str, int] = slots or {}
        """The registry slot of each own move, by name."""
        self.picks: Mapping[str, Move] = picks or {}
        """The arcs of each picker, `(lo, hi, variant)`, by name."""
        self.combos: Mapping[tuple[str, str], int] = combos or {}
        """The number of each combo of two own moves."""
        self.stands: Mapping[str, int] = stands or {}
        """The stance of `Brain.posture` each own move ends in, by name."""
        self.findings: list[Finding] = []
        self.routines: dict[str, list[ir.Node]] = {}
        """The new routines, by name."""
        self.sources: dict[str, str] = {}
        """The donor routine each new routine comes from."""
        self.uses: Counter[tuple[Pair, Pair | str]] = Counter()
        """Each enter translated, by donor pair and what it plays: a host pair or an own move's
        name."""
        self.entered: set[Pair] = set()
        """The donor pairs the routines the entry reaches enter, whether or not they are kept."""
        self.asked: set[str] = set()
        """The `[brain.when]` tests the translation looked up."""
        self.stance: int | None = None
        """The variable that keeps the rest of the last own move, once the region asks for it."""

    @abstractmethod
    def paste(self, name: str, item: str) -> list[ir.Node]:
        """The routine `name` as nodes for the host routine `item`."""

    @abstractmethod
    def origin(self, name: str) -> str | None:
        """Where the donor's routine `name` is, for a note; None when it has none."""

    def walk_out(self) -> list[ir.Node] | None:
        """What goes to the next stop of a way out of an area, for the host's script to run; None
        for a port that leaves one as its host does."""
        return None

    def add(self, where: Where | str, level: Level, code: str, text: str) -> None:
        """A finding, on the routine `where` lands in."""
        item = _item(where)
        self.findings.append(finding_at(level, code, text, None, item))

    def if_(
        self,
        where: Where | str,
        what: str,
        name: str,
        args: Sequence[int],
        then: list[ir.Node],
        other: list[ir.Node],
    ) -> list[ir.Node]:
        """An if, unless both its arms are empty."""
        if not then and not other:
            self.add(where, "info", "P3_DROPPED", f"{what}: every arm is empty")
            return []
        return [edit.if_(name, *args, then=then, else_=other or None)]

    def _enter(self, insn: p3.Insn | ir.Insn, where: Where | str) -> list[ir.Node]:
        """The `enter` of the pair's targets; one own move that has another for another stance is a
        test of that."""
        pair = pair_in(insn)
        targets = self.spec.targets(pair)
        if not targets:
            self.add(
                where, "error", "P3_PAIR_UNMAPPED", f"enter {pair[0]},{pair[1]} has no host pair"
            )
        if len(targets) != 1 or not isinstance(targets[0], str) or self.stance is None:
            return self._played(pair, targets, where)
        variants = self.spec.variants(targets[0])
        return self._by_stance(
            where, "enter", [self._played(pair, [one], where) for one in variants]
        )

    def _by_stance(
        self, where: Where | str, what: str, arms: Sequence[list[ir.Node]]
    ) -> list[ir.Node]:
        """`if_var` on the noted stance: each picks its arm, the first's the else."""
        first, *others = arms
        for index, then in enumerate(others, 1):
            assert self.stance is not None
            first = self.if_(where, what, "if_var", (self.stance, index), then, first)
        return first

    def _played(
        self, pair: Pair, targets: Sequence[Pair | str], where: Where | str
    ) -> list[ir.Node]:
        """One `enter` per target, in order; a picker is the arcs of its variants, and takes the own
        move after it, in the list or its own, along as the combo of each."""
        out: list[ir.Node] = []
        consumed = 0
        while consumed < len(targets):
            target = targets[consumed]
            if isinstance(target, str) and target in self.picks and _item(where) == WALK_OUT:
                out += self._toward_stop(pair, target, where)
                consumed += 1
            elif isinstance(target, str) and target in self.picks:
                then = targets[consumed + 1] if consumed + 1 < len(targets) else None
                nodes, took = self._pick(pair, target, then, where)
                out += nodes
                consumed += 1 + took
            else:
                out += self._play(pair, target, where)
                consumed += 1
        return out

    def _play(self, pair: Pair, target: Pair | str, where: Where | str) -> list[ir.Node]:
        """The `enter` of a host pair or an own move."""
        if isinstance(target, str):
            slot = self.slots.get(target)
            if slot is None:
                text = f"enter {pair[0]},{pair[1]} plays own move {target}, which has no slot"
                self.add(where, "error", "P3_OWN_MISSING", text)
                return []
            self.uses[pair, target] += 1
            return self.enter(target) or []
        self.uses[pair, target] += 1
        return [edit.insn("enter", *target, 0)]

    def enter(self, own_name: str) -> list[ir.Node] | None:
        """What plays the own move; None when no slot has it."""
        slot = self.slots.get(own_name)
        if slot is None:
            return None
        return [*self._stood(own_name), edit.insn("enter", addresses.OWN_MOVE_MAIN, slot, 0)]

    def _stood(self, own_name: str) -> list[ir.Node]:
        """The note of the stance the own move ends in, for the script to ask later."""
        if self.stance is None or own_name not in self.stands:
            return []
        return [edit.insn("set_var", self.stance, self.stands[own_name])]

    def _pick(
        self, pair: Pair, picker: str, then: Pair | str | None, where: Where | str
    ) -> tuple[list[ir.Node], int]:
        """A picker as nested arcs, each entering its variant, and how many targets after it that
        took in: one where every variant has a combo with `then`, else none. Where nothing comes
        after it, its own `after` is `then`."""
        arcs = sorted(self.picks[picker].pick or ())
        listed = then is not None
        then = then if listed else self.picks[picker].after
        ids = (
            {target: self.combos.get((target, then)) for _, _, target in arcs}
            if isinstance(then, str)
            else {}
        )
        together = bool(ids) and all(combo_id is not None for combo_id in ids.values())

        def enter(variant: str) -> list[ir.Node]:
            if not together:
                return self._play(pair, variant, where)
            assert isinstance(then, str) and (ident := ids[variant]) is not None
            self.uses[pair, variant] += 1
            last = self.picks.get(then)
            ways = None if last is None else last.ways
            for follower in (then,) if ways is None else ways.names:
                self.uses[pair, follower] += 1
            return [*self._stood(then), edit.insn("enter", addresses.OWN_COMBO_MAIN, ident, 0)]

        nodes = enter(arcs[-1][2])
        for low, high, variant in reversed(arcs[:-1]):
            nodes = self.if_(where, "enter", "if_target_in_arc", (low, high), enter(variant), nodes)
        return nodes, int(together and listed)

    def _toward_stop(self, pair: Pair, picker: str, where: Where | str) -> list[ir.Node]:
        """A picker on the way out of an area, where the target is the next stop: no test there asks
        which side it is on (`if_target_in_arc` takes a hunter), only how far off; a combo without a
        first move picks by the side."""
        bands = [
            (_degrees(band.off), band)
            for band in manifest.bands_of(self.picks[picker].pick or ())
            if _degrees(band.off) <= FACING
        ]

        def enter(band: manifest.Band[str]) -> list[ir.Node]:
            sides = {band.left, band.right}
            if len(sides) == 1:
                return self._play(pair, band.left, where)
            ident = self.combos.get(("", manifest.sided(band.left, band.right)))
            if ident is None:
                text = f"enter {pair[0]},{pair[1]} picks {band.left} or {band.right}, no combo"
                self.add(where, "error", "P3_OWN_MISSING", text)
                return []
            for variant in sorted(sides):
                self.uses[pair, variant] += 1
            return [*self._stood(band.left), edit.insn("enter", addresses.OWN_COMBO_MAIN, ident, 0)]

        degrees, last = bands[-1]
        nodes = enter(last)
        for nearer, band in reversed(bands[:-1]):
            test = "if_pursuit_off_facing"
            nodes, degrees = self.if_(where, "enter", test, [degrees], nodes, enter(band)), nearer
        return nodes

    def _raised(
        self, where: Where | str, values: Sequence[int], raised: Sequence[int], what: str
    ) -> None:
        for index in raised:
            text = f"{what} weight {values[index]} is raised to 1 of {draw.DRAW}"
            self.add(where, "info", "P3_WEIGHT", text)

    def _weighted(
        self,
        values: Sequence[int],
        whole: int,
        body: Callable[[int], list[ir.Node]],
        where: Where | str,
        origins: Sequence[int | None],
    ) -> list[ir.Node]:
        """A random whose weights `values` add up to `whole` or less; `body` translates an arm.
        `origins` are the donor's addresses of it and of each arm."""
        weights, raised = draw.shares(values, whole)
        if len(values) + (sum(weights) < draw.DRAW) > draw.ARMS:
            return self._split(values, weights, raised, body, where, origins)
        self._raised(where, values, raised, "random")
        bodies = [body(index) for index in range(len(values))]
        if not any(bodies):
            self.add(where, "info", "P3_DROPPED", "random: every arm is empty")
            return []
        return [self._noted(edit.random(list(zip(weights, bodies, strict=True))), origins)]

    def _noted(self, made: ir.Block, origins: Sequence[int | None]) -> ir.Block:
        """Notes on `made` and its first arms where the donor has them."""
        located: list[ir.Located] = [made, *made.arms]
        for node, pc in zip(located, origins, strict=False):
            node.origin = cells.address(self.spec.donor, pc)
        return made

    def _split(
        self,
        values: Sequence[int],
        weights: Sequence[int],
        raised: Sequence[int],
        body: Callable[[int], list[ir.Node]],
        where: Where | str,
        origins: Sequence[int | None],
    ) -> list[ir.Node]:
        """A random with more live arms than MHFU's takes: an outer random over groups of at most
        `GROUP`, each group an inner random, every one reading the same draw. `weights` are the
        arms' shares of it (`draw.shares` over all of them); `draw.layout` lays the inner weights
        out over the outer's, so no arm falls outside its group's band. A group of one arm is its
        body."""
        count = -(-len(values) // GROUP)
        size = -(-len(values) // count)
        cuts = range(0, len(values), size)
        if len(cuts) + (sum(weights) < draw.DRAW) > draw.ARMS:
            text = (
                f"random has {len(values)} live arms, a split over {len(cuts)} groups is too wide"
            )
            self.add(where, "error", "P3_WIDE", text)
            return []
        self._raised(where, values, raised, "random")
        placed = draw.layout([weights[start : start + size] for start in cuts])
        pick_origin, *arm_origins = origins
        outer: list[int | None] = [pick_origin]
        branches: list[tuple[int, list[ir.Node]]] = []
        for start, (weight, inner) in zip(cuts, placed, strict=True):
            bodies = [body(index) for index in range(len(values))[start : start + size]]
            within = arm_origins[start : start + size]
            outer.append(within[0] if len(bodies) == 1 else None)
            pick: list[ir.Node] = []
            if len(bodies) == 1:
                pick = bodies[0]
            elif any(bodies):
                made = edit.random(list(zip(inner, bodies, strict=True)))
                pick.append(self._noted(made, [None, *within]))
            branches.append((weight, pick))
        if not any(pick for _, pick in branches):
            self.add(where, "info", "P3_DROPPED", "random: every arm is empty")
            return []
        text = f"random with {len(values)} live arms is split into {len(cuts)} inner randoms"
        self.add(where, "info", "P3_SPLIT", text)
        return [self._noted(edit.random(branches), outer)]


class Translator(Graft):
    """MHP3rd nodes as MHFU nodes: `paste` the entry, and `routines` holds the new routines."""

    def __init__(
        self,
        donor: p3.Brain,
        spec: manifest.Brain,
        survey: Mapping[int, script_vars.Var] | None = None,
        slots: Mapping[str, int] | None = None,
        picks: Mapping[str, Move] | None = None,
        combos: Mapping[tuple[str, str], int] | None = None,
        stands: Mapping[str, int] | None = None,
    ) -> None:
        super().__init__(spec, slots, picks, combos, stands)
        self.donor, self.survey = donor, survey
        self.var: int | None = None
        """The history variable, once the region is known to read the call before."""
        self.wide: set[str] = set()
        """The donor routines with a branch too long for the game's scan once what they call is
        inlined: pasted where they are called."""
        self._stack: list[str] = []
        self._placed: dict[int, ir.Located] = {}
        """The history reads whose routine has noted its call, by `id` (held, so no other node
        takes it): a routine that inlines one sees a call there, no read of its own."""

    # ---- entry

    def origin(self, name: str) -> str | None:
        """`Graft.origin`: the monster and its overlay's address."""
        routine = self.donor.routines.get(name)
        return f"MHP3rd {self.donor.id} {name} 0x{routine.address:08X}" if routine else None

    def paste(self, name: str, item: str) -> list[ir.Node]:
        """The routine `name` as nodes for the host routine `item`."""
        self.scan(name, item)
        return self.pasted(name, item)

    def walk_out(self) -> list[ir.Node] | None:
        """`Graft.walk_out`: all in one routine, after `paste` has looked at it too."""
        leaving = self.spec.leaving
        if leaving is None:
            return None
        body = self.donor.routines[leaving.entry].body
        return [*self.run(body, INLINE, WALK_OUT, True), edit.insn("end", END_CODES["route"])]

    def scan(self, name: str, item: str) -> None:
        """What the entry and the way out of an area reach: routines that do not decode, the pairs
        entered, and a read of the call before or of the posture, which need a variable each."""
        reads = asks = False
        posture = self.spec.posture
        leaving = self.spec.leaving
        way_out = (leaving.entry,) if leaving else ()
        for routine in p3.reached(self.donor, name, *way_out):
            for problem in routine.problems:
                text = f"{routine.name} does not decode: {problem}"
                self.add(item, "error", "P3_UNSUPPORTED", text)
            for node in p3.walk(routine.body):
                if not isinstance(node, p3.Insn | p3.Block):
                    continue
                reads = reads or node.opcode.name == "switch_prev_call"
                if posture is not None and node.opcode.name == "switch_query":
                    asks = asks or node.args["arg"] == posture.query
                if node.opcode.name == "enter":
                    self.entered.add((node.args["main"], node.args["sub"]))
        if reads:
            self.var = self.history_var(item)
        if asks:
            self.stance = self.free_var(item, "P3_POSTURE", "posture")

    def history_var(self, item: str) -> int | None:
        """The variable that keeps the last call: the manifest's, which the survey may doubt, else
        the host's first free one."""
        want, survey = self.spec.history, self.survey
        if want is not None:
            variable = None if survey is None else survey.get(want)
            if variable is not None and variable.kind is not script_vars.Kind.FREE:
                text = (
                    f"brain.history {want} is not free ({variable.kind}): "
                    f"{'; '.join(variable.reasons)}"
                )
                self.add(item, "warning", "P3_HISTORY", text)
            return want
        if survey is None:
            self.add(
                item, "error", "P3_HISTORY", "switch_prev_call needs brain.history, a script var"
            )
            return None
        return self.free_var(item, "P3_HISTORY", "call history")

    def free_var(self, item: str, code: str, what: str) -> int | None:
        """The host's first free variable the translation does not use yet, for `what`."""
        survey = self.survey or {}
        free = next((one for one in script_vars.free(survey) if one != self.var), None)
        if free is None:
            kinds = ", ".join(f"{variable.number} {variable.kind}" for variable in survey.values())
            self.add(item, "error", code, f"no script variable is free for the {what}: {kinds}")
            return None
        self.add(item, "info", code, f"the {what} is script variable {free}, the first free one")
        return free

    def pasted(self, name: str, item: str) -> list[ir.Node]:
        if name in self._stack:
            self.add(item, "error", "P3_UNSUPPORTED", f"{name} pastes itself")
            return []
        self._stack.append(name)
        try:
            return self.run(self.donor.routines[name].body, PASTE, item, True)
        finally:
            self._stack.pop()

    def routine(self, name: str, index: int, item: str) -> str | None:
        """The label of the new routine for donor routine `name`, made on first use; None for one
        in `wide` too."""
        label = f"p3_{name}"
        if label in self.routines:
            return label
        if name in self.wide:
            return None
        if name in self._stack:
            self.add(item, "error", "P3_UNSUPPORTED", f"{name} calls itself")
            return None
        self._stack.append(name)
        said, uses = len(self.findings), self.uses.copy()
        try:
            body = self.callee(name, index, CALLED, label)
        finally:
            self._stack.pop()
        if _longest(body) >= walk.GUARD:
            self.wide.add(name)
            self.findings[said:], self.uses = [], uses
            return None
        self.routines[label] = [*body, edit.insn("end", 1)]
        self.sources[label] = name
        return label

    def callee(self, name: str, index: int, level: int, item: str) -> list[ir.Node]:
        """A called routine's body, which notes the call in the history variable."""
        out = self.run(self.donor.routines[name].body, level, item, True, index)
        return out if self.var is None else self.noted(out, index, item)

    def noted(self, nodes: list[ir.Node], index: int, item: str) -> list[ir.Node]:
        """`nodes`, a routine's body, with `set_var H index` first on every path, but after a read
        of the history (an `if_var` on H, from `_prev`), whose arms follow it: the variable holds
        the call before the newest until then. Right while no call precedes the read in the
        routine, which a call would make the newest (`P3_HISTORY` warns); two reads in a row
        break it too, the second seeing the first's note (an error). A routine inlined into this
        one is a call, whatever it reads."""
        var = self.var
        assert var is not None

        def note() -> ir.Node:
            return edit.insn("set_var", var, index)

        def is_read(node: ir.Located) -> bool:
            return (
                isinstance(node, ir.Block)
                and node.opcode.name == "if_var"
                and node.args.get("var") == var
            )

        def reads(nodes: Sequence[ir.Node]) -> bool:
            return any(is_read(node) and id(node) not in self._placed for node in ir.walk(nodes))

        def calls(nodes: Sequence[ir.Node]) -> bool:
            return any(
                isinstance(node, ir.Insn)
                and (
                    node.opcode.name == "call"
                    or (node.opcode.name == "set_var" and node.args.get("var") == var)
                )
                for node in ir.walk(nodes)
            )

        def place(nodes: list[ir.Node]) -> list[ir.Node]:
            position = next((index for index, node in enumerate(nodes) if reads([node])), None)
            if position is None:
                return [note(), *nodes]
            if calls(nodes[:position]):
                text = "a call runs before switch_prev_call: it reads that call, MHP3rd this one"
                self.add(item, "warning", "P3_HISTORY", text)
            if reads(nodes[position + 1 :]):
                text = "switch_prev_call twice in a row: the second would read the first's note"
                self.add(item, "error", "P3_HISTORY", text)
            return [*nodes[:position], sink(nodes[position]), *nodes[position + 1 :]]

        def sink(node: ir.Node) -> ir.Node:
            """The note on each path through the block that does not read."""
            assert isinstance(node, ir.Block)
            if node.opcode.shape is Shape.IF_ELSE:
                node.head = place(node.head)
                if not node.arms:
                    node.arms.append(ir.Arm(1, {}, []))
            for arm in node.arms:
                arm.body = place(arm.body)
            if node.opcode.shape is Shape.SWITCH and not any(arm.sub == 2 for arm in node.arms):
                node.arms.append(ir.Arm(2, {}, [note()]))
            return node

        out = place(nodes)
        self._placed |= {id(node): node for node in ir.walk(out) if is_read(node)}
        return out

    # ---- nodes

    def run(
        self,
        nodes: Sequence[p3.Node],
        level: int,
        item: str,
        tail: bool,
        call: int | None = None,
    ) -> list[ir.Node]:
        body = Body()
        for index, node in enumerate(nodes):
            last = tail and all(_is_end(node) for node in nodes[index + 1 :])
            body.out += self.node(node, Where(level, item, last, call, body))
        return body.out

    def sub(self, nodes: Sequence[p3.Node], where: Where) -> list[ir.Node]:
        """A block's body, where its own node was."""
        return self.run(nodes, where.level, where.item, where.tail, where.call)

    def node(self, node: p3.Node, where: Where) -> list[ir.Node]:
        if isinstance(node, p3.Leave):
            self.add(
                where, "error", "P3_UNSUPPORTED", f"{node.opcode.mnemonic(node.sub)} leaves a loop"
            )
            return []
        handler = OPS.get(node.opcode.name)
        if handler is None:
            self.add(
                where, "error", "P3_UNSUPPORTED", f"{node.opcode.name} has no MHFU counterpart"
            )
            return []
        out: list[ir.Node] = handler(self, node, where)
        made = next((one for one in out if isinstance(one, ir.Block)), None)
        if made is not None and made.origin is None:
            made.origin = cells.address(self.spec.donor, node.pc)
        return out

    def fold(self, node: p3.Block, where: Where, answer: bool, why: str) -> list[ir.Node]:
        """An if whose test is decided: the arm it takes, in its place."""
        then, other = p3.branches(node)
        keep, drop, name = (then, other, "else") if answer else (other, then, "then")
        if drop:
            text = f"{_text(node)} taken as {answer} ({why}): its {name} arm is dropped"
            first = f"{p3.count(drop)} instructions, first {_text(drop[0])}"
            self.add(where, "warning", "P3_FOLDED", f"{text} ({first})")
        return self.sub(keep, where)

    def yields(self, nodes: Sequence[ir.Node]) -> Yields:
        """Whether running `nodes` ends in a yield."""
        found = [self._yields(node) for node in nodes]
        if Yields.ALWAYS in found:
            return Yields.ALWAYS
        return Yields.MAYBE if Yields.MAYBE in found else Yields.NEVER

    def _yields(self, node: ir.Node) -> Yields:
        if isinstance(node, ir.Insn):
            label = node.args.get("routine")
            if node.opcode.name == "call" and isinstance(label, ir.Sym):
                return (
                    self.yields(self.routines[label.label])
                    if label.label in self.routines
                    else Yields.MAYBE
                )
            return Yields.ALWAYS if node.opcode.name == "enter" else Yields.NEVER
        ways = [self.yields(arm.body) for arm in node.arms]
        if node.opcode.shape is Shape.IF_ELSE:
            ways += [self.yields(node.head)] + ([] if node.arms else [Yields.NEVER])
        if all(way is Yields.ALWAYS for way in ways):
            return Yields.ALWAYS
        return Yields.NEVER if all(way is Yields.NEVER for way in ways) else Yields.MAYBE

    # ---- ops

    def _end(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        if not where.tail:
            self.add(where, "error", "P3_UNSUPPORTED", "end before the end of the routine")
        return []

    def _nop(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        return []

    def _call(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        index = node.args["routine"]
        name = self.donor.entry(p3ops.CALL, index)
        if name is None:
            self.add(where, "error", "P3_UNSUPPORTED", f"call {index}: the slot is empty")
            return []
        level = INLINE
        if where.level == PASTE:
            if (label := self.routine(name, index, where.item)) is not None:
                return [edit.insn("call", ir.Sym(label))]
            if name not in self.wide:
                return []
            level = PASTE  # what it calls stays a call there
        if name in self._stack:
            self.add(where, "error", "P3_UNSUPPORTED", f"{name} calls itself")
            return []
        self._stack.append(name)
        try:
            return self.callee(name, index, level, where.item)
        finally:
            self._stack.pop()

    def _call_base(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        index = node.args["routine"]
        name = self.donor.entry(p3ops.BASE, index)
        if where.level != PASTE or where.call is not None or not where.tail or name is None:
            why = "the slot is empty" if name is None else "only a last call_base is pasted"
            self.add(where, "error", "P3_UNSUPPORTED", f"call_base {index}: {why}")
            return []
        return self.pasted(name, where.item)

    def _random(self, node: p3.Block, where: Where) -> list[ir.Node]:
        live = [arm for arm in node.arms if arm.value]
        values = [arm.value or 0 for arm in live]
        origins = [node.pc, *(arm.pc for arm in live)]
        return self._weighted(
            values, 100, lambda index: self.sub(live[index].body, where), where, origins
        )

    def _clone(self, nodes: list[ir.Node]) -> list[ir.Node]:
        """Copies of translated `nodes`, the history reads among them still noted."""
        out = edit.clone(nodes)
        for left, right in zip(ir.walk(nodes), ir.walk(out), strict=True):
            if id(left) in self._placed:
                self._placed[id(right)] = right
        return out

    def _range(self, node: p3.Block, where: Where) -> list[ir.Node]:
        cases: dict[int, list[ir.Node]] = {}
        default: list[ir.Node] = []
        for arm in node.arms:
            body = self.sub(arm.body, where)
            if arm.sub == p3ops.CASE and arm.value is not None:
                cases.setdefault(arm.value, body)
            else:
                default = body
        top = max(cases, default=-1)
        if top + 2 > BUCKETS:
            self.add(
                where,
                "error",
                "P3_WIDE",
                f"switch_range has cases up to {top}, MHFU has {BUCKETS} buckets",
            )
            return []
        buckets = []
        for bucket in range(top + 1):
            if bucket not in cases:
                self.add(
                    where,
                    "info",
                    "P3_DROPPED",
                    f"switch_range has no case {bucket}: it takes the default's body",
                )
            buckets.append(cases[bucket] if bucket in cases else self._clone(default))
        buckets.append(default)
        if not any(buckets):
            self.add(where, "info", "P3_DROPPED", "switch_range: every arm is empty")
            return []
        return [edit.switch("switch_range", cases=[(bucket,) for bucket in buckets])]

    def _cases(
        self, node: p3.Block, where: Where, bound: bool, shift: int = 0
    ) -> tuple[list[tuple[int, list[ir.Node]]], list[ir.Node]]:
        """A switch's cases, translated and ascending, and its default. A case no value reaches is
        dropped before it is translated: with `bound` (the first limit above the value wins) one
        at or under an earlier case, else one that repeats a value. `shift` moves each value up."""
        cases: dict[int, list[ir.Node]] = {}
        default: list[ir.Node] = []
        top = -1
        for arm in node.arms:
            if arm.sub != p3ops.CASE or arm.value is None:
                default = self.sub(arm.body, where)
                continue
            value = min(arm.value + shift, 0xFF)
            if value <= top if bound else value in cases:
                self.add(
                    where,
                    "info",
                    "P3_DROPPED",
                    f"{node.opcode.name} case {arm.value} is never reached",
                )
                continue
            cases[value] = self.sub(arm.body, where)
            top = max(top, value)
        return sorted(cases.items()), default

    def _switch(
        self, node: p3.Block, where: Where, *args: int, bound: bool = True, shift: int = 0
    ) -> list[ir.Node]:
        """A switch of the same name on the host, its cases kept in step."""
        cases, default = self._cases(node, where, bound, shift)
        if not default and not any(body for _, body in cases):
            self.add(where, "info", "P3_DROPPED", f"{node.opcode.name}: every arm is empty")
            return []
        return [edit.switch(node.opcode.name, *args, cases=cases, default=default or None)]

    def _answer(
        self, node: p3.Block, where: Where, value: int, why: str, say: bool = False
    ) -> list[ir.Node]:
        """A switch whose value is taken as `value`: the case with it, else the default, in its
        place; the arms with code that go are named (a note even when none does, with `say`)."""
        keep = p3.taken(node, value)
        gone = [arm for arm in node.arms if arm is not keep and arm.body]
        if gone:
            names = ", ".join(
                f"{f'case {arm.value}' if arm.sub == p3ops.CASE else 'default'} "
                f"({p3.count(arm.body)} instructions, first {_text(arm.body[0])})"
                for arm in gone
            )
            text = f"{_text(node)} taken as answer {value} ({why}): arms dropped: {names}"
            self.add(where, "warning", "P3_FOLDED", text)
        elif say:
            self.add(where, "info", "P3_FOLDED", f"{_text(node)} taken as answer {value} ({why})")
        return self.sub(keep.body, where) if keep else []

    def _query(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The host's `switch_query` on an arg the charge helper answers, a test of the variable on
        the one that asks for the posture; any other is folded, to 0 where `[brain.queries]` has no
        answer."""
        arg = node.args["arg"]
        posture = self.spec.posture
        if posture is not None and arg == posture.query:
            if self.stance is None:
                return []
            arms = (p3.taken(node, answer) for answer in posture.answers)
            bodies = [self.sub(arm.body, where) if arm else [] for arm in arms]
            return self._by_stance(where, node.opcode.name, bodies)
        if self.spec.charge and arg in QUERIES:
            return self._switch(node, where, arg, bound=False)
        if (answer := self.spec.queries.get(str(arg))) is not None:
            return self._answer(node, where, answer, "its answer in a plain fight")
        why = "no charge helper" if not self.spec.charge else "the helper does not answer it"
        return self._answer(node, where, 0, why)

    def _dist(self, node: p3.Block, where: Where) -> list[ir.Node]:
        return self._switch(node, where)

    def _health(self, node: p3.Block, where: Where) -> list[ir.Node]:
        return self._switch(node, where, shift=HP_SHIFT)

    def _hp_low(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The host's own low HP is another percent: a switch on the donor's."""
        then, other = (self.sub(arm, where) for arm in p3.branches(node))
        if self.spec.leaving is None:
            self.add(where, "error", "P3_UNSUPPORTED", f"{_text(node)}: the percent is not known")
            return []
        if not then and not other:
            self.add(where, "info", "P3_DROPPED", f"{_text(node)}: every arm is empty")
            return []
        cases = [(self.spec.leaving.low_hp + HP_SHIFT, then)]
        return [edit.switch("switch_hp", cases=cases, default=other or None)]

    def _leaves(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        """The mark that the monster is on its way out, which the host's engine keeps itself."""
        return [] if where.item == WALK_OUT else self._host(node, where)

    def _side(self, node: p3.Block, where: Where) -> list[ir.Node]:
        return self._arc(node, where, SIDE)

    def _in_arc(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The host's test of the same name: both take `lo << 8` to `hi << 8`, ends included."""
        return self._arc(node, where, (node.args["lo"], node.args["hi"]))

    def _arc(self, node: p3.Block, where: Where, arc: tuple[int, int]) -> list[ir.Node]:
        then, other = p3.branches(node)
        return self.if_(
            where,
            node.opcode.name,
            "if_target_in_arc",
            arc,
            self.sub(then, where),
            self.sub(other, where),
        )

    def _global_540(self, node: p3.Block, where: Where) -> list[ir.Node]:
        return self._answer(node, where, GLOBAL_540, "the host has no such word", say=True)

    def _mode(self, node: p3.Block, where: Where) -> list[ir.Node]:
        cases: list[tuple[int, list[ir.Node]]] = []
        out: list[ir.Node] = []
        for arm in node.arms:
            body = self.sub(arm.body, where)
            if arm.sub == p3ops.CASE and arm.value is not None:
                cases.append((arm.value, body))
            else:
                out = body
        for value, then in reversed(cases):
            if value not in MODES:
                self.add(
                    where, "error", "P3_UNSUPPORTED", f"switch_mode case {value} has no MHFU mode"
                )
                continue
            out = self.if_(where, "switch_mode", MODES[value], [], then, out)
        return out

    def _enraged(self, node: p3.Block, where: Where) -> list[ir.Node]:
        then, other = p3.branches(node)
        return self.if_(
            where, node.opcode.name, "if_enraged", [], self.sub(then, where), self.sub(other, where)
        )

    def _facing(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The MHFU tests are for outside the cone, so the arms swap."""
        inside, outside = p3.branches(node)
        ang = node.args["ang"]
        deg = _degrees(ang)
        name = "if_pursuit_off_facing"
        if deg > FACING:
            name = "if_off_facing"
            text = f"if_facing {ang} is {deg} degrees, over the {FACING} of if_pursuit_off_facing"
            self.add(where, "warning", "P3_APPROX", f"{text}: if_off_facing tests the hunter")
        out = self.sub(outside, where)
        return self.if_(
            where, node.opcode.name, name, [min(deg, 255)], out, self.sub(inside, where)
        )

    def _gauge(self, node: p3.Block) -> bool:
        """Whether the fatigue helper answers this test."""
        if not self.spec.fatigue:
            return False
        return node.opcode.name == "if_tired" or (
            node.opcode.name == "if_stamina_low" and node.args["pct10"] == 0
        )

    def _when(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The host's gauge A where the helper answers; else the manifest's answer, none being
        needed when neither arm comes to anything."""
        if self._gauge(node):
            then, other = p3.branches(node)
            return self.if_(
                where, node.opcode.name, GAUGE, [], self.sub(then, where), self.sub(other, where)
            )
        if node.opcode.name == "if_target_state" and node.args["sel"] in TARGET_TESTS:
            return self.fold(node, where, *TARGET_TESTS[node.args["sel"]])
        self.asked.add(node.opcode.name)
        answer = self.spec.when.get(node.opcode.name)
        if answer is not None:
            return self.fold(node, where, answer, f"when.{node.opcode.name}")
        if not any(self.sub(arm, where) for arm in p3.branches(node)):
            self.add(where, "info", "P3_DROPPED", f"{_text(node)}: every arm is empty")
            return []
        self.add(
            where,
            "error",
            "P3_UNDECIDED",
            f"{node.opcode.name} has no host state: set when.{node.opcode.name}",
        )
        return []

    def _near(self, node: p3.Block, where: Where) -> list[ir.Node]:
        return self.fold(node, where, False, "the host has no stage objects")

    def _target(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        if any(node.args.values()):
            self.add(
                where, "error", "P3_UNSUPPORTED", f"{_text(node)}: only set_target 0 0 0 is dropped"
            )
        else:
            self.add(
                where, "info", "P3_DROPPED", f"{_text(node)}: the host picked its target before"
            )
        return []

    def _set_latch(self, node: p3.Insn, where: Where) -> list[ir.Node]:
        where.body.latch = (len(where.body.out), node.args["value"])
        return []

    def _latch(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """The latch is zero once something yielded since the set_latch, its value before."""
        if where.body.latch is None:
            self.add(
                where, "error", "P3_LATCH", "switch_latch has no set_latch before it in its block"
            )
            return []
        start, value = where.body.latch
        since = self.yields(where.body.out[start:])
        if since is Yields.MAYBE:
            self.add(
                where, "error", "P3_LATCH", "something between set_latch and switch_latch may yield"
            )
            return []
        want = 0 if since is Yields.ALWAYS else value
        arms = [arm for arm in node.arms if arm.sub == p3ops.CASE and arm.value == want]
        arms = arms or [arm for arm in node.arms if arm.sub != p3ops.CASE]
        return self.sub(arms[0].body if arms else [], where)

    def _prev(self, node: p3.Block, where: Where) -> list[ir.Node]:
        """`if_var` on the history, case by case; `noted` puts each arm's note first."""
        if where.call is None:
            self.add(
                where, "error", "P3_HISTORY", "switch_prev_call is only read in a called routine"
            )
            return []
        if self.var is None:
            return []
        cases: list[tuple[int, list[ir.Node]]] = []
        out: list[ir.Node] = []
        for arm in node.arms:
            body = self.sub(arm.body, where)
            if arm.sub == p3ops.CASE and arm.value is not None:
                cases.append((arm.value, body))
            else:
                out = body
        for value, then in reversed(cases):
            out = [edit.if_("if_var", self.var, value, then=then, else_=out)]
        return out

    def _host(self, node: p3.Insn | p3.Block, where: Where) -> list[ir.Node]:
        self.add(where, "error", "P3_HOST_OP", f"{node.opcode.name}: the host's roaming owns it")
        return []


OPS: Mapping[str, Callable[..., list[ir.Node]]] = {
    "enter": Translator._enter,
    "end": Translator._end,
    "end_alias": Translator._end,
    "nop": Translator._nop,
    "call": Translator._call,
    "call_base": Translator._call_base,
    "random": Translator._random,
    "switch_range": Translator._range,
    "switch_mode": Translator._mode,
    "if_enraged": Translator._enraged,
    "if_facing": Translator._facing,
    "if_target_side": Translator._side,
    "if_target_in_arc": Translator._in_arc,
    "switch_query": Translator._query,
    "switch_dist": Translator._dist,
    "switch_hp": Translator._health,
    "if_hp_low": Translator._hp_low,
    "set_flag_eb8": Translator._leaves,
    "switch_global_540": Translator._global_540,
    "if_object_near": Translator._near,
    "set_target": Translator._target,
    "set_latch": Translator._set_latch,
    "switch_latch": Translator._latch,
    "switch_prev_call": Translator._prev,
    **dict.fromkeys(WHEN, Translator._when),
    **dict.fromkeys(HOST_OPS, Translator._host),
}
"""What each MHP3rd opcode becomes, by name: a method of Translator. Nothing else classifies
ops; one that is not here is P3_UNSUPPORTED."""


@dataclass
class Spliced:
    edits: EditSet
    """The host row's edits: the splice routine's new body and the new routines."""
    findings: list[Finding]
    routines: dict[str, str]
    """Each new routine's name, and the donor routine it comes from."""
    uses: dict[tuple[Pair, Pair | str], int] = field(default_factory=dict)
    """Each donor pair entered, with the host pair or own move (its name) it became, and how
    often."""
    slots: dict[str, int] = field(default_factory=dict)
    """The slot of each own move the enters name."""
    moves: cells.Moves = field(default_factory=dict)
    """What a combo can play of the port's own."""


def _steps_over(nodes: Sequence[ir.Node]) -> int:
    """The steps the game's scan takes over `nodes` at most, each random with its `rng_step2`."""
    return sum(
        1
        if isinstance(node, ir.Insn)
        else 3 + _steps_over(node.head) + sum(1 + _steps_over(arm.body) for arm in node.arms)
        for node in nodes
    )


def _longest(nodes: Sequence[ir.Node]) -> int:
    """The most steps between two markers of a block in `nodes`, the second one included."""
    blocks = (node for node in ir.walk(nodes) if isinstance(node, ir.Block))
    bodies = (body for node in blocks for body in (node.head, *(arm.body for arm in node.arms)))
    return max((1 + _steps_over(body) for body in bodies), default=0)


def _home(nodes: list[ir.Node], target: ir.Located) -> list[ir.Node] | None:
    """The list of nodes, `nodes` or one under it, that holds `target` itself."""
    if any(node is target for node in nodes):
        return nodes
    for node in nodes:
        if isinstance(node, ir.Block):
            for body in (node.head, *(arm.body for arm in node.arms)):
                if (found := _home(body, target)) is not None:
                    return found
    return None


def _steps(host: ir.Program, edits: EditSet) -> None:
    """A random that can follow another draw in a run is preceded by `rng_step2`, as the host's
    own picks are: the draws are found on the program the edits make. One that is the first node
    of an arm of a random is not: it reads its parent's draw, which `draw.layout` counts on."""
    applied = editset.apply(host, edits)
    if not applied.ok:
        return
    todo = []
    for site in budget.Budget(applied.program).draws:
        key, _, suffix = site.node.rpartition(".")
        nodes = edits.inserts[key].nodes if key in edits.inserts else edits.routines.get(key)
        if nodes is None or not suffix.isdecimal():
            continue
        found = list(edit.everything(nodes))[int(suffix)]
        if (home := _home(nodes, found)) is not None:
            todo.append((home, found))
    for home, found in todo:
        home.insert(
            next(index for index, node in enumerate(home) if node is found), edit.insn("rng_step2")
        )


def played(
    donor: p3.Brain, spec: manifest.Brain, survey: Mapping[int, script_vars.Var] | None
) -> set[Pair]:
    """The donor pairs the translation of `spec.entry` enters once it has folded what the host
    cannot ask, whatever `spec.pairs` makes of them."""
    if spec.entry not in donor.routines:
        return set()
    scout = Translator(donor, spec, survey)
    scout.scan(spec.entry, spec.splice)
    slots = {manifest.own_name(pair): slot for slot, pair in enumerate(sorted(scout.entered))}
    every: dict[str, manifest.Plays] = {
        f"{main},{sub}": manifest.OWN for main, sub in scout.entered
    }
    translator = Translator(donor, replace(spec, pairs=every), survey, slots)
    translator.paste(spec.entry, spec.splice)
    translator.walk_out()
    return {pair for pair, _ in translator.uses}


def entered(donor: p3.Brain, name: str) -> set[Pair]:
    """The pairs the donor's routine `name` and all it calls enter."""
    return {
        pair_in(node)
        for routine in p3.reached(donor, name)
        for node in p3.walk(routine.body)
        if isinstance(node, p3.Insn) and node.opcode.name == "enter"
    }


def splice(
    donor: p3.Brain,
    host: ir.Program,
    spec: manifest.Brain,
    survey: Mapping[int, script_vars.Var] | None = None,
    slots: Mapping[str, int] | None = None,
    overlay: Overlay | None = None,
    named: Collection[Pair] = (),
    picks: Mapping[str, Move] | None = None,
    combos: Mapping[tuple[str, str], int] | None = None,
    stands: Mapping[str, int] | None = None,
    ways: Ways | None = None,
) -> Spliced:
    """The host's `spec.splice` routine with the donor's `spec.entry` in its place, as edits to
    `host`; `findings` say what could not carry over, an error that it cannot be built. `survey`
    (`vars.survey` of the host) picks the call history's variable when `spec.history` is None;
    `slots` (`moves.slots`) numbers the own moves that `spec.pairs` plays, `picks` and `combos`
    (`moves.picks`, `moves.combo_ids`) the pickers and the combos of them, `stands`
    (`moves.stands`) the stance each ends in; `overlay` (the host's
    species overlay) lets `spec.fatigue` see whether its code drains gauge A; `ways`
    (`leave.ways`) are the host's for `spec.leaving`."""
    return graft(
        host, Translator(donor, spec, survey, slots, picks, combos, stands), overlay, named, ways
    )


def _targets(host: ir.Program, name: str) -> list[ir.Routine]:
    """The host routine `name` and, when it is the first header's, the ones the other headers (map
    types) have in the same list slot."""
    twin = re.compile(rf"(h\d+_)?{re.escape(name)}")
    found = [routine for routine in host.routines() if twin.fullmatch(routine.name)]
    return found if any(routine.name == name for routine in found) else []


def graft(
    host: ir.Program,
    translator: Graft,
    overlay: Overlay | None = None,
    named: Collection[Pair] = (),
    ways: Ways | None = None,
) -> Spliced:
    """`splice` for any donor: `translator`'s entry in place of `spec.splice`, on every map."""
    spec = translator.spec
    edits = EditSet.from_lift(host)
    targets = _targets(host, spec.splice)
    if not targets:
        text = f"the host has no routine {spec.splice or 'known for combat'}"
        if not spec.splice and host.row not in hosts.HOSTS:
            text = f"{text}: {hosts.missing(host.row)}"
        return _failed(edits, spec, text)
    origin = translator.origin(spec.entry)
    if origin is None:
        return _failed(edits, spec, f"the donor has no routine {spec.entry or 'known for combat'}")
    for target in targets:
        last = target.body[-1] if target.body else None
        if not (isinstance(last, ir.Insn) and last.opcode.name == "end"):
            return _failed(edits, spec, f"{target.name} has no end to keep")
    nodes = translator.paste(spec.entry, spec.splice)
    for label, body in translator.routines.items():
        edits.routines[label] = body
        edits.notes[label] = translator.origin(translator.sources[label]) or ""
    for position, target in enumerate(targets):
        keep = 0
        while keep < len(target.body) - 1 and isinstance(target.body[keep], ir.Insn):
            keep += 1
        for node in target.body[keep:-1]:
            edits.node(node.id).delete = True
        if nodes:
            key = edits.new_key()
            where = (
                Anchor("after", target.body[keep - 1].id)
                if keep
                else Anchor("into", target.name, 0)
            )
            pasted = edit.clone(nodes) if position else nodes
            edits.inserts[key] = Insert(where, [*pasted, *_again(target.body[-1])])
            edits.notes[key] = origin
    known = hosts.HOSTS.get(host.row)
    if known and known.flight and ways and (walk_out := translator.walk_out()):
        leave.on_foot(host, edits, known.flight, ways, walk_out)
    _steps(host, edits)
    entered = {
        name: combat_edit.lines(entering)
        for name in translator.slots
        if (entering := translator.enter(name)) is not None
    }
    edits.combos, misfits = cells.steps(spec.combo, entered)
    edits.tables = situations.read(spec.table)
    edits.cells = cells.placed(host, edits, combat_edit.columns(spec.cells))
    own = {
        name: translator.slots[name]
        for name in (
            *(target for _, target in translator.uses if isinstance(target, str)),
            *(line for lines in spec.combo.values() for line in lines),
        )
        if name in translator.slots
    }
    found = [
        *translator.findings,
        *misfits,
        *_unused(spec, translator, named),
        *_gauge_a(host, spec, overlay),
    ]
    return Spliced(edits, found, dict(translator.sources), dict(translator.uses), own, entered)


def _again(end: ir.Node) -> list[ir.Node]:
    """What runs before `end`, the one the host routine keeps."""
    kind = end.args["kind"]
    if not isinstance(kind, int) or END_KINDS.get(kind) != "base":
        return []
    return [edit.insn("rng_step2") for _ in range(AGAIN)]


def _failed(edits: EditSet, spec: manifest.Brain, text: str) -> Spliced:
    return Spliced(edits, [finding_at("error", "P3_ROUTINE", text, None, spec.splice)], {})


def _unused(spec: manifest.Brain, translator: Graft, named: Collection[Pair] = ()) -> list[Finding]:
    """Manifest entries that match nothing in the donor's code, that the charge table does not name
    and whose move no other entry plays and no turn goes on with."""
    led_to = filter(None, (manifest.own_pair(then) for _, then in translator.combos))
    pairs = [*translator.entered, *named, *spec.shared(), *led_to]
    met = {f"{main},{sub}" for main, sub in pairs}
    out = [
        finding_at(
            "warning", "P3_PAIR_UNUSED", f"{key} is mapped but the donor code never enters it"
        )
        for key in spec.pairs
        if key not in met
    ]
    out += [
        finding_at(
            "warning", "P3_WHEN", f"when.{key} is no test the translation folds: {', '.join(WHEN)}"
        )
        for key in spec.when
        if key not in WHEN
    ]
    if spec.fatigue:
        out += [
            finding_at(
                "warning",
                "P3_WHEN_IGNORED",
                f"when.{key} is not asked: `[brain] fatigue` answers {key}"
                + (" at 0" if key == "if_stamina_low" else ""),
                None,
                spec.splice,
            )
            for key in spec.when
            if key in FATIGUE_TESTS and key not in translator.asked
        ]
    return out


def _gauge_a(host: ir.Program, spec: manifest.Brain, overlay: Overlay | None) -> list[Finding]:
    """With `spec.fatigue`, what already keeps gauge A: the host species' code that calls
    `GAUGE_A_LATCH` (not looked at without `overlay`), and a host routine other than `spec.splice`
    that tests or refills it."""
    if not spec.fatigue:
        return []
    out = []
    latch = addresses.GAUGE_A_LATCH
    if overlay is not None and (calls := script_vars.scan(overlay).calls.get(latch, 0)):
        text = f"the host's species code calls {latch.name} {calls}x and drains gauge A itself"
        out.append(finding_at("error", "P3_FATIGUE_HOST", text, None, spec.splice))
    users = Counter(
        node.opcode.name
        for routine in host.routines()
        if routine.name != spec.splice
        for node in ir.walk(routine.body)
        if isinstance(node, ir.Insn | ir.Block) and node.opcode.name in GAUGE_A_OPS
    )
    for operation, count in sorted(users.items()):
        text = f"the host's script uses gauge A: {operation} {count}x outside {spec.splice}"
        out.append(finding_at("error", "P3_FATIGUE_HOST", text, None, spec.splice))
    return out
