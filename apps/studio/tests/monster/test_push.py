# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Push to game against a fake game: the plan written, read back, or refused with a reason."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mhfu import addresses
from mhfu.em.intel import SpeciesIntel
from mhfu.memory import Memory
from mhfu.writes import Plan
from mhfu_port import hit_tables
from mhfu_studio.monster import push
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace

from .conftest import await_errand

REC = addresses.HIT_VOLUME.step


@dataclass
class Monster:
    species: int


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
    species: list[int] = field(default_factory=lambda: [75])

    def monsters(self) -> dict[int, Monster]:
        return {index + 1: Monster(species) for index, species in enumerate(self.species)}


def memory(plan: Plan) -> Sparse:
    """The plan's guards in place, zeroes elsewhere."""
    mem = Sparse()
    for write in plan.writes:
        for address, byte in write.guards:
            mem.write(address, byte)
    return mem


@pytest.fixture
def push_workspace(
    port_doc: PortDocument, synthetic_pac: bytes, intel75: SpeciesIntel
) -> MonsterWorkspace:
    workspace = MonsterWorkspace()
    workspace.intel_cache[75] = intel75
    workspace.load(Scene.from_bytes(synthetic_pac, "t", manifest=port_doc.manifest), port_doc)
    return workspace


@pytest.fixture
def game(push_workspace: MonsterWorkspace, monkeypatch: pytest.MonkeyPatch) -> Game:
    """The fake game `push.attach` hands over, never a real PPSSPP."""
    port_manifest, host, _ = push_workspace._module()()
    fake_game = Game(memory(hit_tables.plan(port_manifest, host)))

    @contextmanager
    def attach() -> Iterator[tuple[Any, str]]:
        yield fake_game, "lane 9's game"

    monkeypatch.setattr(push, "attach", attach)
    return fake_game


def test_push(push_workspace: MonsterWorkspace, game: Game) -> None:
    assert push_workspace.push_blocker() is None
    push_workspace.push()
    await_errand(push_workspace)
    assert push_workspace.message.startswith("pushed 3 write(s), 224 bytes, into lane 9's game in ")
    assert push_workspace.message.endswith("read back matches")
    assert (
        game.mem.read(0x1000, 2 * REC)
        == hit_tables.plan(*push_workspace._module()()[:2]).writes[0].data[: 2 * REC]
    )


def test_push_refused(push_workspace: MonsterWorkspace, game: Game) -> None:
    game.species = [77]
    push_workspace.push()
    await_errand(push_workspace)
    assert push_workspace.message == (
        "push failed: no Tigrex (em75) in lane 9's game: its tables are loaded only while one is"
        " in the quest"
    )
    game.species = [75]
    game.mem.write(0x7000 + 2 * REC, b"\0\0")
    push_workspace.push()
    await_errand(push_workspace)
    assert (
        "push failed: the game does not hold the tables this plan was built against"
        in (push_workspace.message)
        and "attack set 2: 0x00007050 reads 0000, the plan expects FFFF" in push_workspace.message
    )
    assert game.mem.read(0x1000, REC) == bytes(REC), "nothing written"


@pytest.mark.parametrize("species", [[75], [0x48], [77, 0x48]])
def test_the_hosts_overlay_is_in_with_a_port_on_either_number(species: list[int]) -> None:
    host = SimpleNamespace(species=75)
    assert push.present(Game(Sparse(), species), host)  # type: ignore[arg-type]
    assert not push.present(Game(Sparse(), [77]), host)  # type: ignore[arg-type]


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


def test_stick_differs(push_workspace: MonsterWorkspace, tmp_path: Path) -> None:
    port_manifest = push_workspace._module()()[0]
    assert push.stick_differs(port_manifest, tmp_path) == ""
    module = tmp_path / "lib" / "t_hit.lua"
    module.parent.mkdir()
    module.write_text('    id = "0badf00d",\n')
    assert "t_hit.lua (id 0badf00d) puts its own tables back" in push.stick_differs(
        port_manifest, tmp_path
    )
    module.write_text(f'    id = "{hit_tables.content_id(port_manifest)}",\n')
    assert push.stick_differs(port_manifest, tmp_path) == ""
