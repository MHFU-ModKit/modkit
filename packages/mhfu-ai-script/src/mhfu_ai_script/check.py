# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What an edited, resolved program does that the game will not forgive.

    for f in check.check(edit.resolve(p)):           # f.level, f.code, f.message, node_of(f)
        print(f)

Only new code is held to the rules, and the native blocks it sits in: a node with no `pc` is
new, and a block is touched when anything inside it is. An unedited program has no findings,
the odd native stretches (a random_shifted inside a random, the 0x94 openers) included.
Image checks assemble the program, or take the image it was assembled to, and read the bytes
the way the game does (`walk`) and the way the decoder does. Run checks follow the program's
paths the way `budget` does and speak only of a path through new code: OPS_PER_RUN, RESTART_LOOP
and CORRELATED_DRAW. Anything that makes a routine run off its end, and a restart that never
yields, is an error; dead code, a random that follows another draw, a branch that never runs and
a branch no draw reaches (ARM_UNREACHABLE) are warnings. Every native routine ends each path with
an end or a goto, so one with new code in it that can run off its end is the edit's doing; a
deleted `end` in a routine with nothing new is left to the decoder (DECODE).
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cached_property

from mhfu import addresses
from mhfu.findings import Finding, Level

from mhfu_ai_script import asm, budget, draw, edit, ir, walk
from mhfu_ai_script.disasm import SENTINEL, Reader
from mhfu_ai_script.lift import LiftError, routine
from mhfu_ai_script.opcodes import END_KINDS, OPCODES, Flow, Shape, slot

__all__ = ["OWN_MAINS", "check", "decoded", "finding_at", "is_terminal", "node_of"]

_RANDOM = 0x80
"""The marker a random and a random_shifted share."""
_MAINS = range(8)
"""The `main` of a pair the game has an action table for."""
OWN_MAINS = (addresses.OWN_MOVE_MAIN, addresses.OWN_COMBO_MAIN)
"""em_vhook's own moves and combos of them, which the game never sees."""
Token = tuple[object, ...]


def finding_at(
    level: Level, code: str, text: str, node: str | None = None, item: str | None = None
) -> Finding:
    """A finding about a node (the id), else about the routine or list `item` it is in."""
    target = ("node", node) if node else (("routine", item) if item else None)
    return Finding(level, code, text, item or "", target)


def node_of(finding: Finding) -> str | None:
    """The id of the node a finding is about."""
    target = finding.target
    return target[1] if isinstance(target, tuple) and target[0] == "node" else None


def _reader(img: asm.Image) -> Reader:
    """The image's bytes at their addresses; past them, the byte a scan stops on."""

    def read(pc: int) -> int:
        offset = pc - img.base
        return img.data[offset] if 0 <= offset < len(img.data) else SENTINEL

    return read


def _touched(nodes: Sequence[ir.Node], out: set[int]) -> bool:
    """Whether anything in `nodes` is new; `out` collects the `id()` of the touched blocks."""
    found = False
    for node in nodes:
        if isinstance(node, ir.Insn):
            found |= node.pc is None
            continue
        inner = node.pc is None
        inner |= _touched(node.head, out)
        for arm in node.arms:
            inner |= arm.pc is None
            inner |= _touched(arm.body, out)
        if inner:
            out.add(id(node))
        found |= inner
    return found


class _Checks:
    def __init__(self, program: ir.Program) -> None:
        self.program = program
        self.out: list[Finding] = []
        self.touched: set[int] = set()
        self.bands: dict[int, range] = {}
        """The draws that reach each random that reads its parent's draw (`draw.nested`)."""
        self.reach = program.reach()
        self.tables = program.tables()
        self.headers = {header.name: header for header in program.headers()}

    def add(self, level: Level, code: str, text: str, node: str | None, item: str | None) -> None:
        self.out.append(finding_at(level, code, text, node, item))

    def run(self) -> list[Finding]:
        for script_routine in self.program.routines():
            _touched(script_routine.body, self.touched)
            self.bands |= draw.nested(script_routine.body)
        for script_routine in self.program.routines():
            self.nodes(script_routine, script_routine.body, [])
        for item in self.program.items:
            if isinstance(item, ir.Table) and len(item.slots) > ir.MAX_LIST:
                text = f"{item.name} holds {len(item.slots)} entries, and an index is a byte"
                self.add("error", "LIST_TOO_LONG", text, None, item.name)
        return self.out

    def nodes(
        self, script_routine: ir.Routine, nodes: Sequence[ir.Node], stack: list[ir.Block]
    ) -> None:
        for node in nodes:
            self.labels(script_routine, node)
            if isinstance(node, ir.Insn):
                if node.pc is None:
                    self.refs(script_routine, node)
                    self.insn(script_routine, node)
                continue
            for arm in node.arms:
                self.labels(script_routine, arm)
            self.nest(script_routine, node, stack)
            if id(node) in self.touched:
                self.block(script_routine, node)
            self.nodes(script_routine, node.head, [*stack, node])
            for arm in node.arms:
                self.nodes(script_routine, arm.body, [*stack, node])

    def labels(self, script_routine: ir.Routine, node: ir.Located) -> None:
        what = node.opcode.name if not isinstance(node, ir.Arm) else "arm"
        for name, value in node.args.items():
            if isinstance(value, ir.Sym):
                text = f"{what}: {name} is the label {value.label!r}; resolve it first"
                self.add("error", "UNRESOLVED", text, node.id, script_routine.name)

    def nest(self, script_routine: ir.Routine, block: ir.Block, stack: list[ir.Block]) -> None:
        """Nesting that new code creates: a random_shifted shares its markers with a random,
        and a repeat keeps one loop return."""
        if block.opcode.code != block.opcode.marker and block.opcode.marker == _RANDOM:
            outer = [enclosing for enclosing in stack if enclosing.opcode.marker == _RANDOM]
            code, why = "RANDOM_NESTED", "its markers are the outer block's"
        elif block.opcode.shape is Shape.REPEAT:
            outer = [enclosing for enclosing in stack if enclosing.opcode.shape is Shape.REPEAT]
            code, why = "REPEAT_NESTED", "a repeat keeps one loop return"
        else:
            return
        if outer and (block.pc is None or any(enclosing.pc is None for enclosing in outer)):
            self.add(
                "error",
                code,
                f"{block.opcode.name} inside {outer[-1].opcode.name}: {why}",
                block.id,
                script_routine.name,
            )

    def block(self, script_routine: ir.Routine, block: ir.Block) -> None:
        opcode = block.opcode
        if opcode.shape is Shape.RANDOM:
            weights = draw.weights(block)
            if weights is not None and sum(weights) != draw.DRAW:
                text = f"{opcode.name} weights add up to {sum(weights)}, not {draw.DRAW}"
                self.add("error", "RANDOM_WEIGHTS", text, block.id, script_routine.name)
            for arm in block.arms:
                if arm.pc is None and arm.args.get("weight") == 0:
                    self.add(
                        "warning",
                        "WEIGHT_ZERO",
                        f"{opcode.name}: this branch never runs",
                        arm.id,
                        script_routine.name,
                    )
            if weights is not None and id(block) in self.bands:
                self.unreachable(script_routine, block, weights, self.bands[id(block)])
        if opcode.code == walk.SHORT and block.pc is None:
            text = f"{opcode.name}: the game steps its opener onto the first case value"
            self.add("error", "SKIP_SHORT", text, block.id, script_routine.name)
        count = block.args.get("count")
        if opcode.shape is Shape.REPEAT and isinstance(count, int) and count < 1:
            self.add(
                "error", "REPEAT_COUNT", f"repeat runs {count} times", block.id, script_routine.name
            )
        if opcode.ordered:
            self.ordered(script_routine, block)

    def unreachable(
        self, script_routine: ir.Routine, block: ir.Block, weights: list[int], band: range
    ) -> None:
        """ARM_UNREACHABLE: a branch of a random that reads its parent's draw, which only the
        draws of `band` reach, and none of them takes."""
        text = (
            f"{block.opcode.name}: only draws {band.start} to {band.stop - 1} reach it, none this "
            "branch"
        )
        got = draw.spans(weights, band.start, band.stop)
        for arm, weight, span in zip(block.arms, weights, got, strict=True):
            if weight and not span:
                self.add("warning", "ARM_UNREACHABLE", text, arm.id, script_routine.name)

    def ordered(self, script_routine: ir.Routine, block: ir.Block) -> None:
        """Adjacent cases, one of them new, must ascend: the game's scan stops at the first
        case above the value. A pair of native cases is as the game has it."""
        cases = [arm for arm in block.arms if arm.sub == 1 and arm.args]
        for prev, arm in zip(cases, cases[1:], strict=False):
            previous_value, next_value = (
                next(iter(prev.args.values())),
                next(iter(arm.args.values())),
            )
            if (
                (prev.pc is None or arm.pc is None)
                and isinstance(previous_value, int)
                and isinstance(next_value, int)
            ):
                if next_value <= previous_value:
                    text = (
                        f"{block.opcode.name}: case {next_value} follows case {previous_value}; "
                        "cases must ascend"
                    )
                    self.add("error", "ORDERED", text, arm.id, script_routine.name)

    @cached_property
    def contexts(self) -> dict[str, frozenset[str]]:
        return budget.contexts(self.program)

    def insn(self, script_routine: ir.Routine, insn: ir.Insn) -> None:
        """What a new or edited instruction must not say: an `enter` gate (the game stores it in
        FREEZE_GATE's low byte), a pair with no action table, an `end` that does not belong."""
        if insn.opcode.name == "enter":
            gate, main = insn.args.get("gate"), insn.args.get("main")
            if isinstance(gate, int) and gate != 0:
                text = f"enter: gate {gate} lands in the freeze gate; natively it is 0"
                self.add("error", "GATE_NONZERO", text, insn.id, script_routine.name)
            if isinstance(main, int) and main not in (*_MAINS, *OWN_MAINS):
                text = f"enter: main {main} is outside 0..{_MAINS[-1]}"
                self.add("error", "PAIR_RANGE", text, insn.id, script_routine.name)
        elif insn.opcode.name == "end" and isinstance(kind := insn.args.get("kind"), int):
            need = budget.needs(kind)
            have = self.contexts.get(script_routine.name)
            if need is None:
                text = f"end {kind}: the game acts on no such kind"
                self.add("error", "END_KIND_CONTEXT", text, insn.id, script_routine.name)
            elif have and need not in have:
                contexts = ", ".join(sorted(have))
                text = (
                    f"end {END_KINDS[kind]} belongs to {need}; {script_routine.name} runs as "
                    f"{contexts}"
                )
                self.add("error", "END_KIND_CONTEXT", text, insn.id, script_routine.name)

    def refs(self, script_routine: ir.Routine, node: ir.Insn) -> None:
        """The list entries a new instruction names, as each header that runs it has them."""
        for header_name in self.reach.get(script_routine.name, ()):
            fields = self.headers[header_name].fields
            for ref in ir.refs(node):
                name = slot(ref.field).name
                table = fields[ref.field] if ref.field < len(fields) else None
                if isinstance(table, ir.External):
                    continue
                site = f"{node.opcode.name} {name}[{ref.index}] under {header_name}"
                if table is None or table not in self.tables:
                    self.add(
                        "error",
                        "INDEX_PAST_LIST",
                        f"{site}: no {name} list",
                        node.id,
                        script_routine.name,
                    )
                    continue
                slots = self.tables[table].slots
                if ref.index >= len(slots):
                    text = f"{site}: the list has {len(slots)} entries"
                    self.add("error", "INDEX_PAST_LIST", text, node.id, script_routine.name)
                elif slots[ref.index] is None:
                    self.add(
                        "warning",
                        "EMPTY_SLOT",
                        f"{site}: the slot is empty",
                        node.id,
                        script_routine.name,
                    )


def is_terminal(node: ir.Node, fresh: bool = True) -> bool:
    """Whether control never goes on past the node: an end or goto, or a block every way
    through which ends. `fresh` False does not count the ends and gotos that are new."""
    if isinstance(node, ir.Insn):
        return node.opcode.flow in (Flow.END, Flow.GOTO) and (fresh or node.pc is not None)
    bodies = [arm.body for arm in node.arms]
    match node.opcode.shape:
        case Shape.IF_ELSE:
            return bool(node.arms) and _ends(node.head, fresh) and _ends(bodies[0], fresh)
        case Shape.SWITCH:
            return any(arm.sub == 2 for arm in node.arms) and all(
                _ends(body, fresh) for body in bodies
            )
        case Shape.REPEAT:
            return _ends(node.head, fresh)
    return bool(bodies) and all(_ends(body, fresh) for body in bodies)


def _ends(nodes: Sequence[ir.Node], fresh: bool = True) -> bool:
    return any(is_terminal(node, fresh) for node in nodes)


def _leaks(nodes: Sequence[ir.Node], owner: ir.Located | None) -> list[ir.Located | None]:
    """Where a list can run off its end, each as the node it runs off: the last instruction, the
    block whose condition or count lets it through, the arm with nothing in it. None for a
    routine with no body."""
    if _ends(nodes):
        return []
    if not nodes:
        return [owner]
    last = nodes[-1]
    if isinstance(last, ir.Insn):
        return [last]
    out: list[ir.Located | None] = []
    shape, arms = last.opcode.shape, last.arms
    if shape is Shape.IF_ELSE:
        out += _leaks(last.head, last)
        out += _leaks(arms[0].body, arms[0]) if arms else [last]
    elif shape is Shape.REPEAT:
        out.append(last)
    else:
        for arm in arms:
            out += _leaks(arm.body, arm)
        if not arms or (shape is Shape.SWITCH and not any(arm.sub == 2 for arm in arms)):
            out.append(last)
    return out


def _tokens(nodes: Sequence[ir.Node], out: list[Token], ids: list[str]) -> None:
    """The tree flattened, with every block's end marked, ignoring ids and addresses."""
    for node in nodes:
        if isinstance(node, ir.Insn):
            out.append(("insn", node.opcode.code, tuple(sorted(node.args.items()))))
            ids.append(node.id)
            continue
        out.append(("block", node.opcode.code, tuple(sorted(node.args.items()))))
        ids.append(node.id)
        _tokens(node.head, out, ids)
        for arm in node.arms:
            out.append(("arm", arm.sub, tuple(sorted(arm.args.items()))))
            ids.append(arm.id)
            _tokens(arm.body, out, ids)
        out.append(("end",))
        ids.append(node.id)


def _text(tokens: Sequence[Token], index: int) -> str:
    """Token `index` in words."""
    match tokens[index] if index < len(tokens) else None:
        case ("insn" | "block", int(code), tuple(args)):
            return " ".join([OPCODES[code].name, *(str(value) for _, value in args)])
        case ("arm", int(sub), _):
            return f"arm {sub}"
        case ("end",):
            return "the end of a block"
    return "nothing"


def decoded(img: asm.Image, name: str) -> list[ir.Node]:
    """The tree the bytes of routine `name` decode to in an image, as `lift` reads it."""
    try:
        return routine(_reader(img), img.base + img.items[name][0])[0]
    except LiftError as error:
        raise LiftError(f"{name}: {error}") from error


def _stops(block: ir.Block, where: str) -> str:
    return f"{block.opcode.name}: the game's scan stops at a {where}"


def unread(blocks: Sequence[ir.Block]) -> str:
    """Why the game's scan gets through one of `blocks` no more, each in the one after it; empty
    when it does. Labels are not looked up."""
    alone = edit.copy(blocks[-1:])
    for node in edit.everything(alone):
        node.args = {
            name: 0 if isinstance(value, ir.Sym) else value for name, value in node.args.items()
        }
    img = asm.assemble(ir.Program(0, 0, [ir.Routine("alone", alone)]))
    found = ((one, walk.scan(_reader(img), img.nodes[one.id][0]).stop) for one in blocks)
    return next((_stops(one, stop) for one, stop in found if stop), "")


def _image(checks: _Checks, img: asm.Image) -> None:
    read = _reader(img)
    for script_routine in checks.program.routines():
        for block in (
            node
            for node in ir.walk(script_routine.body)
            if isinstance(node, ir.Block) and id(node) in checks.touched
        ):
            if block.id not in img.nodes:
                continue
            found = walk.scan(read, img.base + img.nodes[block.id][0])
            if found.stop:
                code, text = f"SKIP_{found.stop.upper()}", _stops(block, found.stop)
                checks.add("error", code, text, block.id, script_routine.name)
                continue
            want = [img.base + img.nodes[arm.id][0] for arm in block.arms] + [
                img.base + img.closes[block.id]
            ]
            if found.markers != want:
                text = (
                    f"{block.opcode.name}: the game's scan finds markers"
                    " elsewhere than the tree has"
                )
                checks.add("error", "SKIP_DISAGREES", text, block.id, script_routine.name)
        _decode(checks, img, script_routine)


def _unpadded(nodes: list[ir.Node], pads: set[int]) -> list[ir.Node]:
    """A decoded tree without the `nop`s at `pads`, which the assembler added."""
    out: list[ir.Node] = []
    for node in nodes:
        if isinstance(node, ir.Block):
            node.head = _unpadded(node.head, pads)
            for arm in node.arms:
                arm.body = _unpadded(arm.body, pads)
        if node.pc not in pads:
            out.append(node)
    return out


def _decode(checks: _Checks, img: asm.Image, script_routine: ir.Routine) -> None:
    try:
        pads = {img.base + offset for offset in img.pads.values()}
        got = _unpadded(decoded(img, script_routine.name), pads)
    except LiftError as error:
        checks.add("error", "DECODE", str(error), None, script_routine.name)
        return
    want: list[Token] = []
    ids: list[str] = []
    _tokens(script_routine.body, want, ids)
    have: list[Token] = []
    _tokens(got, have, [])
    if want != have:
        pairs = enumerate(zip(want, have, strict=False))
        first_difference = next(
            (index for index, (want_token, have_token) in pairs if want_token != have_token),
            min(len(want), len(have)),
        )
        text = (
            f"{script_routine.name} decodes to {_text(have, first_difference)}, not "
            f"{_text(want, first_difference)}"
        )
        checks.add(
            "error",
            "DECODE",
            text,
            ids[min(first_difference, len(ids) - 1)] if ids else None,
            script_routine.name,
        )


def _dead(checks: _Checks, script_routine: ir.Routine, nodes: Sequence[ir.Node]) -> None:
    """DEAD_CODE: what follows an end or goto, or a block that every way through ends, when new
    code makes it end or is what follows. Native routines have their own (a defensive `end base`
    after gotos), which stay."""
    for node in nodes:
        if isinstance(node, ir.Block):
            _dead(checks, script_routine, node.head)
            for arm in node.arms:
                _dead(checks, script_routine, arm.body)
    for index, node in enumerate(nodes[:-1]):
        if is_terminal(node) and (
            not is_terminal(node, False) or _touched(nodes[index + 1 :], set())
        ):
            text = f"{nodes[index + 1].opcode.name} follows an end or goto and never runs"
            checks.add("warning", "DEAD_CODE", text, nodes[index + 1].id, script_routine.name)
            return


def _structure(checks: _Checks) -> None:
    for script_routine in checks.program.routines():
        _dead(checks, script_routine, script_routine.body)
        if script_routine.address is not None and not _touched(script_routine.body, set()):
            continue
        for leak in _leaks(script_routine.body, None):
            text = f"{script_routine.name} can run off its end: finish it with end or goto"
            checks.add("error", "FALLS_OFF", text, leak.id if leak else None, script_routine.name)


def _runs(checks: _Checks, budget_result: budget.Budget | None) -> None:
    """OPS_PER_RUN, RESTART_LOOP and CORRELATED_DRAW, from `budget`. Nothing new, nothing to say."""
    if all(node.pc is not None for node in checks.program.nodes()):
        return
    budget_result = budget.Budget(checks.program) if budget_result is None else budget_result
    fresh = {node.id for node in checks.program.nodes() if node.pc is None}
    index = ir.Index(checks.program)
    seen: set[str | None] = set()
    for run in sorted(budget_result.new.values(), key=lambda run: -run.count):
        if run.count <= budget.WARN:
            break
        first = next((node_id for node_id in run.path if node_id in fresh), None)
        if first in seen:
            continue
        seen.add(first)
        level: Level = "error" if run.count > budget.LIMIT else "warning"
        what = "go round without yielding" if run.unbounded else f"dispatch {run.count}"
        text = f"a run from {run.entry} can {what}; the game stops a run at {budget.LIMIT}"
        item = index.routine(first).name if first else None
        checks.add(level, "OPS_PER_RUN", text, first, item)
    for restart in budget_result.restarts:
        text = "base[0] restarts with no yield" + (
            ": nothing on the path decides, so it spins to the run limit every time"
            if restart.forced
            else " when the conditions on the path hold"
        )
        checks.add(
            "error" if restart.forced else "warning", "RESTART_LOOP", text, restart.node, None
        )
    for stall in budget_result.stalls:
        text = "this branch plays no move: base[0] restarts, and the same draw takes it again"
        if stall.whole:
            text = "every branch of this random can play nothing: base[0] restarts with no yield"
        checks.add("warning", "RESTART_LOOP", text, stall.node, index.routine(stall.node).name)
    for draw_site in budget_result.draws:
        text = (
            "this random follows another draw in the run; the draw is a counter that a step adds 1"
            " to, so its branch follows the earlier draw's, steps or not"
        )
        checks.add(
            "warning", "CORRELATED_DRAW", text, draw_site.node, index.routine(draw_site.node).name
        )


class Places:
    """Where in a program new code can be."""

    def __init__(self, program: ir.Program) -> None:
        self._checks = _Checks(program)

    def refused(self, name: str, around: Sequence[ir.Block], nodes: Sequence[ir.Node]) -> str:
        """Why `nodes` cannot be in the routine `name`, in the blocks `around`, the outermost
        first; empty when they can. Labels are not looked up."""
        self._checks.out.clear()
        self._checks.touched.clear()
        _touched(nodes, self._checks.touched)
        self._checks.nodes(ir.Routine(name, list(nodes)), nodes, list(around))
        faults = (found for found in self._checks.out if found.level == "error")
        return next((found.message for found in faults if found.code != "UNRESOLVED"), "")


def check(
    program: ir.Program, img: asm.Image | None = None, runs: budget.Budget | None = None
) -> list[Finding]:
    """What is wrong with the new code of a resolved program. `img` is the program assembled,
    by default at its own base; asm refuses what it cannot encode. `runs` is `program`'s budget,
    when the caller keeps one."""
    checks = _Checks(program)
    out = checks.run()
    _structure(checks)
    if not any(finding.code == "UNRESOLVED" for finding in out):
        _image(checks, asm.assemble(program) if img is None else img)
        _runs(checks, runs)
    return out
