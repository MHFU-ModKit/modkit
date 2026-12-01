# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The sandbox lua_host builds for mods, as the framework's `lua/sandbox.toml` lists it: the
standard libraries it opens, in order, and the base library's globals it then removes."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from mhfu_sim.declarations import NAME

STANDARD = ("_G", "package", "coroutine", "table", "io", "os", "string", "math", "utf8", "debug")
"""Lua 5.4's standard libraries, as its linit.c names them."""
REQUIRE = "package"
"""The library lua_host's require opens on its own, without its file and C loaders."""
KEYS = ("libs", "removed")


@dataclass(frozen=True)
class Sandbox:
    """The libraries opened, in order, and the globals removed after them."""

    libs: tuple[str, ...]
    removed: tuple[str, ...]

    @property
    def closed(self) -> tuple[str, ...]:
        """The standard libraries the host leaves out, which a Lua with all of them drops."""
        return tuple(lib for lib in STANDARD if lib not in self.libs and lib != REQUIRE)


def parse(text: str) -> Sandbox:
    """A sandbox.toml; a key, library or name it should not hold raises ValueError."""
    data = tomllib.loads(text)
    if sorted(data) != sorted(KEYS):
        raise ValueError(f"the keys are {list(KEYS)}, not {sorted(data)}")
    for key, names in data.items():
        if not isinstance(names, list) or not all(
            isinstance(name, str) and NAME.match(name) for name in names
        ):
            raise ValueError(f"{key} is not a list of names")
        if len(set(names)) != len(names):
            raise ValueError(f"{key} names one twice")
    libs = data["libs"]
    if unknown := [lib for lib in libs if lib not in STANDARD or lib == REQUIRE]:
        raise ValueError(f"{unknown[0]} is not a standard library the sandbox opens itself")
    if "_G" not in libs:
        raise ValueError("the base library, _G, is not opened")
    return Sandbox(tuple(libs), tuple(data["removed"]))


def load(path: Path) -> Sandbox:
    """The sandbox file at `path`."""
    return parse(path.read_text(encoding="utf-8"))
