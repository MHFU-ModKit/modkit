# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live push against fake memory: a loader that puts a PAC down and fixes it up as the
game does, and a fake PPSSPP for the watchpoint the catch waits on."""

import asyncio
import io
import json
import struct
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from mhfu import addresses, files
from mhfu.files import Extracted
from mhfu.memory import Image, Live, Memory, Space
from mhfu_studio.cli import main
from mhfu_studio.stage import collision, live
from mhfu_studio.stage.file import TEXTURES, StageFile
from mhp_formats.fu.stage import BASE, GRID_POINTER, TERM, TRI_SIZE, TRIS_POINTER
from ppsspp_debug import Client
from ppsspp_debug.testing import FakePPSSPP

PAC = addresses.USER_RAM + 0x10_0000
TABLE = addresses.MAP_MANAGER_PTR + 0x1000
MANAGER = addresses.MAP_MANAGER_PTR + 0x400

OPS = [
    {"op": "move", "group": 0, "vertices": [0, 1, 2], "by": [0, 40, 0]},
    {"op": "move", "group": None, "box": [-1, -1, -1, 751, 1, 1001], "by": [600, 0, 0]},
    {"op": "collision", "group": None, "solid_box": [100, 0, 100, 300, 200, 300]},
    {"op": "collision", "group": None, "chunk": 0, "tri": 1, "flags": {"material": 10}},
    {"op": "texture", "slot": 1, "rgb": [9, 9, 9]},
]


def load(mem: Memory, stage_file: StageFile, pac: int = PAC, loaded: bool = True) -> None:
    """Put the PAC down as the loader does: bytes, then every collision offset a pointer."""
    mem.write(pac, stage_file.data)
    for chunk_index, hits in enumerate(stage_file.chunks):
        chunk_address = pac + stage_file.chunk_offset(chunk_index)
        base = chunk_address + BASE
        tris = base + mem.u32(chunk_address + TRIS_POINTER)
        mem.write_u32(chunk_address + GRID_POINTER, base + mem.u32(chunk_address + GRID_POINTER))
        mem.write_u32(chunk_address + TRIS_POINTER, tris)
        grid = mem.u32(chunk_address + GRID_POINTER)
        for cell, head in enumerate(hits.heads()):
            mem.write_u32(grid + 4 * cell, base + head)
            run = base + head
            while (word := mem.u32(run)) != TERM:
                mem.write_u32(run, tris + word)
                run += 4
    mem.write_u32(addresses.RESOURCE_TABLE, TABLE)
    slot = struct.pack(
        "<HHII", 2 if loaded else 0, files.engine_id(files.stage_pac(stage_file.number)), pac, 0
    )
    mem.write(TABLE, slot)
    mem.write_u32(addresses.MAP_MANAGER_PTR, MANAGER)
    mem.write_u16(MANAGER + addresses.MAP_MANAGER.STAGE, stage_file.number)


def walk(mem: Memory, stage_file: StageFile, pac: int = PAC) -> list[list[set[bytes]]]:
    """The live broadphase: per chunk, per cell, the records its list points at."""
    out = []
    for chunk_index, hits in enumerate(stage_file.chunks):
        chunk_address = pac + stage_file.chunk_offset(chunk_index)
        grid = mem.u32(chunk_address + GRID_POINTER)
        cells = []
        for cell in range(len(hits.cells)):
            run, found = mem.u32(grid + 4 * cell), set()
            while (word := mem.u32(run)) != TERM:
                found.add(mem.read(word, TRI_SIZE))
                run += 4
            cells.append(found)
        out.append(cells)
    return out


def offline(plan: collision.Plan) -> list[list[set[bytes]]]:
    coll = plan.collision()
    return [
        [{hits.tris[triangle].to_bytes() for triangle in run} for run in hits.cells]
        for hits in coll.chunks
    ]


@pytest.fixture
def mem() -> Space:
    return Space(
        [
            Image(bytes(0x2000), addresses.MAP_MANAGER_PTR),
            Image(bytes(0x10000), PAC),
            Image(bytes(0x10000), addresses.STAGE_SCRATCH),
        ]
    )


@pytest.fixture
def push(stage_file: StageFile, assets: Path) -> live.Push:
    return live.prepare(stage_file, OPS, assets)


def test_pac_address(mem: Space, stage_file: StageFile):
    assert live.pac_address(mem, 1) is None
    load(mem, stage_file, loaded=False)
    assert live.pac_address(mem, 1) is None
    load(mem, stage_file)
    assert live.pac_address(mem, 1) == PAC and live.pac_address(mem, 2) is None


def test_prepare(push: live.Push):
    assert (
        [block_name.name for block_name in push.mesh] == ["sub 0"]
        and push.textures
        and push.collision
    )
    assert push.textures.offset == push.stage.table[TEXTURES][0]
    assert len(push.patches) == 3 and not push.findings
    assert live.shadowed(push) == push.mesh[0].size


def test_describe_and_defaults(stage_file: StageFile, assets: Path, push: live.Push):
    lines = live.describe(push)
    assert lines[0].startswith("sub 0: 1 runs") and "12 added" in lines[-1]
    lone = live.prepare(StageFile(1, stage_file.data), OPS, assets)
    assert live.default_catch(lone) == live.QUEST_CATCH
    assert live.default_catch(live.prepare(stage_file, OPS[1:], assets)) == 0.0
    assert live.climbs(push.collision.plan) == 1


def test_bytes_patch(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    first_mesh = push.mesh[0]
    assert not first_mesh.intact(mem, PAC)
    first_mesh.apply(mem, PAC)
    assert first_mesh.verify(mem, PAC) and first_mesh.intact(mem, PAC)
    assert mem.read(PAC + first_mesh.offset, len(first_mesh.data)) == first_mesh.data


def test_collision_lands_as_planned(
    mem: Space, stage_file: StageFile, push: live.Push, tmp_path: Path
):
    load(mem, stage_file)
    shipped = walk(mem, stage_file)
    patch = push.collision
    assert patch is not None
    patch.apply(mem, PAC)
    assert walk(mem, stage_file) == offline(patch.plan) != shipped
    assert patch.intact(mem, PAC)
    patch.apply(mem, PAC)  # a re-apply writes over its own records
    patch.save_undo(tmp_path / "undo.json", PAC)
    assert json.loads((tmp_path / "undo.json").read_text())["pac"] == PAC
    assert live.undo(mem, tmp_path / "undo.json") == len(patch.undo)
    assert walk(mem, stage_file) == shipped and not patch.intact(mem, PAC)
    assert live.undo(mem, tmp_path / "undo.json") == 0  # nothing of it is in any more
    patch.apply(mem, PAC)
    live.restore(mem, stage_file, log=lambda _: None)
    assert walk(mem, stage_file) == shipped
    assert mem.read(PAC, len(stage_file.data)) != stage_file.data  # the fixup stays


def test_scratch_of_another_owner_is_refused(mem: Space, stage_file: StageFile, assets: Path):
    load(mem, stage_file)
    mem.write(addresses.STAGE_SCRATCH + 40, b"lua heap")
    before = (mem.read(PAC, len(stage_file.data)), mem.read(addresses.STAGE_SCRATCH, 0x1000))
    push = live.prepare(stage_file, OPS, assets)
    with pytest.raises(live.ScratchError, match=f"0x{addresses.STAGE_SCRATCH + 40:08X}"):
        live.run(None, mem, push, log=lambda _: None)
    assert (
        mem.read(PAC, len(stage_file.data)),
        mem.read(addresses.STAGE_SCRATCH, 0x1000),
    ) == before


def test_a_repush_takes_its_own_records(mem: Space, stage_file: StageFile, assets: Path):
    load(mem, stage_file)
    undo = assets / "undo.json"
    live.run(None, mem, live.prepare(stage_file, OPS, assets), undo_file=undo, log=lambda _: None)
    fresh = live.prepare(stage_file, OPS[2:3], assets)  # another list: only the box collider
    with pytest.raises(live.ScratchError):
        live.run(None, mem, live.prepare(stage_file, OPS[2:3], assets), log=lambda _: None)
    lines: list[str] = []
    live.run(None, mem, fresh, undo_file=undo, log=lines.append)
    assert any("took the last push's" in line for line in lines)
    assert walk(mem, stage_file) == offline(fresh.collision.plan)
    used = fresh.collision.scratch_used
    assert not any(
        mem.read(addresses.STAGE_SCRATCH + used, 0x1000)
    )  # the last push's tail is cleared


def test_a_plan_bigger_than_the_scratch_is_refused(mem: Space, stage_file: StageFile, assets: Path):
    load(mem, stage_file)
    push = live.prepare(stage_file, OPS, assets, scratch_size=64)
    before = mem.read(PAC, len(stage_file.data))
    with pytest.raises(live.ScratchError, match="has 64"):
        live.run(None, mem, push, log=lambda _: None)
    assert mem.read(PAC, len(stage_file.data)) == before


def test_restore_writes_the_file_back(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    pristine = mem.read(PAC, len(stage_file.data))
    for patch in push.patches:
        patch.apply(mem, PAC)
    assert mem.read(PAC, len(stage_file.data)) != pristine
    live.restore(mem, stage_file, log=lambda _: None)
    assert mem.read(PAC, len(stage_file.data)) == pristine


def test_not_this_stage(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    mem.write_u32(PAC + stage_file.chunk_offset(1) + TRIS_POINTER, 0)
    assert push.collision is not None
    with pytest.raises(live.NotThisStage):
        push.collision.apply(mem, PAC)


def test_hold_reapplies_after_a_reload(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    for patch in push.patches:
        patch.apply(mem, PAC)
    lines: list[str] = []
    done = threading.Event()

    def reload() -> None:
        time.sleep(0.15)
        load(mem, stage_file)
        done.set()

    threading.Thread(target=reload).start()
    moves, again = live.hold(mem, 1, push.patches, 0.5, lines.append, period=0.01)
    assert done.is_set() and moves == 0 and again == 3
    assert all(patch.intact(mem, PAC) for patch in push.patches)
    assert walk(mem, stage_file) == offline(push.collision.plan)


# --- the catch, against a fake PPSSPP ---


class Game:
    """A FakePPSSPP over the user partition, on its own loop thread for the blocking client."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.fake = FakePPSSPP(
            base=addresses.USER_RAM, size=addresses.USER_RAM_END - addresses.USER_RAM
        )
        self.run(self.fake.__aenter__())

    def run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=10)

    def close(self) -> None:
        self.run(self.fake.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=10)
        self.loop.close()

    def until(self, test: Callable[[], bool], timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while not test():
            assert time.monotonic() < deadline, "timed out"
            time.sleep(0.01)


@pytest.fixture
def ppsspp(stage_file: StageFile) -> Iterator[tuple[Game, Client, Live]]:
    game = Game()
    client = Client.connect(port=game.fake.port, timeout=10)
    mem = Live(client)
    load(mem, stage_file)
    yield game, client, mem
    client.close()
    game.close()


def _tail(push: live.Push) -> int:
    first_mesh = push.mesh[0]
    return PAC + first_mesh.offset + len(first_mesh.original) - 4


def test_catch_lands_on_the_reload(ppsspp, stage_file: StageFile, push: live.Push):
    game, client, mem = ppsspp
    caught: list[bool] = []
    thread = threading.Thread(
        target=lambda: caught.append(live.catch(client, mem, push, 5, lambda _: None, 0.05))
    )
    thread.start()
    game.until(lambda: bool(game.fake.watchpoints))
    assert list(game.fake.watchpoints) == [(_tail(push), 4)]
    game.run(game.fake.access(_tail(push)))
    thread.join(timeout=10)
    assert caught == [True] and not game.fake.stepping and not game.fake.watchpoints
    assert push.mesh[0].verify(mem, PAC)


def test_catch_stops_once_on_another_file(ppsspp, stage_file: StageFile, push: live.Push):
    game, client, mem = ppsspp
    caught: list[bool] = []
    lines: list[str] = []

    def watch() -> None:
        caught.append(live.catch(client, mem, push, 30, lines.append, 0.05))

    thread = threading.Thread(target=watch)
    start_time = time.monotonic()
    thread.start()
    game.until(lambda: bool(game.fake.watchpoints))
    mem.write(PAC + stage_file.table[0][0] + live.IDENT_AT, b"\xee" * live.IDENT_SIZE)
    game.run(game.fake.access(_tail(push)))  # the slot's new owner writes the word...
    game.until(lambda: not game.fake.watchpoints and not game.fake.stepping)
    for _ in range(20):  # ...and keeps writing it: nothing stops the game any more
        game.run(game.fake.access(_tail(push)))
        assert not game.fake.stepping
    thread.join(timeout=10)
    assert caught == [False] and time.monotonic() - start_time < 10
    assert "went to another file" in lines[-1] and "--hold" in lines[-1]
    assert not push.mesh[0].verify(mem, PAC)


def test_push_command(
    ppsspp,
    stage_file: StageFile,
    game: Extracted,
    assets: Path,
    capsys,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_game, client, mem = ppsspp
    ops = assets / "st001.json"
    ops.write_text(json.dumps(OPS))
    base = ["map", "push", "--stage", "1", "--data", str(game.root)]
    port = ["--port", str(fake_game.fake.port)]
    pristine = mem.read(PAC, len(stage_file.data))
    assert main([*base, "--ops", str(ops), "--catch", "0", "--dry"]) == 0
    assert mem.read(PAC, len(stage_file.data)) == pristine and "runs" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(OPS)))
    assert main([*base, "--ops", "-", "--base", str(assets), *port, "--catch", "0"]) == 0
    out = capsys.readouterr().out
    undo = live.undo_path(1)
    assert "verified True" in out and f"undo in {undo}" in out and undo.is_file()
    prepared = live.prepare(stage_file, OPS, assets)
    assert all(piece.verify(mem, PAC) for piece in [*prepared.mesh, prepared.textures])
    assert walk(mem, stage_file) == offline(prepared.collision.plan)
    assert main([*base, *port, "--undo", str(undo)]) == 0
    assert walk(mem, stage_file) == walk(Image(pristine, PAC), stage_file)
    assert main([*base, *port, "--restore"]) == 0
    assert mem.read(PAC, len(stage_file.data)) == pristine
    assert main(base) == 1 and "--ops" in capsys.readouterr().err


def test_push_reads_stdin(game: Extracted, capsys, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("sys.stdin", io.StringIO('[{"op": "bogus"}]'))
    argv = ["map", "push", "--stage", "1", "--ops", "-", "--data", str(game.root), "--dry"]
    assert main(argv) == 1 and "stdin has errors" in capsys.readouterr().err
    monkeypatch.setattr("sys.stdin", io.StringIO("[{"))
    assert main(argv) == 1 and "stdin:" in capsys.readouterr().err


def test_edit_command(game: Extracted, assets: Path, capsys):
    ops = assets / "st001.json"
    ops.write_text(json.dumps(OPS))
    out = assets / "out"
    assert (
        main(["map", "edit", "1", "--ops", str(ops), "--data", str(game.root), "--out", str(out)])
        == 0
    )
    names = sorted(path.name for path in out.iterdir())
    assert names == ["st001_collision.json", "st001_sub0.bin", "st001_sub1.bin"]
    assert "resident-safe" in capsys.readouterr().out
    ops.write_text(json.dumps([{"op": "add", "group": 0, "obj": "quad.obj"}]))
    assert main(["map", "edit", "1", "--ops", str(ops), "--data", str(game.root)]) == 1
    assert "retired-op" in capsys.readouterr().out
