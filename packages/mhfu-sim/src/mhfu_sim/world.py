# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`World`: the game as the framework's Lua mods see it, for a test with no PPSSPP.

The mhfu table is built from the declaration files: a function the host's behaviour is modelled
for (memory, world state, entities, the log, events) answers as the host does, and any other
records its call and answers the zero of its declared return types. Mods load, require and tick
as lua_host runs them, in its sandbox.
"""

import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from lupa import lua54  # type: ignore[import-untyped]
from mhfu import addresses
from mhfu.memory import Image, Space, Unmapped
from mhfu.structs import SPECIES_IDS, SPECIES_NAMES, Entity
from mhfu.views import View

from mhfu_sim import files, hostconfig
from mhfu_sim._host import MODELS, Host
from mhfu_sim.declarations import alternatives, fun_params, merge, merge_types, parse, types

KERNEL = """
local load, pcall, error = load, pcall, error
local kernel = { call = pcall, tostring = tostring, tonumber = tonumber }
function kernel.compile(code, name) return load(code, name) end
local function finish(ok, ...)
  if not ok then error((...), 0) end
  return ...
end
function kernel.binding(dispatch, name)
  return function(...) return finish(dispatch(name, ...)) end
end
function kernel.searcher(find)
  return function(name)
    local found, detail = find(name)
    if found then return found, detail end
    if found == nil then return detail end
    error(detail, 0)
  end
end
math.randomseed(0)
return kernel
"""
"""Captured before the sandbox closes: the loader, pcall and the binding and require glue."""

CONFIG = hostconfig.current()
MODS = CONFIG.scripts.mods_dir  # mods/lua_host/scripts.cpp LUA_MODS_DIR
NAME_CAP = CONFIG.scripts.name_cap  # mods/lua_host/scripts.cpp NAME_CAP
LIBRARY = re.compile(r"[A-Za-z0-9_]*\Z")
PASS_MS = CONFIG.worker.pass_ms  # mods/lua_host/init.cpp worker and call_tick
TICK_PASSES = CONFIG.worker.tick_passes
ROAM_SETTLED = CONFIG.worker.roam_settled
ENTITY_SPAN = -(-(max(addresses.ENTITY.fields.values()) + 0x100) // 0x100) * 0x100
"""Heap bytes per spawned entity: past its last field, whose type is narrower than 0x100."""
INT32 = range(-(2**31), 2**32)
ZEROS: dict[str, Any] = {
    "integer": 0,
    "number": 0.0,
    "boolean": False,
    "string": "",
    "true": True,
    "false": False,
}
DEPTH = 16
"""Table nesting converted for a record; deeper tables stay Lua tables."""


class SimError(Exception):
    """A call the host would take wrongly: an integer outside 32 bits, the wrong arity, an unknown
    event or function."""


class SimCrash(Exception):
    """A read or write of unmapped memory: the game would crash."""


class _ArgError(Exception):
    """A bad argument, raised to the mod as a Lua error, as luaL_check* does."""


def _text(value: str) -> str:
    """A Lua string as text; the runtime hands strings over as latin-1, byte for byte."""
    return value.encode("latin-1").decode(errors="replace")


def _s32(value: int) -> int:
    """An integer as the PSP's 32-bit lua_Integer holds it."""
    if value not in INT32:
        raise SimError(f"{value} does not fit in 32 bits")
    return (value + 2**31) % 2**32 - 2**31


def _label(event: str) -> str:
    """The event's name in the host's error lines (what events.cpp and bind_monster_events.cpp
    pass mhfu_lua_fire)."""
    for prefix in ("on_", "bigmonster_", "ai_"):
        event = event.removeprefix(prefix)
    return event


def _type_name(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    return str(lua54.lua_type(value) or "userdata")


def _fits(value: object) -> None:
    """Every integer in an argument, tables included, fits in 32 bits."""
    if isinstance(value, list | tuple):
        for item in value:
            _fits(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _fits(key)
            _fits(item)
    elif isinstance(value, int) and not isinstance(value, bool):
        _s32(value)


class World:
    """User RAM, zeroed, with the Lua VM lua_host builds over it; `extra_ram` maps the emulator's
    extra-RAM window too (PPSSPP memory=64), where the framework keeps its command block.

    `memory` is that RAM and `lua` the runtime, for what the rest does not reach: a SimError or
    SimCrash that a pcall there caught surfaces at the next `load`, `advance` or `fire`.
    """

    def __init__(self, *, extra_ram: bool = False) -> None:
        end = addresses.EXTRA_RAM_END if extra_ram else addresses.USER_RAM_END
        self.memory = Space([Image(bytes(end - addresses.MAIN_RAM), addresses.MAIN_RAM)])
        self.lua = lua54.LuaRuntime(
            register_eval=False,
            register_builtins=False,
            unpack_returned_tuples=True,
            encoding="latin-1",
        )
        self._host = Host(self.memory)
        texts = [path.read_text(encoding="utf-8") for path in files.declarations()]
        self._api = merge([parse(text) for text in texts])
        self._types = merge_types([types(text) for text in texts])
        self._events = {
            name
            for name, function in self._types.functions.items()
            if name.startswith("on_") and function.params[0].type.startswith("fun(")
        }
        self._handlers: dict[str, Any] = {}
        self._stubs: dict[str, Callable[..., Any]] = {}
        self._recorded: dict[str, list[tuple[Any, ...]]] = {}
        self._fault: Exception | None = None
        self._mod_libs: list[Path] = []
        self._boot = False
        self._have_tick = False
        self._clock = self._passes = self._roamed = 0
        self._heap = addresses.USER_RAM_END
        self._kernel = self.lua.execute(KERNEL)
        self._setup()
        self._host = Host(self.memory)  # the log starts at the mods: the prelude's line is not one

    def _setup(self) -> None:
        """mods/lua_host/init.cpp lua_host_setup: the sandbox, the mhfu table, the prelude."""
        box = CONFIG.sandbox
        lua_globals = self.lua.globals()
        package = lua_globals.package
        for name in (*box.closed, "python"):
            lua_globals[name] = package.loaded[name] = None
        package.searchers[2] = self._kernel.searcher(self._find)
        package.searchers[4] = package.searchers[3] = None
        for field in box.package_removed:
            package[field] = None
        for name in box.removed:
            lua_globals[name] = None
        mhfu = self.lua.table()
        for name in self._types.functions:
            mhfu[name] = self._kernel.binding(self._dispatch, name)
        for const in self._api.consts:
            mhfu[const.name] = _s32(const.value)
        mhfu.addr = self._run(addresses.render_lua(addresses.table()), "=addr")
        lua_globals.mhfu = mhfu
        prelude = files.embedded_prelude()
        self._run(prelude, prelude)

    def _run(self, source: str, name: str) -> Any:
        """Compile and run framework code; it is the sim's own, so a failure raises."""
        compiled = self._kernel.compile(source.encode(), name.encode())
        chunk = compiled[0] if isinstance(compiled, tuple) else compiled
        outcome = self._call(chunk) if chunk is not None else (False, compiled[1])
        if not outcome[0]:
            raise RuntimeError(f"{name[:40]!r} failed: {self._message(outcome[1])}")
        return outcome[1] if len(outcome) > 1 else None

    @property
    def log(self) -> list[str]:
        """The framework log's lines so far, held ones once they are written."""
        return list(self._host.log)

    @property
    def events(self) -> tuple[str, ...]:
        """The events `fire` takes, by name."""
        return tuple(sorted(self._events))

    @property
    def screen(self) -> int:
        """SCREEN_STATE; a `mhfu.structs.Screen` sets it."""
        return self.memory.u8(addresses.SCREEN_STATE)

    @screen.setter
    def screen(self, value: int) -> None:
        self.memory.write_u8(addresses.SCREEN_STATE, value)

    def spawn(
        self,
        species: str | int,
        position: tuple[float, float, float] = (0.0, 0.0, 0.0),
        *,
        health: int = 1000,
    ) -> Entity:
        """A monster in the first free registry slot, by name or ENTITY.SPECIES id, in the area on
        screen; ValueError when the registry is full or the name unknown."""
        ids = {name: number for number, name in reversed(SPECIES_IDS.items())}
        vtables = {name: vtable for vtable, name in SPECIES_NAMES.items()}
        if isinstance(species, str) and species not in ids:
            raise ValueError(f"no species named {species!r}")
        number = ids[species] if isinstance(species, str) else species
        slots = [
            slot for slot in range(1, addresses.ENTITY_REGISTRY.count or 0) if not self._slot(slot)
        ]
        if not slots:
            raise ValueError("the entity registry is full")
        self._heap -= ENTITY_SPAN
        entity = Entity(self.memory, self._heap)
        entity.vtable = vtables.get(SPECIES_IDS.get(number, ""), 0)
        entity.species = number
        entity.health = entity.max_hp = health
        entity.position = entity.translation = position
        entity.section = self.memory.u16(addresses.AREA_INDEX)
        entity.resize(1.0)
        self.memory.write_u32(addresses.ENTITY_REGISTRY + slots[0] * 4, entity.base)
        return entity

    def _slot(self, slot: int) -> int:
        return self.memory.u32(addresses.ENTITY_REGISTRY + slot * 4)

    def stub(self, name: str, answer: Callable[..., Any]) -> None:
        """Answer `mhfu.<name>` with `answer(*args)` from now on, ahead of any model; the arguments
        are the ones the mod passed, a tuple is several results, and a stub that raises fails the
        test at the next `load`, `advance` or `fire`."""
        self._declared(name)
        self._stubs[name] = answer

    def calls(self, name: str) -> list[tuple[Any, ...]]:
        """The arguments of each call to `mhfu.<name>` so far, tables as lists and dicts."""
        self._declared(name)
        return list(self._recorded.get(name, []))

    def _declared(self, name: str) -> None:
        if name not in self._types.functions:
            raise SimError(f"mhfu.{name} is not declared")

    def load(self, path: str | Path) -> bool:
        """Compile and run a mod as the host's boot load does (mods/lua_host/scripts.cpp
        load_lua_file); False when it fails, with why in the log. Its `lib/` holds libraries
        `require` finds ahead of the bundled ones."""
        path = Path(path)
        name = path.name
        if (
            len(name) < len("x.lua")
            or name.startswith("_")
            or not name.lower().endswith(".lua")
            or len(name.encode()) >= NAME_CAP
        ):
            raise SimError(f"the host does not load a mod named {name!r}")
        if path.parent / "lib" not in self._mod_libs:
            self._mod_libs.append(path.parent / "lib")
        self._boot = True
        try:
            chunk = self._compile(path.read_bytes(), name)
            outcome = self._call(chunk) if chunk is not None else (False,)
            if chunk is not None and not outcome[0]:
                self._host.write_log(f"[lua_host] run FAILED {name}: {self._message(outcome[1])}")
        finally:
            self._boot = False
        self._have_tick = lua54.lua_type(self.lua.globals().mhfu_tick) == "function"
        self._host.flush_held()
        return bool(outcome[0])

    def reload(self, name: str) -> bool:
        """Re-run a required library's file in place, as the host's hot reload does
        (scripts.cpp rerun_library): its result replaces the loaded one. False when the library
        is not required yet, or does not compile or run (with why in the log)."""
        loaded = self.lua.globals().package.loaded
        if loaded[name] is None:
            return False
        chunk, path = self._find(name)
        if not callable(chunk):
            return False
        outcome = self._call(chunk, name.encode(), path)
        if not outcome[0]:
            self._host.write_log(
                f"[lua_host] run FAILED lib/{name}.lua: {self._message(outcome[1])}"
            )
            return False
        if len(outcome) > 1 and outcome[1] is not None:
            loaded[name] = outcome[1]
        return True

    def _compile(self, source: bytes, name: str) -> Any:
        """scripts.cpp compile_script: the chunk, or None with the failure logged."""
        chunk_name = ("@" + name).encode()[:NAME_CAP]
        compiled = self._kernel.compile(source, chunk_name)
        if not isinstance(compiled, tuple):
            return compiled
        self._host.write_log(f"[lua_host] compile FAILED {name}: {self._message(compiled[1])}")
        return None

    def _find(self, name: str) -> tuple[Any, ...]:
        """scripts.cpp lib_searcher: the chunk and its path, (None, why not) or (False, error)."""
        name = _text(name)
        library = f"lib/{name}.lua"
        if not LIBRARY.match(name):
            found: tuple[Any, ...] = (None, f"no library '{name}': names are letters, digits and _")
        elif not name or len(library) >= NAME_CAP:
            found = (None, f"no library '{name}': the name is empty or too long")
        elif not self._boot and not self._host.ms0_io_safe():
            found = (
                None,
                f"mods/{library} not read: no Memory Stick access now, require it at a mod's"
                " top level",
            )
        else:
            bundled = [] if name.startswith("_") else files.libraries()  # bundle.py skips these
            paths = [lib / f"{name}.lua" for lib in (*self._mod_libs, *bundled)]
            path = next((path for path in paths if path.is_file()), None)
            chunk = self._compile(path.read_bytes(), library) if path else None
            if path is None:
                found = (None, f"no file 'mods/{library}'")
            elif chunk is None:
                found = (False, f"mods/{library} did not load (framework.log has why)")
            else:
                found = (chunk, f"{MODS}/{library}")
        return tuple(self._lua(value) for value in found)

    def advance(self, seconds: float) -> None:
        """Run the host's worker for `seconds`: a pass every `pass_ms`, `mhfu_tick` every
        `tick_passes`-th, run only while ms0 is safe or once village roam has settled (init.cpp)."""
        if seconds < 0:
            raise ValueError("time runs forward")
        self._clock += round(seconds * 1000)
        while self._passes < self._clock // PASS_MS:
            self._passes += 1
            if not self._host.village_roam():  # init.cpp worker
                self._roamed = 0
            elif self._roamed < ROAM_SETTLED:
                self._roamed += 1
            if self._passes % TICK_PASSES:
                continue
            if self._host.ms0_io_safe():
                self._host.flush_held()
            if self._have_tick and (self._host.ms0_io_safe() or self._roamed >= ROAM_SETTLED):
                outcome = self._call(self.lua.globals().mhfu_tick)  # init.cpp call_tick
                if not outcome[0]:
                    error = self._message(outcome[1])
                    self._host.write_log(f"[lua_host] mhfu_tick error: {error}")

    def fire(self, event: str, **fields: Any) -> Any:
        """Call the handler a mod registered with `mhfu.<event>`, as the host raises it: the
        arguments its declared callback takes, a class one built from that class's fields.
        `fields` names them; one left out is its type's zero (a MonsterEvent's kind is the
        event's). The handler's first result, or None when there is none or it fails."""
        if event not in self._events:
            raise SimError(f"mhfu.{event} is not an event")
        args = []
        for param in fun_params(self._types.functions[event].params[0].type):
            if param.type in self._types.classes:
                args.append(self._lua(self._ctx(event, param.type, fields)))
            else:
                args.append(self._lua(fields.pop(param.name, self._zero(param.type))))
        if fields:
            raise SimError(f"mhfu.{event} passes no {sorted(fields)[0]}")
        handler = self._handlers.get(event)
        if handler is None:
            return None
        outcome = self._call(handler, *args)
        if not outcome[0]:
            error = _text(outcome[1]) if isinstance(outcome[1], str) else "(not a string)"
            self._host.write_log(f"[lua_host] {_label(event)} err: {error}")
            return None
        return self._python(outcome[1]) if len(outcome) > 1 else None

    def _ctx(self, event: str, name: str, fields: dict[str, Any]) -> dict[str, Any]:
        """The table the host builds for a callback's class parameter (the push functions of
        events.cpp and bind_monster_events.cpp): an optional field only when given."""
        ctx = {}
        for field in self._types.fields(name):
            if field.name in fields:
                ctx[field.name] = fields.pop(field.name)
            elif field.name == "kind":
                ctx["kind"] = _label(event)
            elif not field.optional:
                ctx[field.name] = self._zero(field.type)
        return ctx

    def _call(self, function: Any, *args: Any) -> tuple[Any, ...]:
        """pcall: (True, results...) or (False, error); a SimError or SimCrash raised inside,
        even one a mod's own pcall caught, raises here."""
        outcome = self._kernel.call(function, *args)
        if self._fault is not None:
            fault, self._fault = self._fault, None
            raise fault
        return outcome if isinstance(outcome, tuple) else (outcome,)

    def _message(self, error: object) -> str:
        """An error value as lua_tostring gives it to the host's %s."""
        if isinstance(error, str):
            return _text(error)
        if isinstance(error, int | float) and not isinstance(error, bool):
            return _text(self._kernel.tostring(error))
        return "(null)"

    def _dispatch(self, name: str, *args: Any) -> tuple[Any, ...]:
        """Every binding's body: (True, results...), or (False, the bad argument's error)."""
        try:
            return self._answer(name, list(args))
        except Exception as fault:  # a SimError, SimCrash or a stub's own failure
            self._fault = self._fault or fault
            raise

    def _answer(self, name: str, args: list[Any]) -> tuple[Any, ...]:
        function = self._types.functions[name]
        params = function.params
        while len(args) > len(params) and args[-1] is None:
            args.pop()
        if len(args) > len(params):
            raise SimError(f"mhfu.{name} takes {len(params)} argument(s), not {len(args)}")
        passed = len(args)
        args += [None] * (len(params) - passed)
        for position, param in enumerate(params):
            if args[position] is None:
                if not param.optional:
                    raise SimError(f"mhfu.{name} needs {param.name}")
                continue
            try:
                args[position] = self._checked(param.type, args[position])
            except _ArgError as error:
                return False, self._lua(f"bad argument #{position + 1} to '{name}' ({error})")
        values = [self._python(value) for value in args]
        for value in values:
            _fits(value)
        self._recorded.setdefault(name, []).append(tuple(values[:passed]))
        if name in self._stubs:
            result = self._stubs[name](*values[:passed])
        elif name in self._events:
            self._handlers[name] = args[0]
            result = None
        elif name in MODELS:
            try:
                result = MODELS[name](self._host, *values)
            except Unmapped as error:
                raise SimCrash(str(error)) from error
        else:
            result = tuple(self._zero(type_text) for type_text in function.returns)
        if not isinstance(result, tuple):
            result = () if result is None else (result,)
        return (True, *(self._lua(value) for value in result))

    def _checked(self, type_text: str, value: Any) -> Any:
        """luaL_checkinteger, luaL_checknumber, luaL_checkstring and luaL_checktype for a
        function, by the declared type; other types pass as they are."""
        base = type_text.removesuffix("?")
        if base in ("integer", "number"):
            number = self._number(value)
            if number is None:
                raise _ArgError(f"number expected, got {_type_name(value)}")
            if base == "number" or isinstance(number, int):
                return number
            if not number.is_integer():
                raise _ArgError("number has no integer representation")
            return int(number)
        if base == "string" and not isinstance(value, str):
            if self._number(value) is None:
                raise _ArgError(f"string expected, got {_type_name(value)}")
            return self._kernel.tostring(value)
        if base.startswith("fun(") and lua54.lua_type(value) != "function":
            raise _ArgError(f"function expected, got {_type_name(value)}")
        return value

    def _number(self, value: Any) -> int | float | None:
        """lua_tonumberx: a number, or a string that reads as one."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int | float):
            return value
        if isinstance(value, str):
            number = self._kernel.tonumber(value)
            return number if isinstance(number, int | float) else None
        return None

    def _zero(self, type_text: str) -> Any:
        """What an unmodelled function answers for a return of this type."""
        choices = alternatives(type_text)
        first = choices[0]
        if "nil" in choices:
            return None
        if first in self._types.aliases:
            return self._zero(self._types.aliases[first])
        if first in ZEROS:
            return ZEROS[first]
        if first.startswith('"'):
            return ""
        if first.endswith("[]") or first.startswith(("{", "[", "table")):
            return {}
        return {} if first in self._types.classes else None

    def _python(self, value: Any, depth: int = 0) -> Any:
        """A Lua value as Python: strings as text, tables as lists (keys 1..n) and dicts."""
        if isinstance(value, str):
            return _text(value)
        if lua54.lua_type(value) != "table" or depth >= DEPTH:
            return value
        items = {
            self._python(key, depth + 1): self._python(item, depth + 1)
            for key, item in value.items()
        }
        if items and list(items) == list(range(1, len(items) + 1)):
            return list(items.values())
        return items

    def _lua(self, value: Any) -> Any:
        """A Python value for Lua: text as UTF-8, lists and dicts as tables, a view as its
        address, an integer as the PSP's 32-bit one."""
        if isinstance(value, View):
            value = value.base
        if isinstance(value, bool) or value is None or isinstance(value, float):
            return value
        if isinstance(value, int):
            return _s32(value)
        if isinstance(value, str):
            return value.encode()
        if isinstance(value, dict):
            return self.lua.table_from(
                {self._lua(key): self._lua(item) for key, item in value.items()}
            )
        if isinstance(value, Sequence) and not isinstance(value, bytes):
            return self.lua.table_from([self._lua(item) for item in value])
        return value
