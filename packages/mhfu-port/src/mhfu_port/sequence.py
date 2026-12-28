# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Sequences: moves that run one after another through `Move.after`.

A sequence is a chain of moves, each handing to the next. Its head is a move no other move's
`after` names; a ring of moves with no head is headed by its alphabetically first. A move that
two chains reach belongs to the first head, in the manifest's order.
"""

from __future__ import annotations

from .manifest import Manifest, ManifestError

__all__ = ["chain", "groups", "head_of", "heads", "loops", "reach", "step_name"]


def chain(port_manifest: Manifest, head: str) -> list[str]:
    """`head` and the moves it hands to in turn, up to the first repeat."""
    out: list[str] = []
    name: str | None = head
    while name is not None and name in port_manifest.moves and name not in out:
        out.append(name)
        name = port_manifest.moves[name].after
    return out


def reach(port_manifest: Manifest, name: str) -> set[str]:
    """Every move that can play once `name` does: it, the variants of a picker, and what they hand
    to."""
    out: set[str] = set()
    todo = [name]
    while todo:
        one = todo.pop()
        if one in out or one not in port_manifest.moves:
            continue
        out.add(one)
        move = port_manifest.moves[one]
        todo += [variant for _, _, variant in move.pick or ()]
        todo += [] if move.after is None else [move.after]
    return out


def loops(port_manifest: Manifest, head: str) -> bool:
    """Whether the chain from `head` ends by handing back to one of its own moves."""
    steps = chain(port_manifest, head)
    return bool(steps) and port_manifest.moves[steps[-1]].after is not None


def heads(port_manifest: Manifest) -> list[str]:
    """Each sequence's head, in the manifest's order."""
    named = {move.after for move in port_manifest.moves.values() if move.after is not None}
    out = [name for name in port_manifest.moves if name not in named]
    reached = {step for head in out for step in chain(port_manifest, head)}
    for name in sorted(
        port_manifest.moves
    ):  # what is left is rings: every move in one is named by another
        if name not in reached:
            out.append(name)
            reached.update(chain(port_manifest, name))
    order = list(port_manifest.moves)
    return sorted(out, key=order.index)


def groups(port_manifest: Manifest) -> dict[str, list[str]]:
    """Each head and the moves of its chain that no earlier head's chain has."""
    out: dict[str, list[str]] = {}
    seen: set[str] = set()
    for head in heads(port_manifest):
        out[head] = [name for name in chain(port_manifest, head) if name not in seen]
        seen.update(out[head])
    return out


def head_of(port_manifest: Manifest, name: str) -> str:
    """The head of the sequence `name` belongs to."""
    for head, steps in groups(port_manifest).items():
        if name in steps:
            return head
    raise ManifestError(f"no move {name!r}")


def step_name(port_manifest: Manifest, head: str) -> str:
    """The lowest `<head>_<k>` from k = 2 that no move has."""
    suffix = 2
    while f"{head}_{suffix}" in port_manifest.moves:
        suffix += 1
    return f"{head}_{suffix}"
