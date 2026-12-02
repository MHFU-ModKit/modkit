# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim import files, hostconfig
from mhfu_sim.world import World

TEXT = """
[sandbox]
libs = ["_G", "table"]
removed = ["load", "rawget"]
package_removed = ["path"]
[log]
line = 255
held = 4096
[scripts]
mods_dir = "ms0:/mods"
name_cap = 64
[worker]
pass_ms = 100
tick_passes = 5
roam_settled = 3
[bindings]
entities_listed = 16
[entity]
engaged_threshold = 0.5
engaged_value = 1.0
aggro_ai_state = 2
aggro_target_acquired = 1
"""


def test_parse_keeps_the_order(tmp_path: Path) -> None:
    (tmp_path / "host.toml").write_text(TEXT, encoding="utf-8")
    config = hostconfig.load(tmp_path / "host.toml")
    box = config.sandbox
    assert (box.libs, box.removed, box.package_removed) == (
        ("_G", "table"),
        ("load", "rawget"),
        ("path",),
    )
    assert box.closed == ("coroutine", "io", "os", "string", "math", "utf8", "debug")
    assert (config.log.line, config.worker.tick_passes, config.scripts.mods_dir) == (
        255,
        5,
        "ms0:/mods",
    )
    assert config.entity == hostconfig.Entity(0.5, 1.0, 2, 1)


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("[bindings]", "[extra]\nx = 1\n[bindings]", "the tables are"),
        ("[bindings]\nentities_listed = 16", "[bindings]\nentities_listed = 16\nmore = 1", "keys"),
        ("[bindings]\nentities_listed = 16", "[bindings]", "keys of \\[bindings\\]"),
        ('removed = ["load", "rawget"]', 'removed = [1, "rawget"]', "removed is not a list"),
        ('["load", "rawget"]', '["lo ad"]', "removed is not a list of names"),
        ('["load", "rawget"]', '["load", "load"]', "removed names one twice"),
        ('["_G", "table"]', '["_G", "_G"]', "libs names one twice"),
        ('["_G", "table"]', '["_G", "package"]', "package is not"),
        ('["_G", "table"]', '["_G", "socket"]', "socket is not"),
        ('["_G", "table"]', '["table"]', "_G, is not opened"),
        ("line = 255", "line = 0", "log.line is not a positive integer"),
        ("line = 255", "line = true", "log.line is not a positive integer"),
        (
            "engaged_threshold = 0.5",
            "engaged_threshold = 1",
            "engaged_threshold is not a positive float",
        ),
        ("engaged_value = 1.0", "engaged_value = 0.0", "engaged_value is not a positive float"),
        ("aggro_ai_state = 2", "aggro_ai_state = 2.5", "aggro_ai_state is not a positive integer"),
        ('mods_dir = "ms0:/mods"', "mods_dir = 3", "scripts.mods_dir is not a string"),
    ],
)
def test_parse_rejects(old: str, new: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        hostconfig.parse(TEXT.replace(old, new))


def test_a_table_is_a_table() -> None:
    text = TEXT.replace("[bindings]\nentities_listed = 16", "")
    with pytest.raises(ValueError, match="bindings] is not a table"):
        hostconfig.parse("bindings = 1\n" + text)


def lua_type(world: World, expression: str) -> str:
    return str(world.lua.eval(f"type({expression})"))


def test_the_world_has_the_hosts_sandbox(world: World) -> None:
    box = hostconfig.load(files.host()).sandbox
    assert box.closed == ("coroutine", "io", "os", "utf8", "debug")
    for name in (*box.closed, *box.removed, "python"):
        assert lua_type(world, name) == "nil", name
        assert lua_type(world, f"package.loaded['{name}']") == "nil", name
    for name in box.libs:
        assert lua_type(world, name) == "table", name
    for field in box.package_removed:
        assert lua_type(world, f"package.{field}") == "nil"
    assert lua_type(world, "require") == "function"
    assert world.lua.eval("#package.searchers") == 2


def test_the_mhfu_table(world: World) -> None:
    assert world.lua.eval("mhfu.api_version") >= 11
    assert world.lua.eval("mhfu.MON_TIGREX") == 0x4B
    assert world.lua.eval("mhfu.addr.ENTITY.HP") == 0x2E4
    assert lua_type(world, "mhfu.world") == "table"  # the prelude ran
    assert world.log == []
