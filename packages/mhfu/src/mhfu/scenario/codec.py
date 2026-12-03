# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Dataclasses to and from plain data (TOML tables, JSON objects), checked against their type
hints.

    problems: list[str] = []
    value = decode(Build, {"prx": "none"}, "build", problems)
    data = encode(value)             # defaults left out; encode(value, defaults=True) keeps them

Field types may be `bool`, `int`, `float` (an int is read as one), `str`, `Any`, a `Literal`, a
list, a dict, a dataclass or a union of these. A field's key is its name, or `metadata["key"]`
where that is a Python keyword or a builtin. Every problem found goes into `problems`, each
saying where.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Mapping
from typing import Any, Literal, TypeVar, Union, cast

__all__ = ["decode", "encode", "key_of"]

T = TypeVar("T")
_BAD = object()
"""What a conversion returns for a value that does not fit; its problem is already recorded."""


def key_of(field: dataclasses.Field[Any]) -> str:
    """The key `field` has in plain data."""
    return str(field.metadata.get("key", field.name))


def decode(cls: type[T], data: object, where: str, problems: list[str]) -> T | None:
    """`cls` from `data`; None, with problems recorded, if it does not fit."""
    value = _convert(cls, data, where, problems)
    return None if value is _BAD else value


def encode(value: object, *, defaults: bool = False) -> Any:
    """Plain data of `value`: a dataclass as a dict that leaves out what equals its default."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out: dict[str, Any] = {}
        for field in dataclasses.fields(value):
            item = getattr(value, field.name)
            if defaults or not _is_default(field, item):
                out[key_of(field)] = encode(item, defaults=defaults)
        return out
    if isinstance(value, list | tuple):
        return [encode(item, defaults=defaults) for item in value]
    if isinstance(value, Mapping):
        return {key: encode(item, defaults=defaults) for key, item in value.items()}
    return value


def _is_default(field: dataclasses.Field[Any], item: object) -> bool:
    if field.default is not dataclasses.MISSING:
        return bool(item == field.default)
    if field.default_factory is not dataclasses.MISSING:
        return bool(item == field.default_factory())
    return False


def _convert(hint: Any, value: object, where: str, problems: list[str]) -> Any:
    origin = typing.get_origin(hint)
    if hint is Any:
        return value
    if origin is Literal:
        return _literal(hint, value, where, problems)
    if origin in (Union, types.UnionType):
        return _union(typing.get_args(hint), value, where, problems)
    if origin is list:
        return _items(typing.get_args(hint)[0], value, where, problems)
    if origin is dict:
        return _table(typing.get_args(hint)[1], value, where, problems)
    if dataclasses.is_dataclass(hint):
        return _record(cast(type, hint), value, where, problems)
    return _scalar(hint, value, where, problems)


def _scalar(hint: type, value: object, where: str, problems: list[str]) -> Any:
    if hint is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, hint) and not (hint is int and isinstance(value, bool)):
        return value
    problems.append(f"{where}: expected {hint.__name__}, got {type(value).__name__} {value!r}")
    return _BAD


def _literal(hint: Any, value: object, where: str, problems: list[str]) -> Any:
    options = typing.get_args(hint)
    if any(value == option and type(value) is type(option) for option in options):
        return value
    problems.append(f"{where}: {value!r} is none of {', '.join(map(repr, options))}")
    return _BAD


def _union(options: tuple[Any, ...], value: object, where: str, problems: list[str]) -> Any:
    if value is None and type(None) in options:
        return None
    errors: list[str] = []
    for option in options:
        if option is type(None):
            continue
        attempt: list[str] = []
        result = _convert(option, value, where, attempt)
        if result is not _BAD:
            return result
        errors.extend(attempt)
    problems.append(f"{where}: {value!r} fits none of the allowed forms ({'; '.join(errors)})")
    return _BAD


def _items(hint: Any, value: object, where: str, problems: list[str]) -> Any:
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list, got {type(value).__name__}")
        return _BAD
    items = [
        _convert(hint, item, f"{where}[{index}]", problems) for index, item in enumerate(value)
    ]
    return _BAD if any(item is _BAD for item in items) else items


def _table(hint: Any, value: object, where: str, problems: list[str]) -> Any:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table, got {type(value).__name__}")
        return _BAD
    items = {key: _convert(hint, item, f"{where}.{key}", problems) for key, item in value.items()}
    return _BAD if any(item is _BAD for item in items.values()) else items


def _record(cls: type, value: object, where: str, problems: list[str]) -> Any:
    if not isinstance(value, dict):
        problems.append(f"{where}: expected a table, got {type(value).__name__}")
        return _BAD
    hints = typing.get_type_hints(cls)
    fields = {key_of(field): field for field in dataclasses.fields(cls)}
    before = len(problems)
    problems.extend(f"{where}: unknown key {key!r}" for key in value if key not in fields)
    arguments: dict[str, Any] = {}
    for key, field in fields.items():
        if key not in value:
            if (
                field.default is dataclasses.MISSING
                and field.default_factory is dataclasses.MISSING
            ):
                problems.append(f"{where}: missing key {key!r}")
            continue
        item = _convert(hints[field.name], value[key], f"{where}.{key}", problems)
        if item is not _BAD:
            arguments[field.name] = item
    return _BAD if len(problems) > before else cls(**arguments)
