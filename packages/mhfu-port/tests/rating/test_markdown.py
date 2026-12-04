# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

from mhfu_port.rating.markdown import markdown
from mhfu_port.rating.model import Metric, load_scorecard
from mhfu_port.rating.score import score_part

HERE = Path(__file__).parent


def test_the_corpus_card_matches_the_golden_text():
    card = load_scorecard(HERE / "corpus" / "scorecard.json")
    assert markdown(card) == (HERE / "golden" / "scorecard.md").read_text(encoding="utf-8")


def test_markdown_is_ascii_only():
    text = (HERE / "golden" / "scorecard.md").read_text(encoding="utf-8")
    assert text.isascii()


def test_regressions_come_first(synthetic):
    card = synthetic.card()
    card.regressions.append(synthetic.regression())
    lines = markdown(card).splitlines()
    assert lines[0].startswith("REGRESSED moves_rate: 16 -> 8 (mann-whitney p=0.012;")
    assert lines[2] == "# synthetic"


def test_no_regression_no_regressed_line(synthetic):
    assert "REGRESSED" not in markdown(synthetic.card())


def test_failed_gates_are_named_on_the_overall_line(rubric, synthetic):
    card = synthetic.card(tip="fail")
    assert "Overall: FAIL" in markdown(card)
    assert "failed gates: tip" in markdown(card)


def test_a_live_row_lists_every_run_and_the_interval(rubric, synthetic):
    card = synthetic.card()
    live = card.parts[2]
    live.metrics[0] = Metric(
        "no_crash", "pass", 0, "count", runs=[0, 0, 1], interval=(0.0, 1.0), samples=3
    )
    assert "0 (runs 0, 0, 1; interval 0 to 1)" in markdown(card)


def test_the_ten_worst_clips_are_listed_worst_first(synthetic):
    clips = [
        synthetic.clip(f"clip{index:02d}", synthetic.uniform(1 + index % 5)) for index in range(12)
    ]
    lines = markdown(synthetic.card(clips)).splitlines()
    start = lines.index("### Worst 10 clips")
    rows = lines[start + 4 : start + 14]
    assert rows[0].startswith("| clip00 | 1 |")
    assert all("](sheets/" in row for row in rows)
    assert lines[start + 14] == ""


def test_a_pipe_in_a_cell_cannot_break_the_table(rubric, synthetic):
    card = synthetic.card()
    card.parts[0].metrics[0].rule = "a|b"
    assert "| a/b |" in markdown(card)


def test_the_text_ends_in_one_newline(synthetic):
    text = markdown(synthetic.card())
    assert text.endswith("|\n") and not text.endswith("\n\n")


def test_a_part_without_metrics_prints_its_heading(rubric, synthetic):
    card = synthetic.card()
    card.parts[0] = score_part(rubric, "static", [])
    assert "INCOMPLETE, score -, weight 0.3" in markdown(card)
