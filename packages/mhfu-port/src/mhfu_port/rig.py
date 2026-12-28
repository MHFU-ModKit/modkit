# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The skeleton a port ships, how the donor's bones land on its joints, and its tail tip.

MHFU's animation FK walks the animated joints in streams (the Tigrex: 31 body, 9 head, 5 tail),
each a contiguous run of joint indices named by `Bone.stream`; the joints past the animated count
take one more stream id. A parent keeps a lower index than its children.

A severable tail's tip is a second root chain at `params[1]`, past the animated joints: the
engine poses it from its own binds (`roots[1]`) and its dropped-tail object draws it as PMO mesh
record 1. While the tail is whole, each chain joint copies a live tail joint's pose (`Tip`).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Sequence
from dataclasses import dataclass

from mhp_formats import Vec3
from mhp_formats.skeleton import FU_MAGIC, Bone, Skeleton

from .fk import bind_world

__all__ = [
    "OFFSET_TOL",
    "Rig",
    "Tip",
    "from_donor",
    "from_host",
    "lead_origin",
    "partition",
    "reorder",
    "roots_of",
    "tip_of",
]

APPENDAGE_SHARE = 0.4
"""The largest share of the animated joints a head or tail stream may take."""

ORIGIN_EPS = 1.0
"""A joint this close to the model origin belongs to the leading origin chain."""

OFFSET_TOL = 0.5
"""Units two bind positions may differ by and still be the same joint."""


@dataclass(frozen=True)
class Tip:
    """A severable tail's tip chain and the live joints it rides while the tail is whole."""

    pairs: tuple[tuple[int, int], ...]
    """`(joint, carrier)`: the root, then the chain in index order. A joint that copies its
    carrier's pose skins as `carrier_skin · T(offset)`, which lays the tip on the stump."""
    offset: Vec3
    """`bind(carrier) - bind(joint)`, one for the whole chain; the root (no vertices) takes its
    first child's carrier."""

    @property
    def joints(self) -> list[int]:
        return [joint for joint, _ in self.pairs]


def tip_of(skeleton: Skeleton) -> Tip | None:
    """The chain rooted at `params[1]` and its carriers: the joints of the body tree at each
    chain joint's bind plus one offset. None without a second root there or with a bare root.

    Of several such offsets, the one whose carriers keep the chain's parent links and end the
    body's tree (a neck can mirror a short chain too); raises when none, or a tie, is left."""
    bone_count = len(skeleton.bones)
    root = skeleton.params[1] if len(skeleton.params) > 1 else 0
    if not 0 < root < bone_count or skeleton.bones[root].parent >= 0:
        return None
    parents = [bone.parent for bone in skeleton.bones]
    kids = _children(parents)
    chain = sorted(_subtree(kids, root))[1:]
    if not chain:
        return None
    bind = _bind_of(skeleton)
    live = sorted(_subtree(kids, 0))
    found: dict[tuple[int, ...], Vec3] = {}
    for joint in live:
        offset = _minus(bind[joint], bind[chain[0]])
        matches = [_joint_near(bind, live, _plus(bind[joint], offset)) for joint in chain]
        hit = tuple(joint for joint in matches if joint is not None)
        if len(hit) == len(chain):
            found[hit] = offset

    def fit(carriers: tuple[int, ...]) -> tuple[bool, bool]:
        carrier_of = dict(zip(chain, carriers, strict=True))
        linked = all(
            parents[carrier_of[joint]] == carrier_of[parents[joint]]
            for joint in chain
            if parents[joint] in carrier_of
        )
        ends = all(kid in carriers for carrier in carriers for kid in kids.get(carrier, ()))
        return linked, ends

    best = max(map(fit, found), default=None)
    picks = [candidate for candidate in found if fit(candidate) == best]
    if len(picks) != 1:
        why = "no one offset pairs" if not picks else f"{len(picks)} offsets pair"
        raise ValueError(f"{why} the tip chain {root}..{chain[-1]} with the body's joints")
    (pick,) = picks
    return Tip(((root, pick[0]), *zip(chain, pick, strict=True)), found[pick])


def _joint_near(bind: Sequence[Vec3], joints: Sequence[int], point: Vec3) -> int | None:
    """The joint of `joints` nearest `point` within `OFFSET_TOL`."""
    gap, joint = min(
        ((math.dist(bind[joint], point), joint) for joint in joints), default=(math.inf, -1)
    )
    return joint if gap < OFFSET_TOL else None


def _minus(left: Vec3, right: Vec3) -> Vec3:
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def _plus(left: Vec3, right: Vec3) -> Vec3:
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


@dataclass(frozen=True)
class Rig:
    skeleton: Skeleton
    """PAC entry 0 of the port; `params` are its roots, 0 and a tip's, the animated count."""
    parents: list[int]
    """Per output joint."""
    bind: list[Vec3]
    """Each output joint's bind position in model space (the FK of `skeleton`)."""
    streams: list[int]
    """Joints per MHFU animation stream, in joint order; the sum is the animated count."""
    joint_of: dict[int, int]
    """Donor bone -> output joint; empty on the host's rig."""
    lead_pad: int
    """Origin joints put in front of the donor's so its hip lands on the host's hip joint."""
    tip: Tip | None

    @property
    def animated(self) -> int:
        return sum(self.streams)


def from_donor(donor: Skeleton, host: Skeleton, animated: int) -> Rig:
    """Ship the donor's own skeleton: its bones up to the tail tip (`animated` of them, all without
    a tip) are split into streams read off its bone tree and reordered so each stream is a
    contiguous run.

    The host's overlay pins the hip to a joint index, the end of its leading origin chain, so
    the donor's shorter chain is padded to the same length. A second root (the tail tip's chain)
    stays unparented at `params[1]`, as on a native rig; raises for one anywhere else.
    """
    parents = [bone.parent for bone in donor.bones]
    if any(parent >= index for index, parent in enumerate(parents)):
        raise ValueError("a donor bone's parent does not come before it")
    roots = [index for index, parent in enumerate(parents) if index and parent < 0]
    if not roots:
        animated = len(parents)
    elif roots != [animated]:
        raise ValueError(
            f"donor roots at bones {roots}: only one, at the animated count {animated}, can be "
            "the tail tip's"
        )
    bind = bind_world(parents, [bone.position for bone in donor.bones])
    lead_pad = max(0, lead_origin(_bind_of(host)) - lead_origin(bind))

    streams, order = partition(parents, bind, animated)
    streams[0] += lead_pad
    joint_of = {old: new + lead_pad for new, old in enumerate(order)}
    out_parents = [index - 1 for index in range(lead_pad)]
    # the donor's root hangs off the pad; the tip's root stays a root
    out_parents += [
        parent + lead_pad if parent >= 0 else lead_pad - 1 if not new else -1
        for new, parent in enumerate(reorder(parents, order))
    ]

    shape = [Bone() for _ in range(lead_pad)]
    for old in order:
        bone = donor.bones[old]
        shape.append(Bone(scale=bone.scale, rotation=bone.rotation, position=bone.position))
    bones = _linked(shape, out_parents, streams)
    skeleton = Skeleton(bones, roots_of(out_parents), magic=FU_MAGIC)
    out_bind = bind_world(out_parents, [bone.position for bone in bones])
    return Rig(skeleton, out_parents, out_bind, streams, joint_of, lead_pad, tip_of(skeleton))


def roots_of(parents: Sequence[int]) -> list[int]:
    """The joints without a parent: a skeleton's `params`, each of which the engine walks."""
    return [joint for joint, parent in enumerate(parents) if parent < 0]


def from_host(host: Skeleton) -> Rig:
    """Ship the host's skeleton unchanged, for a moveset retargeted onto it; the streams are
    counted from its bones."""
    if len(host.params) < 2 or not 0 < host.params[1] <= len(host.bones):
        raise ValueError("the host skeleton names no animated joint count")
    streams = _streams_of(host.bones[: host.params[1]])
    if streams is None:
        raise ValueError("the host's animated joints are not contiguous stream runs")
    parents = [bone.parent for bone in host.bones]
    return Rig(copy.deepcopy(host), parents, _bind_of(host), streams, {}, 0, tip_of(host))


def partition(
    parents: Sequence[int], bind: Sequence[Vec3], animated: int
) -> tuple[list[int], list[int]]:
    """`(streams, order)`: joints per stream and the new -> old bone permutation that makes each
    stream a contiguous run: body, then head, then tail.

    The tail is the subtree holding the most -Z animated bone, the head the most +Z; a native
    rig comes back unchanged, a donor's head in mid order moves behind the body. Only whole
    subtrees move behind their parent, so a parent stays ahead of its children.
    """
    bone_count = len(parents)
    animated = max(0, min(animated, bone_count))
    identity = list(range(bone_count))
    if animated < 3:
        return [animated or bone_count], identity
    kids = _children(parents)
    limit = max(1, int(animated * APPENDAGE_SHARE))
    tail = _pick_appendage(parents, kids, bind, limit, set(), animated, head=False)
    head = _pick_appendage(parents, kids, bind, limit, tail, animated, head=True)
    if head & tail or len(head) + len(tail) >= animated:
        head = set()
    body = [index for index in range(animated) if index not in head and index not in tail]
    if not body:
        return [animated], identity
    streams = [len(body)] + [len(bones) for bones in (head, tail) if bones]
    return streams, body + sorted(head) + sorted(tail) + identity[animated:]


def reorder(parents: Sequence[int], order: Sequence[int]) -> list[int]:
    """The parent array after the new -> old permutation `order`."""
    pos = {old: new for new, old in enumerate(order)}
    return [pos.get(parents[old], -1) for old in order]


def lead_origin(bind: Sequence[Vec3]) -> int:
    """How many leading joints sit at the model origin: the structural root chain."""
    count = 0
    for point in bind:
        if math.hypot(*point) >= ORIGIN_EPS:
            break
        count += 1
    return count


def _bind_of(skeleton: Skeleton) -> list[Vec3]:
    return bind_world(
        [bone.parent for bone in skeleton.bones], [bone.position for bone in skeleton.bones]
    )


def _linked(bones: list[Bone], parents: list[int], streams: list[int]) -> list[Bone]:
    """`bones` with parent, first child, next sibling and stream set; roots are no siblings."""
    stream = [stream for stream, count in enumerate(streams) for _ in range(count)]
    stream += [len(streams)] * (len(bones) - len(stream))
    child = [-1] * len(bones)
    sibling = [-1] * len(bones)
    last: dict[int, int] = {}
    for index, parent in enumerate(parents):
        if parent < 0:
            continue
        if parent in last:
            sibling[last[parent]] = index
        else:
            child[parent] = index
        last[parent] = index
    for index, bone in enumerate(bones):
        bone.parent, bone.child, bone.sibling, bone.stream = (
            parents[index],
            child[index],
            sibling[index],
            stream[index],
        )
    return bones


def _streams_of(bones: Sequence[Bone]) -> list[int] | None:
    """Joints per stream when the stream ids run 0, 1, 2... in joint order, else None."""
    counts: list[int] = []
    for bone in bones:
        if bone.stream == len(counts) - 1:
            counts[-1] += 1
        elif bone.stream == len(counts):
            counts.append(1)
        else:
            return None
    return counts or None


def _children(parents: Sequence[int]) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for index, parent in enumerate(parents):
        kids.setdefault(parent, []).append(index)
    return kids


def _subtree(kids: dict[int, list[int]], root: int) -> set[int]:
    out, stack = {root}, [root]
    while stack:
        for child in kids.get(stack.pop(), ()):
            out.add(child)
            stack.append(child)
    return out


def _appendage(
    parents: Sequence[int],
    kids: dict[int, list[int]],
    leaf: int,
    limit: int,
    taken: set[int],
    ceiling: int,
) -> set[int]:
    """The largest complete subtree above `leaf` that fits `limit`, stays below `ceiling` and
    misses `taken`. A partial one would leave the leaf's children ahead of it."""
    best = _subtree(kids, leaf)
    if len(best) > limit or max(best) >= ceiling:
        return set()
    current = leaf
    while parents[current] > 0:
        above = _subtree(kids, parents[current])
        if len(above) > limit or above & taken or max(above) >= ceiling:
            break
        current, best = parents[current], above
    return best


def _pick_appendage(
    parents: Sequence[int],
    kids: dict[int, list[int]],
    bind: Sequence[Vec3],
    limit: int,
    taken: set[int],
    ceiling: int,
    head: bool,
) -> set[int]:
    """The stream at one end of the body (the head at +Z, the tail at -Z), falling back to the
    most extreme multi-joint subtree when the extreme joint's own is a bare leaf."""
    pick = max if head else min
    live = [bone for bone in range(ceiling) if bone not in taken]
    if not live:
        return set()
    best = _appendage(
        parents, kids, pick(live, key=lambda bone: bind[bone][2]), limit, taken, ceiling
    )
    if len(best) >= 2:
        return best
    whole = (_subtree(kids, bone) for bone in range(1, ceiling) if parents[bone] >= 0)
    cands = [
        subtree
        for subtree in whole
        if 2 <= len(subtree) <= limit and max(subtree) < ceiling and not subtree & taken
    ]
    if not cands:
        return best
    return pick(cands, key=lambda subtree: pick(bind[bone][2] for bone in subtree))
