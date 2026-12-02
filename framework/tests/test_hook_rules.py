# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hook table's rules R1-R6 (hooks.toml), over its rows and the words their builders emit,
and that every install goes through a row."""

import ctypes
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu import addresses
from mhfu.mips import Gpr, decode, writes
from modkit_testing import scripts
from rabbitizer import InstrId, Instruction

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
TABLE = tool.load(FRAMEWORK / "hooks.toml")
ADDRESSES = addresses.table()
CODE_TYPES = ("fn", "code")
# rabbitizer's doesStore misses the VFPU stores
VFPU_STORES = {
    InstrId.r4000allegrex_sv_s,
    InstrId.r4000allegrex_sv_q,
    InstrId.r4000allegrex_svl_q,
    InstrId.r4000allegrex_svr_q,
}
SOURCES = {
    path: path.read_text(encoding="utf-8")
    for pattern in ("*.c", "*.cpp", "*.h")
    for path in FRAMEWORK.rglob(pattern)
    if path.relative_to(FRAMEWORK).parts[0] not in ("build", "third_party")
}
# the calls the table replaced
INSTALL_CALL = re.compile(r"\bmhfu_hook_(?:vtable|word|word_when_quiet|call|detour|detour_now)\(")
# a comparison with a patch's own words: `x == mips_j(...)`, `MIPS_NOP != x`
PATCH_WORD = r"(?:mips_j(?:al)?\s*\([^;]*\)|MIPS_NOP\b)"
READBACK = re.compile(rf"(?:==|!=)\s*{PATCH_WORD}|{PATCH_WORD}\s*(?:==|!=)")
MODULE_DIRS = {
    "framework": "src",
    "monster-ai": "modules/monster-ai",
    "village-npc": "modules/village-npc",
}

# where the stubs are built: one 256 MB region, as in the PRX
BASE = int(ADDRESSES.addresses["USER_RAM"]) + 0x100000
COMMON, HELPER, ORIGINAL, BLOCK = BASE + 0x1000, BASE + 0x2000, BASE + 0x3000, BASE + 0x4000

SHIM = """
#include <string.h>
#include "wrap.h"
#include "em_vhook_stubs.h"

/* one wrapper from scalars: the helpers are addresses, as the PRX's are */
extern "C" int rule_wrap(uint32_t *out, int cap, uint32_t base, uint32_t common, uint32_t pre,
                         uint32_t post, uint32_t call, uint32_t pc, const uint32_t *tail,
                         int tail_count)
{
    mhfu_wrap_t spec = {};
    spec.pre = (mhfu_wrap_fn)(uintptr_t)pre;
    spec.post = (mhfu_wrap_fn)(uintptr_t)post;
    spec.call = call;
    spec.pc = pc;
    for (int index = 0; index < tail_count; index++) spec.tail[index] = tail[index];
    spec.tail_count = tail_count;
    spec.resume = tail_count ? pc + 8 : 0;
    return mhfu_wrap_emit(out, cap, base, common, &spec);
}

/* em_vhook's builders by slot, each with a block and an original; 0 for no such slot */
extern "C" int rule_em(const char *slot, uint32_t *out, uint32_t block, uint32_t original,
                       int *overflow)
{
    uint32_t ret = block + 0x100;
    if (!strcmp(slot, "ai"))
        return emv_build_ai_stub(out, STUB_AI_INSNS, block, original, ret, ret + 4, overflow);
    if (!strcmp(slot, "act"))
        return emv_build_act_stub(out, STUB_ACT_INSNS, block, original, ret, overflow);
    if (!strcmp(slot, "events"))
        return emv_build_events_stub(out, STUB_EVT_INSNS, block, original, ret, overflow);
    if (!strcmp(slot, "query"))
        return emv_build_query_stub(out, STUB_QRY_INSNS, block, original, ret, overflow);
    return 0;
}
"""


def _value(key: str) -> addresses.Address | addresses.Field:
    """An address key, or a STRUCT.FIELD."""
    struct, _, field = key.partition(".")
    return ADDRESSES.structs[struct].fields[field] if field else ADDRESSES.addresses[key]


def _site(hook: tool.Hook) -> int:
    return 0 if hook.field_site else int(_value(hook.site))


def _instructions(words: list[int]) -> list[Instruction]:
    return [decode(word, BASE + 4 * index) for index, word in enumerate(words)]


def _returns(words: list[int]) -> list[int]:
    """Where the stub leaves: its jumps that do not link (calls come back)."""
    return [
        index
        for index, instruction in enumerate(_instructions(words))
        if instruction.isJump() and not instruction.doesLink()
    ]


def _branches(words: list[int]) -> list[str]:
    return [ins.disassemble() for ins in _instructions(words) if ins.isBranch()]


class Builders:
    """Each row's stub as its builder emits it; `None` for a C function, which no rule reads."""

    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib

    def common(self) -> list[int]:
        out = (ctypes.c_uint32 * 256)()
        return list(out[: self.lib.mhfu_wrap_emit_common(out, 256, COMMON)])

    def build(self, hook: tool.Hook) -> list[int] | None:
        out, overflow = (ctypes.c_uint32 * 1024)(), ctypes.c_int(0)
        family, _, shape = hook.stub.partition(".")
        if family == "wrap":
            spec = tool.WRAPS[hook.stub]
            tail = (ctypes.c_uint32 * 2)(*hook.displaced) if hook.kind == "detour" else None
            call = int(_value(hook.callee)) if hook.callee else ORIGINAL if spec.call else 0
            count = self.lib.rule_wrap(
                out,
                64,
                BASE,
                COMMON,
                HELPER if spec.pre else 0,
                HELPER if spec.post else 0,
                call,
                _site(hook) or ORIGINAL,
                tail,
                2 if tail else 0,
            )
        elif family == "em_vhook":
            count = self.lib.rule_em(shape.encode(), out, BLOCK, ORIGINAL, ctypes.byref(overflow))
        elif family == "joint_fix":
            count = self.lib.mhfu_joint_fix_emit(out, 1024, BLOCK)
        elif family == "function":
            return None
        else:
            raise AssertionError(f"{hook.name}: no builder {hook.stub!r}")
        assert count > 0 and not overflow.value, f"{hook.name}: {hook.stub} does not build"
        return list(out[:count])


@pytest.fixture(scope="module")
def builders(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> Builders:
    shim = tmp_path_factory.mktemp("rules") / "shim.cpp"
    shim.write_text(SHIM, encoding="utf-8")
    lib = host_lib("src/core/wrap.cpp", "src/core/joint_fix.cpp", str(shim))
    words = ctypes.POINTER(ctypes.c_uint32)
    lib.mhfu_wrap_emit_common.argtypes = [words, ctypes.c_int, ctypes.c_uint32]
    lib.mhfu_joint_fix_emit.argtypes = [words, ctypes.c_int, ctypes.c_uint32]
    u32 = ctypes.c_uint32
    lib.rule_wrap.argtypes = [words, ctypes.c_int, *[u32] * 6, words, ctypes.c_int]
    lib.rule_em.argtypes = [ctypes.c_char_p, words, u32, u32, ctypes.POINTER(ctypes.c_int)]
    return Builders(lib)


def _rows(*kinds: str) -> list[tool.Hook]:
    return [hook for hook in TABLE if not kinds or hook.kind in kinds]


def _ids(hook: tool.Hook) -> str:
    return hook.name


@pytest.mark.parametrize("hook", _rows("word", "call", "detour"), ids=_ids)
def test_r1_code_written_at_once_says_why_it_is_cold(hook: tool.Hook) -> None:
    if hook.when == "now":
        assert hook.code == "eboot" and hook.jit_cold, "the JIT ignores a write to warm code"
    if hook.when == "overlay_load":
        assert hook.code == "overlay", "only an overlay is cold as it loads"
    if hook.code == "overlay":
        assert hook.when == "overlay_load", "an overlay reload wipes the patch"


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_r2_every_stub_is_branchless_but_its_final_jump(
    hook: tool.Hook, builders: Builders
) -> None:
    if hook.kind == "detour":  # its wrapper runs them elsewhere
        moved = _instructions(list(hook.displaced))
        assert not any(ins.isBranch() or ins.isJump() for ins in moved)
    words = builders.build(hook)
    if words is None:
        assert hook.kind == "word", "a C function is only jumped to"
        return
    assert _branches(words) == []
    assert _returns(words) == [len(words) - 2]


def test_r2_the_wrappers_routines_are_branchless(builders: Builders) -> None:
    words = builders.common()
    assert _branches(words) == []
    assert _returns(words)[-1] == len(words) - 2 and len(_returns(words)) == 2


@pytest.mark.parametrize(
    "word", [0x49000003, 0x49010003, 0x49020003, 0x49030003, 0x45000003, 0x10400003]
)
def test_r2_sees_vfpu_fpu_and_cpu_branches(word: int) -> None:
    assert _branches([word])


CONSTRUCTION = [hook for hook in TABLE if hook.thread == "construction"]


@pytest.mark.parametrize("hook", CONSTRUCTION, ids=_ids)
def test_r3_a_construction_stub_keeps_off_the_stack(hook: tool.Hook, builders: Builders) -> None:
    words = builders.build(hook)
    assert words is not None
    stores = [
        ins.disassemble()
        for ins in _instructions(words)
        if ins.doesStore() or ins.uniqueId in VFPU_STORES or writes(ins, Gpr.sp)
    ]
    assert stores == [], "that thread's stack lies inside the PRX"


def test_r3_sees_a_wrappers_frame_and_a_vfpu_store(builders: Builders) -> None:
    wrapper = builders.build(next(hook for hook in TABLE if hook.stub.startswith("wrap.")))
    assert wrapper is not None and any(writes(ins, Gpr.sp) for ins in _instructions(wrapper))
    assert decode(0xF8800000, BASE).uniqueId in VFPU_STORES  # sv.q


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_r4_a_slot_swap_is_data_and_a_patch_is_code(hook: tool.Hook) -> None:
    site_type = _value(hook.site).type
    if hook.kind == "vtable":
        assert (hook.code, hook.when) == ("data", "now")
        assert site_type not in CODE_TYPES and _value(hook.slot).type == "ptr"
    else:
        assert hook.code != "data" and site_type in CODE_TYPES
    if hook.callee:
        assert _value(hook.callee).type == "fn"


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_r5_every_key_exists_and_every_builder_builds(hook: tool.Hook, builders: Builders) -> None:
    for key in filter(None, (hook.site, hook.slot, hook.callee)):
        _value(key)
    builders.build(hook)


def test_r6_no_code_reads_a_patched_word_back() -> None:
    hits = [
        f"{path.relative_to(FRAMEWORK)}:{number}"
        for path, text in SOURCES.items()
        for number, line in enumerate(text.splitlines(), 1)
        if READBACK.search(line) and "noreadback" not in line
    ]
    assert hits == [], "a read of a patched word returns the JIT's marker"


@pytest.mark.parametrize(
    "line", ["if (built && word0 == mips_j(built))", "MIPS_NOP != WORD(addr + 4)"]
)
def test_r6_sees_a_readback(line: str) -> None:
    assert READBACK.search(line)


def test_no_site_installs_around_the_table() -> None:
    callers = {
        path.relative_to(FRAMEWORK).as_posix()
        for path, text in SOURCES.items()
        if path.suffix != ".h" and INSTALL_CALL.search(text)
    }
    assert callers - {"src/core/hooks.cpp"} == {hook.direct for hook in TABLE if hook.direct}


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_a_row_is_installed_by_its_module(hook: tool.Hook) -> None:
    users = {path for path, text in SOURCES.items() if re.search(rf"\b{hook.symbol}\b", text)}
    if hook.direct:
        assert not users
        return
    module = FRAMEWORK / MODULE_DIRS.get(hook.module, hook.module)
    assert users and all(path.is_relative_to(module) for path in users)


def test_no_two_rows_patch_one_word() -> None:
    spans = sorted(
        (_site(hook) + (int(_value(hook.slot)) if hook.slot else 0), hook.word_count, hook.name)
        for hook in TABLE
        if not hook.field_site
    )
    for (start, count, name), (following, _, other) in zip(spans, spans[1:], strict=False):
        assert start + 4 * count <= following, f"{name} and {other} overlap"
