# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from hypothesis import given
from hypothesis import strategies as st
from mhfu_port.rating.model import Metric, Part, dumps_scorecard, scorecard_from_text
from mhfu_port.rating.score import incomplete_part, overall, render_part, score_part

VERDICTS = ["pass", "warn", "fail", "undecided", "n/a"]
RANK = {"fail": 0, "warn": 1, "undecided": 1, "pass": 2}
scores = st.one_of(st.none(), st.integers(1, 5))


@st.composite
def part_metrics(draw, rubric, part):
    """Metrics of `part` with any verdict but absent (n/a for a gate would be odd, so not drawn)."""
    metrics = []
    for rule in rubric.metrics(part):
        options = ["pass", "warn", "fail", "undecided"] + ([] if rule.gate else ["n/a"])
        metrics.append(Metric(rule.id, draw(st.sampled_from(options))))
    return metrics


@st.composite
def clip_lists(draw, synthetic):
    names = ["deformation", "ground", "tail", "silhouette", "surface"]
    count = draw(st.integers(1, 6))
    return [
        synthetic.clip(
            f"clip{index}",
            {name: draw(scores) for name in names},
            draw(st.none() | st.floats(0, 1)),
        )
        for index in range(count)
    ]


@given(data=st.data())
def test_part_scores_stay_between_0_and_100(rubric, data):
    part_name = data.draw(st.sampled_from(["static", "live"]))
    part = score_part(rubric, part_name, data.draw(part_metrics(rubric, part_name)))
    assert part.score is None or 0 <= part.score <= 100


@given(data=st.data())
def test_a_verdict_that_improves_never_lowers_the_score(rubric, data):
    part_name = data.draw(st.sampled_from(["static", "live"]))
    metrics = data.draw(part_metrics(rubric, part_name))
    index = data.draw(st.integers(0, len(metrics) - 1))
    before = score_part(rubric, part_name, metrics)
    current = RANK.get(metrics[index].verdict)
    better = [verdict for verdict, rank in RANK.items() if current is not None and rank > current]
    if not better:
        return
    improved = list(metrics)
    improved[index] = Metric(metrics[index].id, data.draw(st.sampled_from(better)))
    after = score_part(rubric, part_name, improved)
    if before.score is not None:
        assert after.score >= before.score


@given(data=st.data())
def test_a_higher_clip_score_never_lowers_the_render_score(rubric, synthetic, data):
    drawn = data.draw(clip_lists(synthetic))
    before = render_part(rubric, drawn)
    clip = data.draw(st.sampled_from(drawn))
    judged = [name for name, value in clip.scores.items() if value is not None and value < 5]
    if not judged:
        return
    name = data.draw(st.sampled_from(judged))
    clip.scores[name] = data.draw(st.integers(clip.scores[name] + 1, 5))
    after = render_part(rubric, drawn)
    if before.score is not None:
        assert after.score >= before.score - 1e-9


@given(data=st.data())
def test_render_score_is_in_range(rubric, synthetic, data):
    part = render_part(rubric, data.draw(clip_lists(synthetic)))
    assert part.score is None or 0 <= part.score <= 100


@given(data=st.data())
def test_a_part_not_run_makes_the_card_incomplete(rubric, synthetic, data):
    parts = [
        score_part(rubric, "static", synthetic.passing("static")),
        render_part(rubric, [synthetic.clip("idle")]),
        score_part(rubric, "live", synthetic.passing("live")),
    ]
    assert overall(rubric, parts).verdict == "pass"
    index = data.draw(st.integers(0, 2))
    assert overall(rubric, parts[:index] + parts[index + 1 :]).verdict == "incomplete"
    parts[index] = incomplete_part(rubric, parts[index].name)
    assert overall(rubric, parts).verdict == "incomplete"


@given(data=st.data())
def test_overall_improves_with_a_part(rubric, data):
    static, live = (data.draw(st.floats(0, 100)) for _ in range(2))
    lift = data.draw(st.floats(0, 100 - static))

    def card_score(first):
        parts = [
            Part("static", "pass", first, 0.3),
            Part("render", "pass", 50.0, 0.3),
            Part("live", "pass", live, 0.4),
        ]
        return overall(rubric, parts).score

    assert card_score(static + lift) >= card_score(static) - 1e-9


@given(data=st.data())
def test_a_scorecard_round_trips(synthetic, data):
    card = synthetic.card(data.draw(clip_lists(synthetic)))
    text = dumps_scorecard(card)
    assert dumps_scorecard(scorecard_from_text(text)) == text
