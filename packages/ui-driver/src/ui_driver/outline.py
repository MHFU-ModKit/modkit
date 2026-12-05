# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A `tree` result as one line per node, indented: what an agent reads. A line starts with the
target a request takes for its node, so a copied line resolves.

A node is a JSON object: `path`, `ref`, `name`, `role`, `class`, `text`, `accessible_name`,
`tip`, `state` (enabled, visible, checked, focused, value, current, read_only, range),
`geometry`, `items` (a view's count, current and first rows), `children` and, only when
true, `control`: a user addresses the node by name (no chrome, menu bar, dock tab bar, read-only
text or part of another control), so a node with `control` and no `path` is unnamed.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any

TEXT_LIMIT = 60
"""Characters of a node's text the outline shows."""


def quoted(text: str, limit: int = TEXT_LIMIT) -> str:
    """`text` on one line, cut at `limit`, in double quotes."""
    flat = " ".join(str(text).split())
    if len(flat) > limit:
        flat = flat[: limit - 3] + "..."
    return '"' + flat.replace('"', "'") + '"'


def _items(items: Mapping[str, Any]) -> str:
    count = items.get("count", 0)
    unit = items.get("unit", "rows")
    words = [f"{count} {unit}"]
    current = items.get("current")
    if current not in (None, ""):
        words.append(f"current {quoted(str(current))}")
    return ", ".join(words)


def _state(state: Mapping[str, Any]) -> list[str]:
    words = []
    if state.get("visible") is False:
        words.append("hidden")
    if state.get("enabled") is False:
        words.append("disabled")
    if "checked" in state:
        words.append("checked" if state["checked"] else "unchecked")
    if state.get("read_only"):
        words.append("read-only")
    if state.get("focused"):
        words.append("focused")
    if "value" in state and not isinstance(state["value"], bool):
        words.append(f"= {state['value']}")
    if state.get("range"):
        low, high = state["range"]
        words.append(f"({low}..{high})")
    return words


def target(node: Mapping[str, Any], shared: Collection[str] = ()) -> str:
    """What a request names the node by: its path, else (it has none, or one in `shared`) its
    ref."""
    path = node.get("path")
    return str(path if path and path not in shared else node.get("ref") or "?")


def line(node: Mapping[str, Any], shared: Collection[str] = ()) -> str:
    """One node: its `target`, `[role]`, its text, its items, its state."""
    words = [target(node, shared), f"[{node.get('role', '?')}]"]
    text = node.get("text")
    if text:
        words.append(quoted(str(text)))
    items = node.get("items")
    if items:
        words.append(_items(items))
    words += _state(node.get("state") or {})
    return " ".join(words)


def lines(
    nodes: Iterable[Mapping[str, Any]], indent: int = 0, shared: Collection[str] = ()
) -> Iterator[str]:
    """Each node and its children, two spaces deeper per level."""
    for node in nodes:
        yield "  " * indent + line(node, shared)
        yield from lines(node.get("children") or (), indent + 1, shared)


def outline(nodes: Iterable[Mapping[str, Any]]) -> str:
    """The whole tree, one line per node; a path two of its nodes share names neither."""
    nodes = list(nodes)
    counts = Counter(str(node["path"]) for node in walk(nodes) if node.get("path"))
    return "\n".join(lines(nodes, 0, {path for path, count in counts.items() if count > 1}))


def walk(nodes: Iterable[Mapping[str, Any]]) -> Iterator[Mapping[str, Any]]:
    """Every node, depth first."""
    for node in nodes:
        yield node
        yield from walk(node.get("children") or ())
