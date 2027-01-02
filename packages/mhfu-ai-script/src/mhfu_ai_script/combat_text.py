# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A `Combat` as text: groups of sheets by where the game starts, combos as headlines.

    render(model, program, words)                  # the fight; the other groups counted
    render(model, program, words, everything=True)

No pair, slot, address or arm number is in it; `detail` and `combat_model.to_data` have them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Literal, NamedTuple

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import combat_model, combat_words, draw, ir
from mhfu_ai_script.combat_edit import Share, code, is_name
from mhfu_ai_script.combat_steps import end_kind
from mhfu_ai_script.combat_words import UNCERTAIN, percents, phrase
from mhfu_ai_script.opcodes import slot

__all__ = [
    "SPECIAL_CASES",
    "Group",
    "SheetCell",
    "SheetPart",
    "SheetRow",
    "SheetTable",
    "SpecialLine",
    "combo_of",
    "detail",
    "groups",
    "heading",
    "headline",
    "named_label",
    "render",
    "sheet_names",
    "sheet_table",
    "special_line",
    "titles",
    "way_source",
]

SPECIAL_CASES = "Special cases"
"""The head over a group's special cases."""
_DISTANCES = frozenset({"switch_range", "switch_dist", "if_dist_flat", "if_dist_3d"})
_SHOWN = 3
"""Branches a headline lists before it counts them."""
_LEGEND = "* set by the edits; (in brackets) the share before them"
_MOVES = 4
"""Different moves a headline lists before it counts them."""


@dataclass
class Group:
    """The sheets and special cases the game reaches from one kind of start."""

    title: str
    fight: bool = False
    sheets: list[combat_model.Sheet] = field(default_factory=list)
    specials: list[combat_model.Special] = field(default_factory=list)


def groups(model: combat_model.Combat, program: ir.Program) -> list[Group]:
    """Fights first, then the other decisions, then each other list; all in list order."""
    places = _places(model, program)
    distant = {
        way.start
        for sheet in model.sheets
        if any(answer.opcode in _DISTANCES for column in sheet.columns for answer in column.where)
        for way in sheet.ways
    }
    all_ways = [sheet.ways for sheet in model.sheets] + [case.ways for case in model.specials]
    starts = sorted(
        {way.start for ways in all_ways for way in ways},
        key=lambda start: places.get(start, (len(places), 0, start)),
    )
    starts.sort(key=lambda start: (_base(places, start) * -1, start not in distant))
    found: dict[str, Group] = {}
    title_of: dict[str, str] = {}
    fights = others = 0
    for start in starts:
        if _base(places, start) and start in distant:
            fights += 1
            title = "Fight" if fights == 1 else f"Fight {fights}"
        elif _base(places, start):
            others += 1
            title = f"Other decision {others}"
        else:
            listed = places.get(start)
            title = cat.list_info(listed[2]).title if listed else "Other"
        title_of[start] = title
        found.setdefault(title, Group(title, title.startswith("Fight")))
    order = list(found)
    for sheet in model.sheets:
        found[_first(sheet.ways, title_of, order)].sheets.append(sheet)
    for case in model.specials:
        found[_first(case.ways, title_of, order)].specials.append(case)
    rank = _run_order(model, program)
    for group in found.values():
        group.sheets.sort(key=lambda sheet: rank[sheet.id])
    return [found[title] for title in order]


def _run_order(model: combat_model.Combat, program: ir.Program) -> dict[str, int]:
    """A place for each sheet and special case before all that runs after it."""
    order = {node.id: index for index, node in enumerate(program.nodes())}
    items: list[combat_model.Sheet | combat_model.Special] = [*model.sheets, *model.specials]
    then: dict[str, list[str]] = {item.id: [] for item in items}
    for item in items:
        for way in item.ways:
            then[item.id] += [one for ids in way.after.values() for one in ids if one in then]
    later = {one for ids in then.values() for one in ids}
    done: dict[str, None] = {}
    seen: set[str] = set()

    def visit(one: str) -> None:
        if one in seen:
            return
        seen.add(one)
        for follower in sorted(then[one], key=order.__getitem__, reverse=True):
            visit(follower)
        done[one] = None

    starts = sorted(then, key=lambda one: (one in later, order[one]))
    for one in reversed(starts):
        visit(one)
    return {one: len(done) - place for place, one in enumerate(done)}


def _first(ways: Sequence[combat_model.Way], title_of: dict[str, str], order: list[str]) -> str:
    """The first group that reaches any of the ways."""
    return min((title_of[way.start] for way in ways), key=order.index)


def _places(model: combat_model.Combat, program: ir.Program) -> dict[str, tuple[int, int, str]]:
    """Where each routine stands in the header: (field, index, list name)."""
    header = next(item for item in program.headers() if item.name == model.header)
    tables = program.tables()
    out: dict[str, tuple[int, int, str]] = {}
    for number, name in enumerate(header.fields):
        if isinstance(name, str) and name in tables:
            for index, routine in enumerate(tables[name].slots):
                if isinstance(routine, str):
                    out.setdefault(routine, (number, index, slot(number).name))
    return out


def _base(places: dict[str, tuple[int, int, str]], start: str) -> bool:
    return places.get(start, (0, 0, ""))[2] == "base"


# headlines


_DOUBTFUL = "\0"
"""Stands by a percentage that may be another in the game, until the headline is put together."""


class _Token(NamedTuple):
    """One thing a headline lists: a move, a call by name, a loop or a bracket."""

    text: str
    moves: frozenset[str]
    ways: tuple[tuple[_Token, ...], ...] = ()
    """The alternatives of a bracket that has no percentages."""


_Line = tuple[_Token, ...]


def headline(combo: combat_model.Combo, words: cat.Words) -> str:
    """What the combo plays, `a > b > (25% c | 75% d)`; empty when it plays nothing."""
    text = _joined(_tokens(combo.steps, words))
    doubted = _DOUBTFUL in text or _uncertain(combo.steps)
    text = text.replace(_DOUBTFUL, "")
    return f"{text} {UNCERTAIN}" if text and doubted else text


def _leaves(step: combat_model.Step) -> bool:
    """Whether some way through the step ends or jumps."""
    match step:
        case combat_model.End() | combat_model.Jump():
            return True
        case combat_model.Call(steps=inner, returns=returns):
            own = combat_model.End(returns)
            return any(map(_leaves, inner[:-1] if inner[-1:] == (own,) else inner))
        case combat_model.Pick(arms) | combat_model.Test(arms):
            return any(_leaves(one) for _, inner in arms for one in inner)
        case combat_model.Loop(steps=inner):
            return any(map(_leaves, inner))
    return False


def _stops(steps: Sequence[combat_model.Step], back: frozenset[str]) -> bool:
    """Whether every way through the steps ends or jumps; an `end` of `back` only returns."""
    for step in steps:
        match step:
            case combat_model.End(kind) if kind not in back:
                return True
            case combat_model.Jump():
                return True
            case combat_model.Call(steps=inner, returns=returns):
                if _stops(inner, back | {returns}):
                    return True
            case combat_model.Loop(steps=inner):
                if _stops(inner, back):
                    return True
            case combat_model.Pick(arms) | combat_model.Test(arms):
                if arms and all(_stops(inner, back) for _, inner in arms):
                    return True
    return False


def _joined(line: _Line) -> str:
    return " > ".join(token.text for token in line)


def _moves(line: _Line) -> frozenset[str]:
    return frozenset().union(*[token.moves for token in line])


def _tokens(
    steps: combat_model.Steps,
    words: cat.Words,
    after: _Line = (),
    returns: Mapping[str, _Line] | None = None,
) -> _Line:
    """The steps' tokens and `after`, what is played once they run through; `returns` is what
    each way back to a caller still plays. Behind a step that may leave, the rest is part of the
    branches that run on, so that what one leaves out is not read as played after it."""
    out: list[_Token] = []
    returns = returns or {}
    for index, step in enumerate(steps):
        leaves = _leaves(step)
        rest = _tokens(steps[index + 1 :], words, after, returns) if leaves else ()
        match step:
            case combat_model.End(kind):
                return (*out, *returns.get(kind, ()))
            case combat_model.Jump():
                return tuple(out)
            case combat_model.Move(main, sub):
                names = combat_words.move_names(main, sub, words)
                out += [_Token(name, frozenset({name})) for name in names]
            case combat_model.Call(routine, inner, returns=back):
                own = combat_model.End(back)
                if inner[-1:] == (own,):
                    inner = inner[:-1]
                line = _tokens(inner, words, rest, {**returns, back: rest})
                if not leaves and line and routine in words.routines:
                    out.append(_Token(words.routines[routine], _moves(line)))
                else:
                    out += line
            case combat_model.Loop(count, inner):
                if line := _tokens(inner, words, (), returns):
                    out.append(_Token(f"{count}x ({_joined(line)})", _moves(line)))
                if not _stops([step], frozenset()):
                    out += rest
            case combat_model.Pick(arms):
                played = [(weight, inner) for weight, inner in arms if weight.share] or list(arms)
                said = percents([weight.share for weight, _ in played])
                shares = [
                    share if weight.certain else share + _DOUBTFUL
                    for share, (weight, _) in zip(said, played, strict=True)
                ]
                lines = [_tokens(inner, words, rest, returns) for _, inner in played]
                out += _branches(lines, shares)
            case combat_model.Test(arms):
                lines = [_tokens(inner, words, rest, returns) for _, inner in arms]
                out += _branches(lines, None)
        if leaves:
            return tuple(out)
    return (*out, *after)


def _branches(lines: list[_Line], shares: list[str] | None) -> _Line:
    """What all branches play stands plain, the rest in brackets."""
    if shares is None:
        # a test of tests is one choice
        lines = [way for line in lines for way in (_alternatives(line) or (line,))]
    if len(set(lines)) == 1:
        return lines[0]
    head = _common(lines)
    tail = _common([line[len(head) :][::-1] for line in lines])[::-1]
    middles = [line[len(head) : len(line) - len(tail)] for line in lines]
    distinct = list(dict.fromkeys(middles))
    moves = frozenset().union(*[_moves(line) for line in distinct])
    played = tuple(line for line in distinct if line)
    one = shares is None and len(played) == 1
    if not one and (len(played) > _SHOWN or len(moves) > _MOVES):
        single = all(len(line) == 1 and len(line[0].moves) == 1 for line in played)
        ways = f"{len(played)} ways, {len(moves)} moves"
        said = _Token(f"(one of {len(moves)} moves)" if single else f"({ways})", moves)
    elif shares is None:
        # one bracket is enough for what only some play
        alone = len(played) == 1 and len(played[0]) == 1 and played[0][0].text.startswith("(")
        text = played[0][0].text if alone else f"({' | '.join(map(_joined, played))})"
        if alone and "%" in text:
            # the brackets of a test would be lost, and with them that it may play nothing
            text = f"(nothing | {text})"
        said = _Token(text, moves, tuple(distinct))
    else:
        parts = [
            f"{share} {_joined(line) or 'nothing'}"
            for share, line in zip(shares, middles, strict=True)
        ]
        said = _Token(f"({' | '.join(parts)})", moves)
    return (*head, said, *tail)


def _alternatives(line: _Line) -> tuple[_Line, ...]:
    return line[0].ways if len(line) == 1 else ()


def _common(lines: Sequence[_Line]) -> _Line:
    out: list[_Token] = []
    for column in zip(*lines, strict=False):
        if len(set(column)) != 1:
            break
        out.append(column[0])
    return tuple(out)


def _uncertain(steps: combat_model.Steps) -> bool:
    """Whether some call in the steps may not come back."""
    for step in steps:
        match step:
            case combat_model.Call(steps=inner, certain=certain):
                if not certain or _uncertain(inner):
                    return True
            case combat_model.Loop(steps=inner):
                if _uncertain(inner):
                    return True
            case combat_model.Pick(arms) | combat_model.Test(arms):
                if any(_uncertain(inner) for _, inner in arms):
                    return True
    return False


def combo_of(lines: Sequence[str]) -> combat_model.Combo:
    """What a combo of the modder's own plays, its lines as `combat_edit.code` takes them."""
    steps: list[combat_model.Step] = []
    for node in code(lines):
        match node.opcode.name, node.args:
            case "enter", {"main": int(main), "sub": int(sub)}:
                steps.append(combat_model.Move(main, sub))
            case "end", _:
                steps.append(combat_model.End(end_kind(node)))
            case name, args:
                steps.append(combat_model.StateChange(name, tuple(args.items())))
    return combat_model.Combo(tuple(steps))


def detail(combo: combat_model.Combo, words: cat.Words) -> list[str]:
    """One line per step, what a step holds indented under it."""
    return list(_detail(combo.steps, words, ""))


def _detail(steps: combat_model.Steps, words: cat.Words, pad: str) -> Iterable[str]:
    inside = pad + "  "
    for step in steps:
        match step:
            case combat_model.Move(main, sub):
                yield f"{pad}{' > '.join(combat_words.move_names(main, sub, words))}"
            case combat_model.Call(routine, inner, certain):
                note = "" if certain else f" {UNCERTAIN}"
                yield f"{pad}call {words.routine(routine)}{note}"
                yield from _detail(inner, words, inside)
            case combat_model.Loop(count, inner):
                yield f"{pad}{count} times"
                yield from _detail(inner, words, inside)
            case combat_model.Pick(arms):
                said = percents([weight.share for weight, _ in arms])
                for share, (_, inner) in zip(said, arms, strict=True):
                    yield f"{pad}{share}"
                    yield from _detail(inner, words, inside)
            case combat_model.Test(arms):
                for answer, inner in arms:
                    told = phrase(answer, words)
                    if told:
                        yield f"{pad}if {told}"
                    # a species switch has this row's arm alone, and nothing to say of it
                    yield from _detail(inner, words, inside if told else pad)
            case combat_model.StateChange(opcode, args):
                if opcode not in combat_model.QUIET:
                    yield f"{pad}{_change(opcode, dict(args), words)}"
            case combat_model.End(kind):
                yield f"{pad}end ({kind})"
            case combat_model.Jump(routine):
                yield (
                    f"{pad}go to {words.routine(routine)}" if routine else f"{pad}leave the script"
                )


def _change(opcode: str, args: dict[str, ir.Value], words: cat.Words) -> str:
    title = cat.entry_title(opcode).lower()
    said = [cat.value_text(opcode, key, value, words) for key, value in args.items()]
    return f"{title}: {', '.join(said)}" if said else title


# sheets


def _said(answers: Iterable[combat_model.Answer], words: cat.Words) -> list[str]:
    out: dict[str, None] = {}
    given: dict[object, int] = {}
    for answer in answers:
        if text := phrase(answer, words):
            asked = answer.opcode, answer.args
            again = given.setdefault(asked, answer.arm) != answer.arm
            out[f"later {text}" if again else text] = None
    return list(out)


def _head(where: Sequence[combat_model.Answer], words: cat.Words) -> str:
    far, rest = combat_words.apart(where, words)
    return ", ".join(filter(None, [far, *_said(rest, words)])) or "chance"


def _shared(ways: Sequence[combat_model.Way], words: cat.Words) -> list[str]:
    first, *rest = [_said(way.answers, words) for way in ways]
    return [text for text in first if all(text in other for other in rest)]


def _situation(
    ways: Sequence[combat_model.Way], common: Sequence[str], words: cat.Words
) -> tuple[str, bool]:
    """What names the ways without what the group shares; whether it counts them itself."""
    if said := [text for text in _shared(ways, words) if text not in common]:
        return ", ".join(said), False
    if len(ways) > 1 and any(set(_said(way.answers, words)) - set(common) for way in ways):
        return f"one of {len(ways)} situations", True
    return "any case", False


def titles(group: Group, words: cat.Words) -> tuple[list[str], list[str]]:
    """What all sheets of the group share, and each sheet's title without it."""
    shared = [_shared(sheet.ways, words) for sheet in group.sheets]
    common = [text for text in shared[0] if all(text in said for said in shared)] if shared else []
    if len(shared) < 2:
        common = []
    out = []
    for sheet in group.sheets:
        title, counted = _situation(sheet.ways, common, words)
        ways = len(sheet.ways)
        title = f"{title} ({ways} ways in)" if ways > 1 and not counted else title
        doubted = not all(way.certain for way in sheet.ways)
        out.append(f"{title} {UNCERTAIN}" if doubted else title)
    return common, _numbered(out)


def named_label(name: str, label: str) -> str:
    """The head of a row whose combo has a name of the modder's."""
    return f"{name}: {label}" if name else label


def _own_name(sheet: combat_model.Sheet, row: combat_model.Row, changes: Changes) -> str:
    """The name of the combo of the modder's own that `row` is, if it is one."""
    nodes = {one.node for cell in row.cells.values() for one in cell.weights}
    shares = [share for column in sheet.columns for share in changes.get(column.pick, ())]
    added = [one for one in shares if one.arm in nodes and one.key != one.arm]
    return next((one.key for one in added if is_name(one.key)), "")


def _numbered(labels: list[str]) -> list[str]:
    """Number the labels that are the same."""
    times, seen = Counter(labels), Counter[str]()
    out = []
    for label in labels:
        seen[label] += 1
        out.append(f"{label} #{seen[label]}" if times[label] > 1 else label)
    return out


def _label(row: combat_model.Row, goes_on: bool, words: cat.Words) -> str:
    text = headline(row.combo, words)
    doubted = any(not one.certain for cell in row.cells.values() for one in cell.weights)
    if doubted and UNCERTAIN not in text:
        text = f"{text or 'nothing'} {UNCERTAIN}"
    if goes_on and any("" in cell.ends for cell in row.cells.values()):
        return f"{text} ->" if text else "(goes on)"
    return text or "nothing"


class SheetCell(NamedTuple):
    """One cell of a sheet: what is printed, and what kind of chance it is."""

    text: str
    kind: Literal["none", "zero", "share", "below"]
    was: str = ""
    """What it was before the edits, where they changed it."""
    typed: bool = False
    """Set by an edit, not moved along."""


class SheetRow(NamedTuple):
    """One row of a sheet: its headline with marks, a cell per column and the model's row."""

    label: str
    cells: tuple[SheetCell, ...]
    row: combat_model.Row
    name: str = ""
    """What the modder called the combo, when it is one of their own."""


class SheetPart(NamedTuple):
    """The rows one kind of way into a sheet brings; `coming_from` tells it apart, else empty."""

    coming_from: str
    rows: tuple[SheetRow, ...]


class SheetTable(NamedTuple):
    """A sheet as column heads, its parts (the sheet's own numbers first) and what follows."""

    heads: tuple[str, ...]
    parts: tuple[SheetPart, ...]
    notes: tuple[str, ...]


class SpecialLine(NamedTuple):
    """A special case: when it runs, what it plays and its routine."""

    situation: str
    played: str
    routine: str


Changes = Mapping[str, Sequence[Share]]
"""The branches of each changed column, by its random (`editset.Applied.shares`)."""


def _changed(
    shares: Sequence[Share], cells: Sequence[combat_model.Cell], said: Sequence[str]
) -> list[SheetCell]:
    """A column's cells, `said` their percentages, with what they were."""
    branches = {share.arm: share for share in shares}
    held = [[branches[one.node] for one in cell.weights if one.node in branches] for cell in cells]
    before = percents([Fraction(sum(one.was for one in few), draw.DRAW) for few in held])
    return [
        _cell(now)._replace(
            was=was if any(one.was != one.now for one in few) else "",
            typed=any(one.typed for one in few),
        )
        for now, was, few in zip(said, before, held, strict=True)
    ]


def _cell(share: str) -> SheetCell:
    return SheetCell(share, "zero" if share == "0%" else "share")


def _played(row: combat_model.Row, cells: Sequence[SheetCell]) -> bool:
    """Whether the row ever happens, or did before it was changed."""
    return any(cell.share for cell in row.cells.values()) or any(
        cell.typed or cell.was for cell in cells
    )


def _cells(
    sheet: combat_model.Sheet, rows: Sequence[combat_model.Row], changes: Changes
) -> list[list[SheetCell]]:
    """The cells by row, each column's percentages adding up together."""
    out = [[SheetCell("-", "none")] * len(sheet.columns) for _ in rows]
    for number, column in enumerate(sheet.columns):
        if column.elsewhere:
            for line in out:
                line[number] = SheetCell("below", "below")
            continue
        held = [index for index, row in enumerate(rows) if number in row.cells]
        cells = [rows[index].cells[number] for index in held]
        said = percents([cell.share for cell in cells])
        for index, made in zip(
            held, _changed(changes.get(column.pick, ()), cells, said), strict=True
        ):
            out[index][number] = made
    return out


def way_source(way: combat_model.Way, words: cat.Words, common: Sequence[str] = ()) -> str:
    """When the game gets there this way, without `common`; else the routine it starts in."""
    said = [text for text in _said(way.answers, words) if text not in common]
    return ", ".join(said) or words.routine(way.start)


def sheet_table(
    sheet: combat_model.Sheet,
    common: Sequence[str],
    names: Mapping[str, str],
    words: cat.Words,
    changes: Changes | None = None,
) -> SheetTable:
    """A sheet as parts; `common` is from `titles`, `names` from `sheet_names`."""
    goes_on = any("" in way.after for way in sheet.ways)
    heads = tuple(_head(column.where, words) for column in sheet.columns)

    def built(rows: Sequence[combat_model.Row]) -> tuple[SheetRow, ...]:
        # what another draw made of a column before the edits is not known
        cells = _cells(sheet, rows, changes or {} if rows is sheet.rows else {})
        lines = list(zip(rows, cells, strict=True))
        # what never happens by this way is left out
        kept = [(row, line) for row, line in lines if _played(row, line)] or lines
        said = [_own_name(sheet, row, changes or {}) for row, _ in kept]
        labels = [_label(row, goes_on, words) for row, _ in kept]
        labels = [named_label(name, label) for name, label in zip(said, labels, strict=True)]
        return tuple(
            SheetRow(label, tuple(line), row, name)
            for label, name, (row, line) in zip(_numbered(labels), said, kept, strict=True)
        )

    def shown(rows: tuple[SheetRow, ...]) -> tuple[tuple[str, tuple[SheetCell, ...]], ...]:
        return tuple((one.label, one.cells) for one in rows)

    found: dict[object, tuple[tuple[SheetRow, ...], dict[str, None]]] = {}
    for way in sheet.ways:
        rows = built(way.rows or sheet.rows)
        _, sources = found.setdefault(shown(rows), (rows, {}))
        sources[way_source(way, words, common)] = None
    own = shown(built(sheet.rows))
    parts = tuple(
        SheetPart(f"coming from {' or '.join(sources)}" if len(found) > 1 else "", rows)
        for key, (rows, sources) in sorted(found.items(), key=lambda item: item[0] != own)
    )
    notes = []
    if below := [one for column in sheet.columns for one in column.below]:
        notes.append(f"below: {_listed(below, names)}")
    after = [one for way in sheet.ways for one in way.after.get("", ())]
    if after and goes_on:
        notes.append(f"goes on to: {_listed(after, names)}")
    return SheetTable(heads, parts, tuple(notes))


def _listed(ids: Iterable[str], names: Mapping[str, str]) -> str:
    return "; ".join(dict.fromkeys(names[one] for one in ids if one in names))


def sheet_names(found: Sequence[Group], words: cat.Words) -> dict[str, str]:
    """By id, what each sheet and special case of `groups` is called where another points at it."""
    out: dict[str, str] = {}
    for group in found:
        _, titled = titles(group, words)
        for sheet, name in zip(group.sheets, titled, strict=True):
            out[sheet.id] = f"{group.title}, {name}"
        for case in group.specials:
            out[case.id] = f"the special case of {words.routine(case.routine)}"
    return out


def heading(group: Group, words: cat.Words) -> str:
    """The line over a group: its number of sheets and what all of them share."""
    common, _ = titles(group, words)
    tail = f"; all of them: {', '.join(common)}" if common else ""
    return f"{group.title}: {_count(len(group.sheets), 'sheet')}{tail}"


def special_line(
    case: combat_model.Special, common: Sequence[str], words: cat.Words
) -> SpecialLine:
    """A special case's parts; `common` is from `titles`."""
    said, _ = _situation(case.ways, common, words)
    goes_on = any("" in way.after for way in case.ways)
    text = headline(combat_model.Combo(case.steps), words)
    if goes_on:
        text = f"{text} ->" if text else "(goes on)"
    if not all(way.certain for way in case.ways):
        said = f"{said} {UNCERTAIN}"
    return SpecialLine(case.why or said, text or "nothing", words.routine(case.routine))


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _marked(cell: SheetCell) -> str:
    return f"{cell.text}{'*' if cell.typed else ''}{f' ({cell.was})' if cell.was else ''}"


def _grid(heads: Sequence[str], rows: Sequence[SheetRow]) -> list[str]:
    wide = max([len(row.label) for row in rows] or [0])
    lines = [["", *heads], *[[row.label, *map(_marked, row.cells)] for row in rows]]
    widths = [max(5, *map(len, column)) for column in list(zip(*lines, strict=True))[1:]]
    return [
        "  "
        + line[0].ljust(wide)
        + "".join(f"  {cell:>{width}}" for cell, width in zip(line[1:], widths, strict=True))
        for line in lines
    ]


def _table(table: SheetTable) -> list[str]:
    out = []
    for part in table.parts:
        if part.coming_from:
            out.append(f"  {part.coming_from}:")
        out += _grid(table.heads, part.rows)
    return out + [f"  {note}" for note in table.notes]


def render(
    model: combat_model.Combat,
    program: ir.Program,
    words: cat.Words,
    *,
    everything: bool = False,
    width: int | None = None,
    changes: Changes | None = None,
) -> str:
    """The sheets as text; without `everything` only the fights, the other groups counted. Lines
    are cut at `width`. What `changes` set has a star, and what it moved its share before."""
    out = [_LEGEND, ""] if changes else []
    counted: list[str] = []
    found = groups(model, program)
    called = sheet_names(found, words)
    for group in found:
        if not (everything or group.fight):
            sheets = _count(len(group.sheets), "sheet")
            cases = _count(len(group.specials), "special case")
            counted.append(f"{group.title}: {sheets}, {cases}")
            continue
        common, names = titles(group, words)
        out += [heading(group, words), ""]
        for sheet, name in zip(group.sheets, names, strict=True):
            out += [name, *_table(sheet_table(sheet, common, called, words, changes)), ""]
        if group.specials:
            out.append(SPECIAL_CASES)
            for case in group.specials:
                line = special_line(case, common, words)
                out.append(f"  {line.situation}: {line.played} ({line.routine})")
            out.append("")
    if counted and not any(group.fight for group in found):
        counted.append("No fight by distance here; --table all shows every group.")
    out += counted
    return "\n".join(line[:width].rstrip() for line in out).rstrip()
