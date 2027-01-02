# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port whose donor is not from MHP3rd, in the studio like any other."""

from pathlib import Path

import pytest
from mhfu import inject
from mhfu_port import hit_tables, hosts
from mhfu_studio.cli import main
from mhfu_studio.monster import move_game
from mhfu_studio.monster.port_build import PortMaker
from mhfu_studio.monster.workspace import FIRST, MonsterWorkspace
from mhfu_studio.shell import places

from .conftest import ESPINAS, await_errand, built_hit, hit_lines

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


def test_it_opens_and_is_checked(espinas: MonsterWorkspace, mhfu_data: Path) -> None:
    assert espinas.scene is not None and espinas.doc is not None
    placed = espinas.scene.layout
    assert placed is not None
    assert max(placed.entries) >= hosts.HOSTS[1].entries  # his rows go behind the host's
    assert max(placed.entries) < placed.capacity
    errors = [finding.message for finding in espinas.doc.findings() if finding.level == "error"]
    assert not [message for message in errors if "is past the host's" in message]


def test_its_clips_play(espinas: MonsterWorkspace, mhfu_data: Path) -> None:
    rows = espinas.source_rows()
    numbers = [row.id for row in rows if row.id is not None]
    # None: a clip that moves no body
    assert not any(row.place for row in rows)
    assert numbers and all(row.entry in (row.id, None) for row in rows[: len(numbers)])
    assert espinas.scene is not None
    assert {clip.slot for clip in espinas.scene.clips} <= {row.entry for row in rows}, "each anim"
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
    assert FIRST not in espinas.message, "nothing takes minutes here"
    await_errand(espinas)
    written = Path(hit_tables.module_name(port)).read_text()
    assert hit_lines(written) == hit_lines(built_hit(port, espinas.games(port))), espinas.message


def test_the_command_line_writes_it_too(
    espinas: MonsterWorkspace,
    ports: Path,
    mhfu_data: Path,
    mhfz_data: Path,
    mhfz_unpacked: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = espinas.manifest
    assert port is not None
    folders = ["--data", mhfu_data, "--frontier-data", mhfz_data]
    folders += ["--frontier-unpacked", mhfz_unpacked]
    assert main(["port", "hit", str(ports / ESPINAS), "--print", *map(str, folders)]) == 0
    shown = capsys.readouterr().out
    assert hit_lines(shown) == hit_lines(built_hit(port, espinas.games(port)))


def test_play_writes_it_too(espinas: MonsterWorkspace, mhfu_data: Path, tmp_path: Path) -> None:
    port = espinas.manifest
    assert port is not None
    games = espinas.games(port)
    made, mods = PortMaker().make(port, games), tmp_path / "mods"
    assert made.brain is not None and made.brain.container is not None
    move_game.deploy(made, games, mods)
    written = (mods / "lib" / hit_tables.module_name(port)).read_text()
    assert hit_lines(written) == hit_lines(built_hit(port, games, made.brain.container))
    script = inject.port_brain_beside(mods, port.port.name)
    assert script.read_bytes() == made.brain.container
    assert move_game.deploy(made, games, mods)[0] == [], "nothing changed"
