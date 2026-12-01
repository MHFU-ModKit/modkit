# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lua API's declaration files (`*.d.lua`), read: the functions and constants each declares
on `mhfu`, merged across files, and the ```lua examples in their doc blocks.

A function is `function mhfu.name(...) end` and a constant is `mhfu.NAME = <int>`, optionally
followed by `-- C_NAME`, the C constant the value is checked against. Each needs a doc line
above it, and exactly one file declares `mhfu.api_version`. The framework registers its Lua
functions from what `parse` reads here, so a function exists in the game exactly when it is
declared.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

FUNC = re.compile(r"^function mhfu\.([a-z_][a-z0-9_]*)\(.*\) end$")
CONST = re.compile(r"^mhfu\.(\w+) = (-?(?:0x[0-9A-Fa-f]+|\d+))(?: -- ([A-Z_][A-Z0-9_]*))?$")
VERSION = "api_version"
FENCE_OPEN = "---```lua"
FENCE_CLOSE = "---```"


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
