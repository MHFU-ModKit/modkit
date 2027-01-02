# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import replace
from types import SimpleNamespace

import pytest
from mhfu import checkout
from mhfu.em import intel
from mhfu.findings import Finding
from mhfu_port import build, constraints, donors, fidelity, manifest, verify
from mhfu_port.brain import own
from mhfu_port.rating.model import Metric
from mhfu_port.rating.rubric import default_rubric
from mhfu_port.rating.score import score_part
from mhfu_port.testing import model_pac
from mhfu_studio.rating import static

RUBRIC = default_rubric()
CLEAN = static.Facts(
    [],
    [],
    0.0,
    0.0,
    verify.Check("the host's dropped tail finds the port's tip", True),
    0.0,
    None,
    100.0,
    own_total=10,
)


def metric(facts: static.Facts, name: str) -> Metric:
    return {item.id: item for item in static.metrics(RUBRIC, facts)}[name]


def finding(level: str, code: str) -> Finding:
    return Finding(level, code, "text")  # type: ignore[arg-type]


def test_a_clean_build_passes_every_metric_and_the_part():
    found = static.metrics(RUBRIC, CLEAN)
    assert [item.id for item in found] == [rule.id for rule in RUBRIC.static]
    assert {item.verdict for item in found} <= {"pass", "n/a"}
    assert score_part(RUBRIC, "static", found).verdict == "pass"


def test_a_synthetic_pac_has_no_findings_and_the_tip_is_checked_against_a_host():
    pac = model_pac()
    facts = static.pac_facts(pac, pac)
    assert (facts.constraint_errors, facts.failed_checks, facts.fork_tear) == ([], [], 0.0)
    assert facts.tip is not None and facts.tip.ok
    assert static.pac_facts(pac).tip is None


def test_a_port_that_brings_its_attack_records_is_synced(data, monkeypatch):
    port_manifest = manifest.load(checkout.ports() / "brute_tigrex.toml")
    derived = donors.of_port(port_manifest).derived(port_manifest, data)
    pac = build.build(derived[0].manifest, data).pac
    host = intel.SpeciesIntel(intel.hits(intel.Game(data.mhfu), 75))
    walks: list[int] = []
    asked = verify.walk_check
    monkeypatch.setattr(
        verify, "walk_check", lambda port, walk: (walks.append(walk), asked(port, walk))[1]
    )
    facts = static.gather(port_manifest, data, pac, host, derived)
    assert (walks, facts.failed_checks) == ([3, 10], [])
    assert not facts.unsynced and "OWN_MOVE_REFUSED" not in {one.code for one in facts.findings}
    assert {round(share.overlap, 3) for share in facts.volumes} == {1.0}


def test_every_audit_check_is_a_rule_the_tear_the_tip_or_left_to_verify():
    port = verify.Port(model_pac())
    names = [check.name for check in verify.audit(port, host=port)]
    rules = [name for name in names if name in static.AUDIT_RULES]
    assert len(rules) == len(static.AUDIT_RULES)
    assert sum(name.startswith(static.TEAR_CHECK) for name in names) == 1
    assert sum(name.startswith(static.TIP_CHECK) for name in names) == 1


def test_an_engine_rule_breach_counts_in_crash_rules_and_fails_the_gate(monkeypatch):
    breach = constraints.Result("SCALE_CHANNEL", "a scale channel")
    monkeypatch.setattr(static.constraints, "validate", lambda *args: [breach])
    facts = static.pac_facts(model_pac())
    assert facts.constraint_errors == ["a scale channel"]
    assert (found := metric(facts, "crash_rules")).verdict == "fail" and found.value == 1


def test_a_failed_audit_check_without_a_metric_fails_verify(monkeypatch):
    port_checks = [verify.Check("little geometry on a joint the animation does not reach", False)]
    monkeypatch.setattr(static.verify, "audit", lambda *args, **kwargs: port_checks)
    facts = static.pac_facts(model_pac())
    assert facts.failed_checks == [port_checks[0].name]
    assert metric(facts, "verify").verdict == "fail"


@pytest.mark.parametrize(
    ("tear", "verdict"),
    [(0.0, "pass"), (40.0, "pass"), (94.0, "warn"), (120.0, "warn"), (121.0, "fail")],
)
def test_the_fork_tear_marks(tear, verdict):
    assert metric(replace(CLEAN, fork_tear=tear), "fork_tear").verdict == verdict


@pytest.mark.parametrize(
    ("worst", "verdict"),
    [(0.0, "pass"), (245.0, "pass"), (400.0, "pass"), (1000.0, "warn"), (1984.0, "fail")],
)
def test_the_stretch_marks(worst, verdict):
    assert metric(replace(CLEAN, stretch=worst), "stretch").verdict == verdict


def test_the_stretch_is_the_worst_sample(monkeypatch):
    found = [verify.Stretch(1984.0, 3, 10, 0, (1, 2)), verify.Stretch(9.0, 0, 1, 0, (0, 1))]
    monkeypatch.setattr(static.verify, "worst", lambda port: found)
    assert (facts := static.pac_facts(model_pac())).stretch == 1984.0
    assert metric(facts, "stretch").verdict == "fail"
    monkeypatch.setattr(static.verify, "worst", lambda port: [])
    assert static.pac_facts(model_pac()).stretch == 0.0


@pytest.mark.parametrize(
    ("worst", "verdict"),
    [(0.0, "pass"), (1.0, "pass"), (3.0, "warn"), (5.0, "warn"), (5.5, "fail"), (None, "absent")],
)
def test_the_pose_marks(worst, verdict):
    assert metric(replace(CLEAN, pose_worst=worst), "pose").verdict == verdict


@pytest.mark.parametrize(
    ("share", "verdict"), [(100.0, "pass"), (95.0, "warn"), (90.0, "warn"), (89.0, "fail")]
)
def test_the_clip_coverage_marks(share, verdict):
    assert metric(replace(CLEAN, coverage=share), "clip_coverage").verdict == verdict


def test_the_tip_is_a_gate_and_absent_without_a_host():
    assert metric(CLEAN, "tip").verdict == "pass"
    lost = replace(CLEAN, tip=verify.Check("tip", False, "no chain"))
    assert (found := metric(lost, "tip")).verdict == "fail" and found.detail == "no chain"
    assert metric(replace(CLEAN, tip=None), "tip").verdict == "absent"


def test_skin_is_n_a_until_compared():
    assert metric(CLEAN, "skin").verdict == "n/a"
    good = fidelity.Fidelity(10, 10, 0, 0.0, 0.0)
    bad = fidelity.Fidelity(10, 10, 2, 0.5, 0.1)
    assert metric(replace(CLEAN, skin=good), "skin").verdict == "pass"
    assert (found := metric(replace(CLEAN, skin=bad), "skin")).verdict == "fail"
    assert found.value == 2


def test_own_motion_reports_the_share_of_moves_the_builder_followed():
    found = metric(replace(CLEAN, own_flagged=3), "own_motion")
    assert (found.verdict, found.value) == ("n/a", 70.0)


@pytest.mark.parametrize(("other", "verdict"), [(1.0, "pass"), (0.1, "warn"), (0.0, "warn")])
def test_hit_volume_is_the_mean_overlap_with_the_donors_volumes(other, verdict):
    shares = [own.Share("bite", 1, 36, 1.0), own.Share("slam", 4, 12, other)]
    found = metric(replace(CLEAN, volumes=shares), "hit_volume")
    assert found.verdict == verdict
    assert found.value == pytest.approx(50.0 * (1 + other))


def test_hit_volume_names_the_worst_window():
    shares = [own.Share("bite", 1, 36, 1.0), own.Share("slam", 4, 12, 0.1)]
    found = metric(replace(CLEAN, volumes=shares), "hit_volume")
    assert "slam: donor record 4 on host record 12, 10%" in found.detail
    assert metric(CLEAN, "hit_volume").verdict == "n/a"


def test_own_motion_is_n_a_without_own_moves():
    assert metric(replace(CLEAN, own_total=0), "own_motion").verdict == "n/a"


def test_own_moves_counts_refusals_and_a_count_past_the_slots():
    refused = replace(CLEAN, findings=[finding("error", "OWN_MOVE_REFUSED")])
    assert (found := metric(refused, "own_moves")).verdict == "fail" and found.value == 1
    over = replace(CLEAN, own_total=static.moves.SLOTS + 2)
    assert (found := metric(over, "own_moves")).value == 2 and found.verdict == "fail"
    assert (
        metric(
            replace(CLEAN, findings=[finding("warning", "OWN_MOVE_REFUSED")]), "own_moves"
        ).verdict
        == "pass"
    )


@pytest.mark.parametrize(
    ("level", "verdict"), [("info", "pass"), ("warning", "warn"), ("error", "fail")]
)
def test_clip_health_takes_the_worst_finding_level_of_the_codes_nothing_claims(level, verdict):
    found = metric(replace(CLEAN, findings=[finding(level, "CLIP_TOO_SHORT")]), "clip_health")
    assert found.verdict == verdict


def test_a_code_goes_to_the_metric_of_its_prefix():
    facts = replace(
        CLEAN, findings=[finding("warning", "HURTBOX_BONE"), finding("error", "BEHAVIOUR_X")]
    )
    assert metric(facts, "hitbox_sync").verdict == "warn"
    assert metric(replace(facts, has_behaviour=True), "behaviour").verdict == "fail"
    assert metric(facts, "clip_health").verdict == "pass"


def test_behaviour_and_the_brain_are_n_a_without_their_tables():
    assert metric(CLEAN, "behaviour").verdict == "n/a"
    assert metric(CLEAN, "brain_splice").verdict == "n/a"
    assert metric(replace(CLEAN, has_brain=True), "brain_splice").verdict == "pass"
    facts = replace(CLEAN, has_brain=True, findings=[finding("error", "P3_UNKNOWN")])
    assert metric(facts, "brain_splice").verdict == "fail"


def test_a_port_without_hit_tables_warns_hitbox_sync():
    found = metric(replace(CLEAN, unsynced=True), "hitbox_sync")
    assert found.verdict == "warn" and "host's" in found.detail
    errors = replace(CLEAN, unsynced=True, findings=[finding("error", "HITBOX_X")])
    assert metric(errors, "hitbox_sync").verdict == "fail"


def test_the_findings_listed_are_capped_and_ascii():
    many = [finding("warning", "CLIP_X") for _ in range(50)]
    found = metric(replace(CLEAN, findings=many), "clip_health")
    assert found.value == 50 and len(found.findings) == 20
    assert all(text.isascii() for text in found.findings)


def wired_manifest() -> SimpleNamespace:
    return SimpleNamespace(behaviour=SimpleNamespace(blocks={"b1": object()}))


def test_a_manifest_without_blocks_has_no_behaviour_findings():
    assert static._behaviour(SimpleNamespace(behaviour=SimpleNamespace(blocks={}))) == []


def test_loose_and_refused_blocks_and_the_cap_are_findings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(static.behaviour, "loose", lambda manifest: ["b2"])
    monkeypatch.setattr(static.behaviour, "refused", lambda manifest: {"b3": "no such move"})

    def over(manifest: object) -> None:
        raise static.behaviour.ManifestError("49 paths, the seam holds 48")

    monkeypatch.setattr(static.behaviour, "compile", over)
    found = static._behaviour(wired_manifest())
    assert [(item.level, item.code, item.where) for item in found] == [
        ("warning", "BEHAVIOUR_LOOSE", "b2"),
        ("error", "BEHAVIOUR_REFUSED", "b3"),
    ]


def test_the_cap_alone_is_one_refusal(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(static.behaviour, "loose", lambda manifest: [])
    monkeypatch.setattr(static.behaviour, "refused", lambda manifest: {})

    def over(manifest: object) -> None:
        raise static.behaviour.ManifestError("49 paths, the seam holds 48")

    monkeypatch.setattr(static.behaviour, "compile", over)
    (found,) = static._behaviour(wired_manifest())
    assert found.level == "error" and "seam holds 48" in found.message
    monkeypatch.setattr(static.behaviour, "compile", lambda manifest: [])
    assert static._behaviour(wired_manifest()) == []


def test_alignment_findings_are_collected_over_the_moves(monkeypatch: pytest.MonkeyPatch):
    said = Finding("warning", "HITBOX_X", "late")
    seen = {}

    def align_all(manifest, intel, ends, ids):
        seen.update(ends=ends, ids=ids)
        return [SimpleNamespace(findings=[said]), SimpleNamespace(findings=[])]

    monkeypatch.setattr(static.align, "align_all", align_all)
    monkeypatch.setattr(static.clips, "pac_clip_table", lambda pac: {3: (24, False)})
    assert static._aligned("manifest", None, b"pac", {3: 200}) == [said]
    assert seen == {"ends": {3: 24}, "ids": {200: 3}}


def test_alignment_and_splice_findings_count_where_they_come_from_whatever_their_code():
    facts = replace(
        CLEAN,
        has_brain=True,
        aligned=[finding("warning", "IMPACT_OFF_GATE")],
        brain=[finding("warning", "CORRELATED_DRAW"), finding("info", "P3_NOTE")],
    )
    assert metric(facts, "hitbox_sync").verdict == "warn"
    assert metric(facts, "brain_splice").value == 1
    assert metric(facts, "clip_health").verdict == "pass"
