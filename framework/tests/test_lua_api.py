# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from pathlib import Path

import pytest
from mhfu import addresses
from modkit_ci import lua_tool

tool = lua_tool.load()

DECL = """---@meta
---@class mhfu
mhfu = {}

---The version.
mhfu.api_version = 3

---Reads a byte.
---@param addr integer
---@return integer
function mhfu.read_u8(addr) end

---The up bit.
mhfu.CTRL_UP = 0x0010 -- PSP_CTRL_UP
"""


def test_parses_functions_and_constants() -> None:
    api = tool.parse(DECL)
    assert api.version == 3
    assert api.funcs == ("read_u8",)
    assert [(constant.name, constant.value, constant.symbol) for constant in api.consts] == [
        ("api_version", 3, None),
        ("CTRL_UP", 0x10, "PSP_CTRL_UP"),
    ]


def test_renders_prototypes_and_tables() -> None:
    api = tool.parse(DECL)
    assert "int lb_read_u8(lua_State *L);" in tool.render_header(api)
    assert "#define MHFU_LUA_API_VERSION 3" in tool.render_header(api)
    tables = tool.render_tables(api)
    assert '{ "read_u8", lb_read_u8 },' in tables
    assert '{ "api_version", 3 },' in tables
    assert '{ "CTRL_UP", (lua_Integer)(PSP_CTRL_UP) },' in tables
    assert "static_assert((int32_t)(PSP_CTRL_UP) == (int32_t)(0x0010)" in tables


@pytest.mark.parametrize(
    ("decl", "error"),
    [
        (DECL.replace("---Reads a byte.\n", ""), "no doc line"),
        (DECL + "\n---Again.\nfunction mhfu.read_u8(addr) end\n", "declared twice"),
    ],
)
def test_rejects(decl: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        tool.parse(decl)


MODULE = """---Plays a move.
function mhfu.em_play(entity) end

---Rows at once.
mhfu.EM_MAX = 8 -- MHFU_EM_MAX
"""
VERSIONED = MODULE.replace("EM_MAX = 8 -- MHFU_EM_MAX", "api_version = 4")


def test_merge_sorts_by_name() -> None:
    api = tool.merge([tool.parse(DECL), tool.parse(MODULE)])
    assert tool.parse(MODULE).version is None
    assert (api.version, api.funcs) == (3, ("em_play", "read_u8"))
    assert [constant.name for constant in api.consts] == ["CTRL_UP", "EM_MAX", "api_version"]


@pytest.mark.parametrize(
    ("decls", "error"),
    [
        ([DECL, DECL.replace("mhfu.api_version = 3", "mhfu.other = 3")], "read_u8 is declared"),
        ([DECL, VERSIONED], "api_version is declared"),
        ([MODULE], "api_version is not declared"),
    ],
)
def test_merge_rejects(decls: list[str], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        tool.merge([tool.parse(decl) for decl in decls])


def test_main_renders_every_file(tmp_path: Path) -> None:
    (tmp_path / "a.d.lua").write_text(MODULE, encoding="utf-8")
    (tmp_path / "b.d.lua").write_text(DECL, encoding="utf-8")
    decls = [str(tmp_path / "a.d.lua"), str(tmp_path / "b.d.lua")]
    assert tool.main([*decls, "-o", str(tmp_path)]) == 0
    tables = (tmp_path / "lua_api.gen.inc").read_text(encoding="utf-8")
    assert tables.index('"em_play"') < tables.index('"read_u8"')
    assert "declared as mhfu.EM_MAX = 8" in tables


def test_the_family_merges() -> None:
    api = lua_tool.family_api()
    assert api.version >= 1
    assert "on_bigmonster_action" in api.funcs


def test_the_name_lists_follow_the_addresses() -> None:
    """The rule ops and monster events are named in addresses.toml; the declarations list them
    for completion, and a name added there must be added here."""
    text = "\n".join(path.read_text(encoding="utf-8") for path in lua_tool.declarations())

    def names(alias: str) -> tuple[str, ...]:
        found = re.search(rf"^---@alias {re.escape(alias)} (.+)$", text, re.M)
        assert found, alias
        return tuple(re.findall(r'"(\w+)"', found[1]))

    assert names("mhfu.EmCond") == addresses.EM_COND.names
    assert names("mhfu.EmEffect") == addresses.EM_EFFECT.names
    assert names("mhfu.MonsterEventKind") == addresses.MONSTER_EVENT_KIND.names


EXAMPLE = """---Reads a byte.
---
---```lua
---local x = mhfu.read_u8(0)
---
---if x then mhfu.log("x") end
---```
---@param addr integer
function mhfu.read_u8(addr) end
"""


def test_examples_by_function() -> None:
    twice = EXAMPLE.replace("---@param", "---```lua\n---mhfu.read_u8(1)\n---```\n---@param")
    assert tool.examples(EXAMPLE) == {
        "read_u8": ['local x = mhfu.read_u8(0)\n\nif x then mhfu.log("x") end']
    }
    assert [example.strip() for example in tool.examples(twice)["read_u8"]][1] == "mhfu.read_u8(1)"
    assert tool.examples(DECL) == {}


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (EXAMPLE.replace("---```\n", "\n", 1), "not closed"),
        (EXAMPLE.rsplit("---@param", 1)[0].replace("---```\n", ""), "not closed"),
        (EXAMPLE.replace("function mhfu.read_u8(addr) end", "mhfu.X = 1"), "not a function"),
        (EXAMPLE.replace("---@param addr integer\n", "\n"), "not a function"),
        (EXAMPLE + "---```\n", "without an opening"),
        (EXAMPLE + "---```lua\n---x\n---```\n", "no function"),
    ],
)
def test_examples_reject(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        tool.examples(text)
