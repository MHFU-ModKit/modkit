# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu_live.scenario import suite
from mhfu_port.continuity import Poses
from mhfu_port.rating.markdown import markdown
from mhfu_port.rating.model import dumps_scorecard, load_scorecard
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.testing import Synthetic, manifest_head, skeleton
from mhfu_studio.monster.render import sheets as sheet_module
from mhfu_studio.rating import flow, live, rate, render, static

from .conftest import Fake, staged
from .test_static import CLEAN

PAC = b"a port model"


class Reader:
    def read(self, file_id: int) -> bytes:
        return f"file {file_id}".encode()


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A synthetic port, a fake build, fake sheets and a fake lane, in a temp folder."""
    monkeypatch.setattr(suite, "HEAVY_LOCK", tmp_path / "heavy.lock")
    ports = tmp_path / "ports"
    scenarios = tmp_path / "scenarios"
    ports.mkdir()
    scenarios.mkdir()
    for name in (live.FIGHTS, live.SEVER):
        (scenarios / name).write_text(f"# {name}\n", encoding="utf-8")
    manifest = ports / "z.toml"
    manifest.write_text(manifest_head(name="z"), encoding="utf-8")
    built = tmp_path / "built"
    (built / "inject").mkdir(parents=True)
    (built / "inject" / "z.bin").write_bytes(PAC)
    (built / "mods" / "lib").mkdir(parents=True)
    (built / "mods" / "lib" / "z_clips.lua").write_text("return {}", encoding="utf-8")
    facts = []
    monkeypatch.setattr(rate.static, "gather", lambda *args: facts.append(args) or CLEAN)
    monkeypatch.setattr(rate.species, "find", lambda *args: None)
    monster = flow.Monster(PAC, Poses({}, skeleton()))
    monkeypatch.setattr(rate.flow, "fighters", lambda *args: (monster, monster))

    def draw(full, games, out, *, pac, **kwargs):
        folder = out / sheet_module.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "001_idle.png").write_bytes(b"png")
        sheets = [sheet_module.Sheet("001_idle.png", "idle", 1, 5, 10, False, False, (1.0,))]
        index = sheet_module.Index("z", "z.bin@x", sheets)
        (folder / sheet_module.INDEX).write_text(sheet_module.to_json(index), encoding="utf-8")
        return index

    monkeypatch.setattr(rate.render, "draw_sheets", draw)
    fake = Fake(lambda seed: 150)
    return SimpleNamespace(
        manifest=manifest,
        out=tmp_path / "ratings",
        build=lambda path: built,
        games=SimpleNamespace(p3rd=Reader(), mhfu=Reader()),
        fake=fake,
        facts=facts,
    )


def run(setup: SimpleNamespace, **options) -> rate.Outcome:
    chosen = rate.Options(out=setup.out, lanes=(2,), **options)
    return rate.rate(
        setup.manifest,
        chosen,
        setup.games,
        build=setup.build,
        run_seeds=setup.fake,
        staged=staged,
    )


def test_a_static_rating_writes_a_card_the_reader_loads(setup: SimpleNamespace):
    outcome = run(setup, parts=("static",))
    card = load_scorecard(outcome.directory / rate.CARD)
    assert card.port == "z" and card.build.id.startswith("z.bin@")
    assert [(part.name, part.verdict) for part in card.parts] == [
        ("static", "pass"),
        ("render", "incomplete"),
        ("live", "incomplete"),
    ]
    assert (outcome.directory / rate.MARKDOWN).read_text() == markdown(card)
    assert outcome.exit_code == 0 and card.overall.verdict == "pass"
    assert len(setup.facts) == 1


def test_the_card_names_what_was_rated(setup: SimpleNamespace):
    outcome = run(setup, parts=("static",))
    build = outcome.card.build
    assert len(build.manifest_sha256) == 64 and len(build.pac_sha256) == 64
    assert list(build.lua_sha256) == ["z_clips.lua"]
    assert any(name.startswith("mhp3rd/") for name in build.data)
    assert any(name.startswith("mhfu/") for name in build.data)
    assert build.builder_sha256 and build.modkit == "unknown"


def test_a_missing_part_makes_the_card_incomplete_with_exit_2_unless_partial(setup):
    full = run(setup, parts=("static", "render"))
    assert full.card.overall.verdict == "incomplete" and full.exit_code == 2
    assert full.card.overall.score is None or full.card.parts[1].verdict == "incomplete"
    partial = run(setup, parts=("static", "render"), partial=True)
    assert partial.card.overall.verdict == "pass" and partial.exit_code == 0


def test_the_request_for_judges_is_written_beside_the_card(setup: SimpleNamespace):
    outcome = run(setup, parts=("render",), partial=True)
    request = json.loads((outcome.directory / render.REQUEST).read_text())
    assert [item["clip"] for item in request["sheets"]] == ["001_idle"]
    assert "judge_request.json" in outcome.card.artifacts


def test_live_runs_through_the_fake_lane_and_the_card_keeps_every_run(setup: SimpleNamespace):
    outcome = run(setup, parts=("live",), partial=True)
    live_part = outcome.card.parts[2]
    assert {metric.id for metric in live_part.metrics} == {
        rule.id for rule in rate.default_rubric().live
    }
    assert outcome.card.build.prx_sha256 == "p" * 64
    assert set(outcome.card.build.scenario_sha256) == {live.FIGHTS, live.SEVER}
    assert outcome.card.build.emulator.startswith("e" * 40)
    assert any(name.endswith("seed-1/result.json") for name in outcome.card.artifacts)


def test_the_next_build_is_compared_with_the_last(
    setup: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
):
    first = run(setup, parts=("static",))
    broken = Path(setup.build(None)) / "inject" / "z.bin"
    broken.write_bytes(PAC + b"!")
    worse = static.Facts([], [], 200.0, 0.0, CLEAN.tip, 0.0, None, 100.0, own_total=10)
    monkeypatch.setattr(rate.static, "gather", lambda *args: worse)
    second = run(setup, parts=("static",))
    assert second.card.against == first.card.build.id
    assert [item.metric for item in second.card.regressions] == ["fork_tear"]
    assert second.exit_code == 1
    assert markdown(second.card).startswith("REGRESSED fork_tear")


def test_against_names_the_card_to_compare_with(setup: SimpleNamespace):
    first = run(setup, parts=("static",))
    again = run(setup, parts=("static",), against=first.directory / rate.CARD)
    assert again.card.regressions == [] and again.card.against == first.card.build.id


def test_the_exit_code_of_a_failed_gate_is_1():
    from mhfu_port.rating.model import Overall
    from mhfu_port.rating.rubric import default_rubric
    from mhfu_port.testing import Synthetic

    card = Synthetic(default_rubric()).card()
    failed = type(card)(**{**card.__dict__, "overall": Overall("fail", 10.0, ["tip"])})
    assert rate.exit_code(failed, partial=False) == 1
    assert rate.exit_code(card, partial=False) == 0
    incomplete = type(card)(**{**card.__dict__, "overall": Overall("incomplete", None)})
    assert (
        rate.exit_code(incomplete, partial=False),
        rate.exit_code(incomplete, partial=True),
    ) == (2, 0)


def test_the_heavy_lock_is_queued_for_and_given_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(suite, "HEAVY_LOCK", tmp_path / "heavy.lock")
    with (
        rate._heavy(wait=5.0, poll=0.01),
        pytest.raises(suite.SuiteBusy),
        rate._heavy(wait=0.05, poll=0.01),
    ):
        pass
    with rate._heavy(wait=5.0, poll=0.01):
        pass


def test_a_scenario_folder_without_the_file_is_an_error(setup: SimpleNamespace, tmp_path: Path):
    (tmp_path / "scenarios" / live.FIGHTS).unlink()
    with pytest.raises(ValueError, match="no port_fights.toml"):
        run(setup, parts=("live",))


def test_a_rating_of_one_part_keeps_the_others_of_the_same_build(setup: SimpleNamespace):
    first = run(setup, parts=("static",))
    second = run(setup, parts=("render",), partial=True)
    assert {part.name: part.verdict for part in second.card.parts} == {
        "static": "pass",
        "render": "incomplete",
        "live": "incomplete",
    }
    assert second.card.parts[0] == first.card.parts[0]
    assert (second.card.overall.verdict, second.card.overall.score) == (
        "pass",
        first.card.overall.score,
    )
    assert "judge_request.json" in second.card.artifacts
    assert run(setup, parts=("static",)).card.parts[0] == first.card.parts[0]


def test_a_kept_live_part_keeps_the_runs_identity(setup: SimpleNamespace, monkeypatch):
    first = run(setup, parts=("static",))
    filed = Synthetic(default_rubric()).card()
    filed.build = replace(filed.build, prx_sha256="q" * 64, emulator="e1", save_sha256="s1")
    (first.directory / rate.CARD).write_text(dumps_scorecard(filed), encoding="utf-8")
    monkeypatch.setattr(rate.live, "collect", lambda *args: pytest.fail("live must not run"))
    second = run(setup, parts=("static",), partial=True)
    assert second.card.parts[2] == filed.parts[2]
    assert second.card.parts[1] == filed.parts[1]
    assert (
        second.card.build.prx_sha256,
        second.card.build.emulator,
        second.card.build.save_sha256,
    ) == ("q" * 64, "e1", "s1")
    assert second.card.judge == filed.judge


def test_staged_is_the_runs_stick_from_the_working_directory(tmp_path: Path, monkeypatch):
    (tmp_path / "mods").mkdir()
    (tmp_path / "mods/probe.lua").write_text("probe", encoding="utf-8")
    path = tmp_path / "one.toml"
    path.write_text(
        'schema = 1\nname = "one"\n[build]\nprx = "none"\nmods = ["mods/probe.lua"]\n'
        '[start]\nrank = 1\nquest = "Giadrome"\n[[expect]]\nname = "t"\nalways = "t >= 0"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert rate._staged(path, None) == {"mods/probe.lua": hashlib.sha256(b"probe").hexdigest()}
