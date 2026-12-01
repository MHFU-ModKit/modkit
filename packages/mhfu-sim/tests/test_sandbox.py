# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim import files, sandbox
from mhfu_sim.world import World

TEXT = 'libs = ["_G", "table"]\nremoved = ["load", "rawget"]\n'


def test_parse_keeps_the_order(tmp_path: Path) -> None:
    (tmp_path / "sandbox.toml").write_text(TEXT, encoding="utf-8")
    box = sandbox.load(tmp_path / "sandbox.toml")
    assert (box.libs, box.removed) == (("_G", "table"), ("load", "rawget"))
    assert box.closed == ("coroutine", "io", "os", "string", "math", "utf8", "debug")


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (TEXT + "extra = []\n", "the keys are"),
        (TEXT.replace('"load"', "1"), "removed is not a list of names"),
        (TEXT.replace('"load"', '"lo ad"'), "removed is not a list of names"),
        (TEXT.replace('"table"', '"_G"'), "libs names one twice"),
        (TEXT.replace('"table"', '"package"'), "package is not"),
        (TEXT.replace('"table"', '"socket"'), "socket is not"),
        (TEXT.replace('"_G", ', ""), "_G, is not opened"),
    ],
)
def test_parse_rejects(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        sandbox.parse(text)


def lua_type(world: World, expression: str) -> str:
    return str(world.lua.eval(f"type({expression})"))


def test_the_world_has_the_hosts_sandbox(world: World) -> None:
    box = sandbox.load(files.sandbox())
    assert box.closed == ("coroutine", "io", "os", "utf8", "debug")
    for name in (*box.closed, *box.removed, "python"):
        assert lua_type(world, name) == "nil", name
        assert lua_type(world, f"package.loaded['{name}']") == "nil", name
    for name in box.libs:
        assert lua_type(world, name) == "table", name
    for field in ("loadlib", "searchpath", "path", "cpath"):
        assert lua_type(world, f"package.{field}") == "nil"
    assert lua_type(world, "require") == "function"
    assert world.lua.eval("#package.searchers") == 2


def test_the_mhfu_table(world: World) -> None:
    assert world.lua.eval("mhfu.api_version") >= 11
    assert world.lua.eval("mhfu.MON_TIGREX") == 0x4B
    assert world.lua.eval("mhfu.addr.ENTITY.HP") == 0x2E4
    assert lua_type(world, "mhfu.world") == "table"  # the prelude ran
    assert world.log == []
