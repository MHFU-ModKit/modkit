# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lua API's declaration files (`*.d.lua`), read: the functions and constants each declares
on `mhfu`, merged across files, and the ```lua examples in their doc blocks.

A function is `function mhfu.name(...) end` and a constant is `mhfu.NAME = <int>`, optionally
followed by `-- C_NAME`, the C constant the value is checked against. Each needs a doc line
above it, and exactly one file declares `mhfu.api_version`. The framework registers its Lua
functions from what `parse` reads here, so a function exists in the game exactly when it is
declared.

`types` reads the typed side the simulator answers from: each function's `---@param` and
`---@return` types, the `---@class` fields and the `---@alias` names.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

FUNC = re.compile(r"^function mhfu\.([a-z_][a-z0-9_]*)\(.*\) end$")
CONST = re.compile(r"^mhfu\.(\w+) = (-?(?:0x[0-9A-Fa-f]+|\d+))(?: -- ([A-Z_][A-Z0-9_]*))?$")
VERSION = "api_version"
FENCE_OPEN = "---```lua"
FENCE_CLOSE = "---```"
SIGNATURE = re.compile(r"^function mhfu\.([a-z_][a-z0-9_]*)\(([^()]*)\) end$")
TAG = re.compile(r"^---@(param|return|class|field|alias)\s+(.*)$")
CLASS = re.compile(r"([\w.]+)(?:\s*:\s*([\w.]+))?")
NAME = re.compile(r"[A-Za-z_]\w*\Z")
OPEN, CLOSE = "([{<", ")]}>"


@dataclass(frozen=True)
class Const:
    """A constant `mhfu.NAME = <int>`; `literal` is its value as written."""

    name: str
    value: int
    literal: str
    symbol: str | None
    """The C constant the value is taken from and checked against."""


@dataclass(frozen=True)
class Api:
    """What one declaration file, or all of them merged, declares on `mhfu`."""

    version: int | None
    """`mhfu.api_version`, or None in a file that does not declare it."""
    funcs: tuple[str, ...]
    consts: tuple[Const, ...]


def parse(text: str) -> Api:
    """The functions and constants one declaration file declares on `mhfu`, in file order."""
    funcs: list[str] = []
    consts: list[Const] = []
    seen: set[str] = set()
    documented = False
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        match = FUNC.match(line) or CONST.match(line)
        if match:
            name = match[1]
            if not documented:
                raise ValueError(f"line {line_number}: mhfu.{name} has no doc line")
            if name in seen:
                raise ValueError(f"line {line_number}: mhfu.{name} declared twice")
            seen.add(name)
            if match.re is FUNC:
                funcs.append(name)
            else:
                consts.append(Const(name, int(match[2], 0), match[2], match[3]))
        if not line.startswith("---"):
            documented = False
        elif not line.startswith("---@"):
            documented = True
    version = next((const.value for const in consts if const.name == VERSION), None)
    return Api(version, tuple(funcs), tuple(consts))


def merge(apis: Sequence[Api]) -> Api:
    """The declaration files as one API, functions and constants sorted by name; a name declared
    twice, or an `api_version` declared other than once, raises ValueError."""
    seen: set[str] = set()
    for api in apis:
        for name in (*api.funcs, *(const.name for const in api.consts)):
            if name in seen:
                raise ValueError(f"mhfu.{name} is declared in two files")
            seen.add(name)
    versions = [api.version for api in apis if api.version is not None]
    if len(versions) != 1:
        raise ValueError(f"mhfu.{VERSION} is not declared")
    funcs = sorted(name for api in apis for name in api.funcs)
    consts = sorted((const for api in apis for const in api.consts), key=lambda const: const.name)
    return Api(versions[0], tuple(funcs), tuple(consts))


def block_fences(block: Sequence[str]) -> list[str]:
    """The ```lua fences of one `---` doc block (its lines, `---` kept): each fence's code."""
    found: list[str] = []
    code: list[str] | None = None
    for raw in block:
        line = raw.rstrip()
        if code is not None:
            if line == FENCE_CLOSE:
                found.append("\n".join(code))
                code = None
            else:
                code.append(line[3:])
        elif line == FENCE_OPEN:
            code = []
        elif line == FENCE_CLOSE:
            raise ValueError("a closing fence without an opening one")
    if code is not None:
        raise ValueError("an example is not closed")
    return found


def examples(text: str) -> dict[str, list[str]]:
    """The ```lua fences in the functions' doc blocks: function name -> its examples' code."""
    found: dict[str, list[str]] = {}
    block: list[str] = []
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if line.startswith("---"):
            block.append(line)
            continue
        try:
            fences = block_fences(block)
        except ValueError as error:
            raise ValueError(f"line {line_number}: {error}") from None
        if match := FUNC.match(line):
            if fences:
                found.setdefault(match[1], []).extend(fences)
        elif fences:
            raise ValueError(
                f"line {line_number}: an example above something that is not a function"
            )
        block = []
    if block_fences(block):
        raise ValueError("an example at the end of the file has no function")
    return found


@dataclass(frozen=True)
class Typed:
    """A parameter or a class field: its name, its type as written, and whether nil may stand
    in for it."""

    name: str
    type: str
    optional: bool


@dataclass(frozen=True)
class Function:
    """A function's parameters, in signature order, and its `---@return` types."""

    name: str
    params: tuple[Typed, ...]
    returns: tuple[str, ...]


@dataclass(frozen=True)
class Class:
    """A `---@class` and its `---@field`s; `parent` is the class after its `:`."""

    name: str
    parent: str | None
    fields: tuple[Typed, ...]


@dataclass(frozen=True)
class Types:
    """The typed side of one declaration file, or of all of them merged."""

    functions: Mapping[str, Function]
    classes: Mapping[str, Class]
    aliases: Mapping[str, str]

    def fields(self, name: str) -> tuple[Typed, ...]:
        """Class `name`'s fields, its parents' first; an unknown class raises KeyError."""
        chain: list[Class] = []
        while name and all(link.name != name for link in chain):
            chain.append(self.classes[name])
            name = chain[-1].parent or ""
        return tuple(field for link in reversed(chain) for field in link.fields)


def _top_level(text: str) -> Iterator[int]:
    """The positions in `text` outside brackets and quotes."""
    depth, quote = 0, ""
    for index, char in enumerate(text):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in OPEN:
            depth += 1
        elif char in CLOSE:
            depth -= 1
        elif not depth:
            yield index


def split_outside(text: str, separator: str) -> list[str]:
    """`text` cut at each `separator` outside brackets and quotes."""
    cuts = [index for index in _top_level(text) if text[index] == separator]
    starts, ends = [0, *(cut + 1 for cut in cuts)], [*cuts, len(text)]
    return [text[start:end].strip() for start, end in zip(starts, ends, strict=True)]


def split_type(text: str) -> tuple[str, str]:
    """A tag's type and the text after it: the type ends at the first space outside brackets and
    quotes that no `|` or `:` joins on."""
    text = text.strip()
    for index in _top_level(text):
        if text[index].isspace():
            before, after = text[:index].rstrip(), text[index:].lstrip()
            if not before.endswith(("|", ":")) and not after.startswith("|"):
                return before, after
    return text, ""


def alternatives(type_text: str) -> list[str]:
    """A type's alternatives: `T?` is T or nil, and a function type is one whole."""
    if type_text.startswith("fun("):
        return [type_text]
    if type_text.endswith("?"):
        return [*alternatives(type_text[:-1]), "nil"]
    return split_outside(type_text, "|")


def optional(type_text: str) -> bool:
    """Whether nil is one of the type's alternatives."""
    return "nil" in alternatives(type_text)


def fun_params(type_text: str) -> tuple[Typed, ...]:
    """The parameters of a function type, `fun(name: type, ...)`."""
    if not type_text.startswith("fun("):
        raise ValueError(f"{type_text!r} is not a function type")
    depth, end = 0, len(type_text)
    for index in range(3, len(type_text)):
        depth += (type_text[index] in OPEN) - (type_text[index] in CLOSE)
        if not depth:
            end = index
            break
    params = []
    for param in split_outside(type_text[4:end], ","):
        name, _, param_type = param.partition(":")
        if name:
            params.append(_typed(f"{name.strip()} {param_type.strip()}", type_text))
    return tuple(params)


def _typed(text: str, where: str) -> Typed:
    """`name[?] type [text]`, as `---@param` and `---@field` write it."""
    name, _, rest = text.partition(" ")
    bare = name.removesuffix("?")
    type_text = split_type(rest)[0]
    if not NAME.match(bare) or not type_text:
        raise ValueError(f"{where}: {text!r} is not `name type`")
    return Typed(bare, type_text, name.endswith("?") or optional(type_text))


def _join(known: Class | None, more: Class) -> Class:
    """A class declared again: the fields of both, the first parent given."""
    if known is None:
        return more
    return Class(known.name, known.parent or more.parent, known.fields + more.fields)


def _function(signature: re.Match[str], params: dict[str, Typed], returns: list[str]) -> Function:
    name = signature[1]
    names = [param.strip() for param in signature[2].split(",") if param.strip()]
    if unknown := sorted(set(params) - set(names)):
        raise ValueError(f"@param {unknown[0]} is not a parameter of mhfu.{name}")
    if missing := [param for param in names if param not in params]:
        raise ValueError(f"mhfu.{name} has no @param {missing[0]}")
    return Function(name, tuple(params[param] for param in names), tuple(returns))


def types(text: str) -> Types:
    """The typed side of one declaration file: each function's `---@param` and `---@return`
    types, the classes' fields (a class declared twice gets both) and the aliases."""
    functions: dict[str, Function] = {}
    classes: dict[str, Class] = {}
    aliases: dict[str, str] = {}
    params: dict[str, Typed] = {}
    returns: list[str] = []
    current = ""
    for line_number, raw in enumerate(text.splitlines(), 1):
        line, where = raw.rstrip(), f"line {line_number}"
        if tag := TAG.match(line):
            kind, rest = tag[1], tag[2]
            if kind == "param":
                typed = _typed(rest, where)
                if typed.name in params:
                    raise ValueError(f"{where}: @param {typed.name} twice")
                params[typed.name] = typed
            elif kind == "return":
                returns.append(split_type(rest)[0])
            elif kind == "alias":
                name, _, alias_type = rest.partition(" ")
                aliases[name] = split_type(alias_type)[0]
            elif kind == "class":
                declared = CLASS.match(rest)
                if not declared:
                    raise ValueError(f"{where}: {rest!r} is not a class")
                current = declared[1]
                classes[current] = _join(classes.get(current), Class(current, declared[2], ()))
            elif not current:
                raise ValueError(f"{where}: a field outside a class")
            else:
                field = Class(current, None, (_typed(rest, where),))
                classes[current] = _join(classes[current], field)
            continue
        if line.startswith("---"):
            continue
        if signature := SIGNATURE.match(line):
            try:
                functions[signature[1]] = _function(signature, params, returns)
            except ValueError as error:
                raise ValueError(f"{where}: {error}") from None
        elif FUNC.match(line):
            raise ValueError(f"{where}: parameters are names only")
        params, returns, current = {}, [], ""
    return Types(functions, classes, aliases)


def merge_types(parts: Sequence[Types]) -> Types:
    """The files' typed sides as one; a class declared in several files gets all their fields,
    and a function or alias declared in two raises ValueError."""
    functions: dict[str, Function] = {}
    classes: dict[str, Class] = {}
    aliases: dict[str, str] = {}
    for part in parts:
        for name in [*part.functions, *part.aliases]:
            if name in functions or name in aliases:
                raise ValueError(f"{name} is declared in two files")
        functions.update(part.functions)
        aliases.update(part.aliases)
        for name, declared in part.classes.items():
            classes[name] = _join(classes.get(name), declared)
    return Types(functions, classes, aliases)
