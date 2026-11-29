# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Own moves as document edits (`mhfu_port.manifest.Move` without a pair): their fields, their
steer and their attack windows; and a drag on the Timeline's attack lanes, in clip frames.

No toolkit: the Moves panel and the Timeline call these through the workspace, one undo step
per edit; a refusal is a `ManifestError` saying why.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from mhfu_port.manifest import (
    MOVE_ATTACKS,
    AttackWindow,
    Manifest,
    ManifestError,
    Move,
    Steer,
)

from mhfu_studio.monster.document import PortDocument

#: the Move fields the Moves panel edits
FIELDS = ("clip", "length", "carrier", "host_attacks", "after", "label")
STEER_FIELDS = tuple(field.name for field in dataclasses.fields(Steer))
Part = Literal["new", "start", "end", "body"]
#: points from a window's edge that grab the edge rather than the span
EDGE_PX = 5.0


def own(manifest: Manifest, name: str) -> Move:
    move_def = manifest.moves.get(name)
    if move_def is None:
        raise ManifestError(f"no move {name!r}")
    if not move_def.own:
        raise ManifestError(
            f"{name} rides the base monster's ({move_def.main},{move_def.sub}): not an own move"
        )
    return move_def


def free_name(manifest: Manifest, base: str) -> str:
    """`base`, else `base_2`, `base_3` ...: a move name not taken."""
    suffix, name = 1, base
    while name in manifest.moves:
        suffix += 1
        name = f"{base}_{suffix}"
    return name


def new_move(doc: PortDocument, name: str, clip: str) -> str:
    """A new own move `[moves.<name>]` playing clip `clip`."""
    if name in doc.manifest.moves:
        raise ManifestError(f"moves.{name} already exists")

    def make(manifest: Manifest) -> None:
        manifest.moves[name] = Move(clip=clip)

    doc.edit(make)
    return f"moves.{name}: an own move on {clip}"


def _edit(doc: PortDocument, name: str, callback: Callable[[Move], object]) -> None:
    own(doc.manifest, name)
    doc.edit(lambda draft: callback(draft.moves[name]))


def set_fields(doc: PortDocument, name: str, **fields: Any) -> str:
    """`FIELDS` of own move `name`."""
    bad = sorted(set(fields) - set(FIELDS))
    if bad:
        raise ManifestError(f"not a move field: {', '.join(bad)}")
    if "carrier" in fields and fields["carrier"] is not None:
        fields["carrier"] = tuple(int(x) for x in fields["carrier"])

    def change(move_def: Move) -> None:
        for field, value in fields.items():
            setattr(move_def, field, value)

    _edit(doc, name, change)
    return f"moves.{name}: " + ", ".join(f"{field} = {value}" for field, value in fields.items())


def set_steer(doc: PortDocument, name: str, frames_hint: int = 1, **fields: Any) -> str:
    """`STEER_FIELDS` of own move `name`. Turning `fixed` on brings an angle (0) and `frames`
    (`frames_hint`, the clip's AI frames) with it, turning it off takes them away: the loader
    wants both with `fixed` and neither without."""
    bad = sorted(set(fields) - set(STEER_FIELDS))
    if bad:
        raise ManifestError(f"not a steer field: {', '.join(bad)}")

    def change(move_def: Move) -> None:
        steer = dataclasses.replace(move_def.steer, **fields)
        if steer.turn == "fixed":
            steer.angle = 0.0 if steer.angle is None else float(steer.angle)
            steer.frames = max(1, frames_hint) if steer.frames is None else steer.frames
        elif "turn" in fields:
            steer.angle = steer.frames = None
        if steer.turn not in ("hunter", "away"):
            steer.rate = None
        move_def.steer = steer

    _edit(doc, name, change)
    return f"moves.{name}.steer: " + ", ".join(
        f"{field} = {value}" for field, value in fields.items()
    )


def add_window(doc: PortDocument, name: str, window: AttackWindow) -> int:
    """Appends `window` to own move `name`'s attacks; its index."""
    new_index = len(own(doc.manifest, name).attacks)
    if new_index >= MOVE_ATTACKS:
        raise ManifestError(f"the move player holds {MOVE_ATTACKS} attacks a move: {name} has them")
    _edit(doc, name, lambda move: move.attacks.append(dataclasses.replace(window)))
    return new_index


def set_window(doc: PortDocument, name: str, index: int, **fields: Any) -> str:
    """Fields (`id`, `frame`, `end`, `label`) of attack `index` of own move `name`."""
    attacks = own(doc.manifest, name).attacks
    if not 0 <= index < len(attacks):
        raise ManifestError(f"{name} has no attack {index}")

    def change(move_def: Move) -> None:
        move_def.attacks[index] = dataclasses.replace(move_def.attacks[index], **fields)

    _edit(doc, name, change)
    return f"moves.{name} attack {index}: " + ", ".join(
        f"{field} = {value}" for field, value in fields.items()
    )


def remove_window(doc: PortDocument, name: str, index: int) -> str:
    attacks = own(doc.manifest, name).attacks
    if not 0 <= index < len(attacks):
        raise ManifestError(f"{name} has no attack {index}")
    _edit(doc, name, lambda move: move.attacks.pop(index))
    return f"moves.{name}: attack {index} removed"


def live(attacks: Sequence[AttackWindow], phase: float) -> list[int]:
    """The windows whose attack is out at clip frame `phase`: spawned, not yet ended (one
    without an end lives as its record says, here to the clip's end)."""
    return [
        index
        for index, attack in enumerate(attacks)
        if attack.frame <= phase and (attack.end is None or phase < attack.end)
    ]


@dataclass(frozen=True)
class Grab:
    """What a press on the attack lanes took: window `index` (None: a new one) by `part`, at
    clip frame `frame`."""

    index: int | None
    part: Part
    frame: float
    was: AttackWindow | None


class WindowDrag:
    """A drag on the Timeline's attack lanes, one lane per window and one to add on: a drag on
    the add lane draws a new window (a click: one without an end), an edge drags that edge, the
    span drags both; whole clip frames, inside the clip. `commit` takes the result on release;
    `preview` is what the lanes draw meanwhile."""

    def __init__(self, commit: Callable[[int | None, AttackWindow], object]) -> None:
        self._commit = commit
        self.grab: Grab | None = None
        self.preview: AttackWindow | None = None
        #: clip frames the lanes span, and the id a new window gets
        self.frames = 0
        self.id = 0

    def part_at(
        self, attacks: Sequence[AttackWindow], lane: int, frame: float, slop: float
    ) -> tuple[int | None, Part] | None:
        """What `frame` on `lane` grabs, `slop` frames from an edge counting as the edge."""
        if lane == len(attacks):
            return (None, "new") if lane < MOVE_ATTACKS else None
        if not 0 <= lane < len(attacks):
            return None
        attack = attacks[lane]
        end = self.frames if attack.end is None else attack.end
        if abs(frame - attack.frame) <= slop:
            return lane, "start"
        if abs(frame - end) <= slop:
            return lane, "end"
        if attack.frame < frame < end:
            return lane, "body"
        return None

    def press(self, attacks: Sequence[AttackWindow], lane: int, frame: float, slop: float) -> bool:
        """Starts a drag where `part_at` finds something; whether it did."""
        got = self.part_at(attacks, lane, frame, slop)
        if got is None or self.frames <= 0:
            return False
        index, part = got
        self.grab = Grab(index, part, frame, None if index is None else attacks[index])
        self.preview = self._moved(frame)
        return True

    def move(self, frame: float) -> None:
        if self.grab is not None:
            self.preview = self._moved(frame)

    def release(self, frame: float) -> bool:
        """Commits the drag; whether it changed anything."""
        grab = self.grab
        if grab is None:
            return False
        window = self._moved(frame)
        self.cancel()
        if window == grab.was:
            return False
        self._commit(grab.index, window)
        return True

    def cancel(self) -> None:
        self.grab, self.preview = None, None

    @property
    def dragging(self) -> bool:
        return self.grab is not None

    def _moved(self, frame: float) -> AttackWindow:
        grab = self.grab
        assert grab is not None
        frame_count = self.frames
        clamped = min(max(round(frame), 0), frame_count)
        if grab.part == "new" or grab.was is None:
            window_start, window_end = sorted(
                (min(max(round(grab.frame), 0), frame_count), clamped)
            )
            window_start = min(window_start, frame_count - 1)
            return AttackWindow(
                self.id, window_start, None if window_end <= window_start else window_end
            )
        window = grab.was
        if grab.part == "start":
            high = (frame_count if window.end is None else window.end) - 1
            return dataclasses.replace(window, frame=min(clamped, high))
        if grab.part == "end":
            return dataclasses.replace(window, end=max(clamped, window.frame + 1))
        span = 0 if window.end is None else window.end - window.frame
        start = min(
            max(window.frame + round(frame - grab.frame), 0), frame_count - 1 - max(span - 1, 0)
        )
        return dataclasses.replace(
            window, frame=start, end=None if window.end is None else start + span
        )
