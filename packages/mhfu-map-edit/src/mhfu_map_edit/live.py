# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Push a stage edit into the running game: no disk write, the resident PAC is written over.

The three halves land differently. The visible mesh is compiled when an area loads, so a
mesh write shows only after the next load; a quest area evicts and re-reads its PAC on that
load, so the write has to land again while the loader puts the file down (`catch`, a write
watchpoint on the tail of the last edited entry). The village never re-reads, so there the
write alone is enough. Collision and textures are read live and land at once, a climbable
wall's class in the stage overlay with them, but a reload undoes them too (`hold` re-applies).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from mhfu import addresses, files, inject
from mhfu import stage as mhfu_stage
from mhfu.files import Extracted
from mhfu.findings import Finding
from mhfu.memory import Image, Memory, Unmapped
from mhp_formats.fu.stage import BASE, GRID_POINTER, TERM, TRI_SIZE, TRIS_POINTER
from ppsspp_debug import Client

from mhfu_map_edit import ops as stage_ops
from mhfu_map_edit.collision import Plan, plan
from mhfu_map_edit.file import PROPS, TERRAIN, TEXTURES, StageFile
from mhfu_map_edit.mesh import MeshEdit, diff_runs, edits
from mhfu_map_edit.textures import TextureEdit, build

__all__ = [
    "IDENT_AT",
    "IDENT_SIZE",
    "NotThisStage",
    "Push",
    "QUEST_CATCH",
    "ScratchError",
    "catch",
    "connect",
    "default_catch",
    "describe",
    "hold",
    "pac_address",
    "prepare",
    "restore",
    "run",
    "shadowed",
    "undo",
    "undo_path",
]

Log = Callable[[str], None]

IDENT_AT, IDENT_SIZE = 0x80, 32
"""A slice of the terrain PMO's tables, which differ per stage: whose PAC sits in a slot."""
CATCH_CHUNK = 0x40000
"""The loader copies a PAC in pieces this big, and a watchpoint stops it at the start of the
piece it sits in: whatever the edit puts in that piece is overwritten after the resume."""
GAP = 64
"""Diff runs closer than this are written as one."""
QUEST_CATCH = 120.0
"""Seconds a catch waits by default outside the village."""


class NotThisStage(ValueError):
    """The PAC in the stage's slot is not that stage's, or its fixup has not run."""


def pac_address(mem: Memory, stage: int) -> int | None:
    slot = mhfu_stage.resident_files(mem).get(files.stage_pac(stage))
    return slot.data if slot else None


@contextmanager
def connect(port: int | None = None) -> Iterator[Client]:
    """PPSSPP's debugger: `port`, else `$MHFU_LANE`'s lane, else the one on this machine; none
    running is a refusal (ValueError), not a traceback."""
    try:
        client = Client.connect(port=inject.debugger_port(port))
    except ConnectionError as error:
        raise ValueError(str(error)) from None
    with client as connection:
        yield connection


def undo_path(stage: int) -> Path:
    """The stage's collision undo, one per user (`$XDG_STATE_HOME`), whichever route pushed:
    the next push adopts the scratch the last one wrote."""
    root = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(root) / "mhfu-studio" / "push" / f"st{stage:03d}_collision_undo.json"


def in_village(game: Extracted, stage: int) -> bool:
    """Row 0 of the map table: the village and its interiors, whose PAC is never re-read."""
    return stage in mhfu_stage.read_map_table(game)[0]


class Patch(Protocol):
    name: str

    def apply(self, mem: Memory, pac: int) -> None: ...

    def intact(self, mem: Memory, pac: int) -> bool:
        """The patch is still in: a reload has not put the file's bytes back."""
        ...


@dataclass
class Bytes:
    """An entry of the PAC (a PMO, the texture bank) written over where it differs."""

    name: str
    offset: int
    """The entry's offset in the PAC."""
    data: bytes
    original: bytes
    runs: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.runs:
            self.runs = diff_runs(self.data, self.original, GAP)

    @property
    def size(self) -> int:
        return sum(length for _, length in self.runs)

    def apply(self, mem: Memory, pac: int) -> None:
        for offset, length in self.runs:
            mem.write(pac + self.offset + offset, self.data[offset : offset + length])

    def verify(self, mem: Memory, pac: int) -> bool:
        return all(self._holds(mem, pac, offset, length) for offset, length in self.runs)

    def intact(self, mem: Memory, pac: int) -> bool:
        # the loader copies the file whole, so the first run going back is the signal; reading
        # every run each poll costs more than the window a reload leaves
        return not self.runs or self._holds(mem, pac, *self.runs[0])

    def _holds(self, mem: Memory, pac: int, offset: int, length: int) -> bool:
        return mem.read(pac + self.offset + offset, length) == self.data[offset : offset + length]


class ScratchError(ValueError):
    """The scratch is not free: the push refuses rather than write memory it does not own."""


@dataclass
class Collision:
    """A collision plan written into the running game: moved records where they are, added
    records and the changed cell lists in `scratch`, one grid word per changed cell, and the
    wall classes in the stage overlay's parameter object.

    The scratch is written only where it is zero or holds what this document's last push
    wrote there (`owned`), never over anything else."""

    stage: StageFile
    plan: Plan
    scratch: int = addresses.STAGE_SCRATCH
    size: int = addresses.STAGE_SCRATCH.count or 0
    """Bytes the push may use from `scratch`."""
    name: str = "collision"
    undo: list[tuple[int, bytes, bytes]] = field(default_factory=list)
    """(address, the bytes there before, what the push wrote) of every write but the scratch."""
    owned: bytes = b""
    """What this document last wrote at `scratch`: the one non-zero content it may replace."""
    _probe: tuple[int, int, int, bytes] | None = None
    """(chunk, GRID_POINTER or TRIS_POINTER, offset from that pointer, what we wrote there)."""

    def class_writes(self, mem: Memory) -> list[tuple[int, bytes]]:
        """The parameter object with the plan's wall classes in, whole: an undo then never takes
        another stage's bytes for its own."""
        if not self.plan.wall_classes:
            return []
        params = shipped_params(mem, self.stage)
        if params is None:
            raise NotThisStage(f"{self.stage.label}'s overlay is not loaded")
        for surface, word in self.plan.wall_classes.items():
            params.write_u32(params.base + addresses.STAGE_PARAMS.WALL_CLASSES + 4 * surface, word)
        return [(params.base, bytes(params.data))]

    def pointers(self, mem: Memory, pac: int, chunk: int) -> tuple[int, int, int]:
        return chunk_pointers(mem, self.stage, pac, chunk)

    @property
    def scratch_used(self) -> int:
        collision_plan = self.plan
        lists = sum(
            4 * (len(ref_list) + 1)
            for cells in collision_plan.cells.values()
            for ref_list in cells.values()
        )
        return TRI_SIZE * len(collision_plan.added) + lists

    def check_scratch(self, mem: Memory) -> None:
        """Raise ScratchError unless the plan fits the scratch and every byte it would write
        over is zero or this document's own."""
        need = max(self.scratch_used, len(self.owned))
        if self.scratch_used > self.size:
            raise ScratchError(
                f"the collision needs {self.scratch_used} bytes of scratch;"
                f" 0x{self.scratch:08X} has {self.size}"
            )
        here = mem.read(self.scratch, need)
        mine = self.owned.ljust(need, b"\0")
        foreign = [
            word_index
            for word_index, (x, y) in enumerate(zip(here, mine, strict=True))
            if x and x != y
        ]
        if foreign:
            first_foreign = foreign[0]
            raise ScratchError(
                f"scratch at 0x{self.scratch + first_foreign:08X} holds data this document did not "
                "write;"
                " refusing to write over it (give --scratch free memory)"
            )

    def adopt(self, saved: dict[str, Any]) -> None:
        """Take a previous push's undo file as this one's own: the scratch it wrote."""
        address, data = saved.get("scratch", [self.scratch, ""])
        if address == self.scratch:
            self.owned = bytes.fromhex(data)

    def apply(self, mem: Memory, pac: int) -> None:
        collision_plan = self.plan
        chunks = sorted(
            {chunk_index for chunk_index, _, _ in collision_plan.moved}
            | {chunk_index for chunk_index, _ in collision_plan.added}
            | set(collision_plan.cells)
        )
        live = {chunk_index: self.pointers(mem, pac, chunk_index) for chunk_index in chunks}
        self.check_scratch(mem)
        writes = self.class_writes(mem)
        for chunk_index, tri_index, tri in collision_plan.moved:
            writes.append((live[chunk_index][2] + TRI_SIZE * tri_index, tri.to_bytes()))
        blob = bytearray()
        added = {}
        for added_index, (_, tri) in enumerate(collision_plan.added):
            added[added_index] = self.scratch + len(blob)
            blob += tri.to_bytes()
        probe = None
        for chunk_index, cells in sorted(collision_plan.cells.items()):
            _, grid, tris = live[chunk_index]
            for cell, refs in sorted(cells.items()):
                address = self.scratch + len(blob)
                words = [
                    added[ref.number] if ref.added else tris + TRI_SIZE * ref.number for ref in refs
                ]
                blob += b"".join(word.to_bytes(4, "little") for word in [*words, TERM])
                writes.append((grid + 4 * cell, address.to_bytes(4, "little")))
                probe = probe or (
                    chunk_index,
                    GRID_POINTER,
                    4 * cell,
                    address.to_bytes(4, "little"),
                )
        if probe is None and collision_plan.moved:
            chunk_index, tri_index, tri = collision_plan.moved[0]
            probe = (chunk_index, TRIS_POINTER, TRI_SIZE * tri_index, tri.to_bytes())
        # what the last push left past this one's end is ours and no longer linked: clear it
        mem.write(self.scratch, bytes(blob).ljust(len(self.owned), b"\0"))
        self.owned = bytes(blob)
        # a word still holding what the last apply wrote keeps that apply's "before"
        last = {addr: (old, new) for addr, old, new in self.undo}
        undo = []
        for addr, data in writes:
            here = mem.read(addr, len(data))
            old, new = last.get(addr, (here, b""))
            undo.append((addr, old if here == new else here, data))
            mem.write(addr, data)
        self._probe, self.undo = probe, undo

    def intact(self, mem: Memory, pac: int) -> bool:
        if self._probe is None:
            return True
        chunk, pointer, offset, data = self._probe
        _, grid, tris = self.pointers(mem, pac, chunk)
        written = [((grid if pointer == GRID_POINTER else tris) + offset, data)]
        written += self.class_writes(mem)
        return all(mem.read(address, len(data)) == data for address, data in written)

    def save_undo(self, path: Path, pac: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        undo = [[addr, old.hex(), new.hex()] for addr, old, new in self.undo]
        saved = {"stage": self.stage.number, "pac": pac, "undo": undo}
        path.write_text(json.dumps(saved | {"scratch": [self.scratch, self.owned.hex()]}))


def shipped_params(mem: Memory, stage: StageFile) -> Image | None:
    """The stage overlay's parameter object as the file has it, at its address; None unless the
    game holds that overlay (its wall classes, the first field, may be a push's)."""
    params, fields = stage.overlay.params, addresses.STAGE_PARAMS
    if params is None:
        return None
    shipped = params.mem.read(params.base, fields.step)
    loaded = mem.read(params.base, fields.step)
    same = loaded[fields.SURFACES :] == shipped[fields.SURFACES :]
    return Image(shipped, params.base) if same else None


def chunk_pointers(mem: Memory, stage: StageFile, pac: int, chunk: int) -> tuple[int, int, int]:
    """(chunk + BASE, grid, triangle array) of a resident chunk, as the loader fixed them up."""
    address = pac + stage.chunk_offset(chunk)
    grid, tris = mem.u32(address + GRID_POINTER), mem.u32(address + TRIS_POINTER)
    want = pac + stage.tri_offset(chunk, 0)
    if tris != want:
        raise NotThisStage(f"chunk {chunk}: triangles at 0x{tris:08X}, the file says 0x{want:08X}")
    return address + BASE, grid, tris


def undo(mem: Memory, path: Path) -> int:
    """Take an undo file's writes back out, newest first, where each still holds what the push
    wrote (a reload or another push has replaced the rest); returns how many."""
    restored_count = 0
    with mem.paused():
        for addr, old, new in reversed(json.loads(path.read_text())["undo"]):
            if mem.read(addr, len(new) // 2) == bytes.fromhex(new):
                mem.write(addr, bytes.fromhex(old))
                restored_count += 1
    return restored_count


@dataclass
class Push:
    """What one edit list writes into one stage."""

    stage: StageFile
    mesh: list[Bytes] = field(default_factory=list)
    collision: Collision | None = None
    textures: Bytes | None = None
    log: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def patches(self) -> list[Patch]:
        out: list[Patch] = [*self.mesh]
        if self.collision:
            out.append(self.collision)
        if self.textures:
            out.append(self.textures)
        return out


def prepare(
    stage: StageFile,
    ops: Sequence[stage_ops.EditOperation],
    base_dir: Path,
    *,
    mesh: bool = True,
    collision: bool = True,
    textures: bool = True,
    scratch: int = addresses.STAGE_SCRATCH,
    scratch_size: int = addresses.STAGE_SCRATCH.count or 0,
) -> Push:
    """The writes for the halves asked for, built offline."""
    out = Push(stage)
    if mesh:
        for sub, edit in edits(stage, ops, base_dir).items():
            out.log += edit.log
            out.findings += edit.findings
            if not edit.safe:
                out.log.append(f"sub {sub}: not resident-safe, left out")
            elif edit.data == edit.original:
                out.log.append(f"sub {sub}: the same as the file")
            else:
                out.mesh.append(_entry(stage, sub, edit))
    if collision and any(stage_ops.touches_collision(operation) for operation in ops):
        collision_plan = plan(stage, ops, base_dir)
        out.log += collision_plan.log
        out.findings += collision_plan.findings
        if not collision_plan.empty:
            out.collision = Collision(stage, collision_plan, scratch, scratch_size)
    if textures and any(stage_ops.touches_textures(operation) for operation in ops):
        bank = build(stage, ops, base_dir)
        out.log += bank.log
        out.findings += bank.findings
        if bank.data != bank.original:
            out.textures = _entry(stage, TEXTURES, bank)
    return out


def _entry(stage: StageFile, sub: int, edit: MeshEdit | TextureEdit) -> Bytes:
    return Bytes(f"sub {sub}", stage.table[sub][0], edit.data, edit.original)


def describe(push: Push) -> list[str]:
    """What the push will write, a line per half."""
    out = [
        f"{patch.name}: {len(patch.runs)} runs, {patch.size} bytes to write" for patch in push.mesh
    ]
    if push.textures:
        out.append(f"textures: {len(push.textures.runs)} runs, {push.textures.size} bytes")
    if push.collision:
        out.append(
            collision_summary(push.collision.plan) + f", {push.collision.scratch_used} bytes of"
            " scratch"
        )
    return out


def collision_summary(collision_plan: Plan) -> str:
    """The plan in one line; a triangle whose only change is its surface counts as retagged."""
    retagged = sum(
        replace(tri, flags=shipped.flags) == shipped
        for chunk_index, tri_index, tri in collision_plan.moved
        for shipped in [collision_plan.chunks[chunk_index].tris[tri_index]]
    )
    cells = sum(len(cell) for cell in collision_plan.cells.values())
    return (
        f"collision: {len(collision_plan.moved) - retagged} moved, {retagged} retagged,"
        f" {len(collision_plan.added)} added, {len(collision_plan.deleted)} deleted,"
        f" {cells} cells relinked"
    )


def default_catch(push: Push, log: Log = print) -> float:
    """No catch in the village or without a mesh edit; QUEST_CATCH elsewhere."""
    game = push.stage.game
    if not push.mesh:
        return 0.0
    if game is not None and in_village(game, push.stage.number):
        log(
            "village: no catch (its PAC is never re-read); the mesh shows after an interior"
            " round trip"
        )
        return 0.0
    return QUEST_CATCH


def run(
    client: Client,
    mem: Memory,
    push: Push,
    *,
    catch_for: float = 0.0,
    hold_for: float = 0.0,
    keep_undo: bool = False,
    log: Log = print,
) -> None:
    """Write the push in the order the game needs: the mesh (caught on the next reload when
    `catch_for` seconds), then collision and textures, which that reload would have undone;
    `hold_for` seconds re-applies all three across further loads. `keep_undo` takes the stage's
    last push back out of `undo_path` and leaves this one's there."""
    stage = push.stage
    undo_file = undo_path(stage.number) if keep_undo else None
    saved = None
    with mem.paused():
        here = mhfu_stage.map_manager(mem).stage
        if here != stage.number:
            log(f"[!] the game shows st{here:03d}; walk to {stage.label} first")
        pac = pac_address(mem, stage.number)
        if pac is None:
            raise ValueError(f"{stage.label}.pac is not resident: stand in the area first")
        if push.collision:
            if undo_file is not None and undo_file.exists():
                saved = json.loads(undo_file.read_text())
                if saved.get("stage") == stage.number:
                    push.collision.adopt(saved)
            push.collision.check_scratch(mem)  # before anything is written
        for patch in push.mesh:
            patch.apply(mem, pac)
            log(
                f"{patch.name}: written at 0x{pac + patch.offset:08X}, verified "
                f"{patch.verify(mem, pac)}"
            )
    if push.mesh and catch_for:
        if lost := shadowed(push):
            log(
                f"[!] {lost} edited bytes share the loader's piece with the watchpoint:"
                " a catch loses them"
            )
        catch(client, mem, push, catch_for, log)
        pac = pac_address(mem, stage.number) or pac
    with mem.paused():
        if push.collision:
            if (
                saved is not None
                and undo_file is not None
                and (restored_count := undo(mem, undo_file))
            ):
                log(f"collision: took the last push's {restored_count} writes back out")
            push.collision.apply(mem, pac)
            log(f"collision: applied at 0x{pac:08X}")
            if undo_file is not None:
                push.collision.save_undo(undo_file, pac)
                log(f"collision: undo in {undo_file}")
        if push.textures:
            push.textures.apply(mem, pac)
            log(f"textures: written, verified {push.textures.verify(mem, pac)}")
    if hold_for:
        log(f"holding {hold_for:.0f} s for the next area load (Stop ends it)")
        hold(mem, stage.number, push.patches, hold_for, log)


def shadowed(push: Push) -> int:
    """Edited mesh bytes a catch loses: those in the loader's piece that holds the watchpoint."""
    if not push.mesh:
        return 0
    tail = max(patch.offset + len(patch.original) for patch in push.mesh) - 4
    start = tail & ~(CATCH_CHUNK - 1)
    return sum(
        max(0, patch.offset + offset + length - max(patch.offset + offset, start))
        for patch in push.mesh
        for offset, length in patch.runs
    )


def catch(
    client: Client,
    mem: Memory,
    push: Push,
    seconds: float,
    log: Log = print,
    poll: float = 0.25,
) -> bool:
    """Wait up to `seconds` for the stage's PAC to be re-read, and put the mesh edit on top
    while the loader is stopped on it. A slot can be reused by another file: the first write
    to the watched word that is not this stage's ends the watch, so a file that keeps writing
    there never stops the game write by write."""
    if not push.mesh:
        return False
    label = push.stage.label
    deadline = time.monotonic() + seconds
    log(f"watching the tail of {label}.pac for {seconds:.0f} s: take the transition now")
    while time.monotonic() < deadline:
        addr = pac_address(mem, push.stage.number)
        if addr is None:
            time.sleep(poll)
            continue
        caught = _watch(client, mem, push, addr, deadline, poll)
        if caught == "moved":
            continue
        if caught is not None:
            client.resume()
        if isinstance(caught, tuple):
            here, ok = caught
            log(f"caught the reload at 0x{here:08X}; re-applied, verified: {ok}")
            return True
        if caught == "reused":
            log(
                f"{label}'s slot at 0x{addr:08X} went to another file: nothing caught; push"
                " again with --hold to carry the edit across the next transition"
            )
            return False
        break
    log(f"nothing caught in {seconds:.0f} s: the PAC was not re-read")
    return False


def _watch(
    client: Client, mem: Memory, push: Push, addr: int, deadline: float, poll: float
) -> tuple[int, bool] | str | None:
    """One watch on the tail of the PAC at `addr`, removed before this returns:
    (where, verified) with the CPU left stopped on a reload of this stage; "reused", the CPU
    left stopped, when a write there is another file's; "moved" when the PAC moved; None
    when time ran out."""
    stage = push.stage
    tail = max(patch.offset + len(patch.original) for patch in push.mesh) - 4
    ident_at = stage.table[TERRAIN][0] + IDENT_AT
    ident = stage.data[ident_at : ident_at + IDENT_SIZE]
    with client.watchpoint(addr + tail, 4, write=True) as hits:
        while (left := deadline - time.monotonic()) > 0:
            try:
                hits.next(timeout=min(poll, left))
            except TimeoutError:
                now = pac_address(mem, stage.number)
                if now is not None and now != addr:
                    return "moved"
                continue
            here = pac_address(mem, stage.number) or addr
            if mem.read(here + ident_at, IDENT_SIZE) != ident:
                return "reused"
            for patch in push.mesh:
                patch.apply(mem, here)
            return here, all(patch.verify(mem, here) for patch in push.mesh)
    return None


def hold(
    mem: Memory,
    stage: int,
    patches: Sequence[Patch],
    seconds: float,
    log: Log = print,
    period: float = 0.25,
) -> tuple[int, int]:
    """Re-apply every patch a reload undid, for `seconds`. Returns (PAC moves, re-applies).
    Each look is one pause: request by request it would take the game most of its speed."""
    deadline = time.monotonic() + seconds
    last = pac_address(mem, stage)
    moves = again = 0
    while time.monotonic() < deadline:
        try:
            with mem.paused():
                pac = pac_address(mem, stage)
                if pac is not None:
                    if pac != last:
                        moves += 1
                        log(f"the PAC {'moved to' if last else 'is back at'} 0x{pac:08X}")
                        last = pac
                    for patch in patches:
                        if not patch.intact(mem, pac):
                            patch.apply(mem, pac)
                            again += 1
                            log(f"{patch.name}: re-applied at 0x{pac:08X}")
        except (NotThisStage, Unmapped) as error:
            log(f"(waiting: {error})")
        time.sleep(period)
    log(f"held {seconds:.0f} s: {moves} PAC moves, {again} re-applies")
    return moves, again


def restore(mem: Memory, stage: StageFile, log: Log = print) -> None:
    """The file's meshes, bank, grid words, triangle records and wall classes back, whatever was
    pushed."""
    with mem.paused():
        pac = pac_address(mem, stage.number)
        if pac is None:
            raise ValueError(f"{stage.label}.pac is not resident")
        if stage.game is not None and (params := shipped_params(mem, stage)) is not None:
            mem.write(params.base, bytes(params.data))
        for sub in (TERRAIN, TEXTURES, PROPS):
            off, size = stage.table[sub]
            if size:
                mem.write(pac + off, stage.data[off : off + size])
        for chunk_index, hits in enumerate(stage.chunks):
            base, grid, tris = chunk_pointers(mem, stage, pac, chunk_index)
            heads = b"".join((base + head).to_bytes(4, "little") for head in hits.heads())
            mem.write(grid, heads)
            address = stage.tri_offset(chunk_index, 0)
            mem.write(tris, stage.data[address : address + TRI_SIZE * len(hits.tris)])
    log(f"{stage.label}: the file's meshes, textures and collision are back")
