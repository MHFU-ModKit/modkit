# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The live push against fake memory and a fake PPSSPP for the watchpoint the catch waits on."""

import json
import threading
import time
from pathlib import Path

import ppsspp_debug
import pytest
from mhfu import addresses
from mhfu import stage as mhfu_stage
from mhfu.memory import Image, Space
from mhfu.testing import CountedStops
from mhfu_map_edit import live
from mhfu_map_edit.file import TEXTURES, StageFile
from mhfu_map_edit.testing import MANAGER, OPS, OVERLAY, PAC, load, offline, walk
from mhp_formats.fu.stage import TRIS_POINTER
from ppsspp_debug import Lane


@pytest.fixture
def mem() -> Space:
    return Space(
        [
            Image(bytes(0x2000), addresses.MAP_MANAGER_PTR),
            Image(bytes(0x1000), OVERLAY),
            Image(bytes(0x10000), PAC),
            Image(bytes(0x10000), addresses.STAGE_SCRATCH),
        ]
    )


@pytest.fixture
def push(stage_file: StageFile, assets: Path) -> live.Push:
    return live.prepare(stage_file, OPS, assets)


def live_params(mem: Space, stage_file: StageFile) -> mhfu_stage.StageParams:
    """The stage overlay's parameter object in the fake game."""
    assert stage_file.overlay.params is not None
    return mhfu_stage.StageParams(mem, stage_file.overlay.params.base)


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
    live.run(None, mem, live.prepare(stage_file, OPS, assets), keep_undo=True, log=lambda _: None)
    fresh = live.prepare(stage_file, OPS[2:3], assets)  # another list: only the box collider
    with pytest.raises(live.ScratchError):
        live.run(None, mem, live.prepare(stage_file, OPS[2:3], assets), log=lambda _: None)
    lines: list[str] = []
    live.run(None, mem, fresh, keep_undo=True, log=lines.append)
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


def test_run_logs_each_half(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    lines: list[str] = []
    undo = live.undo_path(1)
    live.run(None, mem, push, keep_undo=True, log=lines.append)
    assert lines == [
        f"sub 0: written at 0x{PAC + push.mesh[0].offset:08X}, verified True",
        f"collision: applied at 0x{PAC:08X}",
        f"collision: undo in {undo}",
        "textures: written, verified True",
    ]
    assert json.loads(undo.read_text())["stage"] == 1 and walk(mem, stage_file) == offline(
        push.collision.plan
    )


def test_run_warns_and_refuses(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file, loaded=False)
    with pytest.raises(ValueError, match=r"^st001\.pac is not resident: stand in the area first$"):
        live.run(None, mem, push, log=lambda _: None)
    load(mem, stage_file)
    mem.write_u16(MANAGER + addresses.MAP_MANAGER.STAGE, 2)
    lines: list[str] = []
    live.run(None, mem, push, hold_for=0.01, log=lines.append)
    assert lines[0] == "[!] the game shows st002; walk to st001 first"
    assert lines[-1] == "held 0 s: 0 PAC moves, 0 re-applies"


def test_run_ignores_other_undo(mem: Space, stage_file: StageFile, assets: Path):
    load(mem, stage_file)
    undo = live.undo_path(1)
    live.run(None, mem, live.prepare(stage_file, OPS, assets), keep_undo=True, log=lambda _: None)
    saved = json.loads(undo.read_text())
    undo.write_text(json.dumps({**saved, "stage": 2, "undo": []}))
    with pytest.raises(live.ScratchError):  # not adopted: the scratch is nobody's
        live.run(None, mem, live.prepare(stage_file, OPS, assets), keep_undo=True, log=print)


def test_run_catches_on_the_way(ppsspp, stage_file: StageFile, push: live.Push):
    game, client, mem = ppsspp
    lines: list[str] = []
    thread = threading.Thread(
        target=lambda: live.run(client, mem, push, catch_for=5, log=lines.append)
    )
    thread.start()
    game.until(lambda: bool(game.fake.watchpoints))
    game.run(game.fake.access(_tail(push)))
    thread.join(timeout=10)
    lost = live.shadowed(push)
    assert lines[1] == (
        f"[!] {lost} edited bytes share the loader's piece with the watchpoint: a catch loses them"
    )
    assert lines[2].startswith("watching the tail of st001.pac for 5 s: take the transition now")
    assert lines[3] == f"caught the reload at 0x{PAC:08X}; re-applied, verified: True"
    assert lines[4] == f"collision: applied at 0x{PAC:08X}"


def test_describe_lines(push: live.Push):
    assert live.describe(push) == [
        f"sub 0: {len(push.mesh[0].runs)} runs, {push.mesh[0].size} bytes to write",
        f"textures: {len(push.textures.runs)} runs, {push.textures.size} bytes",
        "collision: 2 moved, 1 retagged, 12 added, 0 deleted, 6 cells relinked,"
        f" {push.collision.scratch_used} bytes of scratch",
    ]
    assert live.describe(live.Push(push.stage)) == []


def test_default_catch_by_place(push: live.Push, monkeypatch: pytest.MonkeyPatch):
    lines: list[str] = []
    monkeypatch.setattr(live, "in_village", lambda game, stage: stage == 1)
    assert live.default_catch(push, lines.append) == 0.0
    assert lines == [
        "village: no catch (its PAC is never re-read); the mesh shows after an interior round trip"
    ]
    monkeypatch.setattr(live, "in_village", lambda game, stage: False)
    assert live.default_catch(push, lines.append) == live.QUEST_CATCH == 120.0
    assert live.default_catch(live.Push(push.stage), lines.append) == 0.0 and len(lines) == 1


def test_a_climbable_wall_brings_its_wall_class(
    mem: Space, stage_file: StageFile, push: live.Push, tmp_path: Path
):
    load(mem, stage_file)
    params = live_params(mem, stage_file)
    patch = push.collision
    assert patch is not None and params.climb_ids() == ()
    patch.apply(mem, PAC)
    ((surface, _),) = patch.plan.wall_classes.items()
    assert params.climb_ids() == (surface,) == patch.plan.climb_ids and patch.intact(mem, PAC)
    params.wall_classes = (0, 0, 0)  # the overlay loaded again, the PAC not yet
    assert not patch.intact(mem, PAC)
    patch.apply(mem, PAC)
    patch.save_undo(tmp_path / "undo.json", PAC)
    live.undo(mem, tmp_path / "undo.json")
    assert params.climb_ids() == ()
    patch.apply(mem, PAC)
    live.restore(mem, stage_file, log=lambda _: None)
    assert params.climb_ids() == ()


def test_a_wall_class_goes_into_its_own_overlay_only(
    mem: Space, stage_file: StageFile, push: live.Push
):
    load(mem, stage_file)
    params = live_params(mem, stage_file)
    params.surfaces += 4
    before = mem.read(PAC, len(stage_file.data))
    assert push.collision is not None
    with pytest.raises(live.NotThisStage, match="st001's overlay is not loaded"):
        push.collision.apply(mem, PAC)
    assert params.climb_ids() == () and mem.read(PAC, len(stage_file.data)) == before


def test_a_send_and_a_hold_stop_the_game_a_few_times(
    mem: Space, stage_file: StageFile, push: live.Push
):
    load(mem, stage_file)
    game = CountedStops(mem.images)
    live.run(None, game, push, log=lambda _: None)
    assert game.stops == 2
    game.stops, looks = 0, 5
    live.hold(game, 1, push.patches, 0.05 * looks, lambda _: None, period=0.05)
    assert 0 < game.stops <= looks + 3


def test_undo_path_state_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert live.undo_path(5) == tmp_path / "mhfu-studio" / "push" / "st005_collision_undo.json"
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    expected = tmp_path / ".local" / "state" / "mhfu-studio" / "push" / "st139_collision_undo.json"
    assert live.undo_path(139) == expected


def test_connect_refuses_politely(monkeypatch: pytest.MonkeyPatch):
    def refuse(port=None):
        raise ConnectionError("no debugger on 9")

    monkeypatch.setattr(live.Client, "connect", staticmethod(refuse))
    with pytest.raises(ValueError, match=r"^no debugger on 9$"), live.connect(9):
        pass


def test_scratch_messages(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    patch = push.collision
    assert patch is not None
    patch.size = 10
    with pytest.raises(live.ScratchError) as small:
        patch.check_scratch(mem)
    assert str(small.value) == (
        f"the collision needs {patch.scratch_used} bytes of scratch;"
        f" 0x{addresses.STAGE_SCRATCH:08X} has 10"
    )
    patch.size = addresses.STAGE_SCRATCH.count or 0
    mem.write(addresses.STAGE_SCRATCH + 8, b"\x01")
    with pytest.raises(live.ScratchError) as foreign:
        patch.check_scratch(mem)
    assert str(foreign.value) == (
        f"scratch at 0x{addresses.STAGE_SCRATCH + 8:08X} holds data this document did not write;"
        " refusing to write over it (give --scratch free memory)"
    )
    patch.owned = bytes(8) + b"\x01"
    patch.check_scratch(mem)
    mem.write(addresses.STAGE_SCRATCH + 8, b"\x02")
    with pytest.raises(live.ScratchError):
        patch.check_scratch(mem)


def test_adopt_only_the_same_scratch(push: live.Push):
    patch = push.collision
    patch.adopt({"scratch": [patch.scratch + 4, "aa"]})
    assert patch.owned == b""
    patch.adopt({"scratch": [patch.scratch, "aabb"]})
    assert patch.owned == b"\xaa\xbb"
    patch.adopt({})
    assert patch.owned == b""


def test_save_undo_records(mem: Space, stage_file: StageFile, push: live.Push, tmp_path: Path):
    load(mem, stage_file)
    patch = push.collision
    patch.apply(mem, PAC)
    saved = tmp_path / "deep" / "undo.json"
    patch.save_undo(saved, PAC)
    data = json.loads(saved.read_text())
    assert set(data) == {"stage", "pac", "undo", "scratch"}
    assert data["stage"] == 1 and data["pac"] == PAC
    assert data["scratch"] == [addresses.STAGE_SCRATCH, patch.owned.hex()]
    assert data["undo"] == [[addr, old.hex(), new.hex()] for addr, old, new in patch.undo]
    assert len(patch.undo[0]) == 3


def test_bytes_patch_checks(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    patch = push.mesh[0]
    assert patch.size == sum(length for _, length in patch.runs) > 0
    assert not patch.verify(mem, PAC) and not patch.intact(mem, PAC)
    far = live.Bytes("far", 0x100, b"A" + bytes(70) + b"B", bytes(72))
    assert far.runs == [(0, 1), (71, 1)] and far.size == 2
    far.apply(mem, PAC)
    assert far.verify(mem, PAC) and far.intact(mem, PAC)
    mem.write(PAC + 0x100 + 71, b"\0")
    assert not far.verify(mem, PAC) and far.intact(mem, PAC)  # only the first run is polled
    mem.write(PAC + 0x100, b"\0")
    assert not far.intact(mem, PAC)
    empty = live.Bytes("x", 0, b"ab", b"ab")
    assert empty.runs == [] and empty.size == 0
    assert empty.intact(mem, PAC) and empty.verify(mem, PAC)
    assert live.Bytes("y", 0, b"a" + bytes(63) + b"b", bytes(65)).runs == [(0, 65)]
    assert live.Bytes("z", 0, b"a" + bytes(65) + b"b", bytes(67)).runs == [(0, 1), (66, 1)]


def test_hold_waits_on_chunk(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    push.collision.apply(mem, PAC)
    for chunk in (0, 1):
        mem.write_u32(PAC + stage_file.chunk_offset(chunk) + TRIS_POINTER, 0)
    lines: list[str] = []
    assert live.hold(mem, 1, [push.collision], 0.05, lines.append, period=0.01) == (0, 0)
    assert lines[0].startswith("(waiting: chunk ")
    assert lines[-1] == "held 0 s: 0 PAC moves, 0 re-applies"


def test_hold_follows_the_pac(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file)
    push.mesh[0].apply(mem, PAC)
    lines: list[str] = []

    def move() -> None:
        time.sleep(0.1)
        load(mem, stage_file, loaded=False)
        time.sleep(0.1)
        load(mem, stage_file, pac=PAC + 0x4000)

    thread = threading.Thread(target=move)
    thread.start()
    moves, again = live.hold(mem, 1, [push.mesh[0]], 0.6, lines.append, period=0.01)
    thread.join()
    assert (moves, again) == (1, 1) and f"the PAC moved to 0x{PAC + 0x4000:08X}" in lines
    assert f"sub 0: re-applied at 0x{PAC + 0x4000:08X}" in lines
    assert lines[-1] == "held 1 s: 1 PAC moves, 1 re-applies"


def test_catch_gives_up(ppsspp, push: live.Push):
    game, client, mem = ppsspp
    lines: list[str] = []
    assert live.catch(client, mem, push, 0.3, lines.append, 0.05) is False
    assert lines[-1] == "nothing caught in 0 s: the PAC was not re-read"
    assert lines[0].startswith("watching the tail of st001.pac for 0 s: take the transition")
    assert (
        live.catch(client, mem, live.Push(push.stage), 5, lines.append) is False and len(lines) == 2
    )


def test_restore_not_resident(mem: Space, stage_file: StageFile):
    with pytest.raises(ValueError, match=r"^st001\.pac is not resident$"):
        live.restore(mem, stage_file)
    load(mem, stage_file)
    lines: list[str] = []
    live.restore(mem, stage_file, lines.append)
    assert lines == ["st001: the file's meshes, textures and collision are back"]


def test_hold_pac_comes_back(mem: Space, stage_file: StageFile, push: live.Push):
    load(mem, stage_file, loaded=False)
    lines: list[str] = []
    thread = threading.Thread(target=lambda: (time.sleep(0.1), load(mem, stage_file)))
    thread.start()
    moves, again = live.hold(mem, 1, [push.mesh[0]], 0.5, lines.append, period=0.01)
    thread.join()
    assert (moves, again) == (1, 1) and lines[0] == f"the PAC is back at 0x{PAC:08X}"
    assert lines[1] == f"sub 0: re-applied at 0x{PAC:08X}"


def test_connect_takes_the_lane_when_no_port_is_given(monkeypatch, tmp_path):
    seen = []

    class Fake:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(
        live.Client, "connect", lambda **kwargs: seen.append(kwargs["port"]) or Fake()
    )
    monkeypatch.setattr(ppsspp_debug, "Lane", lambda number: Lane(number, root=tmp_path))
    monkeypatch.setattr(Lane, "debuggers", lambda self: [45103])
    monkeypatch.setenv("MHFU_LANE", "3")
    with live.connect():
        pass
    with live.connect(8080):
        pass
    monkeypatch.delenv("MHFU_LANE")
    with live.connect():
        pass
    assert seen == [45103, 8080, None]
