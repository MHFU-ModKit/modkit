# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from dataclasses import replace
from pathlib import Path

import pytest
from mhfu.codec import to_json
from mhfu_port.rating.model import (
    ClipScore,
    Judgement,
    JudgeRef,
    SheetJudgement,
    dumps_judgement,
)
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.testing import CRITERIA, SHA, Synthetic
from mhfu_studio.monster import inputs
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render import sheets as sheet_module
from mhfu_studio.rating import render

RUBRIC = default_rubric()
SYNTHETIC = Synthetic(RUBRIC)
JUDGE = JudgeRef("d" * 64, "model-x")


def sheet(key: str, severed: bool = False) -> render.SheetFile:
    return render.SheetFile(
        key,
        f"sheets/{key}.png",
        f"{abs(hash(key)):064x}"[:64],
        severed,
        None if severed else 1,
        0.99,
    )


SHEETS = [sheet("000_idle"), sheet("046_stamp"), sheet("severed", severed=True)]


def entry(clip: render.SheetFile, score: int = 5, **scores: int | None) -> SheetJudgement:
    values = {name: score for name in CRITERIA} | scores
    return SheetJudgement(
        clip.key,
        clip.sha256,
        values,
        {name: "a reason" for name, value in values.items() if value is not None and value < 5},
    )


def write(
    folder: Path,
    name: str,
    entries: list[SheetJudgement],
    *,
    judge: JudgeRef = JUDGE,
    created: str = "2026-01-01T00:00:00Z",
    rubric=RUBRIC,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    document = Judgement(judge, rubric.ref(), created, entries)
    (folder / name).write_text(dumps_judgement(document), encoding="utf-8")


def assess(folder: Path, previous=None) -> render.Assessment:
    return render.assess(RUBRIC, SHEETS, [folder], previous)


def test_with_no_judgements_every_sheet_is_requested(tmp_path: Path):
    found = assess(tmp_path / "judgements")
    assert found.open() == [item.key for item in SHEETS] and found.judge is None
    path = render.write_request(tmp_path, RUBRIC, "zinogre", "z.bin@abcd", SHEETS, found)
    request = json.loads(path.read_text())
    assert [item["clip"] for item in request["sheets"]] == [item.key for item in SHEETS]
    assert request["rubric"]["sha256"] == RUBRIC.sha256
    assert request["sheets"][2]["criteria"] == ["tail"]
    assert request["sheets"][0]["criteria"] == list(CRITERIA)
    assert (request["sheets"][0]["have"], request["sheets"][0]["need"]) == (0, 1)


def test_the_request_lists_exactly_the_sheets_without_a_valid_judgement(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(folder, "a.json", [entry(SHEETS[0]), entry(SHEETS[1])])
    found = assess(folder)
    assert found.open() == ["severed"] and found.judge == JUDGE
    path = render.write_request(tmp_path, RUBRIC, "zinogre", "z.bin@abcd", SHEETS, found)
    assert [item["clip"] for item in json.loads(path.read_text())["sheets"]] == ["severed"]


def test_a_judgement_of_a_changed_sheet_does_not_count(tmp_path: Path):
    folder = tmp_path / "judgements"
    stale = replace(entry(SHEETS[0]), sheet_sha256=SHA)
    write(folder, "a.json", [stale, entry(SHEETS[1]), entry(SHEETS[2])])
    found = assess(folder)
    assert found.open() == ["000_idle"]
    assert any("differs" in problem for problem in found.problems)


def test_a_judgement_of_another_rubric_or_judge_does_not_count(tmp_path: Path):
    folder = tmp_path / "judgements"
    other = replace(RUBRIC, sha256="0" * 64)
    write(folder, "old.json", [entry(item) for item in SHEETS], rubric=other)
    assert assess(folder).open() == [item.key for item in SHEETS]
    write(folder, "a.json", [entry(SHEETS[0])], created="2026-01-01T00:00:00Z")
    write(
        folder,
        "b.json",
        [entry(SHEETS[1])],
        judge=JudgeRef("e" * 64, "model-y"),
        created="2026-02-01T00:00:00Z",
    )
    found = assess(folder)
    assert found.judge == JudgeRef("e" * 64, "model-y")
    assert found.open() == ["000_idle", "severed"]


def test_a_score_below_five_without_a_reason_is_refused_and_a_broken_file_noted(tmp_path: Path):
    folder = tmp_path / "judgements"
    lazy = replace(entry(SHEETS[0], deformation=3), reasons={})
    write(folder, "a.json", [lazy])
    (folder / "broken.json").write_text("{", encoding="utf-8")
    found = assess(folder)
    assert "000_idle" in found.open()
    assert any("without a reason" in problem for problem in found.problems)
    assert any(problem.startswith("broken.json") for problem in found.problems)


def test_a_defect_asks_for_a_second_and_a_third_judge_and_the_median_counts(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(folder, "a.json", [entry(SHEETS[0], deformation=2)])
    found = assess(folder)
    assert found.needed["000_idle"] == render.ESCALATED and "000_idle" in found.open()
    write(folder, "b.json", [entry(SHEETS[0], deformation=4)])
    write(folder, "c.json", [entry(SHEETS[0], deformation=3)])
    found = assess(folder)
    assert "000_idle" not in found.open()
    clips = render.clip_scores(RUBRIC, SHEETS, found)
    assert clips[0].scores["deformation"] == 3


def test_a_folder_named_twice_counts_each_judgement_once(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(folder, "a.json", [entry(SHEETS[0], ground=2)])
    found = render.assess(RUBRIC, SHEETS, [folder, folder])
    assert len(found.entries["000_idle"]) == 1 and "000_idle" in found.open()


def test_a_change_against_the_last_build_asks_for_more_judges(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(folder, "a.json", [entry(SHEETS[0], ground=4)])
    before = {"000_idle": ClipScore("000_idle", "sheets/000_idle.png", SYNTHETIC.uniform(5))}
    assert assess(folder, before).needed["000_idle"] == render.ESCALATED
    same = {"000_idle": ClipScore("000_idle", "x", SYNTHETIC.uniform(4))}
    assert assess(folder, same).needed["000_idle"] == render.ESCALATED  # 5 against 4 elsewhere
    flat = {"000_idle": ClipScore("000_idle", "x", {**SYNTHETIC.uniform(5), "ground": 4})}
    assert assess(folder, flat).needed["000_idle"] == render.FIRST


def test_a_severed_sheet_keeps_only_its_tail_score(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(
        folder, "a.json", [entry(item, **({"tail": 4} if item.severed else {})) for item in SHEETS]
    )
    found = assess(folder)
    clips = render.clip_scores(RUBRIC, SHEETS, found)
    severed = next(clip for clip in clips if clip.clip == "severed")
    assert severed.scores == {name: (4 if name == "tail" else None) for name in CRITERIA}
    assert severed.slot is None


def test_a_severed_sheet_judged_on_its_tail_alone_counts(tmp_path: Path):
    folder = tmp_path / "judgements"
    tail_only = replace(entry(SHEETS[2]), scores={"tail": 5})
    write(folder, "a.json", [entry(SHEETS[0]), entry(SHEETS[1]), tail_only])
    assert assess(folder).open() == []


def test_the_part_is_incomplete_until_every_sheet_is_judged_then_scores(tmp_path: Path):
    folder = tmp_path / "judgements"
    write(folder, "a.json", [entry(SHEETS[0]), entry(SHEETS[1])])
    assert render.scored_part(RUBRIC, SHEETS, assess(folder)).verdict == "incomplete"
    write(folder, "b.json", [entry(SHEETS[2])])
    part = render.scored_part(RUBRIC, SHEETS, assess(folder))
    assert (part.verdict, part.score) == ("pass", 100.0)
    assert [clip.iou for clip in part.clips] == [0.99, 0.99, 0.99]


def test_no_sheets_is_an_incomplete_part():
    assert render.scored_part(RUBRIC, [], render.Assessment()).verdict == "incomplete"


def index(*files: tuple[str, bool]) -> sheet_module.Index:
    return sheet_module.Index(
        "zinogre",
        "z.bin@abcd",
        [
            sheet_module.Sheet(name, name.split(".")[0], 1, 5, 10, False, severed, (0.9, 1.0))
            for name, severed in files
        ],
    )


def test_sheet_files_hash_the_pngs_and_the_cache_needs_every_one(tmp_path: Path):
    folder = tmp_path / sheet_module.FOLDER
    folder.mkdir()
    (folder / "001_idle.png").write_bytes(b"one")
    (folder / "severed.png").write_bytes(b"two")
    (folder / sheet_module.INDEX).write_text(
        to_json(index(("001_idle.png", False), ("severed.png", True))), encoding="utf-8"
    )
    found = render.cached_index(tmp_path)
    assert found is not None
    files = render.sheet_files(tmp_path, found)
    assert [(item.key, item.severed, item.slot, item.iou) for item in files] == [
        ("001_idle", False, 1, 0.9),
        ("severed", True, None, 0.9),
    ]
    assert files[0].path == "sheets/001_idle.png" and len(files[0].sha256) == 64
    (folder / "severed.png").unlink()
    assert render.cached_index(tmp_path) is None


def test_no_index_is_no_cache(tmp_path: Path):
    assert render.cached_index(tmp_path) is None


def test_drawing_hands_the_scenes_to_the_sheet_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    seen = {}

    def scene(manifest, pac=None, side="port", data=None):
        return (side, pac)

    def write(port, donor, placed, out, samples):
        seen.update(port=port, donor=donor, placed=placed, out=out)
        return "index"

    monkeypatch.setattr(Scene, "from_manifest", staticmethod(scene))
    monkeypatch.setattr(inputs, "placed", lambda manifest, games: "layout")
    monkeypatch.setattr(sheet_module, "write_sheets", write)
    found = render.draw_sheets("manifest", "games", tmp_path, pac=Path("x.bin"))
    assert found == "index"
    assert seen == {
        "port": ("port", Path("x.bin")),
        "donor": ("source", None),
        "placed": "layout",
        "out": tmp_path,
    }
