# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Push to game against a fake game: the plan written, read back, or refused with a reason."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from mhfu import addresses
from mhfu.em.intel import SpeciesIntel
from mhfu.memory import Memory
from mhfu_port import hit_tables
from mhfu_studio.monster import push
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace

from .conftest import await_errand

REC = addresses.HIT_VOLUME.step


class Sparse(Memory):
    """Zeroes everywhere."""

    def __init__(self) -> None:
        self.bytes: dict[int, int] = {}

    def read(self, address: int, size: int) -> bytes:
        return bytes(self.bytes.get(address + index, 0) for index in range(size))

    def write(self, address: int, data: bytes) -> None:
        self.bytes.update((address + index, byte) for index, byte in enumerate(data))


@dataclass
class Game:
    mem: Sparse


AT = int(addresses.RAM.start) + 0x400000
OWN_ROW = addresses.SPECIES_TABLE + addresses.OWN_SPECIES * addresses.SPECIES.stride


def held(block: hit_tables.Block) -> Sparse:
    """The block as the port's runtime left it, and the number's row leading to it."""
    mem = Sparse()
    for address, _, pieces in block.filled(AT):
        mem.write(address, b"".join(piece for piece, _ in pieces))
    mem.write_u32(OWN_ROW + addresses.SPECIES.HURTBOX_SET, AT + block.tables["hurtboxes"])
    return mem


@pytest.fixture
def push_workspace(
    port_doc: PortDocument, synthetic_pac: bytes, intel75: SpeciesIntel
) -> MonsterWorkspace:
    workspace = MonsterWorkspace()
    workspace.intel_cache[75] = intel75
    workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    return workspace


def planned(workspace: MonsterWorkspace) -> hit_tables.Block:
    return hit_tables.plan(*workspace._module()()[:2])


@pytest.fixture
def game(push_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch) -> Game:
    """The fake game `push.attach` hands over, never a real PPSSPP."""
    fake_game = Game(held(planned(push_workspace)))

    @contextmanager
    def attach() -> Iterator[tuple[Any, str]]:
        yield fake_game, "lane 9's game"

    monkeypatch.setattr(push, "attach", attach)
    return fake_game


def test_push(push_workspace: MonsterWorkspace, game: Game) -> None:
    block = planned(push_workspace)
    volumes = AT + block.tables["hurtboxes"]
    game.mem.write(volumes, bytes(REC))
    assert push_workspace.push_blocker() is None
    push_workspace.push()
    await_errand(push_workspace)
    assert push_workspace.message.startswith(f"pushed {len(block.segments)} write(s), ")
    assert push_workspace.message.endswith("read back matches")
    for address, what, pieces in block.filled(AT):
        data = b"".join(piece for piece, _ in pieces)
        assert game.mem.read(address, len(data)) == data, what
    assert game.mem.read(volumes, REC) != bytes(REC)


@pytest.mark.parametrize("held_by", ["nothing", "another size", "another port"])
def test_push_refused(push_workspace: MonsterWorkspace, game: Game, held_by: str) -> None:
    block = planned(push_workspace)
    if held_by == "nothing":
        game.mem.bytes.clear()
    else:
        at = AT + block.header + (4 if held_by == "another size" else 8)
        game.mem.write_u32(at, game.mem.u32(at) + 1)
    before = dict(game.mem.bytes)
    push_workspace.push()
    await_errand(push_workspace)
    assert push_workspace.message.startswith(
        "push failed: the game holds no block of this port's size and layout"
    )
    assert game.mem.bytes == before, "nothing written"


def test_no_game(push_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch) -> None:
    from mhfu_live import rig

    monkeypatch.setenv("MHFU_LANE", "9")
    monkeypatch.setattr(rig, "running", lambda launcher: False)
    push_workspace.push()
    await_errand(push_workspace)
    assert (
        push_workspace.message
        == "push failed: no game attached: no PPSSPP with its debugger runs on lane 9"
    )


def test_blockers(push_workspace: MonsterWorkspace) -> None:
    assert push_workspace.doc is not None
    push_workspace.intel_cache[75] = None
    push_workspace.intel_errors[75] = "set MHFU_DATA"
    assert push_workspace.push_blocker() == (
        "cannot push hitboxes or attacks. No attack data for Tigrex (em75): set MHFU_DATA."
    )
    assert (MonsterWorkspace().push_blocker() or "").startswith("no port open")
