# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's behaviour graph (`mhfu_port.behaviour`) as document edits, and what the canvas shows
of it.

No toolkit: the Behaviour tab calls these, one undo step per gesture (`Gesture`); a refusal is
the manifest's own `ManifestError`, so its checks are the only ones. Paths, priority, validity
and references are the package's; this module names the canvas's nodes and ports and reads the
graph for them.
"""

from __future__ import annotations

import itertools
import typing
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from mhfu_port import behaviour, sequence
from mhfu_port.behaviour import KINDS, Block, MoveNode, Param, Path, Trigger
from mhfu_port.manifest import Manifest, ManifestError

if TYPE_CHECKING:
    from mhfu_studio.monster.document import PortDocument

Point = tuple[float, float]
#: a move's node is `move:<name>`; a block id has no colon
MOVE = "move:"
IN, OUT = "in", "out"
PLAY, WHILE, THEN = "play", "while playing", "then"
"""A move node's ports: the input, then the two outputs."""
ALL = "all"
"""The scope that is the whole canvas, as stored; any other is a trigger's key."""
ORDER, CANVAS = "order", "canvas"
"""What All shows: every rule as a framed row in the order they are checked, or the canvas as
stored."""
INSERTABLE = ("condition", "modifier", "effect")
"""The roles of the blocks a rule holds besides its first."""
ROLE_TITLES = {"state": "State"}
"""A palette group's title where the role in plural is not it."""


class Wire(NamedTuple):
    src: str
    src_port: str
    dst: str
    dst_port: str


class Edits(Protocol):
    """What an edit needs of a document: `PortDocument`, or a `Gesture` gathering its edits."""

    @property
    def manifest(self) -> Manifest: ...

    def edit(self, change: Callable[[Manifest], object]) -> None: ...


class Gesture:
    """The edits of one gesture, run against the document as it was and committed together as
    one undo step. The first refusal refuses all of it."""

    def __init__(self, doc: PortDocument) -> None:
        self._doc = doc
        self._changes: list[Callable[[Manifest], object]] = []
        self._said: list[str] = []
        self._refused: str | None = None

    @property
    def manifest(self) -> Manifest:
        return self._doc.manifest

    def edit(self, change: Callable[[Manifest], object]) -> None:
        self._changes.append(change)

    def run(self, callback: Callable[[Edits], str]) -> None:
        if self._refused is None:
            try:
                self._said.append(callback(self))
            except ManifestError as error:
                self._refused = str(error)

    def commit(self) -> str:
        """The one undo step; the edits' messages in one line."""
        if self._refused is not None:
            raise ManifestError(self._refused)
        if self._changes:
            changes = self._changes
            self._doc.edit(lambda draft: [change(draft) for change in changes])
        return "; ".join(self._said)


# nodes


def move_id(name: str) -> str:
    return MOVE + name


def move_name(node: str) -> str | None:
    """The move a node stands for; None for a block."""
    return node.removeprefix(MOVE) if node.startswith(MOVE) else None


def _block(manifest: Manifest, block_id: str) -> Block:
    blk = manifest.behaviour.blocks.get(block_id)
    if blk is None:
        raise ManifestError(f"no block {block_id}")
    return blk


def _move(manifest: Manifest, name: str) -> None:
    if name not in manifest.moves:
        raise ManifestError(f"no move {name!r}")


def _say(manifest: Manifest, node: str) -> str:
    """A node in words: a block by its title, a move by its name."""
    name = move_name(node)
    return name if name is not None else KINDS[_block(manifest, node).kind].title


def _node(manifest: Manifest, name: str) -> MoveNode:
    """The move's node; one at its automatic spot is made when it has none."""
    return manifest.behaviour.moves.setdefault(name, MoveNode(spots(manifest)[name]))


def rounded_point(point: Point) -> Point:
    return round(float(point[0]), 1), round(float(point[1]), 1)


# reading


def wires(manifest: Manifest) -> list[Wire]:
    """Every stored link, as the wire it is drawn as."""
    graph = manifest.behaviour
    out = [
        Wire(block_id, OUT, node_id, IN)
        for block_id, blk in graph.blocks.items()
        for node_id in blk.next
    ]
    out += [
        Wire(block_id, OUT, move_id(move_name), PLAY)
        for block_id, blk in graph.blocks.items()
        for move_name in blk.play
    ]
    out += [
        Wire(move_id(move_name), WHILE, block_id, IN)
        for move_name, node in graph.moves.items()
        for block_id in node.during
    ]
    out += [
        Wire(move_id(name), THEN, move_id(move_def.after), PLAY)
        for name, move_def in manifest.moves.items()
        if move_def.after
    ]
    return out


class Focus(NamedTuple):
    """What stays bright when nodes are selected."""

    nodes: frozenset[str]
    wires: frozenset[Wire]


def focus(manifest: Manifest, rule_paths: Sequence[Path], ids: Collection[str]) -> Focus | None:
    """The rules through `ids`, whole, with the moves each hands on to; the nodes `ids` always.
    None when nothing is selected."""
    if not ids:
        return None
    nodes, lit = set(ids), set[Wire]()
    for rule_path in rule_paths:
        names = sequence.chain(manifest, rule_path.play) if rule_path.play else []
        steps = [move_id(name) for name in names]
        start = [move_id(rule_path.during)] if rule_path.during else []
        if not {*start, *rule_path.blocks, *steps} & set(ids):
            continue
        lit.update(
            Wire(source_id, OUT, target_id, IN)
            for source_id, target_id in zip(rule_path.blocks, rule_path.blocks[1:], strict=False)
        )
        if start:
            lit.add(Wire(start[0], WHILE, rule_path.blocks[0], IN))
        if steps:
            lit.add(Wire(rule_path.blocks[-1], OUT, steps[0], PLAY))
        lit.update(
            Wire(move_id(name), THEN, move_id(after), PLAY)
            for name in names
            if (after := manifest.moves[name].after) in manifest.moves
        )
        nodes.update(start, rule_path.blocks, steps)
    return Focus(frozenset(nodes), frozenset(lit))


def then(manifest: Manifest, name: str) -> list[str]:
    """The moves `name` hands to in turn; a sequence that rings ends with the move it hands back
    to."""
    steps = sequence.chain(manifest, name)[1:]
    last = steps[-1] if steps else name
    back = manifest.moves[last].after if last in manifest.moves else None
    return [*steps, *([back] if back else [])]


def spots(manifest: Manifest) -> dict[str, Point]:
    """Where each move sits: its node's place, else a column right of everything placed, in
    sequence order so a chain sits together."""
    graph = manifest.behaviour
    clear = [blk.position[0] + behaviour.COLUMN for blk in graph.blocks.values()]
    clear += [node.position[0] + behaviour.LEFT for node in graph.moves.values()]
    x = max(clear, default=float(behaviour.LEFT))
    order = [move_name for steps in sequence.groups(manifest).values() for move_name in steps]
    return {
        move_name: graph.moves[move_name].position
        if move_name in graph.moves
        else (x, float(index * behaviour.ROW))
        for index, move_name in enumerate(order)
    }


class Reading(NamedTuple):
    """What the graph says of itself."""

    paths: list[Path]
    priority: dict[str, list[int]]
    """Block id -> the 1-based places in `paths` of the paths that end at it; a path that plays
    nothing ends at its last block too."""
    loose: list[str]
    refused: dict[str, str]
    """Block id -> why, for the blocks on a path `compile` refuses."""
    capped: str | None
    """Set when the paths outnumber the rules the seam holds."""


def read(manifest: Manifest) -> Reading:
    rule_paths = behaviour.paths(manifest)
    priority: dict[str, list[int]] = {}
    for number, rule_path in enumerate(rule_paths, 1):
        priority.setdefault(rule_path.blocks[-1], []).append(number)
    return Reading(
        rule_paths,
        priority,
        behaviour.loose(manifest),
        behaviour.refused(manifest),
        capped(manifest, rule_paths),
    )


def capped(manifest: Manifest, rule_paths: Sequence[Path] | None = None) -> str | None:
    """Why the paths are too many for the rules the seam holds; None when they fit."""
    count = len(behaviour.paths(manifest) if rule_paths is None else rule_paths)
    return (
        f"{count} paths, the seam holds {behaviour.SEAM_RULES}"
        if count > behaviour.SEAM_RULES
        else None
    )


def part_options(manifest: Manifest, optional: bool) -> list[tuple[str, int | None]]:
    """The parts to pick from: the manifest's named ones, then `part k`; `any` for none."""
    out: list[tuple[str, int | None]] = [("any", None)] if optional else []
    out += [(label, part) for part, label in behaviour.part_labels(manifest).items()]
    return out


def main_options() -> list[tuple[str, int]]:
    return [(str(state), state) for state in behaviour.MAIN_STATES]


def options(manifest: Manifest, kind: str) -> dict[str, list[tuple[str, object]]]:
    """The (label, value) choices of `kind`'s parts and main states, and the names in use, by
    param."""
    out: dict[str, list[tuple[str, object]]] = {}
    for param in KINDS[kind].params:
        if param.type == "part":
            out[param.name] = list(part_options(manifest, param.optional))
        elif param.type == "mains":
            out[param.name] = list(main_options())
        elif param.type in behaviour.NAMES:
            out[param.name] = [(name, name) for name in behaviour.names(manifest, param.type)]
    return out


def palette(only: Collection[str] | None = None) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """The kinds a block can be, a group per role (only those in `only`, if given): (kind,
    title, tip). All from `KINDS`."""
    roles = [role for role in typing.get_args(behaviour.Role) if only is None or role in only]
    groups = [
        (
            ROLE_TITLES.get(role, role.capitalize() + "s"),
            [
                (block_kind.name, block_kind.title, block_kind.tip)
                for block_kind in KINDS.values()
                if block_kind.role == role
            ],
        )
        for role in roles
    ]
    return [group for group in groups if group[1]]


def insertable() -> list[tuple[str, list[tuple[str, str, str]]]]:
    """The palette of what goes inside a rule: not the event or state that starts it."""
    return palette(INSERTABLE)


def fresh(stem: str, taken: Collection[str]) -> str:
    """The first of `stem1`, `stem2`, ... not in `taken`."""
    return next(
        f"{stem}{number}" for number in itertools.count(1) if f"{stem}{number}" not in taken
    )


def start(param: Param, taken: Collection[str] = ()) -> object:
    """A new block's value for `param`: the default, else a name not in `taken`, the first main
    state or side, the least, or the first choice; none for an optional param."""
    if param.optional:
        return None
    if param.default is not None:
        return param.default
    kind: str = param.type
    if kind == "mains":
        return [0]
    if kind == "sides":
        return list(param.choices[:1])
    if kind == "var":
        return fresh(param.name, taken)
    if kind == "signal":
        return fresh(kind, taken)
    if param.choices:
        return param.choices[0]
    low = 0 if param.low is None else param.low
    return float(low) if kind == "float" else int(low)


# edits


def natural_rage(manifest: Manifest) -> bool:
    """Whether the monster rages by its own anger (`[behaviour] natural_rage`)."""
    return manifest.behaviour.natural_rage


def set_natural_rage(doc: Edits, enabled: bool) -> str:
    """The monster's own rage on or off; off, only an Enrage block (or Lua) rages it."""
    if natural_rage(doc.manifest) == enabled:
        return f"natural rage already {'on' if enabled else 'off'}"

    def change(manifest: Manifest) -> None:
        manifest.behaviour.natural_rage = enabled

    doc.edit(change)
    return f"natural rage {'on' if enabled else 'off'}"


def add_block(doc: Edits, kind: str, point: Point) -> str:
    """A block of `kind` at `point`, with valid values."""
    if kind not in KINDS:
        raise ManifestError(f"{kind!r} is not a kind of block")
    manifest = doc.manifest
    taken = {name for param in KINDS[kind].params for name in behaviour.names(manifest, param.type)}
    params: dict[str, object] = {}
    for param in KINDS[kind].params:
        if (default_value := start(param, taken)) is not None:
            params[param.name] = default_value
            if isinstance(default_value, str):
                taken.add(default_value)
    block_id = behaviour.new_id(manifest.behaviour)

    def add(manifest: Manifest) -> None:
        manifest.behaviour.blocks[block_id] = Block(kind, rounded_point(point), params)

    doc.edit(add)
    return f"{KINDS[kind].title} added"


def delete(doc: Edits, ids: Sequence[str]) -> str:
    """Blocks go with every `next` and `during` that names them. A move node stays: a move is
    deleted in the Moves dock."""
    manifest = doc.manifest
    gone = list(dict.fromkeys(node_id for node_id in ids if move_name(node_id) is None))
    for node_id in gone:
        _block(manifest, node_id)
    if not gone:
        raise ManifestError("moves are deleted in the Moves dock")

    def drop(manifest: Manifest) -> None:
        for node_id in gone:
            del manifest.behaviour.blocks[node_id]
        for blk in manifest.behaviour.blocks.values():
            blk.next = [node_id for node_id in blk.next if node_id not in gone]
        for node in manifest.behaviour.moves.values():
            node.during = [node_id for node_id in node.during if node_id not in gone]

    doc.edit(drop)
    kept = "; moves stay: delete them in the Moves dock" if len(gone) < len(ids) else ""
    return f"{len(gone)} block{'s' * (len(gone) > 1)} deleted{kept}"


def _ends(manifest: Manifest, wire: Wire) -> tuple[str, str, str]:
    """(kind, from, to) of a wire the graph stores: `next`, `play`, `during` or `then`."""
    source_move, target_move = move_name(wire.src), move_name(wire.dst)
    for name in (source_move, target_move):
        if name is not None:
            _move(manifest, name)
    for endpoint_id, name in ((wire.src, source_move), (wire.dst, target_move)):
        if name is None:
            _block(manifest, endpoint_id)
    ends = {
        (False, OUT, False, IN): "next",
        (False, OUT, True, PLAY): "play",
        (True, WHILE, False, IN): "during",
        (True, THEN, True, PLAY): "then",
    }
    kind = ends.get(
        (source_move is not None, wire.src_port, target_move is not None, wire.dst_port)
    )
    if kind is None:
        source_kind, target_kind = (
            ("move" if source_move else "block"),
            ("move" if target_move else "block"),
        )
        raise ManifestError(
            f"a {source_kind}'s {wire.src_port!r} cannot feed a {target_kind}'s {wire.dst_port!r}"
        )
    return kind, source_move or wire.src, target_move or wire.dst


def _held(manifest: Manifest, kind: str, src: str) -> list[str]:
    """The stored list a link of `kind` from `src` lives in (empty for a move with no node)."""
    graph = manifest.behaviour
    if kind == "during":
        node = graph.moves.get(src)
        return [] if node is None else node.during
    blk = graph.blocks[src]
    return blk.next if kind == "next" else blk.play


def link(doc: Edits, src: str, src_port: str, dst: str, dst_port: str) -> str:
    """Stores the wire: `next`, a block's `play`, a move's `during`, or a move's `after`."""
    wire = Wire(src, src_port, dst, dst_port)
    manifest = doc.manifest
    kind, source_kind, target_kind = _ends(manifest, wire)
    if kind == "then":
        return set_then(doc, source_kind, target_kind)
    if target_kind in _held(manifest, kind, source_kind):
        raise ManifestError(f"{_say(manifest, src)} already feeds {_say(manifest, dst)}")

    def add(manifest: Manifest) -> None:
        held = (
            _node(manifest, source_kind).during
            if kind == "during"
            else _held(manifest, kind, source_kind)
        )
        held.append(target_kind)

    doc.edit(add)
    return f"{_say(manifest, src)} feeds {_say(manifest, dst)}"


def unlink(doc: Edits, src: str, src_port: str, dst: str, dst_port: str) -> str:
    """Clears the stored wire."""
    wire = Wire(src, src_port, dst, dst_port)
    manifest = doc.manifest
    kind, source_kind, target_kind = _ends(manifest, wire)
    if kind == "then":
        if manifest.moves[source_kind].after != target_kind:
            raise ManifestError(f"{source_kind} does not hand to {target_kind}")
        return set_then(doc, source_kind, None)
    if target_kind not in _held(manifest, kind, source_kind):
        raise ManifestError(f"{_say(manifest, src)} does not feed {_say(manifest, dst)}")

    def cut(manifest: Manifest) -> None:
        held = _held(manifest, kind, source_kind)
        held.remove(target_kind)

    doc.edit(cut)
    return f"{_say(manifest, src)} no longer feeds {_say(manifest, dst)}"


def set_then(doc: Edits, move: str, then: str | None) -> str:
    """The move `move` hands to when it ends (`Move.after`); none clears it."""
    manifest = doc.manifest
    _move(manifest, move)
    if then is not None:
        _move(manifest, then)
        if then == move:
            raise ManifestError(f"{move} cannot hand to itself")
    if manifest.moves[move].after == then:
        return f"{move}: unchanged"

    def change(manifest: Manifest) -> None:
        manifest.moves[move].after = then

    doc.edit(change)
    return f"{move} hands to {then}" if then else f"{move} hands to no move"


def _norm(param: Param, value: object) -> object:
    if value is None:
        return None
    kind: str = param.type
    if kind == "mains":
        return sorted({int(item) for item in typing.cast(Sequence[int], value)})
    if kind == "sides":
        picked = set(typing.cast(Sequence[str], value))
        return [choice for choice in param.choices if choice in picked]
    if kind in ("int", "part"):
        return int(typing.cast(int, value))
    if kind == "float":
        return float(typing.cast(float, value))
    return value


def set_param(doc: Edits, block_id: str, name: str, value: object) -> str:
    """Block `block_id`'s param `name`; none drops an optional one."""
    blk = _block(doc.manifest, block_id)
    kind = KINDS[blk.kind]
    param = next((param for param in kind.params if param.name == name), None)
    if param is None:
        raise ManifestError(f"{kind.title} has no {name!r}")
    normalised = _norm(param, value)
    if normalised is None and not param.optional:
        raise ManifestError(f"{param.title} cannot be none")
    if blk.params.get(name) == normalised:
        return f"{kind.title}: unchanged"

    def change(manifest: Manifest) -> None:
        params: dict[str, Any] = manifest.behaviour.blocks[block_id].params
        if normalised is None:
            params.pop(name, None)
        else:
            params[name] = normalised

    doc.edit(change)
    return f"{kind.title}: {param.title.lower()} {'none' if normalised is None else normalised}"


def _checked(manifest: Manifest, node: str) -> str | None:
    """The move a node stands for, or None for a block; either must exist."""
    name = move_name(node)
    if name is None:
        _block(manifest, node)
    else:
        _move(manifest, name)
    return name


def set_label(doc: Edits, node: str, text: str) -> str:
    """The note on a block, or a move's own label."""
    manifest = doc.manifest
    text = text.strip()
    name = _checked(manifest, node)
    held = _block(manifest, node).label if name is None else manifest.moves[name].label
    if held == text:
        return f"{_say(manifest, node)}: unchanged"

    def change(manifest: Manifest) -> None:
        if name is None:
            manifest.behaviour.blocks[node].label = text
        else:
            manifest.moves[name].label = text

    doc.edit(change)
    return f"{_say(manifest, node)}: note set"


def move_nodes(doc: Edits, points: Mapping[str, Point]) -> str:
    """Nodes to new places; a move gets its node on its first move."""
    manifest = doc.manifest
    here = spots(manifest)
    went: dict[str, Point] = {}
    for node, point in points.items():
        name = _checked(manifest, node)
        now = _block(manifest, node).position if name is None else here[name]
        if rounded_point(point) != now:
            went[node] = rounded_point(point)
    if not went:
        return "unchanged"

    def place(manifest: Manifest) -> None:
        for node, point in went.items():
            name = move_name(node)
            if name is None:
                manifest.behaviour.blocks[node].position = point
            elif name in manifest.behaviour.moves:
                manifest.behaviour.moves[name].position = point
            else:
                manifest.behaviour.moves[name] = MoveNode(point)

    doc.edit(place)
    return f"moved {len(went)} node{'s' * (len(went) > 1)}"


def spread(doc: Edits, x_factor: float = 1.5, y_factor: float = 1.7) -> str:
    """Every placed node's place scaled out from the origin, so crowded nodes stop overlapping.
    A scale keeps the order of the canvas rows and columns, so every path's priority holds."""
    graph = doc.manifest.behaviour

    def scale(manifest: Manifest) -> None:
        for blk in manifest.behaviour.blocks.values():
            blk.position = rounded_point((blk.position[0] * x_factor, blk.position[1] * y_factor))
        for node in manifest.behaviour.moves.values():
            node.position = rounded_point(
                (node.position[0] * x_factor, node.position[1] * y_factor)
            )

    doc.edit(scale)
    return f"{len(graph.blocks) + len(graph.moves)} nodes spread out"


# rules: what a trigger's rows edit

#: the gap that puts a new rule's first block below every other block
FRESH = float(behaviour.ROW)


def open_rules(manifest: Manifest) -> list[Path]:
    """The chains from a source that stop at a block that plays nothing and feeds nothing: rules
    that have no move yet, which the brain does not check. First block's place first."""
    graph = manifest.behaviour
    done = {rule_path.blocks for rule_path in behaviour.paths(manifest)}
    out: list[Path] = []

    def walk(trail: tuple[str, ...], during: str | None) -> None:
        blk = graph.blocks[trail[-1]]
        if not blk.play and not blk.next and trail not in done:
            out.append(Path(trail, "", during))
        for node_id in blk.next:
            if node_id not in trail:
                walk((*trail, node_id), during)

    for block_id, during in behaviour.sources(manifest):
        walk((block_id,), during)
    return sorted(
        out,
        key=lambda path: (
            graph.blocks[path.blocks[0]].position[1],
            graph.blocks[path.blocks[0]].position[0],
        ),
    )


def _values(kind: str, by_value: str = "") -> dict[str, object]:
    """A new block's params: valid ones, the trigger's `by_value` value among them."""
    params = {
        param.name: default_value
        for param in KINDS[kind].params
        if (default_value := start(param)) is not None
    }
    if by_value and KINDS[kind].trigger_param:
        params[KINDS[kind].trigger_param] = by_value
    return params


def add_rule(doc: Edits, trigger: Trigger) -> str:
    """A rule for trigger `trigger`: its first block (the event or state kind with the trigger's
    value; for a move's while-playing port a Played for block fed by it), below every other
    block, so it is checked last. It plays no move yet."""
    manifest = doc.manifest
    graph = manifest.behaviour
    if trigger.section == "move":
        if trigger.name not in graph.moves:
            raise ManifestError(f"no move {trigger.name!r}")
        kind = "played_for"
    else:
        kind = trigger.kind
    if kind not in KINDS:
        raise ManifestError(f"{kind!r} is not a kind of block")
    params = _values(kind, trigger.name if trigger.section == "event" else "")
    block_id = behaviour.new_id(graph)
    y = max((blk.position[1] for blk in graph.blocks.values()), default=-FRESH) + FRESH
    point = rounded_point((float(behaviour.LEFT), y))

    def add(manifest: Manifest) -> None:
        manifest.behaviour.blocks[block_id] = Block(kind, point, params)
        if trigger.section == "move":
            manifest.behaviour.moves[trigger.name].during.append(block_id)

    doc.edit(add)
    return f"{KINDS[kind].title}: a rule added, checked last"


def insert_block(doc: Edits, after: str, kind: str, target_id: str | None, play: str | None) -> str:
    """A block of `kind` in a rule after block `after`. `target_id` is the block the rule goes on to
    from `after`, and `play` the move it ends in when it ends there: the new block takes that
    place, so `after` feeds it and it feeds `target_id` or plays `play`."""
    manifest = doc.manifest
    here = _block(manifest, after)
    if kind not in KINDS or KINDS[kind].role not in INSERTABLE:
        raise ManifestError(f"{kind!r} is not a block a rule holds")
    if target_id is not None and target_id not in here.next:
        raise ManifestError(f"{_say(manifest, after)} does not feed {_say(manifest, target_id)}")
    if play is not None and play not in here.play:
        raise ManifestError(f"{_say(manifest, after)} does not play {play}")
    block_id = behaviour.new_id(manifest.behaviour)
    x = (
        (here.position[0] + _block(manifest, target_id).position[0]) / 2
        if target_id is not None
        else here.position[0] + behaviour.COLUMN
    )
    point, params = rounded_point((x, here.position[1])), _values(kind)

    def add(manifest: Manifest) -> None:
        blocks = manifest.behaviour.blocks
        after_block, new = blocks[after], Block(kind, point, params)
        if target_id is not None:
            new.next = [target_id]
            after_block.next = [
                block_id if node_id == target_id else node_id for node_id in after_block.next
            ]
        else:
            if play is not None:
                new.play = [play]
                after_block.play = [
                    move_name for move_name in after_block.play if move_name != play
                ]
            after_block.next = [*after_block.next, block_id]
        blocks[block_id] = new

    doc.edit(add)
    return f"{KINDS[kind].title} inserted after {_say(manifest, after)}"


def drop_block(doc: Edits, block: str) -> str:
    """A block out of every rule that holds it, the chain closing up: what fed it feeds what it
    fed, and moves it played are played by what fed it. Not the first block of a rule."""
    manifest = doc.manifest
    _block(manifest, block)
    if not any(block in blk.next for blk in manifest.behaviour.blocks.values()):
        raise ManifestError("the first block of a rule goes with the rule")

    def close(manifest: Manifest) -> None:
        blocks = manifest.behaviour.blocks
        gone = blocks.pop(block)
        for blk in blocks.values():
            if block in blk.next:
                blk.next = list(
                    dict.fromkeys(
                        node_id for x in blk.next for node_id in (gone.next if x == block else [x])
                    )
                )
                blk.play = list(dict.fromkeys([*blk.play, *gone.play]))

    doc.edit(close)
    return f"{_say(manifest, block)} deleted"


def drop_rule(doc: Edits, blocks: Sequence[str], play: str | None) -> str:
    """A rule out: its move, then each block from its end back that has nothing left to feed or
    play. Blocks other rules still run through stay."""
    manifest = doc.manifest
    for block_id in blocks:
        _block(manifest, block_id)

    def drop(manifest: Manifest) -> None:
        graph = manifest.behaviour
        if play is not None:
            graph.blocks[blocks[-1]].play = [
                move_name for move_name in graph.blocks[blocks[-1]].play if move_name != play
            ]
        for block_id in reversed(blocks):
            if (
                block_id not in graph.blocks
                or graph.blocks[block_id].next
                or graph.blocks[block_id].play
            ):
                break
            del graph.blocks[block_id]
            for other in graph.blocks.values():
                other.next = [node_id for node_id in other.next if node_id != block_id]
            for node in graph.moves.values():
                node.during = [node_id for node_id in node.during if node_id != block_id]

    doc.edit(drop)
    return "rule deleted"


def set_play(doc: Edits, block: str, old: str | None, new: str | None) -> str:
    """The move `block` plays: `old` becomes `new`; no `old` adds one, no `new` takes it away."""
    manifest = doc.manifest
    here = _block(manifest, block)
    if new is not None:
        _move(manifest, new)
    if old is not None and old not in here.play:
        raise ManifestError(f"{_say(manifest, block)} no longer plays {old}")
    if old == new:
        return f"{_say(manifest, block)}: unchanged"

    def change(manifest: Manifest) -> None:
        plays = manifest.behaviour.blocks[block].play
        if old is None and new is not None:
            plays.append(new)
        elif old is not None and new is None:
            plays.remove(old)
        elif old is not None and new is not None:
            plays[plays.index(old)] = new

    doc.edit(change)
    return (
        f"{_say(manifest, block)}: plays {new}"
        if new is not None
        else f"{_say(manifest, block)}: plays nothing"
    )


def move_rule(doc: Edits, rules: Sequence[Path], moved: int, new_position: int) -> str:
    """Of one trigger's `rules`, in the order they are checked, the one at `moved` takes place
    `new_position`. The places of the rules' first blocks are handed round among them, so every
    other rule keeps its place in the whole order; a rule's own blocks move with its first block, a
    move node never. Refused if the rule would keep its place."""
    manifest = doc.manifest
    roots = [rule_path.blocks[0] for rule_path in rules]
    if len(set(roots)) != len(roots):
        raise ManifestError("rules that start from the same block cannot be put in another order")
    if moved == new_position:
        return "unchanged"
    order = list(range(len(rules)))
    order.insert(new_position, order.pop(moved))
    heights = sorted(manifest.behaviour.blocks[block_id].position[1] for block_id in roots)
    new_y = {roots[old]: heights[rank] for rank, old in enumerate(order)}
    held = Counter(
        block_id
        for rule_path in [*behaviour.paths(manifest), *open_rules(manifest)]
        for block_id in set(rule_path.blocks)
    )
    key = behaviour.trigger_key(manifest, rules[0])
    want = [roots[old] for old in order]

    def shift(manifest: Manifest) -> None:
        blocks = manifest.behaviour.blocks
        for old, root in enumerate(roots):
            delta_y = new_y[root] - blocks[root].position[1]
            for block_id in rules[old].blocks:
                if delta_y and (block_id == root or held[block_id] == 1):
                    x, y = blocks[block_id].position
                    blocks[block_id].position = rounded_point((x, y + delta_y))
        got = next(trigger for trigger in behaviour.triggers(manifest) if trigger.key == key)
        if [rule_path.blocks[0] for _, rule_path in got.rules] != want:
            raise ManifestError(
                "that would not change the rule's rank: rules at the same height are checked"
                " left to right, and rules that play nothing go first"
            )

    doc.edit(shift)
    return f"rule moved to place {new_position + 1} of its trigger"
