# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic model PACs, manifests, skeletons and tables shared by the tests of the port tools.

pac = model_pac(eased=True)
text = manifest_head(model=5248) + table_text("clips.charge", source=61)
"""

from __future__ import annotations

import struct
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
from .manifest import Attack, Hitbox, HitzoneState, Hurtbox, Manifest
from .mesh import Part, Skinned
from .rating.model import (
    BuildIdentity,
    ClipScore,
    Judgement,
    JudgeRef,
    Metric,
    MetricVerdict,
    OwnerRating,
    PortRating,
    Regression,
    Scorecard,
    SheetJudgement,
)
from .rating.rubric import Rubric
from .rating.score import overall, render_part, score_part

__all__ = [
    "CRITERIA",
    "SHA",
    "Synthetic",
    "CHARGE_TIMING",
    "DeriveSpy",
    "FakeData",
    "FATIGUE_BASE",
    "HITZONE_ROW",
    "ZINOGRE_UPS",
    "assert_zinogre_charge_timing",
    "brain_text",
    "effect_package",
    "entered_pairs",
    "manifest_head",
    "model_pac",
    "skeleton",
    "table_text",
    "with_attacks",
    "with_hurtboxes",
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
    "p3_1_16": (40, 55, 65, 100),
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


def effect_package(
    *,
    every: int = 6,
    count: int = 0,
    model: int = 6,
    moves: int = 4,
    flags: int = 0x4001,
    life: int = 12,
    colors: bytes = struct.pack("<I4Bi", 0, 10, 20, 30, 0xFF, -1),
    meshes: bytes = struct.pack("<2Ii", 0, 3, -1),
) -> bytes:
    """An MHP3rd effect package of one effect: a part that plays once and is first, then one of
    mesh 3 for `life` frames, twice as big and growing by a half, its alpha 50, then 100, then 0."""
    ends = struct.pack("<f", -1)
    tracks = [
        struct.pack("<6f", 0, 50, 6, 100, 12, 0) + ends,
        colors,
        meshes,
        ends,
        ends,
        struct.pack("<8f", 0, 1, 1, 1, 24, 2, 2, 2) + ends,
        ends,
        ends,
    ]
    head = struct.pack("<16x9I12x", 0x30, *map(len, tracks))
    head += struct.pack("<HBxI4xI16x3f4x", life, model, moves, flags, 0.5, 0.5, 0.5)
    part = head + b"".join(tracks)
    records = b"".join(
        struct.pack("<6h4x3f", 0, 0, *row, 4, 4, 4).ljust(0x50, b"\0")
        for row in ((0, 0, 1, 1), (1, 0, every, count))
    )
    parts = 4 + 4 * 3 + 8 + len(records)
    offsets = struct.pack("<4I8x", 3, 0, parts, parts + len(part))
    effect = offsets + records + part + part
    return struct.pack("<3I", 1, 12 + len(effect), 12) + effect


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
        Skeleton(bones, [0]).to_bytes(),
        model.to_bytes(),
        Tmh([TmhImage(3, 2, 2, bytes(range(16)))]).to_bytes(),
        anim.to_bytes(),
    ]
    entries[0], entries[skeleton_at] = entries[skeleton_at], entries[0]
    return Pac(entries).to_bytes()


SHA = "0123456789abcdef" * 4
CRITERIA = ("deformation", "ground", "tail", "silhouette", "surface")


class Synthetic:
    """Builders of rating documents around one rubric."""

    def __init__(self, rubric: Rubric) -> None:
        self.rubric = rubric

    def passing(self, part: str, **verdicts: MetricVerdict) -> list[Metric]:
        """One metric per rule of `part`, passing unless `verdicts` says otherwise (`n/a` for a
        report-only rule)."""
        return [
            Metric(
                rule.id,
                verdicts.get(rule.id, "n/a" if rule.better == "report" else "pass"),
                unit=rule.unit,
            )
            for rule in self.rubric.metrics(part)
        ]

    @staticmethod
    def uniform(score: int) -> dict[str, int | None]:
        """Every criterion at `score`."""
        return dict.fromkeys(CRITERIA, score)

    def clip(
        self, name: str, scores: dict[str, int | None] | None = None, iou: float | None = None
    ) -> ClipScore:
        """A judged clip (all 5 by default) whose sheet is `sheets/<name>.png`."""
        return ClipScore(name, f"sheets/{name}.png", scores or self.uniform(5), iou=iou)

    def judgement(self, sheets: dict[str, int]) -> Judgement:
        """A valid judgement: each clip of `sheets` at a score on every criterion, with a reason
        below 5."""
        return Judgement(
            JudgeRef(SHA, "model-x"),
            self.rubric.ref(),
            "2026-01-01T00:00:00Z",
            [
                SheetJudgement(
                    name,
                    SHA,
                    self.uniform(score),
                    {} if score == 5 else dict.fromkeys(CRITERIA, "a reason"),
                )
                for name, score in sheets.items()
            ],
        )

    def card(self, clips: list[ClipScore] | None = None, **static: MetricVerdict) -> Scorecard:
        """A scorecard of passing static and live parts and a render part of `clips`."""
        parts = [
            score_part(self.rubric, "static", self.passing("static", **static)),
            render_part(self.rubric, clips if clips is not None else [self.clip("idle", iou=1.0)]),
            score_part(self.rubric, "live", self.passing("live")),
        ]
        build = BuildIdentity(
            "synthetic@01234567", SHA, SHA, {"clips": SHA}, SHA, {"file_00001": SHA}, "0123456789ab"
        )
        return Scorecard(
            "synthetic",
            build,
            self.rubric.ref(),
            JudgeRef(SHA, "model-x"),
            "2026-01-01T00:00:00Z",
            parts,
            overall(self.rubric, parts),
        )

    @staticmethod
    def regression() -> Regression:
        """A live regression."""
        return Regression(
            "moves_rate", 16, 8, "mann-whitney p=0.012", "p < 0.05 and median down 25 %"
        )

    def owner_rating(self) -> OwnerRating:
        """A small owner rating of one port."""
        ratings = PortRating(
            "synthetic",
            "synthetic@01234567",
            4,
            {"static": 4, "render": 3, "live": 4},
            {"idle": 5, "roar": 3},
        )
        return OwnerRating("owner", "1999-01-01", self.rubric.version, [ratings])


HITZONE_ROW = [100, 75, 65, 40, 0, 15, 5, 30, 20, 110]
"""The first row of the grid `with_hurtboxes` gives a port."""


def with_hurtboxes(port_manifest: Manifest) -> Manifest:
    """`port_manifest` given two hurtboxes, a sphere and a capsule, and a grid of one state."""
    port_manifest.hurtboxes = [
        Hurtbox(2, 600.0, 1, 0, offset=[0.0, 55.0, 0.0], label="one big sphere"),
        Hurtbox(6, 65.0, 4, 5, "capsule", [35.0, 0.0, 0.0], [330.0, 0.0, 0.0], 0x101),
    ]
    rows = [list(HITZONE_ROW), *([0] * 10 for _ in range(6))]
    port_manifest.hitzones = [HitzoneState("normal", rows)]
    return port_manifest


def with_attacks(port_manifest: Manifest) -> Manifest:
    """`port_manifest` given volume set 2 (head, joiner, tail tip) and attack records 6 and 31."""
    port_manifest.hitboxes = [
        Hitbox(12, 170.0, 2, offset=[0.0, 20.0, 0.0], label="head"),
        Hitbox(125, 0.0, 2, "capsule", far=[0.0, 0.0, 0.0]),
        Hitbox(44, 100.0, 2, "capsule", far=[0.0, 0.0, -175.0], label="tail tip"),
    ]
    port_manifest.attacks = [Attack(6, power=40, label="softer"), Attack(31, volume=5)]
    return port_manifest
