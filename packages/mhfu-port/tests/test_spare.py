# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from mhfu.hitzone import STRIDE
from mhfu_port import manifest
from mhfu_port.brain import own, spare
from mhfu_port.manifest import AttackWindow
from mhfu_port.p3hits import Arm, Hit, Hits, Length, Plan, Record, Step, Volume
from mhfu_port.testing import brain_text, manifest_head

TEXT = manifest_head(model=5248, schema=2) + brain_text(23, "base_12", {"7,13": "own"})
RECORDS = 107
ROAR_KIND, WEAK_KIND = 29, 1


def host_attack(index: int, kinds: dict[int, int], sets: int) -> SimpleNamespace:
    """em75's record `index`: the species' own 1..32 on sets 0..17, the others on 18..55."""
    own_set = index % 18 if index < 33 else 18 + (index - 34) % (sets - 18)
    return SimpleNamespace(
        kind=kinds.get(index, 2),
        family=0x10 if kinds.get(index) == ROAR_KIND else 0,
        angle=0,
        half_0c=4096 if index == 38 else 0,
        tag=index % 2,
        element=0,
        value_14=0,
        index=index,
        volume_set=own_set,
        power=50,
        unknown_01=10,
    )


def table(sizes: dict[int, int] | None = None, records: int = RECORDS, **kinds: int):
    """A host table shaped like em75's: `sizes` the record count of a set (default 2), `kinds`
    the kind of records named `r<id>`."""
    sets = 56
    sized = {index: 2 for index in range(sets)} | (sizes or {})
    by_id = {int(name[1:]): kind for name, kind in kinds.items()}
    return SimpleNamespace(
        attacks=[host_attack(index, by_id, sets) for index in range(records)],
        volumes=[
            SimpleNamespace(
                address=sum(sized[before] + 1 for before in range(index)) * STRIDE,
                volumes=[object()] * sized[index],
            )
            for index in range(sets)
        ],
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


def spares(port_manifest, hits, tbl=None, joint_of=None, scale=0.5) -> spare.Spares:
    return spare.Spares(port_manifest, hits, tbl or table(), joint_of or {5: 9, 6: 12}, BIND, scale)


def test_a_spare_takes_the_first_plain_record_and_a_fitting_set():
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, donor(rec(1, power=50, length=24)))
    got = spare_pool.take(1)
    assert isinstance(got, spare.Spare) and got.id == 34
    assert got.set == 18 and got.family == "hit" and got.joints == (9,)
    (attack,) = port_manifest.attacks
    assert (attack.id, attack.power, attack.kind, attack.active, attack.volume) == (
        34,
        25,
        2,
        24,
        18,
    )
    (hitbox,) = port_manifest.hitboxes
    assert (hitbox.bone, hitbox.radius, hitbox.set, hitbox.shape, hitbox.offset, hitbox.far) == (
        9,
        130.0,
        18,
        "sphere",
        [0.0, 1.0, 2.0],
        None,
    )
    manifest.check(port_manifest)
    assert spare_pool.take(1) is got and len(port_manifest.attacks) == 1, "one record, one spare"


def test_the_roots_volumes_are_at_the_monsters_place():
    """The port's joint 0 is drawn at the hip, the donor's is not."""
    port_manifest = manifest_of()
    hits = donor(rec(1), sets=((vol(0), vol(5)),))
    spares(port_manifest, hits, joint_of={0: 0, 5: 9}).take(1, stands=(3.0, 137.0, -4.0))
    assert [hitbox.offset for hitbox in port_manifest.hitboxes] == [
        [-3.0, -136.0, 6.0],
        [0.0, 1.0, 2.0],
    ]


def test_the_set_is_the_smallest_that_holds_the_volumes():
    port_manifest = manifest_of()
    three = (vol(5), vol(6), vol(5, offset=(9.0, 9.0, 9.0)))
    hits = donor(rec(1), rec(2, volumes=1), sets=((vol(5),), three))
    spare_pool = spares(port_manifest, hits, table({19: 3, 20: 3, 21: 7, 24: 10}))
    one, two = spare_pool.take(1), spare_pool.take(2)
    assert isinstance(one, spare.Spare) and isinstance(two, spare.Spare)
    assert (one.set, two.set) == (18, 19), "2 holds one volume; the first of size 3 holds three"
    assert [hitbox.set for hitbox in port_manifest.hitboxes] == [18, 19, 19, 19]


def test_records_on_one_donor_set_share_the_host_set():
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, donor(rec(1), rec(2)))
    one, two = spare_pool.take(1), spare_pool.take(2)
    assert isinstance(one, spare.Spare) and isinstance(two, spare.Spare)
    assert one.set == two.set and one.id != two.id and len(port_manifest.hitboxes) == 1


def test_a_donor_set_too_big_for_one_free_set_runs_on_over_the_next():
    hits = donor(rec(1), rec(2, volumes=1), sets=(tuple(vol(5) for _ in range(4)), (vol(5),)))
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, hits, table({20: 1}))
    one, two = spare_pool.take(1), spare_pool.take(2)
    assert isinstance(one, spare.Spare) and isinstance(two, spare.Spare)
    assert (one.set, one.volumes) == (19, 4), "2 + 1 and the sentinel between them"
    assert {hitbox.set for hitbox in port_manifest.hitboxes[:4]} == {19}
    assert two.set == 18, "20 is gone too"


def test_a_donor_set_too_big_for_all_free_sets():
    hits = donor(rec(1), sets=(tuple(vol(5) for _ in range(4)),))
    apart = "[[hitbox]]\nbone = 1\nradius = 1.0\nset = {}\n"
    every_other = manifest_of("".join(apart.format(index) for index in range(19, 56, 2)))
    got = spares(every_other, hits, table(dict.fromkeys(range(18, 56), 3))).take(1)
    assert got == "4 volume(s), no free sets hold them"


def test_authored_and_chosen_ids_and_sets_are_skipped():
    port_manifest = manifest_of(
        "[[attack]]\nid = 34\npower = 1\n[[hitbox]]\nbone = 1\nradius = 1.0\nset = 18\n"
        "[brain.attacks]\n'7' = 35\n"
    )
    got = spares(port_manifest, donor(rec(1))).take(1)
    assert isinstance(got, spare.Spare) and (got.id, got.set) == (36, 19)


def test_the_ruled_ids_are_never_handed_out():
    recs = [rec(record_id) for record_id in range(1, 70)]
    spare_pool = spares(manifest_of(), donor(*recs))
    got = [spare_pool.take(record.id) for record in recs]
    ids = [taken.id for taken in got if isinstance(taken, spare.Spare)]
    assert len(ids) == len(set(ids)) == 68, "34..106 but 70 and the four ruled ids"
    assert not set(ids) & {*spare.RULED[75], 33, 70}
    assert (min(ids), max(ids)) == (34, 106)
    assert got[-1] == "the host's table has no spare record"


def test_none_left():
    spare_pool = spares(manifest_of(), donor(rec(1), rec(2)), table(records=36))
    assert isinstance(spare_pool.take(1), spare.Spare) and isinstance(
        spare_pool.take(2), spare.Spare
    )
    none = spares(manifest_of(), donor(rec(1)), table(records=34))
    assert none.take(1) == "the host's table has no spare record"


def test_kind_by_family_and_the_record_that_has_it():
    port_manifest = manifest_of()
    hits = donor(
        rec(1, power=0, kind=spare.NO_DAMAGE, length=10),
        rec(2, power=15, kind=spare.WEAK),
        rec(3, power=60, kind=31),
        sets=((vol(5),),),
    )
    spare_pool = spares(port_manifest, hits, table(r44=ROAR_KIND, r45=WEAK_KIND, r46=WEAK_KIND))
    roar, weak, hit = spare_pool.take(1), spare_pool.take(2), spare_pool.take(3)
    assert isinstance(roar, spare.Spare) and isinstance(weak, spare.Spare)
    assert isinstance(hit, spare.Spare)
    assert (roar.family, roar.id) == ("roar", 44)
    assert (weak.family, weak.id) == ("weak", 45)
    assert (hit.family, hit.id) == ("hit", 34)
    kinds = {attack.id: (attack.kind, attack.power) for attack in port_manifest.attacks}
    assert kinds == {44: (spare.HOST_NO_DAMAGE, 0), 45: (1, 8), 34: (2, 30)}


def test_the_plainest_record_of_the_kind_wins_over_a_lower_id():
    spare_pool = spares(manifest_of(), donor(rec(1)), table(r34=3, r35=3, r36=3, r37=3))
    got = spare_pool.take(1)
    # 38 is a hit but carries +0x0C, 39 and 40 are ruled: 41 is the first plain one
    assert isinstance(got, spare.Spare) and got.id == 41


def test_active_frames_grow_to_cover_a_move_and_stop_at_a_byte():
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, donor(rec(1, length=10)))
    spare_pool.take(1, 6)
    assert port_manifest.attacks[0].active == 10
    spare_pool.take(1, 59)
    assert port_manifest.attacks[0].active == 59
    spare_pool.take(1, 600)
    assert port_manifest.attacks[0].active == spare.MAX_ACTIVE


def test_volumes_land_on_the_ports_joints():
    port_manifest = manifest_of()
    vols = (
        vol(5),
        vol(6, "capsule", far=(0.0, 0.0, 50.0)),
        vol(5, "capsule2", bone2=6, far=(10.0, 0.0, 0.0), radius=77.0),
        vol(5, "capsule2", bone2=99, far=(10.0, 0.0, 0.0)),
        vol(99),
        vol(5, radius=0.0),
        vol(125),
    )
    spare_pool = spares(
        port_manifest, donor(rec(1), sets=(vols,)), table({18: 6}), joint_of={5: 9, 6: 12, 125: 3}
    )
    got = spare_pool.take(1)
    assert isinstance(got, spare.Spare) and got.volumes == 5
    cap, across, back, short = port_manifest.hitboxes[1:]
    assert (port_manifest.hitboxes[0].bone, port_manifest.hitboxes[0].shape) == (9, "sphere")
    assert (cap.bone, cap.shape, cap.far) == (12, "capsule", [0.0, 0.0, 50.0])
    assert (across.bone, across.shape, across.radius) == (9, "capsule", 77.0)
    # from bone 9 at (5, 6, 7) to bone 12 at (0, 100, 0) + far: each to the middle, on its own bone
    assert (across.offset, across.far) == ([0.0, 1.0, 2.0], [2.5, 47.5, -2.5])
    assert (back.bone, back.shape, back.radius) == (12, "capsule", 77.0)
    assert (back.offset, back.far) == ([10.0, 0.0, 0.0], [7.5, -46.5, 4.5])
    assert short.shape == "sphere" and short.far is None, "a second bone off the rig: a sphere"


def test_a_capsule_across_two_bones_stays_whole_without_room():
    port_manifest = manifest_of()
    across = vol(5, "capsule2", bone2=6, far=(10.0, 0.0, 0.0))
    held = "".join(
        f"[[hitbox]]\nbone = 1\nradius = 1.0\nset = {index}\n" for index in range(19, 56)
    )
    port_manifest = manifest_of(held)
    got = spares(port_manifest, donor(rec(1), sets=((across,),)), table({18: 1})).take(1)
    assert isinstance(got, spare.Spare) and got.volumes == 1
    assert port_manifest.hitboxes[-1].far == [5.0, 94.0, -7.0]


def test_a_record_that_hurts_nobody_is_the_most_like_the_hosts():
    tbl = table(r8=ROAR_KIND, r45=ROAR_KIND, r47=ROAR_KIND, r50=ROAR_KIND)
    tbl.attacks[8].tag = 0
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, donor(rec(1, power=0), rec(2), rec(3, power=0)), tbl)
    got = spare_pool.take(1, 0, tbl.attacks[8])
    assert isinstance(got, spare.Spare) and got.id == 50, "45 and 47 have another tag"
    (attack,) = port_manifest.attacks
    assert (attack.kind, attack.power) == (ROAR_KIND, 0)
    tbl.attacks[8].family = 0x20
    got = spare_pool.take(3, 0, tbl.attacks[8])
    assert got == "the host's table has no spare record like its 8"


def test_no_volume_on_the_rig_or_no_such_record():
    port_manifest = manifest_of()
    spare_pool = spares(port_manifest, donor(rec(1), sets=((vol(99),),)))
    assert spare_pool.take(1) == "none of its volumes lands on the port's rig"
    assert spare_pool.take(40) == "the donor has no such record"
    assert not port_manifest.attacks and not port_manifest.hitboxes, "nothing is kept for a refusal"
    assert (
        spare.Spares(port_manifest, None, None, {}, BIND).take(1) == "the host has no attack table"
    )


def test_a_species_without_spare_records():
    port_manifest = manifest_of()
    port_manifest.port.host_species = 7
    assert spares(port_manifest, donor(rec(1))).take(1) == "the host's table has no spare record"


def test_the_label_names_the_donor_record():
    assert spare.labelled_record(spare.record_label(26)) == 26
    assert [spare.labelled_record(text) for text in ("", "donor", "left claw")] == [None] * 3


def test_family():
    assert spare.family(rec(1, power=0, kind=2)) == "roar"
    assert spare.family(rec(1, power=9, kind=spare.NO_DAMAGE)) == "roar"
    assert spare.family(rec(1, power=9, kind=1)) == "weak"
    assert spare.family(rec(1, power=9, kind=31)) == "hit"


# --- derived through a pair ---


class Stub:
    """A walk and a matcher in one: every donor record in `hosts` matches, the rest do not."""

    def __init__(self, plan: Plan, hits: Hits, hosts: dict[int, int], tbl=None) -> None:
        self.lengths = {61: Length(382.0)}
        self.moveset = SimpleNamespace(pairs={plan.pair: object()})
        self._plan, self.hits, self.hosts = plan, hits, hosts
        self.table = tbl or table()
        self.binding = SimpleNamespace(joint_of={5: 9, 6: 12})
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
    derivation.finish()
    return port_manifest, found


def test_a_donor_record_that_hurts_plays_its_spare_and_a_match_only_scales_it():
    hits = donor(rec(1, power=40), rec(2, power=100), rec(3, power=60, length=40))
    spawns = [Hit(0, 1, 0, 135.0, 165.0), Hit(1, 2, 0, 135.0, 165.0), Hit(0, 3, 0, 140.0, 170.0)]
    port_manifest, found = derive(hits, {1: 7, 2: 8}, spawns)
    attacks = port_manifest.moves["p3_7_13"].attacks
    assert attacks == [
        AttackWindow(34, 135, 165, label="donor 1"),
        AttackWindow(35, 135, 165, label="donor 2"),
        AttackWindow(36, 140, 170, label="donor 3"),
    ]
    # host power 50 against donor 40 and 100: ratios 1.25 and 0.5, median 0.875
    assert [attack.power for attack in port_manifest.attacks] == [
        round(power * 0.875) for power in (40, 100, 60)
    ]
    attack = port_manifest.attacks[-1]
    assert (attack.id, attack.kind, attack.active) == (36, 2, 40)
    notes = [finding for finding in found if finding.code == "P3_OWN_SPARE"]
    assert [(note.level, note.where) for note in notes] == [("info", "p3_7_13")] * 3
    assert "donor record 1 plays its own volumes (host 25: 0.50)" in notes[0].message
    assert "spare record 34 on set 18" in notes[0].message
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
    attack = port_manifest.attacks[0]
    assert attack.power == round(60 * 0.875), "the ratios 1.25 and 0.5 are the follow-up's"


def test_the_scale_falls_back_where_nothing_matched():
    port_manifest, _ = derive(donor(rec(1, power=100)), {}, [Hit(0, 1, 0, 10.0, 20.0)])
    assert port_manifest.attacks[0].power == round(100 * spare.POWER_SCALE)


def test_a_record_that_hurts_nobody_plays_its_match_if_that_is_the_same():
    hits, spawns = donor(rec(1, power=0)), [Hit(0, 1, 0, 10.0, 20.0)]
    with patch.object(own, "WHOLE", 0.5):
        port_manifest, found = derive(hits, {1: 8}, spawns)
    assert port_manifest.moves["p3_7_13"].attacks == [AttackWindow(8, 10, 20, label="donor 1")]
    assert port_manifest.attacks == [] and not found
    port_manifest, _ = derive(hits, {1: 8}, spawns)
    (attack,) = port_manifest.attacks
    assert (attack.id, attack.kind, attack.power) == (34, 2, 0), "the match's kind and tag"


def test_a_refused_spare_falls_back_on_the_match_with_a_warning():
    port_manifest, found = derive(
        donor(rec(1)), {1: 7}, [Hit(0, 1, 0, 10.0, 20.0)], table(records=34)
    )
    assert port_manifest.moves["p3_7_13"].attacks == [AttackWindow(7, 10, 20, label="donor 1")]
    (warning,) = [finding for finding in found if finding.code == "P3_OWN_ATTACK"]
    assert warning.level == "warning" and warning.message.endswith("on host record 7")


def test_a_refused_spare_is_a_warning_and_the_attack_is_left_out():
    spawns = [Hit(0, 1, 0, 10.0, 20.0), Hit(1, 9, 0, 10.0, 20.0)]
    port_manifest, found = derive(donor(rec(1)), {}, spawns, table(records=34))
    assert port_manifest.moves["p3_7_13"].attacks == []
    warnings = [finding for finding in found if finding.code == "P3_OWN_ATTACK"]
    assert (
        len(warnings) == 2
        and "no spare" in warnings[0].message
        and "record 9" in warnings[1].message
    )
    assert not [finding for finding in found if finding.code == "P3_OWN_SPARE"]


def test_a_node_held_past_its_record_widens_it_and_the_window_is_not_cut():
    port_manifest, found = derive(donor(rec(1, length=10)), {}, [Hit(0, 1, 0, 85.0, 144.0)])
    assert port_manifest.attacks[0].active == 59
    assert "P3_OWN_ACTIVE" not in [finding.code for finding in found]
