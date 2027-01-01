# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's changes to its combat tables (`[brain.combo]`, `[brain.cells]`) as its host's edits.

A port file names a choice and its branches by the donor's own addresses (`address`), which hold
whatever else the splice makes of the script. The splice notes them as the `origin` of the code it
writes, and here they become the ids that code has."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from mhfu.findings import Finding
from mhfu_ai_script import brainfile, combat_edit, draw, editset, ir
from mhfu_ai_script.check import finding_at
from mhfu_ai_script.combat_edit import ColumnEdit
from mhfu_ai_script.editset import EditSet

__all__ = ["address", "placed", "steps"]


def address(donor: int, pc: int | None) -> str | None:
    """What a port file calls the code at the donor's `pc`."""
    return None if pc is None else f"{donor}:{pc:08X}"


def steps(
    combos: Mapping[str, Sequence[str]], enter: Callable[[str], list[ir.Node] | None]
) -> tuple[dict[str, tuple[str, ...]], list[Finding]]:
    """The combos with each own move as the lines that `enter` it; one with a step that is no move
    is left out, and told."""
    out: dict[str, tuple[str, ...]] = {}
    found = []
    for name, lines in combos.items():
        made: list[str] = []
        for line in lines:
            nodes = enter(line)
            made += [line] if nodes is None else brainfile.code(nodes).splitlines()
        try:
            combat_edit.code(made)
        except ValueError as error:
            text = f"the combo {name!r}: {error}"
            found.append(finding_at("warning", combat_edit.GONE, text))
            continue
        out[name] = tuple(made)
    return out, found


def placed(
    host: ir.Program, edits: EditSet, columns: Mapping[str, ColumnEdit]
) -> dict[str, ColumnEdit]:
    """`columns` by the ids that `edits` give the donor's code in `host`: one for each place a
    choice was pasted to. What is not there keeps its address, and `editset.apply` tells it."""
    if not columns:
        return {}
    sites: dict[str, list[ir.Located]] = {}
    for node in editset.apply(host, edits).program.nodes():
        if node.origin:
            sites.setdefault(node.origin, []).append(node)
    out = {}
    for key, column in columns.items():
        picks = [node for node in sites.get(key, ()) if isinstance(node, ir.Block)]
        if not picks:
            out[key] = column
        for pick in picks:
            own = draw.leaves(pick)
            shares = {}
            for name, share in column.shares.items():
                arms = [node.id for node in sites.get(name, ()) if isinstance(node, ir.Arm)]
                here = [arm for arm in arms if arm in own]
                shares[next(iter(here or arms), name)] = share
            out[pick.id] = ColumnEdit(shares, column.said)
    return out
