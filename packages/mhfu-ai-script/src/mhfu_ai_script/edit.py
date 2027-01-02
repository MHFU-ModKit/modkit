# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Edit a program in place: build nodes, put them in routines, change lists and headers, and
turn the labels of new code into list indexes.

    from mhfu_ai_script import edit, ir
    edit.replace(p, hub.id, edit.insn("enter", 3, 0, 0))
    edit.add(p, ir.Routine("spin", [edit.insn("enter", 3, 0, 0), edit.insn("end", 1)]))
    edit.put(p, "base_0", [edit.insn("call", ir.Sym("spin"))])
    q = edit.resolve(p)                 # a copy: `call` has its list index now

    edit.modify(p, hub.id, sub=2)       # same id, new operands
    edit.move(p, hub.id, other.id, where="after")
    edit.unwrap(p, block.id, "then")    # the block is gone, its then-branch stays
    edit.reorder_arms(p, pick.id, [b.id, a.id])

Builders return nodes with no id; inserting gives each (arms too) an `n<k>`. A node whose place
or operands an edit changes is new code from then on (no `pc`), its `origin` the id it had. An
edit that cannot be done raises EditError and leaves the program as it was.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from mhfu_ai_script import asm, draw, ir
from mhfu_ai_script.opcodes import (
    BY_NAME,
    FIRST_DEEP,
    NUMBERED,
    Opcode,
    Operand,
    Ref,
    Shape,
    marker_sub,
    operands,
    slot,
)

__all__ = [
    "EditError",
    "add",
    "add_arm",
    "add_deep",
    "build",
    "clone",
    "copy",
    "copy_arm",
    "delete_arm",
    "everything",
    "fork_table",
    "ids_by_offset",
    "if_",
    "insert",
    "insert_arm",
    "insn",
    "modify",
    "move",
    "put",
    "put_in",
    "random",
    "remove",
    "renew",
    "reorder_arms",
    "repeat",
    "replace",
    "resolve",
    "set_slot",
    "stamp",
    "switch",
    "taken",
    "unwrap",
]

_T = TypeVar("_T", bound=ir.Item)
_N = TypeVar("_N")


class EditError(ValueError):
    """An edit the program cannot take."""


# ---- builders


def _opcode(name: str) -> Opcode:
    try:
        return BY_NAME[name]
    except KeyError:
        raise EditError(f"{name} is no opcode") from None


def _bind(what: str, names: Sequence[Operand], values: Sequence[ir.Value]) -> dict[str, ir.Value]:
    """The operands by name, each checked against its width."""
    if len(names) != len(values):
        raise EditError(
            f"{what} takes {[operand.name for operand in names]}, not {len(values)} operand(s)"
        )
    for operand, value in zip(names, values, strict=True):
        if isinstance(value, ir.Sym):
            continue
        if not isinstance(value, int):
            raise EditError(f"{what}: {operand.name} {value!r} is no number")
        try:
            value.to_bytes(operand.size, "big", signed=operand.signed)
        except OverflowError:
            raise EditError(
                f"{what}: {operand.name} {value} does not fit {operand.size} byte(s)"
            ) from None
    return {operand.name: value for operand, value in zip(names, values, strict=True)}


def _block(name: str, *shapes: Shape) -> Opcode:
    opcode = _opcode(name)
    if opcode.shape not in shapes:
        raise EditError(f"{name} is not a {'/'.join(shape.value for shape in shapes)} block")
    return opcode


def insn(name: str, *args: ir.Value) -> ir.Insn:
    """A plain instruction, operands by position; the first picks the layout where it varies
    (`set_target`)."""
    opcode = _opcode(name)
    if opcode.coded:
        raise EditError(f"{name} opens a block: use if_, switch, random or repeat")
    first = args[0] if args else None
    layout = opcode.layout(first) if opcode.sub_layouts and isinstance(first, int) else opcode.args
    return ir.Insn(opcode, _bind(name, operands(layout), args))


def if_(
    name: str,
    *args: ir.Value,
    then: Sequence[ir.Node],
    else_: Sequence[ir.Node] | None = None,
) -> ir.Block:
    opcode = _block(name, Shape.IF_ELSE)
    arms = [] if else_ is None else [ir.Arm(1, {}, list(else_))]
    return ir.Block(opcode, _bind(name, opcode.opener, args), list(then), arms)


def switch(
    name: str,
    *args: ir.Value,
    cases: Sequence[Sequence[Any]],
    default: Sequence[ir.Node] | None = None,
) -> ir.Block:
    """A switch, bucket or zone block; a case is `(*operands, body)` with the operands of
    `opcode.label`, so `(body,)` where it has none."""
    opcode = _block(name, Shape.SWITCH, Shape.BUCKET, Shape.ZONE)
    if default is not None and opcode.shape is not Shape.SWITCH:
        raise EditError(f"{name} has no default")
    arms = []
    for *vals, body in cases:
        arms.append(ir.Arm(1, _bind(f"{name} case", operands(opcode.label), vals), list(body)))
    if default is not None:
        arms.append(ir.Arm(2, {}, list(default)))
    return ir.Block(opcode, _bind(name, opcode.opener, args), [], arms)


def random(branches: Sequence[tuple[int, Sequence[ir.Node]]], shift: int | None = None) -> ir.Block:
    """A weighted pick, `[(weight, body), ...]`. Weights under 32 get an empty last branch with
    the rest; `shift` makes it a `random_shifted`."""
    total = sum(weight for weight, _ in branches)
    if total > draw.DRAW or any(weight < 0 for weight, _ in branches):
        raise EditError(f"random weights add up to {total}, and 32 is all there is")
    arms = [ir.Arm(1, {"weight": weight}, list(body)) for weight, body in branches]
    if total < draw.DRAW:
        arms.append(ir.Arm(1, {"weight": draw.DRAW - total}, []))
    if len(arms) > draw.ARMS:
        raise EditError(f"a random has at most {draw.ARMS} branches")
    opcode = _opcode("random" if shift is None else "random_shifted")
    return ir.Block(
        opcode, {} if shift is None else _bind(opcode.name, opcode.opener, [shift]), [], arms
    )


def repeat(count: int, body: Sequence[ir.Node]) -> ir.Block:
    opcode = _opcode("repeat")
    return ir.Block(opcode, _bind("repeat", opcode.opener, [count]), list(body), [])


def _named(what: str, ops: Sequence[Operand], args: Mapping[str, ir.Value]) -> dict[str, ir.Value]:
    """The operands `ops` from `args` by name, each checked against its width."""
    names = [operand.name for operand in ops]
    if set(args) != set(names):
        raise EditError(f"{what} takes {names}, not {sorted(args)}")
    return _bind(what, ops, [args[name] for name in names])


def _check_arms(opcode: Opcode, arms: Sequence[ir.Arm]) -> None:
    """Whether `arms` is what a block of `opcode` can hold, in this order."""
    shape = opcode.shape
    subs = [arm.sub for arm in arms]
    if shape is Shape.IF_ELSE and (len(arms) > 1 or any(sub != 1 for sub in subs)):
        raise EditError(f"{opcode.name} has at most one arm, its else")
    if shape is Shape.SWITCH:
        if any(sub not in (1, 2) for sub in subs) or subs.count(2) > 1 or 2 in subs[:-1]:
            raise EditError(f"{opcode.name} takes cases and one default, last")
    if shape in NUMBERED and (not arms or any(sub != 1 for sub in subs)):
        raise EditError(f"{opcode.name} needs arms, each of kind 1")
    for index, arm in enumerate(arms):
        sub = marker_sub(shape, arm.sub, index)
        if opcode.role(sub) != "mid":
            raise EditError(f"{opcode.name} has no marker {sub} for its arm {index}")
        _named(f"{opcode.name} arm", operands(opcode.layout(sub)), arm.args)


def build(
    name: str,
    args: Mapping[str, ir.Value],
    *,
    head: Sequence[ir.Node] = (),
    arms: Sequence[ir.Arm] = (),
) -> ir.Node:
    """The node `name` with operands by name: the dict form of `insn` and the block builders.
    `head` is an if's then-branch or a repeat's body."""
    opcode = _opcode(name)
    if not opcode.coded:
        if head or arms:
            raise EditError(f"{name} is no block")
        return ir.Insn(opcode, _named(name, operands(opcode.plain_layout(args)), args))
    if head and opcode.shape not in (Shape.IF_ELSE, Shape.REPEAT):
        raise EditError(f"{name} has no head; its nodes go in its arms")
    block = ir.Block(opcode, _named(name, opcode.opener, args), list(head), list(arms))
    _check_arms(opcode, block.arms)
    return block


# ---- copies


def _ident(node: ir.Located, clone: bool) -> dict[str, Any]:
    if clone:
        return {"id": "", "pc": None, "origin": node.id or node.origin}
    return {"id": node.id, "pc": node.pc, "origin": node.origin}


def _copy(nodes: Sequence[ir.Node], clone: bool) -> list[ir.Node]:
    """A deep copy; a clone has no ids and addresses, and names its source in `origin`."""
    out: list[ir.Node] = []
    for node in nodes:
        if isinstance(node, ir.Insn):
            out.append(ir.Insn(node.opcode, dict(node.args), **_ident(node, clone)))
            continue
        arms = [
            ir.Arm(arm.sub, dict(arm.args), _copy(arm.body, clone), **_ident(arm, clone))
            for arm in node.arms
        ]
        close = None if clone else node.close
        head = _copy(node.head, clone)
        out.append(
            ir.Block(node.opcode, dict(node.args), head, arms, close=close, **_ident(node, clone))
        )
    return out


def clone(nodes: Sequence[ir.Node]) -> list[ir.Node]:
    """Copies of `nodes` to insert elsewhere: new code, each naming its source in `origin`."""
    return _copy(nodes, True)


def copy(nodes: Sequence[ir.Node]) -> list[ir.Node]:
    """Copies that share nothing mutable with `nodes`, ids and addresses as they are."""
    return _copy(nodes, False)


def copy_arm(arm: ir.Arm) -> ir.Arm:
    return ir.Arm(arm.sub, dict(arm.args), copy(arm.body), **_ident(arm, False))


def _labelled(nodes: Sequence[ir.Node]) -> bool:
    return any(isinstance(value, ir.Sym) for node in ir.walk(nodes) for value in node.args.values())


def copy_program(program: ir.Program, share: bool = False) -> ir.Program:
    """A copy that shares nothing mutable with `program`; with `share`, one that keeps the items an
    edit of labels leaves alone: the routines with none, data, blobs and headers."""
    items: list[ir.Item] = []
    for item in program.items:
        match item:
            case ir.Routine():
                keep = share and not _labelled(item.body)
                items.append(
                    item
                    if keep
                    else ir.Routine(item.name, copy(item.body), item.tail, item.address)
                )
            case ir.Table():
                items.append(item if share else ir.Table(item.name, list(item.slots), item.address))
            case ir.Data():
                items.append(
                    item
                    if share
                    else ir.Data(item.name, item.data, dict(item.labels), item.address)
                )
            case ir.Blob():
                items.append(item if share else ir.Blob(item.data, item.address))
            case ir.Header():
                items.append(
                    item
                    if share
                    else ir.Header(item.name, list(item.fields), item.variants, item.address)
                )
    return ir.Program(program.row, program.base, items, program.end, program.sha1)


# ---- node edits


def _anchor(index: ir.Index, nid: str) -> ir.Located:
    try:
        return index.node(nid)
    except KeyError:
        raise EditError(f"no node {nid}") from None


def everything(items: Sequence[ir.Located]) -> Iterator[ir.Located]:
    """The items and everything under them, arms included, in source order."""
    for x in items:
        if isinstance(x, ir.Arm):
            yield x
            yield from ir.walk(x.body)
        else:
            yield from ir.walk([x])


def _ids(program: ir.Program, index: ir.Index, nodes: Sequence[ir.Located]) -> None:
    """Give the nodes (arms too) with no id a fresh one; an id in use is an error."""
    mine = list(everything(nodes))
    seen: set[str] = set()
    for node in mine:
        if node.id and (node.id in seen or node.id in index):
            raise EditError(f"{node.id} is in the program already")
        seen.add(node.id)
    next_number = int(program.fresh(mine)[1:])
    for node in mine:
        if not node.id:
            node.id, next_number = f"n{next_number}", next_number + 1


def stamp(prefix: str, items: Sequence[ir.Located]) -> None:
    """Name new code `<prefix>.<i>` in source order, arms too, and make it addressless."""
    for index, x in enumerate(everything(items)):
        x.id, x.pc = f"{prefix}.{index}", None
        if isinstance(x, ir.Block):
            x.close = None


def _position(home: Sequence[_N], node: _N) -> int:
    """Where `node` itself sits in `home`; a list's `index` would find an equal node."""
    return next(index for index, x in enumerate(home) if x is node)


def insert(program: ir.Program, nid: str, nodes: Sequence[ir.Node], *, after: bool = False) -> None:
    """Put `nodes` before the node `nid`, or after it. For an arm, at the start of its body, or
    the end."""
    index = ir.Index(program)
    anchor = _anchor(index, nid)
    new = list(nodes)
    _ids(program, index, new)
    if isinstance(anchor, ir.Arm):
        position = len(anchor.body) if after else 0
        anchor.body[position:position] = new
    else:
        home = index.home(nid)
        position = _position(home, anchor) + after
        home[position:position] = new


def put(program: ir.Program, routine: str, nodes: Sequence[ir.Node], position: int = 0) -> None:
    """Put `nodes` into a routine's body at position `position`: the way into an empty one."""
    routine_item = _item(program, routine, ir.Routine)
    if not 0 <= position <= len(routine_item.body):
        raise EditError(f"{routine} has {len(routine_item.body)} nodes; {position} is out of range")
    new = list(nodes)
    _ids(program, ir.Index(program), new)
    routine_item.body[position:position] = new


def _owned(index: ir.Index, nid: str) -> tuple[ir.Node, list[ir.Node]]:
    node = _anchor(index, nid)
    if isinstance(node, ir.Arm):
        raise EditError(f"{nid} is an arm, not a node")
    return node, index.home(nid)


def remove(program: ir.Program, nid: str) -> None:
    node, home = _owned(ir.Index(program), nid)
    del home[_position(home, node)]


def replace(program: ir.Program, nid: str, node: ir.Node) -> None:
    index = ir.Index(program)
    old_node, home = _owned(index, nid)
    _ids(program, index, [node])
    home[_position(home, old_node)] = node


def _owner(program: ir.Program, arm: ir.Arm) -> ir.Block:
    """The block an arm belongs to."""
    for node in program.nodes():
        if isinstance(node, ir.Block) and any(candidate is arm for candidate in node.arms):
            return node
    raise EditError(f"{arm.id} is in no block")


def _bodies(node: ir.Node) -> Iterator[list[ir.Node]]:
    """Every list of nodes in the subtree of `node`."""
    for x in ir.walk([node]):
        if isinstance(x, ir.Block):
            yield x.head
        elif isinstance(x, ir.Arm):
            yield x.body


def renew(node: ir.Located) -> None:
    """Make `node` new code, as an edit that changes it or its place does: its `pc` goes, its id
    stays, and `origin` says it was native."""
    if node.pc is not None:
        node.origin = node.id or None
        node.pc = None


def _scope(program: ir.Program, index: ir.Index, target: str) -> list[ir.Node]:
    """The list `target` names: a routine's body, a block's head (an if's then-branch, a repeat's
    body) or an arm's body."""
    for item in program.items:
        if isinstance(item, ir.Routine) and item.name == target:
            return item.body
    try:
        target_node = index.node(target)
    except KeyError:
        raise EditError(f"no routine or node {target}") from None
    if isinstance(target_node, ir.Arm):
        return target_node.body
    if isinstance(target_node, ir.Block):
        if target_node.opcode.shape not in (Shape.IF_ELSE, Shape.REPEAT):
            raise EditError(f"{target_node.opcode.name} has no head; name one of its arms")
        return target_node.head
    raise EditError(f"{target} is an instruction, with no place inside")


def put_in(
    program: ir.Program, target: str, nodes: Sequence[ir.Node], position: int | None = None
) -> None:
    """Put `nodes` into the list `target` names (a routine, a block's head or an arm) at
    position `position`, by default the end."""
    index = ir.Index(program)
    dest = _scope(program, index, target)
    insertion = len(dest) if position is None else position
    if not 0 <= insertion <= len(dest):
        raise EditError(f"{target} has {len(dest)} nodes; {insertion} is out of range")
    new = list(nodes)
    _ids(program, index, new)
    dest[insertion:insertion] = new


def modify(p: ir.Program, nid: str, /, **args: ir.Value) -> None:
    """Change operands of a node, block opener or arm, by name. It keeps its id and becomes new
    code. An opcode whose layout depends on its first operand (`set_target`) takes the operands
    of the new layout, keeping those it has."""
    index = ir.Index(p)
    node = _anchor(index, nid)
    if not args:
        raise EditError(f"nothing to change on {nid}")
    match node:
        case ir.Insn():
            what, ops = node.opcode.name, operands(node.opcode.plain_layout({**node.args, **args}))
        case ir.Block():
            what, ops = node.opcode.name, node.opcode.opener
        case ir.Arm():
            block = _owner(p, node)
            sub = marker_sub(block.opcode.shape, node.sub, _position(block.arms, node))
            what, ops = f"{block.opcode.name} arm", operands(block.opcode.layout(sub))
    names = [operand.name for operand in ops]
    if extra := sorted(set(args) - set(names)):
        raise EditError(f"{what} takes {names}, not {extra}")
    merged = {**node.args, **args}
    if missing := [name for name in names if name not in merged]:
        raise EditError(f"{what} needs {missing} too")
    node.args = _bind(what, ops, [merged[name] for name in names])
    renew(node)


def move(program: ir.Program, nid: str, target: str, where: str = "before") -> None:
    """Move a node, with all that is in it, before or after the node `target` (an arm: at the start
    or the end of its body), or `where` is `start` or `end` of the list `target` names (a routine, a
    block's head or an arm). It becomes new code."""
    if where not in ("before", "after", "start", "end"):
        raise EditError(f"{where!r} is no place: before, after, start or end")
    index = ir.Index(program)
    node, home = _owned(index, nid)
    beside = where in ("before", "after")
    if beside:
        anchor = _anchor(index, target)
        if any(x is anchor for x in ir.walk([node])):
            raise EditError(f"{target} is {nid} or inside it")
        dest = anchor.body if isinstance(anchor, ir.Arm) else index.home(target)
    else:
        anchor = None
        dest = _scope(program, index, target)
        if any(dest is body for body in _bodies(node)):
            raise EditError(f"{target} is inside {nid}")
    del home[_position(home, node)]
    if anchor is None or isinstance(anchor, ir.Arm):
        position = len(dest) if where in ("after", "end") else 0
    else:
        position = _position(dest, anchor) + (where == "after")
    dest[position:position] = [node]
    renew(node)


def _kept(block: ir.Block, keep: str | None) -> list[ir.Node]:
    """The nodes of the branch of `block` that `keep` names: `then` (an if's or a repeat's head),
    `else`, an arm's id; None for nothing."""
    if keep is None:
        return []
    if keep == "then":
        if block.opcode.shape not in (Shape.IF_ELSE, Shape.REPEAT):
            raise EditError(f"{block.opcode.name} has no then-branch")
        return block.head
    if keep == "else":
        if block.opcode.shape is not Shape.IF_ELSE or not block.arms:
            raise EditError(f"{block.opcode.name} {block.id} has no else")
        return block.arms[0].body
    for arm in block.arms:
        if arm.id == keep:
            return arm.body
    raise EditError(f"{keep} is no arm of {block.id}")


def unwrap(program: ir.Program, nid: str, keep: str | None) -> None:
    """Replace the block `nid` by the body of one branch (`then`, `else` or an arm's id) or by
    nothing. What stays at the top of the branch becomes new code: it runs unguarded now."""
    index = ir.Index(program)
    node, home = _owned(index, nid)
    if not isinstance(node, ir.Block):
        raise EditError(f"{nid} is no block")
    body = list(_kept(node, keep))
    for x in body:
        renew(x)
    position = _position(home, node)
    home[position : position + 1] = body


# ---- arms


def add_arm(program: ir.Program, nid: str, arm: ir.Arm, position: int | None = None) -> None:
    """Put `arm` into the block `nid` at position `position` among its arms, by default last. The
    block becomes new code."""
    index = ir.Index(program)
    block = _anchor(index, nid)
    if not isinstance(block, ir.Block):
        raise EditError(f"{nid} is no block")
    insertion = len(block.arms) if position is None else position
    if not 0 <= insertion <= len(block.arms):
        raise EditError(f"{nid} has {len(block.arms)} arms; {insertion} is out of range")
    arms = [*block.arms[:insertion], arm, *block.arms[insertion:]]
    _check_arms(block.opcode, arms)
    _ids(program, index, [arm])
    block.arms[:] = arms
    renew(block)


def insert_arm(program: ir.Program, nid: str, arm: ir.Arm, *, after: bool = False) -> None:
    """Put `arm` before the arm `nid`, or after it."""
    index = ir.Index(program)
    anchor = _anchor(index, nid)
    if not isinstance(anchor, ir.Arm):
        raise EditError(f"{nid} is no arm")
    block = _owner(program, anchor)
    position = _position(block.arms, anchor) + after
    arms = [*block.arms[:position], arm, *block.arms[position:]]
    _check_arms(block.opcode, arms)
    _ids(program, index, [arm])
    block.arms[:] = arms
    renew(block)


def delete_arm(program: ir.Program, nid: str) -> None:
    """Remove an arm and all that is in it; its block becomes new code."""
    anchor = _anchor(ir.Index(program), nid)
    if not isinstance(anchor, ir.Arm):
        raise EditError(f"{nid} is no arm")
    block = _owner(program, anchor)
    arms = [arm for arm in block.arms if arm is not anchor]
    _check_arms(block.opcode, arms)
    block.arms[:] = arms
    renew(block)


def reorder_arms(program: ir.Program, nid: str, order: Sequence[str]) -> None:
    """Put the arms of the block `nid` in the order of these ids, which name each arm once. The
    block becomes new code."""
    block = _anchor(ir.Index(program), nid)
    if not isinstance(block, ir.Block):
        raise EditError(f"{nid} is no block")
    by_id = {arm.id: arm for arm in block.arms}
    if sorted(order) != sorted(by_id) or len(by_id) != len(block.arms):
        raise EditError(f"{nid} has the arms {list(by_id)}, not {list(order)}")
    arms = [by_id[arm_id] for arm_id in order]
    _check_arms(block.opcode, arms)
    block.arms[:] = arms
    renew(block)


def ids_by_offset(img: asm.Image) -> dict[int, str]:
    """The id of the node whose bytes start at each offset of the image: `Image.nodes` the other
    way round."""
    return {off: nid for nid, (off, _) in img.nodes.items()}


# ---- items


def _item(program: ir.Program, name: str, kind: type[_T]) -> _T:
    for item in program.items:
        if isinstance(item, kind) and getattr(item, "name", None) == name:
            return item
    raise EditError(f"no {kind.__name__.lower()} named {name}")


def _names(item: ir.Item) -> set[str]:
    """The names an item answers to: its own, and a data run's labels."""
    match item:
        case ir.Blob():
            return set()
        case ir.Data():
            return {item.name, *item.labels}
        case _:
            return {item.name}


def taken(program: ir.Program) -> set[str]:
    """Every name in the program: its items' and the labels of its data runs."""
    return {name for item in program.items for name in _names(item)}


def add(program: ir.Program, item: ir.Item) -> None:
    """Append a new item: no address, and a name nothing has."""
    if item.address is not None:
        raise EditError("a new item has no address")
    if clash := sorted(_names(item) & taken(program)):
        raise EditError(f"{clash[0]} names something already")
    if isinstance(item, ir.Routine):
        _ids(program, ir.Index(program), item.body)
    program.items.append(item)


def set_slot(program: ir.Program, table: str, index: int, entry: ir.Entry) -> None:
    """Set a list's slot; one past the end grows the list by one."""
    table_item = _item(program, table, ir.Table)
    if not 0 <= index <= len(table_item.slots):
        raise EditError(
            f"{table} has {len(table_item.slots)} entries; slot {index} would leave a gap"
        )
    if index >= ir.MAX_LIST:
        raise EditError(f"{table} cannot hold more than {ir.MAX_LIST} entries")
    table_item.slots[index : index + 1] = [entry]


def fork_table(program: ir.Program, header: str, field: int) -> str:
    """Give a header its own copy of the list one of its fields names, so that editing it leaves
    the headers that shared the list as they were, or an empty list where the field names none;
    the list's name."""
    header_item = _item(program, header, ir.Header)
    name = header_item.fields[field] if field < len(header_item.fields) else field
    if name is not None and not isinstance(name, str):
        raise EditError(f"{header} has no list in field {field}")
    slots = [] if name is None else list(_item(program, name, ir.Table).slots)
    used = taken(program)
    stem = f"{header}_{slot(field).name}_l"
    new, number = stem, 1
    while new in used:
        number += 1
        new = f"{stem}{number}"
    program.items.append(ir.Table(new, slots))
    header_item.fields[field] = new
    return new


def add_deep(program: ir.Program, header: str, table: str) -> int:
    """Give a header a new field naming `table` as a `call_deep` list; the `table` operand."""
    header_item = _item(program, header, ir.Header)
    _item(program, table, ir.Table)
    if len(header_item.fields) < FIRST_DEEP:
        raise EditError(
            f"{header} has {len(header_item.fields)} fields, fewer than the fixed {FIRST_DEEP}"
        )
    header_item.fields.append(table)
    return len(header_item.fields) - 1 - FIRST_DEEP


# ---- labels


@dataclass
class _Label:
    routine: str
    node: ir.Insn
    operand: str
    label: str
    ref: Ref
    under: dict[str, int] = field(default_factory=dict)
    """The index in the list of each header that reaches the routine."""


def _labels(program: ir.Program) -> list[_Label]:
    """The labels on list operands; a label on any other operand is an error."""
    out: list[_Label] = []
    for routine in program.routines():
        for node in ir.walk(routine.body):
            tagged = (
                {name: (sym, ref) for name, sym, ref in ir.labels(node)}
                if isinstance(node, ir.Insn)
                else {}
            )
            for name, value in node.args.items():
                if not isinstance(value, ir.Sym):
                    continue
                if name not in tagged or not isinstance(node, ir.Insn):
                    raise EditError(
                        f"{routine.name}: {name} is the label {value.label!r} and names no list"
                    )
                out.append(_Label(routine.name, node, name, value.label, tagged[name][1]))
    return out


def resolve(program: ir.Program, *, share: bool = False) -> ir.Program:
    """A copy with every label replaced by its list index: its slot in the list of each header
    that reaches the routine, a new last slot where it has none. Every header must agree. With
    `share` the copy keeps the items it does not change, so it must not be edited."""
    out = copy_program(program, share)
    names = taken(out)
    tables = out.tables()
    grown: set[str] = set()
    headers = {header.name: header for header in out.headers()}
    reach = out.reach()
    labels = _labels(out)
    for lab in labels:
        if lab.label not in names:
            raise EditError(f"nothing is named {lab.label}")
        if not reach[lab.routine]:
            raise EditError(
                f"{lab.routine}: the label {lab.label!r} is in a routine no header reaches"
            )
        for header_name in reach[lab.routine]:
            fields = headers[header_name].fields
            table = fields[lab.ref.field] if lab.ref.field < len(fields) else None
            if not isinstance(table, str) or table not in tables:
                raise EditError(
                    f"{header_name} has no {slot(lab.ref.field).name} list for {lab.label!r}"
                )
            if lab.label not in tables[table].slots:
                if len(tables[table].slots) >= ir.MAX_LIST:
                    raise EditError(f"{table} cannot hold more than {ir.MAX_LIST} entries")
                if share and table not in grown:  # the list is the program's own until now
                    old = tables[table]
                    tables[table] = ir.Table(table, list(old.slots), old.address)
                    out.items[out.items.index(old)] = tables[table]
                    grown.add(table)
                tables[table].slots.append(lab.label)
            lab.under[header_name] = tables[table].slots.index(lab.label)
        if len(set(lab.under.values())) > 1:
            seen = " and ".join(
                f"{item_name} under {header_name}" for header_name, item_name in lab.under.items()
            )
            raise EditError(f"{lab.routine}: the label {lab.label!r} is slot {seen}")
    for lab in labels:
        lab.node.args[lab.operand] = next(iter(lab.under.values()))
    return out
