# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Offline checks of a built port: the invariants the engine enforces, how far its clips pull the
mesh apart, and whether the donor's rig and skin survived.

Rank stretch by absolute growth, never by ratio. Magnitude alone does not prove a defect either:
the native Tigrex stretches an elbow by ~240 units. What separates a torn port is where: an edge
whose ends ride different halves of the body fork (`tear`). Native reads 0 there; a Zinogre with
its location records below the fork read 208, its "L-shaped back".
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from mhp_formats import fu, pmo
from mhp_formats.anim import Clip, channel_kind
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton
from numpy.typing import NDArray

from . import constraints, fk, hosts, mesh, motion, records, travel
from .fidelity import Fidelity, Weights, compare, expected
from .mesh import Part
from .model import ANIMATION, MODEL, SKELETON
from .motion import frames
from .rig import OFFSET_TOL, Tip, tip_of

__all__ = [
    "Port",
    "Stretch",
    "SWELL_LIMIT",
    "TEAR_LIMIT",
    "audit",
    "branches",
    "correspondence",
    "faces",
    "swell",
    "tear",
    "tip_check",
    "walk_check",
    "worst",
]

TEAR_LIMIT = 120.0
"""Units an edge across the body fork may grow before the port counts as torn."""
SWELL_LIMIT = 100.0
"""How many times its size a clip may give a joint that carries vertices. MHFU's own monsters
reach 21, Frontier's 78; a size of 1 read as an angle is 163."""
FRACTIONS = (0.25, 0.5, 0.75)
"""Where in each clip the stretch is sampled."""
MIN_FRAMES = 4
"""Clips shorter than this are not sampled."""
GROWTH_EPS = 1e-3
"""Units of growth below which an edge counts as rigid: what the blend's rounding leaves."""
STILL_SHARE = 0.25
"""The share of vertices that may ride joints the animation does not reach."""
MAX_PAD = 8
"""Joints down the port's lead chain tried as the image of the donor's root."""


class Port:
    """A built model PAC, read for checking."""

    def __init__(self, pac: bytes) -> None:
        entries = Pac.from_bytes(pac).entries
        self.skeleton = Skeleton.from_bytes(entries[SKELETON])
        self.model = pmo.Pmo.from_bytes(entries[MODEL])
        self.anim = fu.Anim.from_bytes(entries[ANIMATION])
        self.rig = fk.Rig.from_skeleton(self.skeleton)
        self.parents = [bone.parent for bone in self.skeleton.bones]

    @property
    def animated(self) -> int:
        """`constraints.animated`, all joints where that does not fit the skeleton."""
        count = constraints.animated(self.skeleton)
        return count if 0 < count <= len(self.parents) else len(self.parents)

    def clip(self, slot: int) -> Clip | None:
        return fk.rig_clip(self.anim, slot, self.skeleton)

    def slots(self) -> list[int]:
        """Every executor entry some stream fills."""
        return motion.filled(self.anim)

    def distinct(self) -> Iterator[tuple[int, Clip]]:
        """`(entry, clip)` once per distinct clip, at its lowest entry."""
        seen = set()
        parts = sorted({bone.stream for bone in self.skeleton.bones})
        for slot in self.slots():
            key = tuple(id(fk.part_clip(self.anim, part, slot)) for part in parts)
            clip = self.clip(slot)
            if key not in seen and clip is not None:
                seen.add(key)
                yield slot, clip

    @cached_property
    def surface(self) -> Surface:
        return Surface.from_model(self.model, self.rig.joint_count)


@dataclass(frozen=True)
class Surface:
    """Every group's vertices as one skin, its triangles, and the edges between them."""

    skin: fk.Skin
    triangles: NDArray[np.intp]
    """`(triangles, 3)` vertex indices."""
    group: NDArray[np.intp]
    """Per triangle."""
    edges: NDArray[np.intp]
    """`(edges, 2)` vertex indices, lower first, each edge once."""
    edge_of: NDArray[np.intp]
    """`(triangles, 3)`: each triangle's edges ab, bc, ca as rows of `edges`."""
    dominant: NDArray[np.intp]
    """Per vertex, its heaviest joint; -1 where none carries it."""

    @classmethod
    def from_model(cls, model: pmo.Pmo, joints: int) -> Surface:
        """The surface of `model` over `joints` joints."""
        positions: list[tuple[float, float, float]] = []
        influences = []
        triangles, group = [], []
        for group_index in range(len(model.groups())):
            base = len(positions)
            positions += model.positions(group_index)
            influences += model.influences(group_index)
            tris = model.triangles(group_index)
            triangles += [
                (base + first, base + second, base + third) for first, second, third in tris
            ]
            group += [group_index] * len(tris)
        tri = np.array(triangles, dtype=np.intp).reshape(-1, 3)
        sides = np.sort(np.stack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]], axis=1), axis=2)
        edges, inverse = np.unique(sides.reshape(-1, 2), axis=0, return_inverse=True)
        skin = fk.Skin(positions, influences, joints)
        return cls(
            skin,
            tri,
            np.array(group, dtype=np.intp),
            edges,
            inverse.reshape(-1, 3),
            skin.dominant(),
        )

    @cached_property
    def edge_group(self) -> NDArray[np.intp]:
        """Per edge, the group of a triangle it bounds."""
        out = np.zeros(len(self.edges), dtype=np.intp)
        out[self.edge_of.ravel()] = np.repeat(self.group, 3)
        return out

    def riding(self, joints: int) -> NDArray[np.bool_]:
        """Per vertex: whether some of its weight rides a joint at or past `joints`."""
        rides = (self.skin.weights > 0) & (self.skin.joints >= joints)
        return np.asarray(rides.any(axis=1), dtype=np.bool_)

    def growth(self, deform: NDArray[np.float64]) -> NDArray[np.float64]:
        """`(..., edges)`: how much each edge grew, in units, under `(..., joints, 4, 4)`."""
        rest = self.skin.positions
        posed = self.skin.apply(deform)
        first, second = self.edges.T
        before = np.linalg.norm(rest[first] - rest[second], axis=-1)
        grown: NDArray[np.float64] = (
            np.linalg.norm(posed[..., first, :] - posed[..., second, :], axis=-1) - before
        )
        return grown


@dataclass(frozen=True)
class Stretch:
    """One edge at one frame of one clip."""

    growth: float
    slot: int
    frame: int
    group: int
    joints: tuple[int, int]
    """The dominant joints of its two ends, lower first."""

    def __str__(self) -> str:
        first, second = self.joints
        return (
            f"{self.growth:.0f} units (slot {self.slot} frame {self.frame}, group {self.group}, "
            f"joints {first}-{second})"
        )


@dataclass(frozen=True)
class Swell:
    """One joint's size, its parents' included, at one frame of one clip."""

    size: float
    slot: int
    frame: int
    joint: int

    def __str__(self) -> str:
        return f"{self.size:.1f} times (slot {self.slot} frame {self.frame}, joint {self.joint})"


def samples(clip: Clip) -> list[int]:
    """The frames a clip is sampled at; none for a clip shorter than `MIN_FRAMES`."""
    last = frames(clip)
    return [int(last * fraction) for fraction in FRACTIONS] if last >= MIN_FRAMES else []


def worst(port: Port) -> list[Stretch]:
    """The most grown edge at each sample of each distinct clip, worst first."""
    out = []
    surface = port.surface
    for slot, clip in port.distinct():
        sample_frames = samples(clip)
        if not sample_frames:
            continue
        grown = surface.growth(fk.deform_matrices(port.rig, clip, sample_frames))
        for sample_index, frame in enumerate(sample_frames):
            edge = int(grown[sample_index].argmax())
            out.append(_stretch(surface, grown[sample_index, edge], slot, frame, edge))
    return sorted(out, key=lambda stretch: -stretch.growth)


def faces(port: Port, slot: int, frame: int) -> list[tuple[Stretch, float]]:
    """Each triangle's most grown edge at one frame, with its length ratio, worst first; rigid
    triangles are left out."""
    clip = port.clip(slot)
    if clip is None:
        raise ValueError(f"slot {slot} is empty in this port")
    surface = port.surface
    grown = surface.growth(fk.deform_matrices(port.rig, clip, frame))
    rest = surface.skin.positions
    out = []
    for sides in surface.edge_of:
        edge = int(sides[grown[sides].argmax()])
        if grown[edge] <= GROWTH_EPS:
            continue
        first, second = surface.edges[edge]
        before = float(np.linalg.norm(rest[first] - rest[second]))
        ratio = (before + grown[edge]) / before if before > GROWTH_EPS else float("inf")
        out.append((_stretch(surface, grown[edge], slot, frame, edge), ratio))
    return sorted(out, key=lambda row: -row[0].growth)


def branches(parents: Sequence[int], fork: int) -> dict[int, int]:
    """Joint -> the child of `fork` whose subtree holds it; joints at or above the fork are
    missing."""
    kids: dict[int, list[int]] = {}
    for index, parent in enumerate(parents):
        if parent >= 0:
            kids.setdefault(parent, []).append(index)
    out = {}
    for child in kids.get(fork, []):
        stack = [child]
        while stack:
            joint = stack.pop()
            out[joint] = child
            stack += kids.get(joint, [])
    return out


def tear(port: Port) -> Stretch | None:
    """The most grown edge whose ends ride different branches of the body fork; None when no
    edge crosses it."""
    surface = port.surface
    label = branches(port.parents, records.body_fork(port.parents))
    side = np.array([label.get(int(joint), -1) for joint in surface.dominant], dtype=np.intp)
    first, second = surface.edges.T
    cross = np.flatnonzero((side[first] >= 0) & (side[second] >= 0) & (side[first] != side[second]))
    if not len(cross):
        return None
    best: Stretch | None = None
    for slot, clip in port.distinct():
        sample_frames = samples(clip)
        if not sample_frames:
            continue
        grown = surface.growth(fk.deform_matrices(port.rig, clip, sample_frames))[:, cross]
        frame_index, edge_index = np.unravel_index(int(grown.argmax()), grown.shape)
        if best is None or grown[frame_index, edge_index] > best.growth:
            best = _stretch(
                surface,
                grown[frame_index, edge_index],
                slot,
                sample_frames[frame_index],
                int(cross[edge_index]),
            )
    return best


def _stretch(surface: Surface, growth: float, slot: int, frame: int, edge: int) -> Stretch:
    first, second = sorted(int(surface.dominant[vertex]) for vertex in surface.edges[edge])
    return Stretch(float(growth), slot, frame, int(surface.edge_group[edge]), (first, second))


# the joint correspondence


@dataclass(frozen=True)
class Correspondence:
    """Donor bone -> port joint, rebuilt from the two skeletons alone."""

    joint_of: dict[int, int]
    pad: int
    """Port joints above the image of the donor's root."""
    by_position: frozenset[int]
    """Bones outside the donor's root tree (the tail tip's chain): they survive, but their
    motion is not the donor's to compare."""

    @property
    def tree(self) -> dict[int, int]:
        """`joint_of` less the bones placed by position."""
        return {
            bone: joint for bone, joint in self.joint_of.items() if bone not in self.by_position
        }


def correspondence(donor: Skeleton, port: Skeleton) -> Correspondence:
    """The donor's tree matched down the port's from the root, children paired by bind offset;
    then each other donor root's tree from the port's root at its bind position, and any bone
    left over by bind position.

    The builder may put origin joints above the donor's root, so each joint down the port's
    lead chain is tried as the root's image and the best kept."""
    donor_children, port_children = _children(donor), _children(port)
    donor_offsets = np.array([bone.position for bone in donor.bones], dtype=np.float64).reshape(
        -1, 3
    )
    port_offsets = np.array([bone.position for bone in port.bones], dtype=np.float64).reshape(-1, 3)

    def walk(start: int, root: int = 0) -> dict[int, int]:
        out: dict[int, int] = {}
        todo = [(root, start)]
        while todo:
            donor_bone, port_joint = todo.pop()
            out[donor_bone] = port_joint
            used: set[int] = set()
            for child in donor_children.get(donor_bone, []):
                free = [joint for joint in port_children.get(port_joint, []) if joint not in used]
                if not free:
                    continue
                gap = [
                    float(np.abs(donor_offsets[child] - port_offsets[joint]).max())
                    for joint in free
                ]
                joint = free[int(np.argmin(gap))]
                if min(gap) < OFFSET_TOL:
                    used.add(joint)
                    todo.append((child, joint))
        return out

    best: dict[int, int] = {}
    pad = 0
    node = 0
    for depth in range(MAX_PAD if donor.bones and port.bones else 0):
        found = walk(node)
        if len(found) > len(best):
            best, pad = found, depth
        kids = port_children.get(node, [])
        if len(kids) != 1:
            break
        node = kids[0]
    donor_world = fk.Rig.from_skeleton(donor).bind_joints
    port_world = fk.Rig.from_skeleton(port).bind_joints
    taken = set(best.values())
    tree = set(best)
    for donor_root in donor_children.get(-1, []):
        free = [
            joint for joint in port_children.get(-1, []) if joint and joint not in taken
        ]  # joint 0 holds the pad
        gap = [float(np.linalg.norm(port_world[joint] - donor_world[donor_root])) for joint in free]
        if donor_root not in best and gap and min(gap) < OFFSET_TOL:
            found = walk(free[int(np.argmin(gap))], donor_root)
            best |= found
            taken |= set(found.values())
    for donor_bone in range(len(donor.bones)):
        if donor_bone in best:
            continue
        gap = np.linalg.norm(port_world - donor_world[donor_bone], axis=1)
        gap[list(taken)] = np.inf
        joint = int(gap.argmin()) if len(gap) else -1
        if joint >= 0 and gap[joint] < OFFSET_TOL:
            best[donor_bone] = joint
            taken.add(joint)
    return Correspondence(dict(sorted(best.items())), pad, frozenset(set(best) - tree))


def _children(skeleton: Skeleton) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for index, bone in enumerate(skeleton.bones):
        out.setdefault(bone.parent, []).append(index)
    return out


# the audit


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""


def audit(
    port: Port,
    donor: Skeleton | None = None,
    parts: Sequence[Part] = (),
    host: Port | None = None,
    species: int | None = None,
) -> list[Check]:
    """The engine's rules (`constraints`), then the port's own checks; `donor` adds whether its
    rig survived, `parts` (its groups as the port was built from them) whether every vertex
    kept its weights, `host` (the species' own PAC) whether its dropped tail finds a tip, and
    `species` (the host's) whether its walk gets anywhere. A warning passes and says why."""
    results = constraints.validate(port.model, port.skeleton, port.anim)
    out = []
    for code, (level, holds, _) in constraints.RULES.items():
        if code != "TEMPLATE":
            hits = [result.message for result in results if result.code == code]
            out.append(Check(holds, level == "warn" or not hits, "; ".join(hits)))

    parents, bone_count = port.parents, len(port.parents)
    covered = sum(count for _, count in constraints.runs(port.skeleton))
    out.append(
        Check(
            "animation partition vs FK walk (report)",
            True,
            f"partition {covered}, walk {bone_count}"
            + (
                f": joints {covered}..{bone_count - 1} get no bone section"
                if covered < bone_count
                else ""
            ),
        )
    )
    loc = _loc_joints(port)
    below = records.loc_below_fork(parents, loc)
    out.append(
        Check(
            "location channels vs the body fork (report)",
            True,
            f"fork {records.body_fork(parents)}, location on {_few(sorted(loc))}"
            + (f"; below it: {_few(below)}" if below else ""),
        )
    )
    surface = port.surface
    riding = surface.riding(port.animated)
    still = sorted(
        {int(joint) for joint in surface.skin.joints[riding].ravel() if joint >= port.animated}
    )
    out.append(
        Check(
            "little geometry on a joint the animation does not reach",
            riding.sum() <= STILL_SHARE * len(riding),
            f"{riding.sum()} of {len(riding)} vertices ride {_few(still)}",
        )
    )
    worst_tear = tear(port)
    out.append(
        Check(
            "clips do not tear the mesh across the body fork",
            worst_tear is None or worst_tear.growth < TEAR_LIMIT,
            "no edge crosses the fork" if worst_tear is None else str(worst_tear),
        )
    )
    worst_swell = swell(port)
    out.append(
        Check(
            "clips do not blow a joint up",
            worst_swell is None or worst_swell.size <= SWELL_LIMIT,
            "no size channels" if worst_swell is None else str(worst_swell),
        )
    )
    if host is not None:
        out.append(tip_check(port, host))
    if species is not None and (known := hosts.HOSTS.get(species)):
        out += [walk_check(port, walk) for walk in (known.walk, known.limp) if walk is not None]
    if donor is not None:
        out += _against(port, donor, parts)
    return out


def swell(port: Port) -> Swell | None:
    """The biggest a clip makes a joint that carries vertices, over the keys of its size channels;
    None where no clip has any."""
    skin = port.surface.skin
    drawn = np.unique(skin.joints[skin.weights > 0])
    worst_swell = None
    for slot, clip in port.distinct():
        keyed = sorted(
            {
                key.frame
                for track in clip.tracks
                for channel in track.channels
                if (channel_kind(channel.bit) or ("", 0))[0] == "size"
                for key in channel.keyframes
            }
        )
        if not keyed or not len(drawn):
            continue
        sizes = np.abs(port.rig.grown(fk.Curves(clip, port.rig).size(keyed)))[:, drawn].max(axis=-1)
        frame, joint = np.unravel_index(sizes.argmax(), sizes.shape)
        size = float(sizes[frame, joint])
        if worst_swell is None or size > worst_swell.size:
            worst_swell = Swell(size, slot, keyed[frame], int(drawn[joint]))
    return worst_swell


def tip_check(port: Port, host: Port) -> Check:
    """A host whose model has a tail tip (a chain at `params[1]` and mesh record 1) draws the
    port's mesh record 1 at the cut, and crashes the game without one: a port has its own chain,
    the map that carries it (`rig.tip_of`) and a mesh record 1 on that chain alone, or no chain and
    is never cut (`moves.sever_below`)."""
    name = "the host's dropped tail finds the port's tip (mesh record 1 and its map)"
    if len(host.model.meshes) < 2 or _tip(host)[0] is None:
        return Check(name, True, "the host drops no tail")
    tip, why = _tip(port)
    if tip is None:
        return Check(name, not why, why or "no tail tip: never cut")
    if len(port.model.meshes) < 2:
        return Check(name, False, "one mesh record: the dropped tail draws record 1")
    first = len(port.model.meshes[0].groups)
    joints = set(tip.joints)
    stray = [
        group_index
        for group_index in range(first, first + len(port.model.meshes[1].groups))
        if {
            joint
            for vertex_influences in port.model.influences(group_index)
            for joint, weight in vertex_influences
            if weight > 0
        }
        - joints
    ]
    if stray:
        return Check(name, False, f"mesh 1 groups {_few(stray)} ride joints off the tip")
    return Check(
        name,
        True,
        f"chain {_few(tip.joints)}, carriers {_few([carrier for _, carrier in tip.pairs])}",
    )


def walk_check(port: Port, walk: int) -> Check:
    """Whether the clip in an entry the host walks with (`hosts.HostRow.walk`, `limp`) goes
    forward, round after round."""
    name = f"the host gets there, walking by entry {walk}"
    if walk not in port.slots():
        return Check(name, False, f"entry {walk} is empty")
    (found,) = travel.measure(port.anim, port.skeleton, [walk])
    forward = round(found.carried[1])
    return Check(
        name,
        found.loop and forward > 0,
        f"entry {walk} goes {forward} forward in {found.frames} frames"
        + ("" if found.loop else " and plays once"),
    )


def _tip(port: Port) -> tuple[Tip | None, str]:
    """`rig.tip_of` of the port's skeleton, and why there is none."""
    try:
        tip = tip_of(port.skeleton)
    except ValueError as error:
        return None, str(error)
    return tip, ""


def _against(port: Port, donor: Skeleton, parts: Sequence[Part]) -> list[Check]:
    matching = correspondence(donor, port.skeleton)
    missing = [bone for bone in range(len(donor.bones)) if bone not in matching.joint_of]
    images = set(matching.joint_of.values())
    moved = [
        bone
        for bone, joint in matching.joint_of.items()
        if matching.joint_of.get(donor.bones[bone].parent, -1) != port.parents[joint]
        and (donor.bones[bone].parent >= 0 or port.parents[joint] in images)
    ]
    out = [
        Check(
            "every donor bone survives in the port's rig",
            not missing,
            f"missing {_few(missing)}"
            if missing
            else f"pad {matching.pad}, re-parented {_few(moved)}",
        )
    ]
    if not parts:
        return out
    per = [expected(part.influences, matching.joint_of) for part in parts]
    want = [
        vertex_weights
        for part_index in _built_order(port, per)
        for vertex_weights in per[part_index]
    ]
    got = [
        vertex_influences
        for group_index in range(len(port.model.groups()))
        for vertex_influences in port.model.influences(group_index)
    ]
    scores: Fidelity = compare(want, got)
    out.append(
        Check(
            "vertex count kept",
            scores.vertices == scores.expected,
            f"{scores.vertices}, donor {scores.expected}",
        )
    )
    if scores.vertices == scores.expected:
        out.append(
            Check(
                "every vertex keeps the donor's joints",
                not scores.wrong_set,
                f"{scores.wrong_set} differ",
            )
        )
        out.append(
            Check("weights within one u8 step", scores.within_step, f"worst {scores.max_error:.6f}")
        )
    return out


def _built_order(port: Port, per: Sequence[list[Weights]]) -> list[int]:
    """The parts in the port's group order (`mesh.split`); part order where that fails."""
    try:
        kept, ends = mesh.split(
            [[list(weights.items()) for weights in group_weights] for group_weights in per],
            _tip(port)[0],
        )
    except ValueError:
        return list(range(len(per)))
    return kept + ends


def _loc_joints(port: Port) -> set[int]:
    out: set[int] = set()
    for _, clip in port.distinct():
        for joint, track in enumerate(clip.tracks):
            for channel in track.channels:
                kind = channel_kind(channel.bit)
                if kind is not None and kind[0] == "loc" and channel.keyframes:
                    out.add(joint)
    return out


def _few(items: Sequence[int], limit: int = 8) -> str:
    shown = " ".join(map(str, items[:limit]))
    return shown + (f" (+{len(items) - limit})" if len(items) > limit else "") if items else "none"
