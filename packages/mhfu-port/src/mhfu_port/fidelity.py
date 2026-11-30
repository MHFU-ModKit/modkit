# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Whether a port keeps the donor's own skin: every vertex on the same joints, each weight within
one step of the u8 the PMO stores it in."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mhp_formats import pmo
from mhp_formats.pmo import Influence

from . import build, mesh
from .data import Data
from .fk import WEIGHT_EPS
from .manifest import Manifest, Skin

__all__ = ["Fidelity", "WEIGHT_STEP", "Weights", "compare", "expected", "normalised", "of_build"]

WEIGHT_STEP = 1 / 128
"""One step of the port's u8 weights."""

Weights = dict[int, float]
"""Joint -> weight, summing to 1."""


def normalised(influences: Sequence[Influence]) -> Weights:
    """The influences a vertex blends: repeated joints summed, empty slots dropped."""
    out: Weights = {}
    for bone, weight in influences:
        if weight > WEIGHT_EPS and bone >= 0:
            out[bone] = out.get(bone, 0.0) + weight
    total = sum(out.values())
    return {bone: weight / total for bone, weight in out.items()}


def expected(
    influences: Sequence[Sequence[Influence]], joint_of: Mapping[int, int]
) -> list[Weights]:
    """Each donor vertex's weights on the port's joints; a bone with no joint drops and the
    vertex's other weights make up for it."""
    return [
        normalised(
            [(joint_of[bone], weight) for bone, weight in vertex_influences if bone in joint_of]
        )
        for vertex_influences in influences
    ]


@dataclass(frozen=True)
class Fidelity:
    expected: int
    """Donor vertices."""
    vertices: int
    """Port vertices; the rest compares the two in order."""
    wrong_set: int
    """Vertices on other joints than the donor's."""
    max_error: float
    mean_error: float
    """Over every weight of the vertices on the right joints."""

    @property
    def within_step(self) -> bool:
        return self.max_error <= WEIGHT_STEP

    @property
    def ok(self) -> bool:
        return self.vertices == self.expected and not self.wrong_set and self.within_step


def compare(want: Sequence[Weights], got: Sequence[Sequence[Influence]]) -> Fidelity:
    """The port's influences, vertex by vertex, against `want`."""
    wrong = 0
    errors: list[float] = []
    for want_weights, got_weights in zip(want, got, strict=False):
        have = normalised(got_weights)
        if set(have) != set(want_weights):
            wrong += 1
            continue
        errors += [abs(want_weights[bone] - have[bone]) for bone in want_weights]
    return Fidelity(
        len(want),
        len(got),
        wrong,
        max(errors, default=0.0),
        sum(errors) / len(errors) if errors else 0.0,
    )


@dataclass(frozen=True)
class Report:
    skin: Skin
    """The skin the porter built, after its fallbacks: only "source" keeps the donor's."""
    fidelity: Fidelity


def of_build(port_manifest: Manifest, data: Data) -> Report:
    """The porter's own steps up to the PMO, read back, against the donor's weights through the
    binding's joint map."""
    donor, host = build.donor(port_manifest, data), build.host(port_manifest, data)
    record_of = build.record_map(donor, port_manifest.build)
    bind = build.binding(
        port_manifest.build,
        donor,
        host,
        build.animated(port_manifest.build, record_of, len(donor.skeleton.bones)),
    )
    parts = build.parts(donor, port_manifest.build)
    skinned, used = build.skin(parts, port_manifest.build, bind, host)
    model = pmo.Pmo.from_bytes(mesh.build(skinned, donor.model.scale, tip=bind.rig.tip).to_bytes())
    kept, ends = mesh.split([skin.influences for skin in skinned], bind.rig.tip)
    want = expected(
        [
            vertex_influences
            for part_index in kept + ends
            for vertex_influences in parts[part_index].influences
        ],
        bind.joint_of,
    )
    got = [
        vertex_influences
        for group_index in range(len(model.groups()))
        for vertex_influences in model.influences(group_index)
    ]
    return Report(used, compare(want, got))
