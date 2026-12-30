# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every event a script can subscribe to (mods/lua_host/events.cpp and the modules' bindings),
raised on a thread with too little stack for Lua, as the registry poll's is."""

import ctypes
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu import addresses
from mhfu_sim import files
from mhfu_sim.declarations import merge, parse
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "lua_api.py")
API = merge([parse(path.read_text(encoding="utf-8")) for path in files.declarations()])
EVENTS = [name for name in API.funcs if name.startswith("on_")]

TEXT = """
local function text(value)
  if type(value) ~= "table" then return tostring(value) end
  local fields = {}
  for name, field in pairs(value) do fields[#fields + 1] = name .. "=" .. tostring(field) end
  table.sort(fields)
  return "{" .. table.concat(fields, " ") .. "}"
end
function note(...)
  local values = { ... }
  for index = 1, #values do values[index] = text(values[index]) end
  seen = table.concat(values, " ")
end
"""
MONSTER_EVENT = "{{data=6 delay=40 entity=4096 frame=30 kind={} main=4 part=2 sub=1 usec=500}}"
ARGUMENTS = {
    "on_quest_targets_building": "3",
    "on_ai_overlay_loaded": "",
    "on_bigmonster_spawn": "4096 75 3 900",
    "on_bigmonster_death": "4096 75 3",
    "on_bigmonster_damaged": "4096 75 20 880 3",
    "on_bigmonster_slot_picked": "{count=4 entity=4096 slot=1 type=75} 3",
    "on_bigmonster_action_input": "{entity=4096 input=3 slot=2 type=75}",
    "on_bigmonster_action_decided": "{entity=4096 input=1007 slot=2 type=75} 3",
    "on_bigmonster_action": "{action_id=3 entity=4096 type=75}",
    **{
        f"on_bigmonster_{kind}": MONSTER_EVENT.format(kind)
        for kind in addresses.MONSTER_EVENT_KIND.names
    },
}
"""What a handler gets from host_fire(event, 3)."""


class Host:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.host_script.restype = lib.host_log.restype = ctypes.c_char_p
        lib.host_fire.restype = ctypes.c_uint32
        lib.host_fire.argtypes = [ctypes.c_int, ctypes.c_uint32]
        assert lib.host_open() == 0

    def run(self, source: str) -> str:
        return str(self.lib.host_script(source.encode()).decode())

    def fire(self, event: str, handler: str, value: int = 3) -> int:
        """Subscribes the Lua function and raises event with the engine's value; the answer."""
        assert self.run(f"seen = nil mhfu.{event}({handler})") == "nil"
        number = addresses.FW_EVENT.number(event.removeprefix("on_"))
        return int(self.lib.host_fire(number - 1, value))

    @property
    def log(self) -> str:
        return str(self.lib.host_log().decode())


@pytest.fixture(scope="module")
def host(lua_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory) -> Host:
    gen = tmp_path_factory.mktemp("lua_api")
    (gen / "lua_api.gen.h").write_text(tool.render_header(API))
    events = "".join(f'{{ "{event}", lb_{event} }}, ' for event in EVENTS)
    header = FRAMEWORK / "mods/lua_host/lua_host.h"
    host = Host(
        lua_lib(
            "mods/lua_host/events.cpp",
            "mods/lua_host/marshal.cpp",
            "mods/lua_host/stack.cpp",
            "modules/monster-ai/lua/bind_monster_events.cpp",
            "tests/events_host.cpp",
            "tests/marshal_host.cpp",
            # Lua's own sources see lua_host.h's extern "C" declarations first
            flags=(
                f"-I{gen}",
                f"-I{header.parent}",
                f"-DLUA_EVENTS={events}",
                "-DLUA_CORE=",
                "-include",
                str(header),
            ),
        )
    )
    assert host.run(TEXT) == "nil"
    return host


@pytest.mark.parametrize("event", EVENTS)
def test_an_event_reaches_its_handler(host: Host, event: str) -> None:
    host.fire(event, "note")
    assert host.run("return seen") == ARGUMENTS[event], host.log


def test_the_answer_stands(host: Host) -> None:
    assert host.fire("on_bigmonster_action", "function() return 7 end") == 7
    assert host.fire("on_bigmonster_action_input", "function() return 1009 end") == 1009
    assert host.fire("on_bigmonster_action_decided", "function() return 1 << 27 end") == 1 << 27
    assert host.fire("on_bigmonster_slot_picked", "function() return 0 end") == 0


@pytest.mark.parametrize("answer", ["nil", "{}", "error('boom')"])
def test_no_number_keeps_the_engines_value(host: Host, answer: str) -> None:
    assert host.fire("on_bigmonster_action", f"function() return {answer} end") == 3


@pytest.mark.parametrize("answer", ["4", "-1"])
def test_a_slot_past_the_count_is_dropped(host: Host, answer: str) -> None:
    assert host.fire("on_bigmonster_slot_picked", f"function() return {answer} end") == 3


def test_a_failing_handler_is_logged(host: Host) -> None:
    host.fire("on_bigmonster_flinch", "function() error('boom', 0) end")
    assert host.log == "[lua_host] flinch err: boom"
