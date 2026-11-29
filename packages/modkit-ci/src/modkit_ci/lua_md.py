# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Markdown pages for the Lua reference, rendered from the API model."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from modkit_ci.api_lua import Alias, Class, Const, Func, LuaApi, Param

_SHORT: Final = 60
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")


def anchor(name: str) -> str:
    """The HTML id of a declaration: its qualified name, `:` as `.`."""
    return _UNSAFE.sub("-", name.replace(":", "."))


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _value(text: str) -> str:
    one = " ".join(text.split())
    return one if len(one) <= _SHORT else one[: _SHORT - 3] + "..."


def _type(type_: str, optional: bool) -> str:
    return type_ + ("?" if optional else "")


def _arg(param: Param) -> str:
    return f"{param.name}{'?' if param.optional else ''}: {param.type}"


def signature(func: Func) -> str:
    """The call as LuaLS shows it: `name(a: T, b?: U): R1, R2`."""
    text = f"{func.name}({', '.join(_arg(param) for param in func.params)})"
    return text + (f": {', '.join(func.returns)}" if func.returns else "")


def _func(func: Func) -> list[str]:
    out = [
        f"### `{func.name}` {{ #{anchor(func.name)} }}",
        "",
        f"```lua\n{signature(func)}\n```",
        "",
    ]
    if func.desc:
        out += [func.desc, ""]
    if func.params:
        out += ["| Parameter | Type | Description |", "| --- | --- | --- |"]
        out += [
            f"| `{param.name}` | `{_type(param.type, param.optional)}` | {_cell(param.desc)} |"
            for param in func.params
        ]
        out.append("")
    if func.returns:
        out += ["Returns: " + ", ".join(f"`{return_type}`" for return_type in func.returns), ""]
    for example in func.examples:
        out += ["Example:", "", f"```lua\n{example}\n```", ""]
    return out


def _const_row(const: Const) -> str:
    name = f'<a id="{anchor(const.name)}"></a>`{const.name}`'
    return f"| {name} | `{_cell(_value(const.value))}` | {_cell(const.desc)} |"


def _consts(items: Iterable[Const]) -> list[str]:
    rows = [_const_row(const) for const in items]
    if not rows:
        return []
    return ["## Constants", "", "| Name | Value | Description |", "| --- | --- | --- |", *rows, ""]


def _alias_row(alias: Alias) -> str:
    name = f'<a id="{anchor(alias.name)}"></a>`{alias.name}`'
    return f"| {name} | `{alias.type}` | {_cell(alias.desc)} |"


def _aliases(items: Iterable[Alias]) -> list[str]:
    rows = [_alias_row(alias) for alias in items]
    if not rows:
        return []
    return ["## Aliases", "", "| Name | Type | Description |", "| --- | --- | --- |", *rows, ""]


def _class(klass: Class) -> list[str]:
    out = [f"### `{klass.name}` {{ #{anchor(klass.name)} }}", ""]
    if klass.desc:
        out += [klass.desc, ""]
    if klass.fields:
        out += ["| Field | Type | Description |", "| --- | --- | --- |"]
        out += [
            f"| `{field.name}` | `{_type(field.type, field.optional)}` | {_cell(field.desc)} |"
            for field in klass.fields
        ]
        out.append("")
    return out


def render(api: LuaApi, title: str) -> str:
    """One Markdown page: constants, aliases, classes, then functions, each in declaration order."""
    out = [f"# {title}", ""]
    out += _consts(api.consts)
    out += _aliases(api.aliases)
    if api.classes:
        out += ["## Classes", ""]
        for klass in api.classes:
            out += _class(klass)
    if api.funcs:
        out += ["## Functions", ""]
        for func in api.funcs:
            out += _func(func)
    return "\n".join(out).rstrip("\n") + "\n"
