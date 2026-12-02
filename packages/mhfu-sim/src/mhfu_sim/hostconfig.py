# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What lua_host and the log fix for mods, as the framework's `lua/host.toml` holds it: the
sandbox, the log's caps, the script loader's limits, the worker's timing and the binding caps."""

import tomllib
from dataclasses import dataclass, fields
from functools import cache
from pathlib import Path
from typing import Any, get_origin, get_type_hints

from mhfu_sim import files
from mhfu_sim.declarations import NAME

STANDARD = ("_G", "package", "coroutine", "table", "io", "os", "string", "math", "utf8", "debug")
"""Lua 5.4's standard libraries, as its linit.c names them."""
REQUIRE = "package"
"""The library lua_host's require opens on its own, without its file and C loaders."""


@dataclass(frozen=True)
class Sandbox:
    """The libraries opened, in order, the globals removed after them, and the package fields."""

    libs: tuple[str, ...]
    removed: tuple[str, ...]
    package_removed: tuple[str, ...]

    @property
    def closed(self) -> tuple[str, ...]:
        """The standard libraries the host leaves out, which a Lua with all of them drops."""
        return tuple(lib for lib in STANDARD if lib not in self.libs and lib != REQUIRE)


@dataclass(frozen=True)
class Log:
    """src/core/log.cpp: a line's longest cut, and the bytes held while ms0 is not safe."""

    line: int
    held: int


@dataclass(frozen=True)
class Scripts:
    """mods/lua_host/scripts.cpp: where mods live, and the longest script or library name."""

    mods_dir: str
    name_cap: int


@dataclass(frozen=True)
class Worker:
    """mods/lua_host/init.cpp worker: pass length, passes per tick, passes a roam must hold."""

    pass_ms: int
    tick_passes: int
    roam_settled: int


@dataclass(frozen=True)
class Bindings:
    """mods/lua_host/bind_entity.cpp: entities `entities_of_type` lists."""

    entities_listed: int


@dataclass(frozen=True)
class Entity:
    """src/core/entity.cpp: the engage threshold and value, and force_aggro's two byte writes."""

    engaged_threshold: float
    engaged_value: float
    aggro_ai_state: int
    aggro_target_acquired: int


@dataclass(frozen=True)
class HostConfig:
    """Every table of host.toml."""

    sandbox: Sandbox
    log: Log
    scripts: Scripts
    worker: Worker
    bindings: Bindings
    entity: Entity


def _names(where: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(
        isinstance(name, str) and NAME.match(name) for name in value
    ):
        raise ValueError(f"{where} is not a list of names")
    if len(set(value)) != len(value):
        raise ValueError(f"{where} names one twice")
    return tuple(value)


def _table(cls: type, where: str, data: Any) -> Any:
    """`cls` from the table `where`: exactly its fields, a list of names, a string or a positive
    integer by the field's type."""
    if not isinstance(data, dict):
        raise ValueError(f"[{where}] is not a table")
    wanted = [field.name for field in fields(cls)]
    if sorted(data) != sorted(wanted):
        raise ValueError(f"the keys of [{where}] are {wanted}, not {sorted(data)}")
    values = {}
    for field in fields(cls):
        value, label = data[field.name], f"{where}.{field.name}"
        if get_origin(field.type) is tuple:
            value = _names(label, value)
        elif field.type is str:
            if not isinstance(value, str) or not value:
                raise ValueError(f"{label} is not a string")
        elif field.type is float:
            if isinstance(value, bool) or not isinstance(value, float) or value <= 0:
                raise ValueError(f"{label} is not a positive float")
        elif not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{label} is not a positive integer")
        values[field.name] = value
    return cls(**values)


def parse(text: str) -> HostConfig:
    """A host.toml; a table, key, library or value it should not hold raises ValueError."""
    data = tomllib.loads(text)
    tables = get_type_hints(HostConfig)
    if sorted(data) != sorted(tables):
        raise ValueError(f"the tables are {list(tables)}, not {sorted(data)}")
    config = HostConfig(**{name: _table(cls, name, data[name]) for name, cls in tables.items()})
    libs = config.sandbox.libs
    if unknown := [lib for lib in libs if lib not in STANDARD or lib == REQUIRE]:
        raise ValueError(f"{unknown[0]} is not a standard library the sandbox opens itself")
    if "_G" not in libs:
        raise ValueError("the base library, _G, is not opened")
    return config


def load(path: Path) -> HostConfig:
    """The host.toml at `path`."""
    return parse(path.read_text(encoding="utf-8"))


@cache
def current() -> HostConfig:
    """The host.toml of the framework files in use (`files.host`)."""
    return load(files.host())
