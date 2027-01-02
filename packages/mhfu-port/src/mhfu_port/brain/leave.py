# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""How a port that walks leaves an area on a host that flies: its host's script with every flight
taken out, and the donor's own way to go from stop to stop (`Graft.walk_out`) where one led to
another area.

    found = ways(port_manifest, data)           # the ways of the maps its host names areas of
    on_foot(host, edits, flight, found, walk_out)

The host names where it goes in three ways, and each takes the ways of `found` from area to area:
an area (`set_target` of an area, `target_hop`), a route of areas in turn (`route_arm`), or one the
game keeps, where the flight becomes the `call_deep` that picks an area itself.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from functools import lru_cache

from mhfu.files import Extracted
from mhfu.findings import Finding
from mhfu_ai_script import edit, ir
from mhfu_ai_script.build import lift_row
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.editset import Anchor, EditSet, Insert, ListEdit
from mhfu_ai_script.opcodes import END_CODES, Ref

from .. import p3species, ways_out
from ..data import Data
from ..hosts import Flight
from ..manifest import Manifest
from ..ways_out import NODE, Ways
from .p3 import pair_in

__all__ = ["WALK_OUT", "flights", "on_foot", "still_flies", "ways"]

WALK_OUT = "walk_out"
"""The new routine that goes to the next stop of a way out."""
AN_AREA = 3
"""`set_target`'s kind for an area it names."""
NEAR = 10
"""What the game's own scripts give `call_spot`: how near a stop is there, by its tens."""
ANY_FLOOR = 2
"""`set_lock`'s value with which the game does not call a monster back from floor it may not stand
on, where many a way out ends. With 1 it does not take note of a hunter either."""
IDLE = (0, 1)
"""Any species' pair that stands for a moment."""


def ways(port_manifest: Manifest, data: Data) -> Ways | None:
    """The port's ways out on foot, on each map its host's script names an area of; None for one
    that flies."""
    brain = port_manifest.brain
    if brain is None or brain.leaving is None:
        return None
    ball = p3species.wall(data.p3rd, brain.donor, brain.slot)
    return _ways(data.mhfu, port_manifest.port.host_species, ball[-1])


@lru_cache(maxsize=4)
def _ways(game: Extracted, species: int, wall: float) -> Ways | None:
    host = lift_row(game, species, species)
    named = {area for node in _insns(host.nodes()) if (area := _area(node)) is not None}
    areas = named.union(*(stages for _, stages in _routes(host)))
    return ways_out.find(game, species, areas, wall)


def _insns(nodes: Iterable[ir.Located]) -> Iterator[ir.Insn]:
    return (node for node in nodes if isinstance(node, ir.Insn))


def _area(node: ir.Insn) -> int | None:
    """The area a node sends the monster to."""
    names = node.opcode.name == "target_hop" or (
        node.opcode.name == "set_target" and node.args["kind"] == AN_AREA
    )
    area = node.args["section"] if names else None
    return area if isinstance(area, int) else None


def _routes(host: ir.Program) -> list[tuple[ir.Insn, tuple[int, ...]]]:
    """Every `route_arm` and the areas of its route."""
    tables, held = host.tables(), [item for item in host.items if isinstance(item, ir.Data)]
    out = []
    for node in _insns(host.nodes()):
        if node.opcode.name != "route_arm":
            continue
        ref = next(ref for ref in ir.refs(node) if ref.kind == "route")
        name = next(filter(None, (host.entry(one, ref, tables) for one in host.headers())))
        data = next(item for item in held if name in item.labels)
        count, start = node.args["count"], data.labels[name]
        assert isinstance(count, int)
        raw = data.data[start : start + 2 * count]
        out.append((node, tuple(memoryview(raw).cast("H"))))
    return out


def flights(nodes: Iterable[ir.Node], main: int) -> Iterator[ir.Insn]:
    """Every `enter` of the host's air pairs a monster on the ground comes to."""
    for node in nodes:
        if isinstance(node, ir.Insn):
            if node.opcode.name == "enter" and node.args["main"] == main:
                yield node
            continue
        if node.opcode.name != "if_mode2":
            yield from flights(node.head, main)
        for arm in node.arms:
            yield from flights(arm.body, main)


def still_flies(built: ir.Program, flight: Flight) -> list[Finding]:
    """An error for each flight left in the script of a port whose original walks."""
    return [
        finding_at(
            "error",
            "P3_FLIES",
            f"enter {node.args['main']},{node.args['sub']} flies, the original walks",
            node.id,
            routine.name,
        )
        for routine in built.routines()
        for node in flights(routine.body, flight.main)
    ]


def on_foot(
    host: ir.Program, edits: EditSet, flight: Flight, found: Ways, walk_out: Sequence[ir.Node]
) -> None:
    """The edits that take every flight out of `host`."""
    edits.routines[WALK_OUT] = [edit.insn("set_lock", ANY_FLOOR), *walk_out]
    starts = {host.entry(header, Ref("goto", 0, 0)) for header in host.headers()}
    for start in sorted(filter(None, starts)):  # a run begins here, also one that broke it off
        unlock = Insert(Anchor("into", start, 0), [edit.insn("set_lock", 0)])
        edits.inserts[edits.new_key()] = unlock
    for header in host.headers():
        edits.lists[f"{header.name}.node"] = ListEdit({NODE: WALK_OUT}, fork=True)
    for routine in host.routines():
        for unless in _resting(routine.body):
            calm = Insert(Anchor("after", unless.id), [edit.insn("set_combat", 0)])
            edits.inserts[edits.new_key()] = calm
        named = False
        for node in _insns(ir.walk(routine.body)):
            if (area := _area(node)) is not None:
                named = True
                _becomes(edits, node, "call_ret", routine=ir.Sym(_leave_for(edits, found, area)))
        for node in flights(routine.body, flight.main):
            pair = pair_in(node)
            if pair in flight.afoot:
                main, sub = flight.afoot[pair]
                _becomes(edits, node, "enter", main=main, sub=sub)
            elif pair == flight.leaves and not named:
                table, index = flight.roams
                _becomes(edits, node, "call_deep", table=table, routine=index)
            else:
                edits.node(node.id).delete = True
    for node, stages in _routes(host):
        _becomes(edits, node, "route_arm", body=ir.Sym(_round(edits, found, stages)))


def _resting(nodes: Sequence[ir.Node]) -> Iterator[ir.Block]:
    """Each test for a hunter by which the host, in a fight, gives up going to rest. Past it none is
    here, and a monster that still fights is held where it came in till one is."""
    for node in ir.walk(nodes):
        if not isinstance(node, ir.Block) or node.opcode.name != "if_combat_mode":
            continue
        for test in node.head if node.args["mode"] == 1 else ():
            if (
                isinstance(test, ir.Block)
                and test.opcode.name == "if_hunter_here"
                and not test.arms
                and any(last.opcode.name == "end" for last in _insns(test.head[-1:]))
            ):
                yield test


def _becomes(edits: EditSet, node: ir.Insn, name: str, **args: ir.Value) -> None:
    change = edits.node(node.id)
    change.opcode = None if name == node.opcode.name else name
    change.args = args


def _leave_for(edits: EditSet, found: Ways, area: int) -> str:
    """The routine that goes to `area` from wherever the monster is, made on first use; to any area
    next to it where no way leads to `area`."""
    label = f"leave_for_{area}"
    if label not in edits.routines:
        anywhere = {way.area: way.target for way in reversed(found.ways)}
        steps = [
            edit.switch(
                "switch_section",
                cases=[
                    (here, [edit.insn("call_spot", after, NEAR)])
                    for here, after in sorted(away.items())
                ],
            )
            for away in found.toward(area) or [anywhere]
        ]
        steps[-1].arms.append(ir.Arm(2, {}, [edit.insn("enter", *IDLE, 0)]))
        edits.routines[label] = [*steps, edit.insn("end", END_CODES["return_ret"])]
    return label


def _round(edits: EditSet, found: Ways, stages: Sequence[int]) -> str:
    """The routine a route of `stages` runs for each of them: on to the next, the first after the
    last and from anywhere else."""
    label = "_".join(("route", *map(str, stages)))
    if label not in edits.routines:
        turn = dict(zip(stages, (*stages[1:], stages[0]), strict=True))
        cases = [
            (here, [edit.insn("call_ret", ir.Sym(_leave_for(edits, found, after)))])
            for here, after in sorted(turn.items())
        ]
        start = [edit.insn("call_ret", ir.Sym(_leave_for(edits, found, stages[0])))]
        going = edit.switch("switch_section", cases=cases, default=start)
        edits.routines[label] = [going, edit.insn("end", END_CODES["loop_next"])]
    return label
