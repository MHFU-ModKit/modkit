# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import asyncio
import struct
import threading
from collections.abc import Iterator

import pytest
from mhfu import addresses, files, stage
from mhfu.cli import main
from mhfu.overlay import TEXT, Overlay
from modkit_testing import mips as asm
from ppsspp_debug.testing import FakePPSSPP

HEAP = addresses.USER_RAM + 0x10_0000
SPOTS = addresses.USER_RAM + 0x20_0000
SPAWNS = addresses.USER_RAM + 0x30_0000
POPO = addresses.USER_RAM + 0x40_0000


class Game:
    """A FakePPSSPP over the user partition on its own loop thread, for the blocking client."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.fake = FakePPSSPP(
            base=addresses.USER_RAM, size=addresses.USER_RAM_END - addresses.USER_RAM
        )
        self.run(self.fake.__aenter__())

    def run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def put(self, address: int, data: bytes) -> None:
        offset = address - addresses.USER_RAM
        self.fake.memory[offset : offset + len(data)] = data

    def close(self) -> None:
        self.run(self.fake.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


@pytest.fixture
def live(monkeypatch) -> Iterator[Game]:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    game = Game()
    game.put(addresses.MAP_MANAGER_PTR, u32(HEAP))
    game.put(HEAP + addresses.MAP_MANAGER.ROW, u32(11))
    game.put(HEAP + addresses.MAP_MANAGER.STAGE, struct.pack("<H", 98))
    game.put(addresses.PLAYER_ENTITY + addresses.ENTITY.POSITION, struct.pack("<3f", 1000, 0, 2000))
    game.put(addresses.RESOURCE_TABLE, u32(HEAP + 0x1000))
    slot = struct.pack("<HHII", 2, files.engine_id(files.stage_pac(98)), HEAP + 0x8000, 0)
    game.put(HEAP + 0x1000, slot)
    for index in range(10):
        x, radius = (stage.SPOT_END_X, 0.0) if index % 5 == 4 else (1000.0 + index, 200.0)
        game.put(
            SPOTS + 0x18 * index,
            struct.pack("<4f4H", x, 0, 2000, radius, index - index // 5, 6, 3, 2),
        )
    game.put(addresses.GATHER_SPOT_CURRENT, u32(SPOTS + 0x18))
    for index, (health, ent) in enumerate(((54, 2), (stage.NO_HP, stage.NO_ENTITY))):
        rec = struct.pack("<I3f6H", 7, 5000, 50, 7000, index, 2, 100, health, ent, 0)
        game.put(SPAWNS + 0x40 * index, rec)
    game.put(addresses.ENTITY_REGISTRY + 4 * 3, u32(POPO))
    game.put(POPO, u32(addresses.POPO_VTABLE))
    game.put(POPO + addresses.ENTITY.HP, struct.pack("<H", 54))
    yield game
    game.close()


def test_spots(live, capsys):
    assert main(["stage", "spots", "--port", str(live.fake.port)]) == 0
    out = capsys.readouterr().out
    assert "stage st098 (row 11)" in out
    assert f"{files.stage_pac(98)}@{HEAP + 0x8000:08X}" in out
    assert f"at 0x{HEAP + 0x8000:08X}" in out
    assert f"8 slots at 0x{SPOTS:08X}" in out
    assert f"{SPOTS + 0x18:08X}   1" in out and "the hunter is here" in out


def test_spawns(live, capsys):
    assert main(["stage", "spawns", "--port", str(live.fake.port)]) == 0
    out = capsys.readouterr().out
    assert f"2 records from 0x{SPAWNS:08X}" in out
    assert f"popo       {POPO:08X}" in out and "hp=54" in out
    assert "1 records belong to other areas" in out


def test_ids(game, capsys):
    assert main(["stage", "ids", "--data", str(game.root)]) == 0
    out = capsys.readouterr().out
    assert "st046_4d" in out and "267 overlays, 282 PACs" in out


def test_maps_exits_surfaces(game, capsys):
    data = ["--data", str(game.root)]
    assert main(["stage", "maps", *data]) == 0
    assert "row 11 n=10 entry=st098" in capsys.readouterr().out
    assert main(["stage", "exits", "98", "--check", *data]) == 0
    out = capsys.readouterr().out
    assert "-> st099" in out and "flagged: 0" in out
    assert main(["stage", "exits", *data]) == 0
    assert "555 exits over 226 stages" in capsys.readouterr().out
    assert main(["stage", "surfaces", "98", *data]) == 0
    assert "id 7" in capsys.readouterr().out
    assert main(["stage", "surfaces", *data]) == 0
    assert "0x0080" in capsys.readouterr().out


# --- offline commands over a synthetic game ---

LOAD = 0x0010_0000
MAP_ROW_BASES = {11: (98, 99, 95), 12: (139, 140)}


def overlay(name: str, text: bytes, data: bytes = b"", load: int = LOAD) -> Overlay:
    header = struct.pack("<4sIIIIIII", b"MWo3", 1, load, len(text), len(data), 0x40, 0, 0)
    return Overlay((header + name.encode()).ljust(TEXT, b"\0") + text + data)


def stage_with_exits(number: int, targets: tuple[tuple[int, int], ...]) -> Overlay:
    """A stage overlay whose parameter object has an exit per (target, flag) and a surface table
    of masks 1 and 0x80."""
    text_size, data_start = 0x20, LOAD + TEXT + 0x20
    params = data_start + 0x40
    text = struct.pack(
        "<8I",
        asm.lui("v0", asm.hi(params)),
        asm.RET,
        asm.addiu("v0", "v0", asm.lo(params)),
        *[0] * 5,
    )
    assert len(text) == text_size
    data = bytearray(0x200)
    fields = addresses.STAGE_PARAMS
    struct.pack_into("<I", data, 0x40 + fields.SURFACES, data_start + 0x1E0)
    struct.pack_into("<I", data, 0x40 + fields.SPHERES, data_start + 0x180)
    struct.pack_into("<10H", data, 0x40 + fields.SLOTS, 1, 2, 3, *[stage.NO_SLOT] * 7)
    struct.pack_into("<I", data, 0x40 + fields.EXITS, data_start + 0x100)
    data[0x40 + fields.EXIT_COUNT] = len(targets)
    for index, (target, flag) in enumerate(targets):
        record = struct.pack(
            "<HH3f2f12x3fH2x", target, flag, 100, 0, 200, 500, 1000, 7, 8, 9, 0x4000 * (index + 1)
        )
        data[0x100 + index * len(record) : 0x100 + (index + 1) * len(record)] = record
    data[0x1E0:0x1E8] = struct.pack("<2I", 0x1, 0x80)
    return overlay(f"stage{number:03d}.ovl", text, bytes(data))


def map_table_overlay() -> Overlay:
    """game_sub.ovl holding MAP_TABLE with the rows of MAP_ROW_BASES."""
    rows, lists = bytearray(stage.MAP_ROWS * 8), bytearray()
    list_base = addresses.MAP_TABLE + len(rows)
    for row, stages in MAP_ROW_BASES.items():
        struct.pack_into("<II", rows, 8 * row, len(stages), list_base + len(lists))
        lists += struct.pack(f"<{len(stages)}H", *stages)
    return overlay(
        "game_sub.ovl", bytes(0x20), bytes(rows + lists), addresses.MAP_TABLE - TEXT - 0x20
    )


EXIT_STAGES = {
    5: ((98, 0),),
    98: ((99, 1), (140, 0)),
    99: ((98, 0),),
}


@pytest.fixture(scope="module")
def offline(tmp_path_factory) -> str:
    """A game with a map table and all stage overlays, those of EXIT_STAGES with exits."""
    root = tmp_path_factory.mktemp("offline")
    folder = root / "data_files"
    folder.mkdir()
    bare = overlay("bare.ovl", struct.pack("<2I", asm.RET, asm.NOP))
    (folder / f"file_{files.GAME_SUB:05d}.bin").write_bytes(map_table_overlay().file)
    for number in files.STAGES:
        built = stage_with_exits(number, EXIT_STAGES[number]) if number in EXIT_STAGES else bare
        (folder / f"file_{files.stage_overlay(number):05d}.bin").write_bytes(built.file)
    return str(root)


def run(capsys, *argv) -> tuple[int, str]:
    code = main([*argv])
    return code, capsys.readouterr().out


def test_ids_lists_every_stage(offline, capsys):
    code, out = run(capsys, "stage", "ids", "--data", offline)
    lines = out.splitlines()
    assert code == 0 and lines[1].split()[:3] == [
        "st000",
        f"file_{files.stage_overlay(0):05d}",
        "bare.ovl",
    ]
    assert lines[1].split()[3:] == ["-", "-"]
    row = next(line for line in lines if line.startswith("st098"))
    assert row.split() == [
        "st098",
        f"file_{files.stage_overlay(98):05d}",
        "stage098.ovl",
        f"file_{files.stage_pac(98):05d}",
        "11",
    ]
    assert next(line for line in lines if line.startswith("st099")).split()[-1] == "11"
    assert "st046_4d" in out and "(lobby variant)" in out
    assert lines[-1] == "267 overlays, 282 PACs"


def test_maps_lists_the_rows_with_stages(offline, capsys):
    code, out = run(capsys, "stage", "maps", "--data", offline)
    assert code == 0 and out.splitlines() == [
        "row 11 n=3  entry=st098  areas: st098 st099 st095",
        "row 12 n=2  entry=st139  areas: st139 st140",
    ]


def test_exits_of_one_stage(offline, capsys):
    code, out = run(capsys, "stage", "exits", "98", "--check", "--data", offline)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "st098  stage098.ovl"
    assert lines[1] == (
        "   -> st099*  trigger (    100      0     200) r=500 h=1000   land "
        "(      7      8       9) facing 90 deg"
    )
    assert lines[2].startswith("   -> st140   trigger") and lines[2].endswith(
        "facing 180 deg   !! the target shares no map with this stage"
    )
    assert lines[3:] == ["one-way (no exit back): st098->st140", "flagged: 1"]


def test_exits_of_every_stage(offline, capsys):
    code, out = run(capsys, "stage", "exits", "--data", offline)
    assert code == 0 and "   !! " not in out
    assert out.count("\nst0") + out.startswith("st0") == 3
    assert "\n4 exits over 3 stages\n" in out
    assert out.splitlines()[-1] == "one-way (no exit back): st005->st098, st098->st140"
    flagged = run(capsys, "stage", "exits", "--check", "--data", offline)[1]
    assert flagged.count("!! the target shares no map") == 2 and flagged.endswith("flagged: 2\n")


def test_exits_of_a_stage_without_any(offline, capsys):
    code, out = run(capsys, "stage", "exits", "7", "--data", offline)
    assert code == 0 and out == "one-way (no exit back): -\n"


def test_surfaces_of_one_stage(offline, capsys):
    code, out = run(capsys, "stage", "surfaces", "98", "--data", offline)
    lines = out.splitlines()
    assert code == 0 and lines[0].startswith("st098  stage098.ovl parameter object 0x")
    assert lines[1:3] == ["  id 0  mask 0x0001", "  id 1  mask 0x0080"]


def test_surfaces_of_a_stage_without_parameters(offline, capsys):
    code, out = run(capsys, "stage", "surfaces", "7", "--data", offline)
    assert (code, out) == (1, "st007  bare.ovl has no parameter object\n")


def test_surface_census_counts_stages_per_mask(offline, capsys):
    code, out = run(capsys, "stage", "surfaces", "--data", offline)
    rows = [line.split() for line in out.splitlines()]
    assert code == 0 and rows[0] == ["mask", "stages"]
    assert rows[1:] == [["0x0000", "3"], ["0x0001", "3"], ["0x0080", "3"]]


def test_offline_command_needs_the_game(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("MHFU_DATA", raising=False)
    assert main(["stage", "maps", "--data", str(tmp_path)]) == 1
    assert "run `mhp-formats extract` first" in capsys.readouterr().err


# --- live, edge cases ---


def test_spots_name_the_areas_of_the_row(live, offline, capsys):
    assert main(["stage", "spots", "--port", str(live.fake.port), "--data", offline]) == 0
    out = capsys.readouterr().out
    assert "st099" in out and "st095" in out and "grp" not in out


def test_spots_beyond_the_row_are_numbered_groups(live, capsys):
    assert main(["stage", "spots", "--port", str(live.fake.port)]) == 0
    assert "grp 0" in capsys.readouterr().out


def test_spots_show_an_unused_slot(live, capsys):
    live.put(SPOTS + 0x18 * 8, struct.pack("<4f4H", 0, 0, 0, 0, 7, 0, 0, 0))
    assert main(["stage", "spots", "--port", str(live.fake.port)]) == 0
    assert "(unused slot)" in capsys.readouterr().out


def test_spots_without_a_table(live, capsys):
    live.put(SPOTS, bytes(0x18 * 10))
    assert main(["stage", "spots", "--port", str(live.fake.port)]) == 1
    assert "no gathering-spot table found" in capsys.readouterr().out


def test_spawns_without_a_table(live, capsys):
    live.put(SPAWNS, bytes(0x80))
    assert main(["stage", "spawns", "--port", str(live.fake.port)]) == 1
    assert "no spawn table found" in capsys.readouterr().out
