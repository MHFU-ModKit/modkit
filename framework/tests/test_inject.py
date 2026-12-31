# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Files served from the memory stick (inject.cpp, inject_plan.h) over host memory."""

import ctypes
from collections.abc import Callable, Sequence
from itertools import combinations, product
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mhfu import addresses
from modkit_testing import scripts

FRAMEWORK = Path(__file__).parents[1]
tool = scripts.load(FRAMEWORK / "tools" / "hooks.py")
HOOKS = tool.load(FRAMEWORK / "hooks.toml")
HOOK_IDS = {hook.name: number for number, hook in enumerate(HOOKS)}
TABLE = addresses.table()
QUEST_FIELDS = TABLE.structs["QUEST"].fields
TARGET = TABLE.structs["QUEST_TARGET"]
ROW = TABLE.structs["QUEST_AREA_ROW"]
SLOT = TABLE.structs["RESOURCE_SLOT"]
NODE = TABLE.structs["HEAP_NODE"]
BLOCK = TABLE.structs["RESOURCE_BLOCK"]
MANAGER = TABLE.structs["RESOURCE_MANAGER"].fields

MONSTER_FILE = int(addresses.MONSTER_PAC) + int(addresses.ENGINE_SKEW)
STAGE_FILE = int(addresses.STAGE_PAC) + int(addresses.ENGINE_SKEW)
LARGEST_STAGE, OVERHEAD, QUEST_FILE = 800768, 0x30, 0x17CE
PREFETCH = (int(addresses.PREFETCH_SLOT_FIRST), int(addresses.PREFETCH_SLOT_LAST))
WRITEBACK, INVALIDATE = 1, 2
FELYNE, CAMP, MELYNX = 0x0A, 0x12, 0x4A

QUEST, RECORDS_AT, TABLES_AT = 0x09A00000, 0x09A10000, 0x09A08000  # noaddr
SLOTS_AT, MANAGER_AT, NODES_AT = 0x08B00000, 0x08900000, 0x09000000  # noaddr
BUFFER, STRAY = 0x09400000, 0x09500000  # noaddr
QUEST_DATA = 0x09200000  # noaddr
PATH = "ms0:/port.bin"
NONE = 0xFFFFFFFF


def block(size: int) -> int:
    return (size + 15 & ~15) + OVERHEAD


class Inject:
    def __init__(self, lib: ctypes.CDLL) -> None:
        self.lib = lib
        for name in ("host_peek", "host_file_size", "host_load", "host_base", "host_size_inside"):
            getattr(lib, name).restype = ctypes.c_uint32
        lib.host_log.restype = ctypes.c_char_p
        lib.host_reset()

    # memory
    def poke(self, address: int, value: int) -> None:
        self.lib.host_poke(address, ctypes.c_uint32(value & NONE))

    def poke_bytes(self, address: int, data: bytes) -> None:
        for offset, byte in enumerate(data):
            at = address + offset
            shift = 8 * (at & 3)
            word = self.lib.host_peek(at & ~3) & ~(0xFF << shift)
            self.poke(at & ~3, word | byte << shift)

    def read(self, address: int, length: int) -> bytes:
        out = (ctypes.c_uint8 * length)()
        self.lib.host_read(address, out, length)
        return bytes(out)

    def tables(self) -> None:
        self.poke(int(addresses.RESOURCE_TABLE), SLOTS_AT)
        self.poke(int(addresses.RESOURCE_MANAGER_PTR), MANAGER_AT)
        self.poke(int(addresses.QUEST_PTR), QUEST)
        for slot in range(int(addresses.RESOURCE_SLOTS)):
            self.slot(slot, 0xFFFF, 0)

    def slot(self, index: int, file: int, data: int) -> int:
        row = SLOTS_AT + index * SLOT.size
        self.poke_bytes(row + SLOT.fields["FILE_ID"], file.to_bytes(2, "little"))
        self.poke(row + SLOT.fields["DATA"], data)
        return row + SLOT.fields["CANCELLED"]

    def heap(self, free: int, held: Sequence[tuple[int, int]] = ()) -> None:
        """Nodes: a free one of `free` bytes, then one per (slot, bytes) held by that slot."""
        nodes = [(0, free, None)] + [(used, 0, slot) for slot, used in held]
        self.poke(MANAGER_AT + MANAGER["NODES"], NODES_AT)
        for index, (used, spare, slot) in enumerate(nodes):
            node = NODES_AT + index * 0x100
            self.poke(node + NODE.fields["NEXT"], node + 0x100 if index + 1 < len(nodes) else 0)
            self.poke(node + NODE.fields["USED"], used // 16)
            self.poke(node + NODE.fields["FREE"], spare // 16)
            if slot is not None:
                self.slot(slot, 1, node + NODE.size)

    def heap_block(self, index: int, address: int, size: int, tag: int = 0x14) -> None:
        row = MANAGER_AT + MANAGER["BLOCKS"] + index * BLOCK.size
        for field, value in (("TAG", tag), ("ADDRESS", address), ("BYTES", size)):
            self.poke(row + BLOCK.fields[field], value)

    def quest(
        self,
        groups: Sequence[Sequence[int]],
        variants: Sequence[Sequence[tuple[int, Sequence[int] | None]]] = (),
    ) -> None:
        """Target groups by species; per variant, rows of (area, small monsters or None)."""
        for index in range(2):
            members = groups[index] if index < len(groups) else []
            at = QUEST + QUEST_FIELDS["TARGETS"] + index * TARGET.size
            self.poke_bytes(at + TARGET.fields["COUNT"], bytes([len(members)]))
            self.poke_bytes(at + TARGET.fields["EM_ID"], bytes(members))
        self.poke(QUEST + QUEST_FIELDS["RECORDS"], RECORDS_AT)
        self.poke(QUEST + QUEST_FIELDS["AREA_TABLES"], TABLES_AT if variants else 0)
        cursor = 0x100
        for number in range(3):
            rows = variants[number] if number < len(variants) else []
            self.poke(TABLES_AT + 4 * number, cursor if rows else 0)
            table, cursor = cursor, cursor + ROW.size * (len(rows) + 1)
            for index, (area, monsters) in enumerate(rows):
                row = RECORDS_AT + table + index * ROW.size
                self.poke(row + ROW.fields["AREA"], area)
                self.poke(row + ROW.fields["MONSTERS"], cursor if monsters else NONE)
                if monsters:
                    for member in range(4):
                        value = monsters[member] if member < len(monsters) else NONE
                        self.poke(RECORDS_AT + cursor + 4 * member, value)
                    cursor += 16
            self.poke(RECORDS_AT + table + len(rows) * ROW.size + ROW.fields["AREA"], 0)

    def in_quest(self) -> None:
        self.slot(13, QUEST_FILE, QUEST_DATA)

    # files and calls
    def size(self, file: int, size: int) -> None:
        self.lib.host_size(file, size)

    def file(self, data: bytes | None, path: str = PATH) -> None:
        self.lib.host_file(path.encode(), data or b"", -1 if data is None else len(data))

    def register(self, file: int, path: str = PATH) -> int:
        return self.lib.mhfu_inject_register(file, path.encode())

    def load(self, file: int, buffer: int, cancelled: int, size: int = NONE) -> int:
        return self.lib.host_load(file, buffer, size, 1, cancelled, 7)

    def original(self) -> tuple[int, list[int]]:
        arguments = (ctypes.c_uint32 * 7)()
        calls = self.lib.host_original(arguments)
        return calls, list(arguments)

    def reads(self) -> list[tuple[int, int]]:
        out = (ctypes.c_uint32 * 512)()
        count = self.lib.host_reads(out, 512)
        return [(out[index], out[index + 1]) for index in range(0, count, 2)]

    def heard(self) -> list[tuple[int, int, int]]:
        """(file, served, refused) as the listener saw them after each load."""
        out = (ctypes.c_uint32 * 64)()
        count = self.lib.host_heard(out, 64)
        return [(out[index], out[index + 1], out[index + 2]) for index in range(0, count, 3)]

    def own_heard(self) -> list[tuple[int, int]]:
        """(file, refused) as own_species.cpp saw them."""
        out = (ctypes.c_uint32 * 64)()
        count = self.lib.host_own_heard(out, 64)
        return [(out[index], out[index + 1]) for index in range(0, count, 2)]

    def state(self, file: int, path: str = PATH) -> tuple[int, int]:
        served = self.lib.mhfu_inject_served(file, path.encode())
        return served, self.lib.mhfu_inject_refused(file)

    def caches(self) -> list[tuple[int, int, int, int]]:
        """(kind, address, length, reads before it) of the last load's cache calls."""
        out = (ctypes.c_uint32 * 64)()
        count = self.lib.host_caches(out, 64)
        return [tuple(out[index : index + 4]) for index in range(0, count, 4)]

    def log(self) -> str:
        return self.lib.host_log().decode()

    def need(self, candidate: int, size: int) -> tuple[int, int, int]:
        out = (ctypes.c_uint32 * 3)()
        self.lib.host_need(QUEST, candidate, size, out)
        return out[0], out[1], out[2]


@pytest.fixture(scope="module")
def inject_lib(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    gen = tmp_path_factory.mktemp("hooks")
    (gen / "hooks.gen.h").write_text(tool.render_ids(HOOKS), encoding="utf-8")
    return host_lib("tests/inject_host.cpp", flags=(f"-I{gen}", f"-I{FRAMEWORK / 'tests'}"))


@pytest.fixture
def inject(inject_lib: ctypes.CDLL) -> Inject:
    made = Inject(inject_lib)
    made.tables()
    return made


def species_file(species: int) -> int:
    return MONSTER_FILE + species


def fill_sizes(inject: Inject, monsters: dict[int, int], stages: dict[int, int]) -> None:
    for species, size in monsters.items():
        inject.size(species_file(species), size)
    for area, size in stages.items():
        inject.size(STAGE_FILE + area, size)


SIZES = {
    75: 1_000_000,
    76: 600_000,
    FELYNE: 90_000,
    MELYNX: 70_000,
    CAMP: 40_000,
    30: 200_000,
    31: 150_000,
    32: 120_000,
    33: 110_000,
}
SMALL = block(SIZES[FELYNE]) + block(SIZES[CAMP])
UNLISTED = block(LARGEST_STAGE)


# --- the plan ---


def test_one_group_and_no_table(inject: Inject) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest([[75]])
    assert inject.need(species_file(75), 2_000_000) == (block(2_000_000), UNLISTED + SMALL, 1)


def test_a_file_no_list_has_is_not_counted(inject: Inject) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest([[75]])
    assert inject.need(species_file(76), 2_000_000)[2] == 0
    assert inject.need(STAGE_FILE + 5, 2_000_000)[2] == 0


@pytest.mark.parametrize(
    ("groups", "blocks"),
    [
        ([[75], [75]], [75]),
        ([[75], [75, 76]], [75]),
        ([[76], [75]], [76, 75]),
        ([[76, 75], [30]], [75, 30]),
        ([[], [30]], [30]),
    ],
)
def test_groups(inject: Inject, groups: list[list[int]], blocks: list[int]) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest(groups)
    assert inject.need(0, 0)[0] == sum(block(SIZES[species]) for species in blocks)


@pytest.mark.parametrize(("groups", "slots"), [([], 4), ([[75]], 3), ([[75], [76]], 2)])
def test_an_area_adds_its_stage_and_the_largest_in_the_free_slots(
    inject: Inject, groups: list[list[int]], slots: int
) -> None:
    stage = 900_000
    fill_sizes(inject, SIZES, {1: 500_000, 2: stage})
    inject.quest(groups, [[(1, [30, 31, 32, 33])], [(2, [30, 31, 32, 33])]])
    models = sorted(
        (block(SIZES[species]) for species in (30, 31, 32, 33, FELYNE, CAMP)), reverse=True
    )
    assert inject.need(0, 0)[1] == block(stage) + sum(models[:slots])


def test_a_species_takes_one_slot_an_area(inject: Inject) -> None:
    fill_sizes(inject, SIZES, {1: 500_000})
    inject.quest([], [[(1, [30, 30, FELYNE, CAMP])]])
    assert inject.need(0, 0)[1] == max(UNLISTED + SMALL, block(500_000) + block(SIZES[30]) + SMALL)


def test_base_is_the_largest_free_block_and_the_slots_own(inject: Inject) -> None:
    inject.heap(3_000_000, [(0, 512), (9, 1024), (12, 2048), (13, 4096)])
    assert inject.lib.host_base() == 3_000_000 // 16 * 16 + 512 + 1024 + 2048


@pytest.mark.parametrize(("file", "is_open"), [(QUEST_FILE, 1), (0x17CB, 0), (0xFFFF, 0)])
def test_open_only_in_a_quest(inject: Inject, file: int, is_open: int) -> None:
    inject.slot(13, file, QUEST_DATA)
    assert inject.lib.host_open() == is_open


@pytest.mark.parametrize(("position", "between"), [(0, ()), (1, ()), (2, (76,)), (3, (76, 30))])
def test_a_grown_member_past_the_second_counts_the_one_it_replaces_too(
    inject: Inject, position: int, between: tuple[int, ...]
) -> None:
    members = [75, 76, 30, 31]
    fill_sizes(inject, SIZES, {})
    inject.quest([members])
    grown = 2_000_000
    hole = max((block(SIZES[species]) for species in between), default=0)
    assert inject.need(species_file(members[position]), grown)[0] == block(grown) + hole


# --- the plan against the heap ---


class Heap:
    """Address-ordered first fit."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.blocks: dict[object, tuple[int, int]] = {}

    def take(self, name: object, need: int) -> bool:
        at = 0
        for start, size in sorted(self.blocks.values()):
            if start - at >= need:
                break
            at = start + size
        if at + need > self.size:
            return False
        self.blocks[name] = (at, need)
        return True


Area = tuple[int, tuple[int, ...]]


def every_load_fits(
    size_of: Callable[[int], int],
    groups: list[list[int]],
    walk: Sequence[int | Area],
    base: int,
) -> bool:
    """The engine's loads over `walk`: a group number swaps that group to its next member, an
    (area, small monsters) pair changes area."""
    heap = Heap(base)
    loaded: list[list[int]] = []
    for members in groups:
        if members and not (loaded and members[0] == loaded[0][0]):
            loaded.append(list(members))
    for number, members in enumerate(loaded):
        largest = max(size_of(species_file(species)) for species in members)
        if not heap.take(("group", number), block(largest)):
            return False
    at = [0] * len(loaded)
    for step in walk:
        if isinstance(step, int):
            if step >= len(loaded) or at[step] + 1 >= len(loaded[step]):
                continue
            at[step] += 1
            del heap.blocks["group", step]
            file = species_file(loaded[step][at[step]])
            if not heap.take(("group", step), block(size_of(file))):
                return False
            continue
        area, small = step
        for name in [name for name in heap.blocks if name[0] == "area"]:
            del heap.blocks[name]
        present = sorted({*small, CAMP}, key=lambda species: -size_of(species_file(species)))
        files = [STAGE_FILE + area]
        files += [species_file(species) for species in present[: 4 - len(loaded)]]
        for index, file in enumerate(files):
            if not heap.take(("area", index), block(size_of(file))):
                return False
    return True


UNIT = 0x8000
MEMBERS = (75, 76, 33)
small = st.lists(st.sampled_from([30, 31, 32]), max_size=2).map(tuple)
areas = st.lists(
    st.tuples(st.integers(1, 3), small), min_size=1, max_size=3, unique_by=lambda row: row[0]
)


def units(low: int, high: int) -> st.SearchStrategy[int]:
    return st.integers(low, high).map(lambda count: count * UNIT)


@settings(max_examples=600, deadline=None)
@given(data=st.data())
def test_after_a_grant_every_load_finds_a_block(
    inject_lib: ctypes.CDLL, data: st.DataObject
) -> None:
    """A grown first or third member, over natives no larger than the one before them, stages up to
    half the largest and members within the largest stage of each other. A first-fit heap has
    layouts outside that, which the sum does not bound."""
    inject = Inject(inject_lib)
    inject.tables()
    members = data.draw(st.permutations(MEMBERS), label="members")
    count = data.draw(st.sampled_from([3, 3, 3, 2, 1]), label="count")
    groups = [members[:count], data.draw(st.sampled_from([[], [32]]), label="other group")]
    rows = data.draw(areas, label="areas")
    game = {species_file(one): data.draw(units(16, 30), label="monster") for one in MEMBERS}
    ordered = sorted((game[species_file(one)] for one in groups[0]), reverse=True)
    game |= dict(zip(map(species_file, groups[0]), ordered, strict=True))
    for one in (30, 31, 32, FELYNE, CAMP):
        game[species_file(one)] = data.draw(units(1, 4), label="small")
    game[species_file(MELYNX)] = game[species_file(FELYNE)]
    for area in (1, 2, 3):
        game[STAGE_FILE + area] = data.draw(units(1, 12), label="stage")
    for file, size in game.items():
        inject.size(file, size)
    variants = [[(area, list(found) or None) for area, found in rows]]
    inject.quest(groups, variants)
    inject.in_quest()
    bigger = dict(game)
    place = data.draw(st.sampled_from([0, 2]), label="place")
    grown = species_file(groups[0][min(place, count - 1)])
    bigger[grown] += data.draw(units(1, 8), label="growth")
    inject.lib.host_file(PATH.encode(), bytes(bigger[grown]), bigger[grown])
    assert inject.register(grown) == 0
    spare = data.draw(st.integers(0, 200), label="spare") * UNIT // 2
    base = (most(bigger.__getitem__, groups, variants) + spare) // 16 * 16
    inject.heap(base)
    inject.lib.host_new_plan()
    now = game | {grown: inject.lib.host_file_size(grown)}
    if now == game:
        return
    areas_in = [(area, (FELYNE, *found)) for area, found in rows]
    for stops in product(areas_in, repeat=len(groups[0])):
        walk = [step for stop in stops for step in (stop, 0)][:-1]
        if every_load_fits(game.__getitem__, groups, walk, base):
            assert every_load_fits(now.__getitem__, groups, walk, base), walk


# --- the answers ---


def quest_for(inject: Inject, groups: list[list[int]], ours: int, spare: int = 0) -> int:
    """A quest with `groups`, `ours` bytes served for em 75, and `spare` bytes of heap over what
    that needs."""
    fill_sizes(inject, SIZES, {})
    inject.quest(groups)
    inject.in_quest()
    inject.file(bytes(ours))
    assert inject.register(species_file(75)) == 0
    need = sum(inject.need(species_file(75), ours)[:2])
    base = need + spare
    inject.heap(base // 16 * 16 if base % 16 == 0 else (base // 16 + 1) * 16)
    inject.lib.host_new_plan()
    return need


@pytest.mark.parametrize(("spare", "granted"), [(0, True), (-16, False)])
def test_granted_up_to_the_last_byte(inject: Inject, spare: int, granted: bool) -> None:
    quest_for(inject, [[75]], 2_000_000, spare)
    assert inject.lib.host_file_size(species_file(75)) == (2_000_000 if granted else SIZES[75])
    assert ("granted" if granted else "refused") in inject.log()


def test_the_answer_holds_for_the_plan(inject: Inject) -> None:
    quest_for(inject, [[75]], 2_000_000)
    assert inject.lib.host_file_size(species_file(75)) == 2_000_000
    inject.file(bytes(3_000_000))
    assert inject.lib.host_file_size(species_file(75)) == 2_000_000
    inject.lib.host_new_plan()
    assert inject.lib.host_file_size(species_file(75)) == SIZES[75]


def test_first_asked_first_served(inject: Inject) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest([[75], [76]])
    inject.in_quest()
    for species in (75, 76):
        inject.file(bytes(2_000_000), f"ms0:/{species}.bin")
        assert inject.register(species_file(species), f"ms0:/{species}.bin") == 0
    one = block(2_000_000) + block(SIZES[76]) + UNLISTED + SMALL
    inject.heap((one + 15) // 16 * 16)
    inject.lib.host_new_plan()
    assert inject.lib.host_file_size(species_file(75)) == 2_000_000
    assert inject.lib.host_file_size(species_file(76)) == SIZES[76]


def test_a_second_file_counts_the_first_at_its_granted_size(inject: Inject) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest([[75], [76]])
    inject.in_quest()
    for species, size in ((75, 2_000_000), (76, 700_000)):
        inject.file(bytes(size), f"ms0:/{species}.bin")
        assert inject.register(species_file(species), f"ms0:/{species}.bin") == 0
    one = block(2_000_000) + block(SIZES[76]) + UNLISTED + SMALL
    inject.heap((one + 50_000) // 16 * 16)
    inject.lib.host_new_plan()
    assert inject.lib.host_file_size(species_file(75)) == 2_000_000
    assert inject.lib.host_file_size(species_file(76)) == SIZES[76]


@pytest.mark.parametrize("data", [None, b"tiny", bytes(1000)])
def test_never_less_than_the_games(inject: Inject, data: bytes | None) -> None:
    quest_for(inject, [[75]], 2_000_000)
    inject.file(data)
    assert inject.lib.host_file_size(species_file(75)) == SIZES[75]


@pytest.mark.parametrize("state", ["no plan", "no quest", "not registered"])
def test_the_games_size_outside_a_quest(inject: Inject, state: str) -> None:
    fill_sizes(inject, SIZES, {})
    inject.quest([[75]])
    inject.heap(8_000_000)
    inject.file(bytes(2_000_000))
    assert inject.register(species_file(76 if state == "not registered" else 75)) == 0
    if state != "no quest":
        inject.in_quest()
    if state != "no plan":
        inject.lib.host_new_plan()
    assert inject.lib.host_file_size(species_file(75)) == SIZES[75]


monsters = st.sampled_from([75, 76, 30, 31, 32])
rows = st.lists(
    st.tuples(st.integers(1, 4), st.none() | st.lists(monsters, min_size=1, max_size=4)),
    min_size=1,
    max_size=4,
)
sizes = st.integers(16, 3_000_000)


def most(
    size_of: Callable[[int], int],
    groups: list[list[int]],
    variants: list[list[tuple[int, list[int] | None]]],
) -> int:
    """The bytes of the fullest set of blocks the engine can load in an area."""
    loaded: list[list[int]] = []
    for members in groups:
        if members and not (loaded and members[0] == loaded[0][0]):
            loaded.append(members)
    held = sum(
        block(max(size_of(species_file(species)) for species in members)) for members in loaded
    )
    free = 4 - len(loaded)
    areas = []
    for area, small in [row for variant in variants for row in variant]:
        for felyne in (FELYNE, MELYNX):
            present = sorted({felyne, CAMP, *(small or [])})
            for chosen in combinations(present, min(free, len(present))):
                models = sum(block(size_of(species_file(species))) for species in chosen)
                areas.append(block(size_of(STAGE_FILE + area)) + models)
    return held + max(areas)


@settings(max_examples=300, deadline=None)
@given(
    groups=st.lists(st.lists(monsters, min_size=1, max_size=3), min_size=0, max_size=2),
    variants=st.lists(rows, min_size=1, max_size=3),
    game=st.lists(sizes, min_size=12, max_size=12),
    growth=st.lists(st.integers(1, 1_000_000), min_size=3, max_size=3),
    slack=st.integers(-1_500_000, 1_500_000),
)
def test_after_any_grant_every_area_fits(
    inject_lib: ctypes.CDLL,
    groups: list[list[int]],
    variants: list[list[tuple[int, list[int] | None]]],
    game: list[int],
    growth: list[int],
    slack: int,
) -> None:
    inject = Inject(inject_lib)
    inject.tables()
    files = [species_file(species) for species in (75, 76, 30, 31, 32, FELYNE, MELYNX, CAMP)]
    files += [STAGE_FILE + area for area in (1, 2, 3, 4)]
    now = dict(zip(files, game, strict=True))
    for file, size in now.items():
        inject.size(file, size)
    inject.quest(groups, variants)
    inject.in_quest()
    asked = [species_file(75), species_file(30), STAGE_FILE + 1]
    bigger = dict(now)
    for number, (file, more) in enumerate(zip(asked, growth, strict=True)):
        bigger[file] += more
        inject.lib.host_file(f"ms0:/{number}".encode(), bytes(bigger[file]), bigger[file])
        assert inject.register(file, f"ms0:/{number}") == 0
    base = max(0, most(bigger.__getitem__, groups, variants) + slack) // 16 * 16
    inject.heap(base)
    inject.lib.host_new_plan()
    granted = False
    for file in asked:
        answer = inject.lib.host_file_size(file)
        granted |= answer > now[file]
        now[file] = answer
    if granted:
        assert most(now.__getitem__, groups, variants) <= base


# --- the load ---

FILE = species_file(75)
ROOM = 0x30000


def ready(inject: Inject, data: bytes | None, slot: int = 9, buffer: int = BUFFER) -> int:
    """A DataManager load of FILE, `data` on the stick; the cancel flag's address."""
    inject.size(FILE, ROOM)
    inject.file(data)
    assert inject.register(FILE) == 0
    inject.heap_block(3, buffer, ROOM)
    return inject.slot(slot, FILE, buffer)


def test_the_file_is_read_and_nothing_queued(inject: Inject) -> None:
    data = bytes(range(256)) * 600
    cancelled = ready(inject, data)
    inject.lib.host_fill(BUFFER, 0xAA, ROOM)
    assert inject.load(FILE, BUFFER, cancelled) == 1
    assert inject.original()[0] == 0
    assert inject.read(BUFFER, ROOM) == data + bytes(ROOM - len(data))
    reads = len(inject.reads())
    assert inject.caches() == [(INVALIDATE, BUFFER, ROOM, 0), (WRITEBACK, BUFFER, ROOM, reads)]
    assert f"file {FILE}: {len(data)} bytes from {PATH}" in inject.log()


@pytest.mark.parametrize("offset", [0, 16, 48])
def test_pieces_start_64_byte_aligned(inject: Inject, offset: int) -> None:
    data = bytes(0x28000)
    cancelled = ready(inject, data, buffer=BUFFER + offset)
    inject.load(FILE, BUFFER + offset, cancelled)
    reads = inject.reads()
    assert sum(size for _, size in reads) == len(data)
    assert reads[0][0] == BUFFER + offset
    assert all(address % 64 == 0 and size <= 0x10000 for address, size in reads[1:])


@pytest.mark.parametrize(
    ("data", "limit", "why"),
    [
        (None, -1, "no file"),
        (b"x" * 0x3F, -1, "too short"),
        (bytes(ROOM + 1), -1, "longer than the room"),
        (bytes(0x2000), 0x1000, "short read"),
    ],
)
def test_a_failure_gives_the_game_its_own_call(
    inject: Inject, data: bytes | None, limit: int, why: str
) -> None:
    cancelled = ready(inject, data)
    inject.lib.host_read_limit(limit)
    assert inject.load(FILE, BUFFER, cancelled) == 0x600D
    assert inject.original() == (1, [1, FILE, BUFFER, NONE, 1, cancelled, 7])
    assert inject.lib.host_size_inside() == ROOM
    assert why in inject.log() and "the game's own file is loaded" in inject.log()


def test_a_file_grown_since_its_size_was_asked(inject: Inject) -> None:
    quest_for(inject, [[75]], 2_000_000)
    assert inject.lib.host_file_size(FILE) == 2_000_000
    inject.heap_block(0, BUFFER, 2_000_000)
    inject.file(bytes(2_000_001))
    assert inject.load(FILE, BUFFER, inject.slot(9, FILE, BUFFER)) == 0x600D
    assert "longer than the room" in inject.log()


def test_what_a_short_read_left_is_out_of_the_cache_before_the_games_load(
    inject: Inject,
) -> None:
    cancelled = ready(inject, bytes(0x2000))
    inject.lib.host_read_limit(0x1000)
    inject.load(FILE, BUFFER, cancelled)
    reads = len(inject.reads())
    assert inject.caches() == [(INVALIDATE, BUFFER, ROOM, 0), (INVALIDATE, BUFFER, ROOM, reads)]


@pytest.mark.parametrize("slot", PREFETCH)
def test_a_prefetch_slot_has_the_answered_room(inject: Inject, slot: int) -> None:
    quest_for(inject, [[75]], 2_000_000)
    assert inject.lib.host_file_size(FILE) == 2_000_000
    inject.heap_block(3, BUFFER, 0x1000)
    assert inject.load(FILE, BUFFER, inject.slot(slot, FILE, BUFFER)) == 1
    assert inject.original()[0] == 0


def test_a_freed_index_row_is_no_room(inject: Inject) -> None:
    cancelled = ready(inject, bytes(ROOM + 1))
    inject.heap_block(3, BUFFER, 2 * ROOM, tag=NONE)
    assert inject.load(FILE, BUFFER, cancelled) == 0x600D
    assert "longer than the room" in inject.log()


def test_while_the_games_load_is_queued_the_size_is_the_games(inject: Inject) -> None:
    quest_for(inject, [[75]], 2_000_000)
    assert inject.lib.host_file_size(FILE) == 2_000_000
    inject.file(None)
    inject.heap_block(3, BUFFER, 2_000_000)
    assert inject.load(FILE, BUFFER, inject.slot(9, FILE, BUFFER)) == 0x600D
    assert inject.lib.host_size_inside() == SIZES[75]
    assert inject.lib.host_file_size(FILE) == 2_000_000


def test_another_callers_load_leaves_the_outcome(inject: Inject) -> None:
    hunt(inject, 0)
    inject.load(FILE, BUFFER, STRAY)
    assert inject.state(FILE) == SERVED and inject.heard() == [(FILE, *SERVED)]


@pytest.mark.parametrize("case", ["another caller", "another buffer", "no buffer", "not ours"])
def test_other_loads_are_the_games(inject: Inject, case: str) -> None:
    cancelled = ready(inject, bytes(0x1000))
    file = FILE + 1 if case == "not ours" else FILE
    buffer = {"another buffer": STRAY, "no buffer": 0}.get(case, BUFFER)
    cancelled = STRAY if case == "another caller" else cancelled
    for _ in range(2):
        assert inject.load(file, buffer, cancelled, size=64) == 0x600D
    assert inject.original() == (2, [1, file, buffer, 64, 1, cancelled, 7])
    assert inject.log().count("left to the game") == (case in ("another caller", "another buffer"))


# --- what the last load gave ---

SERVED, REFUSED = (1, 0), (0, 1)


def hunt(inject: Inject, spare: int, data: bytes | None = bytes(2_000_000)) -> None:
    """One quest's load of FILE with `spare` bytes of heap over what the port needs."""
    need = quest_for(inject, [[75]], 2_000_000, spare)
    assert need
    inject.file(data)
    answer = inject.lib.host_file_size(FILE)
    inject.heap_block(3, BUFFER, answer)
    inject.load(FILE, BUFFER, inject.slot(9, FILE, BUFFER))


def test_nothing_is_served_or_refused_before_a_load(inject: Inject) -> None:
    quest_for(inject, [[75]], 2_000_000)
    assert inject.state(FILE) == inject.state(FILE + 1) == (0, 0)


@pytest.mark.parametrize(
    ("spare", "data", "state"),
    [(0, bytes(2_000_000), SERVED), (-16, bytes(2_000_000), REFUSED), (0, None, REFUSED)],
    ids=["granted", "refused", "no file"],
)
def test_the_load_says_what_the_game_got(
    inject: Inject, spare: int, data: bytes | None, state: tuple[int, int]
) -> None:
    hunt(inject, spare, data)
    assert inject.state(FILE) == state
    assert inject.heard() == [(FILE, *state)]


def test_a_granted_hunt_after_a_refused_one(inject: Inject) -> None:
    hunt(inject, -16)
    assert inject.state(FILE) == REFUSED
    inject.heap(16_000_000)
    inject.lib.host_new_plan()
    answer = inject.lib.host_file_size(FILE)
    inject.heap_block(3, BUFFER, answer)
    assert inject.load(FILE, BUFFER, inject.slot(9, FILE, BUFFER)) == 1
    assert inject.state(FILE) == SERVED
    assert inject.heard() == [(FILE, *REFUSED), (FILE, *SERVED)]
    assert inject.own_heard() == [(FILE, 1), (FILE, 0)]


OTHER = "ms0:/other.bin"


def test_registering_again_keeps_the_plans_answer(inject: Inject) -> None:
    hunt(inject, 0)
    inject.file(bytes(3_000_000))
    assert inject.register(FILE) == 0
    assert inject.lib.host_file_size(FILE) == 2_000_000 and inject.state(FILE) == SERVED


def test_another_path_holds_from_the_next_plan(inject: Inject) -> None:
    hunt(inject, 0)
    inject.file(bytes(1_500_000), OTHER)
    assert inject.register(FILE, OTHER) == 0
    assert inject.lib.host_file_size(FILE) == 2_000_000
    assert inject.load(FILE, BUFFER, inject.slot(9, FILE, BUFFER)) == 1
    assert f"2000000 bytes from {PATH}" in inject.log()
    assert inject.state(FILE) == SERVED and inject.state(FILE, OTHER)[0] == 0
    inject.lib.host_new_plan()
    assert inject.state(FILE) == inject.state(FILE, OTHER) == (0, 0)
    assert inject.lib.host_file_size(FILE) == 1_500_000


def test_the_first_path_again_cancels_the_change(inject: Inject) -> None:
    hunt(inject, 0)
    assert inject.register(FILE, OTHER) == inject.register(FILE) == 0
    inject.lib.host_new_plan()
    assert inject.state(FILE) == SERVED and inject.lib.host_file_size(FILE) == 2_000_000


# --- registration ---


@pytest.mark.parametrize(("file", "path"), [(0, PATH), (0x10000, PATH), (1, ""), (1, "x" * 160)])
def test_a_bad_registration(inject: Inject, file: int, path: str) -> None:
    assert inject.register(file, path) < 0
    assert inject.lib.host_installed() == 0


def test_the_table_holds_eight_files_and_takes_one_again(inject: Inject) -> None:
    assert [inject.register(file) for file in range(1, 9)] == [0] * 8
    assert inject.register(9) < 0 and inject.register(8) == 0
    assert inject.lib.host_installed() == 2


@pytest.mark.parametrize("row", ["file_size", "file_load_async"])
def test_a_refused_hook_releases_both(inject: Inject, row: str) -> None:
    inject.lib.host_refuse(HOOK_IDS[row])
    assert inject.register(FILE) < 0
    assert inject.lib.host_released() == 1


# --- the game's files ---


def test_the_plans_constants_bound_the_discs_files(mhfu_data: Path) -> None:
    def size(number: int) -> int:
        return (mhfu_data / f"file_{number:05d}.bin").stat().st_size

    stages = range(int(addresses.STAGE_PAC) + 1, int(addresses.MONSTER_PAC))
    present = [number for number in stages if (mhfu_data / f"file_{number:05d}.bin").exists()]
    assert max(map(size, present)) <= LARGEST_STAGE
    assert size(int(addresses.MONSTER_PAC) + MELYNX) <= size(int(addresses.MONSTER_PAC) + FELYNE)


# --- a stand-in for the game's own file ---

STAND_IN = species_file(76)


@pytest.mark.parametrize("data", [None, bytes(4)], ids=["missing", "refused"])
def test_the_stand_in_is_read_where_ours_cannot_be(inject: Inject, data: bytes | None) -> None:
    cancelled = ready(inject, data)
    inject.size(STAND_IN, ROOM - 0x100)
    inject.lib.mhfu_inject_stand_in(FILE, STAND_IN)
    assert inject.lib.host_file_size(FILE) == ROOM - 0x100
    inject.load(FILE, BUFFER, cancelled)
    calls, arguments = inject.original()
    assert (calls, arguments[1]) == (1, STAND_IN)


def test_another_callers_load_gets_the_stand_in_its_size_names(inject: Inject) -> None:
    ready(inject, bytes(0x1000))
    inject.size(STAND_IN, ROOM)
    inject.lib.mhfu_inject_stand_in(FILE, STAND_IN)
    inject.load(FILE, BUFFER, STRAY)
    assert inject.original()[1][1] == STAND_IN


def test_a_file_the_plan_refuses_is_sized_as_the_stand_in(inject: Inject) -> None:
    quest_for(inject, [[75]], 3_000_000, spare=-16)
    inject.lib.mhfu_inject_stand_in(FILE, STAND_IN)
    assert inject.lib.host_file_size(FILE) == SIZES[76]


def test_ours_is_read_with_a_stand_in_named(inject: Inject) -> None:
    cancelled = ready(inject, bytes(0x1000))
    inject.size(STAND_IN, ROOM)
    inject.lib.mhfu_inject_stand_in(FILE, STAND_IN)
    assert inject.load(FILE, BUFFER, cancelled) == 1
    assert inject.original()[0] == 0
