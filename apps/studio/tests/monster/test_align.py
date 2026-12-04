# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_studio.monster import align

MOVE = """
[clips.lunge]
slot = 6
frames = 100
loop = false
impact_frame = 41

[moves.lunge]
main = 1
sub = 4
clip = "lunge"

[[effect]]
move = "lunge"
frame = 120
id = 60
bone = 33
"""
EFFECTS = [{"id": 24, "bone": 37, "frame": 56}, {"id": 79, "bone": 3, "frame": None}]


def events(entry: int, *attacks: list) -> dict:
    """An events block with one entry spawning `[id, frame]` attacks."""
    return {"present": True, "entries": [{"entry": entry, "gates": [], "attacks": list(attacks)}]}


def codes(alignment):
    return {finding.code: finding.level for finding in alignment.findings}


def test_headline(make, species, make_pair):
    port_manifest = make(MOVE)
    alignment = align.align(
        port_manifest, "lunge", species([make_pair(1, 4, event_frames=[40.0, 60.0])])
    )
    assert (
        "checks frames 40, 60" in alignment.headline
        and "on the 40 check (+1.0)" in alignment.headline
    )
    alignment = align.align(port_manifest, "lunge", species([make_pair(1, 4, event_frames=[50.0])]))
    assert (
        "9.0 frame(s) early" in alignment.headline
        and codes(alignment)["IMPACT_OFF_GATE"] == "warning"
    )
    alignment = align.align(port_manifest, "lunge", species([make_pair(1, 4)]))
    assert (
        "only the clip's length" not in alignment.headline
        and "nothing has to line up" in alignment.headline
    )
    assert (
        codes(alignment)["NO_FIXED_FRAMES"] == "info" and codes(alignment)["ENDS_ON_CLIP"] == "info"
    )


def test_timing_words():
    assert align.timing([], 30, 100).text == "–" and align.timing([], 30, 100).level is None
    assert align.timing([40], None, 100).text == "check 40"
    assert align.timing([40, 70, 90], None, 100).text == "check 40…"
    assert "checks frame 40, 70, 90." in align.timing([40, 70, 90], None, 100).detail
    assert align.timing([40], 41, 100).text == "on time"
    assert align.timing([40], 47, 100).text == "7 late"
    early = align.timing([40, 70], 32, 100)
    assert early.level == "warning" and "8 frames early for the 40 check" in early.detail
    late = align.timing([40, 120], 41, 100)
    assert (late.text, late.level) == ("clip too short", "error")


def test_no_impact(make, species, make_pair):
    port_manifest = make(MOVE.replace("impact_frame = 41\n", ""))
    alignment = align.align(port_manifest, "lunge", species([make_pair(1, 4, event_frames=[40.0])]))
    assert "has no impact frame yet" in alignment.headline
    alignment = align.align(port_manifest, "lunge", species([make_pair(1, 4)]))
    assert "only the clip's length matters" in alignment.headline


def test_gates(make, species, make_pair):
    species_intel = species(
        [make_pair(1, 4, event_frames=[40.0, 110.0], window_frames=[-5.0, 130.0])]
    )
    alignment = align.align(make(MOVE), "lunge", species_intel)
    gate = next(finding for finding in alignment.findings if finding.code == "GATE_BEYOND_CLIP")
    assert gate.level == "error" and "frames 110, 130 but the clip ends at 100" in gate.message
    assert sorted(marker.frame for marker in alignment.markers if marker.unreachable) == [
        110.0,
        120.0,
        130.0,
    ]
    assert alignment.gates == [-5.0, 40.0, 110.0, 130.0]
    assert alignment.marker_map()[110.0] == "110" and alignment.marker_map()[41.0] == "impact"
    assert not align.align(make(MOVE), "lunge", species_intel, clip_frames=200).errors


def test_entry_events(make, species, make_pair):
    port_manifest, pair = make(MOVE), make_pair(1, 4)
    species_intel = species([pair], events=events(6, [7, 120.0], [8, 120.0], [9, 40.0]))
    alignment = align.align(
        port_manifest, "lunge", species_intel
    )  # the clip is pinned at entry 6 and ends at 100
    late = next(finding for finding in alignment.findings if finding.code == "GATE_BEYOND_CLIP")
    assert late.level == "error"
    assert (
        "animation events spawn attacks 7, 8 at frame 120 but the clip ends at 100" in late.message
    )
    assert "those attacks never spawn" in late.message
    info = next(finding for finding in alignment.findings if finding.code == "EVENT_ATTACKS")
    assert "attacks 7, 8, 9 at frames 40, 120, for whatever clip plays there" in info.message
    gates = {marker.frame: marker for marker in alignment.markers if marker.kind == align.GATE}
    assert (gates[40.0].label, gates[40.0].unreachable) == ("atk9", False)
    assert (gates[120.0].label, gates[120.0].unreachable) == ("atk7,8", True)
    assert alignment.gates == [40.0, 120.0]
    assert not align.align(port_manifest, "lunge", species_intel, clip_frames=200).errors


def test_entry_events_are_keyed_by_the_entry(make, species, make_pair):
    port_manifest, pair = make(MOVE), make_pair(1, 4, event_frames=[40.0])
    elsewhere = species([pair], events=events(5, [7, 120.0]))
    assert "EVENT_ATTACKS" not in codes(align.align(port_manifest, "lunge", elsewhere))
    one = species([pair], events=events(6, [7, 120.0]))
    late = next(
        finding
        for finding in align.align(port_manifest, "lunge", one).findings
        if finding.code == "GATE_BEYOND_CLIP"
    )
    assert "attack 7 at frame 120 but" in late.message
    assert "that attack never spawns" in late.message
    unpinned = align.align_pair(port_manifest, 1, 4, one, clip_frames=100)
    assert "EVENT_ATTACKS" not in codes(unpinned)
    pinned = align.align_pair(port_manifest, 1, 4, one, slot=6, clip_frames=100)
    assert codes(pinned)["GATE_BEYOND_CLIP"] == "error"


def test_entry_events_without_a_handler(make, species, make_pair):
    port_manifest, event_table = make(MOVE), events(6, [7, 120.0])
    inline = species([make_pair(1, 4, handler=None)], events=event_table)
    assert codes(align.align(port_manifest, "lunge", inline))["GATE_BEYOND_CLIP"] == "error"
    unknown = align.align_pair(
        port_manifest, 3, 3, species([], events=event_table), slot=6, clip_frames=100
    )
    assert codes(unknown)["GATE_BEYOND_CLIP"] == "error" and "neither" in unknown.headline


def test_entry_events_the_code_does_not_frame(make, species, make_pair):
    port_manifest, pair = make(MOVE), make_pair(1, 4)
    alignment = align.align(
        port_manifest, "lunge", species([pair], events=events(6, [7, None], [8, 20.0]))
    )
    info = next(finding for finding in alignment.findings if finding.code == "EVENT_ATTACKS")
    assert "attack 8 at frame 20; 1 behind a frame read from data" in info.message
    alignment = align.align(port_manifest, "lunge", species([pair], events=events(6, [7, None])))
    info = next(finding for finding in alignment.findings if finding.code == "EVENT_ATTACKS")
    assert "spawn no attack at a known frame, 1 behind a frame read from data" in info.message
    assert not alignment.errors and not [
        marker for marker in alignment.markers if marker.kind == align.GATE
    ]


def test_events_absent_from_an_old_document(make, species, make_pair):
    alignment = align.align(make(MOVE), "lunge", species([make_pair(1, 4)]))
    assert codes(alignment)["EVENTS_ABSENT"] == "info"
    empty = species([make_pair(1, 4)], events={"present": False, "entries": []})
    assert "EVENTS_ABSENT" not in codes(align.align(make(MOVE), "lunge", empty))


def test_ends_on(make, species, make_pair):
    port_manifest = make(MOVE)
    budget = {"gated": True, "phase0_seeds": [150], "post_hook_owns": False}
    alignment = align.align(
        port_manifest, "lunge", species([make_pair(1, 4, ends_on="budget", budget=budget)])
    )
    ends = next(finding for finding in alignment.findings if finding.code == "ENDS_ON_BUDGET")
    assert (
        ends.level == "warning"
        and "RE-SEEDS the budget in its phase-0 block with 150" in ends.message
    )
    alignment = align.align(port_manifest, "lunge", species([make_pair(1, 4, ends_on="cursor")]))
    assert codes(alignment)["ENDS_ON_CURSOR"] == "warning"


def test_census(make, species, make_pair):
    port_manifest = make(MOVE)
    never = species([make_pair(1, 4, measured={"entered": 0})], census=True)
    assert codes(align.align(port_manifest, "lunge", never))["NEVER_ENTERED"] == "error"
    allowed = make(MOVE.replace('clip = "lunge"\n', 'clip = "lunge"\nallow_unentered = true\n'))
    assert codes(align.align(allowed, "lunge", never))["NEVER_ENTERED"] == "warning"
    absent = codes(align.align(port_manifest, "lunge", species([make_pair(1, 4)])))
    assert absent["UNMEASURED"] == "warning" and "NEVER_ENTERED" not in absent
    used = species(
        [make_pair(1, 4, measured={"entered": 9, "dwell_ticks": 2.0, "move_per_tick": 300.0})],
        census=True,
    )
    finding_codes = codes(align.align(port_manifest, "lunge", used))
    assert finding_codes["DWELL"] == "info" and finding_codes["SHORT_DWELL"] == "warning"


def test_effects(make, species, make_pair):
    port_manifest = make(MOVE)
    species_intel = species([make_pair(1, 4, effects=EFFECTS)])
    rig = align.PortRig(36, driven={37}, vertices={37: 12})
    alignment = align.align(port_manifest, "lunge", species_intel, clip_frames=50, rig=rig)
    finding_codes = codes(alignment)
    assert (
        finding_codes["HOST_EFFECTS"] == "info" and finding_codes["EFFECT_BEYOND_CLIP"] == "warning"
    )
    assert (
        finding_codes["EFFECT_BONE_RANGE"] == "error"
        and finding_codes["EFFECT_BONE_UNDRIVEN"] == "warning"
    )
    assert finding_codes["OUR_EFFECT_BEYOND_CLIP"] == "warning"
    hosts = next(
        finding for finding in alignment.findings if finding.code == "EFFECT_BONES_ARE_THE_HOSTS"
    )
    assert "joint 3, no geometry, NOT ANIMATED" in hosts.message
    kinds = {marker.kind for marker in alignment.markers}
    assert {align.EFFECT, align.OURS, align.IMPACT} <= kinds
    assert (
        codes(align.align(port_manifest, "lunge", species_intel, rig=align.PortRig(30)))[
            "OUR_EFFECT_BONE_RANGE"
        ]
        == "error"
    )


def test_without_intel(make, species):
    port_manifest = make(MOVE)
    alignment = align.align(port_manifest, "lunge")
    assert codes(alignment) == {"INTEL_ABSENT": "warning"} and "em75" in alignment.headline
    alignment = align.align_pair(port_manifest, 3, 3, species([]))
    assert "neither the overlay's jump tables nor the census" in alignment.headline


def test_align_all(make, species, make_pair):
    port_manifest = make(MOVE + '\n[moves.howl]\nclip = "lunge"\n')
    intel = species([make_pair(1, 4, event_frames=[90.0])])
    out = align.align_all(port_manifest, intel, clip_frames={6: 80})
    assert (
        [alignment.move for alignment in out] == ["lunge"] and out[0].frames == 80 and out[0].errors
    )
    assert align.own_moves(port_manifest) == ["howl"]
    assert not align.align_all(port_manifest, intel, moves=["howl"])
    with pytest.raises(KeyError, match="own move"):
        align.align(port_manifest, "howl")
    with pytest.raises(KeyError, match="no move named"):
        align.align(port_manifest, "bite")
    assert "lunge -> (1,4)  clip lunge" in out[0].report()


def test_port_rig():
    rig = align.PortRig(10, driven={1}, vertices={1: 40})
    assert rig.describe(1) == "joint 1, 40 vertices, driven"
    assert rig.describe(12) == "joint 12 does not exist on this rig (10 joints)"
    assert align.PortRig(10).describe(2) == "joint 2, no geometry"


def test_em75_events(em75, make):
    port_manifest = make(MOVE)
    alignment = align.align_pair(port_manifest, 3, 4, em75, slot=41, clip_frames=100)
    late = next(
        finding
        for finding in alignment.findings
        if finding.code == "GATE_BEYOND_CLIP" and "events" in finding.message
    )
    assert "attack 3 at frame 120 but the clip ends at 100" in late.message
    assert [marker.frame for marker in alignment.markers if marker.label.startswith("atk")] == [
        90.0,
        120.0,
    ]
    assert not [
        finding
        for finding in align.align_pair(port_manifest, 3, 4, em75, slot=41, clip_frames=260).errors
    ]
    assert "EVENT_ATTACKS" not in codes(
        align.align_pair(port_manifest, 3, 4, em75, slot=61, clip_frames=100)
    )


def test_em75(em75):
    pair = em75.pair(1, 4)
    assert pair is not None and pair.handler is not None
    timed = [pair for pair in em75 if pair.tested_frames]
    assert len(em75) == 242 and len(timed) > 100
    assert all(effect.frame is not None for effect in em75.framed_effects())
