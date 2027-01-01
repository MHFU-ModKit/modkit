# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober

from dataclasses import replace

import pytest
from mhfu.hitbox import MAX_SET
from mhfu_port import behaviour, hit_tables, manifest, moves
from mhfu_port.layout import Layout
from mhfu_port.manifest import SEAM_RULES
from mhfu_port.testing import manifest_head
from mhfu_studio.monster import validate

CLIP = "\n[clips.c]\nslot = 61\nframes = 382\nloop = false\n"
MOVE = '\n[moves.m]\nmain = {}\nsub = {}\nclip = "c"\n'
NEXT = {"to": [[0, 3]], "guards": ["phase==3", "budget spent"]}
ATTACKS = {
    "present": True,
    "join": "inferred",
    "tables": [
        {
            "handle": "0x1",
            "records": "0x2",
            "volume_table": "0x3",
            "primary": True,
            "sets": [
                {"index": 0, "va": "0x4", "spheres": [{"bone": 1, "radius": 1.0}]},
                {"index": 1, "va": "0x5", "rigged": False, "spheres": [{"bone": 127, "radius": 1}]},
            ],
            "attacks": [{"id": 1, "power": 9, "volume": 0, "raw": "01" * 24}],
        }
    ],
}


def found(findings, code=None):
    return (
        {finding.code: finding for finding in findings}
        if code is None
        else {finding.code: finding for finding in findings}[code]
    )


def test_no_evidence(make):
    out = found(validate.validate(make(CLIP + MOVE.format(2, 8))))
    assert out["PAC_ABSENT"].level == "warning" and out["INTEL_ABSENT"].level == "warning"
    assert validate.validate(make()) == []
    assert validate.report([]) == "OK: no findings."


def test_census(make, species, make_pair):
    port_manifest = make(CLIP + MOVE.format(4, 15))
    never = species([make_pair(4, 15, measured={"entered": 0})], census=True)
    finding = found(validate.validate(port_manifest, intel=never), "MOVE_PAIR_NEVER_ENTERED")
    assert (
        finding.level == "error" and finding.where == "moves.m" and finding.target == ("moves", "m")
    )
    allowed = make(CLIP + MOVE.format(4, 15) + "allow_unentered = true\n")
    assert (
        found(validate.validate(allowed, intel=never), "MOVE_PAIR_NEVER_ENTERED").level == "warning"
    )
    blind = found(validate.validate(port_manifest, intel=species([make_pair(4, 15)])))
    assert "MOVE_PAIR_NEVER_ENTERED" not in blind
    assert blind["INTEL_ABSENT"].level == "info", "no census is everyone's, not a problem"
    short = species([make_pair(4, 15, measured={"entered": 3, "dwell_ticks": 1.0})], census=True)
    assert "MOVE_PAIR_SHORT_DWELL" in found(validate.validate(port_manifest, intel=short))
    unseen = found(validate.validate(make(CLIP + MOVE.format(1, 1)), intel=short))
    assert unseen["MOVE_PAIR_NO_HANDLER"].level == "error"
    assert (
        found(validate.validate(make(CLIP + MOVE.format(4, 1)), intel=short))[
            "MOVE_PAIR_UNOBSERVED"
        ].level
        == "warning"
    )


def test_wrong_species(make, species, make_pair):
    intel = species([make_pair(2, 8)], host_species=76)
    assert set(found(validate.validate(make(CLIP + MOVE.format(2, 8)), intel=intel))) == {
        "INTEL_WRONG_SPECIES",
        "PAC_ABSENT",
    }


def test_chain(make, species, make_pair):
    port_manifest = make(CLIP + MOVE.format(1, 4))
    intel = species([make_pair(1, 4, next=[NEXT]), make_pair(0, 3)])
    out = found(validate.validate(port_manifest, intel=intel))
    assert {"MOVE_PAIR_PARKS", "MOVE_BUDGET_ROOT_MOTION"} <= set(out)
    parks = species([make_pair(1, 4, next=[])])
    assert (
        "never ends by itself"
        in found(validate.validate(port_manifest, intel=parks), "MOVE_PAIR_PARKS").message
    )
    chained = make(
        CLIP + MOVE.format(1, 4) + "\n[moves.stop]\nmain = 0\nsub = 6\nanim = 3\n"
        '\n[behaviour.blocks.b1]\nkind = "played_for"\nat = [0.0, 0.0]\nframes = 30\n'
        'play = ["stop"]\n'
        '\n[behaviour.moves.m]\nat = [0.0, 0.0]\nduring = ["b1"]\n'
    )
    out = found(validate.validate(chained, intel=intel))
    assert "MOVE_BUDGET_ROOT_MOTION" not in out
    budget = {"gated": True, "phase0_seeds": [60], "post_hook_owns": False}
    intel = species([make_pair(1, 4, ends_on="budget", budget=budget)])
    assert (
        "[60]"
        in found(validate.validate(port_manifest, intel=intel), "MOVE_PAIR_BUDGET_GATED").message
    )


def test_pac(make, synthetic_pac):
    port_manifest = make(
        '\n[clips.idle]\nslot = 1\nframes = 10\nloop = true\nlabel = "x"\n'
        "\n[clips.head]\nslot = 2\nframes = 7\n"
        "\n[clips.gone]\nslot = 9\n"
        "\n[[hurtbox]]\nbone = 3\nradius = 0.0\npart = 1\n"
        "\n[[hurtbox]]\nbone = 125\nradius = 0.0\npart = 1\n"
        '\n[[effect]]\nmove = "m"\nframe = 1\nid = 2\nbone = 5\n'
        "\n[moves.m]\nmain = 0\nsub = 1\nanim = 1\n"
    )
    out = validate.validate(port_manifest, synthetic_pac)
    code_places = {(finding.code, finding.where) for finding in out}
    assert ("CLIP_SLOT_MISSING", "clips.gone") in code_places
    assert ("CLIP_FRAMES_MISMATCH", "clips.head") in code_places and (
        "LABEL_UNKEYED",
        "clips.idle",
    ) in code_places
    assert ("HURTBOX_BONE_RANGE", "hurtbox[0]") in code_places and (
        "HURTBOX_RADIUS",
        "hurtbox[0]",
    ) in code_places
    assert not any(where == "hurtbox[1]" for _, where in code_places), "a marker is not a joint"
    assert ("EFFECT_BONE_RANGE", "effect[0]") in code_places
    fires = make(
        "\n[moves.m]\nanim = 1\n[[moves.m.projectile]]\nframe = 1\nbone = 5\n"
        "[[moves.m.projectile]]\nframe = 1\nbone = 2\n"
    )
    bones = [
        finding.where
        for finding in validate.validate(fires, synthetic_pac)
        if finding.code == "LAUNCH_BONE_RANGE"
    ]
    assert bones == ["moves.m.projectile[0]"]
    assert validate.bone_count(synthetic_pac) == 3
    with pytest.raises(ValueError):
        validate.bone_count(b"\0" * 64)


def test_named_clips(make, synthetic_pac):
    """A clip named without a slot is checked in the anim the layout gives it, skipped without
    a layout, and missing where the layout leaves it out."""
    port_manifest = make("\n[clips.walk]\nsource = 205\nframes = 10\n[clips.out]\nsource = 206\n")
    code_places = {
        (finding.code, finding.where)
        for finding in validate.validate(port_manifest, synthetic_pac, placed=Layout({1: 205}))
    }
    assert ("CLIP_SLOT_MISSING", "clips.out") in code_places and not any(
        where == "clips.walk" for _, where in code_places
    )
    code_places = {
        (finding.code, finding.where)
        for finding in validate.validate(port_manifest, synthetic_pac, placed=Layout({2: 205}))
    }
    assert ("CLIP_FRAMES_MISMATCH", "clips.walk") in code_places
    assert not any(
        widget.startswith("clips.")
        for _, widget in {
            (finding.code, finding.where)
            for finding in validate.validate(port_manifest, synthetic_pac)
        }
    )


def test_filler(make, synthetic_pac, monkeypatch):
    monkeypatch.setattr(
        validate.clips, "pac_clip_table", lambda pac: {1: (10, True), 5: (10, True)}
    )
    out = found(validate.validate(make("\n[clips.f]\nslot = 5\n"), synthetic_pac))
    assert out["CLIP_IS_FILLER"].level == "warning"
    assert "CLIP_IS_FILLER" not in found(
        validate.validate(make("\n[clips.f]\nslot = 1\n"), synthetic_pac)
    )


def test_settings():
    port_manifest = manifest.loads(
        "[port]\nname = 't'\nhost_species = 75\npac = 't.bin'\n[source]\nmodel = 5248\ngeo = 9\n"
    )
    out = found(validate.validate(port_manifest))
    assert "SOURCE_FILES_UNEXPECTED" in out


def test_parts(make, species):
    port_manifest = make(
        "\n[parts.head]\nindex = 1\n\n[parts.skull]\nindex = 1\n"
        "\n[[hurtbox]]\nbone = 1\nradius = 9.0\n"
        '\n[[hurtbox]]\nbone = 1\nradius = 9.0\npart = 4\nshape = "capsule"\n'
        '\n[[hitzone]]\nstate = "a"\nrows = ' + str([[0] * 10] * 7) + "\n"
        '\n[[hitzone]]\nstate = "a"\nrows = ' + str([[1] * 10] * 7) + "\n"
    )
    parts = {
        "present": True,
        "active_set": "0x1",
        "sets": [{"va": "0x1", "kind": "hurtbox", "spheres": [{"bone": 1, "radius": 1}]}],
        "grid": {"present": True, "states": [{"va": "0x2", "rows": [[0] * 10] * 7}]},
    }
    out = found(validate.validate(port_manifest, intel=species([], parts=parts)))
    for code, level in (
        ("PART_INDEX_DUPLICATE", "error"),
        ("HURTBOX_NO_PART", "warning"),
        ("HURTBOX_PART_UNNAMED", "warning"),
        ("HURTBOX_CAPSULE_NO_END", "error"),
        ("HITZONE_ALL_ZERO", "warning"),
        ("HITZONE_STATE_DUPLICATE", "error"),
        ("HITZONE_STATE_COUNT", "warning"),
    ):
        assert out[code].level == level, code
    assert "HITZONE_SHARED" not in out, "said where the grid is edited, not as a finding"
    assert out["PART_INDEX_DUPLICATE"].target == ("part", 1)
    assert out["HURTBOX_PART_UNNAMED"].focus == validate.PART_NAME
    assert all(finding.focus or finding.fix for finding in out.values())
    unnamed = make(
        "\n[[hurtbox]]\nbone = 1\nradius = 9.0\n\n[[hurtbox]]\nbone = 1\nradius = 2\npart = 3\n"
    )
    finding = found(validate.validate(unnamed), "PARTS_UNNAMED")
    assert finding.target == ("part", 3) and finding.focus == validate.PART_NAME
    head = found(validate.validate(make("\n[[hurtbox]]\nbone = 1\nradius = 9.0\npart = 0\n")))
    assert head["PARTS_UNNAMED"].target == ("part", 0), "part 0 is the head, a part"
    assert head["PARTS_UNNAMED"].focus == validate.PART_NAME
    partless = found(validate.validate(make("\n[[hurtbox]]\nbone = 1\nradius = 9.0\n")))
    assert partless["PARTS_UNNAMED"].target == ("hurtbox", 0)
    assert partless["PARTS_UNNAMED"].focus == validate.HURT_PART
    named = make("\n[parts.head]\nindex = 0\n\n[[hurtbox]]\nbone = 1\nradius = 9.0\npart = 0\n")
    assert not any(
        finding.code.startswith(("PARTS_", "HURTBOX_")) for finding in validate.validate(named)
    )


@pytest.mark.parametrize("count", [MAX_SET, MAX_SET + 1])
def test_a_set_holds_what_the_engine_walks(make, species, count):
    hurt = make("\n[[hurtbox]]\nbone = 1\nradius = 9.0\n" * count)
    over = [found for found in validate.validate(hurt) if found.code == "HURTBOX_OVER_CAPACITY"]
    assert [(found.level, found.target) for found in over] == [("error", ("hurtbox", MAX_SET))][
        : count - MAX_SET
    ]
    hit = make("\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 0\n" * count)
    out = found(validate.validate(hit, intel=species([], attacks=ATTACKS)))
    assert ("HITBOX_OVER_CAPACITY" in out) == (count > MAX_SET)


def test_attacks(make, species):
    port_manifest = make(
        "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 0\n"
        '\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 0\nshape = "capsule"\n'
        "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 1\n"
        "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 7\n"
        "\n[[attack]]\nid = 1\n\n[[attack]]\nid = 50\nvolume = 9\n"
        + "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 0\n"
        * MAX_SET
    )
    out = found(validate.validate(port_manifest, intel=species([], attacks=ATTACKS)))
    for code in (
        "HITBOX_CAPSULE_NO_END",
        "ATTACK_EMPTY",
        "HITBOX_SET_UNKNOWN",
        "HITBOX_OVER_CAPACITY",
        "HITBOX_SET_UNRIGGED",
        "HITBOX_SET_UNUSED",
        "ATTACK_RECORD_UNKNOWN",
        "ATTACK_VOLUME_UNKNOWN",
        "ATTACK_JOIN_INFERRED",
    ):
        assert code in out, code
    assert "HITBOX_SHARED" not in out, "said where hitboxes are edited, not as a finding"
    assert out["HITBOX_OVER_CAPACITY"].target == ("set", 0)
    assert out["HITBOX_OVER_CAPACITY"].focus == validate.HIT_GROUP
    assert out["ATTACK_JOIN_INFERRED"].level == out["HITBOX_SET_UNRIGGED"].level == "info"
    assert all(finding.focus or finding.fix for finding in out.values())
    pointed = make(
        "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 1\n\n[[attack]]\nid = 1\nvolume = 1\n"
    )
    assert "HITBOX_SET_UNUSED" not in found(
        validate.validate(pointed, intel=species([], attacks=ATTACKS))
    )
    assert "HITBOX_UNCHECKED" in found(validate.validate(port_manifest))
    assert not [
        finding
        for finding in validate.validate(make())
        if finding.code.startswith(("HITBOX", "ATTACK"))
    ]


@pytest.mark.parametrize("name", ["zinogre", "brute_tigrex"])
def test_ports(name, ports, built, em75):
    port_manifest = manifest.load(ports / f"{name}.toml")
    out = validate.validate(port_manifest, built(name), em75)
    assert not [finding for finding in out if finding.level == "error"], [
        str(finding) for finding in out
    ]


OWN = (
    '\n[clips.walk]\nslot = 1\n\n[moves.o]\nclip = "walk"\n'
    "[[moves.o.attack]]\nid = 1\nframe = 2\nend = 30\n"
    "[[moves.o.attack]]\nid = 7\nframe = 10\n"
)


def test_own_moves(make, species, synthetic_pac):
    """The moves module's own refusals, all of them, and the studio's past-the-clip warning."""
    intel = species([], attacks=ATTACKS)
    out = [
        finding
        for finding in validate.validate(make(OWN), synthetic_pac, intel)
        if finding.code[:4] == "OWN_"
    ]
    assert [(finding.code, finding.level, finding.where) for finding in out] == [
        ("OWN_MOVE_REFUSED", "error", "moves.o.attack[0]"),
        ("OWN_MOVE_REFUSED", "error", "moves.o.attack[1]"),
        ("OWN_MOVE_REFUSED", "error", "moves.o.attack[1]"),
        ("OWN_WINDOW_PAST_CLIP", "warning", "moves.o"),
    ], [str(finding) for finding in out]
    assert all(
        finding.target == ("moves", "o") and finding.focus == validate.MOVE_WINDOWS
        for finding in out
    )
    listed = moves.problems(make(OWN), Layout({1: 1}, frames={1: 10}), set())
    assert [finding.message for finding in out[:3]] == [problem.text for problem in listed]
    unchecked = validate.validate(make(OWN), synthetic_pac)
    assert found(unchecked, "OWN_ATTACKS_UNCHECKED").level == "warning"
    finding = found(unchecked, "OWN_MOVE_REFUSED")
    assert finding.where == "moves.o.attack[1]" and "past the clip's 10" in finding.message


def test_attack_ids_of_a_port_that_brings_records_are_the_builds(make, species, synthetic_pac):
    port_manifest = make(OWN)
    port_manifest.source.game = "frontier"
    out = validate.validate(port_manifest, synthetic_pac, species([], attacks=ATTACKS))
    assert found(out, "OWN_ATTACKS_BROUGHT").level == "info"
    assert not [
        finding for finding in out if "attack record" in finding.message and finding.level != "info"
    ]


def test_a_brought_records_id_is_known(make, species, synthetic_pac):
    intel, port_manifest = species([], attacks=ATTACKS), make(OWN)
    first = hit_tables.host(intel).attacks.record_count
    port_manifest.moves["o"].attacks = [manifest.AttackWindow(first, 1, 2)]
    for records, unknown in ((0, 1), (1, 0)):
        brought = hit_tables.Brought((bytes(24),) * records)
        out = validate.validate(port_manifest, synthetic_pac, intel, None, brought)
        refused = [one for one in out if one.where == "moves.o.attack[0]"]
        assert len(refused) == unknown, [str(one) for one in refused]


GRID = [[1] * 10] * 7
PARTS = {
    "present": True,
    "active_set": "0x1",
    "sets": [{"va": "0x1", "kind": "hurtbox", "spheres": [{"bone": 1, "radius": 1}]}],
}


def refusals(findings):
    return [(finding.code, finding.target) for finding in findings if finding.level == "error"]


def test_every_hit_table_refusal_is_shown(make, species):
    port_manifest = make(
        "\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 7\n"
        "\n[[attack]]\nid = 50\nvolume = 9\n"
        + "\n[[hurtbox]]\nbone = 1\nradius = 1.0\npart = 0\n" * (MAX_SET + 1)
        + '\n[[hitzone]]\nstate = "a"\nrows = '
        + str(GRID)
    )
    intel = species([], attacks=ATTACKS, parts=PARTS)
    assert refusals(validate.validate(port_manifest, intel=intel)) == [
        ("HITZONE_GRID_UNKNOWN", None),
        ("HURTBOX_OVER_CAPACITY", ("hurtbox", MAX_SET)),
        ("HITBOX_SET_UNKNOWN", ("set", 7)),
        ("ATTACK_RECORD_UNKNOWN", ("attack", 0)),
        ("ATTACK_VOLUME_UNKNOWN", ("attack", 0)),
    ]
    assert refusals(validate.validate(port_manifest)) == [
        ("HURTBOX_OVER_CAPACITY", ("hurtbox", MAX_SET))
    ], "data nobody read is not judged"


def test_a_host_with_no_walked_set_is_shown(make, species):
    hurt = make("\n[[hurtbox]]\nbone = 1\nradius = 9.0\npart = 0\n")
    walked = species([], parts={"present": True, "sets": PARTS["sets"]})
    assert refusals(validate.validate(hurt, intel=walked)) == [("HURTBOX_SET_UNKNOWN", None)]


def test_a_move_the_pac_cannot_draw_is_refused(make, synthetic_pac):
    fires = make("\n[moves.o]\nanim = 1\n[[moves.o.projectile]]\nframe = 1\nbone = 1\nkind = 2\n")
    finding = found(
        validate.validate(fires, synthetic_pac, placed=Layout({1: 1})), "OWN_MOVE_REFUSED"
    )
    assert finding.where == "moves.o.projectile[0]" and "effect model" in finding.message


def test_more_signals_than_the_board_holds(make):
    count = behaviour.BOARD_SIGNALS + 1
    blocks = "".join(
        f'\n[behaviour.blocks.b{index}]\nkind = "on_signal"\nat = [0.0, {index}.0]\n'
        f'name = "s{index}"\nplay = ["o"]\n'
        for index in range(count)
    )
    finding = found(
        validate.validate(make(OWN + blocks), placed=Layout({1: 1})), "BEHAVIOUR_OVER_CAP"
    )
    assert f"{count} signals" in finding.message


def flinch(number: int, move: str) -> str:
    start_frame = number * 60.0
    return (
        f'\n[behaviour.blocks.b{number}]\nkind = "on_flinch"\nat = [0.0, {start_frame}]\nplay = '
        f'["{move}"]\n'
    )


def test_own_rules_refused(make):
    two = "\n[moves.p]\nanim = 1\ncarrier = [0, 1]\n"
    port_manifest = make(OWN + two + flinch(1, "o") + flinch(2, "p"))
    finding = found(validate.validate(port_manifest, placed=Layout({1: 1})), "OWN_MOVE_REFUSED")
    assert (finding.where, finding.focus, finding.target) == (
        "rule",
        validate.BEHAVIOUR,
        ("behaviour", ""),
    )
    assert "carriers" in finding.message


def test_a_refused_path_is_a_finding(make):
    two = (
        '\n[behaviour.blocks.b1]\nkind = "on_noticed"\nat = [0.0, 0.0]\nnext = ["b2"]\n'
        '\n[behaviour.blocks.b2]\nkind = "cooldown"\nat = [0.0, 0.0]\nframes = 5\nnext = ["b3"]\n'
        '\n[behaviour.blocks.b3]\nkind = "cooldown"\nat = [0.0, 0.0]\nframes = 9\nplay = ["o"]\n'
    )
    finding = found(
        validate.validate(make(OWN + two), placed=Layout({1: 1})), "BEHAVIOUR_PATH_REFUSED"
    )
    assert (finding.level, finding.where) == ("error", "behaviour blocks b1, b2, b3")
    assert (finding.target, finding.focus) == (
        ("block", "b1"),
        validate.BEHAVIOUR,
    ) and "two" in finding.message
    assert "OWN_MOVE_REFUSED" not in found(
        validate.validate(make(OWN + two), placed=Layout({1: 1}))
    )


def test_more_paths_than_the_seam_holds(make):
    blocks = "".join(
        flinch(index, "o").replace("on_flinch", "on_noticed") for index in range(SEAM_RULES + 2)
    )
    port_manifest = make(OWN + blocks)
    assert len(port_manifest.behaviour.blocks) > SEAM_RULES
    finding = found(validate.validate(port_manifest, placed=Layout({1: 1})), "BEHAVIOUR_OVER_CAP")
    assert finding.level == "error" and f"the seam holds {SEAM_RULES}" in finding.message


def test_the_zinogre_graph_passes(ports):
    port_manifest = manifest.load(ports / "zinogre.toml")
    assert not [
        finding
        for finding in validate.validate(port_manifest)
        if finding.code.startswith("BEHAVIOUR")
    ]


def test_the_hub_shows_no_move(make, species, make_pair):
    """em75's hub (0,2) plays anim 51."""
    intel = species([make_pair(0, 2, a1=[51])])
    body = '\n[clips.spin]\nsource = 203\n\n[moves.o]\nclip = "spin"\n'
    finding = found(
        validate.validate(make(body), intel=intel, placed=Layout({51: 203})), "HUB_PLAYS_A_MOVE"
    )
    assert (finding.level, finding.where) == ("warning", "moves.o") and "anim 51" in finding.message
    pinned = "\n[clips.rest]\nslot = 51\n"
    for port_manifest, entries in (
        (make(body), {51: 1, 64: 203}),
        (make(body + pinned), {51: 203}),
        (make("\n[clips.spin]\nsource = 203\n"), {51: 203}),
    ):
        out = found(validate.validate(port_manifest, intel=intel, placed=Layout(entries)))
        assert "HUB_PLAYS_A_MOVE" not in out


def test_own_move_in_no_anim(make, synthetic_pac):
    port_manifest = make('\n[clips.gone]\nslot = 9\n\n[moves.o]\nclip = "gone"\n')
    finding = found(
        validate.validate(port_manifest, synthetic_pac, placed=Layout({1: 1})), "OWN_MOVE_REFUSED"
    )
    assert (
        finding.level == "error"
        and finding.focus == validate.MOVE_CLIP
        and "no executor entry" in finding.message
    )
    named = make('\n[clips.gone]\nsource = 9\n\n[moves.o]\nclip = "gone"\n')
    assert "OWN_MOVE_REFUSED" not in found(validate.validate(named)), "no layout: not known"


def test_a_mesh_on_a_kind_of_the_games_points_to_a_named_kind():
    port_manifest = manifest.loads(manifest_head(name="t") + CLIP + MOVE.format(0, 1))
    shot = manifest.Projectile(frame=1, bone=1, kind=3, mesh="rock")
    port_manifest.moves["m"].projectiles = [shot]
    (found,) = [
        found for found in validate.validate(port_manifest) if found.code == "PROJECTILE_KIND_MESH"
    ]
    assert found.level == "warning" and "projectile_kinds" in found.message
    port_manifest.moves["m"].projectiles = [replace(shot, mesh=None)]
    assert not [
        found for found in validate.validate(port_manifest) if found.code == "PROJECTILE_KIND_MESH"
    ]
