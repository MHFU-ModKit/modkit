# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A combat table of its own for a situation: where a test holds, the monster goes by a copy.

    [row.75.table.hurt]
    of = "75:09D54FF0"      # the block of the table that is copied
    when = "switch_hp 30"   # an `if_...` with its operands, or a switch and the case that is meant

In the script it is `if test: copy, else: table`, there and where other maps run the same table.
What is in the copy goes by the situation's name and the id it was copied from, `hurt/75:09D5501A`,
so that `cells` can name it. The file's order counts: of two situations of one table the first is
asked first. One that no longer fits is a `Misfit`, and its table stays as it was."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from mhfu_ai_script import check, combat, combat_edit, doc, edit, ir
from mhfu_ai_script.combat_edit import FULL, GONE, Misfit
from mhfu_ai_script.opcodes import BY_NAME, Shape
from mhfu_ai_script.refs import inside, is_name

__all__ = ["Situation", "Situations", "data", "needing", "put", "read", "settled", "tables"]

_OF, _WHEN = "of", "when"


@dataclass(frozen=True)
class Situation:
    """A table that is copied, and the test under which the copy plays."""

    table: str
    """The id of the table's block, or what it was made from (`Located.origin`)."""
    when: str
    """The test, one line."""


Situations = OrderedDict[str, Situation]
"""By name. An `OrderedDict`, since two are equal only in the same order."""


def data(situations: Mapping[str, Situation]) -> doc.Plain:
    """What `read` reads back."""
    return {name: {_OF: one.table, _WHEN: one.when} for name, one in situations.items()}


def read(value: object) -> Situations:
    """The situations of a file, in its order; a DocError names what is wrong."""
    out = Situations()
    for name, entry in doc.table("table", value).items():
        what = f"table {name}"
        if not name.strip() or "/" in name or not is_name(name):
            raise doc.DocError(f"{name!r} is no name for a situation")
        one = doc.table(what, entry, (_OF, _WHEN))
        texts = (doc.text(f"{what} {key}", one.get(key, "")) for key in (_OF, _WHEN))
        out[name] = Situation(*texts)
    return out


def needing(situations: Mapping[str, Situation], names: Collection[str]) -> set[str]:
    """Those of `situations` that go with `names`: they and, of a copy of theirs, all others."""
    return {
        name
        for name, one in situations.items()
        if name in names or not set(names).isdisjoint(inside(one.table)[0])
    }


def _asked(when: str, then: Sequence[ir.Node], else_: Sequence[ir.Node]) -> ir.Block:
    """The block that runs `then` where the test `when` holds, and `else_` elsewhere."""
    opcode_name, *words = when.split() or [""]
    opcode = BY_NAME.get(opcode_name)
    try:
        values = [int(word, 0) for word in words]
    except ValueError:
        raise edit.EditError(f"{when!r}: its operands are numbers") from None
    if opcode is not None and opcode.shape is Shape.IF_ELSE:
        return edit.if_(opcode_name, *values, then=then, else_=else_)
    if opcode is not None and opcode.shape is Shape.SWITCH:
        return edit.switch(opcode_name, cases=[(*values, then)], default=else_)
    raise edit.EditError(f"{when!r} is no test")


def _copy(name: str, table: ir.Block) -> list[ir.Node]:
    made = edit.copy([table])
    for node in edit.everything(made):
        node.id, node.origin = f"{name}/{node.id}", f"{name}/{node.origin or node.id}"
        node.pc = None
        if isinstance(node, ir.Block):
            node.close = None
    return made


def _wrap(name: str, when: str, table: ir.Block, home: list[ir.Node]) -> ir.Block:
    """Put the test around `table` in the list it sits in."""
    at = next(at for at, node in enumerate(home) if node is table)
    block = _asked(when, _copy(name, table), [table])
    block.id = f"{name}/{table.id}.0"
    for number, arm in enumerate(block.arms, 1):
        arm.id = f"{name}/{table.id}.{number}"
    home[at] = block
    return block


def tables(program: ir.Program, table: str) -> list[ir.Block]:
    """The blocks `table` names, by id or else by what they were made from, and their equals."""
    nodes = [node for node in program.nodes() if isinstance(node, ir.Block)]
    named = [node for node in nodes if node.id == table] or [
        node for node in nodes if node.origin == table
    ]
    equal = {names[one.id] for one in named for names in combat_edit.on_other_maps(program, one.id)}
    return named + [node for node in nodes if node.id in equal and node not in named]


def _place(program: ir.Program, name: str, one: Situation) -> None:
    index, places = ir.Index(program), check.Places(program)
    placed: list[tuple[ir.Block, ir.Block, list[ir.Node]]] = []
    why = ""
    try:
        for table in tables(program, one.table):
            home, around = index.home(table.id), list(index.around(table.id))
            block = _wrap(name, one.when, table, home)
            placed.append((block, table, home))
            routine = index.routine(table.id).name
            if not why and (why := places.refused(routine, around[::-1], [block])):
                why = f"the table cannot stand twice: {why}"
            if not why and (why := check.unread([block, *around])):
                why = f"the table is too long to stand twice: {why}"
    except edit.EditError as error:
        raise Misfit(GONE, str(error)) from None
    if why:
        for block, table, home in placed:
            home[next(at for at, node in enumerate(home) if node is block)] = table
        raise Misfit(FULL, why)


def settled(program: ir.Program, name: str, one: Situation) -> bool:
    """Whether the way to its table says already if the test of a situation that `program` has
    holds, so that either the copy or the table never plays."""
    wanted = {one.table, f"{name}/{one.table}"}
    origins = {node.id: node.origin for node in program.nodes()}
    for header in program.headers():
        for sheet in combat.read(program, header).sheets:
            wanted -= {sheet.id, origins[sheet.id]}
        if not wanted:
            return False
    return True


def put(program: ir.Program, situations: Mapping[str, Situation]) -> dict[str, Misfit]:
    """Give the tables of `program` their copies, in place, each situation after the one it is in;
    why the others have none, by name."""
    waiting, misfits = dict(situations), {}
    while waiting:
        name = next((name for name, one in waiting.items() if tables(program, one.table)), "")
        if not name:
            break
        try:
            _place(program, name, waiting.pop(name))
        except Misfit as misfit:
            misfits[name] = misfit
    return misfits | {name: Misfit(GONE, "the table is gone") for name in waiting}
