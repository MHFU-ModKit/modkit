# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import hashlib
from importlib.resources import files

import pytest
from mhfu_port.rating.model import RatingError
from mhfu_port.rating.rubric import PARTS, loads_rubric
from mhfu_port.rating.score import rule_text

RUBRIC_TEXT = files("mhfu_port.rating").joinpath("rubric.toml").read_text(encoding="utf-8")

STATIC_IDS = [
    "crash_rules", "verify", "fork_tear", "stretch", "skin", "pose", "tip", "clip_coverage",
    "behaviour", "brain_splice", "own_moves", "own_motion", "hit_volume", "hitbox_sync",
    "clip_health",
]  # fmt: skip
LIVE_IDS = [
    "no_crash", "valid_runs", "drawn", "moves_rate", "pairs_held", "own_played", "own_variety",
    "cut_short", "join_jump", "clip_provenance", "hits_rate", "damage_rate", "hit_share",
    "hit_window", "silent_attack", "move_mix", "move_order", "move_path", "pace",
    "sink", "stand", "sever",
]  # fmt: skip
CONSTRAINT_CODES = [
    "SCALE_CHANNEL", "PARTITION", "STREAM_RUNS", "STREAM_SUBTREE", "ANIMATED_COUNT",
    "PARENT_ORDER", "PALETTE_JOINT", "NO_TRACKS", "DUPLICATE_CHANNEL", "NEGATIVE_FRAME",
    "TEMPLATE",
]  # fmt: skip


def test_version_three_lists_its_metrics(rubric):
    assert rubric.version == 3
    assert [rule.id for rule in rubric.static] == STATIC_IDS
    assert [rule.id for rule in rubric.live] == LIVE_IDS
    assert [criterion.id for criterion in rubric.render.criteria] == [
        "deformation", "ground", "tail", "silhouette", "surface",
    ]  # fmt: skip


def test_the_hash_is_of_the_files_text(rubric):
    assert rubric.sha256 == hashlib.sha256(RUBRIC_TEXT.encode()).hexdigest()
    assert rubric.ref().version == rubric.version


def test_parts_have_the_drafts_weights(rubric):
    assert rubric.parts == {"static": 0.3, "render": 0.3, "live": 0.4}
    assert tuple(rubric.parts) == PARTS


def test_the_gates_are_the_drafts(rubric):
    gates = {rule.id for rule in rubric.static + rubric.live if rule.gate}
    assert gates == {"crash_rules", "verify", "tip", "no_crash"}


@pytest.mark.parametrize(
    ("code", "metric"),
    [
        ("HITBOX_RADIUS", "hitbox_sync"),
        ("HURTBOX_NO_PART", "hitbox_sync"),
        ("ATTACK_EMPTY", "hitbox_sync"),
        ("OWN_WINDOW_PAST_CLIP", "hitbox_sync"),
        ("OWN_MOVE_REFUSED", "own_moves"),
        ("P3_OWN_MOTION", "own_motion"),
        ("P3_SPLIT", "brain_splice"),
        ("BEHAVIOUR_OVER_CAP", "behaviour"),
        ("CLIP_IS_FILLER", "clip_health"),
        ("LABEL_UNKEYED", "clip_health"),
        ("NEVER_HEARD_OF_IT", "clip_health"),
        ("", "clip_health"),
    ],
)
def test_prefix_map_sends_a_code_to_its_metric(rubric, code, metric):
    assert rubric.metric_for(code) == metric


@pytest.mark.parametrize("code", CONSTRAINT_CODES)
def test_every_constraint_code_is_a_crash_rule(rubric, code):
    assert rubric.metric_for(code) == "crash_rules"


def test_the_longest_prefix_wins_whatever_the_order(rubric):
    reversed_map = dict(reversed(list(rubric.findings.prefixes.items())))
    shuffled = dataclasses.replace(
        rubric, findings=dataclasses.replace(rubric.findings, prefixes=reversed_map)
    )
    for code in ("OWN_MOVE_REFUSED", "P3_OWN_MOTION", "P3_OWN_SLOTS", "OWN_WINDOW_PAST_CLIP"):
        assert shuffled.metric_for(code) == rubric.metric_for(code)


def test_every_prefix_targets_a_static_metric(rubric):
    static = {rule.id for rule in rubric.static}
    assert set(rubric.findings.prefixes.values()) <= static
    assert rubric.findings.default_metric in static


def test_a_prefix_listed_twice_is_refused():
    text = RUBRIC_TEXT.replace('HURTBOX_ = "hitbox_sync"', 'HITBOX_ = "clip_health"')
    with pytest.raises(RatingError, match="Cannot overwrite"):
        loads_rubric(text)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('HURTBOX_ = "hitbox_sync"', 'HURTBOX_ = "nothing"', "'nothing' is no static metric"),
        ('id = "verify"', 'id = "crash_rules"', "crash_rules: listed twice"),
        ("static = 0.3", "static = -1", "parts: weights must not be negative"),
        ("pass = 40\n", "", "fork_tear: lower needs a pass mark"),
        ("pass_at = 80.0", "pass_at = 50.0", "verdicts: warn_at is above pass_at"),
        ('5 = "no defect"\n', "", "render.anchors"),
    ],
)
def test_a_broken_rubric_names_its_problem(old, new, message):
    assert old in RUBRIC_TEXT
    with pytest.raises(RatingError, match=message):
        loads_rubric(RUBRIC_TEXT.replace(old, new, 1))


def test_a_misspelled_key_is_refused():
    with pytest.raises(RatingError, match="unknown key 'gat'"):
        loads_rubric(RUBRIC_TEXT.replace("gate = true", "gat = true", 1))


def test_rule_text_is_made_from_the_numbers(rubric):
    texts = {rule.id: rule_text(rule) for rule in rubric.static + rubric.live}
    assert texts["fork_tear"] == "pass <= 40, warn <= 120, else fail"
    assert texts["stretch"] == "pass <= 400, warn <= 1000, else fail"
    assert texts["crash_rules"] == "pass <= 0, else fail (gate)"
    assert texts["moves_rate"] == "pass >= 0.5 x native, else fail"
    assert texts["sink"] == "pass >= native - 10, warn >= native - 30, else fail"
    assert texts["stand"] == "pass within 15 of native, else fail"
    assert texts["valid_runs"] == "pass <= 0, warn up to 50% of runs, else fail"
    assert texts["own_variety"] == "reported, not scored"
    assert texts["tip"] == "pass when true, else fail (gate)"
    assert texts["hitbox_sync"].startswith("pass: no warning or error finding")
