# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live push against fake memory and a fake PPSSPP for the watchpoint the catch waits on."""

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from mhfu import addresses
from mhfu.memory import Image, Live, Space
from mhfu_map_edit import live
from mhfu_map_edit.file import TEXTURES, StageFile
from mhfu_map_edit.testing import OPS, PAC, Game, load, offline, running_game, walk
from mhp_formats.fu.stage import TRIS_POINTER
from ppsspp_debug import Client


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


@pytest.fixture
def ppsspp(stage_file: StageFile) -> Iterator[tuple[Game, Client, Live]]:
    with running_game(stage_file) as running:
        yield running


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
