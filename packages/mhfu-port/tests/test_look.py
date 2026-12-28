# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The donor's look at its target, on the port's rig and in its clips (`brain.look`)."""

import struct
from types import SimpleNamespace

import pytest
from mhfu import checkout
from mhfu_ai_script.check import finding_at
from mhfu_port import layout, manifest, p3species
from mhfu_port.brain import look, own
from mhfu_port.brain.look import Look, Neck
from mhfu_port.manifest import ManifestError

DESCRIPTOR, RECORDS = 0x100, 0x200
NECK = (Neck(4, 3641), Neck(5, 5461))


class Memory:
    """An overlay with one species descriptor and its joint records."""

    def __init__(self, *records: tuple[int, int, int], pointer: int = RECORDS) -> None:
        self.pointer = pointer
        self.data = b"".join(struct.pack("<iB3xiiii", *row, 255, 0) for row in self.rows(records))

    @staticmethod
    def rows(records):
        return [(bone, kind, index, reach) for index, (bone, kind, reach) in enumerate(records)]

    def u32(self, address: int) -> int:
        assert address == DESCRIPTOR + look.DESCRIPTOR_LOOK
        return self.pointer

    def read(self, address: int, size: int) -> bytes:
        return self.data[address - RECORDS :][:size]


def test_only_the_joints_that_turn_are_read():
    ovl = Memory((21, 4, 0), (4, 1, 3641), (5, 1, 5461), (48, 0, 0), (-1, 0, 0), (9, 1, 1))
    assert look.necks(ovl, DESCRIPTOR) == NECK  # type: ignore[arg-type]
    assert look.necks(Memory(pointer=0), DESCRIPTOR) == ()  # type: ignore[arg-type]


def rig(parents: list[int], joint_of: dict[int, int] | None = None):
    bones = {4: 2, 5: 3} if joint_of is None else joint_of
    return SimpleNamespace(parents=parents, joint_of=bones, animated=len(parents))


CHAIN = [-1, 0, 1, 2, 3, 1]
"""Joint 2 carries 3 and 4; 5 is its sibling."""


def test_a_joint_turns_what_hangs_on_it():
    assert look.joints(rig(CHAIN), NECK) == ((2, 5, 3641), (3, 5, 5461))  # type: ignore[arg-type]


def derive(looked, parents=CHAIN, joint_of=None, entries=None, donor=NECK):
    placed = layout.Layout(entries or {1: 1, 7: 24, 9: 60, 51: 1})
    got, found = look.derive(donor, looked, rig(parents, joint_of), placed)  # type: ignore[arg-type]
    return got, [(finding.level, finding.code) for finding in found]


def test_every_entry_of_a_clip_that_looks_is_listed():
    got, found = derive({1: {0.02}, 24: {0.03}, 60: {0.0}, 99: {0.03}})
    assert not found and got == Look(
        ((2, 5, 3641), (3, 5, 5461)), ((1, 0.02), (7, 0.03), (51, 0.02))
    )
    assert got is not None and got.module()["clips"] == [(1001, 0.02), (1007, 0.03), (1051, 0.02)]


def test_no_table_where_nothing_looks():
    assert derive({1: {0.0}}) == (None, [])
    assert derive({1: {0.03}}, donor=()) == (None, [])


@pytest.mark.parametrize(
    ("changed", "want"),
    [
        ({"looked": {1: {0.0, 0.03}}}, ("warning", "P3_LOOK_CLIP")),
        ({"joint_of": {}}, ("info", "P3_LOOK_RIG")),
        ({"joint_of": {4: 2}}, ("error", "P3_LOOK_RIG")),
        ({"parents": [-1, 0, 1, 2, 1, 2]}, ("error", "P3_LOOK_RIG")),
        ({"entries": dict.fromkeys(range(40), 1)}, ("error", "P3_LOOK_SIZE")),
    ],
    ids=["looks in one pair only", "the host's rig", "no such bone", "torn apart", "too many"],
)
def test_what_does_not_fit_is_said(changed, want):
    got, found = derive(**{"looked": {1: {0.03}}, **changed})
    assert found == [want] and (got is None) == (want != ("warning", "P3_LOOK_CLIP"))


def test_an_error_stops_the_build(monkeypatch):
    finding = finding_at("error", "P3_LOOK_RIG", "its neck is not there", None, "look")
    monkeypatch.setattr(look, "table", lambda *_: (None, [finding]))
    with pytest.raises(ManifestError, match="P3_LOOK_RIG"):
        look.expanded(None, None, None)  # type: ignore[arg-type]


@pytest.mark.parametrize(("monster", "turning"), [(19, 3), (40, 3), (43, 0), (58, 0)])
def test_which_donors_have_a_neck(data, monster, turning):
    slot = p3species.Species.read(data.p3rd).slots[monster][0]
    assert len(look.necks(data.p3rd.overlay(slot.file), slot.addr)) == turning


def test_the_look_is_noted_step_by_step(data):
    walk = own.donor_walk(manifest.load(checkout.ports() / "zinogre.toml"), data)
    assert [step.look for step in walk.plan(walk.moveset.pairs[2, 21]).steps] == [0.03, 0.03]
    assert not any(step.look for step in walk.plan(walk.moveset.pairs[2, 18]).steps)
