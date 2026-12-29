# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The vendored Lua as the PRX builds it (src/third_party.h), on a thread with a small stack:
deep nesting is an error, never a write past the stack (mods/lua_host/stack.cpp)."""

import ctypes
from collections.abc import Callable
from pathlib import Path

import pytest

FRAMEWORK = Path(__file__).parents[1]
SMALL, LARGE = 64 * 1024, 1024 * 1024
SPARE = 2048
"""Bytes at the stack's end no script may reach."""

DEEP = {
    "gsub": "local function deep(text) return (text:gsub('.', deep)) end return deep('x')",
    "pcall": "local function deep() local ok, why = pcall(deep) error(why, 0) end deep()",
    "handler": "local function deep(text) return (text:gsub('.', deep)) end"
    " return select(2, xpcall(error, function() return deep('x') end))",
    "sort": "local function deep() table.sort({ 2, 1, 3 }, deep) end deep()",
    "index": "local t = setmetatable({}, { __index = function(t, k) return t[k + 1] end })"
    " return t[1]",
    "tostring": "local t t = setmetatable({}, { __tostring = function() return tostring(t) end })"
    " return tostring(t)",
    "parentheses": f"return {'(' * 900}1{')' * 900}",
    "functions": f"{'return function() ' * 300}{'end ' * 300}",
}

Run = Callable[..., tuple[str, int]]


@pytest.fixture(scope="module")
def run(host_lib: Callable[..., ctypes.CDLL]) -> Run:
    """run(source, size, limited) -> (what it returns or fails with, stack bytes never reached)"""
    lua = sorted(str(path.relative_to(FRAMEWORK)) for path in FRAMEWORK.glob("third_party/lua/*.c"))
    lib = host_lib(
        "mods/lua_host/stack.cpp",
        "tests/stack_host.cpp",
        *lua,
        flags=(
            "-w",
            "-DLUA_USE_LONGJMP",
            f"-I{FRAMEWORK / 'third_party/lua'}",
            "-include",
            str(FRAMEWORK / "src/third_party.h"),
        ),
    )
    lib.host_run.restype = ctypes.c_char_p
    lib.host_run.argtypes = [
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_size_t),
    ]

    def call(source: str, size: int = SMALL, limited: bool = True) -> tuple[str, int]:
        untouched = ctypes.c_size_t()
        answer = lib.host_run(source.encode(), size, limited, ctypes.byref(untouched))
        assert answer is not None
        return answer.decode(), untouched.value

    return call


@pytest.mark.parametrize("name", DEEP)
def test_deep_nesting_is_an_error(run: Run, name: str) -> None:
    answer, untouched = run(DEEP[name])
    assert "overflow" in answer or "error in error handling" in answer
    assert untouched >= SPARE


def test_the_count_alone_is_no_guard(run: Run) -> None:
    answer, untouched = run(DEEP["gsub"], LARGE, limited=False)
    assert "overflow" in answer
    assert LARGE - untouched > SMALL


def test_ordinary_nesting_runs(run: Run) -> None:
    assert run(f"return {' .. '.join(['1'] * 60)}")[0] == "1" * 60
    assert run("return (('abc'):gsub('.', function(c) return c:upper() end))")[0] == "ABC"


def test_the_vm_goes_on_after_an_overflow(run: Run) -> None:
    source = "local function deep() table.sort({ 2, 1 }, deep) end"
    assert run(f"{source} pcall(deep) pcall(deep) return tostring(pcall(deep)) .. 'ok'")[0] == (
        "falseok"
    )


def test_no_script_reads_a_file(run: Run) -> None:
    assert "cannot open" in run("return select(2, loadfile('/etc/hosts'))")[0]
