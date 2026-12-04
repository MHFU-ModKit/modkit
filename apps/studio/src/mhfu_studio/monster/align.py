# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The host action's expectations and the port's clip on one frame axis.

A move pairs a host behaviour pair, which owns the hitbox, damage and effects, with a clip, which
only paints the animation; it works when the clip's contact lands where the handler looks. Five
facts decide that: the cursor frames the handler tests (a gate past the clip's end never runs),
the attacks the host's animation events spawn at a frame of the entry the clip plays in, what ends
the action (the clip, or the frame budget), the effects it spawns at the HOST's bone numbers, and
the measured dwell (a pair the census saw never entered survives one tick).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Sized
from dataclasses import dataclass, field

from mhfu.em.intel import PairIntel, SpeciesIntel
from mhfu.findings import Finding, Level
from mhfu_port import layout
from mhfu_port.manifest import Manifest

from mhfu_studio.monster import species

GATE = "gate"
WINDOW = "window"
EFFECT = "effect"
OURS = "ours"
IMPACT = "impact"
"""Marker kinds, in the order a timeline stacks them."""

IMPACT_TOLERANCE = 2.0
"""Frames an impact may sit off a tested frame: within one dispatch at speeds 2.0 to 2.4."""


@dataclass
class PortRig:
    """The skeleton the port ships: `driven` joints some clip animates, `vertices` per joint."""

    bone_count: int
    driven: set[int] | None = None
    vertices: dict[int, int] = field(default_factory=dict)

    def describe(self, bone: int) -> str:
        if not 0 <= bone < self.bone_count:
            return f"joint {bone} does not exist on this rig ({self.bone_count} joints)"
        vertex_count = self.vertices.get(bone, 0)
        bits = [f"joint {bone}", f"{vertex_count} vertices" if vertex_count else "no geometry"]
        if self.driven is not None:
            bits.append("driven" if bone in self.driven else "NOT ANIMATED")
        return ", ".join(bits)


@dataclass
class Marker:
    """A frame on the timeline, in the clip's own frames; `unreachable` past the clip's end."""

    frame: float
    kind: str
    label: str
    detail: str = ""
    unreachable: bool = False


@dataclass
class Alignment:
    move: str
    main: int
    sub: int
    clip: str | None = None
    slot: int | None = None
    frames: int | None = None
    """The clip's last keyframe, from the build when one was given."""
    impact: float | None = None
    markers: list[Marker] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    headline: str = ""
    pair: PairIntel | None = None

    @property
    def errors(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.level == "warning"]

    @property
    def gates(self) -> list[float]:
        """Every frame the handler or the clip's entry events name, of either kind."""
        return sorted({marker.frame for marker in self.markers if marker.kind in (GATE, WINDOW)})

    def marker_map(self) -> dict[float, str]:
        out: dict[float, str] = {}
        for marker in self.markers:
            out[marker.frame] = (
                f"{out[marker.frame]} {marker.label}" if marker.frame in out else marker.label
            )
        return out

    def report(self) -> str:
        clip = f"  clip {self.clip}" if self.clip else ""
        lines = [f"{self.move} -> ({self.main},{self.sub}){clip}", f"  {self.headline}"]
        return "\n".join(lines + [f"  {finding}" for finding in self.findings])

    def _add(self, level: Level, code: str, message: str) -> None:
        self.findings.append(Finding(level, code, message, self.move))


def align(
    manifest: Manifest,
    move: str,
    intel: SpeciesIntel | None = None,
    clip_frames: int | None = None,
    rig: PortRig | None = None,
    ids: Mapping[int, int] | None = None,
) -> Alignment:
    """What the host pair of `move` expects, against its clip in the anim `ids` (MHP3rd id ->
    anim, a layout's) or its pin gives it; `clip_frames` from the build wins over the
    manifest's `frames`, since a rebuild moves clips."""
    move_def = manifest.moves.get(move)
    if move_def is None:
        raise KeyError(
            f"no move named {move!r} (have: {', '.join(sorted(manifest.moves)) or 'none'})"
        )
    if move_def.pair is None:
        raise KeyError(f"{move!r} is an own move: it rides no host action")
    clip_def = manifest.clips.get(move_def.clip) if move_def.clip else None
    return align_pair(
        manifest,
        *move_def.pair,
        intel,
        move=move,
        clip=move_def.clip,
        slot=layout.where(clip_def, ids or {}) if clip_def else move_def.anim,
        clip_frames=clip_frames
        if clip_frames is not None
        else (clip_def.frames if clip_def else None),
        impact=clip_def.impact_frame if clip_def else None,
        allow_unentered=move_def.allow_unentered,
        rig=rig,
    )


def align_pair(
    manifest: Manifest,
    main: int,
    sub: int,
    intel: SpeciesIntel | None = None,
    move: str | None = None,
    clip: str | None = None,
    slot: int | None = None,
    clip_frames: int | None = None,
    impact: float | None = None,
    allow_unentered: bool = False,
    rig: PortRig | None = None,
) -> Alignment:
    """The same for a pair not bound yet: choosing the pair is the authoring act."""
    alignment = Alignment(move or f"({main},{sub})", main, sub, clip, slot, clip_frames, impact)
    if intel is None:
        alignment.headline = (
            f"no action data for {species.label(manifest.port.host_species)}, so nothing is known"
            f" about ({main},{sub})."
        )
        alignment._add("warning", "INTEL_ABSENT", alignment.headline)
        _impact_marker(alignment)
        return alignment
    alignment.pair = intel.pair(main, sub)
    _census(alignment, intel, allow_unentered)
    if alignment.pair is None:
        alignment.headline = (
            f"({main},{sub}) is in neither the overlay's jump tables nor the census, so there "
            "is nothing to check the clip against."
        )
        _events(alignment, intel)
        _impact_marker(alignment)
        _our_effects(alignment, manifest, move, rig)
        return alignment
    _gates(alignment, alignment.pair)
    _events(alignment, intel)
    _ends_on(alignment, alignment.pair)
    _effects(alignment, alignment.pair, rig)
    _our_effects(alignment, manifest, move, rig)
    _impact_marker(alignment)
    alignment.headline = _headline(alignment)
    return alignment


def own_moves(manifest: Manifest) -> list[str]:
    """The moves riding no host pair, which `align_all` skips: an own move plays its own attacks."""
    return sorted(name for name, move_def in manifest.moves.items() if move_def.pair is None)


def align_all(
    manifest: Manifest,
    intel: SpeciesIntel | None = None,
    clip_frames: Mapping[int, int] | None = None,
    rig: PortRig | None = None,
    ids: Mapping[int, int] | None = None,
    moves: Sequence[str] | None = None,
) -> list[Alignment]:
    """`moves` (default: every move) but the own moves; `clip_frames` maps slot to last
    keyframe, `ids` as `align`."""
    out = []
    skipped = set(own_moves(manifest))
    for name in sorted(manifest.moves) if moves is None else moves:
        if name in skipped:
            continue
        move_def = manifest.moves.get(name)
        clip_def = manifest.clips.get(move_def.clip) if move_def and move_def.clip else None
        slot = None if clip_def is None else layout.where(clip_def, ids or {})
        end = None if clip_frames is None or slot is None else clip_frames.get(slot)
        out.append(align(manifest, name, intel, end, rig, ids))
    return out


def _census(alignment: Alignment, intel: SpeciesIntel, allow_unentered: bool) -> None:
    binding = intel.bindable(alignment.main, alignment.sub, override=allow_unentered)
    pair_intel = alignment.pair
    if pair_intel is not None and pair_intel.never_entered:
        alignment._add(
            "warning" if allow_unentered else "error",
            "NEVER_ENTERED",
            f"the game was watched and never enters ({alignment.main},{alignment.sub}): its code "
            "waits for "
            "something nothing set up and returns at once, so forced, the move lasts one tick "
            "and the clip restarts from frame 0 twice a second. 411 of 411 did."
            + ("  (allow_unentered is set, so this is your call.)" if allow_unentered else ""),
        )
        return
    if pair_intel is not None and pair_intel.measured:
        travel = (
            ""
            if pair_intel.move_per_tick is None
            else f", travelling {pair_intel.move_per_tick:.0f} u/tick"
        )
        alignment._add(
            "info",
            "DWELL",
            f"the game entered ({alignment.main},{alignment.sub}) {pair_intel.entered} time(s) on "
            "its own and stayed "
            f"{pair_intel.dwell_ticks:.1f} tick(s) ({pair_intel.dwell_ticks / 2:.1f} s at 2 "
            f"Hz){travel}",
        )
        if binding.code == "SHORT_DWELL":
            alignment._add("warning", "SHORT_DWELL", binding.reason)
        return
    if binding.code == "NO_HANDLER" and not binding.ok:
        alignment._add("error", "NO_HANDLER", binding.reason)
    why = f" ({intel.census_reason})" if intel.census_reason else ""
    alignment._add(
        "warning",
        "UNMEASURED",
        f"({alignment.main},{alignment.sub}) was never measured in the game{why}, so whether the "
        "game ever "
        "enters it is unknown, not never. Everything here is read from the code.",
    )


def _gates(alignment: Alignment, pair_intel: PairIntel) -> None:
    for frames, kind, what in (
        (pair_intel.fixed_event_frames, GATE, "hit check: the code waits for frame {:g}"),
        (pair_intel.fixed_window_frames, WINDOW, "a timing window opens or closes at {:g}"),
    ):
        for frame in sorted(set(frames)):
            past = alignment.frames is not None and frame > alignment.frames
            alignment.markers.append(
                Marker(float(frame), kind, f"{frame:g}", what.format(frame), past)
            )
    if pair_intel.handler is None:
        alignment._add(
            "warning",
            "INLINE_CASE",
            f"the dispatcher's case for ({pair_intel.main},{pair_intel.sub}) runs inline and calls "
            "no handler, so "
            "nothing offline can say what frames it tests.",
        )
        return
    if not alignment.gates:
        alignment._add(
            "info",
            "NO_FIXED_FRAMES",
            "this handler tests no fixed frame numbers, so the clip's internal timing is yours.",
        )
        return
    late = sorted(marker.frame for marker in alignment.markers if marker.unreachable)
    if late:
        plural = "s" if len(late) > 1 else ""
        alignment._add(
            "error",
            "GATE_BEYOND_CLIP",
            f"the handler tests frame{plural} {', '.join(f'{frame:g}' for frame in late)} but the "
            "clip ends at "
            f"{alignment.frames}: the cursor never gets there, so "
            + ("those branches never run" if plural else "that branch never runs")
            + ". A ported clip may be any length, but not shorter than the frames the handler "
            "names.",
        )


def _events(alignment: Alignment, intel: SpeciesIntel) -> None:
    """The attacks the host's animation events spawn in the entry the clip plays in. They are
    keyed by that entry, not by the pair, so they run for any clip there."""
    if alignment.slot is None:
        return
    if not intel.has_events:
        alignment._add(
            "info",
            "EVENTS_ABSENT",
            "this species document predates the animation events, so the attacks they spawn are "
            "not checked: rebuild it with `mhfu intel`.",
        )
        return
    entry = intel.events.get(alignment.slot)
    if entry is None or not entry.attacks:
        return
    ids_at_frame: dict[float, list[int | None]] = {}
    for spawn in entry.attacks:
        if spawn.frame is not None:
            ids_at_frame.setdefault(spawn.frame, []).append(spawn.id)
    for frame, ids in sorted(ids_at_frame.items()):
        detail = (
            f"the animation events of entry {alignment.slot} spawn attack "
            f"{', '.join(_ids(ids))} here"
        )
        past = alignment.frames is not None and frame > alignment.frames
        alignment.markers.append(Marker(frame, GATE, "atk" + ",".join(_ids(ids)), detail, past))
    unframed = sum(spawn.frame is None for spawn in entry.attacks)
    named = _ids(sum(ids_at_frame.values(), []))
    framed = (
        f"attack{_plural(named)} {', '.join(named)} at frame{_plural(ids_at_frame)} "
        f"{_gate_list(sorted(ids_at_frame))}"
    )
    alignment._add(
        "info",
        "EVENT_ATTACKS",
        f"entry {alignment.slot}'s animation events spawn "
        + (framed if ids_at_frame else "no attack at a known frame")
        + (
            f"{'; ' if ids_at_frame else ', '}{unframed} behind a frame read from data"
            if unframed
            else ""
        )
        + ", for whatever clip plays there.",
    )
    late = {
        frame: ids
        for frame, ids in ids_at_frame.items()
        if alignment.frames is not None and frame > alignment.frames
    }
    if late:
        gone = _ids(sum(late.values(), []))
        never = "those attacks never spawn" if len(gone) > 1 else "that attack never spawns"
        alignment._add(
            "error",
            "GATE_BEYOND_CLIP",
            f"entry {alignment.slot}'s animation events spawn attack{_plural(gone)} "
            f"{', '.join(gone)} at "
            f"frame{_plural(late)} {_gate_list(sorted(late))} but the clip ends at "
            f"{alignment.frames}: the "
            f"cursor never gets there, so {never}. A ported clip may be any length, but not "
            "shorter than the frames the events name.",
        )


def _plural(many: Sized) -> str:
    return "s" if len(many) > 1 else ""


def _ids(ids: Sequence[int | None]) -> list[str]:
    """Attack ids, each once, lowest first; `?` where the code computes one."""
    ordered = sorted(set(ids), key=lambda attack_id: (attack_id is None, attack_id or 0))
    return ["?" if value is None else str(value) for value in ordered]


def _ends_on(alignment: Alignment, pair_intel: PairIntel) -> None:
    if pair_intel.ends_on_clip:
        alignment._add(
            "info",
            "ENDS_ON_CLIP",
            "the action lasts as long as the clip does, so its total length is free; only the "
            "frames above are fixed.",
        )
        return
    if pair_intel.budget.gated:
        seeds = pair_intel.budget.phase0_seeds
        who = (
            "a slot-32 POST-hook can own the budget (phase 0 only consumes it)"
            if pair_intel.budget.post_hook_owns
            else "the handler RE-SEEDS the budget in its phase-0 block"
            + (f" with {', '.join(map(str, seeds))}" if seeds else "")
            + ", so a post-hook is overwritten one frame later"
        )
        alignment._add(
            "warning",
            "ENDS_ON_BUDGET",
            "this action ends on the frame BUDGET, not on the clip: a longer clip is cut off "
            "mid-play and a shorter one leaves the monster in the action after the animation "
            f"stops. The budget is settable: {who}.",
        )
        return
    end = pair_intel.ends_on or "unknown"
    alignment._add(
        "warning",
        "ENDS_ON_" + end.upper().replace("+", "_"),
        f"what ends this action reads as {end!r} rather than clip-done, so the clip's length is "
        "not simply free here.",
    )


def _effects(alignment: Alignment, pair_intel: PairIntel, rig: PortRig | None) -> None:
    if not pair_intel.effects:
        return
    unframed = sum(effect.frame is None for effect in pair_intel.effects)
    alignment._add(
        "info",
        "HOST_EFFECTS",
        f"the host handler spawns {', '.join(map(str, pair_intel.effects))}. "
        + (
            f"{unframed} of them name no frame, so WHEN it fires is not decidable offline."
            if unframed
            else "Every one names its frame."
        ),
    )
    for effect in pair_intel.effects:
        if effect.frame is None:
            continue
        past = alignment.frames is not None and effect.frame > alignment.frames
        detail = (
            f"the base monster spawns effect {effect.id} at its joint {effect.bone} on frame "
            f"{effect.frame}"
        )
        alignment.markers.append(
            Marker(float(effect.frame), EFFECT, f"fx{effect.id}", detail, past)
        )
        if past:
            alignment._add(
                "warning",
                "EFFECT_BEYOND_CLIP",
                f"effect {effect.id} fires at frame {effect.frame}, past this clip's last frame "
                f"({alignment.frames}): it never spawns.",
            )
    bones = sorted({effect.bone for effect in pair_intel.effects if effect.bone is not None})
    if rig is not None:
        for bone in bones:
            ids = ", ".join(str(effect.id) for effect in pair_intel.effects if effect.bone == bone)
            if not 0 <= bone < rig.bone_count:
                alignment._add(
                    "error",
                    "EFFECT_BONE_RANGE",
                    f"the host anchors effect(s) {ids} to its bone {bone}, and this port's rig "
                    f"has only {rig.bone_count} joints.",
                )
            elif rig.driven is not None and bone not in rig.driven:
                alignment._add(
                    "warning",
                    "EFFECT_BONE_UNDRIVEN",
                    f"bone {bone}, where the host anchors effect(s) {ids}, is driven by NO clip "
                    "on this rig: the effect would not follow the animal.",
                )
    if bones:
        where = "" if rig is None else "  On YOUR rig: " + "; ".join(map(rig.describe, bones)) + "."
        alignment._add(
            "warning",
            "EFFECT_BONES_ARE_THE_HOSTS",
            f"bone {', '.join(map(str, bones))} {'is' if len(bones) == 1 else 'are'} the HOST "
            "species' own: the same number on the port's rig lands somewhere else. Watch the "
            f"joint in the viewport and write the port's own recipe into [[effect]].{where}",
        )


def _our_effects(
    alignment: Alignment, manifest: Manifest, move: str | None, rig: PortRig | None
) -> None:
    for index, effect in enumerate(manifest.effects):
        if move is None or effect.move != move:
            continue
        past = alignment.frames is not None and effect.frame > alignment.frames
        bone_label = "" if rig is None else f" ({rig.describe(effect.bone)})"
        detail = (
            f"your port spawns effect {effect.id} at its joint {effect.bone} on frame "
            f"{effect.frame}{bone_label}"
        )
        alignment.markers.append(Marker(float(effect.frame), OURS, f"fx{effect.id}*", detail, past))
        if past:
            alignment._add(
                "warning",
                "OUR_EFFECT_BEYOND_CLIP",
                f"effect[{index}] fires at frame {effect.frame}, past the clip's last frame "
                f"({alignment.frames}).",
            )
        if rig is not None and not 0 <= effect.bone < rig.bone_count:
            alignment._add(
                "error",
                "OUR_EFFECT_BONE_RANGE",
                f"effect[{index}] names bone {effect.bone}; this rig has {rig.bone_count} joints.",
            )


def _impact_marker(alignment: Alignment) -> None:
    if alignment.impact is not None:
        detail = f"where your clip's own hit lands (clips.{alignment.clip}.impact_frame)"
        alignment.markers.append(Marker(float(alignment.impact), IMPACT, "impact", detail))


def _gate_list(gates: Sequence[float], cap: int = 6) -> str:
    return ", ".join(f"{frame:g}" for frame in gates[:cap]) + (" ..." if len(gates) > cap else "")


def nearest(gates: Sequence[float], impact: float) -> tuple[float, float]:
    """The checked frame closest to `impact`, and how far after it the impact lands."""
    near = min(gates, key=lambda frame: abs(frame - impact))
    return near, impact - near


@dataclass(frozen=True)
class Timing:
    """An impact against the checked frames, in a table cell's words."""

    text: str
    level: Level | None = None
    detail: str = ""


def timing(gates: Sequence[float], impact: float | None, frames: int | None) -> Timing:
    """`on time`, `6 late`, `checks 40, 70`; a check past the clip's last frame is the error."""
    if not gates:
        return Timing("–", None, "The code checks no fixed frame: the clip's timing is yours.")
    late = [frame for frame in gates if frames is not None and frame > frames]
    if late:
        return Timing(
            "clip too short",
            "error",
            f"The code checks frame {_gate_list(late)}, past the clip's last frame ({frames}):"
            " that branch never runs. Use a longer clip.",
        )
    if impact is None:
        return Timing(
            f"check {gates[0]:g}" + ("…" if len(gates) > 1 else ""),
            None,
            f"The code checks frame {_gate_list(gates)}. No impact frame yet: scrub to where the"
            " clip hits and Set impact in Timeline.",
        )
    near, gap = nearest(gates, impact)
    if abs(gap) <= IMPACT_TOLERANCE:
        return Timing("on time", None, f"The impact ({impact:g}) is on the {near:g} check.")
    word = "late" if gap > 0 else "early"
    return Timing(
        f"{abs(gap):.0f} {word}",
        "warning",
        f"The impact ({impact:g}) lands {abs(gap):.0f} frames {word} for the {near:g} check: the"
        " hit and the animation part company by that much.",
    )


def _headline(alignment: Alignment) -> str:
    """The handler's frames against the clip's impact, in one sentence."""
    gates = alignment.gates
    plural = "s" if len(gates) > 1 else ""
    if alignment.impact is None:
        if not gates:
            return (
                f"({alignment.main},{alignment.sub}) checks no fixed frames, so only the clip's "
                "length matters."
            )
        return (
            f"the base monster's code checks frame{plural} {_gate_list(gates)}; your clip has no "
            "impact"
            " frame yet: scrub to where it hits, set it in Timeline, and the gap is the answer."
        )
    if not gates:
        return (
            f"your clip's impact is at frame {alignment.impact:g}, and "
            f"({alignment.main},{alignment.sub}) checks no fixed"
            " frames: nothing has to line up."
        )
    near, gap = nearest(gates, alignment.impact)
    head = (
        f"the base monster's code checks frame{plural} {_gate_list(gates)}; your clip's impact is"
    )
    head += f" at frame {alignment.impact:g}"
    if abs(gap) <= IMPACT_TOLERANCE:
        return f"{head}, on the {near:g} check ({gap:+.1f})."
    side = "after" if gap > 0 else "before"
    alignment._add(
        "warning",
        "IMPACT_OFF_GATE",
        f"the impact lands {abs(gap):.1f} frame(s) {side} the nearest tested frame ({near:g}): "
        "the handler fires at ITS number, so the hit and the animation part company by that much.",
    )
    when = "late" if gap > 0 else "early"
    return f"{head}, {abs(gap):.1f} frame(s) {when} (the nearest check is {near:g})."
