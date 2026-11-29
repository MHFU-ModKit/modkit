# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Send to game: the hit tables as they are now, onto a memory stick in tmp_path."""

import shutil
import struct
from pathlib import Path

import pytest
from mhfu import inject
from mhfu.em.intel import SpeciesIntel
from mhfu_port.data import Data
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace


@pytest.fixture
def mods(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stick = tmp_path / "PSP"
    (stick / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(stick),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    return stick / inject.MODS_SUBDIR


@pytest.fixture
def send_workspace(
    port_doc: PortDocument, synthetic_pac: bytes, intel75: SpeciesIntel, tmp_path: Path
) -> MonsterWorkspace:
    workspace = MonsterWorkspace()
    workspace.intel_cache[75] = intel75
    scene = Scene.from_bytes(
        synthetic_pac, "t", manifest=port_doc.manifest, path=tmp_path / "t.bin"
    )
    workspace.load(scene, port_doc)
    return workspace


def f32(value: float) -> str:
    """`value` as the module's hex spells it."""
    return struct.pack("<f", value).hex().upper()


def radius(send_workspace: MonsterWorkspace, value: float) -> None:
    assert send_workspace.doc is not None
    send_workspace.doc.edit(
        lambda port_manifest: setattr(port_manifest.hurtboxes[0], "radius", value)
    )


def test_send_copies_the_module_and_the_library(
    send_workspace: MonsterWorkspace, mods: Path
) -> None:
    assert send_workspace.send_blocker() is None
    send_workspace.send()
    text = (mods / "t_hit.lua").read_text()
    assert "GENERATED" in text and (mods / "lib" / "mhfu_port.lua").is_file()
    assert send_workspace.message.startswith("sent t_hit.lua and lib/mhfu_port.lua to ")
    assert "port 't' and the monster is in the area" in send_workspace.message
    assert not Path("t_hit.lua").exists(), "nothing lands in the working directory"
    send_workspace.send()
    assert send_workspace.message.startswith("sent t_hit.lua to "), "the library is in step now"


def test_send_is_the_document_now(send_workspace: MonsterWorkspace, mods: Path) -> None:
    assert send_workspace.doc is not None
    send_workspace.export_hit()
    assert str(Path("t_hit.lua").resolve()) in send_workspace.message
    radius(send_workspace, 77.0)
    send_workspace.save()
    send_workspace.send()
    assert f32(77.0) in (mods / "t_hit.lua").read_text(), "not the earlier export"
    radius(send_workspace, 55.0)
    send_workspace.send()
    text = (mods / "t_hit.lua").read_text()
    assert f32(55.0) in text and "t.toml, unsaved edits" in text and send_workspace.doc.dirty


def test_blockers(
    send_workspace: MonsterWorkspace,
    mods: Path,
    synthetic_pac: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert send_workspace.doc is not None
    assert (MonsterWorkspace().send_blocker() or "").startswith("no port open")
    bare = MonsterWorkspace()
    bare.load(Scene.from_bytes(synthetic_pac, "t"))
    assert "bare PAC" in (bare.send_blocker() or "")

    def empty(port_manifest: object) -> None:
        for field_name in ("hurtboxes", "hitzones", "hitboxes", "attacks", "effects"):
            setattr(port_manifest, field_name, [])

    send_workspace.doc.edit(empty)
    why = send_workspace.send_blocker() or ""
    assert "nothing to send" in why and "Copy the base monster's" in why
    send_workspace.doc.undo()
    send_workspace.intel_cache[75], intel = None, send_workspace.intel_cache[75]
    send_workspace.intel_errors[75] = "set MHFU_DATA"
    why = send_workspace.send_blocker() or ""
    assert (
        why == "cannot send hitboxes or attacks. No attack data for Tigrex (em75): set MHFU_DATA."
    )
    send_workspace.intel_cache[75] = intel
    gone = Path(inject.MEMSTICK_ROOTS[0]).parent / "nowhere"
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(gone),))
    why = send_workspace.send_blocker() or ""
    assert why.startswith("no memory stick to send to") and "start page" in why


def test_send_failure_is_a_message(send_workspace: MonsterWorkspace, mods: Path) -> None:
    mods.rmdir()
    send_workspace.send()
    assert send_workspace.message.startswith("send failed: ")


def test_send_derives_the_spare_records_of_a_brain_port(
    mods: Path, games: Data, em75: SpeciesIntel, ports: Path, tmp_path: Path
) -> None:
    path = tmp_path / "brute_tigrex.toml"
    shutil.copyfile(ports / "brute_tigrex.toml", path)
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = em75
    workspace.doc = PortDocument.open(path)
    assert (
        workspace.exportable()
        and workspace.send_blocker() is None
        and workspace.push_blocker() is None
    )
    workspace.send()
    text = (mods / "brute_tigrex_hit.lua").read_text()
    assert workspace.message.startswith("sent brute_tigrex_hit.lua and lib/mhfu_port.lua to ")
    assert "ports/brute_tigrex.toml + the donor's spare attack records" in text
    assert 'what = "attack set ' in text and "-- donor 26" in text
    assert workspace._sent is workspace.manifest, (
        "the document, not the derived copy, counts as sent"
    )
    assert workspace.manifest is not None and not workspace.manifest.attacks, (
        "nothing derived is saved"
    )
