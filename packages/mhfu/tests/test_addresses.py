# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import shutil
import subprocess
import tomllib
from importlib.resources import files

import pytest
from lupa.lua54 import LuaRuntime
from mhfu import addresses, cli

RAW = tomllib.loads(files("mhfu").joinpath("addresses.toml").read_text(encoding="utf-8"))
BASE = addresses.RAM.start


def constants(table: addresses.Table, lua: bool = False) -> dict[str, int]:
    """Every generated constant by its C name without the MHFU_ prefix, or those Lua gets."""
    named = table.in_game if lua else table.addresses.values()
    structs = table.structs_in_game if lua else table.structs.values()
    out = {address.name: int(address) for address in named}
    out |= {f"{address.name}_COUNT": address.count for address in named if address.count}
    for struct in structs:
        out |= {f"{struct.name}_{field}": int(value) for field, value in struct.fields.items()}
        out |= {
            f"{struct.name}_{field}_COUNT": value.count
            for field, value in struct.fields.items()
            if value.count
        }
        if struct.size:
            out[f"{struct.name}_SIZE"] = struct.size
        if struct.stride:
            out[f"{struct.name}_STRIDE"] = struct.stride
    for enum in table.enums.values():
        out |= {
            f"{enum.name}_{enum_name.upper()}": position
            for position, enum_name in enumerate(enum.names, 1)
        }
        out[f"{enum.name}_COUNT"] = len(enum.names)
    for address_set in table.sets.values():
        out |= {
            f"{address_set.name}_{address.name}": int(address) for address in address_set.members
        }
    out |= {name: int(constant) for name, constant in table.consts.items()}
    return out


def in_c(table: addresses.Table, tmp_path) -> dict[str, int]:
    compiler_path = shutil.which("cc")
    if compiler_path is None:
        pytest.skip("no C compiler")
    (tmp_path / "addresses.gen.h").write_text(addresses.render_c(table))
    members = {
        f"{address_set.name}_{address.name}"
        for address_set in table.sets.values()
        for address in address_set.members
    }
    names = [name for name in constants(table) if name not in members]
    prints = "".join(
        f'    printf("{name} %lu\\n", (unsigned long)MHFU_{name});\n' for name in names
    )
    sets = ""
    for address_set in table.sets.values():
        # the initializer, in the file's order, and a COUNT that matches it
        sets += f"static const unsigned long set_{address_set.name}[] = MHFU_{address_set.name};\n"
        sets += (
            f"typedef char count_{address_set.name}[MHFU_{address_set.name}_COUNT == "
            f"{len(address_set.members)} ? 1 : -1];\n"
        )
        prints += "".join(
            f'    printf("{address_set.name}_{address.name} %lu\\n", '
            f"set_{address_set.name}[{position}]);\n"
            for position, address in enumerate(address_set.members)
        )
    (tmp_path / "main.c").write_text(
        f'#include <stdio.h>\n#include "addresses.gen.h"\n{sets}'
        f"int main(void) {{\n{prints}    return 0;\n}}\n"
    )
    exe = tmp_path / "main"
    subprocess.run(
        [compiler_path, "-std=c99", "-Wall", "-Werror", "-o", exe, tmp_path / "main.c"], check=True
    )
    lines = subprocess.run([exe], check=True, capture_output=True, text=True).stdout.split("\n")
    return {name: int(value) for name, value in (line.split() for line in lines if line)}


# walks k_mhfu_addr the way lua_host's mhfu.addr does, printing the names constants() uses
TABLE_MAIN = r"""
#include <ctype.h>
#include <stdio.h>
#include "addresses_table.gen.inc"
int main(void) {
    for (const mhfu_addr_entry *e = k_mhfu_addr; e->name; e++) {
        if (e->fields)
            for (const mhfu_addr_field *f = e->fields; f->name; f++)
                printf("%s_%s %lu\n", e->name, f->name, (unsigned long)f->value);
        else if (e->names) {
            int k = 0;
            for (; e->names[k]; k++) {
                printf("%s_", e->name);
                for (const char *c = e->names[k]; *c; c++) putchar(toupper(*c));
                printf(" %d\n", k + 1);
            }
            printf("%s_COUNT %d\n", e->name, k);
        } else
            printf("%s %lu\n", e->name, (unsigned long)e->value);
    }
    return 0;
}
"""


def in_c_table(table: addresses.Table, tmp_path) -> dict[str, int]:
    compiler_path = shutil.which("cc")
    if compiler_path is None:
        pytest.skip("no C compiler")
    (tmp_path / "addresses.gen.h").write_text(addresses.render_c(table))
    (tmp_path / "addresses_table.gen.inc").write_text(addresses.render_c_table(table))
    (tmp_path / "table.c").write_text(TABLE_MAIN)
    exe = tmp_path / "table"
    subprocess.run(
        [compiler_path, "-std=c99", "-Wall", "-Werror", "-o", exe, tmp_path / "table.c"], check=True
    )
    lines = subprocess.run([exe], check=True, capture_output=True, text=True).stdout.split("\n")
    return {name: int(value) for name, value in (line.split() for line in lines if line)}


def in_lua(table: addresses.Table) -> dict[str, int]:
    addr = LuaRuntime().execute(addresses.render_lua(table))
    out = {address.name: addr[address.name] for address in table.in_game}
    out |= {
        f"{address.name}_COUNT": addr[f"{address.name}_COUNT"]
        for address in table.in_game
        if address.count
    }
    for struct in table.structs_in_game:
        out |= {f"{struct.name}_{field}": value for field, value in addr[struct.name].items()}
    for enum in table.enums.values():
        names = list(addr[enum.name].values())
        out |= {
            f"{enum.name}_{enum_name.upper()}": position
            for position, enum_name in enumerate(names, 1)
        }
        out[f"{enum.name}_COUNT"] = len(names)
    for address_set in table.sets.values():
        out |= {
            f"{address_set.name}_{member}": value
            for member, value in addr[address_set.name].items()
        }
    out |= {name: addr[name] for name in table.consts}
    return out


def test_python_matches_the_file():
    for name, entry in RAW["address"].items():
        assert getattr(addresses, name) == entry["eu"]
        assert getattr(addresses, name).type == entry["type"]
    for sname, struct in RAW.get("struct", {}).items():
        for fname, entry in struct["fields"].items():
            if entry["offset"] != "next":
                assert getattr(getattr(addresses, sname), fname) == entry["offset"]


def test_c_header_matches_python(tmp_path):
    assert in_c(addresses.table(), tmp_path) == constants(addresses.table())


def test_lua_module_matches_python():
    assert in_lua(addresses.table()) == constants(addresses.table(), lua=True)


def test_c_table_matches_python(tmp_path):
    assert in_c_table(addresses.table(), tmp_path) == constants(addresses.table(), lua=True)


def test_an_added_address_reaches_all_three_languages(tmp_path):
    data = tomllib.loads(files("mhfu").joinpath("addresses.toml").read_text(encoding="utf-8"))
    data["address"]["ADDED"] = {"eu": BASE + 0x123450, "type": "u32", "doc": "Test entry."}
    data.setdefault("struct", {})["ADDED_STRUCT"] = {
        "doc": "Test struct.",
        "size": 0x10,
        "fields": {"FIELD": {"offset": 0x4, "type": "u16", "doc": "Test field."}},
    }
    table = addresses.parse(data)
    assert table.addresses["ADDED"] == BASE + 0x123450
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert found["ADDED"] == BASE + 0x123450
        assert found["ADDED_STRUCT_FIELD"] == 0x4


def test_what_is_for_tools_stays_out_of_lua():
    entry = {"eu": BASE + 0x123450, "type": "u32", "doc": "Test entry."}
    fields = {"PART": {"offset": 4, "type": "u32", "doc": "Test field."}}
    struct = {"doc": "Test struct.", "fields": fields, "tools": True}
    table = addresses.parse(
        {"address": {"HERE": entry | {"tools": True}}, "struct": {"HELD": struct}}
    )
    assert table.addresses["HERE"] == BASE + 0x123450 and table.structs["HELD"].PART == 4
    header = addresses.render_c(table)
    assert "MHFU_HERE" in header and "MHFU_HELD_PART" in header
    for lua in (addresses.render_lua(table), addresses.render_c_table(table)):
        assert "HERE" not in lua and "HELD" not in lua
    with pytest.raises(ValueError, match="tools is true or left out"):
        addresses.parse({"address": {"HERE": entry | {"tools": 3}}})
    listed = {"ALL": {"of": ["HERE"], "doc": "Test set."}}
    with pytest.raises(ValueError, match="HERE is not an address"):
        addresses.parse({"address": {"HERE": entry | {"tools": True}}, "set": listed})


@pytest.mark.parametrize("lang", ["c", "c-table", "lua"])
def test_cli_writes_the_rendering(lang, tmp_path):
    out = tmp_path / f"addresses.gen.{lang}"
    assert cli.main(["addresses", lang, "-o", str(out)]) == 0
    assert out.read_text() == addresses.RENDER[lang](addresses.table())


def test_an_array_carries_its_count(tmp_path):
    data = {
        "address": {"ROWS": entry(type="ROW[3]"), "WORDS": entry(BASE + 4, type="u32[5]")},
        "struct": {
            "ROW": {"doc": "d", "size": 8, "fields": {"F": entry_field()}},
            "HOLDER": {"doc": "d", "fields": {"ROWS": entry_field() | {"type": "ROW[2]"}}},
        },
    }
    table = addresses.parse(data)
    assert (table.addresses["ROWS"].count, table.addresses["WORDS"].count) == (3, 5)
    assert table.structs["ROW"].F.count is None
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert (found["ROWS_COUNT"], found["WORDS_COUNT"], found["HOLDER_ROWS_COUNT"]) == (3, 5, 2)
        assert "ROW_F_COUNT" not in found


def test_an_enum_numbers_its_names_from_one(tmp_path):
    table = addresses.parse({"enum": {"KIND": {"doc": "d", "names": ["a_b", "c"]}}})
    assert table.enums["KIND"].names == ("a_b", "c") and table.enums["KIND"].number("c") == 2
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert (found["KIND_A_B"], found["KIND_C"], found["KIND_COUNT"]) == (1, 2, 2)
    assert '#define MHFU_KIND_NAMES "a_b", "c"' in addresses.render_c(table)


def test_a_set_reaches_all_three_languages(tmp_path):
    data = {
        "address": {"A": entry(BASE + 8), "B": entry(BASE + 4), "C": entry(BASE)},
        "set": {"AB": {"of": ["A", "B"], "doc": "d"}},
    }
    table = addresses.parse(data)
    set_ab = table.sets["AB"]
    assert set_ab == frozenset({BASE + 8, BASE + 4}) and set_ab.members == (BASE + 8, BASE + 4)
    assert (set_ab.name, set_ab.doc) == ("AB", "d")
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert (found["AB_A"], found["AB_B"]) == (BASE + 8, BASE + 4)
    assert "#define MHFU_AB { MHFU_A, MHFU_B }" in addresses.render_c(table)


def test_a_const_reaches_all_three_languages(tmp_path):
    table = addresses.parse({"const": {"K": {"value": 16, "doc": "d"}}})
    assert table.consts["K"] == 16 and table.consts["K"].doc == "d"
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert found["K"] == 16


def test_a_set_is_a_frozenset():
    roam = addresses.FREE_ROAM_SCENES
    assert isinstance(roam, frozenset) and roam.name == "FREE_ROAM_SCENES"
    assert addresses.SCENE_VILLAGE in roam and addresses.SCENE_PROMPT not in roam


def test_unknown_names_raise():
    with pytest.raises(AttributeError):
        addresses.NOT_AN_ADDRESS  # noqa: B018
    with pytest.raises(AttributeError):
        addresses.ENTITY.NOT_A_FIELD  # noqa: B018


def entry(value=BASE, type="u32", doc="A doc."):
    return {"eu": value, "type": type, "doc": doc}


def entry_field(offset=0, type="u8"):
    return {"offset": offset, "type": type, "doc": "d"}


def struct_of(fields, **extra):
    return {"doc": "s", "fields": fields, **extra}


CONST_RANGE = "const.K: value is an integer from 0 to 0xFFFFFFFF"
CONST_CLASH = "A: is a const and an address, struct, enum or set"
STRUCT_SHAPE = "struct.S: expects doc, fields and an optional size or stride"


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ({"address": {"lower": entry()}}, ["address.lower: names are UPPER_SNAKE_CASE"]),
        ({"address": {"A": entry(0x10)}}, ["address.A: 0x10 is outside 0x8000000-0xC000000"]),
        (
            {"address": {"A": entry(addresses.RAM.stop + 1)}},
            ["address.A: 0xC000001 is outside 0x8000000-0xC000000"],
        ),
        ({"address": {"A": entry(), "B": entry()}}, [f"address.B: 0x{BASE:08X} is already A"]),
        ({"address": {"A": entry(type="int")}}, ["address.A: unknown type 'int'"]),
        (
            {"address": {"A": entry(type="NO_SUCH_STRUCT[2]")}},
            ["address.A: unknown type 'NO_SUCH_STRUCT[2]'"],
        ),
        ({"address": {"A": entry(type="u8[0]")}}, ["address.A: unknown type 'u8[0]'"]),
        (
            {"address": {"A": entry(type="u8[2]"), "A_COUNT": entry(BASE + 4)}},
            ["address.A_COUNT: MHFU_A_COUNT clashes with address.A_COUNT"],
        ),
        (
            {"address": {"A": entry(doc="two\nlines")}},
            ["address.A: doc must be one line without */"],
        ),
        (
            {"address": {"A": entry(doc="ends */ early")}},
            ["address.A: doc must be one line without */"],
        ),
        (
            {"address": {"A": {"eu": BASE, "type": "u8"}}},
            ["address.A: expects exactly eu, type and doc"],
        ),
        (
            {"address": {"A": entry() | {"na": BASE}}},
            ["address.A: expects exactly eu, type and doc"],
        ),
        ({"struct": {"S": {"doc": "d", "fields": {}}}}, ["struct.S: has no fields"]),
        (
            {"struct": {"S": {"doc": "d", "stride": 0, "fields": {"F": entry_field()}}}},
            ["struct.S: stride must be a positive integer"],
        ),
        (
            {
                "struct": {
                    "S": {
                        "doc": "d",
                        "size": 4,
                        "fields": {"F": {"offset": 8, "type": "u8", "doc": "d"}},
                    }
                }
            },
            ["struct.S.F: offset 0x8 is outside the struct"],
        ),
        (
            {
                "struct": {
                    "S": {
                        "doc": "d",
                        "fields": {
                            "F": {"offset": 0, "type": "u8", "doc": "d"},
                            "G": {"offset": 0, "type": "u8", "doc": "d"},
                        },
                    }
                }
            },
            ["struct.S.G: +0x0 is already F"],
        ),
        (
            {
                "address": {"S_F": entry()},
                "struct": {
                    "S": {"doc": "d", "fields": {"F": {"offset": 0, "type": "u8", "doc": "d"}}}
                },
            },
            ["struct.S.F: MHFU_S_F clashes with address.S_F"],
        ),
        ({"regions": {}}, ["unknown top-level tables: ['regions']"]),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": ["A", "B"], "doc": "d"}}},
            ["set.S: B is not an address"],
        ),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": [], "doc": "d"}}},
            ["set.S: of is a list of distinct address names"],
        ),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": ["A", "A"], "doc": "d"}}},
            ["set.S: of is a list of distinct address names"],
        ),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": [1], "doc": "d"}}},
            ["set.S: of is a list of distinct address names"],
        ),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": ["A"]}}},
            ["set.S: expects exactly of and doc"],
        ),
        (
            {"address": {"A": entry()}, "set": {"s": {"of": ["A"], "doc": "d"}}},
            ["set.s: names are UPPER_SNAKE_CASE"],
        ),
        (
            {"address": {"A": entry()}, "set": {"A": {"of": ["A"], "doc": "d"}}},
            ["A: is a set and an address, struct or enum", "set.A: MHFU_A clashes with address.A"],
        ),
        (
            {
                "address": {"A": entry(), "S_COUNT": entry(BASE + 4)},
                "set": {"S": {"of": ["A"], "doc": "d"}},
            },
            ["set.S_COUNT: MHFU_S_COUNT clashes with address.S_COUNT"],
        ),
        (
            {"enum": {"K": {"doc": "d", "names": ["A"]}}},
            ["enum.K: names are distinct lower_snake_case strings"],
        ),
        (
            {"enum": {"K": {"doc": "d", "names": ["a", "a"]}}},
            ["enum.K: names are distinct lower_snake_case strings"],
        ),
        (
            {"enum": {"K": {"doc": "d", "names": []}}},
            ["enum.K: names are distinct lower_snake_case strings"],
        ),
        ({"enum": {"K": {"names": ["a"]}}}, ["enum.K: expects exactly names and doc"]),
        (
            {"address": {"K": entry()}, "enum": {"K": {"doc": "d", "names": ["a"]}}},
            ["K: is an enum and an address or struct"],
        ),
        (
            {"address": {"K_A": entry()}, "enum": {"K": {"doc": "d", "names": ["a"]}}},
            ["enum.K.A: MHFU_K_A clashes with address.K_A"],
        ),
        ({"const": {"low": {"value": 1, "doc": "d"}}}, ["const.low: names are UPPER_SNAKE_CASE"]),
        (
            {"const": {"low": {"value": 1, "doc": "d"}}, "nonsense": {}},
            ["unknown top-level tables: ['nonsense']", "const.low: names are UPPER_SNAKE_CASE"],
        ),
        ({"const": {"K": {"value": 1}}}, ["const.K: expects exactly value and doc"]),
        ({"const": {"K": 5}}, ["const.K: expects exactly value and doc"]),
        ({"const": {"K": {"value": -1, "doc": "d"}}}, [CONST_RANGE]),
        ({"const": {"K": {"value": 0x1_0000_0000, "doc": "d"}}}, [CONST_RANGE]),
        ({"const": {"K": {"value": True, "doc": "d"}}}, [CONST_RANGE]),
        ({"const": {"K": {"value": 1, "doc": ""}}}, ["const.K: doc is missing"]),
        (
            {"const": {"K": {"value": 1, "doc": "a\nb"}}},
            ["const.K: doc must be one line without */"],
        ),
        ({"address": {"A": entry("x")}}, ["address.A: eu must be an integer"]),
        ({"address": {"A": entry(type="nope!")}}, ["address.A: unknown type 'nope!'"]),
        (
            {"struct": {"s": struct_of({"X": entry_field()})}},
            ["struct.s: names are UPPER_SNAKE_CASE"],
        ),
        ({"struct": {"S": 4}}, [STRUCT_SHAPE]),
        ({"struct": {"S": struct_of({"X": entry_field()}, extra=1)}}, [STRUCT_SHAPE]),
        (
            {"struct": {"S": struct_of({"X": entry_field()}, size=0)}},
            ['struct.S: size must be a positive integer or "auto"'],
        ),
        ({"struct": {"S": {"fields": {"X": entry_field()}}}}, ["struct.S: doc is missing"]),
        (
            {"struct": {"S": struct_of({"X": entry_field() | {"type": "widget"}})}},
            ["struct.S.X: unknown type 'widget'", "struct.S: has no fields"],
        ),
        (
            {"address": {"S": entry()}, "struct": {"S": struct_of({"X": entry_field()})}},
            ["S: is both an address and a struct"],
        ),
        ({"enum": {"k": {"doc": "d", "names": ["a"]}}}, ["enum.k: names are UPPER_SNAKE_CASE"]),
        ({"enum": {"K": {"doc": "", "names": ["a"]}}}, ["enum.K: doc is missing"]),
        (
            {"set": {"s": {"of": ["A"], "doc": "d"}}},
            ["set.s: names are UPPER_SNAKE_CASE", "set.s: A is not an address"],
        ),
        (
            {"address": {"A": entry()}, "set": {"S": {"of": ["A"], "doc": ""}}},
            ["set.S: doc is missing"],
        ),
        (
            {"address": {"A": entry()}, "const": {"A": {"value": 1, "doc": "d"}}},
            [CONST_CLASH, "const.A: MHFU_A clashes with address.A"],
        ),
        (
            {"enum": {"A": {"doc": "d", "names": ["a"]}}, "const": {"A": {"value": 1, "doc": "d"}}},
            [CONST_CLASH],
        ),
        (
            {
                "set": {"A": {"of": ["B"], "doc": "d"}},
                "address": {"B": entry()},
                "const": {"A": {"value": 1, "doc": "d"}},
            },
            [CONST_CLASH, "const.A: MHFU_A clashes with set.A"],
        ),
        (
            {"const": {"A": {"value": 1}, "B": {"doc": "d"}}},
            [f"const.{name}: expects exactly value and doc" for name in "AB"],
        ),
        (
            {"address": {"A": entry(type="u8[N]")}},
            ["address.A: [N] is not a const above zero or an enum"],
        ),
        (
            {"struct": {"S": struct_of({"X": entry_field(type="u8[N]")})}},
            ["struct.S.X: [N] is not a const above zero or an enum"],
        ),
        (
            {"struct": {"S": struct_of({}, bogus=1), "T": struct_of({}, bogus=1)}},
            [f"struct.{name}: expects doc, fields and an optional size or stride" for name in "ST"],
        ),
        (
            {"enum": {"A": {"names": ["a"]}, "B": {"doc": "d"}}},
            [f"enum.{name}: expects exactly names and doc" for name in "AB"],
        ),
        (
            {"enum": {"A": {"doc": "d", "names": []}, "B": {"doc": "d", "names": ["X"]}}},
            [f"enum.{name}: names are distinct lower_snake_case strings" for name in "AB"],
        ),
        (
            {"set": {"A": {"of": ["X"]}, "B": {"doc": "d"}}},
            [f"set.{name}: expects exactly of and doc" for name in "AB"],
        ),
        (
            {"set": {"A": {"of": [], "doc": "d"}, "B": {"of": "x", "doc": "d"}}},
            [f"set.{name}: of is a list of distinct address names" for name in "AB"],
        ),
        (
            {"struct": {"S": struct_of({"SIZE": entry_field()}, size=1)}},
            ["struct.S.SIZE: MHFU_S_SIZE clashes with struct.S.SIZE"],
        ),
        (
            {"struct": {"S": struct_of({"STRIDE": entry_field()}, stride=1)}},
            ["struct.S.STRIDE: MHFU_S_STRIDE clashes with struct.S.STRIDE"],
        ),
        (
            {"enum": {"K": {"doc": "d", "names": ["count"]}}},
            ["enum.K.COUNT: MHFU_K_COUNT clashes with enum.K.COUNT"],
        ),
        (
            {"enum": {"K": {"doc": "d", "names": ["names"]}}},
            ["enum.K.NAMES: MHFU_K_NAMES clashes with enum.K.NAMES"],
        ),
        (
            {"address": {"A": entry()}, "set": {"A": {"of": ["A"], "doc": "d"}}},
            ["A: is a set and an address, struct or enum", "set.A: MHFU_A clashes with address.A"],
        ),
        (
            {
                "struct": {"A": struct_of({"X": entry_field()})},
                "set": {"A": {"of": ["B"], "doc": "d"}},
                "address": {"B": entry()},
            },
            ["A: is a set and an address, struct or enum"],
        ),
    ],
)
def test_parse_rejects(data, problem):
    with pytest.raises(ValueError, match="addresses.toml") as bad:
        addresses.parse(data)
    head, *lines = str(bad.value).split("\n  ")
    assert head == "addresses.toml:" and sorted(lines) == sorted(problem)


def test_parse_keeps_docs():
    table = addresses.parse(
        {
            "const": {"N": {"value": 0xFFFF_FFFF, "doc": "the count"}},
            "address": {"A": entry(type="u16"), "END": entry(addresses.RAM.stop)},
            "struct": {
                "S": struct_of(
                    {"X": {"offset": 0, "type": "u8", "doc": "x doc"}}, size=1, stride=16
                ),
                "T": struct_of({"Y": entry_field()}, size=2),
                "U": struct_of({"Y": entry_field()}, stride=1),
            },
            "enum": {"K": {"doc": "kind", "names": ["a_b", "c"]}},
        }
    )
    assert int(table.consts["N"]) == 0xFFFF_FFFF and table.consts["N"].doc == "the count"
    assert table.consts["N"].type == "u32"
    assert table.addresses["A"].type == "u16" and table.addresses["A"].doc == "A doc."
    assert table.addresses["END"] == addresses.RAM.stop
    assert (table.structs["S"].doc, table.structs["S"].size, table.structs["S"].stride) == (
        "s",
        1,
        16,
    )
    assert table.structs["S"].fields["X"].doc == "x doc"
    assert (table.structs["T"].size, table.structs["T"].stride) == (2, None)
    assert table.structs["U"].stride == 1
    assert table.enums["K"].doc == "kind" and table.enums["K"].names == ("a_b", "c")


def test_parse_end_bound():
    assert addresses.parse({"address": {"END": entry(addresses.RAM.stop)}}).addresses["END"]


def field(type, offset="next"):
    return {"offset": offset, "type": type, "doc": "d"}


LAID_OUT = {
    "const": {"N": {"value": 3, "doc": "d"}},
    "struct": {
        "ROW": {"doc": "d", "size": "auto", "fields": {"A": field("u16", 0), "B": field("u8")}},
        "HOLDER": {
            "doc": "d",
            "size": "auto",
            "fields": {
                "FLAG": field("u8", 0),
                "WORD": field("u32"),
                "HALVES": field("u16[N]"),
                "ROW": field("ROW"),
                "ROWS": field("ROW[N]"),
                "AT": field("vec3"),
                "LAST": field("u8"),
            },
        },
    },
}

STRUCT_LAYOUT_SOURCE = """
#include <stddef.h>
#include <stdint.h>
#include "addresses.gen.h"
typedef struct { uint16_t a; uint8_t b; } row_t;
typedef struct {
    uint8_t flag; uint32_t word; uint16_t halves[3]; row_t row; row_t rows[3];
    float at[3]; uint8_t last;
} holder_t;
#define SAME(t, f, name) _Static_assert(offsetof(t, f) == MHFU_##name, #name)
SAME(row_t, b, ROW_B);
_Static_assert(sizeof(row_t) == MHFU_ROW_SIZE, "ROW_SIZE");
SAME(holder_t, word, HOLDER_WORD);
SAME(holder_t, halves, HOLDER_HALVES);
SAME(holder_t, row, HOLDER_ROW);
SAME(holder_t, rows, HOLDER_ROWS);
SAME(holder_t, at, HOLDER_AT);
SAME(holder_t, last, HOLDER_LAST);
_Static_assert(sizeof(holder_t) == MHFU_HOLDER_SIZE, "HOLDER_SIZE");
int main(void) { return 0; }
"""


def test_next_and_auto_lay_a_struct_out_as_c_does(tmp_path):
    compiler_path = shutil.which("cc")
    if compiler_path is None:
        pytest.skip("no C compiler")
    table = addresses.parse(LAID_OUT)
    holder = table.structs["HOLDER"]
    assert (
        holder.WORD,
        holder.HALVES,
        holder.ROW,
        holder.ROWS,
        holder.AT,
        holder.LAST,
        holder.size,
    ) == (4, 8, 14, 18, 32, 44, 48)
    assert (
        holder.HALVES.count == 3 and holder.ROWS.type == "ROW[3]" and table.structs["ROW"].size == 4
    )
    (tmp_path / "addresses.gen.h").write_text(addresses.render_c(table))
    (tmp_path / "main.c").write_text(STRUCT_LAYOUT_SOURCE)
    command = [compiler_path, "-std=c11", "-Wall", "-Werror", "-I", tmp_path, "-o", tmp_path / "m"]
    subprocess.run([*command, tmp_path / "main.c"], check=True)


def test_a_const_sizes_an_array_in_every_language(tmp_path):
    table = addresses.parse(LAID_OUT)
    assert table.structs["HOLDER"].HALVES.count == 3
    for found in (in_c(table, tmp_path), in_c_table(table, tmp_path), in_lua(table)):
        assert found["HOLDER_HALVES_COUNT"] == 3 and found["HOLDER_ROWS_COUNT"] == 3


def test_an_enum_sizes_an_array():
    data = {
        "enum": {"E": {"names": ["one", "two"], "doc": "d"}},
        "struct": {"S": {"doc": "d", "size": "auto", "fields": {"F": field("u32[E]", 0)}}},
    }
    data["struct"]["S"]["fields"]["G"] = field("u8")
    struct = addresses.parse(data).structs["S"]
    assert (struct.F.type, struct.G, struct.size) == ("u32[2]", 8, 12)


def test_a_const_changes_every_offset_after_it():
    data = tomllib.loads(files("mhfu").joinpath("addresses.toml").read_text(encoding="utf-8"))
    old = addresses.table()
    data["const"]["OWN_MOVES"]["value"] = 160
    table = addresses.parse(data)
    more = 160 - addresses.OWN_MOVES
    assert table.structs["EM_MOVES"].MOVES.count == table.structs["FATIGUE_CFG"].OWN.count == 160
    assert (
        table.structs["EM_MOVES"].size - old.structs["EM_MOVES"].size
        == more * table.structs["EM_OWN"].size
    )
    assert table.structs["FATIGUE_CFG"].size == old.structs["FATIGUE_CFG"].size + 2 * more
    assert table.structs["EM_BLOCK"].size == old.structs["EM_BLOCK"].size + 2 * more
    assert table.structs["EM_BLOCK"].CHARGE - old.structs["EM_BLOCK"].CHARGE == 2 * more
    assert (
        table.structs["EM_MOVES"].SCRATCH - old.structs["EM_MOVES"].SCRATCH
        == more * table.structs["EM_OWN"].size
    )


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (
            {"struct": {"S": {"doc": "d", "fields": {"F": field("u8", "later")}}}},
            "must be an integer",
        ),
        (
            {"struct": {"S": {"doc": "d", "size": 0, "fields": {"F": field("u8", 0)}}}},
            "positive integer",
        ),
        (
            {"struct": {"S": {"doc": "d", "size": "big", "fields": {"F": field("u8", 0)}}}},
            'or "auto"',
        ),
        (
            {"struct": {"S": {"doc": "d", "fields": {"F": field("u8[N]", 0)}}}},
            "not a const above zero",
        ),
        (
            {
                "const": {"N": {"value": 0, "doc": "d"}},
                "struct": {"S": {"doc": "d", "fields": {"F": field("u8[N]", 0)}}},
            },
            "not a const above zero",
        ),
        (
            {
                "struct": {
                    "S": {
                        "doc": "d",
                        "size": "auto",
                        "fields": {"F": field("u8", 0), "G": field("S")},
                    }
                }
            },
            "contains itself",
        ),
        (
            {
                "struct": {
                    "U": {"doc": "d", "fields": {"F": field("u8", 0)}},
                    "S": {"doc": "d", "fields": {"G": field("U", 0), "H": field("u8")}},
                }
            },
            "needs G to have one",
        ),
        (
            {
                "struct": {
                    "U": {"doc": "d", "fields": {"F": field("u8", 0)}},
                    "S": {"doc": "d", "fields": {"G": field("U")}},
                }
            },
            "needs a type with a size",
        ),
        (
            {
                "struct": {
                    "U": {"doc": "d", "fields": {"F": field("u8", 0)}},
                    "S": {"doc": "d", "size": "auto", "fields": {"G": field("U", 0)}},
                }
            },
            "needs a size for",
        ),
    ],
)
def test_layout_rejects(data, problem):
    with pytest.raises(ValueError, match=problem):
        addresses.parse(data)
