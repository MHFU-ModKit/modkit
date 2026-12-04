# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_port.rating.model import (
    JUDGEMENT_VERSION,
    OWNER_RATING_VERSION,
    SCORECARD_VERSION,
    RatingError,
    dumps_judgement,
    dumps_owner_rating,
    dumps_scorecard,
    judgement_from_text,
    load_judgement,
    load_owner_rating,
    load_scorecard,
    scorecard_from_text,
)

CORPUS = Path(__file__).parent / "corpus"
FORMATS = [
    ("scorecard.json", load_scorecard, dumps_scorecard),
    ("scorecard_incomplete.json", load_scorecard, dumps_scorecard),
    ("judgement.json", load_judgement, dumps_judgement),
    ("owner_rating.toml", load_owner_rating, dumps_owner_rating),
]


@pytest.mark.parametrize(("name", "load", "dumps"), FORMATS, ids=[name for name, _, _ in FORMATS])
def test_corpus_round_trips_byte_identical(name, load, dumps):
    assert dumps(load(CORPUS / name)) == (CORPUS / name).read_text(encoding="utf-8")


def test_versions_start_at_one():
    assert (SCORECARD_VERSION, JUDGEMENT_VERSION, OWNER_RATING_VERSION) == (1, 1, 1)


def test_another_version_is_refused():
    text = (CORPUS / "scorecard.json").read_text(encoding="utf-8")
    with pytest.raises(RatingError, match="version 2: this reader knows 1"):
        scorecard_from_text(text.replace('"version": 1\n', '"version": 2\n'))


def test_problems_name_the_path_of_every_misfit():
    text = (CORPUS / "scorecard.json").read_text(encoding="utf-8")
    broken = text.replace('"verdict": "pass"', '"verdict": "great"', 1).replace(
        '"port": "synthetic"', '"port": 5'
    )
    with pytest.raises(RatingError) as caught:
        scorecard_from_text(broken)
    assert "scorecard.port" in str(caught.value)
    assert "scorecard.parts[0].verdict" in str(caught.value)


def test_unknown_key_is_refused():
    with pytest.raises(RatingError, match="unknown key 'extra'"):
        scorecard_from_text('{"extra": 1}')


def test_not_json_is_an_error():
    with pytest.raises(RatingError, match="not JSON"):
        scorecard_from_text("{")


def test_owner_rating_not_toml_is_an_error(tmp_path):
    path = tmp_path / "rating.toml"
    path.write_text("[", encoding="utf-8")
    with pytest.raises(RatingError, match="rating.toml:\nnot TOML"):
        load_owner_rating(path)


def test_owner_rating_scores_must_be_whole_numbers(tmp_path):
    text = (CORPUS / "owner_rating.toml").read_text(encoding="utf-8")
    path = tmp_path / "rating.toml"
    path.write_text(text.replace("overall = 4", "overall = 4.5"), encoding="utf-8")
    with pytest.raises(RatingError, match=r"port\[0\].overall"):
        load_owner_rating(path)


def test_error_names_the_file(tmp_path):
    path = tmp_path / "card.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(RatingError, match="card.json:"):
        load_scorecard(path)


def test_a_judgement_keeps_a_null_score_for_a_criterion_the_sheet_cannot_show(synthetic):
    judgement = synthetic.judgement({"idle": 5})
    judgement.sheets[0].scores["tail"] = None
    again = judgement_from_text(dumps_judgement(judgement))
    assert again.sheets[0].scores["tail"] is None
