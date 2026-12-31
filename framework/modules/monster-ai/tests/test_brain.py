# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The memory-stick AI scripts' pure parts (src/brain_logic.h) on the host, against the
Python producer: stick containers come from `mhfu_ai_script.container.container`, from a tiny
synthetic program and, with MHFU_DATA, from em75's and em01's lifted ones. Also where a container
stages: the raw window or a user-partition block, relocation to a block's address, and the head
read alone that lets a reinstall of the live script stage nothing."""

import ctypes
import re
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mhfu_ai_script as script
import pytest
from mhfu import addresses, files
from mhfu.testing import words_text
from mhfu_ai_script import asm, ir, lift
from mhfu_ai_script.container import Container, container
from mhfu_ai_script.testing import two_header_program

MODULE = Path(__file__).parents[1]
ERRORS = {
    match[1]: int(match[2])
    for match in re.finditer(
        r"MHFU_BRAIN_E_(\w+)\s*=\s*(-\d+)",
        (MODULE / "include" / "mhfu" / "brain.h").read_text(encoding="utf-8"),
    )
}
LOAD = int(addresses.INJECT_XRAM) + 0x1040
OTHER = LOAD + 0x20000
USER = int(addresses.MAIN_RAM) + 0x800000  # the user partition's first byte
HEAD = USER + 0x123400  # a partition block's head
PART_LOADS = [USER + 0x40, HEAD + 0x40, int(addresses.USER_RAM_END) - 0x200000 + 0x40]
RAW, PART = 1, 2
WORDS = int(addresses.SCRIPT_HEADERS.count or 0)
JUNK = 0x12345678


class View(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint32)
        for name in "row id image size relocs nrelocs patches npatches".split()
    ]


@pytest.fixture(scope="module")
def lib(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("modules/monster-ai/tests/brain_host.cpp")
    u8p, u32, u32p = (
        ctypes.POINTER(ctypes.c_uint8),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    )
    view, chars = ctypes.POINTER(View), ctypes.c_char_p
    lib.brain_host_check.argtypes = [chars, u32, u32, view]
    lib.brain_host_head.argtypes = [chars, u32, u32, view]
    lib.brain_host_same.argtypes = [view, view]
    lib.brain_host_relocate.argtypes = [chars, view, u32]
    lib.brain_host_patch.argtypes = [chars, view, u32, u8p, u32, u32, u32, u32p]
    lib.brain_host_unpatch.argtypes = [chars, view, u32, u8p]
    lib.brain_host_follow.argtypes = [ctypes.c_int, chars, view, u32, u8p, u32, u32, u32, u32p]
    lib.brain_host_in_image.restype = u32
    lib.brain_host_in_image.argtypes = [u8p, u32, u32]
    lib.brain_host_error.restype = chars
    lib.brain_host_stage.argtypes = [ctypes.c_int, u32, u32p]
    lib.brain_host_stage_max.restype = u32
    lib.brain_host_stage_name.restype = chars
    return lib


# ---- stick containers from Python's producer


@dataclass(frozen=True)
class Built:
    prog: ir.Program
    stick: bytes
    box: Container

    @property
    def header_address(self) -> int:
        """Where the game keeps the row's header words."""
        return int(addresses.SCRIPT_HEADERS) + self.prog.row * int(addresses.SPECIES.stride)

    def native(self) -> list[int]:
        """The row as the game loads it: each map type's native header."""
        words = [0] * WORDS
        for header in self.prog.headers():
            for variant in header.variants:
                words[variant] = header.address
        return words

    def placed(self, load: int) -> Container:
        return Container.read(self.box.place(load))


@pytest.fixture(scope="module", params=["tiny", 75, 1])
def built(request: pytest.FixtureRequest) -> Built:
    if request.param == "tiny":
        prog, img = two_header_program()
    else:
        prog = lift.lift(
            script.Scripts(request.getfixturevalue("game"), request.param), request.param
        )
        img = asm.assemble(prog)
    stick = container(prog, img, 0, origin=False)
    return Built(prog, stick, Container.read(stick))


def check(lib: ctypes.CDLL, raw: bytes, rows: int = files.SPECIES_ROWS) -> tuple[int, View]:
    view = View()
    return lib.brain_host_check(raw, len(raw), rows, ctypes.byref(view)), view


def head_of(lib: ctypes.CDLL, raw: bytes, rows: int = files.SPECIES_ROWS) -> tuple[int, View]:
    """C's read of the first 0x40 bytes alone, as the install peeks them."""
    view = View()
    return lib.brain_host_head(raw[:0x40], min(len(raw), 0x40), rows, ctypes.byref(view)), view


def relocated(lib: ctypes.CDLL, built_brain: Built, load: int) -> tuple[bytes, View]:
    buffer = ctypes.create_string_buffer(built_brain.stick, len(built_brain.stick))
    return_code, view = check(lib, built_brain.stick)
    assert return_code == 0
    assert lib.brain_host_relocate(buffer, ctypes.byref(view), load) == 0
    return buffer.raw, view


def row_of(words: list[int]) -> "ctypes.Array[ctypes.c_uint8]":
    return (ctypes.c_uint8 * (4 * WORDS)).from_buffer_copy(words_text(words))


def words_of(row: "ctypes.Array[ctypes.c_uint8]") -> list[int]:
    return list(struct.unpack(f"<{WORDS}I", bytes(row)))


def patch(
    lib: ctypes.CDLL,
    built_brain: Built,
    load: int,
    row: "ctypes.Array[ctypes.c_uint8]",
    chunk: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """C's patch of `row` for the container at `load`, over `chunk` (default: the row): how many
    words and which."""
    raw, view = relocated(lib, built_brain, load)
    buffer, size = chunk or (built_brain.header_address, 4 * WORDS)
    mask = ctypes.c_uint32(0)
    patched_count = lib.brain_host_patch(
        raw,
        ctypes.byref(view),
        load,
        row,
        built_brain.header_address,
        buffer,
        size,
        ctypes.byref(mask),
    )
    assert patched_count == mask.value.bit_count()
    return patched_count, mask.value


def expected(built_brain: Built, words: list[int], load: int) -> list[int]:
    """Python's answer: each native header word becomes the container's address for it."""
    headers = built_brain.placed(load).headers
    return [headers.get(word, word) for word in words]


# ---- accepting and relocating


def test_accepts(lib: ctypes.CDLL, built: Built) -> None:
    return_code, view = check(lib, built.stick)
    head = built.box.head
    assert return_code == 0
    assert (view.row, view.id, view.image, view.size) == (head.row, head.id, *head.image)
    assert (view.relocs, view.nrelocs) == head.relocs
    assert (view.patches, view.npatches) == head.patches


def test_the_counts_are_the_addresses(lib: ctypes.CDLL) -> None:
    assert lib.brain_host_rows() == files.SPECIES_ROWS
    assert lib.brain_host_words() == script.VARIANTS == WORDS


@pytest.mark.parametrize("load", [0, LOAD, OTHER, *PART_LOADS])
def test_relocation_is_pythons(lib: ctypes.CDLL, built: Built, load: int) -> None:
    raw, _ = relocated(lib, built, load)
    assert raw == built.box.place(load)
    assert Container.read(raw).image == built.box.place(load)[0x40 : 0x40 + len(built.box.image)]


def test_a_placed_file_is_not_placed_again(lib: ctypes.CDLL, built: Built) -> None:
    raw, view = relocated(lib, built, LOAD)
    buffer = ctypes.create_string_buffer(raw, len(raw))
    assert lib.brain_host_relocate(buffer, ctypes.byref(view), OTHER) == ERRORS["LOAD"]
    assert buffer.raw == raw


# ---- patching the row


def test_the_row_takes_the_headers(lib: ctypes.CDLL, built: Built) -> None:
    words = built.native()
    words[3], words[WORDS - 1] = JUNK, 0  # words that are no header stay as they are
    row = row_of(words)
    patched_count, mask = patch(lib, built, LOAD, row)
    want = expected(built, words, LOAD)
    assert words_of(row) == want
    assert patched_count == sum(word != x for word, x in zip(words, want, strict=True)) > 0
    assert mask == sum(
        1 << index for index, (word, x) in enumerate(zip(words, want, strict=True)) if word != x
    )
    assert not mask >> 3 & 1 and not mask >> (WORDS - 1) & 1


def test_what_the_row_holds_after(lib: ctypes.CDLL, built: Built) -> None:
    row = row_of(built.native())
    size = len(built.box.image)
    assert lib.brain_host_in_image(row, LOAD, size) == 0
    patch(lib, built, LOAD, row)
    assert lib.brain_host_in_image(row, LOAD, size) == (1 << WORDS) - 1
    assert lib.brain_host_in_image(row, OTHER, size) == 0


def test_a_second_pass_changes_nothing(lib: ctypes.CDLL, built: Built) -> None:
    row = row_of(built.native())
    patch(lib, built, LOAD, row)
    done = words_of(row)
    assert patch(lib, built, LOAD, row)[0] == 0
    assert words_of(row) == done


def test_only_the_chunk_is_patched(lib: ctypes.CDLL, built: Built) -> None:
    words = built.native()
    row = row_of(words)
    patched_count, _ = patch(
        lib, built, LOAD, row, (built.header_address + 4 * 4, 4 * 5)
    )  # words 4 to 8
    want = expected(built, words, LOAD)
    assert words_of(row) == words[:4] + want[4:9] + words[9:]
    assert patched_count == sum(word != x for word, x in zip(words[4:9], want[4:9], strict=True))
    before, after = built.header_address - 0x800, built.header_address + 4 * WORDS
    for chunk in (
        (before, 0x800),
        (after, 0x800),
        (built.header_address, 3),
        (built.header_address + 2, 4),
    ):
        assert patch(lib, built, LOAD, row_of(words), chunk)[0] == 0


def test_a_row_over_two_chunks(lib: ctypes.CDLL, built: Built) -> None:
    words = built.native()
    row = row_of(words)
    split = built.header_address + 4 * 6
    first = patch(
        lib, built, LOAD, row, (built.header_address - 0x100, split - built.header_address + 0x100)
    )
    assert words_of(row)[6:] == words[6:] and words_of(row)[:6] == expected(built, words, LOAD)[:6]
    second = patch(lib, built, LOAD, row, (split, 0x200))
    assert words_of(row) == expected(built, words, LOAD)
    whole = patch(lib, built, LOAD, row_of(words))
    assert first[0] + second[0] == whole[0] and first[1] | second[1] == whole[1]


def test_a_replaced_install_gives_the_row_back(lib: ctypes.CDLL, built: Built) -> None:
    words = built.native()
    words[3] = JUNK
    row = row_of(words)
    patch(lib, built, LOAD, row)
    raw, view = relocated(lib, built, LOAD)
    patched_count = lib.brain_host_unpatch(raw, ctypes.byref(view), LOAD, row)
    assert words_of(row) == words and patched_count > 0
    patch(lib, built, OTHER, row)
    assert words_of(row) == expected(built, words, OTHER)


def test_unpatching_leaves_another_images_words(lib: ctypes.CDLL, built: Built) -> None:
    row = row_of(built.native())
    patch(lib, built, OTHER, row)
    placed = words_of(row)
    raw, view = relocated(lib, built, LOAD)
    assert lib.brain_host_unpatch(raw, ctypes.byref(view), LOAD, row) == 0
    assert words_of(row) == placed


def test_the_games_model_keeps_the_row_native(lib: ctypes.CDLL, built: Built) -> None:
    words = built.native()
    row = row_of(words)
    raw, view = relocated(lib, built, LOAD)

    def follow(refused: int) -> int:
        address, mask = built.header_address, ctypes.c_uint32()
        return lib.brain_host_follow(
            refused, raw, ctypes.byref(view), LOAD, row, address, address, 4 * WORDS, mask
        )

    patched_count = follow(0)
    assert follow(1) == -patched_count < 0 and words_of(row) == words
    assert follow(1) == 0 and words_of(row) == words
    assert follow(0) == patched_count and words_of(row) == expected(built, words, LOAD)


def test_the_row_follows_each_load_of_the_species_model(
    host_lib: Callable[..., ctypes.CDLL], built: Built
) -> None:
    wired = host_lib("modules/monster-ai/tests/brain_wired.cpp", flags=(f"-I{MODULE / 'tests'}",))
    wired.brain_wired_at.restype = ctypes.POINTER(ctypes.c_uint8)
    row = wired.brain_wired_at(ctypes.c_uint32(built.header_address))
    native = words_text(built.native())
    ctypes.memmove(row, native, len(native))

    def words() -> list[int]:
        return list(struct.unpack(f"<{WORDS}I", ctypes.string_at(row, 4 * WORDS)))

    staged = int(addresses.INJECT_XRAM)
    installed = wired.brain_wired_install(built.stick, len(built.stick), staged)
    assert installed == built.prog.row
    patched = words()
    assert patched != built.native()
    model = int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW) + built.prog.row
    wired.brain_wired_load(model + 1, 1)
    assert words() == patched
    wired.brain_wired_load(model, 1)
    assert words() == built.native()
    wired.brain_wired_load(model, 0)
    assert words() == patched


ID_AT = 0x08  # BRAIN_AT_ID


def test_a_container_installs_for_another_row_beside_its_own(
    host_lib: Callable[..., ctypes.CDLL], built: Built
) -> None:
    wired = host_lib("modules/monster-ai/tests/brain_wired.cpp", flags=(f"-I{MODULE / 'tests'}",))
    wired.brain_wired_at.restype = ctypes.POINTER(ctypes.c_uint8)
    own, family = int(addresses.OWN_SPECIES), built.prog.row
    stride = addresses.SPECIES.stride

    def row(number: int) -> Any:
        return wired.brain_wired_at(
            ctypes.c_uint32(built.header_address + (number - family) * stride)
        )

    def words(number: int) -> list[int]:
        return list(struct.unpack(f"<{WORDS}I", ctypes.string_at(row(number), 4 * WORDS)))

    native = words_text(built.native())
    for number in (own, family):
        ctypes.memmove(row(number), native, len(native))
    staged = int(addresses.INJECT_XRAM)
    install = wired.brain_wired_install_row
    status = ctypes.create_string_buffer(64)
    assert install(built.stick, len(built.stick), staged, own) == own
    patched = words(own)
    assert patched != built.native() and words(family) == built.native()
    assert wired.mhfu_brain_status(own, status) and not wired.mhfu_brain_status(family, status)
    # another build in its place: the row goes back to native first, so it takes the new image
    other = poke(built.stick, ID_AT, 1)
    assert install(other, len(other), staged + 0x20000, own) == own
    assert words(own) not in (patched, built.native()) and words(family) == built.native()
    assert install(built.stick, len(built.stick), staged, own) == own
    assert words(own) == patched
    assert wired.brain_wired_install(built.stick, len(built.stick), staged + 0x40000) == family
    assert words(own) == patched and words(family) != built.native()
    file = int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
    wired.brain_wired_load(file + own, 1)
    assert words(own) == built.native() and words(family) != built.native()
    wired.brain_wired_load(file + own, 0)
    assert words(own) == patched
    for number in (0, files.SPECIES_ROWS):
        assert install(built.stick, len(built.stick), staged, number) == -7  # MHFU_BRAIN_E_ROW


# ---- refusing


def poke(raw: bytes, offset: int, value: int, size: int = 4) -> bytes:
    out = bytearray(raw)
    out[offset : offset + size] = value.to_bytes(size, "little")
    return bytes(out)


@pytest.mark.parametrize(
    ("name", "mend"),
    [
        ("MAGIC", lambda stick, header: b"XHAI" + stick[4:]),
        ("VERSION", lambda stick, header: poke(stick, 4, 2, 2)),
        ("SHORT", lambda stick, header: stick[:0x3F]),
        ("SECTION", lambda stick, header: stick[:-8]),
        (
            "SECTION",
            lambda stick, header: poke(stick, 0x10, 0x20),
        ),  # the image starts inside the header
        (
            "SECTION",
            lambda stick, header: poke(stick, 0x14, 0xFFFFFFF0),
        ),  # an image larger than the file
        ("SECTION", lambda stick, header: poke(stick, 0x1C, 0xFFFFFFFF)),  # a count that wraps
        ("LOAD", lambda stick, header: poke(stick, 0x0C, 0x1000)),
        ("ROW", lambda stick, header: poke(stick, 6, files.SPECIES_ROWS, 2)),
        (
            "RELOC",
            lambda stick, header: poke(stick, header.relocs[0], header.image[1]),
        ),  # the first word past the image
        (
            "RELOC",
            lambda stick, header: poke(stick, header.relocs[0], header.image[1] - 2),
        ),  # a word that is not aligned
        (
            "PATCH",
            lambda stick, header: poke(stick, header.patches[0] + 4, header.image[1]),
        ),  # a header past the image
        ("PATCH", lambda stick, header: poke(stick, header.patches[0] + 4, 2)),  # not aligned
        ("PATCH", lambda stick, header: poke(stick, header.patches[0], 0)),  # no native address
        ("PATCH", lambda stick, header: poke(stick, 0x24, 0)),  # no header at all
    ],
)
def test_refuses(lib: ctypes.CDLL, built: Built, name: str, mend: Callable[..., bytes]) -> None:
    return_code, _ = check(lib, mend(built.stick, built.box.head))
    assert return_code == ERRORS[name]


def test_the_row_is_below_the_table(lib: ctypes.CDLL, built: Built) -> None:
    assert check(lib, built.stick, built.prog.row + 1)[0] == 0
    assert check(lib, built.stick, built.prog.row)[0] == ERRORS["ROW"]


def test_every_error_has_words(lib: ctypes.CDLL) -> None:
    texts = {lib.brain_host_error(return_code) for return_code in ERRORS.values()}
    assert len(texts) == len(ERRORS) and b"unknown error" not in texts
    assert lib.brain_host_error(1) == b"unknown error"


# ---- staging


def stage(lib: ctypes.CDLL, raw: int, taken: int) -> tuple[int, int]:
    """C's route and partition budget when `raw` (xram's RAW mode) and the installs keep `taken`."""
    budget = ctypes.c_uint32(0xDEAD)
    return lib.brain_host_stage(raw, taken, ctypes.byref(budget)), budget.value


def block(size: int) -> int:
    """What a partition block takes: the file and 64 for the alignment, to 256 (xram.cpp)."""
    return (size + 64 + 0xFF) & ~0xFF


def test_the_stage_constants(lib: ctypes.CDLL) -> None:
    assert (lib.brain_host_stage_raw(), lib.brain_host_stage_part()) == (RAW, PART)
    assert lib.brain_host_stage_name(RAW) == b"raw"
    assert lib.brain_host_stage_name(PART) == b"partition"


def test_raw_mode_stages_in_the_window_whatever_the_partition_holds(lib: ctypes.CDLL) -> None:
    top = lib.brain_host_stage_max()
    for taken in (0, top // 2, top, top + 0x100):
        assert stage(lib, 1, taken) == (RAW, 0)


def test_every_other_mode_stages_in_the_partition(lib: ctypes.CDLL) -> None:
    top = lib.brain_host_stage_max()
    assert stage(lib, 0, 0) == (PART, top)
    assert stage(lib, 0, 0x1000) == (PART, top - 0x1000)
    assert stage(lib, 0, top) == (PART, 0)
    assert stage(lib, 0, top + 0x100) == (PART, 0)  # past the cap stays 0, no wrap


def test_a_container_and_its_reinstall_fit_the_budget(lib: ctypes.CDLL, built: Built) -> None:
    need = block(len(built.stick))
    assert need <= stage(lib, 0, 0)[1]
    assert need <= stage(lib, 0, need)[1]  # a reinstall takes a block of its own


@pytest.mark.parametrize("head", [HEAD, HEAD + 0x30])
def test_a_partition_stage_installs_and_is_replaced(
    lib: ctypes.CDLL, built: Built, head: int
) -> None:
    """Two installs of one row in two blocks, as xram.cpp aligns them: the second's words
    replace the first's and nothing is left pointing at the first image."""
    off, size = built.box.head.image

    def load_of(block_head: int) -> int:
        return ((block_head + 63) & ~63) + off

    first, second = load_of(head), load_of(head + block(len(built.stick)))
    assert first % 8 == second % 8 == 0
    assert all(
        (first + offset) % 4 == 0 for offset in built.box.relocs
    )  # pointer words stay aligned
    words = built.native()
    words[3] = JUNK
    row = row_of(words)
    patched_count, mask = patch(lib, built, first, row)
    assert words_of(row) == expected(built, words, first) and patched_count > 0
    raw, view = relocated(lib, built, first)
    assert lib.brain_host_unpatch(raw, ctypes.byref(view), first, row) == patched_count
    assert words_of(row) == words
    patch(lib, built, second, row)
    assert words_of(row) == expected(built, words, second)
    assert lib.brain_host_in_image(row, first, size) == 0
    assert lib.brain_host_in_image(row, second, size) == mask


# ---- the head alone, and a reinstall of the same script


def fields(view: View) -> list[int]:
    return [getattr(view, name) for name, _ in View._fields_]


def test_the_head_alone_is_the_checks_view(lib: ctypes.CDLL, built: Built) -> None:
    whole_rc, whole = check(lib, built.stick)
    head_rc, part = head_of(lib, built.stick)
    assert whole_rc == head_rc == 0
    assert fields(part) == fields(whole)


@pytest.mark.parametrize(
    ("name", "mend"),
    [
        ("MAGIC", lambda stick: b"XHAI" + stick[4:]),
        ("VERSION", lambda stick: poke(stick, 4, 2, 2)),
        ("SHORT", lambda stick: stick[:0x3F]),
        ("LOAD", lambda stick: poke(stick, 0x0C, 0x1000)),
        ("ROW", lambda stick: poke(stick, 6, files.SPECIES_ROWS, 2)),
    ],
)
def test_the_head_refuses_what_the_check_refuses_first(
    lib: ctypes.CDLL, built: Built, name: str, mend: Callable[[bytes], bytes]
) -> None:
    assert head_of(lib, mend(built.stick))[0] == ERRORS[name] == check(lib, mend(built.stick))[0]


def test_the_head_leaves_the_sections_to_the_check(lib: ctypes.CDLL, built: Built) -> None:
    long = poke(built.stick, 0x14, 0xFFFFFFF0)  # an image larger than the file
    assert head_of(lib, long)[0] == 0
    assert check(lib, long)[0] == ERRORS["SECTION"]


def same(lib: ctypes.CDLL, left: bytes, right: bytes) -> int:
    first, second = head_of(lib, left), head_of(lib, right)
    assert first[0] == second[0] == 0
    return int(lib.brain_host_same(ctypes.byref(first[1]), ctypes.byref(second[1])))


def test_one_script_is_the_same(lib: ctypes.CDLL, built: Built) -> None:
    assert same(lib, built.stick, built.stick) == 1
    assert same(lib, built.stick, bytes(built.stick)) == 1


def test_another_script_is_not(lib: ctypes.CDLL, built: Built) -> None:
    view = head_of(lib, built.stick)[1]
    for offset, value, size in [
        (0x06, view.row ^ 1, 2),  # another row
        (0x08, view.id ^ 1, 4),  # another image hash
        (0x14, view.size + 4, 4),  # another image size
        (0x1C, view.nrelocs + 1, 4),  # another number of relocs
        (0x24, view.npatches + 1, 4),  # another number of patches
    ]:
        assert same(lib, built.stick, poke(built.stick, offset, value, size)) == 0, hex(offset)
