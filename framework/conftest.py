# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Host builds of framework sources, for tests that call them through ctypes; the simulator's
world and the MIPS machine of tests/harness.py. Covers framework/tests and each carried
module's tests."""

import ctypes
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from mhfu.fixtures import game as game
from mhfu.structs import Screen
from mhfu_sim.world import World
from modkit_ci import lua_tool, registry
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parent
harness = scripts.load(FRAMEWORK / "tests" / "harness.py")
# each carried module's headers and sources, for the host builds
CARRIED_INCLUDES = [
    FRAMEWORK.parent / module.path / sub
    for module in registry.load(FRAMEWORK.parent).carried(lua_tool.FAMILY)
    for sub in ("include", "src")
    if (FRAMEWORK.parent / module.path / sub).is_dir()
]


@pytest.fixture(scope="session")
def host_compile(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., None]:
    """compile(sources, *flags, header=text) runs the host C++ compiler over absolute source
    paths with the framework and carried includes; `header` is written as addresses.gen.h."""
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("no host C++ compiler")

    def compile_host(sources: Sequence[Path], *flags: str, header: str) -> None:
        gen = tmp_path_factory.mktemp("gen")
        (gen / "addresses.gen.h").write_text(header, encoding="utf-8")
        includes = [FRAMEWORK / "include", FRAMEWORK / "src" / "core", *CARRIED_INCLUDES, gen]
        subprocess.run(
            [compiler, "-std=gnu++17", "-Wall", "-Wsign-compare", "-DMHFU_HOST", *flags]
            + [f"-I{include_dir}" for include_dir in includes]
            + [str(source) for source in sources],
            check=True,
        )

    return compile_host


@pytest.fixture(scope="session")
def host_lib(
    host_compile: Callable[..., None], tmp_path_factory: pytest.TempPathFactory
) -> Callable[..., ctypes.CDLL]:
    """build(*sources, flags=()) compiles framework sources (paths relative to framework/) into
    one shared library; the address header is rendered fresh, and MHFU_HOST is defined."""
    header = addresses.RENDER["c"](addresses.table())

    def build(*sources: str, flags: Sequence[str] = ()) -> ctypes.CDLL:
        out = tmp_path_factory.mktemp("host") / "lib.so"
        host_compile(
            [FRAMEWORK / source for source in sources],
            "-shared",
            "-fPIC",
            "-O1",
            *flags,
            "-o",
            str(out),
            header=header,
        )
        return ctypes.CDLL(str(out))

    return build


@pytest.fixture(scope="session")
def lua_lib(host_lib: Callable[..., ctypes.CDLL]) -> Callable[..., ctypes.CDLL]:
    """host_lib's build with the vendored Lua as the PRX builds it (src/third_party.h)."""
    lua = sorted(str(path.relative_to(FRAMEWORK)) for path in FRAMEWORK.glob("third_party/lua/*.c"))

    def build(*sources: str, flags: Sequence[str] = ()) -> ctypes.CDLL:
        return host_lib(
            *sources,
            *lua,
            flags=(
                "-w",
                "-DLUA_USE_LONGJMP",
                f"-I{FRAMEWORK / 'third_party/lua'}",
                "-include",
                str(FRAMEWORK / "src/third_party.h"),
                *flags,
            ),
        )

    return build


@pytest.fixture
def mips() -> type[Any]:
    """The Mips class (tests/harness.py): Mips() is a fresh machine."""
    return harness.Mips


@pytest.fixture
def world(mhfu_world: World) -> World:
    """The simulator's world, in an area: the log is written and ticks run."""
    mhfu_world.screen = Screen.IN_AREA
    return mhfu_world
