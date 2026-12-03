# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Dataclasses to and from plain data (TOML tables, JSON objects) by cattrs, checked strictly.

    problems: list[str] = []
    value = decode(Build, {"prx": "none"}, "build", problems)
    data = encode(value)             # defaults left out; encode(value, defaults=True) keeps them

Stricter than cattrs' own hooks, which convert: a str, int or bool must be one (a bool is no int),
a float may be an int, a list or a table must be one, a `Literal` matches by type too, and a union
takes its first member that fits. A field's key is its name, or `metadata["key"]` where that is a
Python keyword or a builtin; `metadata["stored"] = False` keeps a field out of the data both ways.
A tuple is a list of its length (`tuple[int, int]`) or of any (`tuple[str, ...]`) in the data. Every
problem goes into `problems` as `path: what`, the path in keys.

`decode` and `encode` are the default `Codec`. A format that needs more makes its own, with a
`read` hook per dataclass that turns the data into the plain shape before it is checked (a
shorthand), and a `write` hook that turns the encoded table into the file's shape.
"""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from collections.abc import Callable, Iterator, Mapping
from typing import Any, Literal, TypeVar, Union

import cattrs
from cattrs.cols import list_structure_factory, mapping_structure_factory
from cattrs.errors import IterableValidationNote
from cattrs.gen import make_dict_structure_fn, make_dict_unstructure_fn, override

__all__ = ["Codec", "decode", "encode", "from_json", "key_of", "keyed", "to_json"]

T = TypeVar("T")
Structure = Callable[[Any, Any], Any]
Table = dict[str, Any]
Read = Callable[[Any], Any]
Write = Callable[[Table], Table]
_MISFITS = (cattrs.BaseValidationError, TypeError, ValueError)
"""What structuring raises for data that does not fit."""


def keyed(key: str) -> dict[str, str]:
    """Field metadata: the key the field has in plain data."""
    return {"key": key}


def key_of(field: dataclasses.Field[Any]) -> str:
    """The key `field` has in plain data."""
    return str(field.metadata.get("key", field.name))


class Codec:
    """Strict plain-data conversion for dataclasses, with per-dataclass `read` and `write` hooks."""

    def __init__(
        self, *, read: Mapping[type, Read] | None = None, write: Mapping[type, Write] | None = None
    ) -> None:
        self._strict = _converter(False, read or {}, write or {})
        self._omit_defaults = _converter(True, read or {}, write or {})

    def decode(self, cls: type[T], data: object, where: str, problems: list[str]) -> T | None:
        """`cls` from `data`; None, with problems recorded, if it does not fit."""
        try:
            return self._strict.structure(data, cls)
        except _MISFITS as error:
            problems.extend(_problems(error, where))
            return None

    def encode(self, value: object, *, defaults: bool = False) -> Any:
        """Plain data of `value`: a dataclass as a dict that leaves out what equals its default."""
        return (self._strict if defaults else self._omit_defaults).unstructure(value)


def _under(where: str, key: str) -> str:
    return f"{where}.{key}" if where else key


def _problems(error: BaseException, where: str) -> Iterator[str]:
    """One `path: what` per leaf of cattrs' error tree; its notes name fields, not keys."""
    if isinstance(error, cattrs.ClassValidationError):
        keys = _keys(error.cl)
        fields, rest = error.group_exceptions()
        for inner, field in fields:
            yield from _problems(inner, _under(where, keys[field.name]))
    elif isinstance(error, cattrs.IterableValidationError):
        items, rest = error.group_exceptions()
        for inner, item in items:
            if isinstance(item.index, int):
                yield from _problems(inner, f"{where}[{item.index}]")
            else:
                yield from _problems(inner, _under(where, item.index))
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


def _stored(cls: type) -> list[dataclasses.Field[Any]]:
    return [field for field in dataclasses.fields(cls) if field.metadata.get("stored", True)]


def _keys(cls: type) -> dict[str, str]:
    return {field.name: key_of(field) for field in _stored(cls)}


def _scalar(kind: type) -> Structure:
    def structure(value: Any, _hint: Any) -> Any:
        if kind is float and type(value) is int:
            return float(value)
        if isinstance(value, kind) and not (kind is int and isinstance(value, bool)):
            return value
        raise TypeError(f"expected {kind.__name__}, got {type(value).__name__} {value!r}")

    return structure


def _shaped(kind: type | tuple[type, ...], label: str, inner: Structure) -> Structure:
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
    return str(hint if typing.get_args(hint) else getattr(hint, "__name__", hint))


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


def _in_order(
    cls: type, inner: Callable[[Any], Table], write: Write | None
) -> Callable[[Any], Any]:
    """`inner` with its keys in declaration order (omitting defaults puts required ones first),
    then through the `write` hook."""
    order = list(_keys(cls).values())

    def unstructure(value: Any) -> Table:
        plain = inner(value)
        ordered = {key: plain[key] for key in order if key in plain}
        return write(ordered) if write else ordered

    return unstructure


def _overrides(cls: type) -> dict[str, Any]:
    kept = _keys(cls)
    return {
        field.name: override(omit=True)
        if field.name not in kept
        else override(rename=kept[field.name])
        for field in dataclasses.fields(cls)
        if field.name not in kept or kept[field.name] != field.name
    }


def _origin_in(*origins: object) -> Callable[[Any], bool]:
    def predicate(hint: Any) -> bool:
        return typing.get_origin(hint) in origins

    return predicate


def _is_tuple(hint: Any) -> bool:
    return bool(hint is tuple or typing.get_origin(hint) is tuple)


def _list(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    return _shaped(list, "a list", list_structure_factory(hint, converter))


def _dict(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    return _shaped(dict, "a table", mapping_structure_factory(hint, converter))


def _items(hint: Any, converter: cattrs.BaseConverter) -> Structure:
    """A tuple from a list: of one length by position, or of any length by one type."""
    args = typing.get_args(hint)
    if len(args) == 2 and args[1] is Ellipsis:
        many = list_structure_factory(list[args[0]], converter)  # type: ignore[valid-type]
        return _shaped((list, tuple), "a list", lambda value, kind: tuple(many(value, kind)))

    def structure(value: Any, _hint: Any) -> tuple[Any, ...]:
        if not isinstance(value, (list, tuple)):
            raise TypeError(f"expected a list, got {type(value).__name__}")
        if len(value) != len(args):
            raise ValueError(f"expected {len(args)} values, got {value!r}")
        items: list[Any] = []
        errors: list[Exception] = []
        for index, (kind, item) in enumerate(zip(args, value, strict=True)):
            try:
                items.append(converter.structure(item, kind))
            except _MISFITS as error:
                note = IterableValidationNote(f"Structuring {hint} @ index {index}", index, kind)
                error.__notes__ = [*getattr(error, "__notes__", []), note]
                errors.append(error)
        if errors:
            raise cattrs.IterableValidationError(f"While structuring {hint!r}", errors, hint)
        return tuple(items)

    return structure


def _record(read: Mapping[type, Read]) -> Callable[[Any, cattrs.BaseConverter], Structure]:
    def factory(cls: Any, converter: cattrs.BaseConverter) -> Structure:
        inner = _shaped(dict, "a table", make_dict_structure_fn(cls, converter, **_overrides(cls)))
        prepare = read.get(cls)
        return (lambda value, hint: inner(prepare(value), hint)) if prepare else inner

    return factory


def _converter(
    omit_defaults: bool, read: Mapping[type, Read], write: Mapping[type, Write]
) -> cattrs.Converter:
    converter = cattrs.Converter(forbid_extra_keys=True)
    for kind in (str, int, float, bool):
        converter.register_structure_hook(kind, _scalar(kind))
    converter.register_structure_hook_factory(_origin_in(list), _list)
    converter.register_structure_hook_factory(_is_tuple, _items)
    converter.register_structure_hook_factory(_origin_in(dict), _dict)
    converter.register_structure_hook_factory(_origin_in(Literal), _literal)
    converter.register_structure_hook_factory(_origin_in(Union, types.UnionType), _union)
    converter.register_structure_hook_factory(dataclasses.is_dataclass, _record(read))

    def plain(cls: Any, inner: cattrs.BaseConverter) -> Callable[[Any], Any]:
        fields = make_dict_unstructure_fn(
            cls, inner, _cattrs_omit_if_default=omit_defaults, **_overrides(cls)
        )
        return _in_order(cls, fields, write.get(cls))

    converter.register_unstructure_hook_factory(dataclasses.is_dataclass, plain)
    converter.register_unstructure_hook_func(
        _is_tuple,
        lambda value: [converter.unstructure(item) for item in value],
    )
    return converter


_DEFAULT = Codec()


def decode(cls: type[T], data: object, where: str, problems: list[str]) -> T | None:
    """`cls` from `data`; None, with problems recorded, if it does not fit."""
    return _DEFAULT.decode(cls, data, where, problems)


def encode(value: object, *, defaults: bool = False) -> Any:
    """Plain data of `value`: a dataclass as a dict that leaves out what equals its default."""
    return _DEFAULT.encode(value, defaults=defaults)


def to_json(value: object) -> str:
    """The JSON text of `value` (`encode` with every field): two-space indent, a final newline."""
    return json.dumps(encode(value, defaults=True), indent=2) + "\n"


def from_json(cls: type[T], text: str, where: str, problems: list[str]) -> T | None:
    """`cls` from JSON `text`; None, with problems recorded, if it is no JSON or does not fit."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        problems.append(f"{where}: not JSON: {error}")
        return None
    return decode(cls, data, where, problems)
