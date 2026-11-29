# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The behaviour pairs as a layered graph: nodes are `(main, sub)`, arrows the hand-offs a handler
makes when its action ends (`PairIntel.next`). No toolkit: the Actions panel's graph draws it.

The engine walks a sequence (the Tigrex charge `(1,4)` hands to the skid `(0,3)`, which hands to
`(0,1)`/`(0,2)` where the brain picks again), so the layout is a DAG from roots (the manifest's
moves, or the selected pair), with the hubs where most hand-offs land drawn once as terminals.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from mhfu.em.intel import PairIntel, SpeciesIntel
from mhfu_port.manifest import Move

Pair = tuple[int, int]
RGBA = tuple[float, float, float, float]

NODE_W, NODE_H = 148.0, 58.0
GAP_X, GAP_Y = 96.0, 22.0
PAD = 18.0
SCOPES = ("moves", "selected", "attacks")
#: a node's colour by `Node.kind`
KINDS: dict[str, RGBA] = {
    "move": (0.35, 0.70, 0.95, 1.0),
    "attacks": (0.95, 0.60, 0.30, 1.0),
    "hub": (0.45, 0.47, 0.50, 1.0),
    "plain": (0.40, 0.42, 0.46, 1.0),
}
NOTES = {
    "moves": "you have no moves and no action is picked: pick one in the table, or give one a "
    "clip, to see where it leads",
    "selected": "pick an action in the table",
    "attacks": "no action of this monster spawns an attack the code shows",
}
#: what ends an action (`PairIntel.ends_on`), in words: in full, and on a graph node
ENDS = {
    "clip": ("with the clip", "clip"),
    "clip+cursor": ("with the clip", "clip"),
    "cursor": ("at a clip frame", "clip frame"),
    "budget": ("on a timer", "timer"),
}


def ends_text(pair_intel: PairIntel, short: bool = False) -> str:
    """`on a timer`; empty when unknown."""
    words = ENDS["budget"] if pair_intel.budget.gated else ENDS.get(pair_intel.ends_on, ("", ""))
    return words[short]


@dataclass
class Node:
    pair: Pair
    lines: list[str]
    layer: int = 0
    row: int = 0
    x: float = 0.0
    y: float = 0.0
    hub: bool = False
    move: str | None = None
    entry: bool = False
    attacks: bool = False
    #: pairs drawn as this one: same handler, hand-offs and attack ids
    siblings: tuple[Pair, ...] = ()

    @property
    def kind(self) -> str:
        return (
            "hub" if self.hub else "move" if self.move else "attacks" if self.attacks else "plain"
        )


@dataclass
class Arrow:
    src: Pair
    dst: Pair
    label: str
    guards: tuple[str, ...] = ()
    mode: int | None = None


@dataclass
class Layout:
    nodes: dict[Pair, Node] = field(default_factory=dict)
    arrows: list[Arrow] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    note: str = ""

    @property
    def empty(self) -> bool:
        return not self.nodes


def _label(pair_intel: PairIntel, move: str | None) -> list[str]:
    lines = [f"({pair_intel.main},{pair_intel.sub})" + (f"  {move}" if move else "")]
    if pair_intel.a1:
        lines.append(
            "anim "
            + ",".join(map(str, pair_intel.a1[:4]))
            + ("+" if pair_intel.a1_computed else "")
        )
    elif pair_intel.a1_computed:
        lines.append("anim worked out live")
    bits = []
    if pair_intel.attack_ids:
        bits.append("attack " + ",".join(map(str, pair_intel.attack_ids[:3])))
    if ends_text(pair_intel):
        bits.append("ends: " + ends_text(pair_intel, short=True))
    if bits:
        lines.append("  ".join(bits))
    return lines


def build(
    intel: SpeciesIntel | None,
    moves: Mapping[str, Move],
    selected: Pair | None,
    scope: str = "moves",
    depth: int = 6,
) -> Layout:
    """`scope` picks the roots; hubs are never expanded. In the moves scope the selected pair
    joins the roots only when it is not in the picture already: a hub on screen as a terminal
    must not unfold its own hand-offs over the chain being read."""
    lay = _build(intel, moves, selected, scope, depth, extra_root=False)
    if (
        intel is not None
        and scope == "moves"
        and selected is not None
        and not lay.empty
        and selected not in lay.nodes
        and intel.pair(*selected) is not None
    ):
        lay = _build(intel, moves, selected, scope, depth, extra_root=True)
    return lay


def _roots(
    intel: SpeciesIntel,
    bound: Mapping[Pair, str],
    selected: Pair | None,
    scope: str,
    extra_root: bool,
) -> tuple[list[Pair], dict[Pair, tuple[Pair, ...]]]:
    siblings: dict[Pair, tuple[Pair, ...]] = {}
    if scope == "attacks":
        groups: dict[tuple[object, ...], list[Pair]] = {}
        for pair_intel in intel:
            if pair_intel.attack_ids and pair_intel.next is not None:
                signature = (
                    pair_intel.handler,
                    tuple(pair_intel.successors),
                    pair_intel.attack_ids,
                )
                groups.setdefault(signature, []).append((pair_intel.main, pair_intel.sub))
        roots = []
        for members in groups.values():
            members.sort()
            head = (
                selected
                if selected in members
                else next((member for member in members if member in bound), members[0])
            )
            roots.append(head)
            if len(members) > 1:
                siblings[head] = tuple(member for member in members if member != head)
    elif scope == "selected":
        roots = [selected] if selected else []
    else:
        roots = sorted(bound)
        if extra_root and selected and selected not in roots:
            roots.append(selected)
    return [root for root in roots if intel.pair(*root) is not None], siblings


def _build(
    intel: SpeciesIntel | None,
    moves: Mapping[str, Move],
    selected: Pair | None,
    scope: str,
    depth: int,
    extra_root: bool,
) -> Layout:
    lay = Layout()
    if intel is None or not intel.has_chain:
        lay.note = "where the actions lead is not known: this monster's data has no hand-offs"
        return lay
    bound: dict[Pair, str] = {}
    for name in sorted(moves):
        if (pair := moves[name].pair) is not None:
            bound.setdefault(pair, name)
    hubs = set(intel.hubs)
    roots, siblings = _roots(intel, bound, selected, scope, extra_root)
    if not roots:
        lay.note = NOTES[scope]
        return lay

    layer_of = dict.fromkeys(roots, 0)
    order = list(roots)
    frontier = list(roots)
    for level in range(1, depth + 1):
        nxt: list[Pair] = []
        for key in frontier:
            pair_intel = intel.pair(*key)
            if pair_intel is None or (key in hubs and key not in roots):
                continue
            for target in pair_intel.successors:
                if intel.pair(*target) is None:
                    continue
                if target not in layer_of:
                    layer_of[target] = level
                    order.append(target)
                    nxt.append(target)
                elif layer_of[target] < level and target not in hubs:
                    # longest path keeps arrows forward, for a root another root reaches too
                    layer_of[target] = level
                    if target not in nxt:
                        nxt.append(target)
        frontier = nxt
        if not frontier:
            break
    terminal = [key for key in order if key in hubs and key not in roots]
    inner = [layer_of[key] for key in order if key not in terminal]
    last = max(inner) + 1 if inner else 0
    for key in terminal:
        layer_of[key] = last

    if selected and scope == "selected":
        preds = [
            (predecessor.main, predecessor.sub)
            for predecessor in intel.predecessors(*selected)
            if (predecessor.main, predecessor.sub) not in layer_of
        ][:14]
        if preds:
            layer_of = {key: layer + 1 for key, layer in layer_of.items()} | dict.fromkeys(preds, 0)
            order = preds[::-1] + order

    for key in order:
        pair_intel = intel.pair(*key)
        if pair_intel is None:
            continue
        lines = _label(pair_intel, bound.get(key))
        if key in terminal:
            lines = lines[:2]
        sib = siblings.get(key, ())
        if sib:
            lines[0] += f"  +{len(sib)} alike"
        lay.nodes[key] = Node(
            key,
            lines,
            layer_of[key],
            hub=key in hubs,
            move=bound.get(key),
            entry=key in roots,
            attacks=bool(pair_intel.attack_ids),
            siblings=sib,
        )
    seen: dict[tuple[Pair, Pair], Arrow] = {}
    for key in order:
        pair_intel = intel.pair(*key)
        if pair_intel is None or key in terminal:
            continue
        for entry in pair_intel.next or ():
            for target in entry.targets:
                if target not in lay.nodes:
                    continue
                arrow = seen.get((key, target))
                if arrow is None:
                    seen[key, target] = arrow = Arrow(
                        key, target, entry.reason, entry.guards, entry.mode
                    )
                    lay.arrows.append(arrow)
                elif entry.reason and entry.reason not in arrow.label:
                    arrow.label = f"{arrow.label} / {entry.reason}" if arrow.label else entry.reason
    _place(lay)
    return lay


def _place(lay: Layout) -> None:
    """Rows by the barycentre of the predecessors, one pass; columns by layer."""
    cols: dict[int, list[Node]] = {}
    for node in lay.nodes.values():
        cols.setdefault(node.layer, []).append(node)
    pos_of: dict[Pair, float] = {}
    for layer in sorted(cols):
        col = cols[layer]

        def bary(node: Node) -> tuple[float, Pair]:
            source_positions = [
                pos_of[arrow.src]
                for arrow in lay.arrows
                if arrow.dst == node.pair and arrow.src in pos_of
            ]
            return (
                sum(source_positions) / len(source_positions) if source_positions else 1e9
            ), node.pair

        col.sort(key=(lambda node: (0.0, node.pair)) if layer == 0 else bary)
        for index, node in enumerate(col):
            node.row = index
            pos_of[node.pair] = float(index)
    tallest = max(len(column) for column in cols.values())
    for layer, col in cols.items():
        top = (tallest - len(col)) * (NODE_H + GAP_Y) / 2.0
        for node in col:
            node.x = PAD + layer * (NODE_W + GAP_X)
            node.y = PAD + top + node.row * (NODE_H + GAP_Y)
    lay.width = PAD * 2 + (max(cols) + 1) * (NODE_W + GAP_X) - GAP_X
    lay.height = PAD * 2 + tallest * (NODE_H + GAP_Y) - GAP_Y


def walk_line(intel: SpeciesIntel, pair: Pair) -> str:
    """Where a pair hands to, on one line."""
    pair_intel = intel.pair(*pair)
    if pair_intel is None or pair_intel.next is None:
        return f"({pair[0]},{pair[1]}): where it goes is not known"
    if not pair_intel.next:
        return (
            f"({pair_intel.main},{pair_intel.sub}) never ends by itself: it stays until the brain "
            "or a flinch"
            " moves it"
        )
    bits = [
        "/".join(f"({main},{sub})" for main, sub in entry.targets)
        + (f" when {entry.reason}" if entry.reason else "")
        for entry in pair_intel.next
    ]
    return f"({pair_intel.main},{pair_intel.sub}) goes to " + "  |  ".join(bits)


def info_lines(
    intel: SpeciesIntel, pair: Pair, lay: Layout, moves: Mapping[str, Move]
) -> list[str]:
    """A node's hand-offs as text: the readable form of its arrows."""
    pair_intel = intel.pair(*pair)
    if pair_intel is None:
        return [f"({pair[0]},{pair[1]})"]
    head = f"({pair_intel.main},{pair_intel.sub})"
    for name, move_def in sorted(moves.items()):
        if (move_def.main, move_def.sub) == pair:
            head += f"  {name} -> clip {move_def.clip or '?'}"
            if move_def.after:
                head += f"  (after = {move_def.after})"
    lines = [head]
    node = lay.nodes.get(pair)
    if node is not None and node.siblings:
        more = " ..." if len(node.siblings) > 8 else ""
        lines.append(
            f"  + {len(node.siblings)} alike: "
            + " ".join(f"({main},{sub})" for main, sub in node.siblings[:8])
            + more
        )
    bits = []
    if pair_intel.handler:
        bits.append(f"handler 0x{pair_intel.handler:08X}")
    if pair_intel.a1:
        bits.append(
            "anim "
            + ",".join(map(str, pair_intel.a1[:5]))
            + ("+" if pair_intel.a1_computed else "")
        )
    if pair_intel.attack_ids:
        bits.append("attack " + ",".join(map(str, pair_intel.attack_ids)))
    if ends_text(pair_intel):
        bits.append("ends " + ends_text(pair_intel))
    if bits:
        lines.append("  " + "   ".join(bits))
    if pair_intel.next:
        lines.append("goes to:")
        for entry in pair_intel.next[:10]:
            tgt = "/".join(f"({main},{sub})" for main, sub in entry.targets) or "(computed)"
            lines.append(f"  -> {tgt:<12} {entry.describe() or 'always'}")
        if len(pair_intel.next) > 10:
            lines.append(f"  ... {len(pair_intel.next) - 10} more")
    elif pair_intel.next is not None:
        lines.append("goes to: nothing, it never ends by itself")
    if pair_intel.prev:
        more = " ..." if len(pair_intel.prev) > 10 else ""
        lines.append(
            "comes from: "
            + " ".join(f"({main},{sub})" for main, sub in pair_intel.prev[:10])
            + more
        )
    else:
        lines.append("comes from: the brain (no action leads here)")
    if pair_intel.measured:
        lines.append(
            f"measured: entered {pair_intel.entered} times, lasts {pair_intel.dwell_ticks:.1f} "
            "ticks"
        )
    return lines


class MoveGraph:
    """The graph's per-document state: the scope, the picked node and the layout, whose node
    positions a drag moves (so they outlive the panel)."""

    def __init__(self) -> None:
        self.scope = "moves"
        self.picked: Pair | None = None
        #: the layout is new to the view, which frames it and clears this
        self.fresh = True
        self._layout: Layout | None = None
        self._key: tuple[object, ...] | None = None

    def layout(
        self, intel: SpeciesIntel | None, moves: Mapping[str, Move], selected: Pair | None
    ) -> Layout:
        """Rebuilt when its inputs change; the same nodes keep where they were dragged."""
        key = (
            id(intel),
            self.scope,
            selected,
            tuple(sorted((name, move_def.main, move_def.sub) for name, move_def in moves.items())),
        )
        if self._layout is None or key != self._key:
            old, self._layout, self._key = (
                self._layout,
                build(intel, moves, selected, self.scope),
                key,
            )
            if old is not None and old.nodes.keys() == self._layout.nodes.keys():
                for node_pair, name in self._layout.nodes.items():
                    name.x, name.y = old.nodes[node_pair].x, old.nodes[node_pair].y
            else:
                self.fresh = True
            if self.picked not in self._layout.nodes:
                self.picked = None
        return self._layout

    def set_scope(self, scope: str) -> None:
        if scope in SCOPES:
            self.scope = scope

    def relayout(self) -> None:
        """Forgets the dragged positions: the next layout is placed afresh."""
        self._layout, self._key = None, None
