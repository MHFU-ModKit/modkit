# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from mhfu import addresses
from mhfu.hitzone import HitVolume
from mhfu.memory import Image
from mhfu_port import manifest
from mhfu_port.brain import own, records
from mhfu_port.hit_tables import Brought, levered
from mhfu_port.manifest import Attack, AttackWindow
from mhfu_port.p3hits import Arm, Hit, Hits, Length, Plan, Record, Step, Volume
from mhfu_port.testing import brain_text, manifest_head

TEXT = manifest_head(model=5248, schema=2) + brain_text(23, "base_12", {"7,13": "own"})
HOST_RECORDS, HOST_SETS = 107, 56


def host_attack(index: int, **fields: int) -> SimpleNamespace:
    """The host's record `index`, a plain hit but for `fields`; its id is in the last byte."""
    held = {"kind": 2, "family": 0, "angle": 0, "status": 0, "power": 50, "active": 10}
    raw = bytes(range(100, 123)) + bytes([index])
    return SimpleNamespace(index=index, raw=raw, **held | fields)


def table(records: int = HOST_RECORDS, **fields: dict[str, int]):
    """A host table shaped like em75's, `r<id>` the fields of a record."""
    return SimpleNamespace(
        attacks=[host_attack(index, **fields.get(f"r{index}", {})) for index in range(records)],
        volumes=[None] * HOST_SETS,
    )


def vol(bone: int, shape: str = "sphere", **kwargs) -> Volume:
    base = Volume(bone, 0, shape, 0, 130.0, (0.0, 1.0, 2.0), (0.0, 0.0, 0.0))
    return base._replace(**kwargs)


def donor(*records: Record, sets: tuple[tuple[Volume, ...], ...] = ((vol(5),),)) -> Hits:
    return Hits((Record(0, 0, 0, 0, 0, 0, 0), *records), sets)


def rec(
    record_id: int, power: int = 50, kind: int = 2, length: int = 10, volumes: int = 0
) -> Record:
    return Record(record_id, 0, length, power, kind, 40, volumes)


def manifest_of(extra: str = "") -> manifest.Manifest:
    return manifest.loads(TEXT + extra)


BIND = np.array(
    [[0.0, 0.0, 0.0]] * 8 + [[0.0, 0.0, 0.0], [5.0, 6.0, 7.0]] + [[0.0, 100.0, 0.0]] * 4
)


def made(hits, tbl=None, joint_of=None) -> records.Records:
    return records.Records(hits, tbl or table(), joint_of or {5: 9, 6: 12}, BIND, 0.5)


def boxes(own_records: records.Records, number: int = 0) -> list[HitVolume]:
    """The volumes of the `number`th set the port brings."""
    brought = own_records.brought()
    assert brought is not None
    return [HitVolume(Image(raw, 0)) for raw in brought.sets[number]]


def test_a_record_of_its_own_behind_the_hosts():
    own_records = made(donor(rec(1, power=50, length=24)))
    got = own_records.take(1)
    assert isinstance(got, records.Own) and (got.id, got.set) == (107, 56)
    assert got.family == "hit" and got.joints == (9,)
    assert got.attack == Attack(107, 25, None, 56, 2, 24, "donor 1")
    assert own_records.take(1) is got, "one record, one of its own"
    (volume,) = boxes(own_records)
    assert (volume.bone, volume.radius, volume.capsule) == (9, 130.0, False)
    assert volume.offset == (0.0, 1.0, 2.0)
    brought = own_records.brought()
    assert brought is not None and brought.labels == ("donor 1",)


def test_the_roots_volumes_are_at_the_monsters_place():
    """The port's joint 0 is drawn at the hip, the donor's is not."""
    own_records = made(donor(rec(1), sets=((vol(0), vol(5)),)), joint_of={0: 0, 5: 9})
    own_records.take(1, stands=(3.0, 137.0, -4.0))
    assert [box.offset for box in boxes(own_records)] == [(-3.0, -136.0, 6.0), (0.0, 1.0, 2.0)]


def test_records_on_one_donor_set_share_the_ports():
    recs = (rec(1), rec(2, volumes=1), rec(3))
    own_records = made(donor(*recs, sets=((vol(5),), (vol(6), vol(5)))))
    got = [own_records.take(record.id) for record in recs]
    assert [(one.id, one.set) for one in got if isinstance(one, records.Own)] == [
        (107, 56),
        (108, 57),
        (109, 56),
    ]
    assert [len(boxes(own_records, number)) for number in (0, 1)] == [1, 2]
    brought = own_records.brought()
    assert brought is not None and len(brought.sets) == 2


def test_a_set_holds_64_volumes():
    full, over = (tuple(vol(5) for _ in range(count)) for count in (64, 65))
    own_records = made(donor(rec(1), rec(2, volumes=1), sets=(over, full)))
    assert own_records.take(1) == "65 volumes, a set holds 64"
    got = own_records.take(2)
    assert isinstance(got, records.Own) and (got.id, got.set) == (107, 56), "nothing was kept"


def test_kind_and_power_by_family():
    recs = (
        rec(1, power=0, kind=records.NO_DAMAGE),
        rec(2, power=15, kind=records.WEAK),
        rec(3, power=60, kind=31),
        rec(4, power=1),
    )
    own_records = made(donor(*recs))
    got = [own_records.take(record.id) for record in recs]
    assert [
        (one.family, one.attack.kind, one.attack.power)
        for one in got
        if isinstance(one, records.Own)
    ] == [("roar", records.HOST_NO_DAMAGE, 0), ("weak", 1, 8), ("hit", 2, 30), ("hit", 2, 1)]


def test_active_frames_grow_to_cover_a_move_and_stop_at_a_byte():
    own_records = made(donor(rec(1, length=10)))
    active = []
    for frames in (6, 59, 20, 600):
        got = own_records.take(1, frames)
        assert isinstance(got, records.Own)
        active.append(got.attack.active)
    assert active == [10, 59, 59, records.MAX_ACTIVE]


def test_volumes_land_on_the_ports_joints():
    vols = (
        vol(5),
        vol(6, "capsule", far=(0.0, 0.0, 50.0)),
        vol(5, "capsule2", bone2=6, far=(10.0, 0.0, 0.0), radius=77.0),
        vol(5, "capsule2", bone2=99, far=(10.0, 0.0, 0.0)),
        vol(99),
        vol(5, radius=0.0),
        vol(125),
    )
    own_records = made(donor(rec(1), sets=(vols,)), joint_of={5: 9, 6: 12, 125: 3})
    got = own_records.take(1)
    assert isinstance(got, records.Own) and got.joints == (9, 12, 9, 12, 9)
    ball, cap, across, back, short = boxes(own_records)
    assert (ball.bone, ball.capsule) == (9, False)
    assert (cap.bone, cap.capsule, cap.far) == (12, True, (0.0, 0.0, 50.0))
    assert (across.bone, across.capsule, across.radius) == (9, True, 77.0)
    # from bone 9 at (5, 6, 7) to bone 12 at (0, 100, 0) + far: each to the middle, on its own bone
    assert (across.offset, across.far) == ((0.0, 1.0, 2.0), (2.5, 47.5, -2.5))
    assert (back.bone, back.capsule, back.radius) == (12, True, 77.0)
    assert (back.offset, back.far) == ((10.0, 0.0, 0.0), (7.5, -46.5, 4.5))
    assert not short.capsule, "a second bone off the rig: a sphere"


def test_a_record_that_hurts_nobody_is_the_hosts_it_stands_for():
    tbl = table(r8={"kind": 5})
    own_records = made(donor(rec(1, power=0, length=12), rec(2)), tbl)
    got, hit = own_records.take(1, 0, tbl.attacks[8]), own_records.take(2)
    assert isinstance(got, records.Own) and isinstance(hit, records.Own)
    assert got.attack == Attack(107, 0, None, 56, 5, 12, "donor 1")
    brought = own_records.brought()
    assert brought is not None and brought.records == (
        levered(tbl.attacks[8].raw, got.attack),
        levered(hit.record, hit.attack),
    )


def test_no_volume_on_the_rig_or_no_such_record():
    own_records = made(donor(rec(1), sets=((vol(99),),)))
    assert own_records.take(1) == "none of its volumes lands on the port's rig"
    assert own_records.take(40) == "the donor has no such record"
    assert own_records.brought() is None, "nothing is kept for a refusal"
    nothing = records.Records(None, None, {}, BIND)
    assert nothing.take(1) == "the host has no attack table" and nothing.brought() is None


PLAIN = [0, 10, 25, 2, 0, 0, 0, 0xE0, 40, 1, 56, 0, 0, 0, 0, 1, 5, 0, 0, 0, 0, 0, 0, 0]


@pytest.mark.parametrize(
    ("fields", "packed"),
    [
        ({}, {}),
        ({"element": 0x4040}, {9: 0x41}),
        ({"element": 0x1000}, {9: 0x41}),
        ({"element": 0x0200}, {9: 0x05}),
        ({"element": 0x0004}, {9: 0x05}),
        ({"element": 0x0400}, {9: 0x11}),
        ({"element": 0x0010}, {9: 0x11}),
        ({"element": 0x0020}, {9: 0x21}),
        ({"element": 0x0800}, {9: 0x81}),
        ({"status": 0x1, "amount": 9}, {12: 1, 14: 9}),
        ({"status": 0x2, "amount": 50}, {12: 2, 14: 50}),
        ({"status": 0x10000, "amount": 30}, {12: 2, 14: 30, 17: 0x9E}),
        ({"status": 0x4, "amount": 3}, {12: 4, 14: 3}),
        ({"status": 0x400, "amount": 90}, {13: 4, 14: 90}),
        ({"status": 0x800, "amount": 1}, {13: 0x10, 14: 1}),
        ({"status": 0x800000, "amount": 90}, {13: 0x10, 14: 90}),
        ({"status": 0x80040, "amount": 7}, {}),
        ({"stun": 20, "tag": 30}, {20: 20, 8: 30}),
        ({"flags": 0x10, "angle": 64}, {5: 0x10}),
        ({"flags": 0x60}, {5: 0xC0}),
        ({"angle": 8}, {6: 11}),
        ({"angle": 64}, {6: 90}),
        ({"angle": 192}, {6: 0x100 - 90}),
        ({"angle": 224}, {6: 0x100 - 45}),
        ({"angle": 90}, {6: 127}),
        ({"angle": 91}, {6: 127}),
        ({"angle": 96}, {6: 127}),
        ({"angle": 160}, {6: 0x80}),
        ({"angle": 100}, {5: 0x10}),
        ({"angle": 128}, {5: 0x10}),
    ],
)
def test_a_hit_does_to_a_hunter_what_the_donors_does(fields, packed):
    own_records = made(donor(rec(1)._replace(**fields)))
    own_records.take(1)
    brought = own_records.brought()
    assert brought is not None
    assert [*brought.records[0]] == [packed.get(at, held) for at, held in enumerate(PLAIN)]


def test_a_hit_that_hurts_nobody_and_has_no_hosts():
    own_records = made(donor(rec(1, power=0)._replace(element=0x40)))
    own_records.take(1)
    brought = own_records.brought()
    assert brought is not None
    quiet = {2: 0, 3: 0x1D, 5: 0x10, 8: 10, 11: 1, 15: 0, 16: 0}
    assert [*brought.records[0]] == [quiet.get(at, held) for at, held in enumerate(PLAIN)]


@pytest.mark.parametrize(
    ("fields", "packed"),
    [({"stun": 50}, {20: 50}), ({"status": 0x1, "amount": 20}, {12: 1, 14: 20})],
)
def test_a_hit_without_power_still_stuns_or_leaves_its_status(fields, packed):
    own_records = made(donor(rec(1, power=0, kind=1)._replace(**fields)))
    got, brought = own_records.take(1), own_records.brought()
    assert isinstance(got, records.Own) and got.family == "weak" and brought is not None
    packed = {2: 0, 3: 1} | packed
    assert [*brought.records[0]] == [packed.get(at, held) for at, held in enumerate(PLAIN)]


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"element": 0x40}, ["its thunder leaves no blight"]),
        ({"element": 0x4040}, []),
        ({"element": 0x20}, []),
        ({"status": 0x8000}, ["it lowers no resistance"]),
        ({"status": 0x400000}, ["it lowers no resistance"]),
        ({"angle": 128}, ["it pushes away from the hit, not backward"]),
        ({"angle": 128, "flags": 0x10}, []),
        ({"flags": 0x40}, ["a guard has to face it"]),
        ({"flags": 0x40, "power": 0}, []),
    ],
)
def test_what_mhfu_has_nothing_like(fields, said):
    assert records.lost(rec(1)._replace(**fields)) == said


def test_the_label_names_the_donor_record():
    assert records.labelled_record(records.record_label(26)) == 26
    assert [records.labelled_record(text) for text in ("", "donor", "left claw")] == [None] * 3


def test_family():
    assert records.family(rec(1, power=0, kind=2)) == "roar"
    assert records.family(rec(1, power=9, kind=records.NO_DAMAGE)) == "roar"
    assert records.family(rec(1, power=0, kind=records.NO_DAMAGE)._replace(stun=9)) == "roar"
    assert records.family(rec(1, power=9, kind=1)) == "weak"
    assert records.family(rec(1, power=9, kind=31)) == "hit"


# --- derived through a pair ---


class Stub:
    """A walk and a matcher in one: every donor record in `hosts` matches, the rest do not."""

    def __init__(self, plan: Plan, hits: Hits, hosts: dict[int, int], tbl=None) -> None:
        self.lengths = {61: Length(382.0)}
        self.moveset = SimpleNamespace(pairs={plan.pair: object()})
        self._plan, self.hits, self.hosts = plan, hits, hosts
        self.table = tbl or table()
        self.rig = SimpleNamespace(joint_of={5: 9, 6: 12})
        self.bind = BIND

    def plan(self, pair: object, bearing: int | None = None, carried: int = 0) -> Plan:
        return self._plan

    def dispatched(self, pair: tuple[int, int]) -> tuple[int, int]:
        return pair

    def hand(self, plan: Plan) -> tuple[int, ...]:
        return ()

    def arms(self, pair: object, base: Plan) -> tuple[Arm, ...]:
        return (Arm(((0, 255),), base),)

    def match(self, record: int) -> own.Match:
        host = self.hosts.get(record)
        return own.Match(record, host, 0.5 if host is not None else 0.12, False, 25)

    def attack(self, host: int) -> object:
        return self.table.attacks[host]


def derive(hits: Hits, hosts: dict[int, int], spawns: list[Hit], tbl=None):
    port_manifest = manifest_of("[clips.charge]\nsource = 61\n")
    plan = Plan((7, 13), (Step(61, 4, 0.0, "clip", 191, tuple(spawns), ()),), ((0, 0),), True)
    found: list = []
    stub = Stub(plan, hits, hosts, tbl)
    derivation = own.Derivation(port_manifest, stub, lambda: stub, found.append, [(7, 13)])  # type: ignore[arg-type]
    derivation.run(own.Entry((7, 13)))
    return port_manifest, derivation.finish(), found


def powers(brought: Brought | None) -> list[int]:
    assert brought is not None
    return [record[addresses.ATTACK_RECORD.POWER] for record in brought.records]


def test_a_donor_record_that_hurts_is_the_ports_and_a_match_only_scales_it():
    chilly = rec(1, power=40)._replace(element=0x80)
    hits = donor(chilly, rec(2, power=100), rec(3, power=60, length=40))
    spawns = [Hit(0, 1, 0, 135.0, 165.0), Hit(1, 2, 0, 135.0, 165.0), Hit(0, 3, 0, 140.0, 170.0)]
    port_manifest, brought, found = derive(hits, {1: 7, 2: 8}, spawns)
    assert port_manifest.moves["p3_7_13"].attacks == [
        AttackWindow(107, 135, 165, label="donor 1"),
        AttackWindow(108, 135, 165, label="donor 2"),
        AttackWindow(109, 140, 170, label="donor 3"),
    ]
    assert not port_manifest.attacks and not port_manifest.hitboxes, "the port file's stay its own"
    # host power 50 against donor 40 and 100: ratios 1.25 and 0.5, median 0.875
    assert powers(brought) == [round(power * 0.875) for power in (40, 100, 60)]
    assert brought.records[2][addresses.ATTACK_RECORD.ACTIVE] == 40
    notes = [finding for finding in found if finding.code == "P3_OWN_RECORD"]
    assert [(note.level, note.where) for note in notes] == [("info", "p3_7_13")] * 3
    assert "donor record 1 plays its own volumes (host 25: 0.50)" in notes[0].message
    assert "attack 107 on set 56 (1 volume(s) on joint(s) 9)" in notes[0].message
    assert notes[0].message.endswith("; its ice leaves no blight")
    assert "P3_OWN_ATTACK" not in [finding.code for finding in found]
    manifest.check(port_manifest)


class Two(Stub):
    """A walk over several pairs."""

    def __init__(self, plans: dict, hits: Hits, hosts: dict[int, int]) -> None:
        super().__init__(next(iter(plans.values())), hits, hosts)
        self.plans = plans
        self.moveset = SimpleNamespace(pairs={pair: pair for pair in plans})

    def plan(self, pair: object, bearing: int | None = None, carried: int = 0) -> Plan:
        return self.plans[pair]


def test_the_scale_reads_the_pairs_a_handler_hands_over_to():
    hits = donor(rec(1, power=40), rec(2, power=100), rec(3, power=60, length=40))

    def one(pair: tuple[int, int], next_pair: tuple[int, int], *spawns: Hit) -> Plan:
        return Plan(pair, (Step(61, 4, 0.0, "clip", 191, spawns, ()),), (next_pair,), True)

    plans = {
        (7, 13): one((7, 13), (7, 14), Hit(0, 3, 0, 140.0, 170.0)),
        (7, 14): one((7, 14), (0, 0), Hit(0, 1, 0, 135.0, 165.0), Hit(1, 2, 0, 135.0, 165.0)),
    }
    port_manifest = manifest_of("[clips.charge]\nsource = 61\n")
    stub = Two(plans, hits, {1: 7, 2: 8})
    derivation = own.Derivation(port_manifest, stub, lambda: stub, [].append, [(7, 13)])  # type: ignore[arg-type]
    derivation.run(own.Entry((7, 13)))
    assert port_manifest.moves["p3_7_13"].after == "p3_7_14"
    assert powers(derivation.finish())[0] == round(60 * 0.875), "the ratios are the follow-up's"


def test_the_scale_falls_back_where_nothing_matched():
    _, brought, _ = derive(donor(rec(1, power=100)), {}, [Hit(0, 1, 0, 10.0, 20.0)])
    assert powers(brought) == [round(100 * records.POWER_SCALE)]


def test_a_record_that_hurts_nobody_plays_its_match_if_that_is_the_same():
    hits, spawns = donor(rec(1, power=0)), [Hit(0, 1, 0, 10.0, 20.0)]
    with patch.object(own, "WHOLE", 0.5):
        port_manifest, brought, found = derive(hits, {1: 8}, spawns)
    assert port_manifest.moves["p3_7_13"].attacks == [AttackWindow(8, 10, 20, label="donor 1")]
    assert brought is None and not found
    port_manifest, brought, _ = derive(hits, {1: 8}, spawns)
    assert port_manifest.moves["p3_7_13"].attacks == [AttackWindow(107, 10, 20, label="donor 1")]
    assert brought is not None
    lever = Attack(107, 0, None, 56, 2, 10)
    assert brought.records == (levered(table().attacks[8].raw, lever),), "the match's bytes"


OFF_THE_RIG = ((vol(99),),)


def test_a_record_off_the_rig_falls_back_on_the_match_with_a_warning():
    hits = donor(rec(1), sets=OFF_THE_RIG)
    port_manifest, brought, found = derive(hits, {1: 7}, [Hit(0, 1, 0, 10.0, 20.0)])
    assert port_manifest.moves["p3_7_13"].attacks == [AttackWindow(7, 10, 20, label="donor 1")]
    (warning,) = [finding for finding in found if finding.code == "P3_OWN_ATTACK"]
    assert warning.level == "warning" and warning.message.endswith("on host record 7")
    assert brought is None


def test_a_record_off_the_rig_without_a_match_is_left_out():
    spawns = [Hit(0, 1, 0, 10.0, 20.0), Hit(1, 9, 0, 10.0, 20.0)]
    port_manifest, _, found = derive(donor(rec(1), sets=OFF_THE_RIG), {}, spawns)
    assert port_manifest.moves["p3_7_13"].attacks == []
    warnings = [finding for finding in found if finding.code == "P3_OWN_ATTACK"]
    assert (
        len(warnings) == 2
        and "none of its volumes lands" in warnings[0].message
        and "record 9" in warnings[1].message
    )
    assert not [finding for finding in found if finding.code == "P3_OWN_RECORD"]


def test_a_node_held_past_its_record_widens_it_and_the_window_is_not_cut():
    _, brought, found = derive(donor(rec(1, length=10)), {}, [Hit(0, 1, 0, 85.0, 144.0)])
    assert brought is not None
    assert brought.records[0][addresses.ATTACK_RECORD.ACTIVE] == 59
    assert "P3_OWN_ACTIVE" not in [finding.code for finding in found]
