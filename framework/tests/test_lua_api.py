# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import re
from pathlib import Path

from mhfu import addresses
from mhfu_sim import files, sandbox
from mhfu_sim.declarations import parse
from mhfu_sim.testing import DECLARATION, MODULE_DECLARATION
from modkit_ci import lua_tool
from modkit_testing import scripts

tool = scripts.load(Path(__file__).parents[1] / "tools" / "lua_api.py")


def test_renders_prototypes_and_tables() -> None:
    api = parse(DECLARATION)
    assert "int lb_read_u8(lua_State *L);" in tool.render_header(api)
    assert "#define MHFU_LUA_API_VERSION 3" in tool.render_header(api)
    tables = tool.render_tables(api)
    assert '{ "read_u8", lb_read_u8 },' in tables
    assert '{ "api_version", 3 },' in tables
    assert '{ "CTRL_UP", (lua_Integer)(PSP_CTRL_UP) },' in tables
    assert "static_assert((int32_t)(PSP_CTRL_UP) == (int32_t)(0x0010)" in tables


def test_main_renders_every_file(tmp_path: Path) -> None:
    (tmp_path / "a.d.lua").write_text(MODULE_DECLARATION, encoding="utf-8")
    (tmp_path / "b.d.lua").write_text(DECLARATION, encoding="utf-8")
    decls = [str(tmp_path / "a.d.lua"), str(tmp_path / "b.d.lua")]
    assert tool.main([*decls, "--sandbox", str(files.sandbox()), "-o", str(tmp_path)]) == 0
    tables = (tmp_path / "lua_api.gen.inc").read_text(encoding="utf-8")
    assert tables.index('"em_play"') < tables.index('"read_u8"')
    assert "declared as mhfu.EM_MAX = 8" in tables
    assert "k_sandbox_removed[]" in tables


def test_the_sandbox_renders_as_init_cpp_had_it() -> None:
    """The lists init.cpp held before sandbox.toml, entry for entry."""
    rendered = tool.render_sandbox(sandbox.load(files.sandbox()))
    libs = re.findall(r'\{ "(\w+)", (\w+) \},', rendered)
    assert libs == [
        ("_G", "luaopen_base"),
        ("table", "luaopen_table"),
        ("string", "luaopen_string"),
        ("math", "luaopen_math"),
    ]
    removed = re.findall(r'^    "(\w+)",$', rendered, re.M)
    assert removed == (
        "dofile loadfile load loadstring collectgarbage rawget rawset rawequal rawlen".split()
    )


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
