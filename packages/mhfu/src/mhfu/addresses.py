# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Game addresses and struct offsets for MHFU EU, read from addresses.toml.

    from mhfu import addresses
    addresses.SCREEN_STATE        # an int that also has .name, .type and .doc
    addresses.ENTITY.HP           # the offset of a struct field, the same kind of int
    addresses.ENTITY_REGISTRY.count   # 21: the n of a `type[n]` entry, else None
    addresses.MONSTER_EVENT_KIND.names  # an enum's names, numbered from 1 in C and Lua
    addresses.FREE_ROAM_SCENES    # a set of addresses, a frozenset
    addresses.OWN_MOVE_MAIN       # a constant: a number C, Lua and Python agree on, no address

A struct's `size` may be "auto" and a field's `offset` "next": the file then says the layout the
way C lays it out (each field aligned to its type, the size rounded to the largest alignment), and
an array's `[n]` may name a `[const]`, or an `[enum]` for one entry per name, so a table's
capacity is one number.

The C header, the Lua table and the C data lua_host builds mhfu.addr from are generated from
the same file:

    mhfu addresses c -o addresses.gen.h
    mhfu addresses lua -o addresses.gen.lua
    mhfu addresses c-table -o addresses_table.gen.inc
"""

from __future__ import annotations

import functools
import re
import tomllib
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from struct import calcsize
from typing import Any

__all__ = [
    "Address",
    "BASE_TYPE_FORMATS",
    "Field",
    "GAME_ID",
    "RAM",
    "REGION",
    "RENDER",
    "Struct",
    "Table",
    "load",
    "parse",
    "render_c",
    "render_c_table",
    "render_lua",
    "table",
]

GAME_ID = "ULES01213"
REGION = "eu"
RAM = range(0x0800_0000, 0x0C00_0000)  # noaddr: user RAM and the extra-RAM window

_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")
_LOWER = re.compile(r"[a-z][a-z0-9_]*\Z")
BASE_TYPE_FORMATS = {
    "u8": "B",
    "s8": "b",
    "u16": "H",
    "s16": "h",
    "u32": "I",
    "s32": "i",
    "f32": "f",
    "vec3": "3f",
    "ptr": "I",
    "vtable": "I",
    "fn": "I",
    "code": "I",
    "bytes": "B",
}
"""Each base type of addresses.toml as the `struct` format of one element (little endian)."""
_BASE_TYPES = frozenset(BASE_TYPE_FORMATS)
# a base type or a struct name, optionally [n] of them, n a number or a [const]'s name
_TYPE = re.compile(r"(\w+)(?:\[([1-9][0-9]*|[A-Z][A-Z0-9_]*)\])?\Z")
# the bytes of a base type that a field can have; its alignment is its size, a vec3's 4
_SIZES = {
    name: calcsize("<" + element) for name, element in BASE_TYPE_FORMATS.items() if name != "bytes"
}
AUTO, NEXT = "auto", "next"


class _Named(int):
    name: str
    type: str
    doc: str

    def __new__(cls, value: int, name: str, type: str, doc: str) -> _Named:
        self = super().__new__(cls, value)
        self.name, self.type, self.doc = name, type, doc
        return self

    __str__ = int.__repr__

    @property
    def count(self) -> int | None:
        """The n of a `type[n]` entry; None for a single value."""
        match = _TYPE.match(self.type)
        return int(match[2]) if match and match[2] and match[2].isdigit() else None


class Address(_Named):
    """An absolute game address."""

    tools: bool = False
    """Lua does not get it: a name in `mhfu.addr` costs the framework's image."""

    def __repr__(self) -> str:
        return f"<{self.name} 0x{int(self):08X} {self.type}>"


class Field(_Named):
    """A field's offset from the base of its struct."""

    def __repr__(self) -> str:
        return f"<{self.name} +0x{int(self):X} {self.type}>"


@dataclass(frozen=True)
class Struct:
    """A struct layout; its fields are attributes."""

    name: str
    doc: str
    fields: dict[str, Field]
    size: int | None = None
    stride: int | None = None
    tools: bool = False
    """As an address's."""

    @property
    def step(self) -> int:
        """Bytes from one of these to the next in a table: `stride`, else `size`."""
        step = self.stride or self.size
        if step is None:
            raise TypeError(f"struct {self.name} has no size or stride in addresses.toml")
        return step

    def __getattr__(self, name: str) -> Field:
        fields: dict[str, Field] = self.__dict__.get("fields", {})
        if name in fields:
            return fields[name]
        raise AttributeError(f"struct {self.__dict__.get('name')} has no field {name}")

    def __dir__(self) -> list[str]:
        return [*super().__dir__(), *self.fields]


@dataclass(frozen=True)
class Enum:
    """Names numbered from 1 (`[enum.X] names`): MHFU_X_<NAME> in C, a list in Lua."""

    name: str
    doc: str
    names: tuple[str, ...]

    def number(self, name: str) -> int:
        return self.names.index(name) + 1


class Const(_Named):
    """A number the game does not hold that C, Lua and Python must agree on (`[const]`)."""

    def __repr__(self) -> str:
        return f"<{self.name} {int(self)}>"


class AddressSet(frozenset[Address]):
    """Addresses named together (`[set]`); `members` keeps the file's order."""

    name: str
    doc: str
    members: tuple[Address, ...]

    def __new__(cls, members: tuple[Address, ...], name: str, doc: str) -> AddressSet:
        self = super().__new__(cls, members)
        self.name, self.doc, self.members = name, doc, members
        return self


@dataclass(frozen=True)
class Table:
    addresses: dict[str, Address]
    structs: dict[str, Struct]
    enums: dict[str, Enum] = field(default_factory=dict)
    sets: dict[str, AddressSet] = field(default_factory=dict)
    consts: dict[str, Const] = field(default_factory=dict)

    @property
    def in_game(self) -> list[Address]:
        """The addresses Lua gets: all but the `tools` ones. C gets those too."""
        return [address for address in self.addresses.values() if not address.tools]

    @property
    def structs_in_game(self) -> list[Struct]:
        """The structs Lua gets, as `in_game`."""
        return [struct for struct in self.structs.values() if not struct.tools]


def load(path: Path | None = None) -> Table:
    """Read and check a table; the packaged addresses.toml by default."""
    source = Path(path) if path else files(__package__).joinpath("addresses.toml")
    return parse(tomllib.loads(source.read_text(encoding="utf-8")))


@functools.cache
def table() -> Table:
    """The packaged table, read once."""
    return load()


def _tools(where: str, entry: Any, problems: list[str]) -> tuple[Any, bool]:
    """An entry without its `tools`, and that."""
    if not isinstance(entry, dict) or "tools" not in entry:
        return entry, False
    if entry["tools"] is not True:
        problems.append(f"{where}: tools is true or left out")
    return {key: value for key, value in entry.items() if key != "tools"}, True


def parse(data: dict[str, Any]) -> Table:
    """Build a table from parsed TOML; raises ValueError listing every problem."""
    problems: list[str] = []
    unknown = set(data) - {"address", "struct", "enum", "set", "const"}
    if unknown:
        problems.append(f"unknown top-level tables: {sorted(unknown)}")

    consts: dict[str, Const] = {}
    for name, entry in data.get("const", {}).items():
        where = f"const.{name}"
        if not _NAME.match(name):
            problems.append(f"{where}: names are UPPER_SNAKE_CASE")
        if not isinstance(entry, dict) or set(entry) != {"value", "doc"}:
            problems.append(f"{where}: expects exactly value and doc")
            continue
        value = entry["value"]
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 0xFFFF_FFFF:
            problems.append(f"{where}: value is an integer from 0 to 0xFFFFFFFF")
        elif _doc_ok(where, entry["doc"], problems):
            consts[name] = Const(value, name, "u32", entry["doc"])

    enums: dict[str, Enum] = {}
    for name, entry in data.get("enum", {}).items():
        where = f"enum.{name}"
        if not _NAME.match(name):
            problems.append(f"{where}: names are UPPER_SNAKE_CASE")
        if not isinstance(entry, dict) or set(entry) != {"names", "doc"}:
            problems.append(f"{where}: expects exactly names and doc")
            continue
        names = entry["names"]
        if (
            not isinstance(names, list)
            or not names
            or not all(isinstance(name, str) and _LOWER.match(name) for name in names)
            or len(set(names)) != len(names)
        ):
            problems.append(f"{where}: names are distinct lower_snake_case strings")
            continue
        if _doc_ok(where, entry["doc"], problems):
            enums[name] = Enum(name, entry["doc"], tuple(names))

    capacities = {name: int(const) for name, const in consts.items()}
    capacities |= {name: len(enum.names) for name, enum in enums.items()}

    addresses: dict[str, Address] = {}
    by_value: dict[int, str] = {}
    for name, entry in data.get("address", {}).items():
        where = f"address.{name}"
        entry, tools = _tools(where, entry, problems)
        if _entry_ok(where, name, entry, "eu", problems):
            value = entry["eu"]
            if value not in RAM and value != RAM.stop:  # the window's end bound may be named
                problems.append(f"{where}: 0x{value:X} is outside 0x{RAM.start:X}-0x{RAM.stop:X}")
            elif value in by_value:
                problems.append(f"{where}: 0x{value:08X} is already {by_value[value]}")
            by_value.setdefault(value, name)
            type_ = _counted(where, entry["type"], capacities, problems)
            addresses[name] = Address(value, name, type_, entry["doc"])
            addresses[name].tools = tools

    tool_structs: set[str] = set()
    raw: dict[str, dict[str, Any]] = {}
    raw_fields: dict[str, dict[str, dict[str, Any]]] = {}
    for name, entry in data.get("struct", {}).items():
        where = f"struct.{name}"
        if not _NAME.match(name):
            problems.append(f"{where}: names are UPPER_SNAKE_CASE")
        entry, for_tools = _tools(where, entry, problems)
        if not isinstance(entry, dict) or set(entry) - {"doc", "size", "stride", "fields"}:
            problems.append(f"{where}: expects doc, fields and an optional size or stride")
            continue
        size, stride = entry.get("size"), entry.get("stride")
        if size is not None and size != AUTO and (not isinstance(size, int) or size <= 0):
            problems.append(f'{where}: size must be a positive integer or "{AUTO}"')
            entry = {**entry, "size": None}
        if stride is not None and (not isinstance(stride, int) or stride <= 0):
            problems.append(f"{where}: stride must be a positive integer")
            entry = {**entry, "stride": None}
        _doc_ok(where, entry.get("doc"), problems)
        raw[name] = entry
        if for_tools:
            tool_structs.add(name)
        raw_fields[name] = {}
        for fname, fentry in entry.get("fields", {}).items():
            fwhere = f"{where}.{fname}"
            if _entry_ok(fwhere, fname, fentry, "offset", problems, NEXT):
                type_ = _counted(fwhere, fentry["type"], capacities, problems)
                raw_fields[name][fname] = {**fentry, "type": type_}

    layout = _Layout(raw, raw_fields, problems)
    structs: dict[str, Struct] = {}
    for name, entry in raw.items():
        where = f"struct.{name}"
        size, _, offsets = layout.layout_of(name)
        fields: dict[str, Field] = {}
        by_offset: dict[int, str] = {}
        for fname, fentry in raw_fields[name].items():
            fwhere = f"{where}.{fname}"
            offset = offsets.get(fname)
            if offset is None:
                continue
            if offset < 0 or (size is not None and offset >= size):
                problems.append(f"{fwhere}: offset 0x{offset:X} is outside the struct")
            elif offset in by_offset:
                problems.append(f"{fwhere}: +0x{offset:X} is already {by_offset[offset]}")
            by_offset.setdefault(offset, fname)
            fields[fname] = Field(offset, fname, fentry["type"], fentry["doc"])
        if not fields:
            problems.append(f"{where}: has no fields")
        structs[name] = Struct(
            name, entry.get("doc", ""), fields, size, entry.get("stride"), name in tool_structs
        )

    typed: list[tuple[str, _Named]] = [
        (f"address.{name}", address) for name, address in addresses.items()
    ]
    typed += [
        (f"struct.{struct.name}.{field_name}", struct_field)
        for struct in structs.values()
        for field_name, struct_field in struct.fields.items()
    ]
    for where, named in typed:
        match = _TYPE.match(named.type)
        if match and match[1] not in _BASE_TYPES and match[1] not in structs:
            problems.append(f"{where}: unknown type {named.type!r}")

    sets: dict[str, AddressSet] = {}
    for name, entry in data.get("set", {}).items():
        where = f"set.{name}"
        if not _NAME.match(name):
            problems.append(f"{where}: names are UPPER_SNAKE_CASE")
        if not isinstance(entry, dict) or set(entry) != {"of", "doc"}:
            problems.append(f"{where}: expects exactly of and doc")
            continue
        member_names = entry["of"]
        if (
            not isinstance(member_names, list)
            or not member_names
            or not all(isinstance(member, str) for member in member_names)
            or len(set(member_names)) != len(member_names)
        ):
            problems.append(f"{where}: of is a list of distinct address names")
            continue
        missing = [
            member for member in member_names if member not in addresses or addresses[member].tools
        ]
        if missing:
            problems.append(f"{where}: {', '.join(missing)} is not an address")
        elif _doc_ok(where, entry["doc"], problems):
            sets[name] = AddressSet(
                tuple(addresses[member] for member in member_names), name, entry["doc"]
            )

    # every generated name (Python and Lua namespace, C macro) must be unique
    for name in addresses.keys() & structs.keys():
        problems.append(f"{name}: is both an address and a struct")
    for name in enums.keys() & (addresses.keys() | structs.keys()):
        problems.append(f"{name}: is an enum and an address or struct")
    for name in sets.keys() & (addresses.keys() | structs.keys() | enums.keys()):
        problems.append(f"{name}: is a set and an address, struct or enum")
    for name in consts.keys() & (addresses.keys() | structs.keys() | enums.keys() | sets.keys()):
        problems.append(f"{name}: is a const and an address, struct, enum or set")
    macros: dict[str, str] = {}
    members = [(f"address.{name}", name) for name in addresses]
    members += [
        (f"address.{name}_COUNT", f"{name}_COUNT")
        for name, address in addresses.items()
        if address.count
    ]
    for struct in structs.values():
        names = [
            *struct.fields,
            *(["SIZE"] if struct.size else []),
            *(["STRIDE"] if struct.stride else []),
        ]
        names += [
            f"{field_name}_COUNT"
            for field_name, struct_field in struct.fields.items()
            if struct_field.count
        ]
        members += [
            (f"struct.{struct.name}.{field_name}", f"{struct.name}_{field_name}")
            for field_name in names
        ]
    for enum in enums.values():
        names = [*(member_name.upper() for member_name in enum.names), "COUNT", "NAMES"]
        members += [
            (f"enum.{enum.name}.{member_name}", f"{enum.name}_{member_name}")
            for member_name in names
        ]
    members += [
        (f"set.{set_name}{suffix}", f"{set_name}{suffix}")
        for set_name in sets
        for suffix in ("", "_COUNT")
    ]
    members += [(f"const.{const_name}", const_name) for const_name in consts]
    for where, macro in members:
        if macro in macros:
            problems.append(f"{where}: MHFU_{macro} clashes with {macros[macro]}")
        macros.setdefault(macro, where)

    if problems:
        raise ValueError("addresses.toml:\n  " + "\n  ".join(problems))
    return Table(addresses, structs, enums, sets, consts)


def _entry_ok(
    where: str, name: str, entry: Any, key: str, problems: list[str], word: str | None = None
) -> bool:
    if not _NAME.match(name):
        problems.append(f"{where}: names are UPPER_SNAKE_CASE")
    if not isinstance(entry, dict) or set(entry) != {key, "type", "doc"}:
        problems.append(f"{where}: expects exactly {key}, type and doc")
        return False
    if not isinstance(entry[key], int) and entry[key] != word:
        problems.append(f"{where}: {key} must be an integer" + (f' or "{word}"' if word else ""))
        return False
    type_text = entry["type"]
    if (
        not isinstance(type_text, str)
        or not (match := _TYPE.match(type_text))
        or not (match[1] in _BASE_TYPES or _NAME.match(match[1]))
    ):
        problems.append(f"{where}: unknown type {type_text!r}")
        return False
    return _doc_ok(where, entry["doc"], problems)


def _counted(where: str, type_: str, capacities: dict[str, int], problems: list[str]) -> str:
    """`type_` with a const's or an enum's name in its `[n]` replaced by its number."""
    match = _TYPE.match(type_)
    if not match or not match[2] or match[2].isdigit():
        return type_
    if not capacities.get(match[2]):
        problems.append(f"{where}: [{match[2]}] is not a const above zero or an enum")
        return type_
    return f"{match[1]}[{capacities[match[2]]}]"


class _Layout:
    """The size, alignment and field offsets of the file's structs, worked out on demand: a
    field at "next" follows the one before it as C places it, a struct of size "auto" ends where
    its last field does, rounded to its largest alignment."""

    def __init__(
        self,
        entries: dict[str, dict[str, Any]],
        fields: dict[str, dict[str, dict[str, Any]]],
        problems: list[str],
    ) -> None:
        self.entries, self.fields, self.problems = entries, fields, problems
        self.done: dict[str, tuple[int | None, int, dict[str, int]]] = {}
        self.busy: set[str] = set()

    def layout_of(self, name: str) -> tuple[int | None, int, dict[str, int]]:
        """(size or None, alignment, offset by field) of struct `name`."""
        if name in self.done:
            return self.done[name]
        if name in self.busy:
            self.problems.append(f"struct.{name}: contains itself")
            return None, 1, {}
        self.busy.add(name)
        end, align = 0, 1
        offsets: dict[str, int] = {}
        unsized: list[str] = []
        for fname, fentry in self.fields[name].items():
            where = f"struct.{name}.{fname}"
            have = self.sized(fentry["type"])
            offset = fentry["offset"]
            if offset == NEXT:
                if have is None or unsized:
                    why = "a type with a size" if have is None else f"{unsized[-1]} to have one"
                    self.problems.append(f'{where}: offset "{NEXT}" needs {why}')
                    continue
                offset = -(-end // have[1]) * have[1]
            offsets[fname] = offset
            if have is None:
                unsized.append(fname)
            else:
                end, align = max(end, offset + have[0]), max(align, have[1])
        size = self.entries[name].get("size")
        if size == AUTO:
            if unsized:
                self.problems.append(f'struct.{name}: size "{AUTO}" needs a size for {unsized}')
            size = -(-end // align) * align
        self.busy.discard(name)
        self.done[name] = size, align, offsets
        return self.done[name]

    def sized(self, type_: str) -> tuple[int, int] | None:
        """(bytes, alignment) of a field's type, None where it has no size."""
        match = _TYPE.match(type_)
        if not match:
            return None
        if match[1] in _SIZES:
            size, align = _SIZES[match[1]], 4 if match[1] == "vec3" else _SIZES[match[1]]
        elif match[1] in self.entries:
            size_, align = self.layout_of(match[1])[:2]
            if size_ is None:
                return None
            size = size_
        else:
            return None
        return size * (int(match[2]) if match[2] and match[2].isdigit() else 1), align


def _doc_ok(where: str, doc: Any, problems: list[str]) -> bool:
    if not isinstance(doc, str) or not doc.strip():
        problems.append(f"{where}: doc is missing")
        return False
    if "\n" in doc or "*/" in doc:
        problems.append(f"{where}: doc must be one line without */")
        return False
    return True


def render_c(table: Table) -> str:
    """The table as a C header of MHFU_ macros."""
    out = [
        f"/* MHFU {GAME_ID} addresses, generated from mhfu/addresses.toml by",
        " * `mhfu addresses c`. Do not edit. */",
        "#ifndef MHFU_ADDRESSES_GEN_H",
        "#define MHFU_ADDRESSES_GEN_H",
        "",
    ]
    for address in table.addresses.values():
        out += [
            f"/* {address.type}: {address.doc} */",
            f"#define MHFU_{address.name} 0x{int(address):08X}u",
        ]
        if address.count:
            out.append(
                f"#define MHFU_{address.name}_COUNT {address.count}"
            )  # an int, for int loop indices
    for struct in table.structs.values():
        out += ["", f"/* struct {struct.name}: {struct.doc} */"]
        if struct.size:
            out.append(f"#define MHFU_{struct.name}_SIZE 0x{struct.size:X}u")
        if struct.stride:
            out.append(f"#define MHFU_{struct.name}_STRIDE 0x{struct.stride:X}u")
        for struct_field in struct.fields.values():
            out += [
                f"/* {struct_field.type}: {struct_field.doc} */",
                f"#define MHFU_{struct.name}_{struct_field.name} 0x{int(struct_field):X}u",
            ]
            if struct_field.count:
                out.append(
                    f"#define MHFU_{struct.name}_{struct_field.name}_COUNT {struct_field.count}"
                )
    for enum in table.enums.values():
        out += ["", f"/* enum {enum.name}: {enum.doc} */"]
        out += [
            f"#define MHFU_{enum.name}_{member_name.upper()} {number}"
            for number, member_name in enumerate(enum.names, 1)
        ]
        out.append(f"#define MHFU_{enum.name}_COUNT {len(enum.names)}")
        out.append(
            f"#define MHFU_{enum.name}_NAMES "
            + ", ".join(f'"{member_name}"' for member_name in enum.names)
        )
    for address_set in table.sets.values():
        out += ["", f"/* set: {address_set.doc} */"]
        out.append(
            f"#define MHFU_{address_set.name} {{ "
            + ", ".join(f"MHFU_{address.name}" for address in address_set.members)
            + " }"
        )
        out.append(f"#define MHFU_{address_set.name}_COUNT {len(address_set.members)}")
    for const in table.consts.values():
        out += ["", f"/* const: {const.doc} */", f"#define MHFU_{const.name} {int(const)}"]
    out += ["", "#endif", ""]
    return "\n".join(out)


def render_lua(table: Table) -> str:
    """The table as a Lua module returning mhfu.addr, annotated for LuaLS."""
    out = [
        f"-- MHFU {GAME_ID} addresses, generated from mhfu/addresses.toml by",
        "-- `mhfu addresses lua`. Do not edit.",
        "",
        "---@class mhfu.addr",
        "local addr = {",
    ]
    for address in table.in_game:
        out += [
            f"    ---{address.type}: {address.doc}",
            f"    {address.name} = 0x{int(address):08X},",
        ]
        if address.count:
            out += [
                f"    ---elements in {address.name}",
                f"    {address.name}_COUNT = {address.count},",
            ]
    for struct in table.structs_in_game:
        out += [f"    ---struct: {struct.doc}", f"    {struct.name} = {{"]
        if struct.size:
            out += ["        ---the struct's size in bytes", f"        SIZE = 0x{struct.size:X},"]
        if struct.stride:
            out += [
                "        ---bytes from one row to the next",
                f"        STRIDE = 0x{struct.stride:X},",
            ]
        for struct_field in struct.fields.values():
            out += [
                f"        ---{struct_field.type}: {struct_field.doc}",
                f"        {struct_field.name} = 0x{int(struct_field):X},",
            ]
            if struct_field.count:
                out += [
                    f"        ---elements in {struct_field.name}",
                    f"        {struct_field.name}_COUNT = {struct_field.count},",
                ]
        out.append("    },")
    for enum in table.enums.values():
        out += [f"    ---enum, numbered from 1: {enum.doc}"]
        out.append(
            f"    {enum.name} = {{ "
            + ", ".join(f'"{member_name}"' for member_name in enum.names)
            + " },"
        )
    for address_set in table.sets.values():
        out += [f"    ---set, member = address: {address_set.doc}", f"    {address_set.name} = {{"]
        out += [
            f"        {address.name} = 0x{int(address):08X}," for address in address_set.members
        ]
        out.append("    },")
    for const in table.consts.values():
        out += [f"    ---const: {const.doc}", f"    {const.name} = {int(const)},"]
    out += ["}", "", "return addr", ""]
    return "\n".join(out)


def render_c_table(table: Table) -> str:
    """The table as C data with addresses.gen.h's values: what lua_host builds mhfu.addr from,
    one entry at a time."""
    out = [
        f"/* mhfu.addr for MHFU {GAME_ID}, generated from mhfu/addresses.toml by",
        " * `mhfu addresses c-table`. Do not edit. */",
        "#include <stdint.h>",
        '#include "addresses.gen.h"',
        "",
        "typedef struct { const char *name; uint32_t value; } mhfu_addr_field;",
        "/* an address or a count, a struct's or set's fields, or an enum's names */",
        "typedef struct {",
        "    const char *name;",
        "    uint32_t value;",
        "    const mhfu_addr_field *fields;",
        "    const char *const *names;",
        "} mhfu_addr_entry;",
        "",
    ]
    rows = []
    for address in table.in_game:
        rows.append(f'    {{ "{address.name}", MHFU_{address.name}, 0, 0 }},')
        if address.count:
            rows.append(f'    {{ "{address.name}_COUNT", MHFU_{address.name}_COUNT, 0, 0 }},')
    for struct in table.structs_in_game:
        names = ["SIZE"] * bool(struct.size) + ["STRIDE"] * bool(struct.stride)
        for struct_field in struct.fields.values():
            names += [struct_field.name] + [f"{struct_field.name}_COUNT"] * bool(struct_field.count)
        out.append(f"static const mhfu_addr_field k_addr_{struct.name}[] = {{")
        out += [
            f'    {{ "{field_name}", MHFU_{struct.name}_{field_name} }},' for field_name in names
        ]
        out += ["    { 0, 0 },", "};"]
        rows.append(f'    {{ "{struct.name}", 0, k_addr_{struct.name}, 0 }},')
    for enum in table.enums.values():
        out.append(
            f"static const char *const k_addr_{enum.name}[] = {{ MHFU_{enum.name}_NAMES, 0 }};"
        )
        rows.append(f'    {{ "{enum.name}", 0, 0, k_addr_{enum.name} }},')
    for address_set in table.sets.values():
        out.append(f"static const mhfu_addr_field k_addr_{address_set.name}[] = {{")
        out += [
            f'    {{ "{address.name}", MHFU_{address.name} }},' for address in address_set.members
        ]
        out += ["    { 0, 0 },", "};"]
        rows.append(f'    {{ "{address_set.name}", 0, k_addr_{address_set.name}, 0 }},')
    for const in table.consts.values():
        rows.append(f'    {{ "{const.name}", MHFU_{const.name}, 0, 0 }},')
    out += [
        "",
        "static const mhfu_addr_entry k_mhfu_addr[] = {",
        *rows,
        "    { 0, 0, 0, 0 },",
        "};",
        "",
    ]
    return "\n".join(out)


RENDER = {"c": render_c, "c-table": render_c_table, "lua": render_lua}


def __getattr__(name: str) -> Any:
    parsed = table()
    if name in parsed.addresses:
        return parsed.addresses[name]
    if name in parsed.structs:
        return parsed.structs[name]
    if name in parsed.enums:
        return parsed.enums[name]
    if name in parsed.sets:
        return parsed.sets[name]
    if name in parsed.consts:
        return parsed.consts[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    parsed = table()
    return sorted(
        {
            *globals(),
            *parsed.addresses,
            *parsed.structs,
            *parsed.enums,
            *parsed.sets,
            *parsed.consts,
        }
    )
