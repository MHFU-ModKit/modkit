# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Send to game: the hit tables as they are now, onto a memory stick in tmp_path."""

import shutil
import struct
from pathlib import Path

import pytest
from mhfu import inject
from mhfu.em.intel import SpeciesIntel
from mhfu_port.brain import own
from mhfu_port.data import Data
from mhfu_port.manifest import Brain, Manifest
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace

from .conftest import await_errand, built_hit, hit_lines


@pytest.fixture
def mods(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stick = tmp_path / "PSP"
    (stick / inject.MODS_SUBDIR).mkdir(parents=True)
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(stick),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    return stick / inject.MODS_SUBDIR


def f32(value: float) -> str:
    """`value` as the module's hex spells it."""
    return struct.pack("<f", value).hex().upper()


def radius(loaded_workspace: MonsterWorkspace, value: float) -> None:
    assert loaded_workspace.doc is not None
    loaded_workspace.doc.edit(
        lambda port_manifest: setattr(port_manifest.hurtboxes[0], "radius", value)
    )


def test_send_copies_the_module_and_the_library(
    loaded_workspace: MonsterWorkspace, mods: Path
) -> None:
    assert loaded_workspace.send_blocker() is None
    loaded_workspace.send()
    await_errand(loaded_workspace)
    text = (mods / "lib" / "t_hit.lua").read_text()
    assert "GENERATED" in text and (mods / "lib" / "mhfu_port.lua").is_file()
    assert loaded_workspace.message.startswith("sent t_hit.lua and lib/mhfu_port.lua to ")
    assert "port 't' and the monster is in the area" in loaded_workspace.message
    assert not Path("t_hit.lua").exists(), "nothing lands in the working directory"
    loaded_workspace.send()
    await_errand(loaded_workspace)
    assert loaded_workspace.message.startswith("sent t_hit.lua to "), "the library is in step now"


def test_send_is_the_document_now(loaded_workspace: MonsterWorkspace, mods: Path) -> None:
    assert loaded_workspace.doc is not None
    loaded_workspace.export_hit()
    await_errand(loaded_workspace)
    assert str(Path("t_hit.lua").resolve()) in loaded_workspace.message
    radius(loaded_workspace, 77.0)
    loaded_workspace.save()
    loaded_workspace.send()
    await_errand(loaded_workspace)
    assert f32(77.0) in (mods / "lib" / "t_hit.lua").read_text(), "not the earlier export"
    radius(loaded_workspace, 55.0)
    loaded_workspace.send()
    await_errand(loaded_workspace)
    text = (mods / "lib" / "t_hit.lua").read_text()
    assert f32(55.0) in text and "t.toml, unsaved edits" in text and loaded_workspace.doc.dirty


def test_blockers(
    loaded_workspace: MonsterWorkspace,
    mods: Path,
    synthetic_pac: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert loaded_workspace.doc is not None
    assert (MonsterWorkspace().send_blocker() or "").startswith("no port open")
    bare = MonsterWorkspace()
    bare.load(Scene.from_bytes(synthetic_pac, "t"))
    assert "bare PAC" in (bare.send_blocker() or "")

    def empty(port_manifest: object) -> None:
        for field_name in ("hurtboxes", "hitzones", "hitboxes", "attacks", "effects"):
            setattr(port_manifest, field_name, [])

    loaded_workspace.doc.edit(empty)
    why = loaded_workspace.send_blocker() or ""
    assert "nothing to send" in why and "Copy the base monster's" in why
    loaded_workspace.doc.undo()
    loaded_workspace.intel_cache[75], intel = None, loaded_workspace.intel_cache[75]
    loaded_workspace.intel_errors[75] = "set MHFU_DATA"
    why = loaded_workspace.send_blocker() or ""
    assert (
        why == "cannot send hitboxes or attacks. No attack data for Tigrex (em75): set MHFU_DATA."
    )
    loaded_workspace.intel_cache[75] = intel
    gone = Path(inject.MEMSTICK_ROOTS[0]).parent / "nowhere"
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(gone),))
    why = loaded_workspace.send_blocker() or ""
    assert why.startswith("no memory stick to send to") and "start page" in why


def test_send_failure_is_a_message(loaded_workspace: MonsterWorkspace, mods: Path) -> None:
    mods.rmdir()
    loaded_workspace.send()
    await_errand(loaded_workspace)
    assert loaded_workspace.message.startswith("send failed: ")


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
    await_errand(workspace)
    text = (mods / "lib" / "brute_tigrex_hit.lua").read_text()
    assert workspace.message.startswith("sent brute_tigrex_hit.lua and lib/mhfu_port.lua to ")
    assert "ports/brute_tigrex.toml + the donor's spare attack records" in text
    assert "sets = " in text and "-- donor 26" in text
    assert workspace._sent is workspace.manifest, (
        "the document, not the derived copy, counts as sent"
    )
    assert workspace.manifest is not None and not workspace.manifest.attacks, (
        "nothing derived is saved"
    )


def test_a_bare_brain_sends_what_the_build_writes(
    mods: Path, games: Data, em75: SpeciesIntel, ports: Path, tmp_path: Path
) -> None:
    """The Lagombi's port file names no pair of its own: the build derives every record."""
    path = tmp_path / "lagombi.toml"
    shutil.copyfile(ports / "lagombi.toml", path)
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = em75
    workspace.doc = PortDocument.open(path)
    assert workspace.exportable() and workspace.send_blocker() is None
    workspace.send()
    await_errand(workspace)
    sent = (mods / "lib" / "lagombi_hit.lua").read_text()
    assert "  block = {" in sent, workspace.message
    assert hit_lines(sent) == hit_lines(built_hit(workspace.doc.manifest, games))


@pytest.fixture
def bare_brain(loaded_workspace: MonsterWorkspace) -> MonsterWorkspace:
    """A port with a `[brain]` and no table of its own."""

    def change(port_manifest: Manifest) -> None:
        for field_name in ("hurtboxes", "hitzones", "hitboxes", "attacks", "effects"):
            setattr(port_manifest, field_name, [])
        port_manifest.brain = Brain(donor=23)

    assert loaded_workspace.doc is not None
    loaded_workspace.doc.edit(change)
    return loaded_workspace


@pytest.mark.parametrize(("absent", "name"), [("MHFU_DATA", "MHFU"), ("MHP3RD_DATA", "MHP3rd")])
def test_a_brain_without_the_games_says_which_is_missing(
    bare_brain: MonsterWorkspace,
    mods: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    absent: str,
    name: str,
) -> None:
    (tmp_path / "data_files").mkdir()
    for variable in ("MHFU_DATA", "MHP3RD_DATA"):
        monkeypatch.setenv(variable, str(tmp_path))
    assert bare_brain.send_blocker() is None and bare_brain.push_blocker() is None
    bare_brain._data = None
    monkeypatch.delenv(absent)
    why = f"no {name} extraction found (choose it under Setup on the start page)"
    assert bare_brain.send_blocker() == f"cannot send: {why}"
    assert bare_brain.push_blocker() == f"cannot push: {why}"
    for act, failed in (
        (bare_brain.send, "send failed"),
        (bare_brain.push, "push failed"),
        (bare_brain.export_hit, "not written"),
    ):
        act()
        assert bare_brain.message.startswith(f"{failed}: no {name} extraction found: ")
        assert absent in bare_brain.message


def test_a_brain_that_derives_nothing_sends_no_table(
    bare_brain: MonsterWorkspace, mods: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(own, "expanded", lambda port_manifest, *_: port_manifest)
    monkeypatch.setattr(bare_brain, "games", lambda _: None)
    assert bare_brain.send_blocker() is None
    bare_brain.send()
    await_errand(bare_brain)
    assert bare_brain.message.startswith("sent t_hit.lua"), bare_brain.message
    text = (mods / "lib" / "t_hit.lua").read_text()
    assert 'brain = "' in text and "block" not in text and "spare attack records" not in text
    bare_brain.push()
    await_errand(bare_brain)
    assert bare_brain.message.startswith("push failed: "), bare_brain.message
    assert "authors no hurtbox, hitzone, hitbox or attack" in bare_brain.message
