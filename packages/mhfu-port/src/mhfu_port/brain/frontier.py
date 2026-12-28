# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A Monster Hunter Frontier species' AI script, read from the PC client and spliced into a host's.

    script = frontier.lift(frontier.find(), 80)         # Espinas: what his base_3 reaches
    translator = frontier.Translator(script, manifest.brain)
    spliced = splice.graft(host, translator)

The scripts are data in the client's `mhfo-hd.dll`, in MHFU's bytecode (`opcodes.FRONTIER`); the
moves they enter are x86 code, so every `enter` needs a `[brain.pairs]` target. `PORTABLE` lists
the ops that are carried over as they are."""

from __future__ import annotations

import os
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mhfu.memory import Image, Space
from mhfu_ai_script import disasm, edit, ir
from mhfu_ai_script import lift as lifting
from mhfu_ai_script.opcodes import FRONTIER, OPCODES, Ref, Shape, slot

from .. import manifest
from ..manifest import Move
from .splice import TOTAL, Graft, pair_in

__all__ = ["CLIENT", "PORTABLE", "Script", "Translator", "Client", "find", "lift"]

CLIENT = "mhfo-hd.dll"
HEADERS: Mapping[int, int] = {0x5D6D7357: 0x11A4BD68}
"""The script table's address by the client's link time: a `u32` per map type to a `u32` per
species, each a script header."""
PORTABLE = frozenset(
    {
        "if_enraged",
        "if_mode0",
        "if_mode2",
        "if_off_facing",
        "random",
        "rng_step2",
        "switch_range",
        "target_remembered",
    }
)
"""Ops that ask or do the same in both games and name nothing of the donor's own: no list, no
area, no script variable."""
CALLS = ("call", "call_deep")
CODE = 0x20
"""The flag of a section that holds code."""


def find(path: str | Path | None = None) -> Path:
    """The client library at `path`, or in that directory; by default from `MHFZ_DATA`."""
    path = path or os.environ.get("MHFZ_DATA")
    if not path:
        raise FileNotFoundError("no Frontier client: pass its directory or set MHFZ_DATA")
    root = Path(path).expanduser()
    file = root / CLIENT if root.is_dir() else root
    if not file.is_file():
        raise FileNotFoundError(f"{root} has no {CLIENT}")
    return file


@dataclass(frozen=True)
class Client:
    """The data of a 32-bit Windows library, at its addresses."""

    space: Space
    """The sections that hold no code."""
    window: range
    """Where they lie, what the file leaves to be zeroed included."""
    stamp: int
    """The link time."""

    @classmethod
    def from_bytes(cls, raw: bytes) -> Client:
        """ValueError when `raw` is no such library."""
        try:
            header = struct.unpack_from("<I", raw, 0x3C)[0]
            magic, count, stamp, size = struct.unpack_from("<4s2xHI8xH", raw, header)
            optional = header + 24
            base = struct.unpack_from("<I", raw, optional + 28)[0]
            rows = [
                struct.unpack_from("<8x4I12xI", raw, optional + size + 40 * index)
                for index in range(count)
            ]
        except struct.error as error:
            raise ValueError("not a Windows library") from error
        data = [row for row in rows if row[2] and not row[4] & CODE]
        if magic != b"PE\0\0" or not data:
            raise ValueError("not a Windows library")
        images = [
            Image(raw[start : start + min(length, room)], base + address)
            for room, address, length, start, _ in data
        ]
        end = max(base + address + room for room, address, *_ in data)
        return cls(Space(images), range(min(image.base for image in images), end), stamp)


@dataclass(frozen=True)
class Script:
    """What one routine of a species' script reaches, by the names `mhfu_ai_script.lift` gives a
    row's routines (`base_3`, `call_1`, `deep3_5`)."""

    species: int
    routines: Mapping[str, ir.Routine]


def _name(ref: Ref) -> str:
    return f"{slot(ref.field).name}_{ref.index}"


def lift(path: Path, species: int, entry: str = "base_3", variant: int = 0) -> Script:
    """The script of `species` (its `emNNN` number) on map type `variant`, from routine `entry`;
    ValueError when the client is another build, or what `entry` reaches does not decode."""
    client = Client.from_bytes(path.read_bytes())
    space, table = client.space, HEADERS.get(client.stamp)
    if table is None:
        raise ValueError(
            f"{path} is a build whose script table is not known (0x{client.stamp:08X})"
        )
    start = space.u32(space.u32(table + 4 * variant) + 4 * species)
    data = range(client.window.start, space.image(start).end)
    header = disasm.Header.read(space, start, client.window, data)
    read = space.reader()
    names = {
        f"{slot(source.field).name}_{source.index}": address for source, address in header.entries()
    }
    found: dict[str, ir.Routine] = {}
    todo = [entry]
    while todo:
        name = todo.pop()
        if name in found or name not in names:
            continue
        body, _ = lifting.routine(read, names[name], species, table=FRONTIER)
        found[name] = ir.Routine(name, body, b"", names[name])
        todo += [_name(ref) for node in ir.walk(body) for ref in _refs(node)]
    return Script(species, found)


def _refs(node: ir.Located) -> Sequence[Ref]:
    return () if isinstance(node, ir.Arm) else ir.refs(node)


class Translator(Graft):
    """Frontier nodes as MHFU nodes. A `call` or `call_deep` becomes one to a new routine
    `fz_<name>`, at the depth it has in the donor."""

    def __init__(
        self,
        script: Script,
        spec: manifest.Brain,
        slots: Mapping[str, int] | None = None,
        picks: Mapping[str, Move] | None = None,
        combos: Mapping[tuple[str, str], int] | None = None,
    ) -> None:
        super().__init__(spec, slots, picks, combos)
        self.script = script

    def origin(self, name: str) -> str | None:
        """`Graft.origin`: the monster and the client's address."""
        routine = self.script.routines.get(name)
        if routine is None:
            return None
        return f"Frontier em{self.script.species:03d} {name} 0x{routine.address:08X}"

    def paste(self, name: str, item: str) -> list[ir.Node]:
        """`Graft.paste`: the whole script's enters count as `entered`."""
        self.entered |= {
            pair_in(node)
            for routine in self.script.routines.values()
            for node in ir.walk(routine.body)
            if isinstance(node, ir.Insn) and node.opcode.name == "enter"
        }
        return self._body(name, item)

    def _body(self, name: str, item: str) -> list[ir.Node]:
        """The routine `name` without its `end`, which must be its last node."""
        *body, end = self.script.routines[name].body
        if not (isinstance(end, ir.Insn) and end.opcode.name == "end"):
            self.add(item, "error", "P3_UNSUPPORTED", f"{name} does not finish in an end")
        return self._nodes(body, item)

    def _nodes(self, nodes: Sequence[ir.Node], item: str) -> list[ir.Node]:
        return [new for node in nodes for new in self._node(node, item)]

    def _node(self, node: ir.Node, item: str) -> list[ir.Node]:
        name = node.opcode.name
        if isinstance(node, ir.Insn) and name == "enter":
            return self._enter(node, item)
        if isinstance(node, ir.Insn) and name in CALLS:
            return self._call(node, item)
        if name not in PORTABLE:
            self.add(item, "error", "P3_UNSUPPORTED", f"{name} is not carried over from Frontier")
            return []
        if isinstance(node, ir.Insn):
            return edit.clone([node])
        if node.opcode.shape is Shape.RANDOM:
            return self._random(node, item)
        arms = [ir.Arm(arm.sub, dict(arm.args), self._nodes(arm.body, item)) for arm in node.arms]
        head = self._nodes(node.head, item)
        return [ir.Block(OPCODES[node.opcode.code], dict(node.args), head, arms)]

    def _random(self, node: ir.Block, item: str) -> list[ir.Node]:
        weights = [int(str(arm.args["weight"])) for arm in node.arms]
        live = [arm for arm, weight in zip(node.arms, weights, strict=True) if weight]
        return self._weighted(
            [weight for weight in weights if weight],
            TOTAL,
            lambda index: self._nodes(live[index].body, item),
            item,
        )

    def _call(self, node: ir.Insn, item: str) -> list[ir.Node]:
        (ref,) = ir.refs(node)
        name = _name(ref)
        label = f"fz_{name}"
        if name not in self.script.routines:
            self.add(item, "error", "P3_UNSUPPORTED", f"{name}: the slot is empty")
            return []
        if label not in self.sources:
            self.sources[label] = name
            end = 1 if node.opcode.name == "call" else 2
            self.routines[label] = [*self._body(name, label), edit.insn("end", end)]
        return [edit.insn(node.opcode.name, *list(node.args.values())[:-1], ir.Sym(label))]
