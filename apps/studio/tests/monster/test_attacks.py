# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.em.intel import HitSphere
from mhfu.hitbox import MAX_SET
from mhfu_port.manifest import Hitbox, ManifestError
from mhfu_studio.monster import attacks

SETS = """
[[hitbox]]
bone = 10
radius = 150.0
set = 2

[[hitbox]]
bone = 18
radius = 150.0
set = 2

[[hitbox]]
bone = 4
radius = 90.0
set = 0

[[attack]]
id = 31
power = 30
"""
HOST = [
    HitSphere(10, 0, 0, 150.0),
    HitSphere(125, 0, 0, 0.0, "capsule", far=(0.0, 0.0, 0.0)),
    HitSphere(60, 0, 0, 120.0),
]


def test_adopt_set(doc):
    document = doc(SETS)
    session = attacks.AttackSession(document, bone_count=47)
    got = session.adopt_set(2, HOST, source="em75 set 2", label="charge")
    assert got.adopted == 3 and got.off_rig == [60]
    assert [volume.bone for _, volume in session.volumes_of(2)] == [10, 125, 60]
    assert session.volumes_of(2)[1][1].is_capsule and session.volumes_of(0)[0][1].bone == 4
    assert session.sets() == [0, 2]


def test_volumes(doc):
    document = doc(SETS)
    session = attacks.AttackSession(document)
    assert not session.over_capacity_all()
    for _ in range(MAX_SET):
        session.add_volume(Hitbox(bone=1, radius=5.0, set=2))
    assert session.over_capacity(2) == 2 and session.over_capacity(0) == 0
    assert session.over_capacity_all() == {2: 2}
    document.edit(lambda draft: draft.hitboxes.__delitem__(slice(-MAX_SET, None)))
    session.scale_volume(0, 0.5)
    assert document.manifest.hitboxes[0].radius == 75.0 and session.volume_changed(0)
    with pytest.raises(ManifestError, match="set is 0 or more"):
        session.edit_volume(0, set=-1)
    with pytest.raises(ManifestError, match="no field"):
        session.edit_volume(0, part=1)
    assert session.keep_only(1) == 1 and [volume.bone for volume in session.volumes()] == [18, 4]
    assert session.add_volume(Hitbox(1, 10, set=5)) == 2 and session.drop_set(5) == 1
    session.remove_volume(0)
    assert [volume.set for volume in session.volumes()] == [0]


def test_levers(doc):
    document = doc(SETS)
    session = attacks.AttackSession(document)
    session.set_attack(6, power=40, label="softer")
    session.set_attack(31, volume=5)
    assert [(attack.id, attack.power, attack.volume) for attack in session.attacks()] == [
        (6, 40, None),
        (31, 30, 5),
    ]
    assert [attack.id for attack in document.manifest.attacks] == [31, 6]
    session.set_attack(31, power=None)
    assert session.attack(31).power is None
    with pytest.raises(ManifestError, match="outside a byte"):
        session.set_attack(6, element=256)
    with pytest.raises(ManifestError, match="no lever"):
        session.set_attack(6, kind=1)
    session.clear_attack(6)
    assert (
        session.attack(6) is None
        and attacks.summarise(document.manifest)[1] == "attacks: 1 record(s) tuned: 31(volume)"
    )


def test_summarise(make):
    assert attacks.summarise(make(SETS))[0] == "hitboxes: 3 volume(s) over set(s) 0, 2"
    assert (
        attacks.summarise(make(), host_records=106)[1]
        == "attacks: none tuned; the host's 106 record(s) stand"
    )


def test_tigrex_charge(doc, em75):
    session = attacks.AttackSession(doc(), bone_count=47)
    got = session.adopt_set(2, em75.attacks.set(2).spheres)
    assert got.adopted == 10 and got.clean
