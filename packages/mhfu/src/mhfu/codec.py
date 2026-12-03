# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Dataclasses to and from plain data (TOML tables, JSON objects) by cattrs, checked strictly.

    problems: list[str] = []
    value = decode(Build, {"prx": "none"}, "build", problems)
    data = encode(value)             # defaults left out; encode(value, defaults=True) keeps them

Stricter than cattrs' own hooks, which convert: a str, int or bool must be one (a bool is no int),
a float may be an int, a list or a table must be one, a `Literal` matches by type too, and a union
takes its first member that fits. A field's key is its name, or `metadata["key"]` where that is a
Python keyword or a builtin. Every problem goes into `problems` as `path: what`, the path in keys.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Callable, Iterator
from typing import Any, Literal, TypeVar, Union

import cattrs
from cattrs.cols import list_structure_factory, mapping_structure_factory
from cattrs.gen import make_dict_structure_fn, make_dict_unstructure_fn, override

__all__ = ["decode", "encode", "key_of"]

T = TypeVar("T")
Structure = Callable[[Any, Any], Any]
_MISFITS = (cattrs.BaseValidationError, TypeError, ValueError)
"""What structuring raises for data that does not fit."""


def key_of(field: dataclasses.Field[Any]) -> str:
    """The key `field` has in plain data."""
    return str(field.metadata.get("key", field.name))


def decode(cls: type[T], data: object, where: str, problems: list[str]) -> T | None:
    """`cls` from `data`; None, with problems recorded, if it does not fit."""
    try:
        return _STRICT.structure(data, cls)
    except _MISFITS as error:
        problems.extend(_problems(error, where))
        return None


def encode(value: object, *, defaults: bool = False) -> Any:
    """Plain data of `value`: a dataclass as a dict that leaves out what equals its default."""
    return (_STRICT if defaults else _OMIT_DEFAULTS).unstructure(value)


def _problems(error: BaseException, where: str) -> Iterator[str]:
    """One `path: what` per leaf of cattrs' error tree; its notes name fields, not keys."""
    if isinstance(error, cattrs.ClassValidationError):
        keys = _keys(error.cl)
        fields, rest = error.group_exceptions()
        for inner, field in fields:
            yield from _problems(inner, f"{where}.{keys[field.name]}")
    elif isinstance(error, cattrs.IterableValidationError):
        items, rest = error.group_exceptions()
        for inner, item in items:
            step = f"[{item.index}]" if isinstance(item.index, int) else f".{item.index}"
            yield from _problems(inner, where + step)
    else:
        yield f"{where}: {_message(error)}"
        return
    for inner in rest:
        yield from _problems(inner, where)


def _message(error: BaseException) -> str:
    if isinstance(error, KeyError):
        return "missing key"
    if isinstance(error, cattrs.ForbiddenExtraKeysError):
        return "unknown key " + ", ".join(map(repr, sorted(error.extra_fields)))
    return str(error)


def _keys(cls: type) -> dict[str, str]:
    return {field.name: key_of(field) for field in dataclasses.fields(cls)}


def _scalar(kind: type) -> Structure:
    def structure(value: Any, _hint: Any) -> Any:
        if kind is float and type(value) is int:
            return float(value)
        if isinstance(value, kind) and not (kind is int and isinstance(value, bool)):
            return value
        raise TypeError(f"expected {kind.__name__}, got {type(value).__name__} {value!r}")

    return structure


def _shaped(kind: type, label: str, inner: Structure) -> Structure:
    """`inner` behind a check that the value is a `kind`: cattrs would take any iterable."""

    def structure(value: Any, hint: Any) -> Any:
        if not isinstance(value, kind):
            raise TypeError(f"expected {label}, got {type(value).__name__}")
        return inner(value, hint)

    return structure


def _literal(hint: Any, _converter: cattrs.BaseConverter) -> Structure:
    options = typing.get_args(hint)

    def structure(value: Any, _hint: Any) -> Any:
        if any(value == option and type(value) is type(option) for option in options):
            return value
        raise ValueError(f"{value!r} is none of {', '.join(map(repr, options))}")

    return structure


def _form(hint: Any) -> str:
    if typing.get_origin(hint) is Literal:
        return " or ".join(map(repr, typing.get_args(hint)))
    return str(getattr(hint, "__name__", hint))


def _union(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    options = typing.get_args(hint)
    members = [option for option in options if option is not type(None)]

    def structure(value: Any, _hint: Any) -> Any:
        if value is None and len(members) < len(options):
            return None
        if len(members) == 1:
            return converter.structure(value, members[0])
        for member in members:
            try:
                return converter.structure(value, member)
            except _MISFITS:
                continue
        raise ValueError(f"{value!r} fits none of {', '.join(map(_form, members))}")

    return structure


def _in_order(cls: type, inner: Callable[[Any], dict[str, Any]]) -> Callable[[Any], Any]:
    """`inner` with its keys in declaration order: omitting defaults puts required ones first."""
    order = list(_keys(cls).values())

    def unstructure(value: Any) -> dict[str, Any]:
        plain = inner(value)
        return {key: plain[key] for key in order if key in plain}

    return unstructure


def _renames(cls: type) -> dict[str, Any]:
    return {name: override(rename=key) for name, key in _keys(cls).items() if key != name}


def _origin_in(*origins: object) -> Callable[[Any], bool]:
    def predicate(hint: Any) -> bool:
        return typing.get_origin(hint) in origins

    return predicate


def _list(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    return _shaped(list, "a list", list_structure_factory(hint, converter))


def _dict(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    return _shaped(dict, "a table", mapping_structure_factory(hint, converter))


def _record(cls: Any, converter: cattrs.BaseConverter) -> Structure:
    return _shaped(dict, "a table", make_dict_structure_fn(cls, converter, **_renames(cls)))


def _converter(*, omit_defaults: bool) -> cattrs.Converter:
    converter = cattrs.Converter(forbid_extra_keys=True)
    for kind in (str, int, float, bool):
        converter.register_structure_hook(kind, _scalar(kind))
    converter.register_structure_hook_factory(_origin_in(list), _list)
    converter.register_structure_hook_factory(_origin_in(dict), _dict)
    converter.register_structure_hook_factory(_origin_in(Literal), _literal)
    converter.register_structure_hook_factory(_origin_in(Union, types.UnionType), _union)
    converter.register_structure_hook_factory(dataclasses.is_dataclass, _record)

    def plain(cls: Any, inner: cattrs.BaseConverter) -> Callable[[Any], Any]:
        fields = make_dict_unstructure_fn(
            cls, inner, _cattrs_omit_if_default=omit_defaults, **_renames(cls)
        )
        return _in_order(cls, fields)

    converter.register_unstructure_hook_factory(dataclasses.is_dataclass, plain)
    return converter


_STRICT = _converter(omit_defaults=False)
_OMIT_DEFAULTS = _converter(omit_defaults=True)
