# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The quest's monster list (quest.cpp) over host memory."""

import ctypes
import hashlib
import struct
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import pytest
from mhfu import addresses, files
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
harness = scripts.load(FRAMEWORK / "tests" / "harness.py")
TABLE = addresses.table()
DATA = TABLE.structs["QUEST_DATA"]
QUEST = TABLE.structs["QUEST"].fields
NODE = TABLE.structs["QUEST_LIST_NODE"]
RECORD = TABLE.structs["QUEST_RECORD"]
GOAL = TABLE.structs["QUEST_OBJECTIVE"]
HEADER = TABLE.structs["QUEST_MONSTER_HEADER"]

QUEST_AT = int(addresses.QUEST_SINGLETON)
BUFFER = int(addresses.QUEST_DATA_BUFFER)
SCRATCH = BUFFER + DATA.fields["SCRATCH"]
LIST, HEADERS, RECORDS = 0x200, 0x400, 0x800
OK, NOSPACE, BADARG = 0, -2, -3
TIGREX, GIADROME, RATHIAN, RATHALOS = 75, 77, 1, 11
PLAIN = 76  # needs no overlay, as the Giadrome
NONE = 0xFFFFFFFF
NO_OVERLAY = 0xFFFF
OVERLAYS = {TIGREX: 1, RATHIAN: 2, RATHALOS: 2}
"""The synthetic answers of the engine's function: the others need none, the Rath pair share one."""
OVERLAY_FN = int(addresses.SPECIES_OVERLAY_FILE)
OVERLAY_CALL = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32)


def needs(species: int) -> int:
    return OVERLAYS.get(species, NO_OVERLAY)


class Game:
    def __init__(self, lib: ctypes.CDLL, overlay: Callable[[int], int] = needs) -> None:
        self.lib = lib
        lib.host_ram.restype = ctypes.c_void_p
        lib.host_log.restype = ctypes.c_char_p
        lib.mhfu_quest_add_monster.argtypes = [
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_float,
            ctypes.c_float,
        ]
        for name in ("monster_count", "has", "first_monster", "replace_monster"):
            getattr(lib, f"mhfu_quest_{name}").restype = ctypes.c_int
        lib.host_reset()
        self.answer = OVERLAY_CALL(overlay)
        lib.host_overlays(self.answer)
        self.resident()

    def resident(self, word: int = 0x24030053) -> None:
        """game_task in memory: the word quest.cpp looks for before it calls into it."""
        self.write(OVERLAY_FN + 4, struct.pack("<I", word))

    def write(self, address: int, data: bytes) -> None:
        ctypes.memmove(self.lib.host_ram(address), data, len(data))

    def read(self, address: int, length: int) -> bytes:
        return ctypes.string_at(self.lib.host_ram(address), length)

    def u32(self, address: int) -> int:
        return int.from_bytes(self.read(address, 4), "little")

    @property
    def log(self) -> str:
        return self.lib.host_log().decode()

    def load(self, data: bytes) -> None:
        """A quest file, decoded as the game leaves it: the tail of the buffer is kept."""
        self.write(BUFFER, data)
        self.write(QUEST_AT + QUEST["RECORDS"], struct.pack("<I", BUFFER))

    def count(self) -> int:
        return int(self.lib.mhfu_quest_monster_count(QUEST_AT))

    def has(self, species: int) -> bool:
        return bool(self.lib.mhfu_quest_has(QUEST_AT, species))

    def first(self) -> int:
        return int(self.lib.mhfu_quest_first_monster(QUEST_AT))

    def replace(self, old: int, new: int) -> int:
        return int(self.lib.mhfu_quest_replace_monster(QUEST_AT, old, new))

    def goals(self, name: str) -> list[tuple[int, int]]:
        """(flags, id) of QUEST's two entries of `name`."""
        at = QUEST_AT + QUEST[name]
        return [struct.unpack("<IH", self.read(at + index * GOAL.size, 6)) for index in range(2)]

    def set_goals(self, name: str, entries: Sequence[tuple[int, int]]) -> None:
        at = QUEST_AT + QUEST[name]
        for index, (flags, species) in enumerate(entries):
            self.write(at + index * GOAL.size, struct.pack("<IHH", flags, species, 1))

    def rows(self) -> list[tuple[tuple[int, ...], list[bytes]]]:
        """(header species, records) of every row, read from the buffer."""
        return parse(self.read(BUFFER, DATA.size))

    def add(self, species: int, x: float = 0.0, z: float = 0.0) -> int:
        return int(self.lib.mhfu_quest_add_monster(QUEST_AT, species, x, z))


def parse(data: bytes) -> list[tuple[tuple[int, ...], list[bytes]]]:
    rows = []
    at = struct.unpack_from("<I", data, DATA.fields["LIST_A"])[0]
    while at and (header := struct.unpack_from("<I", data, at + NODE.fields["HEADER"])[0]):
        spawn = struct.unpack_from("<I", data, at + NODE.fields["RECORD"])[0]
        records = []
        while spawn and struct.unpack_from("<H", data, spawn)[0] != 0xFFFF:
            records.append(data[spawn : spawn + RECORD.size])
            spawn += RECORD.size
        rows.append((struct.unpack_from("<4I", data, header), records))
        at += NODE.size
    return rows


def species_of(one: bytes) -> int:
    return int(one[0])


def record(species: int, fill: int = 0) -> bytes:
    """A monster record with `fill` in every byte but the species."""
    return struct.pack("<H", species) + bytes([fill]) * (RECORD.size - 2)


def quest_file(*rows: Sequence[bytes]) -> bytes:
    """Rows of monster records, as the quest files hold them."""
    data = bytearray(0x1000)
    struct.pack_into("<I", data, DATA.fields["LIST_A"], LIST)
    at = RECORDS
    for index, records in enumerate(rows):
        header = HEADERS + index * HEADER.size
        ids = [struct.unpack_from("<H", one)[0] for one in records]
        struct.pack_into("<4I", data, header, *ids, *[NONE] * (4 - len(ids)))
        struct.pack_into("<4I", data, LIST + index * NODE.size, 1, 0, header, at)
        blob = b"".join(records) + b"\xff\xff\0\0"
        data[at : at + len(blob)] = blob
        at += len(blob)
    return bytes(data)


@pytest.fixture(scope="module")
def quest_lib(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("quest")
    (gen / "hooks.gen.h").write_text(tool.render_ids(tool.load(FRAMEWORK / "hooks.toml")), "utf-8")
    return host_lib("tests/quest_host.cpp", flags=(f"-I{gen}",))


@pytest.fixture
def game(quest_lib: ctypes.CDLL) -> Game:
    return Game(quest_lib)


# --- the scratch ---


def test_add_leaves_long_quest_data_alone(game: Game) -> None:
    data = bytearray(quest_file([record(TIGREX)]))
    data += bytes([0xAB]) * (DATA.fields["SCRATCH"] - len(data))  # as long as a file may be
    game.load(bytes(data))
    assert game.add(TIGREX) == OK
    after = game.read(BUFFER, len(data))
    changed = [at for at in range(len(data)) if after[at] != data[at]]
    assert all(LIST <= at < HEADERS for at in changed)


def test_add_refuses_a_scratch_in_use(game: Game) -> None:
    game.load(quest_file([record(TIGREX)]))
    game.write(SCRATCH + 0x40, b"\x01")
    before = game.read(BUFFER, DATA.size)
    assert game.add(TIGREX) == NOSPACE
    assert game.read(BUFFER, DATA.size) == before and "scratch is in use" in game.log


def test_the_next_quest_writes_over_our_own_scratch(game: Game) -> None:
    for _ in range(2):
        game.load(quest_file([record(TIGREX)]))
        assert game.add(TIGREX) == OK


# --- the walker ---


def test_counts_monsters_over_every_wave(game: Game) -> None:
    game.load(quest_file([record(RATHIAN), record(TIGREX)], [record(GIADROME)]))
    assert game.count() == 3 and game.first() == RATHIAN
    assert game.has(TIGREX) and game.has(GIADROME) and not game.has(70)


def test_an_empty_list(game: Game) -> None:
    game.load(quest_file())
    assert game.count() == 0 and game.first() == -1 and not game.has(TIGREX)
    assert game.add(TIGREX) == BADARG and game.replace(TIGREX, GIADROME) == BADARG


# --- replace ---


@pytest.mark.parametrize(
    "rows",
    [
        [[record(GIADROME, 3)]],
        [[record(GIADROME, 3)], [record(RATHIAN, 4)], [record(GIADROME, 5)]],
        [[record(PLAIN, 3), record(GIADROME, 4)]],
        [[record(GIADROME, 3), record(GIADROME, 4)]],
    ],
    ids=["one", "waves", "second record", "twice"],
)
def test_replace_retags_every_record_and_header(game: Game, rows: list[list[bytes]]) -> None:
    game.load(quest_file(*rows))
    assert game.replace(GIADROME, TIGREX) == OK

    def swap(species: int) -> int:
        return TIGREX if species == GIADROME else species

    expected = [
        (
            tuple(swap(species_of(one)) for one in records) + (NONE,) * (4 - len(records)),
            [struct.pack("<H", swap(species_of(one))) + one[2:] for one in records],
        )
        for records in rows
    ]
    assert game.rows() == expected
    assert not game.has(GIADROME) and game.count() == sum(map(len, rows))


def test_replace_of_a_monster_that_is_not_there_changes_nothing(game: Game) -> None:
    game.load(quest_file([record(RATHIAN)]))
    game.set_goals("OBJECTIVES", [(0x11, GIADROME)])
    before = game.read(BUFFER, DATA.size)
    assert game.replace(GIADROME, TIGREX) == BADARG
    assert game.read(BUFFER, DATA.size) == before
    assert game.goals("OBJECTIVES")[0] == (0x11, GIADROME)


@pytest.mark.parametrize("species", [0, 0x100])
def test_replace_refuses_no_species(game: Game, species: int) -> None:
    game.load(quest_file([record(GIADROME)]))
    assert game.replace(GIADROME, species) == BADARG and game.has(GIADROME)


@pytest.mark.parametrize("name", ["OBJECTIVES", "OBJECTIVES_BASE"])
@pytest.mark.parametrize(
    ("flags", "hunts"),
    [
        (0x11, True),
        (0x211, True),
        (0x18014, True),
        (0x8014, True),
        (0x12, False),
        (0x8010, False),
        (0x1, False),
        (0x10, False),
    ],
)
def test_main_objectives(game: Game, name: str, flags: int, hunts: bool) -> None:
    game.load(quest_file([record(GIADROME)]))
    game.set_goals(name, [(flags, GIADROME), (flags, RATHIAN)])
    assert game.replace(GIADROME, TIGREX) == OK
    assert game.goals(name) == [(flags, TIGREX if hunts else GIADROME), (flags, RATHIAN)]


@pytest.mark.parametrize(("flags", "hunts"), [(1, True), (2, False), (0x11, False), (0, False)])
def test_sub_objectives(game: Game, flags: int, hunts: bool) -> None:
    game.load(quest_file([record(GIADROME)]))
    game.set_goals("SUB_OBJECTIVES", [(flags, RATHIAN), (flags, GIADROME)])
    assert game.replace(GIADROME, TIGREX) == OK
    assert game.goals("SUB_OBJECTIVES")[1] == (flags, TIGREX if hunts else GIADROME)
    assert game.goals("SUB_OBJECTIVES")[0] == (flags, RATHIAN)


@pytest.mark.parametrize(("name", "flags"), [("OBJECTIVES", 0x11), ("SUB_OBJECTIVES", 1)])
def test_two_hunts_never_become_one(game: Game, name: str, flags: int) -> None:
    game.load(quest_file([record(GIADROME), record(RATHIAN)]))
    game.set_goals(name, [(flags, GIADROME), (flags, RATHIAN)])
    before = game.read(BUFFER, DATA.size)
    assert game.replace(GIADROME, RATHIAN) == BADARG
    assert game.read(BUFFER, DATA.size) == before and game.goals(name)[0] == (flags, GIADROME)
    assert "hunts 0x4d and 0x01" in game.log


# --- one AI overlay to a wave ---


def test_a_wave_takes_a_monster_that_needs_no_overlay(game: Game) -> None:
    game.load(quest_file([record(GIADROME)]))
    assert game.add(TIGREX) == OK and game.rows()[0][0][:2] == (GIADROME, TIGREX)


def test_a_wave_refuses_a_second_overlay(game: Game) -> None:
    game.load(quest_file([record(TIGREX)]))
    before = game.read(BUFFER, DATA.size)
    assert game.add(RATHIAN) == BADARG and game.read(BUFFER, DATA.size) == before
    assert "0x4b and 0x01" in game.log


def test_two_species_of_one_overlay_share_a_wave(game: Game) -> None:
    game.load(quest_file([record(RATHIAN)]))
    assert game.add(RATHALOS) == OK


@pytest.mark.parametrize(
    "rows",
    [
        [[record(RATHIAN), record(RATHALOS)]],
        [[record(RATHIAN)], [record(RATHIAN), record(RATHALOS)]],
    ],
    ids=["pair", "a later wave"],
)
def test_replace_refuses_all_waves_when_one_would_need_two(
    game: Game, rows: list[list[bytes]]
) -> None:
    game.load(quest_file(*rows))
    game.set_goals("OBJECTIVES", [(0x11, RATHIAN)])
    before = game.read(BUFFER, DATA.size)
    assert game.replace(RATHIAN, TIGREX) == BADARG
    assert game.read(BUFFER, DATA.size) == before and game.goals("OBJECTIVES")[0] == (0x11, RATHIAN)
    assert "0x4b and 0x0b" in game.log


def test_an_own_number_needs_its_familys_overlay(game: Game) -> None:
    own = int(addresses.OWN_SPECIES)
    game.lib.host_own(own, TIGREX, 1)
    game.load(quest_file([record(GIADROME), record(RATHALOS)]))
    assert game.replace(GIADROME, own) == BADARG and "two AI overlays" in game.log


@pytest.mark.parametrize("edit", ["add", "replace"])
@pytest.mark.parametrize("ready, outcome", [(0, BADARG), (1, OK)])
def test_an_own_number_joins_a_quest_only_when_ready(
    game: Game, edit: str, ready: int, outcome: int
) -> None:
    own = int(addresses.OWN_SPECIES)
    game.lib.host_own(own, TIGREX, ready)
    game.load(quest_file([record(GIADROME)]))
    before = game.read(BUFFER, DATA.size)
    done = game.add(own) if edit == "add" else game.replace(GIADROME, own)
    assert done == outcome
    assert (game.read(BUFFER, DATA.size) == before) is (not ready)
    assert ("not ready" in game.log) is (not ready)


@pytest.mark.parametrize(
    "rows, listed",
    [
        ([[record(int(addresses.OWN_SPECIES))]], 1),
        ([[record(TIGREX)], [record(int(addresses.OWN_SPECIES))]], 1),  # a later wave
        ([[record(TIGREX), record(GIADROME)]], 0),
    ],
)
def test_behind_the_handlers_the_core_notes_a_listed_number(
    game: Game, rows: list[list[bytes]], listed: int
) -> None:
    game.load(quest_file(*rows))
    assert game.lib.host_targets(QUEST_AT) == listed


def test_a_number_a_handler_adds_is_noted(game: Game) -> None:
    own = int(addresses.OWN_SPECIES)
    game.lib.host_own(own, TIGREX, 1)
    game.load(quest_file([record(GIADROME)]))
    handler = ctypes.CFUNCTYPE(ctypes.c_int)(lambda: game.add(own))
    game.lib.host_handler(handler)
    assert game.lib.host_targets(QUEST_AT) == 1


def test_replace_both_of_a_pair_one_after_the_other(game: Game) -> None:
    game.load(quest_file([record(RATHIAN), record(RATHIAN)]))
    assert game.replace(RATHIAN, TIGREX) == OK and game.rows()[0][0][:2] == (TIGREX, TIGREX)


def test_replace_of_one_by_a_monster_without_overlay(game: Game) -> None:
    game.load(quest_file([record(RATHIAN), record(RATHALOS)]))
    assert game.replace(RATHIAN, GIADROME) == OK


@pytest.mark.parametrize("word", [0, 0x68000000])
def test_nothing_changes_without_game_task(game: Game, word: int) -> None:
    game.load(quest_file([record(GIADROME)]))
    game.resident(word)
    before = game.read(BUFFER, DATA.size)
    assert game.replace(GIADROME, TIGREX) == BADARG and game.add(TIGREX) == BADARG
    assert game.read(BUFFER, DATA.size) == before


# --- add ---


def test_add_makes_the_first_wave_a_pair(game: Game) -> None:
    first, later = record(TIGREX, 7), record(RATHIAN, 9)
    game.load(quest_file([first], [later]))
    game.set_goals("OBJECTIVES", [(0x11, TIGREX)])
    assert game.add(GIADROME, 100.0, -200.0) == OK
    clone = bytearray(first)
    struct.pack_into("<H", clone, 0, GIADROME)
    struct.pack_into("<f", clone, RECORD.fields["SPAWN_X"], 100.0)
    struct.pack_into("<f", clone, RECORD.fields["SPAWN_Z"], -200.0)
    assert game.rows() == [
        ((TIGREX, GIADROME, NONE, NONE), [first, bytes(clone)]),
        ((RATHIAN, NONE, NONE, NONE), [later]),
    ]
    assert game.count() == 3 and game.goals("OBJECTIVES")[0] == (0x11, TIGREX)


def test_add_keeps_the_spawn_point_at_zero(game: Game) -> None:
    game.load(quest_file([record(TIGREX, 7)]))
    assert game.add(TIGREX) == OK
    assert game.rows()[0][1] == [record(TIGREX, 7)] * 2
    assert game.rows()[0][0] == (TIGREX, TIGREX, NONE, NONE)


def test_add_refuses_a_full_row(game: Game) -> None:
    game.load(quest_file([record(TIGREX), record(GIADROME)]))
    before = game.read(BUFFER, DATA.size)
    assert game.add(GIADROME) == NOSPACE
    assert game.read(BUFFER, DATA.size) == before


def test_one_add_per_quest(game: Game) -> None:
    game.load(quest_file([record(TIGREX)]))
    assert game.add(GIADROME) == OK and game.add(GIADROME) == NOSPACE
    assert game.count() == 2


def test_replace_after_add_reaches_the_grown_row(game: Game) -> None:
    game.load(quest_file([record(GIADROME)]))
    assert game.add(GIADROME) == OK and game.replace(GIADROME, TIGREX) == OK
    assert game.rows()[0][0] == (TIGREX, TIGREX, NONE, NONE) and not game.has(GIADROME)


# --- the game's quest files ---


def decode(raw: bytes, factors: Sequence[int], moduli: Sequence[int], salt: bytes) -> bytes | None:
    """The quest in `raw`, or None if it is not one."""
    count = (min(len(raw), DATA.size + 0x20) - 8) // 8
    if count < 8:
        return None
    halves = list(struct.unpack_from(f"<{count * 4}H", raw, 8))
    values = [
        struct.unpack_from("<H", raw, 2 * lane)[0] or factors[lane] & 0xFFFF for lane in range(4)
    ]

    def decipher(first: int, last: int) -> None:
        for lane in range(4):
            power = pow(factors[lane], first + 1, moduli[lane])
            for at in range(first * 4 + lane, last * 4, 4):
                halves[at] ^= power * values[lane] % moduli[lane] & 0xFFFF
                power = power * factors[lane] % moduli[lane]

    decipher(0, 1)
    length = halves[0] | halves[1] << 16
    if not 0x40 <= length < DATA.size or 0x18 + length > count * 8:
        return None
    decipher(1, count)
    plain = struct.pack(f"<{count * 4}H", *halves)
    body = plain[0x18 : 0x18 + length]
    return body if hashlib.sha1(body + salt).digest() == plain[4:0x18] else None


def quest_files(extracted: files.Extracted) -> Iterator[bytes]:
    eboot = extracted.eboot()
    factors, moduli = (
        struct.unpack("<4I", eboot.read(int(address), 16))
        for address in (addresses.QUEST_CIPHER_FACTORS, addresses.QUEST_CIPHER_MODULI)
    )
    salt = eboot.read(int(addresses.QUEST_SALT), 16)
    for path in sorted((extracted.root / "data_files").glob("file_*.bin")):
        if path.stat().st_size <= DATA.size + 0x800:
            body = decode(path.read_bytes(), factors, moduli, salt)
            if body:
                yield body


@pytest.fixture(scope="module")
def quests(mhfu_data: Path) -> list[bytes]:
    return list(quest_files(files.Extracted.find(mhfu_data)))


@pytest.fixture(scope="module")
def overlay_of(mhfu_data: Path) -> Callable[[int], int]:
    """The engine's own function, run from the game_task overlay."""
    code = files.Extracted.find(mhfu_data).overlay(files.GAME_TASK).read(OVERLAY_FN, 0x300)
    machine = harness.Mips(size=0)
    machine.map(OVERLAY_FN, len(code))
    machine.unicorn.mem_write(OVERLAY_FN, code)
    end = 0x1000
    machine.map(end, 4)
    answers: dict[int, int] = {}

    def overlay(species: int) -> int:
        if species not in answers:
            machine.set_reg("a0", species)
            machine.set_reg("ra", end)
            machine.run(OVERLAY_FN, end)
            answers[species] = machine.reg("v0") & 0xFFFF
        return answers[species]

    return overlay


@pytest.fixture
def disc(quest_lib: ctypes.CDLL, overlay_of: Callable[[int], int]) -> Game:
    return Game(quest_lib, overlay_of)


HUNTS = {0x1, 0x201, 0x18004}
"""The main objective kinds of the files that hunt their id; 0x2 delivers an item."""


def begin(game: Game, body: bytes) -> None:
    """The quest as the game's begin leaves it: the file, and the objectives copied into QUEST."""
    game.load(body.ljust(DATA.size, b"\0"))
    info = struct.unpack_from("<I", body)[0]
    for source, names, mark in (
        (info + 0x20, ("OBJECTIVES", "OBJECTIVES_BASE"), 0x10),
        (0x28, ("SUB_OBJECTIVES",), 0),
    ):
        entries = [struct.unpack_from("<IH", body, source + 8 * index) for index in range(2)]
        assert {flags for flags, _ in entries} <= HUNTS | {0, 0x2}
        for name in names:
            game.set_goals(name, [(flags and flags | mark, one) for flags, one in entries])


def hunted(game: Game) -> list[tuple[str, int, int]]:
    """(list, index, species) of every objective that hunts."""
    found = []
    for name, mark in (("OBJECTIVES", 0x10), ("OBJECTIVES_BASE", 0x10), ("SUB_OBJECTIVES", 0)):
        for index, (flags, species) in enumerate(game.goals(name)):
            if flags & ~mark in ({0x1} if name == "SUB_OBJECTIVES" else HUNTS):
                found.append((name, index, species))
    return found


def test_every_quest_file_ends_before_the_scratch(quests: list[bytes]) -> None:
    assert len(quests) > 500
    assert max(map(len, quests)) + 0x10 <= DATA.fields["SCRATCH"]  # the salt is written after it


def fits(overlay_of: Callable[[int], int], species: Sequence[int]) -> bool:
    return len({overlay_of(one) for one in species} - {NO_OVERLAY}) <= 1


def test_the_big_monster_bit_is_the_discs_big_rows(quests: list[bytes], mhfu_data: Path) -> None:
    overlay = files.Extracted.find(mhfu_data).overlay(files.GAME_TASK)
    row, flags = addresses.SPECIES_TABLE, addresses.SPECIES.FLAGS
    flagged = {
        species
        for species in range(row.count)
        if overlay.read(row + species * addresses.SPECIES.stride + flags, 1)[0]
        & addresses.SPECIES_FLAG_BIG
    }
    placed = {species_of(one) for body in quests for _, records in parse(body) for one in records}
    assert flagged == placed
    assert addresses.OWN_SPECIES not in placed


def test_every_wave_of_the_disc_needs_one_overlay(
    quests: list[bytes], overlay_of: Callable[[int], int]
) -> None:
    waves = [[species_of(one) for one in records] for body in quests for _, records in parse(body)]
    assert all(fits(overlay_of, wave) for wave in waves)
    assert any(len({overlay_of(one) for one in wave}) > 1 for wave in waves)


def test_replace_every_monster_of_every_quest(
    disc: Game, quests: list[bytes], overlay_of: Callable[[int], int]
) -> None:
    subs = refused = 0
    for body in quests:
        before_rows = parse(body)
        monsters = [species_of(one) for _, records in before_rows for one in records]
        for old in dict.fromkeys(monsters):
            new = next(one for one in (TIGREX, GIADROME, RATHIAN) if one not in monsters)
            begin(disc, body)
            assert disc.count() == len(monsters) and disc.first() == monsters[0]
            goals = hunted(disc)
            held = disc.read(BUFFER, DATA.size)
            waves = [[species_of(one) for one in records] for _, records in before_rows]
            swapped = [[new if one == old else one for one in wave] for wave in waves]
            if not all(fits(overlay_of, wave) for wave in swapped):
                assert disc.replace(old, new) == BADARG
                assert disc.read(BUFFER, DATA.size) == held and hunted(disc) == goals
                refused += 1
                continue
            assert disc.replace(old, new) == OK
            assert [[species_of(one) for one in records] for _, records in disc.rows()] == swapped
            assert disc.has(new) and not disc.has(old)
            for (header, records), (old_header, old_records) in zip(
                disc.rows(), before_rows, strict=True
            ):
                assert header == tuple(new if one == old else one for one in old_header)
                assert [one[2:] for one in records] == [one[2:] for one in old_records]
            assert hunted(disc) == [
                (name, index, new if species == old else species) for name, index, species in goals
            ]
            subs += any(name == "SUB_OBJECTIVES" and one == old for name, _, one in goals)
    assert subs and refused  # some sub-objective hunts its quest's monster, some pair refuses


@pytest.mark.parametrize("new", [TIGREX, GIADROME])
def test_add_to_every_quest(
    disc: Game, quests: list[bytes], overlay_of: Callable[[int], int], new: int
) -> None:
    for body in quests:
        rows = parse(body)
        begin(disc, body)
        goals = hunted(disc)
        status = disc.add(new)
        if not rows or not rows[0][1]:  # no big monster to copy
            assert status == BADARG
        elif len(rows[0][1]) > 1:
            assert status == NOSPACE
        elif not fits(overlay_of, [species_of(rows[0][1][0]), new]):
            assert status == BADARG and disc.rows() == rows
        else:
            assert status == OK
            first = rows[0][1][0]
            clone = struct.pack("<H", new) + first[2:]
            assert disc.rows()[0][1] == [first, clone] and disc.rows()[1:] == rows[1:]
            assert disc.rows()[0][0] == (species_of(first), new, NONE, NONE)
        assert hunted(disc) == goals
