# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Brain editor's gestures, on a small native program and on em75's own."""

from __future__ import annotations

import collections
import contextlib
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from typing import Any

import mhfu_ai_script as script
import pytest
from mhfu.files import Extracted
from mhfu_ai_script import asm, brainfile, build, draw, edit, editset, ir, parse, source
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script.check import is_terminal
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.editset import Anchor, EditSet, ListEdit
from mhfu_ai_script.opcodes import Shape, operands
from mhfu_ai_script.testing import native as native_program
from mhfu_ai_script.testing import program_of
from mhfu_port.manifest import Brain
from mhfu_studio.monster import brain_edit
from mhfu_studio.monster.brain_edit import Gesture, Place

from .conftest import enter, world

native = partial(native_program, tails=True, pc_ids=True, sha1=True)


@pytest.fixture(scope="module")
def em75(shipped: Extracted) -> ir.Program:
    return script.lift.lift(script.Scripts(shipped, 75), 75)


@pytest.fixture(params=["world", "em75"])
def lift(request: pytest.FixtureRequest) -> ir.Program:
    """The same tests on both: the native program, and the game's."""
    return world() if request.param == "world" else request.getfixturevalue("em75")  # type: ignore[no-any-return]


def snap(brain_program: ir.Program) -> dict[str, list[str]]:
    """A program as text by routine: what it is, with no ids."""
    return {
        routine.name: [line.text for line in source.render_nodes(routine.body)]
        for routine in brain_program.routines()
    }


def copy_of(brain_program: ir.Program) -> ir.Program:
    """A program to apply `edit` functions to, as the oracle for a gesture."""
    items: list[ir.Item] = [
        ir.Routine(item.name, edit.copy(item.body), item.tail, item.address)
        if isinstance(item, ir.Routine)
        else item
        for item in brain_program.items
    ]
    return ir.Program(
        brain_program.row, brain_program.base, items, brain_program.end, brain_program.sha1
    )


class Rig:
    """A brain file over a lift, and what each gesture must leave behind."""

    def __init__(self, lift: ir.Program) -> None:
        self.lift = lift
        self.brain_file = brainfile.new(75)
        self.row = lift.row
        self.lift_ids: set[str] = set()

    @property
    def edit_set(self) -> EditSet | None:
        return self.brain_file.edits(self.row)

    @property
    def program(self) -> ir.Program:
        edit_set = self.edit_set
        return editset.apply(self.lift, edit_set).program if edit_set else self.lift

    def snap(self) -> dict[str, list[str]]:
        return snap(self.program)

    def model(self) -> ir.Program:
        return copy_of(self.program)

    def run(self, gesture: Gesture, want: ir.Program | None = None, *, builds: bool = True) -> None:
        """Run a gesture; the program is `want`'s, the file in normal form and it lays out. With
        `builds` the whole build is clean too."""
        gesture.edit(self.brain_file, self.row, self.lift)
        if want is not None:
            assert self.snap() == snap(want), gesture.label
        self.check(builds)

    def check(self, builds: bool = False) -> None:
        edit_set = self.edit_set
        if edit_set is None:
            return
        got = editset.apply(self.lift, edit_set)
        assert [finding for finding in got.findings if finding.level == "error"] == []
        assert edit_set == edit_set.copy().prune()
        assert all(insert.nodes or insert.arm for insert in edit_set.inserts.values())
        again = brainfile.loads(brainfile.dumps(self.brain_file)).edits(self.row)
        assert again is not None and editset.equal(again, edit_set)
        asm.assemble(got.program)
        new = [
            x
            for insert in edit_set.inserts.values()
            for x in edit.everything(insert.nodes or [insert.arm])
        ]
        new += [x for body in edit_set.routines.values() for x in edit.everything(body)]
        assert [x for x in new if x.pc is not None or x.origin is not None or x.id] == []
        if builds:
            built = build.Built.from_lift(self.lift, edit_set)
            assert [finding for finding in built.findings if finding.level == "error"] == []

    def refuse(self, gesture: Gesture, text: str = "") -> None:
        """The gesture is refused, and the file is as it was."""
        before = brainfile.dumps(self.brain_file)
        with pytest.raises(EditError, match=text):
            gesture.edit(self.brain_file, self.row, self.lift)
        assert brainfile.dumps(self.brain_file) == before


@pytest.fixture
def rig(lift: ir.Program) -> Rig:
    return Rig(lift)


# ---- finding things to edit


def scopes(brain_program: ir.Program) -> Iterator[tuple[str, list[ir.Node]]]:
    """Every list of nodes of a program with the scope that names it."""
    for routine in brain_program.routines():
        yield routine.name, routine.body
        for x in ir.walk(routine.body):
            if isinstance(x, ir.Block) and x.opcode.shape in (Shape.IF_ELSE, Shape.REPEAT):
                yield x.id, x.head
            if isinstance(x, ir.Arm):
                yield x.id, x.body


def run_of(
    brain_program: ir.Program, count: int, pred: Callable[[ir.Insn], bool] | None = None
) -> tuple[str, list[str]]:
    """A scope and the ids of `count` enters that follow each other in it."""
    for scope, body in scopes(brain_program):
        for start in range(len(body) - count + 1):
            part = body[start : start + count]
            if all(
                isinstance(x, ir.Insn) and x.opcode.name == "enter" and (not pred or pred(x))
                for x in part
            ):
                return scope, [x.id for x in part]
    raise LookupError("enter")


def get_scope(brain_program: ir.Program, scope: str) -> list[ir.Node]:
    return next(body for scope_name, body in scopes(brain_program) if scope_name == scope)


def get_block(brain_program: ir.Program, ref: str) -> ir.Block:
    return next(block for block in blocks(brain_program) if block.id == ref)


def live_end(body: list[ir.Node]) -> int:
    """Where the end of a scope is: before its first end, goto or block that always ends."""
    return next((index for index, node in enumerate(body) if is_terminal(node)), len(body))


def live_end_found(body: list[ir.Node]) -> bool:
    return live_end(body) < len(body)


def model_insert(want: ir.Program, where: Place, nodes: list[ir.Node]) -> None:
    """The same insert with `edit`'s functions."""
    if where.where in ("before", "after"):
        edit.insert(want, where.ref, nodes, after=where.where == "after")
        return
    body = get_scope(want, where.ref)
    edit.put_in(want, where.ref, nodes, 0 if where.where == "start" else live_end(body))


def model_move(want: ir.Program, ref: str, where: Place) -> None:
    if where.where in ("before", "after", "start"):
        edit.move(want, ref, where.ref, where.where)
        return
    body = get_scope(want, where.ref)
    end_index = live_end(body)
    if end_index < len(body):
        if body[end_index].id != ref:
            edit.move(want, ref, body[end_index].id, "before")
    elif not (body and body[-1].id == ref):
        edit.move(want, ref, where.ref, "end")


def size(node: ir.Node) -> int:
    return sum(1 for _ in edit.everything([node]))


def blocks(
    brain_program: ir.Program, opcode: str | None = None, shape: Shape | None = None
) -> list[ir.Block]:
    return [
        x
        for x in brain_program.nodes()
        if isinstance(x, ir.Block)
        and (opcode is None or x.opcode.name == opcode)
        and (shape is None or x.opcode.shape is shape)
    ]


CODE = """\
enter 7 0 0
enter 7 1 0
enter 7 2 0
if_enraged
  enter 3 0 0
else
  enter 3 1 0
if_aware
  enter 3 7 0
random
branch 16
  enter 3 2 0
branch 16
  enter 3 3 0
switch_hp
case 1
  enter 3 4 0
case 2
  enter 3 5 0
default
  enter 3 6 0
"""


def nest(text: str) -> str:
    return "if_enraged\n" + "".join(f"  {line}\n" for line in text.splitlines())


@dataclass
class Site:
    """Nodes to edit, as the game's, as inserted into its scope, inside an inserted block or in a
    new routine. New code is found again by what it is each time it is asked for, because its ids
    move as code is put in or taken out."""

    rig: Rig
    kind: str
    own: Callable[[str], bool] | None = None
    """Which ids are new code's, for a site of new code."""
    game: dict[str, Any] | None = None

    @property
    def program(self) -> ir.Program:
        return self.rig.program

    def _find(self, role: str) -> Any:
        if self.game is not None:
            return self.game[role]
        own = self.own
        assert own is not None
        brain_program = self.program
        enters = {
            x.args["sub"]: x.id
            for x in brain_program.nodes()
            if isinstance(x, ir.Insn)
            and own(x.id)
            and x.opcode.name == "enter"
            and x.args["main"] == 7
        }
        ids = [enters[index] for index in range(3)]
        if role == "ids":
            return ids
        if role == "scope":
            return next(
                scope_name
                for scope_name, body in scopes(brain_program)
                if ids[0] in [node.id for node in body]
            )
        opcode, mark = {
            "cond": ("if_enraged", 0),
            "bare": ("if_aware", 7),
            "pick": ("random", 2),
            "switch": ("switch_hp", 4),
        }[role]
        for block in blocks(brain_program, opcode):
            holds = {
                (x.args["main"], x.args["sub"])
                for x in ir.walk([block])
                if isinstance(x, ir.Insn) and x.opcode.name == "enter"
            }
            if own(block.id) and (3, mark) in holds:
                return block.id
        raise LookupError(role)

    @property
    def ids(self) -> list[str]:
        """Three enters in a row; for new code, the enters 7 0, 7 1, 7 2."""
        return self._find("ids")  # type: ignore[no-any-return]

    @property
    def scope(self) -> str:
        return self._find("scope")  # type: ignore[no-any-return]

    @property
    def cond(self) -> str:
        """An if with an else."""
        return self._find("cond")  # type: ignore[no-any-return]

    @property
    def bare(self) -> str:
        """An if with none."""
        return self._find("bare")  # type: ignore[no-any-return]

    @property
    def pick(self) -> str:
        return self._find("pick")  # type: ignore[no-any-return]

    @property
    def switch(self) -> str:
        return self._find("switch")  # type: ignore[no-any-return]

    def enter(self, index: int) -> str:
        """The k-th of the three enters, whatever else has come between them."""
        if self.game is not None:
            return self.game["ids"][index]  # type: ignore[no-any-return]
        own = self.own
        assert own is not None
        return next(
            x.id
            for x in self.program.nodes()
            if isinstance(x, ir.Insn)
            and own(x.id)
            and x.opcode.name == "enter"
            and (x.args["main"], x.args["sub"]) == (7, index)
        )

    def order(self) -> list[str]:
        """The three enters in the order they stand in now."""
        ids = [self.enter(index) for index in range(3)]
        body = [node.id for node in get_scope(self.program, self.scope)]
        return sorted(ids, key=body.index)


@pytest.fixture(params=["native", "inserted", "nested", "routine"])
def site(request: pytest.FixtureRequest, lift: ir.Program) -> Site:
    rig, kind = Rig(lift), request.param
    first = lift.routines()[0].name
    if kind == "native":
        scope, ids = run_of(lift, 3)
        ifs = blocks(lift, shape=Shape.IF_ELSE)
        cond = min((block for block in ifs if block.arms and block.arms[0].body), key=size)
        bare = min((block for block in ifs if not block.arms), key=size)
        pick = min(
            (block for block in blocks(lift, shape=Shape.RANDOM) if len(block.arms) > 2), key=size
        )
        switch = min(
            (block for block in blocks(lift, shape=Shape.SWITCH) if len(block.arms) > 2), key=size
        )
        game = {
            "scope": scope,
            "ids": ids,
            "cond": cond.id,
            "bare": bare.id,
            "pick": pick.id,
            "switch": switch.id,
        }
        return Site(rig, kind, None, game)
    if kind == "inserted":
        rig.run(brain_edit.insert_code(Place.start(first), CODE))
        return Site(rig, kind, lambda node_id: node_id.startswith("u"))
    if kind == "nested":
        rig.run(brain_edit.insert_code(Place.start(first), nest(CODE)))
        return Site(rig, kind, lambda node_id: node_id.startswith("u") and node_id != "u1.0")
    edit_set = EditSet.from_lift(lift)
    edit_set.routines["spin"] = parse.nodes(CODE + "end return\n")
    edit_set.lists["h0.call"] = ListEdit(append=["spin"])
    rig.brain_file.put(edit_set)
    rig.check()
    return Site(rig, kind, lambda node_id: node_id.startswith("spin."))


# ---- insert


def test_insert_beside_a_node(site: Site) -> None:
    for pick in (
        lambda: Place.before(site.ids[0]),
        lambda: Place.after(site.ids[0]),
        lambda: Place.after(site.ids[2]),
    ):
        where = pick()
        want = site.rig.model()
        model_insert(want, where, [enter(7, 18)])
        site.rig.run(brain_edit.insert(where, [enter(7, 18)]), want)


def test_insert_at_the_ends_of_a_scope(site: Site) -> None:
    for where in (Place.start(site.scope), Place.end(site.scope)):
        want = site.rig.model()
        model_insert(want, where, [enter(7, 18)])
        site.rig.run(brain_edit.insert(where, [enter(7, 18)]), want)


def arm0(site: Site) -> str:
    """The id of the first arm of the site's `cond`, as the program has it now."""
    return get_block(site.program, site.cond).arms[0].id


def test_insert_into_a_block_and_an_arm(site: Site) -> None:
    for pick in (
        lambda: Place.start(site.cond),
        lambda: Place.end(site.cond),
        lambda: Place.end(arm0(site)),
    ):
        where = pick()
        want = site.rig.model()
        model_insert(want, where, [enter(7, 18)])
        site.rig.run(brain_edit.insert(where, [enter(7, 18)]), want)


def test_a_run_of_inserts_is_one_insert(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 11)]))
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 12)]))
    edit_set = rig.edit_set
    assert edit_set is not None and len(edit_set.inserts) == 1
    (only,) = edit_set.inserts.values()
    assert [(node.args["main"], node.args["sub"]) for node in only.nodes] == [(7, 12), (7, 11)]


def test_insert_a_palette_entry_and_a_snippet(rig: Rig) -> None:
    scope, ids = run_of(rig.lift, 2)
    entry = brain_edit.PALETTE["Conditions"][0]
    rig.run(brain_edit.insert_entry(Place.before(ids[0]), entry))
    rig.run(brain_edit.insert_code(Place.after(ids[1]), "enter 6 6 0\n"))
    edit_set = rig.edit_set
    assert edit_set is not None and sorted(edit_set.inserts) == ["u1", "u2"]
    assert brain_edit.insert_entry(Place.before(ids[0]), entry).label == f"Insert {entry.title}"


def test_insert_is_refused_where_it_cannot_go(site: Site) -> None:
    rig = site.rig
    rig.refuse(brain_edit.insert(Place.before(arm0(site)), [enter(7, 18)]), "is an arm")
    rig.refuse(brain_edit.insert(Place.after("nowhere"), [enter(7, 18)]), "no node")
    rig.refuse(brain_edit.insert(Place.start("nowhere"), [enter(7, 18)]), "no routine or node")
    rig.refuse(brain_edit.insert(Place.start(site.ids[0]), [enter(7, 18)]), "instruction")
    rig.refuse(brain_edit.insert(Place.start(site.pick), [enter(7, 18)]), "no then-branch")
    rig.refuse(brain_edit.insert(Place.start(site.scope), []), "nothing to insert")


def test_a_gesture_needs_a_known_opcode_and_parsable_code() -> None:
    with pytest.raises(EditError, match="is no opcode"):
        brain_edit.replace("x", "nope")
    with pytest.raises(EditError, match="is no opcode"):
        brain_edit.wrap_if(["x"], "nope")
    with pytest.raises(EditError, match="line"):
        brain_edit.insert_code(Place.start("base_0"), "enter 1\n  enter 2\n")
    with pytest.raises(EditError, match="before, after, start or end"):
        Place("beside", "x")


# ---- delete, replace, move


def test_delete_a_node(site: Site) -> None:
    for nid in reversed(site.ids):
        want = site.rig.model()
        edit.remove(want, nid)
        site.rig.run(brain_edit.delete(nid), want)


def test_delete_a_block_takes_what_is_in_it(site: Site) -> None:
    for nid in (site.switch, site.pick, site.cond):
        want = site.rig.model()
        edit.remove(want, nid)
        site.rig.run(brain_edit.delete(nid), want)


def test_delete_leaves_what_is_beside_it(site: Site) -> None:
    rig = site.rig
    rig.run(brain_edit.insert(Place.after(site.enter(0)), [enter(7, 11)]))
    rig.run(brain_edit.insert(Place.before(site.enter(0)), [enter(7, 12)]))
    rig.run(brain_edit.insert(Place.before(site.enter(1)), [enter(7, 13)]))
    for index in (0, 1):
        want = rig.model()
        edit.remove(want, site.enter(index))
        rig.run(brain_edit.delete(site.enter(index)), want)


def test_delete_a_block_drops_what_hangs_in_it(site: Site) -> None:
    rig = site.rig
    inner = get_block(site.program, site.cond).head[0].id
    rig.run(brain_edit.insert(Place.after(inner), [enter(7, 11)]))
    rig.run(brain_edit.set_note(inner, "keep"))
    want = rig.model()
    edit.remove(want, site.cond)
    rig.run(brain_edit.delete(site.cond), want)
    edit_set = rig.edit_set
    assert edit_set is None or not edit_set.notes
    if site.kind == "native":
        assert edit_set is not None and not edit_set.inserts and list(edit_set.nodes) == [site.cond]


def test_delete_is_refused_for_an_arm(site: Site) -> None:
    site.rig.refuse(brain_edit.delete(arm0(site)), "is an arm")
    site.rig.refuse(brain_edit.delete("nowhere"), "no node")


def test_replace_a_move(site: Site) -> None:
    first_id = site.ids[0]
    want = site.rig.model()
    edit.replace(want, first_id, edit.insn("wait", 0))
    site.rig.run(brain_edit.replace(first_id, "wait"), want)
    site.rig.refuse(brain_edit.replace(site.enter(1), "enter"), "already")
    site.rig.refuse(brain_edit.replace(site.enter(1), "if_enraged"), "cannot become the block")


def test_replace_a_block_keeps_its_arms(site: Site) -> None:
    block = get_block(site.program, site.cond)
    want = site.rig.model()
    edit.replace(
        want,
        block.id,
        edit.if_("if_provoked", then=edit.clone(block.head), else_=edit.clone(block.arms[0].body)),
    )
    site.rig.run(brain_edit.replace(block.id, "if_provoked"), want)
    site.rig.refuse(brain_edit.replace(site.pick, "if_provoked"), "not alike")


def test_replace_a_pick_by_a_shifted_one_keeps_its_weights(site: Site) -> None:
    block = get_block(site.program, site.pick)
    arms = [(arm.args["weight"], edit.clone(arm.body)) for arm in block.arms]
    want = site.rig.model()
    edit.replace(want, block.id, edit.random(arms, shift=0))
    site.rig.run(brain_edit.replace(block.id, "random_shifted"), want, builds=False)  # nested picks


def test_earlier_and_later(site: Site) -> None:
    rig = site.rig
    first, second, third = site.order()
    want = rig.model()
    edit.move(want, second, first, "before")
    rig.run(brain_edit.earlier(second), want)
    first, second, third = site.order()  # b, a, c
    want = rig.model()
    edit.move(want, first, second, "after")
    rig.run(brain_edit.later(first), want)
    first, second, third = site.order()
    want = rig.model()
    edit.move(want, second, third, "after")
    rig.run(brain_edit.later(second), want)
    first, second, third = site.order()
    want = rig.model()
    edit.move(want, third, second, "before")
    rig.run(brain_edit.earlier(third), want)


def test_earlier_then_later_is_nothing(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("a game node has no edit to take back")
    site.rig.run(brain_edit.earlier(site.ids[1]))
    assert site.rig.edit_set is not None and site.rig.edit_set.nodes
    site.rig.run(brain_edit.later(site.ids[1]))
    assert site.rig.edit_set is None


def test_earlier_and_later_stop_at_the_ends(site: Site) -> None:
    body = get_scope(site.program, site.scope)
    site.rig.refuse(brain_edit.earlier(body[0].id), "first")
    site.rig.refuse(brain_edit.later(body[-1].id), "last")


PLACES: dict[str, Callable[[Site], Place]] = {
    "into a then": lambda site: Place.start(site.cond),
    "into an arm": lambda site: Place.end(arm_of(site, site.cond)),
    "end of another if": lambda site: Place.end(site.bare),
    "after a pick": lambda site: Place.after(site.pick),
    "before a switch": lambda site: Place.before(site.switch),
    "start of the scope": lambda site: Place.start(site.scope),
    "beside its neighbour": lambda site: Place.after(site.ids[2]),
}


def arm_of(site: Site, block: str) -> str:
    return get_block(site.program, block).arms[0].id


@pytest.mark.parametrize("name", PLACES)
def test_move_to_another_place(site: Site, name: str) -> None:
    first_id = site.ids[0]
    where = PLACES[name](site)
    want = site.rig.model()
    model_move(want, first_id, where)
    site.rig.run(brain_edit.move_to(first_id, where), want)


def test_move_a_block(site: Site) -> None:
    want = site.rig.model()
    edit.move(want, site.pick, site.ids[0], "before")
    site.rig.run(brain_edit.move_to(site.pick, Place.before(site.ids[0])), want)


def test_move_is_refused_into_itself(site: Site) -> None:
    site.rig.refuse(brain_edit.move_to(site.cond, Place.start(site.cond)), "inside")
    site.rig.refuse(brain_edit.move_to(site.ids[0], Place.before(site.ids[0])), "inside")
    site.rig.refuse(brain_edit.move_to(site.ids[0], Place.start(site.ids[1])), "instruction")


# ---- arms


def arms_of(brain_program: ir.Program, block: str) -> list[ir.Arm]:
    return next(candidate for candidate in blocks(brain_program) if candidate.id == block).arms


def test_add_and_take_away_an_else(site: Site) -> None:
    rig = site.rig
    want = rig.model()
    edit.add_arm(want, site.bare, ir.Arm(1, {}, []))
    rig.run(brain_edit.add_else(site.bare), want)
    rig.refuse(brain_edit.add_else(site.bare), "has an else already")
    arm = arms_of(site.program, site.bare)[0].id
    want = rig.model()
    edit.delete_arm(want, arm)
    rig.run(brain_edit.remove_else(arm), want)
    assert site.kind != "native" or rig.edit_set is None


def test_take_away_the_else_of_the_game_and_get_it_back(site: Site) -> None:
    rig = site.rig
    arm = arm0(site)
    want = rig.model()
    edit.delete_arm(want, arm)
    rig.run(brain_edit.remove_arm(arm), want)
    if site.kind == "native":
        rig.run(brain_edit.back_to_game(arm))
        assert rig.edit_set is None


def test_a_pick_gains_a_branch_and_stays_a_draw(site: Site) -> None:
    rig = site.rig
    weights = [arm.args["weight"] for arm in arms_of(site.program, site.pick)]
    top = weights.index(max(weights))
    give = weights[top] // 2
    want = rig.model()
    arms = arms_of(want, site.pick)
    edit.modify(want, arms[top].id, weight=weights[top] - give)
    edit.add_arm(want, site.pick, ir.Arm(1, {"weight": give}, []))
    rig.run(brain_edit.add_arm(site.pick), want)
    got = [arm.args["weight"] for arm in arms_of(site.program, site.pick)]
    assert sum(got) == 32 and len(got) == len(weights) + 1
    want = rig.model()
    edit.add_arm(want, site.pick, ir.Arm(1, {"weight": 0}, []), position=1)
    rig.run(brain_edit.add_arm(site.pick, 1))
    assert sum(arm.args["weight"] for arm in arms_of(site.program, site.pick)) == 32
    assert len(arms_of(site.program, site.pick)) == len(weights) + 2


def test_a_pick_loses_a_branch_to_its_neighbour(site: Site) -> None:
    rig = site.rig
    for first in (True, False):
        arms = arms_of(site.program, site.pick)
        if len(arms) < 2:
            break
        index = len(arms) - 1 if first else 0
        near = arms[index - 1] if index else arms[1]
        want = rig.model()
        edit.modify(want, near.id, weight=near.args["weight"] + arms[index].args["weight"])
        edit.delete_arm(want, arms[index].id)
        rig.run(brain_edit.remove_arm(arms[index].id), want)
        assert sum(arm.args["weight"] for arm in arms_of(site.program, site.pick)) == 32


def test_a_pick_keeps_its_last_branch(site: Site) -> None:
    rig = site.rig
    while len(arms_of(site.program, site.pick)) > 1:
        rig.run(brain_edit.remove_arm(arms_of(site.program, site.pick)[-1].id))
    rig.refuse(brain_edit.remove_arm(arms_of(site.program, site.pick)[0].id), "needs arms")


def test_a_pick_of_a_bad_sum_is_evened(site: Site) -> None:
    rig = site.rig
    first = arms_of(site.program, site.pick)[0]
    rig.run(brain_edit.set_operands(first.id, {"weight": 1}), builds=False)
    weights = [arm.args["weight"] for arm in arms_of(site.program, site.pick)]
    assert sum(weights) != 32
    rig.run(brain_edit.add_arm(site.pick))
    got = [arm.args["weight"] for arm in arms_of(site.program, site.pick)]
    assert sum(got) == 32 and max(got) - min(got) <= 1


def test_a_switch_gains_a_case_and_loses_one(site: Site) -> None:
    rig = site.rig
    arms = arms_of(site.program, site.switch)
    cases = [arm for arm in arms if arm.sub == 1]
    dflt = next((index for index, arm in enumerate(arms) if arm.sub == 2), len(arms))
    name = next(iter(cases[-1].args))
    want = rig.model()
    edit.add_arm(want, site.switch, ir.Arm(1, {name: cases[-1].args[name] + 1}, []), position=dflt)
    rig.run(brain_edit.add_arm(site.switch), want)
    want = rig.model()
    edit.delete_arm(
        want, cases[0].id if site.kind == "native" else arms_of(site.program, site.switch)[0].id
    )
    rig.run(brain_edit.remove_arm(arms_of(site.program, site.switch)[0].id), want)


def test_a_switch_has_one_default(site: Site) -> None:
    rig = site.rig
    arms = arms_of(site.program, site.switch)
    dflt = next((arm for arm in arms if arm.sub == 2), None)
    if dflt is not None:
        rig.refuse(brain_edit.add_arm(site.switch, default=True), "has a default already")
        want = rig.model()
        edit.delete_arm(want, dflt.id)
        rig.run(brain_edit.remove_arm(dflt.id), want)
        if site.kind == "native":
            want = rig.model()
            edit.add_arm(want, site.switch, ir.Arm(2, {}, []))
            rig.run(brain_edit.add_arm(site.switch, default=True), want)
            edit_set = rig.edit_set
            assert edit_set is not None and dflt.id not in edit_set.nodes
            return
    want = rig.model()
    edit.add_arm(want, site.switch, ir.Arm(2, {}, []))
    rig.run(brain_edit.add_arm(site.switch, default=True), want)


def test_arms_a_block_cannot_have_are_refused(site: Site) -> None:
    rig = site.rig
    rig.refuse(brain_edit.add_arm(site.switch, 0, default=True), "default")
    rig.refuse(brain_edit.remove_arm(site.ids[0]), "is no arm")
    rig.refuse(brain_edit.add_arm(site.ids[0]), "is no block")
    rig.refuse(brain_edit.add_arm(site.pick, 99), "out of range")


def test_a_bucket_gains_a_range_and_loses_one(lift: ir.Program) -> None:
    rig = Rig(lift)
    buckets = blocks(lift, shape=Shape.BUCKET)
    room = [bucket for bucket in buckets if len(bucket.arms) < 5]
    if not room:
        rig.refuse(brain_edit.add_arm(buckets[0].id), "no marker")
        return
    want = rig.model()
    edit.add_arm(want, room[0].id, ir.Arm(1, {}, []))
    rig.run(brain_edit.add_arm(room[0].id), want)
    arm = arms_of(rig.program, room[0].id)[0].id
    want = rig.model()
    edit.delete_arm(want, arm)
    rig.run(brain_edit.remove_arm(arm), want)


def test_a_new_arm_holds_what_is_put_in_it(rig: Rig) -> None:
    bare = next(block for block in blocks(rig.lift, shape=Shape.IF_ELSE) if not block.arms)
    rig.run(brain_edit.add_else(bare.id))
    arm = arms_of(rig.program, bare.id)[0].id
    rig.run(brain_edit.insert(Place.start(arm), [enter(7, 18)]))
    marked = [
        x.id
        for x in rig.program.nodes()
        if isinstance(x, ir.Insn) and x.args.get("main") == 7 and x.args.get("sub", 0) >= 10
    ]
    want = rig.model()
    edit.remove(want, marked[0])
    rig.run(brain_edit.delete(marked[0]), want)
    rig.run(brain_edit.remove_else(arms_of(rig.program, bare.id)[0].id))
    assert rig.edit_set is None


# ---- wrap


def wrapped(rig: Rig, refs: list[str], block: ir.Block) -> ir.Program:
    """What the program is when the nodes are inside `block`, which is put where the first was."""
    want = rig.model()
    index = ir.Index(want)
    body = edit.clone([index.node(ref) for ref in refs])  # type: ignore[arg-type]
    block.head = body if block.opcode.shape is Shape.IF_ELSE else block.head
    if block.arms and block.opcode.shape is Shape.RANDOM:
        block.arms[0].body = body
    edit.insert(want, refs[0], [block])
    for ref in refs:
        edit.remove(want, ref)
    return want


def test_wrap_in_an_if(site: Site) -> None:
    first, second = site.order()[:2]
    block = edit.if_("if_enraged", then=[])
    site.rig.run(
        brain_edit.wrap_if([first, second], "if_enraged"), wrapped(site.rig, [first, second], block)
    )
    edit_set = site.rig.edit_set
    assert site.kind != "native" or (edit_set is not None and len(edit_set.inserts) == 1)


def test_wrap_in_a_pick(site: Site) -> None:
    ids = site.order()
    block = edit.random([(20, []), (12, [])])
    site.rig.run(brain_edit.wrap_pick(ids, (20, 12)), wrapped(site.rig, ids, block))


def test_wrap_a_block(site: Site) -> None:
    block = edit.if_("if_aware", then=[])
    site.rig.run(brain_edit.wrap_if([site.pick], "if_aware"), wrapped(site.rig, [site.pick], block))


def test_wrap_is_refused_for_what_it_cannot_wrap(site: Site) -> None:
    rig = site.rig
    first, _, third = site.order()
    rig.refuse(brain_edit.wrap_if([first, third], "if_enraged"), "follow each other")
    inner = get_block(site.program, site.cond).head[0].id
    rig.refuse(brain_edit.wrap_if([first, inner], "if_enraged"), "not in one list")
    rig.refuse(brain_edit.wrap_if([], "if_enraged"), "select")
    rig.refuse(brain_edit.wrap_if([first], "enter"), "no condition")
    rig.refuse(brain_edit.wrap_pick([first], (10, 10)), "add up")
    rig.refuse(brain_edit.wrap_if([first, first], "if_enraged"), "follow each other")


# ---- operands


def test_set_a_pair(site: Site) -> None:
    rig = site.rig
    first_id = site.ids[0]
    want = rig.model()
    edit.modify(want, first_id, main=3, sub=4)
    rig.run(brain_edit.set_pair(first_id, 3, 4), want)
    want = rig.model()
    edit.modify(want, first_id, sub=5)
    rig.run(brain_edit.set_operands(first_id, {"sub": 5}, "Set Sub"), want)


def test_setting_what_the_game_has_is_no_edit(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("new code has no game value")
    rig = site.rig
    first_id = site.ids[0]
    node = ir.Index(site.rig.program).node(first_id)
    assert isinstance(node, ir.Insn)
    was = (node.args["main"], node.args["sub"])
    rig.run(brain_edit.set_pair(first_id, 3, 4))
    assert rig.edit_set is not None and list(rig.edit_set.nodes) == [first_id]
    rig.run(brain_edit.set_pair(first_id, *was))
    assert rig.edit_set is None


def test_operands_are_checked_as_modify_checks_them(site: Site) -> None:
    rig = site.rig
    first_id = site.ids[0]
    rig.refuse(brain_edit.set_operands(first_id, {"sub": 300}), "does not fit")
    rig.refuse(brain_edit.set_operands(first_id, {"nope": 1}), "takes")
    rig.refuse(brain_edit.set_operands(first_id, {}), "nothing")
    rig.refuse(brain_edit.set_operands(first_id, {"sub": ir.Sym("x")}), "named x|no list")
    rig.refuse(brain_edit.set_operands("nowhere", {"sub": 1}), "no node")


def test_set_a_weight_and_a_case(site: Site) -> None:
    rig = site.rig
    arm = arms_of(site.program, site.pick)[0]
    want = rig.model()
    edit.modify(want, arm.id, weight=3)
    rig.run(brain_edit.set_operands(arm.id, {"weight": 3}), want, builds=False)
    case = next(candidate for candidate in arms_of(site.program, site.switch) if candidate.sub == 1)
    name = next(iter(case.args))
    want = rig.model()
    edit.modify(want, case.id, **{name: 9})
    rig.run(brain_edit.set_operands(case.id, {name: 9}), want, builds=False)
    rig.refuse(brain_edit.set_operands(case.id, {"weight": 1}), "takes")


def test_a_call_names_a_list_entry_or_a_new_routine(rig: Rig) -> None:
    call = next(x for x in rig.lift.nodes() if isinstance(x, ir.Insn) and x.opcode.name == "call")
    other = (call.args["routine"] + 1) % 2
    want = rig.model()
    edit.modify(want, call.id, routine=other)
    rig.run(brain_edit.set_operands(call.id, {"routine": other}), want)
    edit_set = EditSet.from_lift(rig.lift) if rig.edit_set is None else rig.edit_set
    edit_set.routines["spin"] = parse.nodes("enter 7 0 0\nend return\n")
    edit_set.lists["h0.call"] = ListEdit(append=["spin"])
    rig.brain_file.put(edit_set)
    rig.run(brain_edit.set_operands(call.id, {"routine": ir.Sym("spin")}))
    node = ir.Index(rig.program).node(call.id)
    assert isinstance(node, ir.Insn) and node.args["routine"] not in (call.args["routine"], other)


def test_a_layout_that_follows_the_first_operand() -> None:
    node = edit.insn("set_target", 1, 2, 3)
    assert brain_edit.check_operands(node, {"kind": 3}) == {"kind": 3, "a": 2, "section": 0}
    assert brain_edit.check_operands(node, {"b": 9}) == {"kind": 1, "a": 2, "b": 9}
    with pytest.raises(EditError, match="takes"):
        brain_edit.check_operands(node, {"section": 1})


# ---- the combat tables


def table(*weights: int) -> ir.Block:
    """A distance test whose first case picks: branches 0 and 2 play the same."""
    arms = [(weight, [enter(1, number % 2)]) for number, weight in enumerate(weights)]
    return edit.switch("switch_range", cases=[([edit.random(arms)],), ([enter(3, 3)],)])


@pytest.fixture
def maps() -> Rig:
    """The same table on two maps, and on a third another."""
    bodies = [table(8, 8, 16), table(8, 8, 16), table(8, 16, 8)]
    names = ["base_0", "h1_base_0", "h2_base_0"]
    routines = {name: [body, edit.insn("end", 0)] for name, body in zip(names, bodies, strict=True)}
    lists: dict[str, dict[str, list[ir.Entry]]] = {
        f"h{number}": {"base": [name]} for number, name in enumerate(names)
    }
    return Rig(native(program_of(routines, lists, row=75)))


def picked(rig: Rig, number: int = 0) -> tuple[ir.Block, ir.Block]:
    """A map's table and its random."""
    block = rig.lift.routines()[number].body[0]
    assert isinstance(block, ir.Block)
    pick = block.arms[0].body[0]
    assert isinstance(pick, ir.Block)
    return block, pick


def weights_of(rig: Rig) -> list[list[int] | None]:
    index = ir.Index(rig.program)
    out = []
    for number in range(3):
        pick = index.node(picked(rig, number)[1].id)
        assert isinstance(pick, ir.Block)
        out.append(draw.weights(pick))
    return out


def test_a_share_goes_to_every_map_with_the_table(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, third = (arm.id for arm in pick.arms)
    maps.run(brain_edit.set_share(block.id, pick.id, [first, third], 12, "near"))
    assert weights_of(maps) == [[4, 20, 8], [4, 20, 8], [8, 16, 8]]
    assert maps.edit_set is not None and len(maps.edit_set.cells) == 2
    assert maps.edit_set.cells[pick.id] == ColumnEdit({first: 4, third: 8}, "near")
    maps.run(brain_edit.set_share(block.id, pick.id, [first, third], None, "near"))
    maps.run(brain_edit.set_share(block.id, pick.id, [second], 4, "near"))
    assert weights_of(maps) == [[9, 4, 19], [9, 4, 19], [8, 16, 8]]
    maps.run(brain_edit.set_share(block.id, pick.id, [second], None))
    assert maps.edit_set is None


def test_a_share_that_does_not_fit_is_refused(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, third = (arm.id for arm in pick.arms)
    maps.run(brain_edit.set_share(block.id, pick.id, [second], 20))
    maps.refuse(brain_edit.set_share(block.id, pick.id, [first, third], 13), "33 of 32")
    maps.refuse(brain_edit.set_share(block.id, pick.id, [first, third], 11), "other 1 of 32")
    maps.refuse(brain_edit.set_share(block.id, pick.id, ["75:00000001"], 4), "gone")
    maps.refuse(brain_edit.set_share("75:00000001", pick.id, [first], 4), "not there any more")


def test_what_did_not_fit_before_stops_no_other_change(maps: Rig) -> None:
    block, pick = picked(maps)
    edit_set = EditSet.from_lift(maps.lift)
    edit_set.cells["75:00000001"] = ColumnEdit({"75:00000002": 4}, "far")
    maps.brain_file.put(edit_set)
    maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[1].id], 20))
    assert maps.edit_set is not None and len(maps.edit_set.cells) == 3
    maps.run(brain_edit.drop_misfits())
    assert maps.edit_set is not None and "75:00000001" not in maps.edit_set.cells
    assert len(maps.edit_set.cells) == 2


def test_a_combo_that_cannot_be_played_goes_with_the_misfits(maps: Rig) -> None:
    _, pick = picked(maps)
    edit_set = EditSet.from_lift(maps.lift)
    edit_set.combos = {"good": ("1,2",), "bad": ("bite",)}
    edit_set.cells[pick.id] = ColumnEdit({"good": 4, "bad": 4})
    maps.brain_file.put(edit_set)
    maps.run(brain_edit.drop_misfits())
    assert maps.edit_set is not None and maps.edit_set.combos == {"good": ("1,2",)}
    assert maps.edit_set.cells[pick.id].shares == {"good": 4}


def test_a_column_with_what_does_not_fit_takes_no_more(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, _ = (arm.id for arm in pick.arms)
    edit_set = EditSet.from_lift(maps.lift)
    edit_set.cells[pick.id] = ColumnEdit({first: 4, "75:00000002": 4}, "far")
    maps.brain_file.put(edit_set)
    maps.refuse(brain_edit.set_share(block.id, pick.id, [second], 20), "the combo .* is gone")
    maps.run(brain_edit.set_share(block.id, pick.id, [first], None))
    assert maps.edit_set is not None
    assert maps.edit_set.cells[pick.id].shares == {"75:00000002": 4}


def test_a_combo_of_another_column_is_set_again_and_taken_back() -> None:
    near, far = (edit.random([(16, [enter(at, 1)]), (16, [enter(at, 2)])]) for at in (1, 2))
    body = [edit.switch("switch_range", cases=[([near],), ([far],)]), edit.insn("end", 0)]
    rig = Rig(native(program_of({"base_0": body}, row=75)))
    (block,) = [node for node in rig.lift.routines()[0].body if isinstance(node, ir.Block)]
    source = far.arms[0].id
    rig.run(brain_edit.set_share(block.id, near.id, [source], 4))
    added = f"{near.id}/{source}.0"
    assert ir.Index(rig.program).node(added)
    rig.run(brain_edit.set_share(block.id, near.id, [added], 10))
    assert rig.edit_set is not None and rig.edit_set.cells[near.id].shares == {source: 10}
    rig.run(brain_edit.set_share(block.id, near.id, [added], None))
    assert rig.edit_set is None


def test_a_table_and_all_tables_go_back_to_the_game(maps: Rig) -> None:
    for number in (0, 2):
        block, pick = picked(maps, number)
        maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 20))
    assert maps.edit_set is not None and len(maps.edit_set.cells) == 3
    block, pick = picked(maps)
    maps.refuse(brain_edit.drop_shares("75:00000001", [pick.id]), "not there any more")
    maps.run(brain_edit.drop_shares(block.id, [pick.id]))
    assert maps.edit_set is not None
    assert list(maps.edit_set.cells) == [picked(maps, 2)[1].id]
    maps.run(brain_edit.drop_shares())
    assert maps.edit_set is None


def test_a_step_adds_to_what_a_combo_has_now(maps: Rig) -> None:
    block, pick = picked(maps)
    arms = [pick.arms[0].id, pick.arms[2].id]
    for more, want in ((1, 25), (1, 26), (-30, 0), (40, 32)):
        maps.run(brain_edit.step_share(block.id, pick.id, arms, more))
        assert maps.edit_set is not None
        assert sum(maps.edit_set.cells[pick.id].shares.values()) == want
    before = maps.edit_set.copy()
    maps.run(brain_edit.step_share(block.id, pick.id, arms, 1))
    maps.run(brain_edit.step_share(block.id, pick.id, ["75:00000002"], -1))
    assert maps.edit_set == before, "no step where there is none"


def plays(rig: Rig) -> dict[tuple[tuple[object, object], ...], int]:
    """The draws of the first map's column by the moves of a branch."""
    pick = ir.Index(rig.program).node(picked(rig)[1].id)
    assert isinstance(pick, ir.Block)
    out: dict[tuple[tuple[object, object], ...], int] = {}
    for arm, weight in zip(pick.arms, draw.weights(pick) or (), strict=True):
        enters = [node for node in arm.body if isinstance(node, ir.Insn)]
        moves = tuple((one.args["main"], one.args["sub"]) for one in enters)
        out[moves] = out.get(moves, 0) + weight
    return out


def test_an_own_combo_is_made_used_changed_and_removed(maps: Rig) -> None:
    block, pick = picked(maps)
    before = plays(maps)
    maps.run(brain_edit.put_combo(" mine ", ["1,2", "3,3"]))
    assert maps.edit_set is not None and maps.edit_set.combos == {"mine": ("1,2", "3,3")}
    assert plays(maps) == before
    maps.run(brain_edit.set_share(block.id, pick.id, ["mine"], 8, "near"))
    assert plays(maps) == {((1, 0),): 18, ((1, 1),): 6, ((1, 2), (3, 3)): 8}
    maps.run(brain_edit.put_combo("yours", ["2,2"], was="mine"))
    assert plays(maps) == {((1, 0),): 18, ((1, 1),): 6, ((2, 2),): 8}
    assert [one.shares for one in maps.edit_set.cells.values()] == [{"yours": 8}] * 2
    maps.run(brain_edit.drop_combo("yours"))
    assert maps.edit_set is None


@pytest.mark.parametrize(
    ("name", "steps", "why"),
    [
        ("there", ["1,1"], "is called there already"),
        ("75:00000001", ["1,1"], "no name for one"),
        ("  ", ["1,1"], "no name for one"),
        ("new", [], "has no steps"),
        ("new", ["bite"], "'new'"),
        ("new", ["1,1", "if_latch 3"], "'new'"),
    ],
)
def test_what_is_no_combo_is_refused(maps: Rig, name: str, steps: list[str], why: str) -> None:
    maps.run(brain_edit.put_combo("there", ["1,1"]))
    maps.refuse(brain_edit.put_combo(name, steps), why)
    maps.refuse(brain_edit.drop_combo("new"), "no combo is called new")


def test_a_change_of_steps_that_a_column_cannot_take_is_refused(maps: Rig) -> None:
    block, pick = picked(maps)
    maps.run(brain_edit.put_combo("mine", ["1,2"]))
    maps.run(brain_edit.set_share(block.id, pick.id, ["mine"], 8))
    maps.refuse(brain_edit.put_combo("mine", ["end 3"], was="mine"), "cannot be here")


def test_a_combo_takes_over_from_one_of_the_games(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, third = (arm.id for arm in pick.arms)
    old = [(pick.id, [first, third], "near")]
    maps.run(brain_edit.take_over("mine", ["1,2"], block.id, old))
    assert plays(maps) == {((1, 0),): 0, ((1, 1),): 8, ((1, 2),): 24}
    assert weights_of(maps)[1:] == [[0, 8, 0, 24], [8, 16, 8]]
    maps.run(brain_edit.drop_combo("mine"))
    assert maps.edit_set is None, "the game's own is back"
    maps.run(brain_edit.set_share(block.id, pick.id, [second], 20))
    maps.run(brain_edit.take_over("mine", ["1,2"], block.id, [(pick.id, [second], "near")]))
    assert plays(maps) == {((1, 0),): 12, ((1, 1),): 0, ((1, 2),): 20}


def test_a_combo_takes_over_from_a_branch_that_was_added() -> None:
    near, far = (edit.random([(16, [enter(at, 1)]), (16, [enter(at, 2)])]) for at in (1, 2))
    body = [edit.switch("switch_range", cases=[([near],), ([far],)]), edit.insn("end", 0)]
    rig = Rig(native(program_of({"base_0": body}, row=75)))
    block, source = rig.lift.routines()[0].body[0].id, far.arms[0].id
    rig.run(brain_edit.set_share(block, near.id, [source], 4))
    old = [(near.id, [f"{near.id}/{source}.0"], ""), (far.id, [source], "")]
    rig.run(brain_edit.take_over("mine", ["3,3"], block, old))
    assert rig.edit_set is not None
    shares = {key: one.shares for key, one in rig.edit_set.cells.items()}
    assert shares == {near.id: {"mine": 4}, far.id: {source: 0, "mine": 16}}


def test_removing_a_combo_keeps_what_others_did(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, third = (arm.id for arm in pick.arms)
    maps.run(brain_edit.set_share(block.id, pick.id, [second], 0))
    maps.run(brain_edit.take_over("mine", ["1,2"], block.id, [(pick.id, [first], "near")]))
    maps.run(brain_edit.take_over("yours", ["2,2"], block.id, [(pick.id, [third], "near")]))
    maps.run(brain_edit.put_combo("ours", ["1,3"], was="mine"))
    maps.run(brain_edit.drop_combo("yours"))
    assert maps.edit_set is not None
    held = maps.edit_set.cells[pick.id]
    assert held.shares.keys() == {first, second, "ours"}
    assert (held.shares[first], held.shares[second]) == (0, 0)
    maps.run(brain_edit.drop_combo("ours"))
    assert maps.edit_set.cells[pick.id].shares == {second: 0}


def test_a_situation_takes_along_what_a_combo_took_over(maps: Rig) -> None:
    block, pick = picked(maps)
    first, second, _ = (arm.id for arm in pick.arms)
    maps.run(brain_edit.set_share(block.id, pick.id, [second], 2))
    maps.run(brain_edit.take_over("mine", ["1,2"], block.id, [(pick.id, [first], "near")]))
    maps.run(brain_edit.add_situation("angry", block.id, "if_enraged"))
    assert maps.edit_set is not None
    assert maps.edit_set.cells[f"angry/{pick.id}"].given == {f"angry/{first}": "mine"}
    maps.run(brain_edit.drop_combo("mine"))
    assert maps.edit_set.cells[pick.id].shares == {second: 2}
    assert maps.edit_set.cells[f"angry/{pick.id}"].shares == {f"angry/{second}": 2}


def new_table(maps: Rig, angry: bool = False) -> tuple[ir.Block, ir.Block]:
    """A table of the modder's own after the first map's, in a test for rage if `angry`."""
    made: ir.Node = table(16, 8, 8)
    nodes = [edit.if_("if_enraged", then=[made])] if angry else [made]
    maps.run(brain_edit.insert(Place.after(picked(maps)[0].id), nodes))
    block = next(one for one in blocks(maps.program, "switch_range") if one.id.startswith("u"))
    pick = block.arms[0].body[0]
    assert isinstance(pick, ir.Block)
    return block, pick


def set_ids(maps: Rig) -> set[str]:
    """What the situations and the cells name."""
    edit_set = maps.edit_set
    assert edit_set is not None
    shares = [key for column in edit_set.cells.values() for key in column.shares]
    return {*(one.table for one in edit_set.tables.values()), *edit_set.cells, *shares}


def test_a_situation_follows_new_code_as_its_ids_shift(maps: Rig) -> None:
    block, pick = new_table(maps)
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    maps.run(brain_edit.add_situation("worse", f"hurt/{block.id}", "if_enraged"))
    inner = f"worse/hurt/{pick.id}"
    arm = f"worse/hurt/{pick.arms[0].id}"
    maps.run(brain_edit.set_share(f"worse/hurt/{block.id}", inner, [arm], 30))
    assert set_ids(maps) == {"u1.0", "hurt/u1.0", "worse/hurt/u1.2", "worse/hurt/u1.3"}
    maps.run(brain_edit.insert(Place.before(block.id), [enter(7, 7)]))
    assert set_ids(maps) == {"u1.1", "hurt/u1.1", "worse/hurt/u1.3", "worse/hurt/u1.4"}
    moved = next(one for one in blocks(maps.program, "random") if one.id.startswith("worse/hurt/u"))
    assert draw.weights(moved) == [30, 1, 1]


def test_new_code_that_goes_takes_its_situations(maps: Rig) -> None:
    block, pick = new_table(maps, angry=True)
    maps.run(brain_edit.insert(Place.after(block.id), [enter(7, 7)]))
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 30))
    maps.run(brain_edit.delete(block.id))
    assert maps.edit_set is not None
    assert not maps.edit_set.tables and not maps.edit_set.cells


@pytest.mark.parametrize("typed", [True, False])
def test_a_branch_comes_and_goes_beside_set_shares(maps: Rig, typed: bool) -> None:
    block, pick = picked(maps)
    if typed:
        maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 20))
    want = weights_of(maps)
    maps.run(brain_edit.add_arm(pick.id))
    (new,) = (node.id for node in maps.program.nodes() if node.id.startswith("u"))
    maps.run(brain_edit.set_share(block.id, pick.id, [new], 4))
    maps.run(brain_edit.remove_arm(new))
    assert new not in set_ids(maps) if typed else maps.edit_set is None
    assert weights_of(maps) == want


def test_new_code_in_the_place_of_other_keeps_its_shares(maps: Rig) -> None:
    block, pick = new_table(maps)
    maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 30))
    before = set_ids(maps)
    maps.run(brain_edit.replace(pick.id, "random_shifted"))
    assert set_ids(maps) == before


def test_a_situation_changes_its_name_and_its_test(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0].id
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    maps.run(brain_edit.add_situation("worse", f"hurt/{block.id}", "if_enraged"))
    maps.run(brain_edit.set_share(f"hurt/{block.id}", f"hurt/{pick.id}", [f"hurt/{first}"], 30))
    maps.run(brain_edit.change_situation("hurt", "low {1}", "switch_hp 20"))
    assert maps.edit_set is not None
    assert [(name, one.table, one.when) for name, one in maps.edit_set.tables.items()] == [
        ("low {1}", block.id, "switch_hp 20"),
        ("worse", f"low {{1}}/{block.id}", "if_enraged"),
    ]
    assert maps.edit_set.cells[f"low {{1}}/{pick.id}"].shares == {f"low {{1}}/{first}": 30}
    maps.run(brain_edit.change_situation("low {1}", "low {1}", "switch_hp 10"))
    maps.refuse(brain_edit.change_situation("worse", "low {1}", "if_enraged"), "already")
    maps.refuse(brain_edit.change_situation("worse", "worse", "switch_hp 60"), "never plays")
    maps.refuse(brain_edit.change_situation("gone", "new", "if_enraged"), "no situation is called")


def test_a_split_stays_when_its_situation_is_changed(maps: Rig) -> None:
    block, pick = picked(maps)
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    maps.run(brain_edit.split_column("near", f"hurt/{pick.id}", "switch_dist 1", f"hurt/{pick.id}"))
    maps.run(brain_edit.change_situation("hurt", "low", "switch_hp 20"))
    assert maps.edit_set is not None
    near = maps.edit_set.tables["near"]
    assert near.table == near.like == f"low/{pick.id}" and near.when == "switch_dist 1"
    maps.refuse(brain_edit.delete(f"{pick.id}|near"), "the Table page makes this code")


def test_a_name_with_braces_is_a_name(maps: Rig) -> None:
    block, pick = picked(maps)
    maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 30))
    maps.run(brain_edit.add_situation("{0} or {}", block.id, "if_enraged"))
    assert maps.edit_set is not None
    assert maps.edit_set.cells["{0} or {}/" + pick.id].shares == {
        "{0} or {}/" + pick.arms[0].id: 30
    }


@pytest.mark.parametrize("number", range(3))
def test_a_situation_on_any_map(maps: Rig, number: int) -> None:
    block, _ = picked(maps, number)
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    copies = [one.id for one in blocks(maps.program, "switch_range") if one.id.startswith("hurt/")]
    assert len(copies) == (1 if number == 2 else 2)


@pytest.mark.parametrize("last", [20, 30, 50])
def test_a_test_that_an_older_situation_answers_is_refused(maps: Rig, last: int) -> None:
    block, _ = picked(maps)
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    gesture = brain_edit.add_situation("other", block.id, f"switch_hp {last}")
    if last > 30:
        maps.run(gesture)
    else:
        maps.refuse(gesture, "one never plays")


def test_the_script_page_works_around_a_situation(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0]
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    made = "the Table page makes this code"
    maps.refuse(brain_edit.delete(f"hurt/{block.id}"), made)
    maps.refuse(brain_edit.set_note(f"hurt/{block.id}", "x"), made)
    maps.refuse(brain_edit.delete(f"{block.id}|hurt"), made)
    maps.refuse(brain_edit.back_to_game(f"{block.id}|hurt"), made)
    maps.refuse(brain_edit.back_to_game(f"hurt/{block.id}"), made)
    maps.refuse(brain_edit.insert(Place.end(f"hurt/{first.id}"), [enter(7, 7)]), made)
    maps.run(brain_edit.put_combo("mine", ["1,2", "1,3"]))
    maps.run(brain_edit.set_share(block.id, pick.id, ["mine"], 8))
    own = next(node.id for node in maps.program.nodes() if "mine" in node.id)
    maps.refuse(brain_edit.remove_arm(own), made)
    maps.refuse(brain_edit.back_to_game(own), made)
    maps.run(brain_edit.insert(Place.before(block.id), [enter(7, 7)]))
    body = next(one for one in maps.program.routines() if one.name == "base_0").body
    assert [one.opcode.name for one in body if isinstance(one, ir.Insn | ir.Block)] == [
        "enter",
        "switch_hp",
        "end",
    ]


def test_a_port_file_names_no_new_code(maps: Rig) -> None:
    block, pick = new_table(maps)
    built = build.Built.from_lift(maps.lift, maps.edit_set)
    gestures = [
        brain_edit.add_situation("hurt", block.id, "switch_hp 30"),
        brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 30),
        brain_edit.split_column("near", picked(maps)[1].id, "switch_dist 3", pick.id),
    ]
    for gesture in gestures:
        with pytest.raises(EditError, match="has no name for it"):
            gesture.on_port(built, Brain(donor=43), {})
    native_id = picked(maps)[0].id
    made = brain_edit.add_situation("hurt", native_id, "switch_hp 30")
    after = made.on_port(built, Brain(donor=43), {})
    assert after.table == {"hurt": {"of": native_id, "when": "switch_hp 30"}}


def test_reverting_a_column_leaves_the_situation_s(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0].id
    maps.run(brain_edit.set_share(block.id, pick.id, [first], 30))
    maps.run(brain_edit.add_situation("hurt", block.id, "switch_hp 30"))
    maps.run(brain_edit.drop_shares(block.id, [pick.id]))
    assert maps.edit_set is not None and [*maps.edit_set.tables] == ["hurt"]
    assert maps.edit_set.cells[f"hurt/{pick.id}"].shares == {f"hurt/{first}": 30}


def test_a_split_goes_with_what_it_hangs_on(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0].id
    maps.run(brain_edit.set_share(block.id, pick.id, [first], 2))
    maps.run(brain_edit.split_column("near", pick.id, "switch_dist 3"))
    maps.run(brain_edit.split_column("nearer", f"near/{pick.id}", "not switch_dist 1"))
    maps.refuse(brain_edit.split_column("no", f"near/{pick.id}", "switch_dist 3"), "never plays")
    maps.run(brain_edit.add_situation("angry", block.id, "if_enraged"))
    part = f"angry/near/{pick.id}"
    maps.run(brain_edit.split_column("like", f"angry/{pick.id}", "switch_dist 4", part))
    assert maps.edit_set is not None
    assert maps.edit_set.cells[f"near/{pick.id}"].shares == {f"near/{first}": 2}
    maps.run(brain_edit.join_column("near"))
    assert [*maps.edit_set.tables] == ["angry"]
    assert {key.rpartition("/")[0] for key in maps.edit_set.cells} == {"", "angry"}
    maps.run(brain_edit.split_column("near", pick.id, "switch_dist 1"))
    maps.run(brain_edit.add_situation("hurt", pick.id, "switch_hp 30"))
    maps.run(brain_edit.drop_shares(block.id, [pick.id]))
    assert [*maps.edit_set.tables] == ["angry", "hurt"]
    assert {key.rpartition("/")[0] for key in maps.edit_set.cells} == {"angry", "hurt"}


def test_a_share_typed_over_what_a_combo_took_is_the_modders(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0].id
    maps.run(brain_edit.take_over("mine", ["1,2"], block.id, [(pick.id, [first], "near")]))
    maps.run(brain_edit.set_share(block.id, pick.id, [first], 0))
    maps.run(brain_edit.drop_combo("mine"))
    assert maps.edit_set is not None and maps.edit_set.cells[pick.id].shares == {first: 0}


def test_a_combo_that_all_others_leave_room_for_stays(maps: Rig) -> None:
    block, pick = picked(maps)
    maps.run(brain_edit.put_combo("mine", ["1,2"]))
    maps.run(brain_edit.set_share(block.id, pick.id, ["mine"], 6))
    for arm, share in zip(pick.arms, (8, 8, 10), strict=True):
        maps.run(brain_edit.set_share(block.id, pick.id, [arm.id], share))
    maps.refuse(brain_edit.drop_combo("mine"), "no combo is left to take the other 6")


def test_two_combos_of_the_same_steps_are_refused(maps: Rig) -> None:
    maps.run(brain_edit.put_combo("mine", ["1,2"]))
    maps.refuse(brain_edit.put_combo("yours", ["1,2"]), "mine has these steps already")
    maps.run(brain_edit.put_combo("ours", ["1,2"], was="mine"))


def test_a_combo_that_could_take_nothing_over_is_refused(maps: Rig) -> None:
    block, pick = picked(maps)
    first = pick.arms[0].id
    maps.run(brain_edit.set_share(block.id, pick.id, [first], 0))
    old = [(pick.id, [first], "near")]
    maps.refuse(brain_edit.take_over("mine", ["1,2"], block.id, old), "has no chance here")


@pytest.mark.parametrize("at", range(3))
def test_a_branch_gives_its_share_back_on_every_map(maps: Rig, at: int) -> None:
    block, pick = picked(maps)
    for number, draws in ((0, 10), (1, 6)):
        maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[number].id], draws))
    maps.run(brain_edit.back_to_game(pick.arms[at].id))
    left = {0: 1, 1: 1, 2: 0}[at]  # the last branch only made room: the whole column goes back
    assert maps.edit_set is None or len(maps.edit_set.cells) == 2
    cells = {} if maps.edit_set is None else maps.edit_set.cells
    assert [len(column.shares) for column in cells.values()] == [left] * len(cells)
    assert bool(cells) is bool(left)


def test_a_block_and_a_routine_give_their_shares_back(maps: Rig) -> None:
    block, pick = picked(maps)
    for ref in (pick.id, block.id, "base_0"):
        maps.run(brain_edit.set_share(block.id, pick.id, [pick.arms[0].id], 20))
        maps.run(brain_edit.back_to_game(ref))
        assert maps.edit_set is None


@pytest.mark.parametrize("seed", range(3))
def test_shares_outlast_any_other_edit(lift: ir.Program, seed: int) -> None:
    fuzz = Fuzz(lift, seed)
    for number in range(20):
        gesture = fuzz.make_share() if number % 3 == 0 else fuzz.make()[0]
        with contextlib.suppress(EditError):
            gesture.edit(fuzz.rig.brain_file, fuzz.rig.row, lift)
            fuzz.ran[gesture.label] += 1
        fuzz.rig.check()
    assert fuzz.ran["Set a share"] > 2


def test_shares_follow_new_code_as_its_ids_shift(maps: Rig) -> None:
    first = picked(maps)[0]
    maps.run(brain_edit.insert(Place.after(first.id), [table(16, 8, 8)]))
    added = ir.Index(maps.program).node("u1.0")
    assert isinstance(added, ir.Block)
    pick = added.arms[0].body[0]
    assert isinstance(pick, ir.Block)
    maps.run(brain_edit.set_share(added.id, pick.id, [pick.arms[0].id], 30))
    maps.run(brain_edit.insert(Place.before(added.id), [enter(7, 7)]))
    assert maps.edit_set is not None
    ((moved, column),) = maps.edit_set.cells.items()
    assert moved != pick.id and list(column.shares.values()) == [30]
    after = ir.Index(maps.program).node(moved)
    assert isinstance(after, ir.Block) and draw.weights(after) == [30, 1, 1]


# ---- notes and names


def test_a_note_on_a_node_a_routine_and_an_insert(site: Site) -> None:
    rig = site.rig
    first_id = site.ids[0]
    rig.run(brain_edit.set_note(first_id, "  why  "))
    edit_set = rig.edit_set
    assert edit_set is not None and edit_set.notes == {first_id: "why"}
    rig.run(brain_edit.set_note(site.scope, "the routine"))
    rig.run(brain_edit.set_note(first_id, ""))
    edit_set = rig.edit_set
    assert edit_set is not None and list(edit_set.notes) == [site.scope]
    rig.run(brain_edit.set_note(site.scope, "   "))
    assert rig.edit_set is None or not rig.edit_set.notes
    rig.refuse(brain_edit.set_note("nowhere", "x"), "no node")


def test_a_note_on_an_insert_by_its_key(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 11)]))
    rig.run(brain_edit.set_note("u1", "mine"))
    assert rig.edit_set is not None and rig.edit_set.notes == {"u1": "mine"}


def test_a_note_follows_its_node_as_ids_shift(site: Site) -> None:
    if site.kind == "native":
        pytest.skip("a game node keeps its id")
    rig = site.rig
    third_id = site.ids[2]
    rig.run(brain_edit.set_note(third_id, "third"))
    rig.run(brain_edit.insert(Place.before(site.ids[0]), [enter(7, 18)]))
    rig.run(brain_edit.delete(site.ids[0]))
    edit_set = rig.edit_set
    assert edit_set is not None
    (ref,) = edit_set.notes
    node = ir.Index(rig.program).node(ref)
    assert isinstance(node, ir.Insn) and (node.args["main"], node.args["sub"]) == (7, 2)


def test_a_routine_is_given_a_display_name(rig: Rig) -> None:
    name = rig.lift.routines()[0].name
    other = rig.lift.routines()[1].name
    rig.run(brain_edit.rename_routine(name, " Opening "))
    edit_set = rig.edit_set
    assert edit_set is not None and edit_set.names == {name: "Opening"}
    rig.refuse(brain_edit.rename_routine(other, "Opening"), "called Opening already")
    rig.refuse(brain_edit.rename_routine(other, name), "called")
    rig.refuse(brain_edit.rename_routine(other, "two\nlines"), "one line")
    rig.refuse(brain_edit.rename_routine(other, "x" * 41), "one line")
    rig.refuse(brain_edit.rename_routine("nowhere", "x"), "no routine")
    rig.run(brain_edit.rename_routine(name, ""))
    assert rig.edit_set is None


def test_a_new_routine_is_renamed_where_code_names_it(lift: ir.Program) -> None:
    rig = Rig(lift)
    edit_set = EditSet.from_lift(lift)
    edit_set.routines["spin"] = parse.nodes("enter 7 0 0\nend return\n")
    edit_set.lists["h0.call"] = ListEdit(append=["spin"])
    edit_set.notes["spin.0"] = "first"
    edit_set.notes["spin"] = "the routine"
    edit_set.combos["mine"] = ("1,2", "call @spin")
    rig.brain_file.put(edit_set)
    rig.run(brain_edit.insert(Place.start(lift.routines()[0].name), parse.nodes("call @spin\n")))
    rig.run(brain_edit.rename_routine("spin", "twirl"))
    edit_set = rig.edit_set
    assert edit_set is not None
    assert edit_set.combos == {"mine": ("1,2", "call @twirl")}
    assert list(edit_set.routines) == ["twirl"] and edit_set.lists["h0.call"].append == ["twirl"]
    assert edit_set.notes == {"twirl.0": "first", "twirl": "the routine"}
    (ins,) = edit_set.inserts.values()
    assert ins.nodes[0].args["routine"] == ir.Sym("twirl")
    rig.refuse(brain_edit.rename_routine("twirl", lift.routines()[0].name), "no free name")
    rig.refuse(brain_edit.rename_routine("twirl", ""), "no free name")
    rig.refuse(brain_edit.rename_routine("twirl", "bad name"), "no name")


# ---- back to the game's


def test_back_to_the_game_for_a_node(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    rig.run(brain_edit.set_pair(ids[0], 3, 4))
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 11)]))
    rig.run(brain_edit.set_note(ids[0], "x"))
    rig.run(brain_edit.earlier(ids[1]))
    rig.run(brain_edit.back_to_game(ids[0]))
    edit_set = rig.edit_set
    assert edit_set is not None and ids[0] not in edit_set.nodes and not edit_set.notes
    assert [insert.anchor.ref for insert in edit_set.inserts.values()] == [
        ids[1]
    ]  # it followed the move
    rig.run(brain_edit.back_to_game(ids[1]))
    assert rig.edit_set is None


def test_back_to_the_game_for_an_arm_and_a_block(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("new code has no game version")
    rig = site.rig
    arm = arms_of(site.program, site.pick)[0].id
    rig.run(brain_edit.set_operands(arm, {"weight": 3}), builds=False)
    rig.run(brain_edit.add_arm(site.pick), builds=False)
    rig.run(brain_edit.back_to_game(site.pick))
    assert rig.edit_set is None or site.pick not in rig.edit_set.nodes
    rig.run(brain_edit.back_to_game(arm))
    rig.run(brain_edit.delete(site.cond), builds=False)
    rig.run(brain_edit.back_to_game(site.cond))
    assert rig.edit_set is None


def test_back_to_the_game_for_a_routine(rig: Rig) -> None:
    routine = rig.lift.routines()[0]
    move = next(
        x.id for x in ir.walk(routine.body) if isinstance(x, ir.Insn) and x.opcode.name == "enter"
    )
    rig.run(brain_edit.set_pair(move, 3, 4))
    rig.run(brain_edit.insert(Place.start(routine.name), [enter(7, 11)]))
    rig.run(brain_edit.rename_routine(routine.name, "Mine"))
    rig.run(brain_edit.set_note(routine.name, "n"))
    rig.run(brain_edit.back_to_game(routine.name))
    assert rig.edit_set is None


def test_back_to_the_game_takes_a_new_routine_away(lift: ir.Program) -> None:
    rig = Rig(lift)
    edit_set = EditSet.from_lift(lift)
    edit_set.routines["spin"] = parse.nodes("enter 7 0 0\nend return\n")
    edit_set.lists["h0.call"] = ListEdit(append=["spin"])
    rig.brain_file.put(edit_set)
    rig.run(brain_edit.back_to_game("spin"))
    assert rig.edit_set is None


def test_back_to_the_game_is_refused_for_new_code(site: Site) -> None:
    if site.kind == "native":
        pytest.skip("it is the game's")
    site.rig.refuse(brain_edit.back_to_game(site.ids[0]), "new code")


def test_an_insert_is_taken_out_with_what_hangs_on_it(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 11), enter(7, 12)]))
    rig.run(brain_edit.set_note("u1", "n"))
    rig.run(brain_edit.insert(Place.after(ids[1]), [enter(7, 13)]))
    rig.run(brain_edit.revert_insert("u1"))
    edit_set = rig.edit_set
    assert edit_set is not None and sorted(edit_set.inserts) == ["u2"] and not edit_set.notes
    rig.refuse(brain_edit.revert_insert("u1"), "no insert")
    rig.run(brain_edit.revert_insert("u2"))
    assert rig.edit_set is None


# ---- the file


def test_a_stale_build_is_refused(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    rig.run(brain_edit.set_pair(ids[0], 3, 4))
    edit_set = rig.edit_set
    assert edit_set is not None
    edit_set.build = "00" * 20
    rig.refuse(brain_edit.set_pair(ids[1], 3, 4), "another build")
    rig.refuse(brain_edit.back_to_game(ids[0]), "another build")


def test_the_lift_must_be_the_rows(rig: Rig) -> None:
    gesture = brain_edit.delete(run_of(rig.lift, 2)[1][0])
    with pytest.raises(EditError, match="row"):
        gesture.edit(rig.brain_file, rig.row + 1, rig.lift)


def test_a_gesture_can_be_run_twice(rig: Rig) -> None:
    _, ids = run_of(rig.lift, 2)
    gesture = brain_edit.insert(Place.after(ids[0]), [enter(7, 11)])
    other = Rig(rig.lift)
    gesture.edit(rig.brain_file, rig.row, rig.lift)
    gesture.edit(other.brain_file, rig.row, rig.lift)
    gesture.edit(other.brain_file, rig.row, rig.lift)
    edit_set, twice = rig.edit_set, other.edit_set
    assert edit_set is not None and twice is not None
    assert len(edit_set.inserts) == 1 and len(twice.inserts) == 1
    assert [len(insert.nodes) for insert in twice.inserts.values()] == [2]


# ---- between the game and new code


def test_a_node_moves_between_the_game_and_new_code(rig: Rig) -> None:
    first = rig.lift.routines()[0].name
    rig.run(brain_edit.insert_code(Place.start(first), "if_enraged\n  enter 3 0 0\nenter 7 10 0\n"))
    block = next(
        candidate for candidate in blocks(rig.program, "if_enraged") if candidate.id.startswith("u")
    )
    second, game = next(
        (routine.name, x.id)
        for routine in rig.lift.routines()[1:]
        for x in ir.walk(routine.body)
        if isinstance(x, ir.Insn) and x.opcode.name == "enter"
    )
    want = rig.model()
    edit.move(want, game, block.id, "start")
    rig.run(brain_edit.move_to(game, Place.start(block.id)), want)
    edit_set = rig.edit_set
    assert edit_set is not None and not edit_set.nodes[game].delete
    assert edit_set.nodes[game].move == Anchor("into", block.id, 0)
    new = next(
        x.id
        for x in rig.program.nodes()
        if isinstance(x, ir.Insn) and x.args == {"main": 7, "sub": 10, "gate": 0}
    )
    want = rig.model()
    model_move(want, new, Place.end(second))
    rig.run(brain_edit.move_to(new, Place.end(second)), want)
    rig.run(brain_edit.back_to_game(game))


def test_a_game_node_moves_beside_new_code(rig: Rig) -> None:
    first_routine, second_routine = rig.lift.routines()[:2]
    rig.run(brain_edit.insert(Place.start(second_routine.name), [enter(7, 11), enter(7, 12)]))
    game = next(x.id for x in first_routine.body if isinstance(x, ir.Insn))
    new = [
        x.id
        for x in rig.program.nodes()
        if isinstance(x, ir.Insn) and x.args.get("main") == 7 and x.args.get("sub", 0) >= 10
    ]
    for where in (Place.after(new[0]), Place.before(new[0]), Place.after(new[1])):
        want = rig.model()
        edit.move(want, game, where.ref, where.where)
        rig.run(brain_edit.move_to(game, where), want, builds=False)
        new = [
            x.id
            for x in rig.program.nodes()
            if isinstance(x, ir.Insn) and x.args.get("main") == 7 and x.args.get("sub", 0) >= 10
        ]
    edit_set = rig.edit_set
    assert edit_set is not None and not edit_set.nodes[game].delete


def test_new_code_moves_between_two_game_scopes(rig: Rig) -> None:
    first_routine, second_routine = rig.lift.routines()[:2]
    rig.run(brain_edit.insert(Place.start(first_routine.name), [enter(7, 11), enter(7, 12)]))
    first = next(
        x.id
        for x in rig.program.nodes()
        if isinstance(x, ir.Insn) and x.args.get("main") == 7 and x.args.get("sub", 0) >= 10
    )
    want = rig.model()
    model_move(want, first, Place.end(second_routine.name))
    rig.run(brain_edit.move_to(first, Place.end(second_routine.name)), want)
    edit_set = rig.edit_set
    assert edit_set is not None and len(edit_set.inserts) == 2


def test_twin_rows_share_their_edits() -> None:
    one, two = world(1), world(2)
    brain_file = brainfile.new(75)
    first_id = next(x.id for x in one.nodes() if isinstance(x, ir.Insn))
    brain_edit.insert(Place.after(first_id), [enter(7, 11)]).edit(brain_file, 1, one)
    edit_set = brain_file.edits(1)
    assert edit_set is not None
    edit_set.also = [2]
    twin = next(
        x.id
        for x in two.nodes()
        if isinstance(x, ir.Insn) and x.id.split(":")[1] != first_id.split(":")[1]
    )
    brain_edit.set_pair(twin, 3, 4).edit(brain_file, 2, two)
    edit_set = brain_file.edits(1)
    assert edit_set is not None and edit_set.also == [2] and 2 not in brain_file.rows
    assert (
        all(key.startswith("1:") for key in edit_set.nodes)
        and edit_set.inserts["u1"].anchor.ref == first_id
    )
    for lifted in (one, two):
        got = editset.apply(lifted, brain_file.edits(lifted.row) or EditSet.from_lift(lifted))
        assert got.ok and snap(got.program) == snap(editset.apply(one, edit_set).program)
    brain_edit.back_to_game(twin).edit(brain_file, 2, two)
    brain_edit.revert_insert("u1").edit(brain_file, 2, two)
    assert brain_file.edits(1) is None and brain_file.edits(2) is None


# ---- the palette


def test_the_palette_holds_each_opcode_once() -> None:
    assert list(brain_edit.PALETTE) == [
        "Moves",
        "Conditions",
        "Switch",
        "Pick one",
        "Flow",
        "Other",
    ]
    ops = [entry.opcode for group in brain_edit.PALETTE.values() for entry in group]
    assert len(ops) == len(set(ops))
    assert set(ops) == set(cat.ENTRIES) - {"switch_enemy_var"}
    assert [entry.opcode for entry in brain_edit.PALETTE["Moves"]] == ["enter"]
    assert all(
        cat.kind_of(entry.entry.opcode) is cat.Kind.CONDITION
        for entry in brain_edit.PALETTE["Conditions"]
    )
    assert {entry.opcode for entry in brain_edit.PALETTE["Pick one"]} == {
        "random",
        "random_shifted",
    }
    assert {"call", "goto", "end", "repeat"} <= {
        entry.opcode for entry in brain_edit.PALETTE["Flow"]
    }


def test_a_default_node_is_valid(lift: ir.Program) -> None:
    """Every entry builds, inserted into a routine, with nothing wrong with the node itself."""
    intrinsic = {"ASSEMBLE", "UNRESOLVED", "RANDOM_WEIGHTS", "WEIGHT_ZERO", "REPEAT_COUNT"}
    intrinsic |= {"ORDERED", "GATE_NONZERO", "PAIR_RANGE", "RANDOM_NESTED", "REPEAT_NESTED"}
    entries = [entry for group in brain_edit.PALETTE.values() for entry in group]
    rig = Rig(lift)
    first = lift.routines()[0].name
    rig.run(
        brain_edit.insert(Place.start(first), [entry.node() for entry in entries]), builds=False
    )
    edit_set = rig.edit_set
    assert edit_set is not None
    found = build.Built.from_lift(lift, edit_set).findings
    assert not [
        finding for finding in found if finding.code in intrinsic or finding.code.startswith("DOC_")
    ]


def test_the_default_nodes_are_what_a_user_expects() -> None:
    pairs = {(3, 27): "stomp", (0, 4): "roar"}
    enter_ = brain_edit.default_node("enter", pairs)
    assert isinstance(enter_, ir.Insn) and (enter_.args["main"], enter_.args["sub"]) == (0, 4)
    other = brain_edit.default_node("enter")
    assert isinstance(other, ir.Insn) and (other.args["main"], other.args["sub"]) == (0, 1)
    cond = brain_edit.default_node("if_aware")
    assert isinstance(cond, ir.Block) and cond.head == [] and cond.arms == []
    pick = brain_edit.default_node("random")
    assert isinstance(pick, ir.Block) and [arm.args["weight"] for arm in pick.arms] == [16, 16]
    switch = brain_edit.default_node("switch_hp")
    assert isinstance(switch, ir.Block) and [arm.sub for arm in switch.arms] == [1, 2]
    rep = brain_edit.default_node("repeat")
    assert isinstance(rep, ir.Block) and rep.args == {"count": 2}
    sec = brain_edit.default_node("if_in_section")
    assert isinstance(sec, ir.Block) and sec.args == {"section": 0xFFFF}
    for entry in brain_edit.PALETTE["Other"]:
        assert entry.node().opcode.name == entry.opcode
    with pytest.raises(EditError, match="no opcode"):
        brain_edit.default_node("nope")


def test_a_default_node_is_new_each_time() -> None:
    entry = brain_edit.PALETTE["Pick one"][0]
    first, second = entry.node(), entry.node()
    assert first == second and first is not second


# ---- the bar


def named(brain_program: ir.Program, opcode: str) -> Any:
    return next(
        x
        for x in brain_program.nodes()
        if isinstance(x, ir.Insn | ir.Block) and x.opcode.name == opcode
    )


def test_the_bar_of_a_move_offers_its_pairs(lift: ir.Program) -> None:
    node = named(lift, "enter")
    pairs = {(3, 27): "stomp", (0, 4): "roar", (node.args["main"], node.args["sub"]): "own"}
    got = brain_edit.bar(node, lift, words=cat.Words(pairs))
    assert got.ref == node.id and got.title == "Move"
    assert [control.name for control in got.controls] == ["main", "sub", "gate"]
    assert got.pairs[0].value == (node.args["main"], node.args["sub"])
    assert [choice.text for choice in got.pairs][:1] == [cat.pair_text(*got.pairs[0].value, pairs)]
    assert {choice.value for choice in got.pairs} == set(pairs)
    sub = got.control("sub")
    assert (sub.low, sub.high, sub.value) == (0, 255, node.args["sub"])
    gate = got.control("gate")
    assert gate.choices == ()
    with pytest.raises(EditError, match="no operand"):
        got.control("nope")


def test_the_bar_sets_and_swaps(rig: Rig) -> None:
    node = named(rig.lift, "enter")
    got = brain_edit.bar(node, rig.lift)
    rig.run(got.pair(3, 4))
    rig.run(got.set("gate", 0))
    assert got.set("sub", 1).label == "Set Sub"
    cond = next(
        block for block in blocks(rig.lift, shape=Shape.IF_ELSE) if block.opcode.name == "if_aware"
    )
    swap = brain_edit.bar(cond, rig.lift)
    assert "if_provoked" in {entry.name for entry in swap.swaps} and "if_aware" not in {
        entry.name for entry in swap.swaps
    }
    assert all(cat.kind_of(entry.opcode) is cat.Kind.CONDITION for entry in swap.swaps)
    rig.run(swap.swap("if_provoked"))
    with pytest.raises(EditError, match="cannot become"):
        swap.swap("enter")


def test_swaps_keep_every_operand(lift: ir.Program) -> None:
    node = brain_edit.default_node("if_in_pair")
    swaps = {swap.name for swap in brain_edit.bar(node, lift).swaps}
    assert swaps == {"if_hunter_in_pair"}
    assert brain_edit.bar(named(lift, "enter"), lift).swaps == ()
    pick = named(lift, "random")
    assert {swap.name for swap in brain_edit.bar(pick, lift).swaps} == set()


def test_the_bar_of_a_call_lists_the_entries(lift: ir.Program) -> None:
    node = named(lift, "call")
    names = {lift.routines()[0].name: "Opening"}
    got = brain_edit.bar(node, lift, words=cat.Words(routines=names), fresh=["spin"])
    target = got.control("routine")
    values = [choice.value for choice in target.choices]
    table = next(
        iter(
            candidate
            for candidate in lift.tables().values()
            if candidate.name == "call_l" or candidate.name.endswith("call_l")
        )
    )
    assert values[: len(table.slots)] == list(range(len(table.slots)))
    assert values[-1] == ir.Sym("spin") and "new routine" in target.choices[-1].text
    assert any("empty" in choice.text for choice in target.choices) == (None in table.slots)
    goto = named(lift, "goto")
    base = brain_edit.bar(goto, lift, words=cat.Words(routines=names)).control("routine")
    assert base.choices[0].text.endswith("Opening") or "base_0" in base.choices[0].text


def test_the_bar_of_an_arm(site: Site) -> None:
    arm = arms_of(site.program, site.pick)[0]
    block = get_block(site.program, site.pick)
    got = brain_edit.bar(arm, site.program, block=block)
    weight = got.control("weight")
    assert weight.value == arm.args["weight"] and (weight.low, weight.high) == (0, 255)
    assert got.swaps == () and got.pairs == ()
    case = next(candidate for candidate in arms_of(site.program, site.switch) if candidate.sub == 1)
    switch = get_block(site.program, site.switch)
    bar_ = brain_edit.bar(case, site.program, block=switch)
    assert [control.name for control in bar_.controls] == list(case.args)
    site.rig.run(bar_.set(next(iter(case.args)), 9))
    with pytest.raises(EditError, match="needs its block"):
        brain_edit.bar(arm, site.program)
    other = arms_of(site.program, site.cond)[0]
    assert (
        brain_edit.bar(other, site.program, block=get_block(site.program, site.cond)).controls == ()
    )


def test_the_bar_words_its_choices(lift: ir.Program) -> None:
    end = brain_edit.bar(named(lift, "end"), lift).control("kind")
    assert {choice.value for choice in end.choices} == set(cat.END_KIND_INFO)
    node = brain_edit.default_node("if_in_section")
    sec = brain_edit.bar(node, lift).control("section")
    assert sec.choices[0] == brain_edit.Choice(0xFFFF, "any area") and sec.high == 0xFFFF
    near = cat.Words(maps={141: (3,), 142: (3,), 99: (11,)})
    node.args["section"] = 142
    got = brain_edit.bar(node, lift, words=near).control("section")
    assert [choice.text for choice in got.choices] == ["any area", "141  st141", "142  st142"]
    var = brain_edit.bar(
        brain_edit.default_node("set_var"), lift, words=cat.Words(vars={4: "hunt"})
    )
    assert var.control("var").choices[4] == brain_edit.Choice(4, "4  hunt")
    apply_ = brain_edit.bar(brain_edit.default_node("self_heal"), lift).control("apply")
    assert [choice.text for choice in apply_.choices] == ["apply", "no-op"]
    deg = brain_edit.bar(brain_edit.default_node("if_off_facing"), lift).control("deg")
    assert (deg.low, deg.high) == (0, 255)
    signed = brain_edit.bar(brain_edit.default_node("if_pursuit_off_facing"), lift).control("deg")
    assert (signed.low, signed.high) == (-128, 127)


def test_check_operands_is_edit_modify(lift: ir.Program) -> None:
    node = named(lift, "enter")
    assert brain_edit.check_operands(node, {"sub": 3}) == {
        "main": node.args["main"],
        "sub": 3,
        "gate": 0,
    }
    for args, text in (({"sub": 256}, "does not fit"), ({"x": 1}, "takes"), ({}, "nothing")):
        with pytest.raises(EditError, match=text):
            brain_edit.check_operands(node, args)
        probe = copy_of(lift)
        with pytest.raises(EditError):
            edit.modify(probe, node.id, **args)
    arm = arms_of(lift, blocks(lift, shape=Shape.RANDOM)[0].id)[0]
    block = blocks(lift, shape=Shape.RANDOM)[0]
    assert brain_edit.check_operands(arm, {"weight": 3}, block) == {"weight": 3}
    with pytest.raises(EditError, match="does not fit"):
        brain_edit.check_operands(arm, {"weight": 256}, block)
    with pytest.raises(EditError, match="takes"):
        brain_edit.check_operands(block, {"zzz": 1})


# ---- the file names game nodes by id


def test_wrapping_game_nodes_moves_them_and_copies_nothing(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("only game nodes")
    rig = site.rig
    first, second = site.order()[:2]
    rig.run(brain_edit.wrap_if([first, second], "if_enraged"))
    edit_set = rig.edit_set
    assert edit_set is not None and len(edit_set.inserts) == 1
    assert not any(node_edit.delete for node_edit in edit_set.nodes.values())
    assert [edit_set.nodes[x].move for x in (first, second)] == [
        Anchor("into", "u1.0", 0),
        Anchor("after", first),
    ]
    (shell,) = edit_set.inserts["u1"].nodes
    assert isinstance(shell, ir.Block) and shell.head == []


def test_wrapping_in_a_pick_moves_them_into_its_first_branch(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("only game nodes")
    first, second = site.order()[:2]
    site.rig.run(brain_edit.wrap_pick([first, second], (20, 12)))
    edit_set = site.rig.edit_set
    assert edit_set is not None and edit_set.nodes[first].move == Anchor("into", "u1.1", 0)
    assert edit_set.nodes[second].move == Anchor("after", first)


def test_replacing_a_game_node_is_an_opcode_not_new_code(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("only game nodes")
    rig = site.rig
    rig.run(brain_edit.replace(site.ids[0], "wait"))
    rig.run(brain_edit.replace(site.cond, "if_provoked"))
    edit_set = rig.edit_set
    assert edit_set is not None and not edit_set.inserts
    assert (edit_set.nodes[site.ids[0]].opcode, edit_set.nodes[site.cond].opcode) == (
        "wait",
        "if_provoked",
    )
    assert edit_set.nodes[site.ids[0]].args == {"frames": 0}
    rig.run(brain_edit.replace(site.cond, get_block(site.rig.lift, site.cond).opcode.name))
    assert site.cond not in rig.edit_set.nodes


def test_a_block_that_becomes_another_keeps_its_arms_by_edit(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("only game nodes")
    rig = site.rig
    pick = get_block(site.program, site.pick)
    rig.run(brain_edit.replace(site.pick, "random_shifted"), builds=False)  # a pick inside a pick
    edit_set = rig.edit_set
    assert edit_set is not None and edit_set.nodes[site.pick].opcode == "random_shifted"
    assert edit_set.nodes[site.pick].args == {"shift": 0} and not edit_set.inserts
    arms = get_block(site.program, site.pick).arms
    assert [arm.args for arm in arms] == [arm.args for arm in pick.arms]


def test_a_game_node_moves_into_a_new_block_by_its_id(site: Site) -> None:
    if site.kind != "native":
        pytest.skip("only game nodes")
    rig = site.rig
    rig.run(brain_edit.insert_code(Place.before(site.ids[0]), "if_enraged\n  enter 7 10 0\n"))
    rig.run(brain_edit.move_to(site.ids[0], Place.end("u1.0")))
    edit_set = rig.edit_set
    assert edit_set is not None and edit_set.nodes[site.ids[0]].move == Anchor("after", "u1.1")
    assert not any(node_edit.delete for node_edit in edit_set.nodes.values())


def test_the_end_of_a_scope_is_before_its_end_or_goto(site: Site) -> None:
    rig = site.rig
    body = get_scope(site.program, site.scope)
    end_index = live_end(body)
    rig.run(brain_edit.insert(Place.end(site.scope), [enter(7, 18)]))
    got = get_scope(site.program, site.scope)
    new = got[end_index]
    assert isinstance(new, ir.Insn) and new.args["sub"] == 18
    assert [node.id for node in got[end_index + 1 :]] == [
        node.id for node in body[end_index:]
    ] or site.kind != "native"
    assert len(got) == len(body) + 1


def test_the_end_of_a_scope_without_a_terminal_is_its_last_node(rig: Rig) -> None:
    scope, body = next(
        (scope_name, scope_body)
        for scope_name, scope_body in scopes(rig.lift)
        if scope_body and not live_end_found(scope_body)
    )
    rig.run(brain_edit.insert(Place.end(scope), [enter(7, 18)]))
    got = get_scope(rig.program, scope)
    assert [node.id for node in got[:-1]] == [node.id for node in body] and got[-1].id.startswith(
        "u"
    )
    ending = next(routine for routine in rig.lift.routines() if live_end_found(routine.body))
    end_index = live_end(ending.body)
    rig.run(brain_edit.insert(Place.end(ending.name), [enter(7, 19)]))
    got = get_scope(rig.program, ending.name)
    assert got[end_index].id.startswith("u") and [node.id for node in got[end_index + 1 :]] == [
        node.id for node in ending.body[end_index:]
    ]


def test_a_gesture_applies_the_edit_set_once(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = editset.apply

    def counting(lift: ir.Program, edit_set: EditSet) -> editset.Applied:
        calls.append(edit_set)
        return real(lift, edit_set)

    monkeypatch.setattr(editset, "apply", counting)
    scope, ids = run_of(rig.lift, 2, lambda x: x.args["main"] < 8)
    for gesture in (
        brain_edit.insert(Place.after(ids[0]), [enter(7, 11)]),
        brain_edit.set_pair(ids[1], 3, 4),
        brain_edit.set_note(ids[0], "n"),
        brain_edit.insert(Place.before(ids[0]), [enter(7, 12)]),
        brain_edit.delete(ids[0]),
        brain_edit.wrap_if([ids[1]], "if_enraged"),
    ):
        calls.clear()
        gesture.edit(rig.brain_file, rig.row, rig.lift)
        assert len(calls) == 1, gesture.label


def test_a_gesture_starts_from_the_edit_set_the_file_has(rig: Rig) -> None:
    """The check of one gesture is the next one's view, unless the file changed in between."""
    _, ids = run_of(rig.lift, 3)
    rig.run(brain_edit.insert(Place.after(ids[0]), [enter(7, 11)]))
    edit_set = rig.edit_set
    assert edit_set is not None
    edit_set.node(ids[1]).delete = True  # something else wrote to the file
    rig.refuse(brain_edit.set_pair(ids[1], 3, 4), "no node")
    rig.run(brain_edit.set_pair(ids[2], 3, 4))
    assert ids[1] in rig.edit_set.nodes and rig.edit_set.nodes[ids[1]].delete  # type: ignore[union-attr]


# ---- builds


def test_the_usual_edits_build_clean(lift: ir.Program) -> None:
    """Each of these leaves a program the checks have nothing to say against, errors at least."""
    rig = Rig(lift)
    routine = lift.routines()[1]
    scope, ids = run_of(lift, 2, lambda x: x.args["main"] < 8)
    cond = min(
        (block for block in blocks(lift, shape=Shape.IF_ELSE) if block.arms and block.arms[0].body),
        key=size,
    )
    bare = min((block for block in blocks(lift, shape=Shape.IF_ELSE) if not block.arms), key=size)
    pick = min(
        (block for block in blocks(lift, shape=Shape.RANDOM) if len(block.arms) > 2), key=size
    )
    steps = [
        brain_edit.set_pair(ids[0], 3, 5),
        brain_edit.insert_entry(Place.before(ids[1]), brain_edit.PALETTE["Moves"][0]),
        brain_edit.insert_code(Place.after(ids[1]), "if_enraged\n  enter 3 0 0\n"),
        brain_edit.wrap_if([ids[0]], "if_aware"),
        brain_edit.add_else(bare.id),
        brain_edit.add_arm(pick.id),
        brain_edit.set_share(pick.id, pick.id, [pick.arms[0].id], 3),
        brain_edit.earlier(ids[1]),
        brain_edit.set_note(routine.name, "a note"),
        brain_edit.rename_routine(routine.name, "Mine"),
        brain_edit.replace(cond.id, "if_provoked"),
    ]
    for gesture in steps:
        rig.run(gesture, builds=True)
    assert rig.edit_set is not None and not rig.edit_set.is_empty()


# ---- chains of gestures against a model


LIMITS = ("called",)
"""What a gesture may refuse though its model cannot: a name in use."""


class Fuzz:
    """Random gestures on one rig. Each one has a model, the same change made with `edit`'s
    functions to a copy of the program as it was; the program a gesture leaves must read the
    same, and the file must stay in normal form."""

    def __init__(self, lift: ir.Program, seed: int) -> None:
        self.rig = Rig(lift)
        self.rig.lift_ids = {x.id for x in lift.nodes()}
        self.rng = random.Random(seed)
        self.refused: collections.Counter[str] = collections.Counter()
        self.ran: collections.Counter[str] = collections.Counter()

    def nodes(self) -> list[ir.Insn | ir.Block]:
        return [x for x in self.rig.program.nodes() if isinstance(x, ir.Insn | ir.Block)]

    def scope(self) -> str:
        return self.rng.choice([scope_name for scope_name, _ in scopes(self.rig.program)])

    def place(self) -> Place:
        if self.rng.random() < 0.5:
            return Place(self.rng.choice(["before", "after"]), self.rng.choice(self.nodes()).id)
        return Place(self.rng.choice(["start", "end"]), self.scope())

    def entry(self) -> brain_edit.PaletteEntry:
        names = [
            "enter",
            "if_aware",
            "random",
            "switch_hp",
            "wait",
            "if_enraged",
            "repeat",
            "set_var",
        ]
        want = self.rng.choice(names)
        return next(
            entry
            for group in brain_edit.PALETTE.values()
            for entry in group
            if entry.opcode == want
        )

    def make(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        kind = self.rng.choice(
            ["insert"] * 3
            + ["delete"] * 2
            + ["shift", "move", "replace", "wrap", "arm", "operand", "weights", "word", "back"]
        )
        return getattr(self, f"make_{kind}")()  # type: ignore[no-any-return]

    def make_insert(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        place, node = self.place(), self.entry().node()

        def model(brain_program: ir.Program) -> None:
            model_insert(brain_program, place, [edit.copy([node])[0]])

        return brain_edit.insert(place, [node]), model

    def make_delete(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        node = self.rng.choice(self.nodes())
        return brain_edit.delete(node.id), lambda program: edit.remove(program, node.id)

    def make_shift(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        node = self.rng.choice(self.nodes())
        shift = self.rng.choice([-1, 1])

        def model(brain_program: ir.Program) -> None:
            home = ir.Index(brain_program).home(node.id)
            position = next(index for index, x in enumerate(home) if x.id == node.id) + shift
            if not 0 <= position < len(home):
                raise EditError("end")
            edit.move(brain_program, node.id, home[position].id, "before" if shift < 0 else "after")

        return (brain_edit.earlier if shift < 0 else brain_edit.later)(node.id), model

    def make_move(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        node, place = self.rng.choice(self.nodes()), self.place()
        return brain_edit.move_to(node.id, place), lambda program: model_move(
            program, node.id, place
        )

    def make_replace(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        node = self.rng.choice(self.nodes())
        swaps = brain_edit.bar(node, self.rig.program).swaps
        if not swaps:
            return self.make_delete()
        opcode = self.rng.choice(swaps).name

        def model(brain_program: ir.Program) -> None:
            old = ir.Index(brain_program).node(node.id)
            assert isinstance(old, ir.Insn | ir.Block)
            if isinstance(old, ir.Insn):
                new: ir.Node = edit.build(opcode, dict(old.args))
            else:
                new = edit.build(
                    opcode,
                    dict(old.args),
                    head=edit.clone(old.head),
                    arms=[
                        ir.Arm(arm.sub, dict(arm.args), edit.clone(arm.body)) for arm in old.arms
                    ],
                )
            edit.replace(brain_program, node.id, new)

        return brain_edit.replace(node.id, opcode), model

    def make_wrap(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        _, body = self.rng.choice(list(scopes(self.rig.program)))
        if not body:
            return self.make_delete()
        position = self.rng.randrange(len(body))
        part = body[position : position + self.rng.randint(1, 3)]
        refs = [x.id for x in part]
        pick = self.rng.random() < 0.3

        def model(brain_program: ir.Program) -> None:
            index = ir.Index(brain_program)
            kids = edit.clone([index.node(ref) for ref in refs])  # type: ignore[arg-type]
            block = (
                edit.random([(16, kids), (16, [])]) if pick else edit.if_("if_enraged", then=kids)
            )
            edit.insert(brain_program, refs[0], [block])
            for ref in refs:
                edit.remove(brain_program, ref)

        return (
            brain_edit.wrap_pick(refs) if pick else brain_edit.wrap_if(refs, "if_enraged")
        ), model

    def make_arm(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        block = self.rng.choice(
            [node for node in self.nodes() if isinstance(node, ir.Block)] or [None]
        )
        if block is None:
            return self.make_delete()
        if self.rng.random() < 0.5 or not block.arms:
            shape = block.opcode.shape

            def add(brain_program: ir.Program) -> None:
                found_block = ir.Index(brain_program).node(block.id)
                assert isinstance(found_block, ir.Block)
                if shape is Shape.IF_ELSE:
                    edit.add_arm(brain_program, block.id, ir.Arm(1, {}, []))
                elif shape is Shape.RANDOM:
                    weights = [candidate.args["weight"] for candidate in found_block.arms]
                    top = weights.index(max(weights))
                    if sum(weights) != 32 or weights[top] < 2:
                        raise EditError("evened")  # the gesture evens it out; not modelled
                    edit.modify(
                        brain_program,
                        found_block.arms[top].id,
                        weight=weights[top] - weights[top] // 2,
                    )
                    edit.add_arm(
                        brain_program, block.id, ir.Arm(1, {"weight": weights[top] // 2}, [])
                    )
                elif shape is Shape.SWITCH:
                    cases = [candidate for candidate in found_block.arms if candidate.sub == 1]
                    dflt = next(
                        (
                            index
                            for index, candidate in enumerate(found_block.arms)
                            if candidate.sub == 2
                        ),
                        len(found_block.arms),
                    )
                    (name,) = [operand.name for operand in operands(found_block.opcode.label)]
                    value = cases[-1].args[name] + 1 if cases else 0
                    edit.add_arm(
                        brain_program, block.id, ir.Arm(1, {name: value}, []), position=dflt
                    )
                else:
                    edit.add_arm(brain_program, block.id, ir.Arm(1, {}, []))

            return brain_edit.add_arm(block.id), add
        arm = self.rng.choice(block.arms)

        def take(brain_program: ir.Program) -> None:
            found_block = ir.Index(brain_program).node(block.id)
            assert isinstance(found_block, ir.Block)
            if block.opcode.shape is Shape.RANDOM and len(found_block.arms) > 1:
                index = [candidate.id for candidate in found_block.arms].index(arm.id)
                near = found_block.arms[index - 1 if index else 1]
                edit.modify(brain_program, near.id, weight=near.args["weight"] + arm.args["weight"])
            edit.delete_arm(brain_program, arm.id)

        return brain_edit.remove_arm(arm.id), take

    def make_operand(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        node = self.rng.choice([x for x in self.nodes() if x.args] or self.nodes())
        controls = brain_edit.bar(node, self.rig.program).controls
        if not controls:
            return self.make_delete()
        control = self.rng.choice(controls)
        if control.choices and isinstance(control.choices[0].value, ir.Sym):
            return self.make_delete()
        if (
            isinstance(node, ir.Insn)
            and node.opcode.sub_layouts
            and control.name == operands(node.opcode.args)[0].name
        ):
            return self.make_delete()  # a new layout needs operands the model asks for
        value = self.rng.randint(max(control.low, 0), min(control.high, 40))
        return brain_edit.set_operands(node.id, {control.name: value}), lambda program: edit.modify(
            program, node.id, **{control.name: value}
        )

    def make_weights(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        picks = [
            node
            for node in self.nodes()
            if isinstance(node, ir.Block) and node.opcode.shape is Shape.RANDOM
        ]
        if not picks:
            return self.make_delete()
        arm, weight = self.rng.choice(self.rng.choice(picks).arms), self.rng.randint(0, 32)

        def model(brain_program: ir.Program) -> None:
            edit.modify(brain_program, arm.id, weight=weight)

        return brain_edit.set_operands(arm.id, {"weight": weight}), model

    def make_share(self) -> Gesture:
        picks = [node for node in blocks(self.rig.program, "random") if node.arms]
        pick = self.rng.choice(picks)
        return brain_edit.set_share(
            pick.id, pick.id, [self.rng.choice(pick.arms).id], self.rng.randint(0, 20)
        )

    def make_word(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        """A note or a name: the program reads the same."""
        if self.rng.random() < 0.5:
            return brain_edit.set_note(
                self.rng.choice(self.nodes()).id, "note"
            ), lambda program: None
        names = [routine.name for routine in self.rig.lift.routines()]
        return brain_edit.rename_routine(
            self.rng.choice(names), "Name " + str(self.rng.randint(0, 9))
        ), (lambda program: None)

    def make_back(self) -> tuple[Gesture, Callable[[ir.Program], None]]:
        """Back to the game's: what the program becomes is the editor's to say, not modelled."""
        game = [node for node in self.nodes() if node.id in self.rig.lift_ids]
        if not game:
            return self.make_delete()
        return brain_edit.back_to_game(self.rng.choice(game).id), lambda program: None

    def step(self) -> None:
        rig = self.rig
        gesture, model = self.make()
        want = rig.model()
        try:
            model(want)
        except EditError:
            want = None  # type: ignore[assignment]
        before = brainfile.dumps(rig.brain_file)
        try:
            gesture.edit(rig.brain_file, rig.row, rig.lift)
        except EditError as error:
            assert brainfile.dumps(rig.brain_file) == before
            self.refused[f"{gesture.label}: {str(error)[:50]}"] += 1
            if want is not None and not any(limit in str(error) for limit in LIMITS):
                raise AssertionError(
                    f"{gesture.label} refused where the model is not: {error}"
                ) from error
            return
        assert want is not None, f"{gesture.label} ran where the model refuses"
        self.ran[gesture.label] += 1
        if gesture.label not in ("Back to the game's",):
            assert rig.snap() == snap(want), gesture.label
        rig.check()


@pytest.mark.parametrize("seed", range(5))
def test_a_chain_of_gestures_keeps_the_file_whole(lift: ir.Program, seed: int) -> None:
    fuzz = Fuzz(lift, seed)
    for _ in range(45 if lift.row == 1 else 15):
        fuzz.step()
    assert sum(fuzz.ran.values()) > 10
