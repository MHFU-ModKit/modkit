# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A port's sequences (`mhfu_port.sequence`) as document edits, each as a sentence.

No toolkit: the Moves panel calls these through the workspace, one undo step per edit; a refusal
is a `ManifestError` saying why. A pair move may be a step but is never edited here: an edit
that would change its `after` is refused.
"""

from __future__ import annotations

from dataclasses import dataclass

from mhfu_port import behaviour, continuity, sequence
from mhfu_port.continuity import Ends
from mhfu_port.manifest import Manifest, ManifestError, Move, Steer

from mhfu_studio.monster import authoring, clips
from mhfu_studio.monster.document import PortDocument

#: the clip picker's orders: by fit after a clip, by the source numbers near it
ORDER_BY = (("fit", "Fits after"), ("near", "Neighbours"))


@dataclass(frozen=True)
class Step:
    """A move of a sequence as the strip and the bar show it."""

    name: str
    clip: str | None
    frames: int | None
    label: str
    own: bool


@dataclass(frozen=True)
class PickRow:
    """A clip of the manifest offered as a step."""

    name: str
    label: str
    frames: int | None
    fit: float | None
    """Degrees from the end of the clip before; None: not rated."""
    used: tuple[str, ...]


def used_in(manifest: Manifest, clip: str) -> list[str]:
    """The moves that play clip `clip`."""
    return [move_name for move_name, move_def in manifest.moves.items() if move_def.clip == clip]


def _place(manifest: Manifest, name: str) -> tuple[list[str], int]:
    """The steps of the sequence `name` is in, and its place among them."""
    steps = sequence.chain(manifest, sequence.head_of(manifest, name))
    return steps, steps.index(name)


def _own(manifest: Manifest, names: list[str]) -> None:
    for move_name in names:
        authoring.own(manifest, move_name)


def _clip(manifest: Manifest, clip: str) -> str:
    if clip not in manifest.clips:
        raise ManifestError(f"no clip {clip!r}")
    return clip


def append_step(doc: PortDocument, after_move: str, clip: str) -> str:
    """A new own move playing `clip`, handed to when `after_move` ends and handing on to what
    `after_move` handed to. It rides its sequence's head's carrier and stops for no wall."""
    manifest = doc.manifest
    _own(manifest, [after_move])
    _clip(manifest, clip)
    head = sequence.head_of(manifest, after_move)
    name = sequence.step_name(manifest, head)
    carrier = manifest.moves[head].carrier

    def add(manifest: Manifest) -> None:
        prev = manifest.moves[after_move]
        step = Move(clip=clip, after=prev.after, carrier=carrier, steer=Steer(walls=False))
        prev.after = name
        order = list(manifest.moves.items())
        order.insert(list(manifest.moves).index(after_move) + 1, (name, step))
        manifest.moves = dict(order)

    doc.edit(add)
    return f"moves.{name}: a step after {after_move}, playing {clip}"


def remove_step(doc: PortDocument, name: str) -> str:
    """Removes step `name`; the move before it hands to the move after it. Refused while a block
    or an effect names it, or two moves hand to it."""
    manifest = doc.manifest
    _own(manifest, [name])
    users = clips.move_users(manifest, name)
    before = [
        other_name for other_name, move_def in manifest.moves.items() if move_def.after == name
    ]
    if len(users) > len(before) or len(before) > 1:
        raise ManifestError(f"{name} is still used by {', '.join(users)}: change that first")
    _own(manifest, before)
    then = manifest.moves[name].after

    def drop(manifest: Manifest) -> None:
        for other_name in before:
            manifest.moves[other_name].after = None if then == other_name else then
        del manifest.moves[name]
        behaviour.drop_move(manifest, name)  # its node on the canvas

    doc.edit(drop)
    return f"moves.{name} removed" + (f"; {before[0]} hands to {then}" if before and then else "")


def move_step(doc: PortDocument, name: str, delta: int) -> str:
    """Swaps step `name` with the step `delta` (-1 or 1) places on; the names stay."""
    manifest = doc.manifest
    steps, index = _place(manifest, name)
    target = index + delta
    if abs(delta) != 1 or not 0 <= target < len(steps):
        raise ManifestError(f"{name} is already the {'first' if delta < 0 else 'last'} step")
    now = steps.copy()
    now[index], now[target] = now[target], now[index]
    tail = manifest.moves[steps[-1]].after
    then: dict[str, str | None] = {
        move_name: now[index + 1] for index, move_name in enumerate(now[:-1])
    }
    then[now[-1]] = None if tail is None else now[steps.index(tail)]
    changed = [
        move_name for move_name in steps if manifest.moves[move_name].after != then[move_name]
    ]
    _own(manifest, changed)

    def swap(manifest: Manifest) -> None:
        for move_name in changed:
            manifest.moves[move_name].after = then[move_name]

    doc.edit(swap)
    return f"{name} is now step {target + 1} of {len(steps)}"


def split(doc: PortDocument, name: str) -> str:
    """Ends the sequence before step `name`, which heads one of its own."""
    manifest = doc.manifest
    steps, index = _place(manifest, name)
    if index == 0:
        raise ManifestError(f"{name} already starts its sequence")
    _own(manifest, [steps[index - 1]])

    def cut(manifest: Manifest) -> None:
        manifest.moves[steps[index - 1]].after = None

    doc.edit(cut)
    return f"{name} starts a sequence of its own"


def set_clip(doc: PortDocument, name: str, clip: str) -> str:
    """Step `name` plays clip `clip`."""
    manifest = doc.manifest
    authoring.own(manifest, name)
    _clip(manifest, clip)

    def play(manifest: Manifest) -> None:
        manifest.moves[name].clip, manifest.moves[name].anim = clip, None

    doc.edit(play)
    return f"moves.{name} plays {clip}"


def pick_rows(
    manifest: Manifest, ends: Ends | None, after: str | None, order_by: str = "fit"
) -> list[PickRow]:
    """The manifest's clips as steps to put after clip `after`, best first by `order_by` (`BY`); in
    the manifest's order when nothing rates them. `ends`: the donor's end poses."""
    ids = {clip_name: clip.id for clip_name, clip in manifest.clips.items()}
    after_id = ids.get(after) if after is not None else None
    fit: dict[int, float] = {}
    if ends is not None and after_id is not None and after_id in ends.ids:
        fit = dict(continuity.fits_after(ends, after_id, itself=True))
    if after_id is None:
        order: list[int] = []
    elif order_by == "fit":
        order = list(fit)
    else:
        order = continuity.neighbours(after_id, ids.values())
    place = {clip_id: rank for rank, clip_id in enumerate(order)}
    names = sorted(manifest.clips, key=lambda clip_name: place.get(ids[clip_name], len(place)))
    return [
        PickRow(
            clip_name,
            manifest.clips[clip_name].label,
            manifest.clips[clip_name].frames,
            fit.get(ids[clip_name]),
            tuple(used_in(manifest, clip_name)),
        )
        for clip_name in names
    ]
