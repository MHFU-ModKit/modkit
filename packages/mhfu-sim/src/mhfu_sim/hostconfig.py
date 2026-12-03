# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""What lua_host and the log fix for mods, as the framework's `lua/host.toml` holds it: the
sandbox, the log's caps, the script loader's limits, the worker's timing and the binding caps."""

import tomllib
from dataclasses import dataclass, fields
from functools import cache
from pathlib import Path

from mhfu import codec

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


def _problems(config: HostConfig) -> list[str]:
    """What host.toml's values must be beyond their types: names are unique, strings are not
    empty, numbers are positive."""
    problems = []
    for table in fields(HostConfig):
        row = getattr(config, table.name)
        for item in fields(row):
            value, where = getattr(row, item.name), f"{table.name}.{item.name}"
            if isinstance(value, tuple):
                problems += [
                    f"{where}: {name!r} is not a name" for name in value if not NAME.match(name)
                ]
                problems += [
                    f"{where}: names {name!r} twice" for name in set(value) if value.count(name) > 1
                ]
            elif isinstance(value, str) and not value:
                problems.append(f"{where}: is empty")
            elif not isinstance(value, str) and value <= 0:
                problems.append(f"{where}: {value} is not positive")
    return problems


def parse(text: str) -> HostConfig:
    """A host.toml; a table, key, library or value it should not hold raises ValueError."""
    problems: list[str] = []
    config = codec.decode(HostConfig, tomllib.loads(text), "", problems)
    if config is not None:
        problems += _problems(config)
        libs = config.sandbox.libs
        problems += [
            f"{lib} is not a standard library the sandbox opens itself"
            for lib in libs
            if lib not in STANDARD or lib == REQUIRE
        ]
        if "_G" not in libs:
            problems.append("the base library, _G, is not opened")
    if config is None or problems:
        raise ValueError("; ".join(problems))
    return config


def load(path: Path) -> HostConfig:
    """The host.toml at `path`."""
    return parse(path.read_text(encoding="utf-8"))


@cache
def current() -> HostConfig:
    """The host.toml of the framework files in use (`files.host`)."""
    return load(files.host())
