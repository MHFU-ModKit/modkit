# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Source text back into a Program, the inverse of `source.render`.

    prog = parse(text)                  # every item and node is new
    prog = parse(text, like=lifted)     # the program the text was rendered from
    code = nodes("if_enraged\n  enter 3 0 0\n")   # a snippet: nodes only, as `render_nodes` writes

With `like`, an item takes the address of the one it is named after, and a routine keeps the
identity (id, `pc`) of each node still the same code, found by aligning the two trees; what the
text added or changed is new, so `check` holds exactly that to the rules. Without it nothing is
native. A syntax error names its line and column in a `ParseError`.

The text is lines and indentation (lark's `Indenter`); what a line means follows from its first
word and where it sits, resolved through the opcode table.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from lark import Lark, Token, Transformer
from lark.exceptions import UnexpectedInput, UnexpectedToken
from lark.indenter import DedentError, Indenter

from mhfu_ai_script import ir
from mhfu_ai_script.opcodes import (
    BLOCKS,
    BY_NAME,
    CLOSE,
    END_KINDS,
    NUMBERED,
    Flow,
    Opcode,
    Operand,
    operands,
    slot,
)

__all__ = ["ParseError", "nodes", "parse"]

_GRAMMAR = r"""
start: _NL? line*
line: (WORD | COLON)+ _NL (_INDENT line+ _DEDENT)?
WORD: /[^\s:#]+/
COLON: ":"
_NL: /(\n[\t ]*|#[^\n]*)+/
%declare _INDENT _DEDENT
%ignore /[ \t\f\v\r]+/
"""
"""Lines of words, at most one colon each; a comment is part of the newline it ends in."""
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|[0-9]+)")
_BYTE = re.compile(r"[0-9a-fA-F]{2}")
_KEYWORDS = frozenset({"extern"})
"""Words that mean something in a list entry: no item is named one."""
_END_CODES = {name: code for code, name in END_KINDS.items()}
_MARKERS = {
    shape: {sub: name for sub, name in marks.items() if sub != CLOSE[shape]}
    for shape, marks in BLOCKS.items()
}
"""Each block shape's arm markers by sub-code; the closing one is implied by a dedent."""
_ARMS = frozenset(name for marks in _MARKERS.values() for name in marks.values())
_ONCE = frozenset({"else", "default"})
"""The arms a block has one of, last; any other arm repeats."""


class ParseError(ValueError):
    """Source text that is no program; the message names the line, and `column` counts from 1."""

    def __init__(self, message: str, line: int, column: int = 1) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line
        self.column = column


def _error_at(tok: Token, message: str) -> ParseError:
    return ParseError(message, tok.line or 0, tok.column or 1)


# ---- lines


class _Indent(Indenter):
    NL_type = "_NL"
    OPEN_PAREN_types: list[str] = []
    CLOSE_PAREN_types: list[str] = []
    INDENT_type = "_INDENT"
    DEDENT_type = "_DEDENT"
    tab_len = 8

    def handle_NL(self, token: Token) -> Iterator[Token]:
        try:
            yield from super().handle_NL(token)
        except DedentError:
            raise ParseError(
                "indentation matches no enclosing level", token.end_line or 0
            ) from None


@dataclass
class _Line:
    """A line as written: the words before its colon, the colon, the words after it, and the
    lines indented under it."""

    words: list[Token]
    colon: Token | None
    rest: list[Token]
    kids: list[_Line]

    @property
    def first(self) -> Token:
        if self.words:
            return self.words[0]
        assert self.colon is not None
        return self.colon

    @property
    def name(self) -> str:
        return str(self.first)


class _Lines(Transformer[Token, list[_Line]]):
    def line(self, children: list[Token | _Line]) -> _Line:
        toks = [child for child in children if isinstance(child, Token)]
        kids = [child for child in children if isinstance(child, _Line)]
        cut = next((index for index, token in enumerate(toks) if token.type == "COLON"), None)
        if cut is None:
            return _Line(toks, None, [], kids)
        return _Line(toks[:cut], toks[cut], toks[cut + 1 :], kids)

    def start(self, children: list[_Line]) -> list[_Line]:
        return children


_THREAD = threading.local()


def _lark() -> Lark:
    """This thread's parser: its `_Indent` holds the indent stack of the text being parsed."""
    lark: Lark | None = getattr(_THREAD, "lark", None)
    if lark is None:
        lark = _THREAD.lark = Lark(_GRAMMAR, parser="lalr", postlex=_Indent(), transformer=_Lines())
    return lark


def _lines(text: str) -> list[_Line]:
    try:
        out = _lark().parse(text.replace("\r\n", "\n") + "\n")
    except UnexpectedToken as error:
        if error.token.type == "_INDENT":  # it borrows its position from the newline before it
            raise ParseError("unexpected indent", error.token.end_line or 0) from None
        raise ParseError(f"unexpected {error.token.type}", error.line, error.column) from None
    except UnexpectedInput as error:
        raise ParseError("unexpected character", error.line, error.column) from None
    assert isinstance(out, list)
    return out


# ---- reading


def _number(text: str) -> int | None:
    if _NUMBER.fullmatch(text) is None:
        return None
    return int(text, 16) if "x" in text.lower() else int(text)


class _Reader:
    """The parse of one text: items, nodes and the names they use."""

    def __init__(self) -> None:
        self.named: dict[str, Token] = {}
        self.used: list[Token] = []
        """The tokens that refer to an item or a data label by name."""

    def define(self, tok: Token) -> str:
        name = str(tok)
        if _NAME.fullmatch(name) is None or name in _KEYWORDS:
            raise _error_at(
                tok, f"{name!r} is no name: letters, digits and _, not starting with a digit"
            )
        if name in self.named:
            raise _error_at(tok, f"{name} is named already, on line {self.named[name].line}")
        self.named[name] = tok
        return name

    def use(self, tok: Token, name: str) -> str:
        if _NAME.fullmatch(name) is None:
            raise _error_at(tok, f"{name!r} is no name")
        # `name` is all of the token or what follows its `@`
        self.used.append(
            Token("WORD", name, None, tok.line, (tok.column or 1) + len(tok) - len(name))
        )
        return name

    def number(self, tok: Token, what: str) -> int:
        number = _number(str(tok))
        if number is None or number < 0:
            raise _error_at(tok, f"{what} is {str(tok)!r}, not a number")
        return number

    def data(self, toks: Sequence[Token]) -> bytes:
        for token in toks:
            if _BYTE.fullmatch(token) is None:
                raise _error_at(token, f"{str(token)!r} is no byte: two hex digits")
        return bytes(int(token, 16) for token in toks)

    # lists and headers

    def entries(self, toks: Sequence[Token]) -> list[ir.Entry]:
        out: list[ir.Entry] = []
        token_iter = iter(toks)
        for token in token_iter:
            if token == "-":
                out.append(None)
            elif token == "extern":
                addr = next(token_iter, None)
                if addr is None:
                    raise _error_at(token, "extern takes an address")
                out.append(ir.External(self.number(addr, "the address")))
            else:
                out.append(self.use(token, str(token)))
        return out

    def variants(self, tok: Token) -> tuple[int, ...]:
        out: set[int] = set()
        for part in str(tok).split(","):
            first, _, last = part.partition("-")
            if (
                not first.isdecimal()
                or not (last.isdecimal() or not last)
                or int(last or first) < int(first)
            ):
                raise _error_at(tok, f"{str(tok)!r} is no list of map types: `0-4,6`")
            out.update(range(int(first), int(last or first) + 1))
        return tuple(sorted(out))

    def header(self, line: _Line) -> ir.Header:
        words = line.words
        if (
            line.colon is not None
            or len(words) not in (2, 4)
            or (len(words) == 4 and words[2] != "variants")
        ):
            raise _error_at(line.first, "a header is `header NAME [variants 0-16]`")
        name = self.define(words[1])
        fields: list[ir.Entry] = []
        for index, kid in enumerate(line.kids):
            if kid.name != slot(index).name:
                raise _error_at(kid.first, f"field {index} is {slot(index).name}, not {kid.name}")
            entry = self.entries(kid.words[1:])
            if kid.colon is not None or kid.kids or len(entry) != 1:
                raise _error_at(
                    kid.first, f"{kid.name} takes one entry: a name, `-` or `extern ADDR`"
                )
            fields.append(entry[0])
        return ir.Header(name, fields, self.variants(words[3]) if len(words) == 4 else ())

    def table(self, line: _Line) -> ir.Table:
        if line.colon is None or len(line.words) != 2 or line.kids:
            raise _error_at(line.first, "a list is `table NAME: entries`")
        return ir.Table(self.define(line.words[1]), self.entries(line.rest))

    # bytes

    def rows(
        self, kids: Sequence[_Line], own: str | None = None
    ) -> tuple[bytearray, dict[str, int]]:
        """The bytes of `label: bytes` and `: bytes` rows, and the offsets of their labels.
        `own` is the name of the item they belong to, which may label its first byte."""
        out = bytearray()
        labels: dict[str, int] = {}
        for line in kids:
            if line.colon is None or line.kids or len(line.words) > (own is not None):
                raise _error_at(line.first, "a row of bytes is `label: 00 01` or `: 00 01`")
            if line.words:
                label = line.words[0]
                if not (str(label) == own and not out):
                    self.define(label)
                labels[str(label)] = len(out)
            out += self.data(line.rest)
        return out, labels

    def blob(self, line: _Line) -> ir.Blob:
        if line.colon is not None or len(line.words) != 1:
            raise _error_at(line.first, "a blob is `blob`, then rows of bytes")
        return ir.Blob(bytes(self.rows(line.kids)[0]))

    def data_item(self, line: _Line) -> ir.Data:
        if line.colon is not None or len(line.words) != 2:
            raise _error_at(line.first, "a data run is `data NAME`")
        name = self.define(line.words[1])
        raw, labels = self.rows(line.kids, name)
        return ir.Data(name, bytes(raw), labels)

    # code

    def routine(self, line: _Line) -> ir.Routine:
        if line.colon is not None or len(line.words) != 2:
            raise _error_at(line.first, "a routine is `routine NAME`")
        name = self.define(line.words[1])
        cut = next(
            (index for index, kid in enumerate(line.kids) if kid.name == "tail"), len(line.kids)
        )
        body = self.nodes(line.kids[:cut])
        return ir.Routine(name, body, self.tail(line.kids[cut:]))

    def tail(self, kids: list[_Line]) -> bytes:
        if not kids:
            return b""
        head, *more = kids
        if head.colon is not None or head.kids:
            raise _error_at(head.first, "tail takes bytes: `tail 00 01`")
        out = bytearray(self.data(head.words[1:]))
        for line in more:
            if line.words or line.colon is None or line.kids:
                raise _error_at(line.first, "only `: 00 01` rows follow the tail")
            out += self.data(line.rest)
        return bytes(out)

    def value(self, operand: Operand, tok: Token, opcode: Opcode) -> ir.Value:
        text = str(tok)
        if text.startswith("@"):
            if operand.ref is None:
                raise _error_at(
                    tok, f"{operand.name} is no list index: it takes a number, not {text}"
                )
            return ir.Sym(self.use(tok, text[1:]))
        if opcode.flow is Flow.END and operand.name == "kind" and text in _END_CODES:
            return _END_CODES[text]
        number = _number(text)
        if number is None:
            raise _error_at(tok, f"{operand.name} is {text!r}, not a number")
        try:
            number.to_bytes(operand.size, "big", signed=operand.signed)
        except OverflowError:
            raise _error_at(
                tok, f"{operand.name} {number} does not fit {operand.size} byte(s)"
            ) from None
        return number

    def bind(
        self,
        line: _Line,
        what: str,
        layout: Sequence[Operand],
        toks: Sequence[Token],
        opcode: Opcode,
    ) -> dict[str, ir.Value]:
        if len(toks) != len(layout):
            names = f" ({' '.join(operand.name for operand in layout)})" if layout else ""
            raise _error_at(
                line.first, f"{what} takes {len(layout)} operand(s){names}, not {len(toks)}"
            )
        return {
            operand.name: self.value(operand, token, opcode)
            for operand, token in zip(layout, toks, strict=True)
        }

    def nodes(self, lines: Sequence[_Line]) -> list[ir.Node]:
        """The nodes of a list of lines; an arm belongs to the block before it on its level."""
        out: list[ir.Node] = []
        last: ir.Block | None = None
        for line in lines:
            if line.colon is not None:
                raise _error_at(line.colon, "unexpected `:`")
            opcode = BY_NAME.get(line.name)
            if opcode is None:
                self.arm(line, last)
            elif opcode.coded:
                args = self.bind(line, opcode.name, list(opcode.opener), line.words[1:], opcode)
                last = ir.Block(opcode, args, self.nodes(line.kids), [])
                out.append(last)
            else:
                if line.kids:
                    raise _error_at(
                        line.kids[0].first,
                        f"{opcode.name} is an instruction: nothing goes under it",
                    )
                words = line.words[1:]
                first = _number(str(words[0])) if words and opcode.sub_layouts else None
                layout = operands(opcode.layout(first) if first is not None else opcode.args)
                out.append(ir.Insn(opcode, self.bind(line, opcode.name, layout, words, opcode)))
                last = None
        return out

    def arm(self, line: _Line, block: ir.Block | None) -> None:
        name = line.name
        if block is None:
            known = "belongs to no block here" if name in _ARMS else "is no instruction"
            raise _error_at(line.first, f"{name} {known}")
        opcode = block.opcode
        marks = _MARKERS[opcode.shape]
        subs = [sub for sub, mark_name in marks.items() if mark_name == name]
        if not subs:
            have = ", ".join(sorted(set(marks.values()))) or "none"
            raise _error_at(line.first, f"{opcode.name} takes no {name} (its arms: {have})")
        if opcode.shape in NUMBERED:
            sub = 1
            if len(block.arms) >= len(marks):
                raise _error_at(line.first, f"{opcode.name} has at most {len(marks)} arms")
        else:
            sub = subs[0]
            prev = block.arms[-1].sub if block.arms else 0
            if sub < prev or (sub == prev and name in _ONCE):
                raise _error_at(line.first, f"{name} is out of order in {opcode.name}")
        args = self.bind(line, name, operands(opcode.layout(sub)), line.words[1:], opcode)
        block.arms.append(ir.Arm(sub, args, self.nodes(line.kids)))

    # the program

    def region(self, line: _Line) -> tuple[int, int, int, str]:
        """Row, base, end and sha1 of the first line: `row N at ADDR [end ADDR sha1 HEX]`."""
        words = line.words
        ok = (
            line.colon is None
            and not line.kids
            and len(words) >= 4
            and words[0] == "row"
            and words[2] == "at"
        )
        more = [str(token) for token in words[4:]]
        ok = ok and (not more or (len(more) in (3, 4) and more[0] == "end" and more[2] == "sha1"))
        if not ok:
            raise _error_at(line.first, "the first line is `row N at ADDR [end ADDR sha1 HEX]`")
        end = self.number(words[5], "the end") if more else 0
        return (
            self.number(words[1], "the row"),
            self.number(words[3], "the base"),
            end,
            more[3] if len(more) == 4 else "",
        )

    def item(self, line: _Line) -> ir.Item:
        match line.name:
            case "routine":
                return self.routine(line)
            case "table":
                return self.table(line)
            case "data":
                return self.data_item(line)
            case "blob":
                return self.blob(line)
            case "header":
                return self.header(line)
        raise _error_at(
            line.first, f"{line.name} starts no item: routine, table, data, blob or header"
        )

    def names(self) -> None:
        """Every name a list entry or label uses must be an item or a data label."""
        for tok in sorted(self.used, key=lambda token: (token.line or 0, token.column or 0)):
            if str(tok) not in self.named:
                raise _error_at(tok, f"nothing is named {tok}")


# ---- identity


def _key(node: ir.Node) -> Hashable:
    if isinstance(node, ir.Insn):
        return "insn", node.opcode.code, frozenset(node.args.items())
    return (
        "block",
        node.opcode.code,
        frozenset(node.args.items()),
        tuple(arm.sub for arm in node.arms),
    )


def _opcodes(
    left: Sequence[Hashable], right: Sequence[Hashable]
) -> Iterator[tuple[str, int, int, int, int]]:
    if list(left) == list(right):
        yield "equal", 0, len(left), 0, len(right)
    else:
        yield from SequenceMatcher(None, left, right, autojunk=False).get_opcodes()


class _Native:
    """What a text takes from the program it was rendered from."""

    def __init__(self, like: ir.Program) -> None:
        self.like = like

    def items(self, items: list[ir.Item]) -> None:
        named = {
            (type(item), item.name): item
            for item in self.like.items
            if not isinstance(item, ir.Blob)
        }
        blobs = [blob for blob in self.like.items if isinstance(blob, ir.Blob)]
        for item in items:
            if isinstance(item, ir.Blob):
                same = next((blob for blob in blobs if blob.data == item.data), None)
                if same is not None:
                    blobs.remove(same)
                    item.address = same.address
                continue
            old = named.get((type(item), item.name))
            if old is None:
                continue
            item.address = old.address
            if isinstance(item, ir.Routine) and isinstance(old, ir.Routine):
                self.align(item.body, old.body)

    def align(self, new: list[ir.Node], old: list[ir.Node]) -> None:
        """Give each node of `new` that is `old`'s code its identity. Where the lists differ,
        blocks of one opcode still share their insides, so adding an arm keeps the rest."""
        for tag, new_start, new_stop, old_start, old_stop in _opcodes(
            [_key(node) for node in new], [_key(node) for node in old]
        ):
            if tag == "equal":
                for new_node, old_node in zip(
                    new[new_start:new_stop], old[old_start:old_stop], strict=True
                ):
                    self.adopt(new_node, old_node)
            elif tag == "replace":
                new_blocks = [
                    node for node in new[new_start:new_stop] if isinstance(node, ir.Block)
                ]
                old_blocks = [
                    node for node in old[old_start:old_stop] if isinstance(node, ir.Block)
                ]
                same = SequenceMatcher(
                    None,
                    [block.opcode.code for block in new_blocks],
                    [block.opcode.code for block in old_blocks],
                    autojunk=False,
                )
                for block_match in same.get_matching_blocks():
                    for offset in range(block_match.size):
                        self.adopt(
                            new_blocks[block_match.a + offset], old_blocks[block_match.b + offset]
                        )

    def adopt(self, new_node: ir.Node, old_node: ir.Node) -> None:
        if isinstance(new_node, ir.Insn) and isinstance(old_node, ir.Insn):
            new_node.id, new_node.pc = old_node.id, old_node.pc
        elif isinstance(new_node, ir.Block) and isinstance(old_node, ir.Block):
            if (new_node.opcode.code, new_node.args) == (
                old_node.opcode.code,
                old_node.args,
            ):  # not a changed opener
                new_node.id, new_node.pc, new_node.close = old_node.id, old_node.pc, old_node.close
            self.align(new_node.head, old_node.head)
            self.arms(new_node.arms, old_node.arms)

    def arms(self, new: list[ir.Arm], old: list[ir.Arm]) -> None:
        def key(arm: ir.Arm) -> Hashable:
            return arm.sub, frozenset(arm.args.items())

        for tag, new_start, new_stop, old_start, old_stop in _opcodes(
            [key(arm) for arm in new], [key(arm) for arm in old]
        ):
            pairs = zip(new[new_start:new_stop], old[old_start:old_stop], strict=False)
            if tag == "equal":
                for new_arm, old_arm in pairs:
                    new_arm.id, new_arm.pc = old_arm.id, old_arm.pc
                    self.align(new_arm.body, old_arm.body)
            elif (
                tag == "replace" and new_stop - new_start == old_stop - old_start
            ):  # a changed arm, its body as it was
                for new_arm, old_arm in pairs:
                    if new_arm.sub == old_arm.sub:
                        self.align(new_arm.body, old_arm.body)


def _name(nodes: Iterable[ir.Located], number: int) -> None:
    """Give the nodes with no id (arms too) `node<k>`, `node<k+1>`, ..."""
    for node in nodes:
        if not node.id:
            node.id, number = f"n{number}", number + 1


def _number_new(program: ir.Program, like: ir.Program | None) -> None:
    """Give the nodes with no id (arms too) an `n<k>` past every id of the program and `like`."""
    _name(program.nodes(), int(program.fresh(like.nodes() if like else ())[1:]))


def parse(text: str, like: ir.Program | None = None) -> ir.Program:
    """The program `text` says. `like` is the lifted program it was rendered from: the region
    line must be its own, and unchanged items and code keep their native addresses."""
    lines = _lines(text)
    if not lines:
        raise ParseError("the text is empty: the first line is `row N at ADDR`", 1)
    reader = _Reader()
    row, base, end, sha1 = reader.region(lines[0])
    if like is not None:
        if row != like.row:
            raise _error_at(lines[0].first, f"the text is row {row}, not row {like.row}")
        if (base, end, sha1) != (like.base, like.end, like.sha1):
            raise _error_at(
                lines[0].first, "the text belongs to another game build: its region is not this one"
            )
    items = [reader.item(line) for line in lines[1:]]
    reader.names()
    if like is None:
        prog = ir.Program(row, base, items)
    else:
        prog = ir.Program(row, like.base, items, like.end, like.sha1)
        _Native(like).items(items)
    _number_new(prog, like)
    return prog


def nodes(text: str, like: ir.Program | None = None) -> list[ir.Node]:
    """The code `text` says, instructions and blocks with no items around them: what
    `source.render_nodes` writes. The nodes have no id, as the `edit` builders leave them, so
    equal code is equal nodes; `like` numbers them `n<k>` past the ids of that program. A label
    (`@name`) is not looked up: an edit set's `apply` resolves it."""
    out = _Reader().nodes(_lines(text))
    if like is not None:
        _name(ir.walk(out), int(like.fresh()[1:]))
    return out
