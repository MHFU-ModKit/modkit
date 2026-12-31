# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port whose donor is not from MHP3rd, in the studio like any other."""

from pathlib import Path

import pytest
from mhfu_port import build, donors, hit_tables, layout, lua_modules
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell import places

from .conftest import await_errand, warm_up

ESPINAS = Path("frontier") / "espinas.toml"
FOLDERS = {place.env for place in places.of_port("frontier")}


def test_its_shelf_and_its_folders(ports: Path) -> None:
    ours, others, *_ = MonsterWorkspace().start()
    assert (ours.title, others.title) == ("Ports", "Ports from Frontier")
    assert [choice.path for choice in others.choices] == [ports / ESPINAS]
    assert ports / ESPINAS not in [choice.path for choice in ours.choices]
    assert FOLDERS == {"MHFU_DATA", "MHFZ_DATA", "MHFZ_UNPACKED"}
    assert set(places.of_port("frontier")) <= set(places.PLACES)


@pytest.mark.parametrize("absent", ["MHFZ_DATA", "MHFZ_UNPACKED"])
def test_open_names_the_folder_that_is_missing(
    ports: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, absent: str
) -> None:
    (tmp_path / "data_files").mkdir()
    (tmp_path / "mhfo-hd.dll").write_bytes(b"")
    for place in places.PLACES:
        monkeypatch.delenv(place.env, raising=False)
    for name in FOLDERS - {absent}:
        monkeypatch.setenv(name, str(tmp_path))
    workspace = MonsterWorkspace()
    assert workspace.warmup(ports / ESPINAS) is None
    with pytest.raises(places.Missing, match=f"set {absent}") as error:
        workspace.open(ports / ESPINAS)
    assert places.DONORS[absent].name in error.value.words


@pytest.fixture(scope="module")
def espinas(mhfu_data: Path, mhfz_data: Path, mhfz_unpacked: Path, ports: Path) -> MonsterWorkspace:
    given = {"MHFU_DATA": mhfu_data, "MHFZ_DATA": mhfz_data, "MHFZ_UNPACKED": mhfz_unpacked}
    workspace = MonsterWorkspace(places.games(given))
    warm_up(workspace, ports / ESPINAS)
    workspace.open(ports / ESPINAS)
    return workspace


def test_it_opens_and_is_checked(espinas: MonsterWorkspace, mhfu_data: Path) -> None:
    assert espinas.scene is not None and espinas.doc is not None
    placed = espinas.scene.layout
    assert placed is not None
    assert max(placed.entries) >= layout.ENTRIES[1]  # his rows go behind the host's
    assert max(placed.entries) < placed.capacity
    errors = [finding.message for finding in espinas.doc.findings() if finding.level == "error"]
    assert not [message for message in errors if "is past the host's" in message]


def test_its_clips_play(espinas: MonsterWorkspace, mhfu_data: Path) -> None:
    rows = espinas.source_rows()
    numbers = [row.id for row in rows if row.id is not None]
    # None: a clip that moves no body
    assert numbers and all(row.entry in (row.id, None) for row in rows[: len(numbers)])
    held = {row.entry for row in rows[len(numbers) :]}
    assert held and not held & {row.entry for row in rows[: len(numbers)]}  # the host's
    for row in (rows[0], next(row for row in rows if row.entry is None)):
        assert row.id is not None and espinas.source_clip(row.id).frames == row.frames


def test_it_sends_what_the_build_writes(
    espinas: MonsterWorkspace, mhfu_data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    port = espinas.manifest
    assert port is not None
    espinas.export_hit()
    await_errand(espinas)
    games, name = espinas.games(port), hit_tables.module_name(port)
    prepared = donors.of_port(port).prepared(port, games)
    texts = lua_modules.texts(prepared, build.build(prepared.manifest, games), games)
    assert code(Path(name).read_text()) == code(texts[name]), espinas.message


def code(module: str) -> list[str]:
    """Without its header, which says who wrote it."""
    return [line for line in module.splitlines() if not line.startswith("--")]
