# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A big monster's native AI script as the Brain tab reads it: the source one header runs, as
rows in a tree, with an outline of the header's lists, a search and a history. No toolkit here.

    p = decode(game, 75)                 # one species row as a Program (a second or more)
    v = view(p, default_header(p))       # what that header runs, as lines
    v.find("enter 3 0")                  # rows

A program an edit made (a `Built`'s) views the same: `edited` marks its rows, and a `Renderer`
kept across the views of a header draws only the routines the edit replaced again.

    cache = Renderer()
    v = view(built.program, header, graph.edited_ids(built.applied), cache)
    v.node_at(row), v.row_for(node)      # the Graph and the Code pane select each other by node

    w = words(game, 75, pairs, names, bf)   # what the numbers are called, for every view of it
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache, cached_property, lru_cache

import mhfu_ai_script as script
from mhfu import files, stage
from mhfu.files import Extracted
from mhfu.memory import Space
from mhfu.overlay import Overlay
from mhfu.structs import Species
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import ir, source
from mhfu_ai_script import vars as script_vars
from mhfu_ai_script.brainfile import BrainFile
from mhfu_ai_script.budget import LIMIT as RUN_LIMIT
from mhfu_ai_script.budget import Budget
from mhfu_ai_script.graph import ENTRY, join_id
from mhfu_ai_script.opcodes import BY_NAME
from mhfu_ai_script.source import Line
from mhfu_ai_script.vars import var_of as var_of  # the panels import it from here


def budget_text(budget: Budget) -> str:
    """The longest run between two yields as the Brain tab says it: `44 of 999`."""
    return f"{0 if budget.worst is None else budget.worst.count} of {RUN_LIMIT}"


class NoScript(LookupError):
    """A species row no em overlay serves."""


LIMIT = 100
"""Rows the history keeps."""
_PC = re.compile(r"0x[0-9a-f]+", re.IGNORECASE)


@cache
def rows(game: Extracted) -> dict[int, int]:
    """Every script row an em overlay serves, with the species of the overlay that serves it.
    Seconds to scan, so once per game."""
    return {
        row: species_id
        for species_id in files.EM_SPECIES
        for row in script.Scripts(game, species_id).rows
    }


def decode(game: Extracted, row: int) -> ir.Program:
    """The program of species row `row`, from the overlay that serves it: its own species' when
    it has one (a second or less), else the one `rows` finds. `NoScript` for a row none serves."""
    scripts = script.Scripts(game, row) if row in files.EM_SPECIES else None
    if scripts is None or row not in scripts.rows:
        species_id = rows(game).get(row)
        if species_id is None:
            raise NoScript(f"no overlay serves script row {row}")
        scripts = script.Scripts(game, species_id)
    return script.lift.lift(scripts, row)


@cache
def maps(game: Extracted) -> dict[int, tuple[int, ...]]:
    """The maps each area is in, from the game's map table."""
    return stage.maps_of(stage.read_map_table(game))


@cache
def _task(game: Extracted) -> Space:
    return Space([game.overlay(files.GAME_TASK)])


def limits(game: Extracted, row: int) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """The distance limits of the row's two range sets (`SPECIES.RANGE_SETS`)."""
    return Species.for_species(_task(game), row).limits


def words(
    game: Extracted | None,
    row: int,
    pairs: cat.Pairs | None = None,
    names: Mapping[str, str] | None = None,
    brain_file: BrainFile | None = None,
) -> cat.Words:
    """What the numbers of `row`'s script are called: the file's names of moves, routines,
    variables and ranges, the game's areas and maps and the row's distance limits (none from a
    game that lacks them)."""
    near: tuple[tuple[float, ...], ...] = ()
    where: dict[int, tuple[int, ...]] = {}
    if game is not None:
        try:
            near, where = limits(game, row), maps(game)
        except (OSError, LookupError, ValueError):
            pass
    return cat.Words(
        dict(pairs or {}),
        dict(names or {}),
        {} if brain_file is None else dict(brain_file.vars),
        {} if brain_file is None else dict(brain_file.ranges),
        near,
        where,
    )


def pair_of(node: object) -> tuple[int, int] | None:
    """The move pair a Move node plays; None for any other node, or one whose pair is not two
    numbers."""
    if not isinstance(node, ir.Insn) or node.opcode.name != "enter":
        return None
    main, sub = node.args.get("main"), node.args.get("sub")
    return (main, sub) if isinstance(main, int) and isinstance(sub, int) else None


@dataclass(frozen=True)
class Uses:
    """What the Names list shows: the variables as `vars.survey` finds them, and how many
    distance ranges the script branches on."""

    vars: Mapping[int, script_vars.Var]
    ranges: int


@lru_cache(maxsize=4)
def _overlay_of(game: Extracted, species: int) -> Overlay:
    return game.species_overlay(species)


def em_overlay(game: Callable[[], Extracted], species: int) -> Overlay | None:
    """The em overlay of `species` that the survey scans for its stores; None without the game or
    its file. Kept per game, so a rebuild reads nothing again."""
    try:
        return _overlay_of(game(), species)
    except (OSError, ValueError, LookupError):
        return None


def uses(program: ir.Program, overlay: Overlay | None = None) -> Uses:
    """`program`'s variables (`vars.survey`, which scans `overlay` for the species' own stores) and
    distance-range switches."""
    ranges = sum(
        isinstance(node, ir.Insn | ir.Block) and node.opcode.name == "switch_range"
        for node in program.nodes()
    )
    return Uses(script_vars.survey(program, overlay), ranges)


@dataclass(frozen=True)
class Variant:
    """A header and the map types that run it."""

    header: str
    address: int | None
    variants: tuple[int, ...]
    words: str


def map_words(types: tuple[int, ...]) -> str:
    """`Every map type`, `Map types 0-4, 6`."""
    if len(set(types)) == script.VARIANTS:
        return "Every map type"
    if not types:
        return "No map type"
    return f"Map type{'s' if len(types) > 1 else ''} {source.ranges(types).replace(',', ', ')}"


def variants(program: ir.Program) -> list[Variant]:
    """One per header, in the program's order."""
    return [
        Variant(header.name, header.address, header.variants, map_words(header.variants))
        for header in program.headers()
    ]


def default_header(program: ir.Program) -> str:
    """The header most map types use, the first of equals."""
    return max(program.headers(), key=lambda header: len(header.variants)).name


def pick_header(program: ir.Program, name: str | None) -> str:
    """`name` when the program has that header, else the default."""
    if name is not None and any(header.name == name for header in program.headers()):
        return name
    return default_header(program)


@dataclass(frozen=True)
class Item:
    """A slot of a header list."""

    index: int
    name: str | None
    """The routine or data it names; None for an empty slot or a word outside the program."""
    row: int | None
    """The row of its `routine NAME` line; None when it names no routine of the view."""


@dataclass(frozen=True)
class Outline:
    """A header field's list."""

    index: int
    """The header field's."""
    name: str
    items: tuple[Item, ...]


@dataclass(frozen=True)
class BrainView:
    """The lines one header runs, as a tree: a row's parent is the nearest row above it with a
    smaller depth, so walking `top` and `children` depth first gives `lines` back."""

    row: int
    """The species row of the program."""
    header: str
    lines: tuple[Line, ...]
    parent: tuple[int, ...]
    """By row; -1 at the top."""
    children: tuple[tuple[int, ...], ...]
    top: tuple[int, ...]
    row_of: dict[str, int]
    """A node's row, by its id."""
    outline: tuple[Outline, ...]
    enters: dict[int, tuple[int, int]]
    """The `(main, sub)` of each `enter` line, by row."""
    labels: dict[int, str] = field(default_factory=dict)
    """What an `enter` line plays, by row; empty until the workspace labels the view."""
    rows_by_address: dict[int, int] = field(default_factory=dict)
    """The row of the line at each native address: an instruction, an opener or a marker."""
    closes: dict[int, int] = field(default_factory=dict)
    """The opener's row of the block whose closing marker lies at each native address."""
    ends: dict[int, int] = field(default_factory=dict)
    """The row of the `enter` that ends at each native address, where its run resumes."""
    edited: frozenset[int] = frozenset()
    """The rows of edited code: a node with no native address or among the edited ids, and the
    routine line over one."""
    routine_row: dict[str, int] = field(default_factory=dict)
    """The row of each routine's line, by name."""
    nodes: dict[str, ir.Located] = field(default_factory=dict)
    """The node or arm each line is, by id."""
    blocks: dict[str, ir.Block] = field(default_factory=dict)
    """The block of each arm, by the arm's id."""

    def find(self, text: str) -> list[int]:
        """The rows whose text holds `text`, any case; a `0x...` query also gives the rows whose
        address it is."""
        query = text.strip()
        if not query:
            return []
        pc = int(query, 16) if _PC.fullmatch(query) else None
        low = query.lower()
        return [
            row
            for row, line in enumerate(self.lines)
            if low in line.text.lower() or (pc and line.pc == pc)
        ]

    def ancestors(self, row: int) -> list[int]:
        """The rows above `row`, outermost first."""
        out = []
        ancestor_row = self.parent[row]
        while ancestor_row >= 0:
            out.append(ancestor_row)
            ancestor_row = self.parent[ancestor_row]
        return out[::-1]

    def top_of(self, row: int) -> int:
        """The depth 0 row `row` is under: a routine's, a list's, a header's; `row` itself there."""
        ancestors = self.ancestors(row)
        return ancestors[0] if ancestors else row

    def span(self, row: int) -> range:
        """`row` and every row under it."""
        end = row + 1
        while end < len(self.lines) and self.lines[end].depth > self.lines[row].depth:
            end += 1
        return range(row, end)

    def target_row(self, row: int) -> int | None:
        """The row of the routine a call, goto or walk line leads to."""
        node = self.lines[row].target
        return None if node is None else self.row_of.get(node)

    @cached_property
    def _routine_at(self) -> dict[int, str]:
        return {row: name for name, row in self.routine_row.items()}

    def node_at(self, row: int) -> str | None:
        """The id of the node a line is; None for a routine, a list or a header line."""
        return self.lines[row].node

    def row_for(self, node: str, routine: str | None = None) -> int | None:
        """The row of a graph node: its line, a join the line of its block, a routine's entry
        (`routine` named) the routine's line; None for a node this view has not."""
        if node == ENTRY:
            return None if routine is None else self.routine_row.get(routine)
        return self.row_of.get(node.removesuffix(join_id("")))

    def routine_at(self, row: int) -> str | None:
        """The routine a row is in or is the line of; None under a list or the header."""
        return self._routine_at.get(self.top_of(row))

    def gloss(self, row: int, words: cat.Words) -> str:
        """What a line says beyond its numbers (`catalogue.gloss`); for a call, goto or walk the
        user's name of the routine it leads to."""
        node = self.lines[row].node
        if node is None:
            return ""
        if (target := self.target_row(row)) is not None:
            return words.routines.get(self.routine_at(target) or "", "")
        entry = self.nodes.get(node)
        return "" if entry is None else cat.gloss(entry, words, self.blocks.get(node))


def _groups(lines: list[Line]) -> list[tuple[int, int]]:
    """The span of lines of each item: a depth 0 line and the deeper lines after it."""
    heads = [row for row, line in enumerate(lines) if line.depth == 0]
    return list(zip(heads, [*heads[1:], len(lines)], strict=True))


def _kept(program: ir.Program, header: ir.Header) -> list[bool]:
    """Per item: what `header` runs. Its routines, the lists its fields name, the data those
    lists name, and itself; no other header, blob or unnamed item."""
    reach = program.reach()
    tables = program.tables()
    lists = {field_name for field_name in header.fields if isinstance(field_name, str)}
    named = {
        slot
        for table in lists
        if table in tables
        for slot in tables[table].slots
        if isinstance(slot, str)
    }
    keep = []
    for item in program.items:
        match item:
            case ir.Routine():
                keep.append(header.name in reach[item.name])
            case ir.Table():
                keep.append(item.name in lists)
            case ir.Data():
                keep.append(item.name in named or not named.isdisjoint(item.labels))
            case ir.Header():
                keep.append(item is header)
            case _:
                keep.append(False)
    return keep


def _tree(lines: list[Line]) -> tuple[list[int], list[list[int]]]:
    parent: list[int] = []
    children: list[list[int]] = [[] for _ in lines]
    above: list[int] = []
    for row, line in enumerate(lines):
        while above and lines[above[-1]].depth >= line.depth:
            above.pop()
        parent.append(above[-1] if above else -1)
        if above:
            children[above[-1]].append(row)
        above.append(row)
    return parent, children


def _outline(
    header: ir.Header, tables: dict[str, ir.Table], routine_row: dict[str, int]
) -> list[Outline]:
    out = []
    for field_index, table_name in enumerate(header.fields):
        if not isinstance(table_name, str) or table_name not in tables:
            continue
        slot = script.opcodes.slot(field_index)
        name = f"interrupt 0x{slot.interrupt:02X}" if slot.interrupt else slot.name
        items = tuple(
            Item(
                slot_index,
                slot if isinstance(slot, str) else None,
                routine_row.get(slot) if isinstance(slot, str) else None,
            )
            for slot_index, slot in enumerate(tables[table_name].slots)
        )
        out.append(Outline(field_index, name, items))
    return out


_STUB = BY_NAME["nop"]


class Renderer:
    """The lines of a header's routines, kept from one view to the next. An edit shares every
    routine it leaves alone with the program before (copy on write), so a routine object seen
    before keeps its lines. What its links lead to is another matter: it reads the header's lists
    and the first node of every routine, so those changing draws every routine again. Keep one
    per header: another header's links are other lines."""

    def __init__(self) -> None:
        self._lines: dict[str, tuple[ir.Routine, _Reads, tuple[Line, ...]]] = {}

    def render(
        self, program: ir.Program, header: ir.Header, keep: Sequence[bool]
    ) -> list[tuple[Line, ...]]:
        """`source.render` cut by item as `[region, *p.items]`, each item's lines or none where
        `keep` drops it."""
        links = _Reads(
            header.name,
            tuple(item for item in program.items if isinstance(item, ir.Table | ir.Header)),
            tuple(
                (routine.name, routine.body[0].id) for routine in program.routines() if routine.body
            ),
        )
        items: list[ir.Item] = []
        home: list[ir.Item | None] = []
        for item, kept in zip(program.items, keep[1:], strict=True):
            if isinstance(item, ir.Routine):
                held = self._lines.get(item.name)
                if kept and (held is None or held[0] is not item or not held[1].same(links)):
                    items.append(item)
                    home.append(item)
                else:  # its first node is all the others' links read
                    items.append(_stub(item))
                    home.append(None)
            elif kept:
                items.append(item)
                home.append(item)
        mini = ir.Program(program.row, program.base, items, program.end, program.sha1)
        lines = source.render(mini, header.name)
        spans = _groups(lines)
        if len(spans) != len(items) + 1:
            raise ValueError(
                f"row {program.row}: {len(spans)} groups of lines for {len(items)} items"
            )
        drawn = {
            id(item): lines[start:end]
            for item, (start, end) in zip(home, spans[1:], strict=True)
            if item
        }
        out: list[tuple[Line, ...]] = [tuple(lines[spans[0][0] : spans[0][1]])]
        now: dict[str, tuple[ir.Routine, _Reads, tuple[Line, ...]]] = {}
        for item, kept in zip(program.items, keep[1:], strict=True):
            if not kept:
                out.append(())
            elif isinstance(item, ir.Routine):
                fresh = drawn.get(id(item))
                now[item.name] = (item, links, tuple(fresh)) if fresh else self._lines[item.name]
                out.append(now[item.name][2])
            else:
                out.append(tuple(drawn[id(item)]))
        self._lines = now
        return out


@dataclass(frozen=True)
class _Reads:
    """What the lines' links depend on besides their routine."""

    header: str
    lists: tuple[ir.Item, ...]
    first: tuple[tuple[str, str], ...]
    """Each routine's first node, by name."""

    def same(self, other: _Reads) -> bool:
        return (
            self.header == other.header
            and len(self.lists) == len(other.lists)
            and all(left is right for left, right in zip(self.lists, other.lists, strict=True))
            and self.first == other.first
        )


def _stub(routine: ir.Routine) -> ir.Routine:
    """A routine that is only where its first node is, which is all a link to it reads."""
    return ir.Routine(
        routine.name, [ir.Insn(_STUB, {}, routine.body[0].id)] if routine.body else []
    )


def view(
    program: ir.Program,
    header: str,
    edited: Collection[str] = (),
    renderer: Renderer | None = None,
) -> BrainView:
    """What `header` runs: the program's source with the links resolved through it, kept to its
    routines, lists and data. `edited` is the ids an edit set changes (`graph.edited_ids`); a node
    with no native address is edited too. `renderer` is the one kept for this header, where a
    view follows another of an edited program. `KeyError` for a header the program has not."""
    found_header = next((x for x in program.headers() if x.name == header), None)
    if found_header is None:
        raise KeyError(header)
    keep = [True, *_kept(program, found_header)]
    groups = (renderer or Renderer()).render(program, found_header, keep)
    lines: list[Line] = []
    routine_row: dict[str, int] = {}
    for item, group in zip([None, *program.items], groups, strict=True):
        if isinstance(item, ir.Routine) and group:
            routine_row[item.name] = len(lines)
        lines.extend(group)
    parent, children = _tree(lines)
    row_of = {line.node: row for row, line in enumerate(lines) if line.node is not None}
    pairs: dict[int, tuple[int, int]] = {}
    ends: dict[int, int] = {}
    closes: dict[int, int] = {}
    flagged: set[int] = set()
    nodes: dict[str, ir.Located] = {}
    blocks: dict[str, ir.Block] = {}
    for node in program.nodes():
        if node.id not in row_of:
            continue
        nodes[node.id] = node
        if isinstance(node, ir.Block):
            blocks |= {arm.id: node for arm in node.arms}
        row = row_of[node.id]
        if node.pc is None or node.id in edited:
            flagged.add(row)
        if isinstance(node, ir.Block) and node.close is not None:
            closes[node.close] = row
        if (pair := pair_of(node)) is not None:
            pairs[row] = pair
            if isinstance(node, ir.Insn) and node.pc is not None:
                ends[node.pc + node.length] = row
    flagged |= {_top(parent, row) for row in flagged}
    flagged |= {
        routine_row[routine.name]
        for routine in program.routines()
        if routine.address is None and routine.name in routine_row
    }
    return BrainView(
        program.row,
        header,
        tuple(lines),
        tuple(parent),
        tuple(tuple(child_list) for child_list in children),
        tuple(row for row, parent_row in enumerate(parent) if parent_row < 0),
        row_of,
        tuple(_outline(found_header, program.tables(), routine_row)),
        pairs,
        rows_by_address={
            line.pc: row
            for row, line in enumerate(lines)
            if line.node is not None and line.pc is not None
        },
        closes=closes,
        ends=ends,
        edited=frozenset(flagged),
        routine_row=routine_row,
        nodes=nodes,
        blocks=blocks,
    )


def _top(parent: Sequence[int], row: int) -> int:
    while parent[row] >= 0:
        row = parent[row]
    return row


class History:
    """Rows visited, to go back and forward over; the oldest fall off past `LIMIT`."""

    def __init__(self, limit: int = LIMIT) -> None:
        self.limit = limit
        self.rows: list[int] = []
        self.position = -1

    @property
    def current(self) -> int | None:
        return self.rows[self.position] if self.rows else None

    @property
    def can_back(self) -> bool:
        return self.position > 0

    @property
    def can_forward(self) -> bool:
        return self.position < len(self.rows) - 1

    def visit(self, row: int) -> None:
        """Arrive at `row`: what was ahead is dropped; the row already current is no new stop."""
        if row == self.current:
            return
        del self.rows[self.position + 1 :]
        self.rows.append(row)
        del self.rows[: -self.limit]
        self.position = len(self.rows) - 1

    def back(self) -> int | None:
        """The row before; None at the start."""
        if not self.can_back:
            return None
        self.position -= 1
        return self.rows[self.position]

    def forward(self) -> int | None:
        if not self.can_forward:
            return None
        self.position += 1
        return self.rows[self.position]

    def clear(self) -> None:
        self.rows.clear()
        self.position = -1
