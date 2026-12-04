# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Scenario expressions: checked against the views offline, evaluated by `simpleeval`.

    context = Context(labels=frozenset({"tigrex"}), framework=True)
    Expression("dist(player, tigrex) < 1500", context).evaluate(scope)

An expression is checked before it is ever evaluated, by one function (`problems`), so a name
that is not in the table of the spec cannot be reached: no call but the named functions, no
attribute that is not a field of a view, no private name. A field that a view loses fails the
check, not the run.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from simpleeval import EvalWithCompoundTypes  # type: ignore[import-untyped]  # ships no stubs

from mhfu import addresses
from mhfu.memory import Memory
from mhfu.scenario import names
from mhfu.structs import BigMonster, EmMoves, FrameworkStatus, Game, MoveState, Player, Quest

__all__ = ["Context", "Expression", "ExpressionError", "Scope", "metric_scope", "problems"]

_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.IfExp,
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.Tuple,
    ast.List,
    ast.Call,
    ast.operator,
    ast.unaryop,
    ast.cmpop,
    ast.boolop,
    ast.expr_context,
)
_ARITY = {"dist": (2, 2), "abs": (1, 1), "min": (1, 8), "max": (1, 8)} | {
    name: (1, 1) for name in names.READ_FUNCTIONS
}
_COUNTS = {"beats": addresses.FW_THREAD.names, "events": addresses.FW_EVENT.names}


class ExpressionError(ValueError):
    """An expression that fails its check."""


@dataclass(frozen=True)
class Context:
    """What an expression may name: the monsters' labels, whether the framework is on the stick,
    and the metrics (name -> `value` for one with statistics, `number` for a plain one) of an
    `at_end` expression; None for one that may not read `metric`."""

    labels: frozenset[str] = frozenset()
    framework: bool = True
    metrics: tuple[tuple[str, str], ...] | None = None


def problems(text: str, context: Context) -> list[str]:
    """Every reason `text` is not an expression of this scenario; empty when it is one."""
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError as error:
        return [f"syntax: {error.msg}"]
    found: list[str] = []
    _walk(tree, context, found)
    return found


def _walk(node: ast.AST, context: Context, found: list[str]) -> None:
    if not isinstance(node, _NODES):
        found.append(f"{type(node).__name__} is not allowed")
    elif isinstance(node, ast.Name):
        _name(node, context, found)
    elif isinstance(node, ast.Call):
        _call(node, context, found)
    elif isinstance(node, ast.Attribute):
        _attribute(node, context, found)
    elif isinstance(node, ast.Subscript):
        _subscript(node, context, found)
    else:
        for child in ast.iter_child_nodes(node):
            _walk(child, context, found)


def _name(node: ast.Name, context: Context, found: list[str]) -> None:
    name = node.id
    if name in context.labels or name == "t":
        return
    if name in names.FRAMEWORK_VIEWS and not context.framework:
        found.append(f"{name}: there is no framework with prx = none")
    elif name == "metric" and context.metrics is None:
        found.append("metric: only an at_end check may read metrics")
    elif name not in names.VIEWS and name != "metric":
        known = ", ".join(sorted([*names.EXPRESSION_NAMES, *context.labels]))
        found.append(f"unknown name {name!r} (known: {known})")


def _call(node: ast.Call, context: Context, found: list[str]) -> None:
    function = node.func
    if not isinstance(function, ast.Name) or function.id not in names.FUNCTIONS:
        found.append(f"only {', '.join(names.FUNCTIONS)} may be called")
        return
    least, most = _ARITY[function.id]
    if node.keywords or not least <= len(node.args) <= most:
        found.append(f"{function.id} takes {least} to {most} positional arguments")
    for argument in node.args:
        _walk(argument, context, found)
    if function.id in names.READ_FUNCTIONS and node.args:
        _address(node.args[0], function.id, found)


def _address(argument: ast.expr, function: str, found: list[str]) -> None:
    if (
        isinstance(argument, ast.Constant)
        and isinstance(argument.value, str)
        and argument.value not in names.address_keys()
    ):
        found.append(f"{function}({argument.value!r}): no such key in addresses.toml")


def _chain(node: ast.expr) -> tuple[str, list[str]] | None:
    """The root name and attributes of `a.b.c`; None when the root is not a name."""
    attributes: list[str] = []
    while isinstance(node, ast.Attribute):
        attributes.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return node.id, attributes[::-1]
    return None


def _attribute(node: ast.Attribute, context: Context, found: list[str]) -> None:
    chain = _chain(node)
    if chain is None:
        found.append(f".{node.attr} of a computed value is not allowed")
        return
    root, attributes = chain
    _walk(ast.Name(id=root), context, found)
    if root == "metric":
        _metric(attributes, context, found)
    elif root in names.VIEWS or root in context.labels:
        view = names.VIEWS.get(root, names.MONSTER_VIEW)
        allowed = names.attributes(view)
        if attributes[0] not in allowed:
            found.append(f"{root}.{attributes[0]}: not a field of {view.__name__}")
        found.extend(f"{root}.{name}: private" for name in attributes[1:] if name.startswith("_"))
    else:
        found.append(f"{root}.{attributes[0]}: {root!r} has no attributes")


def _metric(attributes: list[str], context: Context, found: list[str]) -> None:
    kinds = dict(context.metrics or ())
    name = attributes[0]
    if name not in kinds:
        found.append(f"metric.{name}: no such metric (known: {', '.join(sorted(kinds))})")
    elif kinds[name] == "value":
        if len(attributes) != 2 or attributes[1] not in names.STATS:
            found.append(f"metric.{name} needs one of {', '.join(names.STATS)}")
    elif len(attributes) != 1:
        found.append(f"metric.{name} is a plain number")


def _subscript(node: ast.Subscript, context: Context, found: list[str]) -> None:
    for child in (node.value, node.slice):
        _walk(child, context, found)
    chain = _chain(node.value)
    key = node.slice
    if chain and chain[0] == "framework" and len(chain[1]) == 1 and chain[1][0] in _COUNTS:
        if isinstance(key, ast.Constant) and key.value not in _COUNTS[chain[1][0]]:
            found.append(f"framework.{chain[1][0]}[{key.value!r}]: no such name")


@dataclass
class Scope:
    """What an expression reads at one sample."""

    mem: Memory
    time: float = 0.0
    monsters: Mapping[str, BigMonster] = field(default_factory=dict)
    framework: FrameworkStatus | None = None
    metric: object = None
    moves: MoveState | None = None
    own: EmMoves | None = None

    @property
    def game(self) -> Game:
        return Game(self.mem)

    @property
    def player(self) -> Player:
        return self.game.player

    @property
    def quest(self) -> Quest:
        return self.game.quest


def metric_scope(metrics: Mapping[str, Any]) -> SimpleNamespace:
    """`metric.<name>`: a namespace of statistics for a `value` metric, the number otherwise."""
    return SimpleNamespace(
        **{
            name: SimpleNamespace(**value) if isinstance(value, Mapping) else value
            for name, value in metrics.items()
        }
    )


def _ground(where: Any) -> tuple[float, float]:
    ground = getattr(where, "ground_point", None)
    if ground is not None:
        return tuple(ground)
    x, *_, z = tuple(where)
    return float(x), float(z)


def _dist(first: Any, second: Any) -> float:
    (west, north), (east, south) = _ground(first), _ground(second)
    return math.hypot(west - east, north - south)


class Expression:
    """A checked expression; `evaluate` reads a `Scope`."""

    def __init__(self, text: str, context: Context) -> None:
        found = problems(text, context)
        if found:
            raise ExpressionError(f"{text!r}: {'; '.join(found)}")
        self.text = text
        self.context = context

    def __repr__(self) -> str:
        return f"Expression({self.text!r})"

    def evaluate(self, scope: Scope) -> Any:
        """The value at `scope`; raises what the expression raises (a gone monster, a None)."""
        evaluator = EvalWithCompoundTypes(
            functions=self._functions(scope), names=self._names(scope)
        )
        return evaluator.eval(self.text.strip())

    def _names(self, scope: Scope) -> dict[str, Any]:
        bound: dict[str, Any] = {
            "t": scope.time,
            "game": scope.game,
            "player": scope.player,
            "quest": scope.quest,
            "framework": scope.framework,
            "metric": scope.metric,
            "moves": scope.moves,
            "own": scope.own,
        }
        return bound | dict(scope.monsters)

    @staticmethod
    def _functions(scope: Scope) -> dict[str, Any]:
        def read(kind: str) -> Any:
            def read_at(where: str | int) -> Any:
                address = addresses.table().addresses[where] if isinstance(where, str) else where
                return getattr(scope.mem, kind)(int(address))

            return read_at

        return {
            "dist": _dist,
            "abs": abs,
            "min": min,
            "max": max,
        } | {kind: read(kind) for kind in names.READ_FUNCTIONS}
