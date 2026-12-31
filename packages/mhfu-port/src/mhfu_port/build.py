# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Building a port's model PAC: its donor's monster (`donors`), fitted to the host's frame, in the
host's PAC."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from mhp_formats import Vec3, fu, pmo
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

from . import constraints, donors, effects, mesh, projectiles
from .data import Data
from .layout import Layout
from .manifest import Manifest
from .mesh import Skinned
from .model import ANIMATION, MODEL, SKELETON, TEXTURES
from .rig import Rig

__all__ = ["Built", "Fitted", "Host", "Summary", "build", "host", "pac"]


@dataclass(frozen=True)
class Host:
    """The MHFU model PAC the port rides."""

    pac: Pac
    skeleton: Skeleton
    anim: fu.Anim


@dataclass(frozen=True)
class Fitted:
    """A donor's monster on its host's frame: what `build` packs."""

    rig: Rig
    skinned: Sequence[Skinned]
    scale: Vec3
    textures: bytes | None
    """A TMH; None keeps the host's."""
    anim: fu.Anim
    layout: Layout
    clips: int
    """The donor's distinct clips."""
    effects: effects.Effects | None
    """What its projectiles are drawn from."""
    tail: bytes = b""
    """What follows the PAC's last entry."""
    notes: tuple[str, ...] = ()
    """What of the donor did not carry over."""


@dataclass(frozen=True)
class Summary:
    """What a build came to."""

    lead_pad: int
    streams: tuple[int, ...]
    groups: int
    vertices: int
    clips: int
    """The donor's distinct clips."""
    placed: int
    """The clips in an executor entry."""
    entries: int
    """The executor entries the port plays: its host's, and those it brings the action rows of."""
    size: int
    host_size: int

    def text(self) -> str:
        """What is drawn, what plays, and the size against the host's."""
        return "\n".join(
            (
                f"streams {'+'.join(map(str, self.streams))}, lead pad {self.lead_pad}",
                f"{self.groups} groups, {self.vertices} vertices, {self.clips} clips, "
                f"{self.placed} in {self.entries} executor entries",
                f"{self.size} bytes, host {self.host_size} ({self.size - self.host_size:+d})",
            )
        )


@dataclass(frozen=True)
class Built:
    pac: bytes
    summary: Summary
    layout: Layout
    rig: Rig
    effect_slots: Mapping[str, int] = field(default_factory=dict)
    """`effects.Placed.slots`."""
    glow_mesh: int | None = None
    """The model's mesh that is drawn additively."""
    notes: tuple[str, ...] = ()
    """`Fitted.notes`."""


def host(port_manifest: Manifest, data: Data) -> Host:
    """The host species' model PAC."""
    pac = Pac.from_bytes(data.mhfu.read(port_manifest.port.host_frame))
    entry = pac.entries
    return Host(
        pac=pac,
        skeleton=Skeleton.from_bytes(entry[SKELETON]),
        anim=fu.Anim.from_bytes(entry[ANIMATION]),
    )


def pac(frame: Pac, rig: Rig, model: pmo.Pmo, textures: bytes | None, anim: fu.Anim) -> bytes:
    """`frame` with the port's skeleton, PMO, textures and animation in their entries.

    Raises `constraints.ConstraintError` where they break an engine rule."""
    constraints.check(model, rig.skeleton, anim)
    entries = list(frame.entries)
    entries[SKELETON] = rig.skeleton.to_bytes()
    entries[MODEL] = model.to_bytes()
    if textures is not None:
        entries[TEXTURES] = textures
    entries[ANIMATION] = anim.to_bytes()
    return Pac(entries, frame.align, frame.tail).to_bytes()


def build(port_manifest: Manifest, data: Data) -> Built:
    """The model PAC of a port as `donors.Donor.prepared` leaves it: one built before that lacks the
    lifted copies of jumps its own moves play."""
    frame = host(port_manifest, data)
    monster = donors.of_port(port_manifest).read(port_manifest.source, data)
    fitted = monster.fitted(port_manifest, frame)
    parts = [skinned.part for skinned in fitted.skinned]
    model = mesh.build(fitted.skinned, fitted.scale, tip=fitted.rig.tip)
    placed = effects.put(
        frame.pac,
        port_manifest.effect_meshes,
        fitted.effects,
        projectiles.drawn(port_manifest),
        projectiles.flying(port_manifest),
    )
    around = replace(placed.pac, tail=fitted.tail)
    out = pac(around, fitted.rig, model, fitted.textures, fitted.anim)
    summary = Summary(
        lead_pad=fitted.rig.lead_pad,
        streams=tuple(fitted.rig.streams),
        groups=len(parts),
        vertices=sum(len(part.positions) for part in parts),
        clips=fitted.clips,
        placed=len(fitted.layout.entries),
        entries=fitted.layout.capacity,
        size=len(out),
        host_size=len(frame.pac.to_bytes()),
    )
    return Built(
        out,
        summary,
        fitted.layout,
        fitted.rig,
        placed.slots,
        len(model.meshes) - 1 if any(part.glow for part in parts) else None,
        fitted.notes,
    )
