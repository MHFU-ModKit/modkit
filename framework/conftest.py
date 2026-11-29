# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Host builds of framework sources, for tests that call them through ctypes; the fake `mhfu` Lua
runtime and a MIPS machine. Covers framework/tests and each carried module's tests."""

import ctypes
import shutil
import struct
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from lupa.lua54 import LuaRuntime
from mhfu import addresses
from mhfu.fixtures import game as game
from modkit_ci import lua_tool, registry
from unicorn import (
    UC_ARCH_MIPS,
    UC_HOOK_CODE,
    UC_MODE_LITTLE_ENDIAN,
    UC_MODE_MIPS32,
    Uc,
    mips_const,
)

FRAMEWORK = Path(__file__).parent
# each carried module's headers and sources, for the host builds
CARRIED_INCLUDES = [
    FRAMEWORK.parent / module.path / sub
    for module in registry.load(FRAMEWORK.parent).carried(lua_tool.FAMILY)
    for sub in ("include", "src")
    if (FRAMEWORK.parent / module.path / sub).is_dir()
]


@pytest.fixture(scope="session")
def host_lib(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., ctypes.CDLL]:
    """build(*sources) compiles framework sources (paths relative to framework/) into one
    shared library; the address header is rendered fresh, and MHFU_HOST is defined."""
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("no host C++ compiler")
    gen = tmp_path_factory.mktemp("gen")
    header = addresses.RENDER["c"](addresses.table())
    (gen / "addresses.gen.h").write_text(header, encoding="utf-8")

    def build(*sources: str) -> ctypes.CDLL:
        out = tmp_path_factory.mktemp("host") / "lib.so"
        includes = [FRAMEWORK / "include", FRAMEWORK / "src" / "core", *CARRIED_INCLUDES, gen]
        subprocess.run(
            [compiler, "-std=gnu++17", "-shared", "-fPIC", "-O1", "-Wall", "-DMHFU_HOST"]
            + [f"-I{include_dir}" for include_dir in includes]
            + [str(FRAMEWORK / source) for source in sources]
            + ["-o", str(out)],
            check=True,
        )
        return ctypes.CDLL(str(out))

    return build


_GPRS = "zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 t8 t9"
_GPRS += " k0 k1 gp sp fp ra"
Reg = int | str


def _register_number(reg: Reg) -> int:
    return reg if isinstance(reg, int) else Mips.GPR[reg]


class Mips:
    """A little-endian MIPS32 machine with an FPU over [0, size), for running generated words.
    Registers are names ("a0") or numbers; the encoders are static methods."""

    GPR = {name: number for number, name in enumerate(_GPRS.split())}

    def __init__(self, size: int = 0x400000) -> None:
        self.unicorn = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 | UC_MODE_LITTLE_ENDIAN)
        self.unicorn.mem_map(0, size)
        self.steps = 0
        self.unicorn.hook_add(UC_HOOK_CODE, self._step)

    def _step(self, _emulator: Uc, _addr: int, _size: int, _data: object) -> None:
        self.steps += 1

    def write(self, addr: int, words: Sequence[int]) -> None:
        self.unicorn.mem_write(addr, struct.pack(f"<{len(words)}I", *words))

    def read(self, addr: int, count: int = 1) -> list[int]:
        return list(struct.unpack(f"<{count}I", self.unicorn.mem_read(addr, 4 * count)))

    def reg(self, reg: Reg) -> int:
        uid = {"hi": mips_const.UC_MIPS_REG_HI, "lo": mips_const.UC_MIPS_REG_LO}.get(str(reg))
        if uid is None:
            uid = getattr(mips_const, f"UC_MIPS_REG_{_register_number(reg)}")
        return int(self.unicorn.reg_read(uid))

    def set_reg(self, reg: Reg, value: int) -> None:
        uid = {"hi": mips_const.UC_MIPS_REG_HI, "lo": mips_const.UC_MIPS_REG_LO}.get(str(reg))
        if uid is None:
            uid = getattr(mips_const, f"UC_MIPS_REG_{_register_number(reg)}")
        self.unicorn.reg_write(uid, value & 0xFFFFFFFF)

    def on_address(self, addr: int, callback: Callable[["Mips"], None]) -> None:
        """Calls callback(self) each time execution reaches addr, before that instruction runs."""
        self.unicorn.hook_add(
            UC_HOOK_CODE,
            lambda _unicorn, _address, _size, _user_data: callback(self),
            begin=addr,
            end=addr,
        )

    def run(self, start: int, until: int, count: int = 100_000) -> None:
        """Runs from start until execution reaches until (which does not run); raises when
        that takes count instructions. Unicorn's pc after a stop is not reliable."""
        self.steps = 0
        self.unicorn.emu_start(start, until, count=count)
        if self.steps >= count:
            raise AssertionError(f"{until:#x} not reached in {count} instructions")

    @staticmethod
    def _encode_immediate(opcode: int, rs: int, rt: int, imm: int) -> int:
        return (opcode << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)

    @staticmethod
    def lui(rt: Reg, imm: int) -> int:
        return Mips._encode_immediate(0x0F, 0, _register_number(rt), imm)

    @staticmethod
    def ori(rt: Reg, rs: Reg, imm: int) -> int:
        return Mips._encode_immediate(0x0D, _register_number(rs), _register_number(rt), imm)

    @staticmethod
    def addiu(rt: Reg, rs: Reg, imm: int) -> int:
        return Mips._encode_immediate(0x09, _register_number(rs), _register_number(rt), imm)

    @staticmethod
    def lw(rt: Reg, off: int, base: Reg) -> int:
        return Mips._encode_immediate(0x23, _register_number(base), _register_number(rt), off)

    @staticmethod
    def sw(rt: Reg, off: int, base: Reg) -> int:
        return Mips._encode_immediate(0x2B, _register_number(base), _register_number(rt), off)

    @staticmethod
    def lwc1(float_target: int, off: int, base: Reg) -> int:
        return Mips._encode_immediate(0x31, _register_number(base), float_target, off)

    @staticmethod
    def swc1(float_target: int, off: int, base: Reg) -> int:
        return Mips._encode_immediate(0x39, _register_number(base), float_target, off)

    @staticmethod
    def li(rt: Reg, value: int) -> list[int]:
        return [Mips.lui(rt, value >> 16), Mips.ori(rt, rt, value)]

    @staticmethod
    def j(target: int) -> int:
        return (0x02 << 26) | ((target >> 2) & 0x03FFFFFF)

    @staticmethod
    def jal(target: int) -> int:
        return (0x03 << 26) | ((target >> 2) & 0x03FFFFFF)

    @staticmethod
    def jr(rs: Reg) -> int:
        return (_register_number(rs) << 21) | 0x08

    NOP = 0

    @staticmethod
    def mfhi(rd: Reg) -> int:
        return (_register_number(rd) << 11) | 0x10

    @staticmethod
    def mflo(rd: Reg) -> int:
        return (_register_number(rd) << 11) | 0x12

    @staticmethod
    def mthi(rs: Reg) -> int:
        return (_register_number(rs) << 21) | 0x11

    @staticmethod
    def mtlo(rs: Reg) -> int:
        return (_register_number(rs) << 21) | 0x13

    @staticmethod
    def mtc1(rt: Reg, float_source: int) -> int:
        return (0x11 << 26) | (0x04 << 21) | (_register_number(rt) << 16) | (float_source << 11)

    @staticmethod
    def cfc1(rt: Reg, float_source: int) -> int:
        return (0x11 << 26) | (0x02 << 21) | (_register_number(rt) << 16) | (float_source << 11)

    @staticmethod
    def ctc1(rt: Reg, float_source: int) -> int:
        return (0x11 << 26) | (0x06 << 21) | (_register_number(rt) << 16) | (float_source << 11)


@pytest.fixture
def mips() -> type[Mips]:
    """The Mips class: Mips() is a fresh machine, Mips.jal(...) and friends encode words."""
    return Mips


@pytest.fixture
def lua() -> Any:
    """A Lua 5.4 runtime set up like lua_host: `require` finds the family's libraries, and the
    global `mhfu` holds every function the declaration files declare as a stub returning 0, every
    constant, `addr`, and the lists `calls` ({name, args...}) and `logs`. Tests replace fields."""
    api = lua_tool.family_api()
    lua_runtime = LuaRuntime()
    lua_runtime.execute(f"package.path = {lua_tool.library_path()!r}")
    build = lua_runtime.eval(
        """function(funcs, consts, addr)
          local m = { calls = {}, logs = {}, addr = addr }
          for _, name in ipairs(funcs) do
            m[name] = function(...) m.calls[#m.calls + 1] = { name, ... }; return 0 end
          end
          for name, value in pairs(consts) do m[name] = value end
          m.log = function(s) m.logs[#m.logs + 1] = s end
          mhfu = m
        end"""
    )
    build(
        lua_runtime.table_from(list(api.funcs)),
        lua_runtime.table_from({constant.name: constant.value for constant in api.consts}),
        lua_runtime.execute(addresses.render_lua(addresses.table())),
    )
    return lua_runtime
