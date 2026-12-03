# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic model PACs, manifests, skeletons and tables shared by the tests of the port tools.

pac = model_pac(eased=True)
text = manifest_head(model=5248) + table_text("clips.charge", source=61)
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import tomli_w
from mhfu.findings import Finding
from mhfu_ai_script.check import finding_at
from mhp_formats import Channel, Clip, Keyframe, Pac, Tmh, TmhImage, Track, fu
from mhp_formats.anim import quantize
from mhp_formats.skeleton import Bone, Skeleton

from . import mesh
from .brain import p3, p3ops
from .brain.charge import Charge
from .mesh import Part, Skinned

__all__ = [
    "CHARGE_TIMING",
    "DeriveSpy",
    "FakeData",
    "FATIGUE_BASE",
    "ZINOGRE_UPS",
    "assert_zinogre_charge_timing",
    "brain_text",
    "entered_pairs",
    "manifest_head",
    "model_pac",
    "skeleton",
    "table_text",
]

CHARGE_TIMING = {
    "chip_gauge": 5,
    "chip_durability": 4,
    "cooldown_up": 420,
    "cooldown_out": 900,
    "discharge": [[4, 16], [4, 30]],
}
"""The charge module's timing keys, after `ups` and `transform`."""

FATIGUE_BASE = {
    "max": 1000,
    "starts": [400, 600],
    "tired": 2250,
    "refill": 500,
    "low_hp": 15,
    "calm": True,
}
"""The fatigue module's keys before `pairs` and `own`."""

ZINOGRE_UPS = {
    "p3_1_6": (10, 15, 15, 20),
    "charge_up": (40, 55, 65, 100),
    "p3_1_17": (55, 75, 100, 100),
}
"""The Zinogre charge-up ladders every derivation names."""


class DeriveSpy:
    """A stand-in for a `derive`: keeps what it was called with, answers `("table", [MORE])`."""

    MORE: Finding = finding_at("info", "X", "more")

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def __call__(self, *args: Any) -> tuple[str, list[Finding]]:
        self.calls.append(args)
        return "table", [self.MORE]


class FakeData:
    """The two games a table reads, as markers: `p3rd.read(file)` answers `("p3rd", file)`."""

    class _Game:
        def __init__(self, name: str) -> None:
            self.name = name

        def read(self, file: int) -> tuple[str, int]:
            return self.name, file

    def __init__(self) -> None:
        self.p3rd = self._Game("p3rd")
        self.mhfu = self._Game("mhfu")


def assert_zinogre_charge_timing(charge: Charge) -> None:
    """The Zinogre's transform, chip, cooldown and discharge of a derived charge table."""
    assert charge.transform == "p3_1_4" and (charge.chip_gauge, charge.chip_durability) == (5, 5)
    assert (charge.cooldown_up, charge.cooldown_out) == (420, 900)
    assert charge.discharge == ((4, 16), (4, 29), (4, 30), (4, 31))


def table_text(header: str, **fields: Any) -> str:
    """The TOML table `[header]` (dotted for a nested one) holding `fields`."""
    nested: dict[str, Any] = fields
    for part in reversed(header.split(".")):
        nested = {part: nested}
    return tomli_w.dumps(nested)


def manifest_head(
    *, name: str = "z", model: int = 5339, species: int = 75, schema: int | None = None
) -> str:
    """The `[port]` and `[source]` tables every manifest starts with, after a `schema` line."""
    return (
        ("" if schema is None else f"schema = {schema}\n")
        + table_text("port", name=name, host_species=species, pac=f"{name}.bin")
        + table_text("source", model=model)
    )


def brain_text(donor: int, entry: str, pairs: Mapping[str, Any], splice: str = "base_3") -> str:
    """The `[brain]` and `[brain.pairs]` tables; a pair maps to a value (`"own"`, a list)."""
    return table_text("brain", donor=donor, splice=splice, entry=entry) + table_text(
        "brain.pairs", **pairs
    )


def skeleton() -> Skeleton:
    """Joint 0, the root 1, then a body 2 off the root and a limb 3 off the body."""
    return Skeleton(
        [
            Bone(parent=-1, child=1),
            Bone(parent=0, child=2),
            Bone(parent=1, child=3, position=(0.0, 0.0, 50.0)),
            Bone(parent=2, position=(0.0, 30.0, 100.0)),
        ]
    )


def entered_pairs(brain: p3.Brain, nodes: Sequence[p3.Node]) -> list[tuple[int, int]]:
    """The pairs a routine enters, in order, with each call replaced by its routine's."""
    out: list[tuple[int, int]] = []
    for node in p3.walk(nodes):
        if isinstance(node, p3.Insn) and node.opcode.name == "enter":
            out.append((node.args["main"], node.args["sub"]))
        elif isinstance(node, p3.Insn) and node.opcode.name == "call":
            name = brain.entry(p3ops.CALL, node.args["routine"])
            assert name is not None
            out += entered_pairs(brain, brain.routines[name].body)
    return out


def _keys(*rows: tuple[int, ...]) -> list[Keyframe]:
    """`(frame, value[, ease_in, ease_out])` rows."""
    return [Keyframe(value, frame, *eases) for frame, value, *eases in rows]


def _plain_anim(carried: bool) -> fu.Anim:
    """Slot 1 turns joint 1 by 90 degrees about Y by frame 10 (not when carried)."""
    turn = [Keyframe(0, 0), Keyframe(0 if carried else quantize("rot", 1.5707963), 10)]
    still = Track([Channel(0x008, [Keyframe(0, 0), Keyframe(0, 10)])])
    body = Clip([still, Track([Channel(0x010, turn)])], 1)
    head = Clip([Track([Channel(0x008, [Keyframe(0, 0), Keyframe(0, 6)])])])
    return fu.Anim([[None, body, None], [None, None, None], [None, head, head]])


def _eased_anim() -> fu.Anim:
    """Slot 1 with eased keys, a location, a doubled key and an unnamed channel."""
    root = Track(
        [
            Channel(0x008, _keys((0, 0, 0, 300), (10, 2048, -100, 50), (20, 0))),
            Channel(0x080, _keys((0, 160), (20, 480, 16, 0))),
        ]
    )
    neck = Track(
        [
            Channel(0x001, _keys((0, 16), (10, 26))),
            Channel(0x010, _keys((0, 0, 0, 0), (8, 4096, 512, 512), (8, 4096), (20, -1024, 7, 0))),
        ]
    )
    body = Clip([root, neck], 1, 4.0)
    head = Clip([Track([Channel(0x020, _keys((0, 0, 0, 900), (12, 3000, -40, 0)))])])
    still = Clip([Track([Channel(0x008, _keys((0, 0), (6, 0)))])])
    return fu.Anim([[None, body, None], [None, None, None], [None, head, still]])


def model_pac(*, skeleton_at: int = 0, carried: bool = False, eased: bool = False) -> bytes:
    """An MHFU model PAC: 3 joints in two parts (0, 0, 1), one textured group of 3 vertices, a
    2x2 texture; slot 1 plays on both parts, slot 2 only on part 1.

    Plain: slot 1 turns joint 1 by 90 degrees about Y by frame 10. `carried`: joint 0's child is
    the root the engine moves by, and slot 1 carries no turn. `eased`: a raised rig, a split
    vertex weight and slot 1 with eased keys, a location, a doubled key and an unnamed channel.
    `skeleton_at`: the entry the skeleton sits at, swapped with entry 0.
    """
    lift = 10.0 if eased else 0.0
    bones = [
        Bone(parent=-1, child=1 if carried else -1, position=(0.0, lift, 0.0), stream=0),
        Bone(parent=0, position=(0.0, 100.0, 0.0), stream=0),
        Bone(parent=1, position=(0.0, 0.0, 50.0), stream=1),
    ]
    height = 100.0 + lift
    verts = [(0.0, height, 0.0), (0.0, height, 50.0), (10.0, height, 0.0)]
    weights = [[(1, 1.0)], [(1, 0.25), (2, 0.75)] if eased else [(2, 1.0)], [(1, 1.0)]]
    part = Part(verts, [], [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)], [], [(0, 1, 2)], weights, 0)
    model = mesh.build([Skinned(part, part.influences)], (256.0, 256.0, 256.0), tip=None)
    anim = _eased_anim() if eased else _plain_anim(carried)
    entries = [
        Skeleton(bones, [0, 3]).to_bytes(),
        model.to_bytes(),
        Tmh([TmhImage(3, 2, 2, bytes(range(16)))]).to_bytes(),
        anim.to_bytes(),
    ]
    entries[0], entries[skeleton_at] = entries[skeleton_at], entries[0]
    return Pac(entries).to_bytes()
