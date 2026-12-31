# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hook table's rules (hooks.toml) over its rows, that every install goes through a row,
and, with MHFU_DATA, that each code row's site holds what it displaces and each slot the game
binary holds its original; the rules over the words the rows build are in
test_hook_contracts.py."""

import re
from pathlib import Path

import pytest
from mhfu import addresses, own_species
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu.mips import decode
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
TABLE = tool.load(FRAMEWORK / "hooks.toml")
ADDRESSES = addresses.table()
CODE_TYPES = ("fn", "code")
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


def _value(key: str) -> addresses.Address | addresses.Field:
    """An address key, or a STRUCT.FIELD."""
    struct, _, field = key.partition(".")
    return ADDRESSES.structs[struct].fields[field] if field else ADDRESSES.addresses[key]


def _site(hook: tool.Hook) -> int:
    return 0 if hook.field_site else int(_value(hook.site))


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


@pytest.mark.parametrize("hook", _rows("detour"), ids=_ids)
def test_r2_a_detour_displaces_no_branch_or_jump(hook: tool.Hook) -> None:
    moved = [decode(word, _site(hook) + 4 * index) for index, word in enumerate(hook.displaced)]
    assert not any(ins.isBranch() or ins.isJump() for ins in moved), "its wrapper runs them"


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_r4_a_slot_swap_is_data_and_a_patch_is_code(hook: tool.Hook) -> None:
    site_type = _value(hook.site).type
    if hook.kind == "vtable":
        assert (hook.code, hook.when) == ("data", "now")
        assert site_type not in CODE_TYPES and _value(hook.slot).type == "ptr"
    else:
        assert hook.code != "data" and site_type in CODE_TYPES
    for key in filter(None, (hook.callee, hook.original)):
        assert _value(key).type == "fn"


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_r5_every_key_exists(hook: tool.Hook) -> None:
    for key in filter(None, (hook.site, hook.slot, hook.callee, hook.original)):
        _value(key)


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
    assert callers - {"src/core/hooks.cpp"} == set()


@pytest.mark.parametrize("hook", _rows(), ids=_ids)
def test_a_row_is_installed_by_its_module(hook: tool.Hook) -> None:
    users = {path for path, text in SOURCES.items() if re.search(rf"\b{hook.symbol}\b", text)}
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


@pytest.fixture(scope="module")
def code(game: Extracted) -> dict[str, Image]:
    return dict(game.code())


@pytest.mark.parametrize("hook", _rows("word", "call", "detour"), ids=_ids)
def test_a_rows_site_holds_what_it_displaces(hook: tool.Hook, code: dict[str, Image]) -> None:
    site = _site(hook)
    images = [
        image
        for name, image in code.items()
        if site in image and (name == "eboot") == (hook.code == "eboot")
    ]
    if hook.code == "overlay" and not images:
        pytest.skip("mhfu does not load this overlay statically")
    if len(images) > 1:  # the monsters' overlays share their addresses
        images = [code[own_species.FAMILY_OVERLAY]]
    (image,) = images
    words = [image.u32(site + 4 * index) for index in range(hook.word_count)]
    found = [decode(word, site + 4 * index) for index, word in enumerate(words)]
    if hook.kind == "call":
        (call,) = found
        assert call.isJumpWithAddress() and call.doesLink(), call.disassemble()
        assert call.getInstrIndexAsVram() == int(_value(hook.callee))
    else:
        assert words == list(hook.displaced), [ins.disassemble() for ins in found]


@pytest.mark.parametrize("hook", _rows("vtable"), ids=_ids)
def test_a_slot_the_game_binary_holds_names_its_original(
    hook: tool.Hook, code: dict[str, Image]
) -> None:
    if hook.field_site:
        pytest.skip("the slot is in a struct the game allocates")
    slot = _site(hook) + int(_value(hook.slot))
    images = [image for image in code.values() if slot in image]
    if not images:
        pytest.skip("no binary mhfu loads statically holds the slot")
    (image,) = images
    assert hook.original, f"the slot holds {image.u32(slot):#010x}: name it as original"
    assert image.u32(slot) == int(_value(hook.original))
