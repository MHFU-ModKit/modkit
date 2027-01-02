# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lua API model from LuaLS doc JSON, and its break and doc rules."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeVar

from mhfu_sim.declarations import block_fences, split_outside

from modkit_ci import lua_tool, luals, registry
from modkit_ci.findings import Finding
from modkit_ci.registry import Module, Registry

VERSION_NAME: Final = "api_version"
_FENCE: Final = re.compile(r"^```lua[ \t]*\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE)
_SPACE: Final = re.compile(r"\s+")
_STRING: Final = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'")
_NUMBER: Final = re.compile(r"\b(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?)\b")
_KEY: Final = re.compile(r"\b[A-Za-z_]\w*\s*=(?!=)")
_WORD: Final = re.compile(r"\b(?!(?:true|false|nil)\b)[A-Za-z_]\w*")
_FUN_OPEN: Final = re.compile(r"(?<![\w.])fun$")
_FUN_PARAM: Final = re.compile(r"\s*([A-Za-z_]\w*)(?=\??\s*:)")


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    optional: bool
    desc: str


@dataclass(frozen=True)
class Func:
    name: str
    params: tuple[Param, ...]
    returns: tuple[str, ...]
    desc: str
    examples: tuple[str, ...]
    file: str
    line: int


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    optional: bool
    desc: str


@dataclass(frozen=True)
class Class:
    name: str
    fields: tuple[Field, ...]
    desc: str
    file: str
    line: int


@dataclass(frozen=True)
class Const:
    name: str
    value: str
    desc: str
    file: str
    line: int


@dataclass(frozen=True)
class Alias:
    name: str
    type: str
    desc: str
    file: str
    line: int


@dataclass(frozen=True)
class LuaApi:
    funcs: tuple[Func, ...]
    consts: tuple[Const, ...]
    classes: tuple[Class, ...]
    aliases: tuple[Alias, ...] = ()


def _under(file: str, dirs: Sequence[str]) -> bool:
    return any(file == dir_ or file.startswith(dir_.rstrip("/") + "/") for dir_ in dirs)


def _view(view: str) -> tuple[str, bool]:
    """A LuaLS view split into (type, optional)."""
    optional = view.endswith("?")
    return (view[:-1] if optional else view), optional


def _prose(raw: str) -> str:
    """A raw description without its ```lua blocks (LuaLS adds some for literal types)."""
    return _FENCE.sub("", raw).strip()


def _examples(root: Path, file: str, line: int, cache: dict[str, list[str]]) -> tuple[str, ...]:
    """The examples in the doc block directly above 1-based `line` of `file`."""
    if file not in cache:
        path = root / file
        cache[file] = path.read_text(encoding="utf-8").split("\n") if path.is_file() else []
    lines = cache[file]
    top = line - 1
    while top > 0 and lines[top - 1].lstrip().startswith("---"):
        top -= 1
    return tuple(block_fences(lines[top : line - 1]))


def _param(arg: Mapping[str, Any]) -> Param:
    type_, optional = _view(str(arg.get("view", "any")))
    return Param(str(arg.get("name", "")), type_, optional, str(arg.get("rawdesc", "")))


def _slice(root: Path, file: str, node: Mapping[str, Any], cache: dict[str, list[str]]) -> str:
    """The source text a doc node spans in `file`, whitespace collapsed."""
    if file not in cache:
        path = root / file
        cache[file] = path.read_text(encoding="utf-8").split("\n") if path.is_file() else []
    lines = cache[file]
    (start_line, start_col), (end_line, end_col) = node["start"], node["finish"]
    if end_line >= len(lines):
        return str(node.get("view", ""))
    parts = [lines[row] for row in range(start_line, end_line + 1)]
    parts[-1] = parts[-1][:end_col]
    parts[0] = parts[0][start_col:] if start_line != end_line else parts[0][start_col:end_col]
    return _SPACE.sub(" ", " ".join(parts)).strip()


def _func(
    name: str,
    member: Mapping[str, Any],
    root: Path,
    cache: dict[str, list[str]],
) -> Func:
    extends = member["extends"]
    line = int(member["start"][0]) + 1
    return Func(
        name=name,
        params=tuple(_param(arg) for arg in extends.get("args", [])),
        returns=tuple(str(returned.get("view", "any")) for returned in extends.get("returns", [])),
        desc=_prose(str(member.get("rawdesc", ""))),
        examples=_examples(root, str(member["file"]), line, cache),
        file=str(member["file"]),
        line=line,
    )


def model(doc: list[dict[str, Any]], root: Path, dirs: Sequence[str]) -> LuaApi:
    """The entries of LuaLS doc JSON defined under `dirs`, sorted by (file, line)."""
    funcs: list[Func] = []
    consts: list[Const] = []
    classes: list[Class] = []
    aliases: list[Alias] = []
    cache: dict[str, list[str]] = {}
    class_names = {str(entry["name"]) for entry in doc if entry.get("type") == "type"}

    def add_member(owner: str, item: Mapping[str, Any]) -> None:
        if not _under(str(item["file"]), dirs):
            return
        kind = item["type"]
        if str(item["name"]).startswith("__"):
            return  # metamethod plumbing, not API
        if kind in ("setfield", "setmethod"):
            sep = ":" if kind == "setmethod" else "."
            name = f"{owner}{sep}{item['name']}" if owner else str(item["name"])
            if item["extends"]["type"] == "function":
                funcs.append(_func(name, item, root, cache))
            else:
                desc = _prose(str(item.get("rawdesc", "")))
                value = _slice(root, str(item["file"]), item["extends"], cache)
                consts.append(
                    Const(name, value, desc, str(item["file"]), int(item["start"][0]) + 1)
                )

    for entry in doc:
        name = str(entry.get("name", ""))
        defines = entry.get("defines", [])
        if entry.get("type") == "type":
            own = [
                define
                for define in defines
                if define["type"] == "doc.class" and _under(define["file"], dirs)
            ]
            if own:
                fields = tuple(
                    Field(
                        str(field["name"]),
                        *_view(str(field["view"])),
                        str(field.get("rawdesc", "")),
                    )
                    for field in entry.get("fields", [])
                    if field["type"] == "doc.field" and _under(str(field["file"]), dirs)
                )
                first = own[0]
                desc = _prose(str(first.get("rawdesc", "")))
                line = int(first["start"][0]) + 1
                classes.append(Class(name, fields, desc, str(first["file"]), line))
            for field in entry.get("fields", []):
                add_member(name, field)
            for define in defines:
                if define["type"] == "doc.alias" and _under(str(define["file"]), dirs):
                    text = _slice(root, str(define["file"]), define, cache)
                    aliases.append(
                        Alias(
                            name,
                            text.removeprefix(name).strip(),
                            _prose(str(entry.get("rawdesc", ""))),
                            str(define["file"]),
                            int(define["start"][0]) + 1,
                        )
                    )
        elif entry.get("type") == "variable":
            owner, _, short = name.rpartition(".")
            if owner in class_names or name in class_names:
                continue  # reached through its class
            for define in defines:
                if define["type"] in ("setglobal", "setfield", "setmethod"):
                    add_member(owner, {**define, "name": short})
    for items in (funcs, consts, classes, aliases):
        items.sort(key=lambda item: (item.file, item.line))
    return LuaApi(tuple(funcs), tuple(consts), tuple(classes), tuple(aliases))


def load(root: Path, dirs: Sequence[str]) -> LuaApi:
    """LuaLS doc of `root` through `model`."""
    with tempfile.TemporaryDirectory() as tmp:
        raw = luals.doc(root, Path(tmp) / "doc.json")
    return model(raw, root, dirs)


Item = TypeVar("Item")


def _by_name(items: Sequence[Item], key: Callable[[Item], str]) -> dict[str, Item]:
    return {key(item): item for item in items}


def _bare(name: str) -> str:
    return re.split(r"[.:]", name)[-1]


def _version(api: LuaApi) -> int | None:
    for const in api.consts:
        if _bare(const.name) == VERSION_NAME:
            try:
                return int(const.value, 0)
            except ValueError:
                return None
    return None


def _literal(value: str) -> bool:
    """True when `value` is only literals: an expression naming code can change freely."""
    bare = _KEY.sub("", _NUMBER.sub("", _STRING.sub('""', value)))
    return _WORD.search(bare) is None


def _caller_type(type_: str) -> str:
    """`type_` with its `fun(...)` parameter names blanked: callers pass by position."""
    out: list[str] = []
    in_fun: list[bool] = []  # one per open bracket: True for a `fun(` parameter list
    position = 0
    while position < len(type_):
        char = type_[position]
        if char in "({[<":
            in_fun.append(char == "(" and _FUN_OPEN.search(type_, 0, position) is not None)
        elif char in ")}]>" and in_fun:
            in_fun.pop()
        out.append(char)
        position += 1
        if char in "(," and in_fun and in_fun[-1]:
            match = _FUN_PARAM.match(type_, position)
            if match:
                out.append(type_[position : match.start(1)] + "_")
                position = match.end(1)
    return "".join(out)


def _takes(new: str, old: str) -> bool:
    """Whether a parameter of type `new` takes all that one of `old` did: the same, or a table with
    more optional fields."""
    new, old = _caller_type(new), _caller_type(old)
    if new == old or not (new.startswith("{") and old.startswith("{")):
        return new == old
    fields, known = (split_outside(table[1:-1], ",") for table in (new, old))
    more = [field for field in fields if field not in known]
    return set(known) <= set(fields) and all(":" in one and one.endswith("?") for one in more)


def _func_breaks(old: Func, new: Func) -> list[str]:
    out: list[str] = []
    out += [
        f"param {index + 1} ({param.name}) removed"
        for index, param in enumerate(old.params)
        if index >= len(new.params)
    ]
    for index, (old_param, new_param) in enumerate(zip(old.params, new.params, strict=False)):
        if not _takes(new_param.type, old_param.type):
            out.append(
                f"param {index + 1} ({old_param.name}) type {old_param.type} -> {new_param.type}"
            )
        elif old_param.optional and not new_param.optional:
            out.append(f"param {index + 1} ({old_param.name}) is now required")
    out += [
        f"required param {param.name} added"
        for param in new.params[len(old.params) :]
        if not param.optional
    ]
    if len(new.returns) < len(old.returns):
        out.append(f"return {len(new.returns) + 1} removed")
    for index, (old_return, new_return) in enumerate(zip(old.returns, new.returns, strict=False)):
        if _caller_type(old_return) != _caller_type(new_return):
            out.append(f"return {index + 1} type {old_return} -> {new_return}")
    return out


def _signature(api: LuaApi) -> dict[str, object]:
    """Every declaration reduced to what a caller depends on."""
    signature: dict[str, object] = {}
    for func in api.funcs:
        signature[func.name] = (
            [(_caller_type(param.type), param.optional) for param in func.params],
            [_caller_type(returned) for returned in func.returns],
        )
    for const in api.consts:
        keep = _bare(const.name) != VERSION_NAME and _literal(const.value)
        signature[const.name] = const.value if keep else None
    for cls in api.classes:
        signature[cls.name] = [
            (field.name, _caller_type(field.type), field.optional) for field in cls.fields
        ]
    for alias in api.aliases:
        signature[alias.name] = _caller_type(alias.type)
    return signature


def _files(api: LuaApi) -> dict[str, str]:
    """Declaration name -> the file declaring it."""
    files = {func.name: func.file for func in api.funcs}
    files |= {const.name: const.file for const in api.consts}
    files |= {cls.name: cls.file for cls in api.classes}
    files |= {alias.name: alias.file for alias in api.aliases}
    return files


def _changed_in(base: LuaApi, head: LuaApi, owns: Callable[[str], bool]) -> bool:
    """Whether a declaration whose file `owns` differs in what a caller depends on."""
    before, after = _signature(base), _signature(head)
    files = (_files(base), _files(head))
    absent = object()
    for name in before.keys() | after.keys():
        if before.get(name, absent) == after.get(name, absent):
            continue
        if any(owns(file) for found in files if (file := found.get(name))):
            return True
    return False


def _version_warning(
    module: str, base: LuaApi, head: LuaApi, owns: Callable[[str], bool]
) -> list[Finding]:
    """A warning when declarations `owns` changed while `api_version` did not rise."""
    old_version, new_version = _version(base), _version(head)
    if old_version is None or new_version is None or new_version > old_version:
        return []
    if not _changed_in(base, head, owns):
        return []
    message = f"declarations changed but {VERSION_NAME} is still {new_version}"
    return [Finding(module, "warning", message, None, None)]


def _compare(module: str, base: LuaApi, head: LuaApi) -> list[tuple[Finding, str | None]]:
    """Break and doc findings, each with the file that owns it (the base file if removed)."""
    out: list[tuple[Finding, str | None]] = []

    def add(kind: Any, message: str, item: Any = None, old: Any = None) -> None:
        file = item.file if item else None
        line = item.line if item else None
        owner = file or (old.file if old else None)
        out.append((Finding(module, kind, message, file, line), owner))

    base_funcs = _by_name(base.funcs, lambda func: func.name)
    head_funcs = _by_name(head.funcs, lambda func: func.name)
    base_consts = _by_name(base.consts, lambda const: const.name)
    head_consts = _by_name(head.consts, lambda const: const.name)
    base_classes = _by_name(base.classes, lambda cls: cls.name)
    head_classes = _by_name(head.classes, lambda cls: cls.name)
    base_aliases = _by_name(base.aliases, lambda alias: alias.name)
    head_aliases = _by_name(head.aliases, lambda alias: alias.name)

    for name, old in base_funcs.items():
        new = head_funcs.get(name)
        if new is None:
            add("break", f"function {name} removed", old=old)
            continue
        for what in _func_breaks(old, new):
            add("break", f"{name}: {what}", new)
        if len(new.examples) < len(old.examples):
            add("doc", f"{name}: example removed", new)
    for name, old_const in base_consts.items():
        new_const = head_consts.get(name)
        if new_const is None:
            add("break", f"constant {name} removed", old=old_const)
        elif (
            _bare(name) != VERSION_NAME
            and old_const.value != new_const.value
            and _literal(old_const.value)
            and _literal(new_const.value)
        ):
            add(
                "break",
                f"constant {name} changed: {old_const.value} -> {new_const.value}",
                new_const,
            )
    for name, old_class in base_classes.items():
        new_class = head_classes.get(name)
        if new_class is None:
            add("break", f"class {name} removed", old=old_class)
            continue
        new_fields = _by_name(new_class.fields, lambda field: field.name)
        for old_field in old_class.fields:
            new_field = new_fields.get(old_field.name)
            if new_field is None:
                add("break", f"{name}.{old_field.name} removed", new_class)
            elif (_caller_type(old_field.type), old_field.optional) != (
                _caller_type(new_field.type),
                new_field.optional,
            ):
                old_type = old_field.type + ("?" if old_field.optional else "")
                new_type = new_field.type + ("?" if new_field.optional else "")
                add("break", f"{name}.{old_field.name} type {old_type} -> {new_type}", new_class)
    for name, old_alias in base_aliases.items():
        new_alias = head_aliases.get(name)
        if new_alias is None:
            add("break", f"alias {name} removed", old=old_alias)
        elif _caller_type(old_alias.type) != _caller_type(new_alias.type):
            add("break", f"alias {name} type {old_alias.type} -> {new_alias.type}", new_alias)

    for name, new in head_funcs.items():
        if name not in base_funcs:
            if not new.desc:
                add("doc", f"function {name} has no description", new)
            if not new.examples:
                add("doc", f"function {name} has no example", new)
    for name, new_const in head_consts.items():
        if name not in base_consts and not new_const.desc:
            add("doc", f"constant {name} has no description", new_const)
    for name, new_class in head_classes.items():
        if name not in base_classes and not new_class.desc:
            add("doc", f"class {name} has no description", new_class)
    for name, new_alias in head_aliases.items():
        if name not in base_aliases and not new_alias.desc:
            add("doc", f"alias {name} has no description", new_alias)
    return out


def diff(module: str, base: LuaApi, head: LuaApi) -> list[Finding]:
    """Break, doc and warning findings of `head` against `base`."""
    out = [finding for finding, _ in _compare(module, base, head)]
    return out + _version_warning(module, base, head, lambda _file: True)


def _family_dirs(reg: Registry, module: Module) -> list[str] | None:
    """The lua dirs of the framework family when `module` belongs to it, else None."""
    if all(candidate.name != lua_tool.FAMILY for candidate in reg.modules):
        return None
    family = (reg.get(lua_tool.FAMILY), *reg.carried(lua_tool.FAMILY))
    if all(member.name != module.name for member in family):
        return None
    return list(dict.fromkeys(lua_dir for member in family for lua_dir in member.lua))


def check(module: Module, base_root: Path, head_root: Path) -> list[Finding]:
    """Lua breaks and doc findings of `module` between two trees.

    The framework and the modules it carries are diffed as one API: a declaration moving between
    their files is neither removed nor new, and a finding belongs to the module owning its file.
    """
    if "lua" not in module.api or not module.lua:
        return []
    family = _family_dirs(registry.load(head_root), module)
    if family is None:
        return diff(module.name, load(base_root, module.lua), load(head_root, module.lua))
    base, head = load(base_root, family), load(head_root, family)

    def owns(file: str) -> bool:
        return _under(file, module.lua)

    found = [
        finding
        for finding, file in _compare(module.name, base, head)
        if file is not None and owns(file)
    ]
    return found + _version_warning(module.name, base, head, owns)
