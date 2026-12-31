# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.em.intel import GridState, HitSphere
from mhfu.hitbox import MAX_SET
from mhfu_port import manifest
from mhfu_port.manifest import Hurtbox, ManifestError
from mhfu_studio.monster import parts

GRID = '\n[[hitzone]]\nstate = "normal"\nrows = ' + str([[10] * 10] * 7) + "\n"
VOLUMES = """
[[hurtbox]]
bone = 2
radius = 90.0
part = 1

[[hurtbox]]
bone = 3
radius = 50.0
part = 2
"""


def test_name_part(doc):
    document = doc()
    session = parts.PartSession(document)
    session.name_part(1, "head", severable=True)
    assert session.name_of(1) == "head" and document.manifest.parts["head"].severable
    session.name_part(1, "skull")
    assert list(document.manifest.parts) == ["skull"]
    with pytest.raises(ManifestError, match="already names slot 1"):
        session.name_part(2, "skull")
    with pytest.raises(ManifestError, match="is not a part"):
        session.name_part(8, "x")
    with pytest.raises(ManifestError, match="not a name"):
        session.name_part(3, "left wing")


def test_a_rename_keeps_the_part_severable(doc):
    document = doc()
    session = parts.PartSession(document)
    session.name_part(3, "tail", severable=True)
    session.name_part(3, "stump")
    assert document.manifest.parts["stump"].severable and list(document.manifest.parts) == ["stump"]
    session.name_part(3, "tail", severable=False)
    assert not document.manifest.parts["tail"].severable


def test_sever_below(doc):
    document = doc("\n[parts.tail]\nindex = 3\nseverable = true\n[parts.head]\nindex = 1\n")
    session = parts.PartSession(document)
    assert session.severable(3) and not session.severable(1) and session.sever_below(3) is None
    before = document.manifest
    session.set_sever_below(3, 50)
    assert document.manifest.parts["tail"].sever_below == 50 and session.sever_below(3) == 50
    session.set_sever_below(3, 50)
    document.undo()
    assert document.manifest == before, "the same value is no second step"
    session.set_sever_below(3, 50)
    session.set_sever_below(3, 0)
    assert document.manifest.parts["tail"].sever_below is None
    session.set_sever_below(3, 25)
    session.name_part(3, "stump")
    assert document.manifest.parts["stump"].sever_below == 25, "a rename keeps it"
    session.name_part(3, "stump", severable=False)
    assert document.manifest.parts["stump"].sever_below is None


def test_sever_below_refusals(doc):
    document = doc("\n[parts.tail]\nindex = 3\nseverable = true\n[parts.head]\nindex = 1\n")
    session = parts.PartSession(document)
    with pytest.raises(ManifestError, match="sever_below goes with severable"):
        session.set_sever_below(1, 50)
    with pytest.raises(ManifestError, match="part 5 has no name yet"):
        session.set_sever_below(5, 50)
    with pytest.raises(ManifestError, match="HP percent, 1..100"):
        session.set_sever_below(3, 101)
    session.name_part(4, "wing", severable=True)
    session.set_sever_below(3, 50)
    with pytest.raises(ManifestError, match="the gate holds one"):
        session.set_sever_below(4, 30)
    assert document.manifest.parts["wing"].sever_below is None


def test_grid(doc):
    document = doc(GRID)
    session = parts.PartSession(document)
    session.set_hitzone(0, 2, "cut", 75)
    session.set_hitzone(0, 2, 3, 40)
    rows = document.manifest.hitzones[0].rows
    assert rows[2][1] == 75 and rows[2][3] == 40 and rows[1][1] == 10
    session.fill_row(0, 6, 255)
    assert rows is not document.manifest.hitzones[0].rows
    assert document.manifest.hitzones[0].rows[6][1:4] == [255] * 3
    with pytest.raises(ManifestError, match="0..255"):
        session.set_hitzone(0, 0, "cut", 256)
    with pytest.raises(ManifestError, match="not in the grid"):
        session.set_hitzone(0, 7, "cut", 1)
    with pytest.raises(ManifestError, match="adopt or add"):
        session.set_hitzone(1, 0, "cut", 1)
    assert (
        session.add_state("enraged") == 1
        and document.manifest.hitzones[1].rows == parts.blank_grid()
    )
    with pytest.raises(ManifestError, match="already there"):
        session.add_state("enraged")
    with pytest.raises(ManifestError, match="7 rows"):
        session.add_state("bad", [[0] * 10])


def test_adopt_grid(doc):
    document = doc(GRID)
    host = [
        GridState(0, tuple((index,) * 10 for index in range(7))),
        GridState(1, ((0,) * 10,) * 7),
    ]
    assert parts.PartSession(document).adopt_grid(host) == 2
    assert [hitzone.name for hitzone in document.manifest.hitzones] == ["normal", "enraged"]
    assert (
        document.manifest.hitzones[0].rows[3] == [3] * 10
        and "adopted" in document.manifest.hitzones[0].label
    )


def test_adopt_volumes(doc):
    document = doc()
    session = parts.PartSession(document, bone_count=10)
    session.name_part(4, "left_wing")
    spheres = [
        HitSphere(2, 1, 1, 97.0),
        HitSphere(44, 4, 5, 65.0, "capsule", (35.0, 0.0, 0.0), (330.0, 0.0, 0.0), 0x101),
        HitSphere(0x7D, 0, 0, 0.0),
    ]
    got = session.adopt_volumes(spheres, source="em75")
    assert got.adopted == 3 and got.off_rig == [44] and "(44)" in got.describe()
    cap = document.manifest.hurtboxes[1]
    assert cap.is_capsule and cap.far == [330.0, 0.0, 0.0] and cap.flags == 0x101
    assert cap.label == "left_wing" and cap.hitzone_row == 5
    only = parts.PartSession(doc(), bone_count=100).adopt_volumes(spheres, parts=[1])
    assert only.adopted == 1 and only.clean and "not the same as" in only.describe()


def test_volumes(doc):
    document = doc(VOLUMES)
    session = parts.PartSession(document, bone_count=10)
    assert not session.over_capacity and not session.volume_changed(0)
    document.edit(lambda draft: draft.hurtboxes.extend([draft.hurtboxes[0]] * (MAX_SET - 1)))
    assert session.over_capacity == 1
    document.edit(lambda draft: draft.hurtboxes.__delitem__(slice(2, None)))
    session.scale_volume(0, 2.0)
    assert document.manifest.hurtboxes[0].radius == 180.0 and session.volume_changed(0)
    session.edit_volume(1, offset=(1, 2, 3), part=5)
    assert document.manifest.hurtboxes[1].offset == [1.0, 2.0, 3.0]
    for bad, why in (
        ({"part": 8}, "not a part"),
        ({"hitzone_row": 7}, "not a row"),
        ({"radius": -1}, "negative"),
        ({"bone": 0x10000}, "u16"),
        ({"shape": "cube"}, "one of"),
        ({"offset": [1, 2]}, "x, y, z"),
        ({"colour": 1}, "no field"),
    ):
        with pytest.raises(ManifestError, match=why):
            session.edit_volume(0, **bad)
    assert session.add_volume(Hurtbox(5, 10, part=1)) == 2
    assert session.keep_only(2) == 2 and len(document.manifest.hurtboxes) == 1
    session.remove_volume(0)
    assert not document.manifest.hurtboxes
    with pytest.raises(ManifestError, match="no volume"):
        session.remove_volume(0)


def test_save_round_trip(doc):
    document = doc(VOLUMES)
    parts.PartSession(document).edit_volume(0, flags=0x101, label="head")
    back = manifest.load(document.save())
    assert back.hurtboxes[0].flags == 0x101 and back.hurtboxes[0].label == "head"


def test_summarise(make):
    port_manifest = make(VOLUMES)
    assert "INHERITS the host's 2 state(s)" in parts.summarise(port_manifest, host_states=2)[2]
    assert parts.summarise(make(GRID))[0].startswith("parts: none named")


def test_tigrex_volumes(doc, em75):
    session = parts.PartSession(doc(), bone_count=48)
    got = session.adopt_volumes(em75.parts.spheres(), source="em75")
    assert got.adopted == 42 and got.clean
