# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The clips a person rates, and the live nodes they are picked by."""

from dataclasses import replace
from pathlib import Path

import pytest
from mhfu_port.manifest import load
from mhfu_port.model import ANIMATION
from mhfu_port.rating.model import ClipScore, dumps_scorecard
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.testing import Synthetic, manifest_head
from mhfu_studio import cli
from mhfu_studio.rating import live, pick, rate
from mhp_formats import fu
from mhp_formats.anim import Channel, Clip, Keyframe, Track, slot_offsets
from mhp_formats.pac import Pac

from .conftest import BASE, make_run, row, write_run

SYNTHETIC = Synthetic(default_rubric())
PACK_AT = BASE + 0x6000


def fu_clip(keyframes: int) -> Clip:
    frames = [Keyframe(0, frame) for frame in range(keyframes)]
    return Clip([Track([Channel(0x008, frames)])])


PACK = fu.Anim([[fu_clip(2), None, fu_clip(5)], [fu_clip(3)], [fu_clip(4)]]).to_bytes()
PAC = Pac([b"", b"", b"", PACK]).to_bytes()
(FIRST, _, THIRD), (SECOND_BANK,), _ = slot_offsets(PACK)


def run_of(*offsets: int) -> live.Run:
    return make_run(series=[row(0.0, clip=[PACK_AT + offset, 0.0, 9.0, 1.0]) for offset in offsets])


def clip(slot: int | None, score: int = 5, iou: float = 1.0) -> ClipScore:
    found = SYNTHETIC.clip(f"{slot}_clip", SYNTHETIC.uniform(score), iou)
    return replace(found, slot=slot)


def names(picks: list[pick.Pick], reason: str) -> list[int | None]:
    return [item.clip.slot for item in picks if item.reason == reason]


def test_a_node_is_the_entry_of_its_slot():
    assert Pac.from_bytes(PAC).entries[ANIMATION] == PACK
    runs = [run_of(THIRD, THIRD, FIRST), run_of(SECOND_BANK, THIRD), run_of()]
    assert live.played(runs, PAC) == {2: 3, 0: 1, 100: 1}


def test_a_node_outside_the_pack_is_left_out():
    assert live.played([run_of(FIRST, THIRD, SECOND_BANK, 0x90000)], PAC) == {0: 1, 2: 1, 100: 1}


def test_runs_without_a_clip_played_nothing():
    assert live.played([make_run()], PAC) == {}


@pytest.mark.parametrize("offsets", [(FIRST,), (1, 0x5003, 0x90007)], ids=["one", "foreign"])
def test_nodes_that_name_no_single_address_are_refused(offsets: tuple[int, ...]):
    with pytest.raises(ValueError, match="not this PAC's"):
        live.played([run_of(*offsets)], PAC)


def test_four_of_each_reason_and_none_twice():
    clips = [clip(slot, 3 if slot in (1, 9) else 5, 1 - slot / 1000) for slot in range(20)]
    picks = pick.pick(SYNTHETIC.card(clips), {1: 50, 2: 90, 3: 10, 4: 70, 5: 20})
    assert names(picks, "played") == [2, 4, 1, 5]
    assert names(picks, "lowest") == [9, 19, 18, 17]
    assert len({item.clip.slot for item in picks}) == len(picks) == 12


def test_the_random_clips_go_by_the_build():
    card = SYNTHETIC.card([clip(slot) for slot in range(60)])
    other = replace(card, build=replace(card.build, id="other@1"))
    assert pick.pick(card, {}) == pick.pick(card, {})
    assert names(pick.pick(card, {}), "random") != names(pick.pick(other, {}), "random")


def test_a_severed_sheet_is_no_pick_and_a_small_port_gives_what_it_has():
    picks = pick.pick(SYNTHETIC.card([clip(None), clip(0), clip(1)]), {0: 1})
    assert [(item.clip.slot, item.reason) for item in picks] == [(0, "played"), (1, "lowest")]


def test_the_command_reads_the_card_and_the_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    manifest = tmp_path / "z.toml"
    manifest.write_text(manifest_head(name="z"), encoding="utf-8")
    built = tmp_path / "built"
    (built / "inject").mkdir(parents=True)
    (built / "inject" / "z.bin").write_bytes(PAC)
    monkeypatch.setattr(pick, "built_port", lambda path: built)
    command = ["port", "pick", str(manifest), "--out", str(tmp_path / "ratings")]
    assert cli.main(command) == 3 and "scorecard.json" in capsys.readouterr().err

    port = rate.filed(manifest, load(manifest), tmp_path / "ratings", lambda path: built)
    write_run(port.directory / "live" / "port_fights", 1, run_of(THIRD, THIRD, FIRST))
    card = SYNTHETIC.card([clip(0), clip(1), clip(2)])
    (port.directory / rate.CARD).write_text(dumps_scorecard(card), encoding="utf-8")
    assert cli.main(command) == 0
    assert capsys.readouterr().out.splitlines() == [
        card.build.id,
        "played     5.0  sheets/2_clip.png",
        "played     5.0  sheets/0_clip.png",
        "lowest     5.0  sheets/1_clip.png",
    ]
