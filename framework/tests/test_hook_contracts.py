# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Each row of hooks.toml installed on the host as the PRX installs it, its stub run in unicorn
against the code it hooks (harness.py), the builder its rendered row names, and the rules R2 and
R3 over the words it built. Synthetic rows give each wrap shape a row of every kind it fits."""

import ctypes
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from mhfu.mips import Gpr, decode, writes
from modkit_testing import mips as asm
from modkit_testing import scripts
from rabbitizer import InstrId, Instruction

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
harness = scripts.load(FRAMEWORK / "tests" / "harness.py")
Status = tool.Status
WRAP_WORDS = 32  # MHFU_WRAP_WORDS
CAP = 1024  # a builder's place where the PRX's size is not exported

# the machine: user RAM, with the test's own code and data above every row's site
USER = int(addresses.USER_RAM)
RAM = (USER, int(addresses.USER_RAM_END) - USER)
PRE, POST, CALL, BRAIN = (USER + 0x400000 + 0x100 * index for index in range(4))
ORIGINAL, CALLER, VTABLE, SKEL = (USER + 0x410000 + 0x10000 * index for index in range(4))
TEST_SITES = {
    "SLOT": USER + 0x450000,
    "CALL_SITE": USER + 0x460000,
    "CALLEE": USER + 0x470000,
    "DETOUR_SITE": USER + 0x480000,
    "NONE": 0,
}
DATA, PLACE, STACK = USER + 0x500000, USER + 0x680000, USER + 0x7F0000
CONFIG, MOVES, CHARGE, RET = (USER + 0x600000 + 0x10000 * index for index in range(4))
REGISTERS = {
    **{reg: DATA + 0x1000 * index for index, reg in enumerate(asm.GPRS) if reg != "zero"},
    "sp": STACK,
}
JOINT_SCRATCH = ("t0", "t1", "t2", "t3", "t4", "t5")  # joint_fix.cpp: written before read
DELAY = asm.addiu("s3", "s3", 1)  # the word after a one-word patch: its J's delay slot
# rabbitizer's doesStore misses the VFPU stores
VFPU_STORES = {
    InstrId.r4000allegrex_sv_s,
    InstrId.r4000allegrex_sv_q,
    InstrId.r4000allegrex_svl_q,
    InstrId.r4000allegrex_svr_q,
}
EM_FALLBACK = ("em_vhook.ai", "em_vhook.act", "em_vhook.events")  # j original when it outgrows


def _synthetic() -> dict[str, dict[str, Any]]:
    """A row per wrap shape and kind it fits, on the test's own sites."""
    sites: dict[str, dict[str, Any]] = {
        "vtable": {"site": "TEST_SLOT", "slot": "TEST.NONE", "when": "now", "code": "data"},
        "call": {"site": "TEST_CALL_SITE", "callee": "TEST_CALLEE", "when": "quiet"},
        "detour": {
            "site": "TEST_DETOUR_SITE",
            "when": "quiet",
            "displaced": [asm.addiu("sp", "sp", -0x20), asm.sw("ra", 0x1C, "sp")],
        },
    }
    common = {"code": "eboot", "thread": "game", "args": 4, "module": "framework"}
    return {
        f"shape_{kind}_{stub.removeprefix('wrap.')}": {**common, "kind": kind, "stub": stub, **site}
        for kind, site in sites.items()
        for stub, shape in tool.WRAPS.items()
        if shape.call == (kind != "detour")
    }


TABLE = tool.load(FRAMEWORK / "hooks.toml") + tool.parse({"hook": _synthetic()})
ID = {hook.name: index for index, hook in enumerate(TABLE)}
ROWS = tool.render_rows(TABLE)

SHIM = """
#include <string.h>
#include "em_vhook_stubs.h"
static emv_inputs_t g_inputs;
extern "C" const void *contract_em_inputs(uint32_t config, uint32_t return_stub, uint32_t brain,
                                          uint32_t moves, uint32_t charge)
{
    g_inputs = {config, return_stub, brain, moves, charge};
    return &g_inputs;
}
extern "C" int contract_ret_stub(uint32_t *out) { return emv_build_ret_stub(out); }
extern "C" int contract_cap(const char *stub)
{
    if (!strcmp(stub, "em_vhook.ai")) return STUB_AI_INSNS;
    if (!strcmp(stub, "em_vhook.act")) return STUB_ACT_INSNS;
    if (!strcmp(stub, "em_vhook.events")) return STUB_EVT_INSNS;
    if (!strcmp(stub, "em_vhook.query")) return STUB_QRY_INSNS;
    return 0;
}
"""


class Target(ctypes.Structure):
    _fields_ = [
        ("owner", ctypes.c_char_p),
        ("pre", ctypes.c_void_p),
        ("post", ctypes.c_void_p),
        ("call", ctypes.c_uint32),
        ("base", ctypes.c_uint32),
        ("at", ctypes.POINTER(ctypes.c_uint32)),
        ("cap", ctypes.c_int),
        ("inputs", ctypes.c_void_p),
    ]


@pytest.fixture(scope="module")
def lib(host_compile: Callable[..., None], tmp_path_factory: pytest.TempPathFactory) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("contracts")
    (gen / "hooks.gen.h").write_text(tool.render_ids(TABLE), encoding="utf-8")
    (gen / "hooks.gen.inc").write_text(ROWS, encoding="utf-8")
    (gen / "shim.cpp").write_text(SHIM, encoding="utf-8")
    header = addresses.RENDER["c"](addresses.table()) + "".join(
        f"#define MHFU_TEST_{name} {value:#x}u\n" for name, value in TEST_SITES.items()
    )
    out = gen / "lib.so"
    sources = [
        FRAMEWORK / "src/core/hooks.cpp",
        FRAMEWORK / "src/core/wrap.cpp",
        FRAMEWORK / "src/core/joint_fix.cpp",
        FRAMEWORK / "modules/monster-ai/src/em_vhook_stubs.cpp",
        FRAMEWORK / "tests/hooks_host.cpp",
        gen / "shim.cpp",
    ]
    host_compile(sources, "-shared", "-fPIC", "-O1", f"-I{gen}", "-o", str(out), header=header)
    lib = ctypes.CDLL(str(out))
    u32 = ctypes.c_uint32
    words = ctypes.POINTER(u32)
    lib.host_peek.restype = u32
    lib.host_peek.argtypes = [u32]
    lib.host_poke.argtypes = [u32, u32]
    lib.host_cave.restype = u32
    lib.host_cave.argtypes = [ctypes.POINTER(words)]
    lib.mhfu_hook_install.argtypes = [ctypes.c_int, ctypes.POINTER(Target)]
    lib.mhfu_hook_address.restype = u32
    lib.mhfu_hook_address.argtypes = [ctypes.c_int, u32]
    lib.mhfu_wrap_emit_common.argtypes = [words, ctypes.c_int, u32]
    lib.contract_em_inputs.restype = ctypes.c_void_p
    lib.contract_em_inputs.argtypes = [u32] * 5
    lib.contract_ret_stub.argtypes = [words]
    lib.contract_cap.argtypes = [ctypes.c_char_p]
    for name in tool.BUILDERS.values():
        getattr(lib, name).restype = u32
        getattr(lib, name).argtypes = [u32, ctypes.POINTER(Target)]
    return lib


@dataclass
class Built:
    """A row installed: the words it wrote at its site and the code its stub is in, by address
    in the machine."""

    status: int
    site: int
    patch: list[int]
    stub: int = 0
    code: dict[int, list[int]] = field(default_factory=dict)

    def words(self) -> list[int] | None:
        """The stub alone, up to its final jump's delay slot; None for a C function."""
        starts = [start for start in self.code if start <= self.stub]
        if not starts:
            return None
        start = max(starts)
        words = self.code[start][(self.stub - start) // 4 :]
        while len(words) > 2 and words[-1] == words[-2] == asm.NOP:
            words = words[:-1]
        return words


def _address(key: str) -> int:
    """An address key, a STRUCT.FIELD offset, or one of the test's own (TEST_SITES)."""
    struct, _, name = key.partition(".")
    if struct == "TEST" or key.startswith("TEST_"):
        return TEST_SITES[name or key.removeprefix("TEST_")]
    table = addresses.table()
    return int(table.structs[struct].fields[name] if name else table.addresses[key])


def _original(hook: Any) -> int:
    """What a slot holds before any install: the row's original, else the test's."""
    return _address(hook.original) if hook.original else ORIGINAL


def _site_words(hook: Any) -> list[int]:
    """The two words at a code row's site the row expects."""
    if hook.kind == "call":
        return [asm.jal(_address(hook.callee)), asm.NOP]
    return [*hook.displaced, DELAY][:2]


def _target(lib: ctypes.CDLL, hook: Any, at: Any, cap: int) -> Target:
    """What the row's installing site hands over, with the test's helpers."""
    helpers = hook.helpers
    fields: dict[str, Any] = {"owner": b"contract", "base": VTABLE if "base" in helpers else 0}
    fields |= {name: value for name, value in (("pre", PRE), ("post", POST)) if name in helpers}
    if "call" in helpers:
        fields["call"] = CALL
    if at is not None:
        fields |= {"at": at, "cap": cap}
    if "at" in helpers:
        fields["inputs"] = (
            SKEL
            if hook.stub == "joint_fix"
            else lib.contract_em_inputs(CONFIG, RET, BRAIN, MOVES, CHARGE)
        )
    return Target(**fields)


def _cap(lib: ctypes.CDLL, hook: Any) -> int:
    """The words the PRX gives a builder's stub, or room enough where it is not exported."""
    return int(lib.contract_cap(hook.stub.encode())) or CAP


def _build(lib: ctypes.CDLL, hook: Any, cap: int | None = None, place: bool = False) -> Built:
    """Installs `hook` alone, its site holding what the row expects (a slot: _original), and maps
    the stub into the machine; `place` builds a slot wrapper in place, `cap` sizes the place."""
    lib.mhfu_hook_init()
    lib.host_reset()
    site = int(lib.mhfu_hook_address(ID[hook.name], VTABLE if hook.field_site else 0))
    expected = [_original(hook)] if hook.kind == "vtable" else _site_words(hook)
    for index, word in enumerate(expected):
        lib.host_poke(site + 4 * index, word)
    in_place = "at" in hook.helpers or place
    size = cap or (WRAP_WORDS if place else _cap(lib, hook))
    buffer = (ctypes.c_uint32 * size)()
    target = _target(lib, hook, buffer if in_place else None, size)
    status = int(lib.mhfu_hook_install(ID[hook.name], ctypes.byref(target)))
    lib.mhfu_hook_land_queued()
    patch = [int(lib.host_peek(site + 4 * index)) for index in range(hook.word_count)]
    built = Built(status, site, patch)
    host_place = ctypes.addressof(buffer) & 0xFFFFFFFF
    if hook.kind == "vtable":
        built.stub = patch[0]
        if patch[0] == host_place:
            built.stub = built.patch[0] = PLACE
    else:
        built.stub = (site & 0xF0000000) | (patch[0] & 0x03FFFFFF) << 2
        if built.stub & 0x0FFFFFFF == host_place & 0x0FFFFFFF:
            built.stub, built.patch[0] = PLACE, patch[0] & 0xFC000000 | (PLACE & 0x0FFFFFFF) >> 2
    if in_place:
        built.code[PLACE] = list(buffer)
    cave = ctypes.POINTER(ctypes.c_uint32)()
    cave_base = int(lib.host_cave(ctypes.byref(cave)))
    if lib.host_cave_used():
        built.code[cave_base] = [cave[index] for index in range(lib.host_cave_used())]
    return built


def _ret(lib: ctypes.CDLL) -> list[int]:
    out = (ctypes.c_uint32 * 4)()
    return list(out[: lib.contract_ret_stub(out)])


def _contract(lib: ctypes.CDLL, hook: Any, built: Built, brain: bool = True) -> harness.Contract:
    """The row's stub against what it stands for: what a slot held (for call_only: the target's
    function), a call's callee, a detour's or word's displaced words, or for a function row the
    target's function called at the site; `brain` when an em ai stub calls the brain."""
    original = _original(hook)
    traps = [harness.Trap(original, 0x12345678), harness.Trap(CALL, 0x2468ACE0)]
    traps += [harness.Trap(BRAIN), harness.Trap(PRE, regs=True), harness.Trap(POST, regs=True)]
    patched: dict[int, list[int]] = {**built.code, RET: _ret(lib)}
    keeps: tuple[str, ...] = harness.KEPT + harness.RESULTS
    if hook.kind == "vtable":
        caller = [asm.lui("t9", asm.hi(built.site)), asm.lw("t9", asm.lo(built.site), "t9")]
        caller += [asm.jalr("t9"), asm.NOP]
        entry, end, pc = CALLER, CALLER + 16, original
        stands_for = CALL if "call" in hook.helpers else original
        unpatched = {CALLER: caller, built.site: [stands_for]}
        patched |= {CALLER: caller, built.site: built.patch}
    elif hook.stub == "function":
        entry, end, pc = CALLER, CALLER + 8, built.site
        unpatched = {CALLER: [asm.jal(CALL), asm.NOP]}
        patched |= {CALLER: [asm.jal(built.site), asm.NOP], built.site: built.patch}
    else:
        words = _site_words(hook)
        entry, end, pc = built.site, built.site + 8, built.site
        if hook.kind == "call":
            callee = _address(hook.callee)
            traps.append(harness.Trap(callee, 0x13579BDF))
            if "call" in hook.helpers:
                words = [asm.jal(CALL), asm.NOP]
        else:
            keeps = harness.EVERY
        if hook.stub == "joint_fix":
            end = int(addresses.JOINT_BUILDER_RESUME)
            keeps = tuple(reg for reg in harness.EVERY if reg not in JOINT_SCRATCH)
        unpatched = {built.site: words}
        patched |= {built.site: built.patch + words[len(built.patch) :]}
    helpers: dict[int, int | None] = {
        address: pc for name, address in (("pre", PRE), ("post", POST)) if name in hook.helpers
    }
    if hook.stub == "em_vhook.ai" and brain:
        helpers[BRAIN] = None
    return harness.Contract(
        entry=entry,
        end=end,
        args=hook.args,
        registers=REGISTERS,
        unpatched=unpatched,
        patched=patched,
        traps=traps,
        helpers=helpers,
        keeps=keeps,
        memory=[RAM],
    )


def _ids(hook: Any) -> str:
    return str(hook.name)


def _instructions(words: list[int]) -> list[Instruction]:
    return [decode(word, PLACE + 4 * index) for index, word in enumerate(words)]


def _returns(words: list[int]) -> list[int]:
    """Where the stub leaves: its jumps that do not link (calls come back)."""
    return [
        index
        for index, instruction in enumerate(_instructions(words))
        if instruction.isJump() and not instruction.doesLink()
    ]


def _branches(words: list[int]) -> list[str]:
    return [ins.disassemble() for ins in _instructions(words) if ins.isBranch()]


@pytest.mark.parametrize("hook", TABLE, ids=_ids)
def test_a_rows_stub_keeps_the_contract(lib: ctypes.CDLL, hook: Any) -> None:
    built = _build(lib, hook)
    assert built.status == Status.OK
    result = harness.check(_contract(lib, hook, built))
    assert result.problems == []
    assert built.stub in result.reached or hook.stub == "function"


SLOT_SHAPES = [hook for hook in TABLE if hook.kind == "vtable" and hook.stub in tool.WRAPS]


@pytest.mark.parametrize("hook", SLOT_SHAPES, ids=_ids)
def test_a_slot_wrapper_built_in_place_keeps_the_contract(lib: ctypes.CDLL, hook: Any) -> None:
    built = _build(lib, hook, place=True)
    assert (built.status, built.stub) == (Status.OK, PLACE)
    assert harness.check(_contract(lib, hook, built)).problems == []


@pytest.mark.parametrize("stub", EM_FALLBACK)
def test_an_em_stub_that_outgrows_its_place_falls_back_to_the_original(
    lib: ctypes.CDLL, stub: str
) -> None:
    hook = next(hook for hook in TABLE if hook.stub == stub)
    built = _build(lib, hook, cap=2)
    assert (built.status, built.code[PLACE]) == (Status.OK, [asm.j(ORIGINAL), asm.NOP])
    assert harness.check(_contract(lib, hook, built, brain=False)).problems == []


def test_an_em_query_that_outgrows_its_place_is_refused(lib: ctypes.CDLL) -> None:
    hook = next(hook for hook in TABLE if hook.stub == "em_vhook.query")
    built = _build(lib, hook, cap=2)
    assert (built.status, built.patch) == (Status.NOSPACE, [ORIGINAL])


def _builder_named(hook: Any) -> str:
    """The builder the rendered row hands hooks.cpp, "0" for none."""
    lines = ROWS.splitlines()
    (row,) = [line for line in lines if line.startswith(f'{{ "{hook.name}", ')]
    match = re.search(r", (\w+) },$", row)
    assert match, row
    return match.group(1)


@pytest.mark.parametrize("hook", TABLE, ids=_ids)
def test_a_rows_stub_is_what_its_builder_builds(lib: ctypes.CDLL, hook: Any) -> None:
    name = _builder_named(hook)
    if name == "0":
        assert hook.stub in tool.WRAPS, "no builder: hooks.cpp wraps"
        return
    built = _build(lib, hook)
    cap = _cap(lib, hook)
    buffer = (ctypes.c_uint32 * cap)()
    target = _target(lib, hook, buffer if "at" in hook.helpers else None, cap)
    stub = int(getattr(lib, name)(ORIGINAL, ctypes.byref(target)))
    if "at" in hook.helpers:
        assert stub == ctypes.addressof(buffer) & 0xFFFFFFFF
        assert list(buffer) == built.code[PLACE]
    else:
        assert stub == built.stub == CALL


@pytest.mark.parametrize("hook", TABLE, ids=_ids)
def test_r2_every_stub_is_branchless_but_its_final_jump(lib: ctypes.CDLL, hook: Any) -> None:
    if hook.kind == "detour":  # its wrapper runs them elsewhere
        moved = _instructions(list(hook.displaced))
        assert not any(ins.isBranch() or ins.isJump() for ins in moved)
    words = _build(lib, hook).words()
    if words is None:
        assert hook.kind == "word", "a C function is only jumped to"
        return
    assert _branches(words) == []
    assert _returns(words) == [len(words) - 2]


def test_r2_the_wrappers_routines_are_branchless(lib: ctypes.CDLL) -> None:
    out = (ctypes.c_uint32 * 256)()
    words = list(out[: lib.mhfu_wrap_emit_common(out, 256, PLACE)])
    assert _branches(words) == []
    assert _returns(words)[-1] == len(words) - 2 and len(_returns(words)) == 2


@pytest.mark.parametrize(
    "word", [0x49000003, 0x49010003, 0x49020003, 0x49030003, 0x45000003, 0x10400003]
)
def test_r2_sees_vfpu_fpu_and_cpu_branches(word: int) -> None:
    assert _branches([word])


CONSTRUCTION = [hook for hook in TABLE if hook.thread == "construction"]


@pytest.mark.parametrize("hook", CONSTRUCTION, ids=_ids)
def test_r3_a_construction_stub_keeps_off_the_stack(lib: ctypes.CDLL, hook: Any) -> None:
    words = _build(lib, hook).words()
    assert words is not None
    stores = [
        ins.disassemble()
        for ins in _instructions(words)
        if ins.doesStore() or ins.uniqueId in VFPU_STORES or writes(ins, Gpr.sp)
    ]
    assert stores == [], "that thread's stack lies inside the PRX"


def test_r3_sees_a_wrappers_frame_and_a_vfpu_store(lib: ctypes.CDLL) -> None:
    wrapper = _build(lib, next(hook for hook in TABLE if hook.stub in tool.WRAPS)).words()
    assert wrapper is not None and any(writes(ins, Gpr.sp) for ins in _instructions(wrapper))
    assert decode(0xF8800000, PLACE).uniqueId in VFPU_STORES  # sv.q
