# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The second species number (own_species.cpp) over synthetic overlays in host memory."""

import ctypes
import re
import struct
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses
from modkit_testing import mips as asm
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
SITES = (FRAMEWORK / "src/core/own_species_sites.inc").read_text(encoding="utf-8")
OWN = int(addresses.OWN_SPECIES)
TIGREX = int(addresses.OWN_SPECIES_FAMILY)
SPECIES = int(addresses.ENTITY.SPECIES)
FAMILY = int(addresses.ENTITY.FAMILY)
GROUPS = int(addresses.SPECIES_GROUPS)
MAGIC = int(addresses.OVERLAY_MAGIC)
CHUNK = 0x20000
ROWS = tool.load(FRAMEWORK / "hooks.toml")
ID = {row.name: index for index, row in enumerate(ROWS)}
SIZE_ROWS = [row for row in ROWS if row.name.startswith("own_size_")]
EBOOT_ROWS = tuple(
    ID[name]
    for name in ("own_choose_call", "own_choose_jump", "own_save", *(one.name for one in SIZE_ROWS))
)
# (row, site, callee) of the two writers of the species byte
WRITERS = [
    (ID["own_family_build"], int(addresses.MONSTER_BUILD_CALL), int(addresses.MONSTER_BUILD)),
    (ID["own_family_wave"], int(addresses.MONSTER_WAVE_CALL), int(addresses.MONSTER_WAVE_BUILD)),
]
EFFECT = (
    ID["own_effect"],
    int(addresses.MODEL_EFFECT_SPAWN_CALL),
    int(addresses.MODEL_EFFECT_SPAWN),
)
PATCHED = 0x0C000001
ATTACKS = (
    ID["own_attacks"],
    int(addresses.EM75_ATTACK_SET_CALL),
    int(addresses.ATTACK_TABLE_SETTER),
)
SET_WORDS = [
    (int(at, 16), int(word, 16))
    for at, word in re.findall(
        r"\{0x([0-9a-f]+)u, 0x([0-9a-f]+)u\}",
        SITES.split("k_set_words[] = {")[1].split("};")[0],
    )
]
SET_TABLE = int(addresses.EM75_VOLUME_SETS)
SET_COUNT = 56
HANDLE = int(addresses.EM75_ATTACK_HANDLE)
PATH = b"ms0:/monster.pac"


def _listed(name: str) -> list[int]:
    body = re.search(rf"k_{name}_loads\[\] = \{{(.*?)\}};", SITES, re.S)
    assert body
    return [int(word, 16) for word in re.findall(r"0x([0-9a-f]+)u", body.group(1))]


LOADS = {name: _listed(name) for name in ("game_task", "game_sub", "em")}
TABLES = [
    (int(at, 16), int(stride, 16))
    for at, stride in re.findall(
        r"\{0x([0-9a-f]+)u, 0x([0-9a-f]+)u\}",
        SITES.split("k_tables[] = {")[1].split("};")[0],
    )
]
# name, load address, text + data bytes: enough for every listed address
MODULES = {
    "game_task": (b"game_task.ovl", 0x09A5F200, 0x1B1D00),  # noaddr
    "game_sub": (b"game_sub.ovl", 0x09C19000, 0xE2780),  # noaddr
    "em": (b"em75.ovl", 0x09D1A180, 0x48D80),  # noaddr
}
LBU = 0x90000000 | 2 << 16 | 4 << 21 | SPECIES


def pattern(address: int) -> int:
    return (address * 31 + 7) & 0xFF


def host_set(index: int) -> int:
    return 0x09D00000 + 16 * index  # noaddr


class Game:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        lib.host_ram.restype = ctypes.c_void_p
        lib.host_log.restype = ctypes.c_char_p
        lib.host_served.restype = ctypes.c_char_p
        lib.host_reset()
        for row in EBOOT_ROWS:
            lib.host_land(row, 1)
        for row, site, callee in (*WRITERS, EFFECT, ATTACKS):
            lib.host_site(row, site, callee)

    def stubbed(self) -> list[bool]:
        return [self.u32(site) == PATCHED for _, site, _ in WRITERS]

    def write(self, address: int, data: bytes) -> None:
        ctypes.memmove(self.lib.host_ram(address), data, len(data))

    def read(self, address: int, length: int) -> bytes:
        return ctypes.string_at(self.lib.host_ram(address), length)

    def u32(self, address: int) -> int:
        return int.from_bytes(self.read(address, 4), "little")

    @property
    def log(self) -> str:
        return str(self.lib.host_log().decode())

    @property
    def ready(self) -> bool:
        return bool(self.lib.mhfu_own_species_ready())

    def claim(self, family: int = TIGREX, path: bytes = PATH) -> int:
        return int(self.lib.mhfu_own_species_claim(family, path))

    def boot(self) -> None:
        """BOOT.BIN's tables, as the game start leaves them."""
        for at, stride in TABLES:
            if at < MODULES["game_task"][1]:
                self.fill(at, stride)

    def fill(self, at: int, stride: int) -> None:
        for number in (OWN, TIGREX):
            start = at + number * stride
            self.write(start, bytes(pattern(start + index) for index in range(stride)))

    def disc(self, name: str, damaged: int = 0, words: dict[int, int] | None = None) -> bytes:
        """The module as the disc holds it: its loads, and rows for both numbers."""
        title, load, size = MODULES[name]
        data = bytearray(0x40 + size)
        struct.pack_into("<IIIII", data, 0, MAGIC, 1, load, size, 0)
        data[32 : 32 + len(title)] = title
        for at in LOADS[name]:
            struct.pack_into("<I", data, at - load, LBU)
        if name == "game_task":
            for _, site, callee in WRITERS:
                struct.pack_into("<I", data, site - load, asm.jal(callee))
        for at, stride in TABLES:
            if load <= at < load + len(data):
                for number in (OWN, TIGREX):
                    start = at + number * stride
                    data[start - load : start - load + stride] = bytes(
                        pattern(start + index) for index in range(stride)
                    )
        if name == "em":
            struct.pack_into("<I", data, EFFECT[1] - load, asm.jal(EFFECT[2]))
            struct.pack_into("<I", data, ATTACKS[1] - load, asm.jal(ATTACKS[2]))
            for at, word in SET_WORDS:
                struct.pack_into("<I", data, at - load, word)
            for index in range(SET_COUNT):
                struct.pack_into("<I", data, SET_TABLE + 4 * index - load, host_set(index))
        for at, word in (words or {}).items():
            struct.pack_into("<I", data, at - load, word)
        if damaged:
            struct.pack_into("<I", data, damaged - load, 0x24020000)
        return bytes(data)

    def overlay(
        self, name: str, damaged: int = 0, words: dict[int, int] | None = None
    ) -> Iterator[int]:
        """Reads the module chunk by chunk as the loader does, yielding after each."""
        load = MODULES[name][1]
        data = self.disc(name, damaged, words)
        for offset in range(0, len(data), CHUNK):
            piece = data[offset : offset + CHUNK]
            self.write(load + offset, piece)
            self.lib.mhfu_own_species_chunk(load + offset, len(piece))
            yield load + offset + len(piece)

    def load(self, name: str, damaged: int = 0) -> None:
        for _ in self.overlay(name, damaged):
            pass

    def patched(self, name: str) -> list[int]:
        return [at for at in LOADS[name] if self.u32(at) & 0xFFFF == FAMILY]


@pytest.fixture(scope="module")
def own_lib(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("own")
    rows = tool.load(FRAMEWORK / "hooks.toml")
    (gen / "hooks.gen.h").write_text(tool.render_ids(rows), encoding="utf-8")
    return host_lib("tests/own_species_host.cpp", flags=[f"-I{gen}"])


@pytest.fixture
def game(own_lib: ctypes.CDLL) -> Game:
    game = Game(own_lib)
    game.boot()
    return game


def check_rows(game: Game, lows: int, highs: int) -> None:
    for at, stride in TABLES:
        if not lows <= at < highs:
            continue
        family = at + TIGREX * stride
        want = bytes(pattern(family + index) for index in range(stride))
        assert at == GROUPS or game.read(at + OWN * stride, stride) == want, hex(at)


def test_the_claim_serves_the_file_and_gives_one_number(game: Game) -> None:
    assert game.claim() == OWN
    assert game.claim() == OWN
    assert game.claim(path=b"ms0:/other.pac") == 0
    served = ctypes.c_uint32()
    assert game.lib.host_served(ctypes.byref(served)) == PATH
    assert served.value == OWN + int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
    assert game.lib.mhfu_own_species_family(OWN) == TIGREX
    assert game.lib.mhfu_own_species_family(77) == 77


def test_only_the_tigrex_can_be_the_family(game: Game) -> None:
    assert game.claim(family=1) == 0
    assert "no load list" in game.log
    assert game.lib.mhfu_own_species_family(OWN) == OWN


@pytest.mark.parametrize("hooks, inject", [(1, 0), (0, 1)])
def test_a_refused_hook_or_file_claims_nothing(game: Game, hooks: int, inject: int) -> None:
    game.lib.host_fail(hooks, inject)
    assert game.claim() == 0
    assert game.lib.mhfu_own_species_family(OWN) == OWN


VTABLE = int(addresses.TIGREX_VTABLE)
VTABLE_WORDS = addresses.MONSTER_VTABLE.size // 4


def copied(game: Game) -> list[int]:
    """The word before the copy, then the copy."""
    game.lib.host_vtable.restype = ctypes.POINTER(ctypes.c_uint32)
    return game.lib.host_vtable()[: VTABLE_WORDS + 1]


def test_the_claim_copies_the_familys_vtable_as_loaded(game: Game) -> None:
    words = [0x1000 + index for index in range(VTABLE_WORDS + 1)]  # the last is another's
    game.write(VTABLE, struct.pack(f"<{len(words)}I", *words))
    game.lib.host_hooked(VTABLE + 0x7C, 0xABCD)  # a swapped slot
    game.claim()
    want = words[:-1]
    want[0x7C // 4] = 0xABCD
    assert copied(game) == [VTABLE, *want]
    game.lib.mhfu_own_species_class.restype = ctypes.c_uint32
    ours = ctypes.addressof(game.lib.host_vtable().contents) + 4
    assert game.lib.mhfu_own_species_class(ctypes.c_uint32(ours)) == VTABLE
    assert game.lib.mhfu_own_species_class(VTABLE) == VTABLE
    assert game.lib.mhfu_own_species_class(0x1234) == 0x1234


def test_only_a_claimed_number_is_listed(game: Game) -> None:
    game.lib.mhfu_own_species_note_quest(1)
    assert not game.lib.mhfu_own_species_listed()
    game.claim()
    assert game.lib.mhfu_own_species_listed()
    game.lib.mhfu_own_species_note_quest(0)
    assert not game.lib.mhfu_own_species_listed()


MESH = int(addresses.SPECIES_MESH_SIZES)
MESH_FAMILY = 0x16920


def model(mesh: int, meshes_in_pac: int = 2) -> bytes:
    """A PAC whose second entry is a PMO header with that much geometry."""
    pmo = bytearray(0x40)
    struct.pack_into("<I", pmo, 0x08, 0x1000 + mesh)
    struct.pack_into("<I", pmo, 0x34, 0x1000)
    head = struct.pack("<IIIII", meshes_in_pac, 0x20, 0, 0x40, len(pmo))
    return head.ljust(0x40, b"\0") + bytes(pmo)


def sized(game: Game, path: bytes, refused: bool = False) -> int:
    """The own number's word once game_task is in, the family's on the disc."""
    game.lib.host_stick(path, len(path))
    game.claim()
    if refused:
        skew = int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
        game.lib.host_refuse_file(OWN + skew)
    for _ in game.overlay(
        "game_task", words={MESH + 4 * OWN: 0x2C280, MESH + 4 * TIGREX: MESH_FAMILY}
    ):
        pass
    return game.u32(MESH + 4 * OWN)


@pytest.mark.parametrize(
    "stick, refused, word",
    [
        (model(0x31DB0), False, 0x31DB0),
        (model(0x8000), False, MESH_FAMILY),
        (model(0x31DB0), True, 0x31DB0),  # refused: the last quest's answer
        (model(0x300000), False, MESH_FAMILY),  # more than the VRAM pool
        (model(0x31DB0, meshes_in_pac=1), False, MESH_FAMILY),
        (model(0x31DB0)[:0x50], False, MESH_FAMILY),
        (b"", False, MESH_FAMILY),
    ],
    ids=["large", "small", "refused", "absurd", "no_model", "cut", "no_file"],
)
def test_the_numbers_vram_word_fits_its_file(
    game: Game, stick: bytes, refused: bool, word: int
) -> None:
    assert sized(game, stick, refused) == word
    assert game.u32(MESH + 4 * TIGREX) == MESH_FAMILY


def test_a_repeated_claim_reads_the_models_size_again(game: Game) -> None:
    for path in (model(0x18000), model(0x31DB0)):
        game.lib.host_stick(path, len(path))
        game.claim()
    for _ in game.overlay("game_task", words={MESH + 4 * TIGREX: MESH_FAMILY}):
        pass
    assert game.u32(MESH + 4 * OWN) == 0x31DB0


def test_without_a_claim_the_vram_word_stays(game: Game) -> None:
    for _ in game.overlay("game_task", words={MESH + 4 * OWN: 0x2C280}):
        pass
    assert game.u32(MESH + 4 * OWN) == 0x2C280


def test_every_chunk_is_patched_as_it_lands(game: Game) -> None:
    game.claim()
    for name in MODULES:
        for end in game.overlay(name):
            start = MODULES[name][1]
            assert game.patched(name) == [at for at in LOADS[name] if at < end and at >= start]
    for name in MODULES:
        assert game.patched(name) == LOADS[name]
        assert all(game.u32(at) == LBU & ~0xFFFF | FAMILY for at in LOADS[name])
        check_rows(game, MODULES[name][1], MODULES[name][1] + MODULES[name][2])
    check_rows(game, 0, MODULES["game_task"][1])
    assert game.u32(GROUPS + OWN * 4)


def test_the_rows_wait_for_the_family_row(game: Game) -> None:
    game.claim()
    for end in game.overlay("game_task"):
        for at, stride in TABLES:
            if MODULES["game_task"][1] <= at < MODULES["game_task"][1] + MODULES["game_task"][2]:
                copied = game.read(at + OWN * stride, stride) == game.read(
                    at + TIGREX * stride, stride
                )
                if at + (TIGREX + 1) * stride <= end:
                    assert copied, hex(at)


def test_the_group_row_is_a_list_of_its_own(game: Game) -> None:
    game.claim()
    game.load("game_task")
    listed = game.u32(GROUPS + OWN * 4)
    game.lib.host_list.restype = ctypes.c_char_p
    assert game.lib.host_list(listed) == bytes([TIGREX, OWN, 0xFF])
    assert game.u32(GROUPS + TIGREX * 4) == listed


def test_the_claim_installs_the_overlay_hook_and_names_the_stand_in(game: Game) -> None:
    game.claim()
    assert game.lib.host_overlay_hooks() == 1
    game.lib.host_stand_in.restype = ctypes.POINTER(ctypes.c_uint32)
    skew = int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
    assert game.lib.host_stand_in()[:2] == [OWN + skew, TIGREX + skew]


def test_the_number_is_ready_once_the_quests_code_is_patched(game: Game) -> None:
    assert not game.ready
    game.claim()
    assert not game.ready
    game.load("game_task")
    assert game.ready


def test_a_refused_number_is_not_ready(game: Game) -> None:
    game.claim()
    game.load("game_task")
    game.load("game_sub", damaged=LOADS["game_sub"][0])
    assert not game.ready


def test_two_quests_in_one_boot(game: Game) -> None:
    game.claim()
    for _ in range(2):
        for name in MODULES:
            game.load(name)
            assert game.patched(name) == LOADS[name]
            check_rows(game, MODULES[name][1], MODULES[name][1] + MODULES[name][2])


@pytest.mark.parametrize("missing", [None, *EBOOT_ROWS])
def test_nothing_is_written_without_a_claim_and_every_eboot_row(
    game: Game, missing: int | None
) -> None:
    if missing is not None:
        game.claim()
        game.lib.host_land(missing, 0)
    for name in MODULES:
        game.load(name)
        assert game.patched(name) == []
        assert game.stubbed() == [False, False]
    assert not game.ready
    for at, stride in TABLES:
        own = at + OWN * stride
        assert game.read(own, stride) == bytes(pattern(own + index) for index in range(stride))


@pytest.mark.parametrize("name", list(MODULES))
def test_one_wrong_word_leaves_its_chunk_and_refuses_the_number(game: Game, name: str) -> None:
    game.claim()
    wrong = LOADS[name][-1]
    game.load(name, damaged=wrong)
    first = MODULES[name][1]
    chunk = (wrong - first) // CHUNK * CHUNK + first
    assert not [at for at in game.patched(name) if at >= chunk]
    assert game.log.count("refused") == 1
    assert game.claim() == 0
    for other in MODULES:
        game.load(other)
        assert game.patched(other) == []
    assert game.log.count("refused") == 1


def test_another_overlay_at_the_same_address_is_left_alone(game: Game) -> None:
    game.claim()
    game.load("game_task")
    load = MODULES["game_task"][1]
    header = struct.pack("<IIIII", MAGIC, 2, load, 0x1000, 0) + bytes(12) + b"lobby_task.ovl\0"
    lobby = bytearray(0x1000)
    lobby[: len(header)] = header
    at = LOADS["game_task"][0]
    game.write(load, bytes(lobby))
    game.write(at, struct.pack("<I", LBU))
    game.lib.mhfu_own_species_chunk(load, len(lobby))
    game.lib.mhfu_own_species_chunk(at - at % CHUNK, CHUNK)
    assert game.u32(at) == LBU


def test_the_byte_writers_are_stubbed_with_the_loads(game: Game) -> None:
    game.claim()
    game.load("game_task")
    assert game.stubbed() == [True, True]


@pytest.mark.parametrize("writer", [0, 1])
def test_a_writer_that_is_not_the_games_refuses_before_a_load_is_patched(
    game: Game, writer: int
) -> None:
    game.claim()
    site = WRITERS[writer][1]
    game.load("game_task", damaged=site)
    start = MODULES["game_task"][1]
    chunk = (site - start) // CHUNK * CHUNK + start
    assert not [at for at in game.patched("game_task") if at >= chunk]
    assert game.claim() == 0 and game.log.count("refused") == 1


def test_a_claim_after_game_task_was_read_waits_for_its_next_read(game: Game) -> None:
    game.load("game_task")
    game.claim()
    game.load("em")
    assert game.patched("em") == []
    assert not game.ready
    game.load("game_task")
    game.load("em")
    assert game.patched("em") == LOADS["em"]


POOL, EFFECT_AT = MODULES["game_task"][1] - 0x20000, MODULES["game_task"][1] - 0x800
# the model slot's three blocks: (field, base in the pool, bytes a slot)
BLOCKS = [
    (addresses.MODEL_EFFECT.SLOT_BLOCK_A, POOL + 0x100, 0x20),
    (addresses.MODEL_EFFECT.SLOT_BLOCK_B, POOL + 0x2100, 0x140),
    (addresses.MODEL_EFFECT.SLOT_BLOCK_C, POOL + 0x16100, 0x10),
]
MONSTER = MODULES["game_task"][1] - 0x2000


def blocks(game: Game) -> list[int]:
    return [game.u32(EFFECT_AT + field) for field, _, _ in BLOCKS]


def of_slot(slot: int) -> list[int]:
    return [base + slot * stride for _, base, stride in BLOCKS]


def spawn(game: Game, species: int, own: int, family: int) -> list[int]:
    """The factory's effect for a monster of `species`, the two numbers' files in these slots."""
    game.write(MONSTER + SPECIES, bytes([species]))
    for (field, _, _), value in zip(BLOCKS, of_slot(family & 0xFF), strict=True):
        game.write(EFFECT_AT + field, value.to_bytes(4, "little"))
    game.lib.host_slots(own, family)
    assert game.lib.host_effect(EFFECT_AT, MONSTER)
    return blocks(game)


@pytest.fixture
def spawning(game: Game) -> Game:
    game.claim()
    game.load("game_task")
    game.load("em")
    game.write(int(addresses.RESOURCE_TABLE), (POOL - 0x100).to_bytes(4, "little"))
    assert game.u32(EFFECT[1]) == PATCHED
    return game


@pytest.mark.parametrize("own, family", [(0, -1), (1, 0), (0, 3)], ids=["alone", "both", "swapped"])
def test_an_effect_of_the_claimed_number_takes_its_own_slot(
    spawning: Game, own: int, family: int
) -> None:
    assert spawn(spawning, OWN, own, family) == of_slot(own)


@pytest.mark.parametrize("own, family", [(-1, 0), (1, 0)], ids=["alone", "both"])
def test_an_effect_of_the_family_keeps_its_slot(spawning: Game, own: int, family: int) -> None:
    assert spawn(spawning, TIGREX, own, family) == of_slot(family)


def test_an_effect_stays_when_the_owners_file_has_no_slot(spawning: Game) -> None:
    assert spawn(spawning, OWN, -1, 2) == of_slot(2)


def test_no_effect_is_nothing_to_move(spawning: Game) -> None:
    spawning.write(MONSTER + SPECIES, bytes([OWN]))
    spawning.lib.host_slots(0, -1)
    assert spawning.lib.host_effect(0, MONSTER)


def test_an_effect_call_that_is_not_the_games_refuses(game: Game) -> None:
    game.claim()
    game.load("game_task")
    game.load("em", damaged=EFFECT[1])
    assert not game.ready and game.log.count("refused") == 1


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


CODE, SITE, TABLE_AT, ENTITY, CALLEE = (0x08C00000 + 0x1000 * index for index in range(5))  # noaddr


def family_table() -> bytes:
    return bytes(TIGREX if number == OWN else number for number in range(256))


class HostAttacks(ctypes.Structure):
    """own_attacks_t as the host's compiler lays it out."""

    _fields_ = [("handle", ctypes.c_void_p), ("number", ctypes.c_uint32)]


class HostFamily(ctypes.Structure):
    """own_family_t as the host's compiler lays it out."""

    _fields_ = [
        ("table", ctypes.c_void_p),
        ("number", ctypes.c_uint32),
        ("vtable", ctypes.c_uint32),
    ]


class HostMap(ctypes.Structure):
    """own_map_t as the host's compiler lays it out."""

    _fields_ = [("table", ctypes.c_void_p), ("reg", ctypes.c_uint8), ("jump", ctypes.c_uint32)]


@pytest.fixture(scope="module")
def stubs(host_lib: Callable[..., ctypes.CDLL]) -> ctypes.CDLL:
    lib = host_lib("src/core/own_species_stubs.cpp", "tests/own_stubs_host.cpp")
    for name in ("mhfu_own_build_map", "mhfu_own_build_family", "mhfu_own_build_attacks"):
        getattr(lib, name).argtypes = [ctypes.c_uint32, ctypes.POINTER(Target)]
    return lib


def built(lib: ctypes.CDLL, name: str, original: int, inputs: Any, cap: int = 6) -> list[int]:
    words = (ctypes.c_uint32 * cap)()
    target = Target(at=words, cap=cap, inputs=inputs)
    assert getattr(lib, name)(original, ctypes.byref(target))
    return list(words)


def run_stub(
    mips: type,
    words: list[int],
    registers: dict[str, int],
    number: int,
    until: int = CALLEE,
    entity_vtable: int = 0,
    data: dict[int, int] | None = None,
) -> Any:
    """`jal stub` at SITE, run until `until`; the entity at ENTITY holds `number`."""
    machine = mips(size=0)
    for start in (CODE, SITE, TABLE_AT, ENTITY, until):
        machine.map(start, 4)
    machine.write(CODE, words)
    machine.write(SITE, [asm.jal(CODE), asm.NOP])
    machine.unicorn.mem_write(TABLE_AT, family_table())
    machine.write(ENTITY, [entity_vtable])
    for at, word in (data or {}).items():
        if at - TABLE_AT >= 0x1000:
            machine.map(at, 4)
        machine.write(at, [word])
    machine.unicorn.mem_write(ENTITY + SPECIES, bytes([number]))
    for name, value in registers.items():
        machine.set_reg(name, value)
    machine.run(SITE, until)
    return machine


@pytest.mark.parametrize("number", [OWN, TIGREX, 0x3A, 4])
def test_the_byte_stub_writes_the_family_and_calls_on(
    stubs: ctypes.CDLL, mips: type, number: int
) -> None:
    before, ours = 0x089B0000, 0x09D89004  # noaddr
    inputs = HostFamily(TABLE_AT, OWN, ours)
    words = built(stubs, "mhfu_own_build_family", CALLEE, ctypes.addressof(inputs), 12)
    assert not [word for word in words if word >> 26 in (1, 4, 5, 6, 7, 20, 21)]  # no branch
    machine = run_stub(
        mips, words, {"s0": ENTITY, "a0": 0x11, "a1": 0x22}, number, entity_vtable=before
    )
    assert machine.unicorn.mem_read(ENTITY + FAMILY, 1)[0] == family_table()[number]
    assert machine.read(ENTITY) == [ours if number == OWN else before]
    assert (machine.reg("a0"), machine.reg("a1"), machine.reg("ra")) == (0x11, 0x22, SITE + 8)


@pytest.mark.parametrize("number", [OWN, TIGREX, 0x3A, 4])
@pytest.mark.parametrize(
    "register, kept, jump",
    [("a0", "a1", int(addresses.SPECIES_OVERLAY_FILE)), ("a1", "a0", 0)],
    ids=["overlay_choice", "size_list"],
)
def test_the_map_stub_hands_the_family_on(
    stubs: ctypes.CDLL, mips: type, number: int, register: str, kept: str, jump: int
) -> None:
    inputs = HostMap(TABLE_AT, {"a0": 4, "a1": 5}[register], jump)
    words = built(stubs, "mhfu_own_build_map", CALLEE, ctypes.addressof(inputs))
    machine = run_stub(mips, words, {register: number, kept: 0x77}, number, jump or CALLEE)
    assert machine.reg(register) == family_table()[number]
    assert (machine.reg(kept), machine.reg("ra")) == (0x77, SITE + 8)


@pytest.mark.parametrize("number", [OWN, TIGREX, 0x4C, 0x58])
def test_the_attack_stub_hands_only_the_own_number_its_records(
    stubs: ctypes.CDLL, mips: type, number: int
) -> None:
    cell, ours = TABLE_AT + 0x6200, 0x09F01234  # its low half carries; noaddr
    inputs = HostAttacks(cell, OWN)
    words = built(stubs, "mhfu_own_build_attacks", CALLEE, ctypes.addressof(inputs))
    assert not [word for word in words if word >> 26 in (1, 4, 5, 6, 7, 20, 21)]
    registers = {"a0": 1, "a1": ENTITY, "a2": 3, "a3": HANDLE}
    machine = run_stub(mips, words, registers, number, data={cell: ours})
    want = {**registers, "a3": ours if number == OWN else HANDLE}
    assert {name: machine.reg(name) for name in registers} == want
    assert machine.reg("ra") == SITE + 8


# the port's block
PORT_AT = 0x09F00000  # noaddr
HURT, ZONES, ACTIONS, ATTACKS_AT = (PORT_AT + 0x1000 * index for index in range(4))
SETS = PORT_AT + 0xC000  # its low half carries into the lui
MOVEMENT = PORT_AT + 0x5000
ROW = int(addresses.SPECIES_TABLE)
STRIDE = addresses.SPECIES.stride
LISTS = int(addresses.ACTION_LISTS)
TABLE_WORDS = [
    ROW + OWN * STRIDE + addresses.SPECIES.HURTBOX_SET,
    ROW + OWN * STRIDE + addresses.SPECIES.HITZONE_STATES,
    ROW + OWN * STRIDE + addresses.SPECIES.MOVEMENT,
    LISTS + 4 * OWN,
]


class OwnTables(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint32)
        for name in ("hurtboxes", "hitzones", "actions", "attacks", "sets", "movement")
    ]


PORT = OwnTables(HURT, ZONES, ACTIONS, ATTACKS_AT, SETS, MOVEMENT)
PORT_WORDS = [HURT, ZONES, MOVEMENT, ACTIONS]


def tables(game: Game, value: OwnTables = PORT, number: int = OWN) -> int:
    return int(game.lib.mhfu_own_species_tables(number, ctypes.byref(value)))


def words(game: Game) -> list[int]:
    return [game.u32(at) for at in TABLE_WORDS]


def familys(game: Game) -> list[int]:
    return [
        game.u32(at + (TIGREX - OWN) * (4 if at == TABLE_WORDS[-1] else STRIDE))
        for at in TABLE_WORDS
    ]


def model_loaded(game: Game, refused: bool) -> None:
    file = OWN + int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
    game.lib.host_refuse_file(file if refused else 0)
    game.lib.host_loaded(file)


def quest(game: Game) -> None:
    game.load("game_task")
    game.load("em")


def test_the_numbers_tables_go_over_the_copied_rows_and_code(game: Game) -> None:
    game.claim()
    assert tables(game) == 1
    assert words(game) != PORT_WORDS  # the game's code is not in yet
    quest(game)
    assert words(game) == PORT_WORDS
    check_rows(game, ROW + OWN * STRIDE + 0x200, ROW + OWN * STRIDE + 0x201)
    assert familys(game) != words(game)
    assert game.u32(ATTACKS[1]) == PATCHED
    assert game.lib.host_handle() == ATTACKS_AT
    for at, word in SET_WORDS:
        half = (SETS + 0x8000) >> 16 if word >> 26 == 0x0F else SETS & 0xFFFF
        assert game.u32(at) == word & 0xFFFF0000 | half
    assert [game.u32(SETS + 4 * index) for index in range(SET_COUNT + 1)] == [
        *(host_set(index) for index in range(SET_COUNT)),
        0,
    ]


def test_without_tables_no_word_of_them_is_written(game: Game) -> None:
    game.claim()
    quest(game)
    assert words(game) == familys(game)
    assert game.u32(ATTACKS[1]) == asm.jal(ATTACKS[2])
    assert [game.u32(at) for at, _ in SET_WORDS] == [word for _, word in SET_WORDS]
    assert game.u32(SETS) == 0


def test_tables_given_with_the_quests_code_in_are_written_at_once(game: Game) -> None:
    game.claim()
    quest(game)
    tables(game)
    assert words(game) == PORT_WORDS
    assert game.u32(ATTACKS[1]) == asm.jal(ATTACKS[2])  # the code waits for its next load
    game.load("em")
    assert game.u32(ATTACKS[1]) == PATCHED


def test_no_row_is_written_before_its_chunk_is_in(game: Game) -> None:
    game.claim()
    tables(game)
    last = int(addresses.ACTION_LISTS) + 4 * (TIGREX + 1)
    for end in game.overlay("game_task"):
        if end < ROW + TIGREX * STRIDE:
            assert words(game) == [0] * len(TABLE_WORDS)
        elif end < last:
            assert words(game)[-1] == 0
    assert words(game) == PORT_WORDS


def set_block(game: Game, at: int) -> list[int]:
    return [game.u32(at + 4 * index) for index in range(SET_COUNT)]


def pairs(game: Game) -> list[int]:
    return [game.u32(at) for at, _ in SET_WORDS]


def test_the_same_blocks_written_anew_are_whole_at_once(game: Game) -> None:
    game.claim()
    tables(game)
    quest(game)
    loaded = pairs(game)
    game.write(SETS, bytes(4 * SET_COUNT))
    assert tables(game) == 1
    assert set_block(game, SETS) == [host_set(index) for index in range(SET_COUNT)]
    assert (pairs(game), game.lib.host_handle()) == (loaded, ATTACKS_AT)


@pytest.mark.parametrize(
    "moved",
    [
        OwnTables(HURT, ZONES, ACTIONS, ATTACKS_AT + 0x100, SETS + 0x200),
        OwnTables(HURT, ZONES, ACTIONS, ATTACKS_AT + 0x100, SETS),
        OwnTables(HURT, ZONES, ACTIONS, ATTACKS_AT, SETS + 0x200),
    ],
    ids=["both", "attacks", "sets"],
)
def test_moved_attacks_and_sets_wait_for_the_next_load(game: Game, moved: OwnTables) -> None:
    game.claim()
    tables(game)
    quest(game)
    loaded = pairs(game)
    tables(game, moved)
    model_loaded(game, refused=False)
    assert (pairs(game), game.lib.host_handle()) == (loaded, ATTACKS_AT)
    assert set_block(game, moved.sets)[-1] == host_set(SET_COUNT - 1)
    game.load("em")
    assert game.lib.host_handle() == moved.attacks
    assert (pairs(game) == loaded) is (moved.sets == SETS)


def test_attacks_and_sets_taken_back_go_at_the_next_load(game: Game) -> None:
    game.claim()
    tables(game)
    quest(game)
    tables(game, OwnTables(hurtboxes=HURT))
    game.load("em")
    assert pairs(game) == [word for _, word in SET_WORDS]
    assert game.lib.host_handle() == HANDLE


@pytest.mark.parametrize("given", ["attacks", "sets"])
def test_one_of_attacks_and_sets_given_later_waits_too(game: Game, given: str) -> None:
    game.claim()
    quest(game)
    before = pairs(game)
    tables(game, OwnTables(**{given: ATTACKS_AT}))
    model_loaded(game, refused=False)
    assert (pairs(game), game.lib.host_handle()) == (before, HANDLE)
    game.load("em")
    assert (pairs(game) != before) is (given == "sets")
    assert game.lib.host_handle() == (ATTACKS_AT if given == "attacks" else HANDLE)


@pytest.mark.parametrize("field", ["hurtboxes", "attacks", "sets"])
def test_an_address_that_is_none_changes_nothing(game: Game, field: str) -> None:
    game.claim()
    tables(game)
    quest(game)
    assert tables(game, OwnTables(**{field: 0x1234})) == 0
    model_loaded(game, refused=False)
    assert (words(game), game.lib.host_handle()) == (PORT_WORDS, ATTACKS_AT)
    assert "no address 0x00001234" in game.log


def test_a_table_left_out_is_the_familys(game: Game) -> None:
    game.claim()
    tables(game, OwnTables(hurtboxes=HURT))
    quest(game)
    assert words(game) == [HURT, *familys(game)[1:]]
    assert game.u32(ATTACKS[1]) == asm.jal(ATTACKS[2])
    assert [game.u32(at) for at, _ in SET_WORDS] == [word for _, word in SET_WORDS]


def test_a_refused_model_has_the_familys_tables_until_it_is_served(game: Game) -> None:
    game.claim()
    tables(game)
    quest(game)
    model_loaded(game, refused=True)
    assert words(game) == familys(game)
    assert game.lib.host_handle() == HANDLE
    assert "model refused" in game.log
    game.load("game_task")
    assert words(game) == familys(game)
    model_loaded(game, refused=False)
    assert words(game) == PORT_WORDS
    assert game.lib.host_handle() == ATTACKS_AT


@pytest.fixture(scope="module")
def binding(
    lua_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    header = FRAMEWORK / "mods/lua_host/lua_host.h"
    gen = tmp_path_factory.mktemp("lua_gen")
    (gen / "lua_api.gen.h").write_text("", encoding="utf-8")  # its prototypes are not needed
    return lua_lib(
        "mods/lua_host/bind_own_species.cpp",
        "mods/lua_host/stack.cpp",
        "tests/own_species_bind_host.cpp",
        flags=(f"-I{gen}", f"-I{header.parent}", "-DLUA_CORE=", "-include", str(header)),
    )


def test_each_table_reaches_the_field_of_its_name(binding: ctypes.CDLL) -> None:
    given = ", ".join(f"{name} = {index + 1}" for index, (name, _) in enumerate(OwnTables._fields_))
    got = OwnTables()
    assert binding.host_run(f"tables(0x48, {{ {given} }})".encode(), ctypes.byref(got)) == 0
    assert [getattr(got, name) for name, _ in OwnTables._fields_] == list(range(1, 7))
    assert binding.host_run(b"tables(0x48, { hitboxes = 1 })", ctypes.byref(got)) != 0


@pytest.mark.parametrize("number", [TIGREX, OWN + 1])
def test_only_the_claimed_number_takes_tables(game: Game, number: int) -> None:
    assert tables(game) == 0
    game.claim()
    assert tables(game, number=number) == 0


def test_a_word_of_the_set_table_that_is_not_the_games_refuses(game: Game) -> None:
    game.claim()
    tables(game)
    game.load("game_task")
    game.load("em", damaged=SET_WORDS[2][0])
    assert game.claim() == 0 and game.log.count("refused") == 1
    assert game.u32(SET_WORDS[2][0]) == 0x24020000


QUEST = MODULES["game_task"][1] - 0x1000
COLUMNS = ("SIZE_MAX", "SIZE_MIN", "KILLS", "CAPTURES")
NEIGHBOURS = (0x3A, 0x47, 0x49, TIGREX)


def quest_cell(column: str, number: int) -> int:
    return QUEST + getattr(addresses.QUEST, column) + 2 * number


def counts(game: Game, number: int) -> list[int]:
    cells = (game.read(quest_cell(column, number), 2) for column in COLUMNS)
    return [int.from_bytes(cell, "little") for cell in cells]


def fill_quest(game: Game) -> dict[int, list[int]]:
    game.write(int(addresses.QUEST_PTR), QUEST.to_bytes(4, "little"))
    for number in (OWN, *NEIGHBOURS):
        for place, column in enumerate(COLUMNS):
            game.write(quest_cell(column, number), (number * 10 + place + 1).to_bytes(2, "little"))
    return {number: counts(game, number) for number in (OWN, *NEIGHBOURS)}


def test_the_save_adder_sees_nothing_of_the_claimed_number(game: Game) -> None:
    game.claim()
    before = fill_quest(game)
    assert game.lib.host_save_pre()
    assert counts(game, OWN) == [0, 0, 0, 0]
    assert {number: counts(game, number) for number in NEIGHBOURS} == {
        number: before[number] for number in NEIGHBOURS
    }
    game.lib.host_save_post()
    assert {number: counts(game, number) for number in before} == before


def test_without_a_claim_the_save_adder_is_not_wrapped(game: Game) -> None:
    before = fill_quest(game)
    assert not game.lib.host_save_pre()
    assert counts(game, OWN) == before[OWN]
