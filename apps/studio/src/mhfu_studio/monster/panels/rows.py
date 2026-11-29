# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Rules as rows, for the Behaviour canvas: display only, nothing here is written to a block's
`position`.

A row is one rule in the order the brain checks them, in a frame titled `#n · note`: its blocks
left to right and the move it plays as a reference at its end. A rule with no move yet comes
after them, ending in a placeholder. `plan` draws one trigger's rules; a trigger that is a
playing move shows that move once, on the left, wired into every row. `plan_all` draws every
rule, each row starting with its trigger (a dashed reference to the move for a while-playing
rule) and its frame naming it. `place` puts the nodes where their drawn sizes say.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mhfu_port.behaviour import Path, Trigger

from mhfu_studio.monster import behaviour as graph
from mhfu_studio.monster.node_size import FRAME_BOTTOM, FRAME_PAD, FRAME_TOP
from mhfu_studio.monster.panels.node_graph import FrameSpec, LinkSpec, NodeSpec

#: a displayed node's id: the reference after block `b` to move `m` is `ref:b:m`, the placeholder
#: after it `open:b`, the reference a while-playing rule starts from `start:b:m`; a second drawing
#: of block `b` is `b~2`, and `b~2`'s reference `ref:b~2:m`
REF, OPEN, START, COPY = "ref:", "open:", "start:", "~"
FRAME, NEW = "frame:", "new"
ARROW = "▸"
TIMES = "×"
NO_NOTE = "(no note)"
UNFINISHED = "unfinished"
PLACEHOLDER = f"{ARROW} plays…"
#: the room between a row's nodes, between its frame and the next, and after a move trigger
GAP_X, GAP_Y, TRIGGER_GAP = 46.0, 14.0, 90.0
Size = tuple[float, float]


def node_of(shown: str) -> str:
    """The node of the document a displayed node stands for: a reference its move, a second
    drawing of a block the block; a placeholder or a frame stands for none (empty)."""
    ref = ref_of(shown)
    if ref is not None:
        return graph.move_id(ref[1]) if ref[1] else ""
    if shown.startswith(START):
        return graph.move_id(shown.split(":")[2])
    if shown.startswith(FRAME):
        return ""
    return shown.split(COPY)[0]


def ref_of(shown: str) -> tuple[str, str | None] | None:
    """For a reference or a placeholder, the block it follows and the move it stands for (None:
    the placeholder, no move yet); None for any other node."""
    if shown.startswith(REF):
        _, block, move = shown.split(":")
        return block.split(COPY)[0], move
    if shown.startswith(OPEN):
        return shown.removeprefix(OPEN).split(COPY)[0], None
    return None


def is_start(shown: str) -> bool:
    """Whether a displayed node is the reference a while-playing rule starts from."""
    return shown.startswith(START)


def players(rule_paths: Sequence[Path]) -> dict[str, tuple[int, ...]]:
    """For each move some rule plays, the places in `rule_paths` of the rules that play it."""
    out: dict[str, list[int]] = {}
    for rank, rule_path in enumerate(rule_paths, 1):
        if rule_path.play:
            out.setdefault(rule_path.play, []).append(rank)
    return {name: tuple(ranks) for name, ranks in out.items()}


@dataclass(frozen=True)
class Row:
    """One rule: its frame `id`, `rank` (None: no move yet), the `path` it is (its `play` empty
    if it has none), its nodes in order, the displayed ids of its `blocks` among them, the `key`
    of its trigger and the `role` that tints its frame."""

    id: str
    rank: int | None
    title: str
    nodes: tuple[NodeSpec, ...]
    role: str
    path: Path
    blocks: tuple[str, ...] = ()
    key: str = ""


@dataclass(frozen=True)
class Plan:
    """A trigger as rows of nodes not yet placed, the wires between them, and the move node a
    while-playing trigger starts from."""

    rows: tuple[Row, ...]
    links: tuple[LinkSpec, ...]
    start: NodeSpec | None = None

    @property
    def nodes(self) -> list[NodeSpec]:
        return [
            *([self.start] if self.start else []),
            *(node for row in self.rows for node in row.nodes),
        ]

    def row_of(self, shown: str) -> Row | None:
        """The row a displayed node or frame belongs to."""
        return next(
            (
                row
                for row in self.rows
                if row.id == shown or any(node.id == shown for node in row.nodes)
            ),
            None,
        )


def note_of(blocks: Mapping[str, str], rule_path: Path) -> str:
    """The notes of `rule_path`'s blocks, joined; `NO_NOTE` when they have none."""
    return (
        "; ".join(blocks[block_id] for block_id in rule_path.blocks if blocks[block_id]) or NO_NOTE
    )


Entry = tuple[int | None, Path, str]
"""A rule to draw: its rank (None: no move yet), its path, its trigger's key."""


def plan(
    trigger: Trigger,
    blocks: Mapping[str, NodeSpec],
    notes: Mapping[str, str],
    moves: Mapping[str, NodeSpec],
    played: Mapping[str, tuple[int, ...]],
    opens: Sequence[Path] = (),
    tips: Mapping[str, str] | None = None,
) -> Plan:
    """`trigger`'s rules as rows, a frame tinted as the trigger is, then the `opens`: rules of
    `trigger` with no move yet. `blocks` and `moves` are the specs of the document's nodes, `notes`
    each block's note, `played` the places of the rules that play each move (`players`), `tips` the
    tip of each move's reference."""
    start = moves.get(trigger.name) if trigger.section == "move" else None
    entries: list[Entry] = [
        *((rank, rule_path, trigger.key) for rank, rule_path in trigger.rules),
        *((None, open_path, trigger.key) for open_path in opens),
    ]
    return _plan(
        entries, blocks, notes, played, start, None, {trigger.key: trigger.section}, tips or {}
    )


def plan_all(
    triggers: Sequence[Trigger],
    opens: Sequence[tuple[str, Path]],
    blocks: Mapping[str, NodeSpec],
    notes: Mapping[str, str],
    played: Mapping[str, tuple[int, ...]],
    labels: Mapping[str, str],
    tips: Mapping[str, str] | None = None,
) -> Plan:
    """Every rule of `triggers` in the order the brain checks them, then the `opens` (trigger key,
    rule) with no move yet. `labels` words each trigger by its key, for the frames."""
    ranked = sorted(
        (rank, rule_path, trigger.key) for trigger in triggers for rank, rule_path in trigger.rules
    )
    entries: list[Entry] = [*ranked, *((None, open_path, key) for key, open_path in opens)]
    sections = {trigger.key: trigger.section for trigger in triggers}
    return _plan(entries, blocks, notes, played, None, labels, sections, tips or {})


def _plan(
    entries: Sequence[Entry],
    blocks: Mapping[str, NodeSpec],
    notes: Mapping[str, str],
    played: Mapping[str, tuple[int, ...]],
    start: NodeSpec | None,
    labels: Mapping[str, str] | None,
    sections: Mapping[str, str],
    tips: Mapping[str, str],
) -> Plan:
    seen: Counter[str] = Counter()
    news: Counter[str] = Counter()
    starts = Counter(rule_path.during for _, rule_path, _ in entries if rule_path.during)
    rows: list[Row] = []
    links: list[LinkSpec] = []
    for rank, rule_path, key in entries:
        ids: list[str] = []
        nodes: list[NodeSpec] = []
        if labels is not None and rule_path.during:  # every row names where it starts from
            nodes.append(
                NodeSpec(
                    f"{START}{rule_path.blocks[0]}:{rule_path.during}",
                    f"while {rule_path.during} plays",
                    "move",
                    (0.0, 0.0),
                    (),
                    (graph.WHILE,),
                    badge=f"{TIMES}{starts[rule_path.during]}"
                    if starts[rule_path.during] > 1
                    else "",
                    tip="\n".join(
                        [
                            f"This rule starts from {rule_path.during}'s while-playing port",
                            tips.get(rule_path.during, ""),
                        ]
                    ).strip(),
                    ref=True,
                )
            )
        for block_id in rule_path.blocks:  # a block on two rules is drawn twice, the copy faded
            seen[block_id] += 1
            shown = block_id if seen[block_id] == 1 else f"{block_id}{COPY}{seen[block_id]}"
            marks = [mark for mark in blocks[block_id].badge.split() if not mark.startswith("#")]
            nodes.append(
                dataclasses.replace(
                    blocks[block_id], id=shown, dim=seen[block_id] > 1, badge=" ".join(marks)
                )
            )
            ids.append(shown)
        links += [
            LinkSpec(source, graph.OUT, target, graph.IN)
            for source, target in zip(ids, ids[1:], strict=False)
        ]
        if start is not None:
            links.append(LinkSpec(start.id, graph.WHILE, ids[0], graph.IN))
        elif nodes[0].id.startswith(START):
            links.append(LinkSpec(nodes[0].id, graph.WHILE, ids[0], graph.IN))
        end: NodeSpec | None = None
        if rule_path.play:
            played_by = played.get(rule_path.play, ())
            end = NodeSpec(
                f"{REF}{ids[-1]}:{rule_path.play}",
                f"{ARROW} {rule_path.play}",
                "move",
                (0.0, 0.0),
                (graph.PLAY,),
                badge=f"{TIMES}{len(played_by)}" if len(played_by) > 1 else "",
                tip=tips.get(rule_path.play, rule_path.play),
                ref=True,
            )
        elif rank is None:  # a rule that plays nothing by design ends at its last block
            end = NodeSpec(
                f"{OPEN}{ids[-1]}",
                PLACEHOLDER,
                "move",
                (0.0, 0.0),
                (graph.PLAY,),
                tip="This rule plays no move yet, so it does not run: select this and pick one"
                " in the bar",
                ref=True,
            )
        if end is not None:
            nodes.append(end)
            links.append(LinkSpec(ids[-1], graph.OUT, end.id, graph.PLAY))
        if rank is None:
            news[rule_path.blocks[0]] += 1
            frame, head = (
                f"{FRAME}{NEW}:{rule_path.blocks[0]}:{news[rule_path.blocks[0]]}",
                UNFINISHED,
            )
        else:
            frame, head = f"{FRAME}{rank}", f"#{rank}"
        named = f"{head} · {labels[key]} · " if labels is not None else f"{head} · "
        rows.append(
            Row(
                frame,
                rank,
                named + note_of(notes, rule_path),
                tuple(nodes),
                sections.get(key, "move"),
                rule_path,
                tuple(ids),
                key,
            )
        )
    return Plan(tuple(rows), tuple(links), start)


def place(plan_: Plan, sizes: Mapping[str, Size]) -> tuple[list[NodeSpec], list[FrameSpec]]:
    """Positions from the drawn `sizes`: a row per rule from the top, its nodes left to right, a
    frame round each; a move trigger on the left, level with the middle of the rows."""
    x_start = 0.0 if plan_.start is None else sizes[plan_.start.id][0] + TRIGGER_GAP + FRAME_PAD
    out: list[NodeSpec] = []
    frames: list[FrameSpec] = []
    y = 0.0
    for row in plan_.rows:
        x, tall = x_start, 0.0
        for spec in row.nodes:
            width, height = sizes[spec.id]
            out.append(dataclasses.replace(spec, position=(x, y)))
            x += width + GAP_X
            tall = max(tall, height)
        ids = tuple(node.id for node in row.nodes)
        frames.append(FrameSpec(row.id, row.title, ids, row.role))
        y += tall + FRAME_TOP + FRAME_BOTTOM + GAP_Y
    if plan_.start is not None:
        used = y - FRAME_TOP - FRAME_BOTTOM - GAP_Y if plan_.rows else 0.0
        mid = (used - sizes[plan_.start.id][1]) / 2
        out.insert(0, dataclasses.replace(plan_.start, position=(0.0, max(0.0, mid))))
    return out, frames
