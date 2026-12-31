# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The game's block scan, as it really runs: `SCRIPT_SKIP`'s steps, the recursion and the guard.

    walk.scan(read, pc)        # the markers of the block at pc, how far apart, why it stopped
    walk.swallowed(nodes)      # the openers a scan would misread, which `asm` pads with a nop

`disasm.length` is the length of an instruction, the sweep over bytes that decode cleanly. The
game steps by its own table, which differs in three places: the opener of a random, switch or
bucket is stepped together with a first case marker, a `switch_enemy_var` opener onto its first
case value, and an opcode the table has no case for steps 0, so the scan never moves on.

The scan returns the first marker of its own block with a sub-code. An opener of the same marker
it steps over and then calls itself for each stretch of that block, but takes a marker standing
right after the opener for a middle one without looking whether it opens a block. It also stops
at SENTINEL and after GUARD steps in one call.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from mhfu_ai_script import ir
from mhfu_ai_script.disasm import SENTINEL, Reader, Scan, length
from mhfu_ai_script.opcodes import CLOSE, OPCODES, Shape

__all__ = ["GUARD", "SHORT", "Scan", "scan", "step", "swallowed"]

GUARD = 1000
"""Steps of one call of the game's scan after which it gives up."""
SHORT = 0x94
"""The opcode whose opener the game steps onto its first case value."""
_SHORT_BY = 2
"""Bytes the game steps past the opener's own length: the marker without its case value."""
_WITH_MARKER = (Shape.RANDOM, Shape.SWITCH, Shape.BUCKET)
"""Shapes whose opener the game steps together with a first case marker, there or not."""
_CASE = 1
"""The sub-code of that marker."""


def step(read: Reader, pc: int) -> int:
    """Bytes the game steps from the instruction at `pc`."""
    if read(pc) not in OPCODES:
        return 0
    opcode = OPCODES[read(pc)]
    size = length(read, pc)
    if opcode.shape not in _WITH_MARKER or read(pc + 1) != 0:
        return size
    return size + (_SHORT_BY if read(pc) == SHORT else opcode.lengths[_CASE])


class _Stop(Exception):
    """A scan that does not reach a marker: the reason and the steps of the call it was in."""

    def __init__(self, reason: str, steps: int) -> None:
        super().__init__(reason)
        self.reason, self.steps = reason, steps


def _next(read: Reader, pc: int, marker: int, end: int) -> tuple[int, int]:
    """The marker the game's scan from `pc` returns and the most steps one of its calls took,
    the step onto `pc` included. The calls are kept on a list, not on Python's stack."""
    calls = [0]
    longest = 0
    after_block = False
    while True:
        here = read(pc)
        if here == SENTINEL:
            raise _Stop("sentinel", max(longest, calls[-1] + 1))
        size = step(read, pc)
        closing = here == marker and after_block and read(pc + 1) == end
        if here == marker and not after_block and read(pc + 1) != 0:
            longest = max(longest, calls.pop() + 1)
            if not calls:
                return pc, longest
            after_block = True
            continue
        if size == 0:
            raise _Stop("stall", max(longest, calls[-1] + 1))
        if closing:
            after_block = False
        elif after_block:
            # a middle marker, or what the game takes for one; then a call of its own
            if here == marker:
                pc += size
            calls.append(0)
            after_block = False
            continue
        elif here == marker:  # an opener of this marker
            after_block = True
        else:
            calls[-1] += 1
            if calls[-1] >= GUARD:
                raise _Stop("guard", calls[-1])
        pc += size


def scan(read: Reader, pc: int) -> Scan:
    """The markers of the block the instruction at `pc` opens or sits in, as the game finds
    them: from behind the opener, then from behind each marker."""
    opcode = OPCODES[read(pc)]
    end = CLOSE[opcode.shape]
    found: list[int] = []
    longest = 0
    if read(pc + 1) == 0 and opcode.shape in _WITH_MARKER and read(pc) != SHORT:
        first = pc + length(read, pc)  # the handler reads it in place
        if read(first) == opcode.marker:
            found.append(first)
            if read(first + 1) == end:
                return Scan(found, 1, None)
            pc = first
    size = step(read, pc)
    while size:
        try:
            marked, steps = _next(read, pc + size, opcode.marker, end)
        except _Stop as stop:
            return Scan(found, max(longest, stop.steps), stop.reason)
        found.append(marked)
        longest = max(longest, steps)
        if read(marked + 1) == end:
            return Scan(found, longest, None)
        pc, size = marked, step(read, marked)
    return Scan(found, longest, "stall")


def _first(block: ir.Block) -> ir.Node | None:
    """The node the game reads right after its step over `block`'s opener."""
    match block.opcode.shape:
        case Shape.ZONE:
            return None
        case Shape.IF_ELSE | Shape.REPEAT:
            body = block.head
        case _:
            body = block.arms[0].body if block.arms else []
    return body[0] if body else None


def swallowed(nodes: Sequence[ir.Node], held: frozenset[int] = frozenset()) -> Iterator[ir.Block]:
    """The blocks under `nodes` whose opener a scan takes for a middle marker: each opens the
    first stretch of a block of its own opcode, which sits inside a block of the same marker.
    `held` are the markers of the blocks around `nodes`."""
    for node in nodes:
        if not isinstance(node, ir.Block):
            continue
        marker = node.opcode.marker
        inner = _first(node)
        if marker in held and node.opcode.code == marker:
            if isinstance(inner, ir.Block) and inner.opcode.code == marker:
                yield inner
        for body in (node.head, *(arm.body for arm in node.arms)):
            yield from swallowed(body, held | {marker})
