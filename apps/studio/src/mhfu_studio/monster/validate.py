# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The checks on a port manifest that need evidence: the built PAC and the base monster's intel.

The loader refuses anything structural. What is left: an anim the build does not hold (a build
older than the manifest's clip layout) or holds an idle copy in (an older builder's filler), a
move on an action the census saw never entered (it lasts one tick), joint numbers off the
skeleton the port ships, and what the build refuses (the `problems` of mhfu-port's moves and
hit_tables). Missing evidence is said, never passed silently; a standing condition nobody fixes
in a port (no census, a guessed attack table) is info, so the problem count holds only problems.
The damage grid and the hit groups being shared with a native base monster is said where they are
edited, not here.

A finding names the control that fixes it (`FOCUS`, a key the Clips, Parts and Hitboxes panels
land on), or says what to do (`FIX`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence

from mhfu.em.intel import MIN_DWELL_TICKS, Handoff, SpeciesIntel
from mhfu.findings import Finding, Level
from mhfu_port import behaviour, donors, hit_tables, layout, moves, p3files
from mhfu_port import model as port_model
from mhfu_port.behaviour import KINDS, Behaviour, Rule
from mhfu_port.layout import Layout
from mhfu_port.manifest import (
    UNLIMITED_DIST,
    Hitbox,
    Hurtbox,
    Manifest,
    ManifestError,
    Move,
    Projectile,
    Shot,
    Source,
    launches,
)
from mhfu_port.problem import Problem
from mhfu_port.records import ANIM, GEO
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton

from mhfu_studio.monster import behaviour as graph
from mhfu_studio.monster import clips, species

#: the controls a finding lands on
PART_NAME, HURT_PART, HURT_JOINT, HURT_RADIUS, HURT_END, HURTBOXES, GRID = (
    "part name",
    "hurtbox part",
    "hurtbox joint",
    "hurtbox radius",
    "hurtbox far end",
    "hurtboxes",
    "damage grid",
)
HIT_JOINT, HIT_RADIUS, HIT_END, HIT_GROUP, ATTACK_STATS = (
    "hitbox joint",
    "hitbox radius",
    "hitbox far end",
    "hit group",
    "attack stats",
)
#: the Clips panel's
CLIP_NAME = "clip name"
#: the Moves panel's
MOVE_WINDOWS, MOVE_CLIP = "move windows", "move clip"
#: the Behaviour tab
BEHAVIOUR = "behaviour"
FOCUS = {
    "CLIP_SLOT_MISSING": CLIP_NAME,
    "CLIP_FRAMES_MISMATCH": CLIP_NAME,
    "CLIP_LOOP_MISMATCH": CLIP_NAME,
    "CLIP_IS_FILLER": CLIP_NAME,
    "LABEL_UNKEYED": CLIP_NAME,
    "HURTBOX_BONE_RANGE": HURT_JOINT,
    "HURTBOX_RADIUS": HURT_RADIUS,
    "HURTBOX_CAPSULE_NO_END": HURT_END,
    "HURTBOX_NO_PART": HURT_PART,
    "HURTBOX_PART_UNNAMED": PART_NAME,
    "HURTBOX_OVER_CAPACITY": HURTBOXES,
    "PART_INDEX_DUPLICATE": PART_NAME,
    "PARTS_UNNAMED": PART_NAME,
    "HITZONE_ALL_ZERO": GRID,
    "HITZONE_GRID_UNKNOWN": GRID,
    "HURTBOX_SET_UNKNOWN": HURTBOXES,
    "ATTACK_TABLE_UNKNOWN": HIT_GROUP,
    "HITBOX_BONE_RANGE": HIT_JOINT,
    "HITBOX_RADIUS": HIT_RADIUS,
    "HITBOX_CAPSULE_NO_END": HIT_END,
    "HITBOX_SET_UNKNOWN": HIT_GROUP,
    "HITBOX_OVER_CAPACITY": HIT_GROUP,
    "HITBOX_SET_UNUSED": HIT_GROUP,
    "HITBOX_SET_UNRIGGED": HIT_GROUP,
    "ATTACK_EMPTY": ATTACK_STATS,
    "OWN_WINDOW_PAST_CLIP": MOVE_WINDOWS,
}
#: where a hit table problem with no path of its own is said
TABLE_SECTIONS = {
    "ATTACK_TABLE_UNKNOWN": "hitbox",
    "HURTBOX_SET_UNKNOWN": "hurtbox",
    "HITZONE_GRID_UNKNOWN": "hitzone",
}
MANIFEST = "In the manifest file (ports/<name>.toml): "
BUILD = "Build the port again: mhfu-port build ports/<name>.toml."
FIX = {
    "SOURCE_FILES_UNEXPECTED": MANIFEST + "fix geo and anim in [source], or leave them out.",
    "PAC_ABSENT": BUILD,
    "PAC_UNREADABLE": BUILD,
    "EFFECT_BONE_RANGE": MANIFEST + "give the [[effect]] a joint of your skeleton.",
    "INTEL_ABSENT": "Nothing to change: measure the game with mhfu intel --log to check them.",
    "INTEL_WRONG_SPECIES": "Open the studio with your base monster's data (--intel).",
    "MOVE_PAIR_NO_HANDLER": "Pick another action for the move in Actions.",
    "MOVE_PAIR_UNOBSERVED": "Nothing to change: only a census says whether it is entered.",
    "MOVE_PAIR_NEVER_ENTERED": "Pick another action in Actions, or allow_unentered = true.",
    "MOVE_PAIR_SHORT_DWELL": "Pick another action in Actions.",
    "MOVE_PAIR_BUDGET_GATED": "Keep your clip within the action's timer, or hook the seam.",
    "MOVE_PAIR_PARKS": MANIFEST + "give the move after or hold_max in [moves].",
    "MOVE_BUDGET_ROOT_MOTION": "In Behaviour: wire the move's while playing to a time block.",
    "BEHAVIOUR_PATH_REFUSED": "Change the blocks on the path in Behaviour.",
    "BEHAVIOUR_OVER_CAP": "Delete a path in Behaviour: the game holds no more.",
    "MOVE_AFTER_ENGINE": "Nothing to change if you meant it.",
    "HITZONE_STATE_DUPLICATE": MANIFEST + "rename one [[hitzone]] state.",
    "HITZONE_STATE_COUNT": "Copy the base monster's damage grid again (Parts, More).",
    "HITBOX_UNCHECKED": "Nothing to change in your port: the base monster's data has no attacks.",
    "ATTACK_RECORD_UNKNOWN": MANIFEST + "delete this [[attack]].",
    "ATTACK_VOLUME_UNKNOWN": MANIFEST + "give the [[attack]] a hit group the base monster has.",
    "ATTACK_JOIN_INFERRED": "Nothing to change: only em75's attack join is traced in game.",
    "ATTACK_TABLE_UNKNOWN": "Open the studio with your base monster's data (--intel).",
    "HURTBOX_SET_UNKNOWN": "Pick a base monster whose hurtboxes are known.",
    "HITZONE_GRID_UNKNOWN": MANIFEST + "delete the [[hitzone]] states.",
    "OWN_ATTACKS_UNCHECKED": "Open the studio with your base monster's data (--intel).",
    "OWN_ATTACKS_BROUGHT": "Nothing to change: a wrong id fails the build.",
    "OWN_MOVE_REFUSED": "Change it in Moves: mhfu-port writes no moves module while it stands.",
    "HUB_PLAYS_A_MOVE": MANIFEST + "give a quiet [clips] entry that anim as its slot.",
}


def bone_count(pac: bytes) -> int:
    """Joints of the skeleton the built PAC ships."""
    found = (entry for entry in Pac.from_bytes(pac).entries if Skeleton.sniff(entry))
    skeleton = next(found, None)
    if skeleton is None:
        raise ValueError("no skeleton in this PAC")
    return len(Skeleton.from_bytes(skeleton).bones)


def _finding(
    level: Level,
    code: str,
    where: str,
    message: str,
    explicit_target: tuple[str, str | int] | None = None,
    focus: str | None = None,
) -> Finding:
    """`where` is `section` or `section.key` / `section[i]`; `target` is that as a tuple, or
    `explicit_target`; the control `focus`, else `FOCUS`'s, else what to do from `FIX`."""
    target: tuple[str, str | int] | None = explicit_target
    if explicit_target is None and "[" in where:
        section, index_text = where.rstrip("]").split("[")
        target = (section, int(index_text))
    elif explicit_target is None and "." in where:
        section, key = where.split(".", 1)
        target = (section, key)
    focus = FOCUS.get(code, "") if focus is None else focus
    return Finding(level, code, message, where, target, focus, FIX.get(code, ""))


def validate(
    manifest: Manifest,
    pac: bytes | None = None,
    intel: SpeciesIntel | None = None,
    placed: Layout | None = None,
) -> list[Finding]:
    """Every check; `pac` is the BUILT port, `placed` its layout (without it only pinned clips are
    found), `intel` the host species'."""
    sources = {} if placed is None else placed.entries
    return [
        *_settings(manifest),
        *_pac(manifest, pac, sources),
        *_moves(manifest, intel),
        *_behaviour(manifest),
        *own_moves(manifest, pac, intel, placed),
        *_hub(manifest, intel, sources),
        *_parts(manifest, intel),
        *_tables(manifest, intel),
        *_attacks(manifest, intel),
        *_projectiles(manifest),
    ]


def _projectiles(manifest: Manifest) -> list[Finding]:
    shots: list[tuple[str, Projectile | Shot]] = [
        (f"moves.{name}", shot)
        for name, move in manifest.moves.items()
        for shot in move.projectiles
    ]
    if manifest.brain is not None:
        shots += [
            (f"brain.projectiles.{key}", shot) for key, shot in manifest.brain.projectiles.items()
        ]
    return [
        _finding(
            "warning",
            "PROJECTILE_KIND_MESH",
            where,
            f"a mesh on the game's kind {shot.kind} changes what every monster of the quest throws:"
            " give the port a kind of its own in [projectile_kinds] and name it",
        )
        for where, shot in shots
        if isinstance(shot.kind, int) and shot.mesh is not None
    ]


def _settings(manifest: Manifest) -> list[Finding]:
    source = manifest.source
    if source.geo_override is None and source.anim_override is None:
        return []
    usual, got = p3files.files(Source(source.model)), p3files.files(source)
    if got == usual:
        return []
    return [
        _finding(
            "warning",
            "SOURCE_FILES_UNEXPECTED",
            "source",
            f"the original's geo/anim files are normally model+{GEO} / model+{ANIM} "
            f"({usual.geo}/{usual.anim}), got {got.geo}/{got.anim}",
        )
    ]


def _pac(manifest: Manifest, pac: bytes | None, sources: Mapping[int, int]) -> list[Finding]:
    if pac is None:
        if manifest.clips or manifest.hurtboxes or manifest.effects:
            return [
                _finding(
                    "warning",
                    "PAC_ABSENT",
                    "",
                    f"no built PAC: {len(manifest.clips)} clip(s), {len(manifest.hurtboxes)} "
                    "hurtbox(es) and "
                    f"{len(manifest.effects)} effect(s) were not checked against it.",
                )
            ]
        return []
    out = []
    try:
        table: Mapping[int, clips.Fingerprint] | None = clips.pac_clip_table(pac)
    except ValueError as error:
        out.append(_finding("error", "PAC_UNREADABLE", "", f"no clip table in the PAC: {error}"))
        table = None
    if table is not None:
        out += _clips(manifest, table, sources)
    fires = any(launches(move) for move in manifest.moves.values())
    if manifest.hurtboxes or manifest.effects or manifest.hitboxes or fires:
        try:
            pac_bones = bone_count(pac)
        except ValueError as error:
            out.append(_finding("error", "PAC_UNREADABLE", "", f"no skeleton in the PAC: {error}"))
        else:
            out += _bones(manifest, pac_bones)
    return out


def _clips(
    manifest: Manifest, table: Mapping[int, clips.Fingerprint], sources: Mapping[int, int]
) -> list[Finding]:
    out = []
    moved = {
        label.name: f" {label.message}"
        for label in clips.track_labels(manifest, table, sources=sources)
        if label.status in (clips.MOVED, clips.AMBIGUOUS)
    }
    idle = table.get(1)
    for name, clip in sorted(manifest.clips.items()):
        location = f"clips.{name}"
        slot = clips.anim_of(clip, sources)
        if slot is None and not sources:
            continue  # a name the packer places, and no layout to find it in
        if slot is None or slot not in table:
            where = f"clip {clip.id} is in no anim" if slot is None else f"anim {slot} is not"
            out.append(
                _finding(
                    "error",
                    "CLIP_SLOT_MISSING",
                    location,
                    f"{where} in this build, so forcing it reaches nothing: "
                    "rebuild the port from this manifest." + moved.get(name, ""),
                )
            )
            continue
        end, loop = table[slot]
        if clip.frames is not None and clip.frames != end:
            out.append(
                _finding(
                    "error",
                    "CLIP_FRAMES_MISMATCH",
                    location,
                    f"frames = {clip.frames} here, but anim {slot} of this build ends at {end}: "
                    "it holds a different clip." + moved.get(name, ""),
                )
            )
        if clip.loop is not None and clip.loop != loop:
            out.append(
                _finding(
                    "error",
                    "CLIP_LOOP_MISMATCH",
                    location,
                    f"loop = {clip.loop} here, but anim {slot} of this build has loop = {loop}",
                )
            )
        if idle is not None and slot != 1 and table[slot] == idle:
            out.append(
                _finding(
                    "warning",
                    "CLIP_IS_FILLER",
                    location,
                    f"anim {slot} is an idle copy ({idle[0]}f, loop={idle[1]}): forcing it "
                    "plays idle, which looks just like an override that did nothing.",
                )
            )
        if clip.label and not clip.labelled_build:
            out.append(
                _finding(
                    "warning",
                    "LABEL_UNKEYED",
                    location,
                    "the name records no build, and anim numbers change between builds: name it "
                    "again in Clips, which records the build.",
                )
            )
    return out


def _bones(manifest: Manifest, pac_bones: int) -> list[Finding]:
    out = []
    sides: list[tuple[str, Sequence[Hurtbox | Hitbox]]] = [
        ("hurtbox", manifest.hurtboxes),
        ("hitbox", manifest.hitboxes),
    ]
    for kind, vols in sides:
        for index, volume in enumerate(vols):
            location = f"{kind}[{index}]"
            if volume.is_marker:
                continue
            if not 0 <= volume.bone < pac_bones:
                out.append(
                    _finding(
                        "error",
                        f"{kind.upper()}_BONE_RANGE",
                        location,
                        f"joint {volume.bone} is not on your skeleton ({pac_bones} joints): a port "
                        "ships its "
                        "own skeleton, so a base monster's joint number does not carry over.",
                    )
                )
            if volume.radius <= 0:
                out.append(
                    _finding(
                        "error",
                        f"{kind.upper()}_RADIUS",
                        location,
                        f"radius {volume.radius:g}: it has no size",
                    )
                )
    for index, effect in enumerate(manifest.effects):
        if not 0 <= effect.bone < pac_bones:
            out.append(
                _finding(
                    "error",
                    "EFFECT_BONE_RANGE",
                    f"effect[{index}]",
                    f"joint {effect.bone} is not on your skeleton ({pac_bones} joints).",
                )
            )
    out.extend(
        _finding(
            "error",
            "LAUNCH_BONE_RANGE",
            f"moves.{name}.{key}[{index}]",
            f"joint {launch.bone} is not on your skeleton ({pac_bones} joints).",
        )
        for name, move in manifest.moves.items()
        for key, index, launch in launches(move)
        if not 0 <= launch.bone < pac_bones
    )
    return out


def _needs_budget(handoff: Handoff) -> bool:
    """An exit waiting on the run budget only the engine's translator provisions."""
    return any("budget" in guard for guard in handoff.guards)


def _reliable(handoff: Handoff) -> bool:
    """An exit gated only on the phase and the clip cursor, which always comes."""
    return all(
        guard.startswith(("phase", "cursor", "clip", "!cursor", "!clip"))
        for guard in handoff.guards
    )


def _moves(manifest: Manifest, intel: SpeciesIntel | None) -> list[Finding]:
    """The (main, sub) checks: static ones always, measured ones with a census. Only a pair the
    census measured as never entered is an error."""
    if not manifest.moves:
        return []
    host = manifest.port.host_species
    if intel is None:
        msg = (
            f"no action data for {species.label(host)}: {len(manifest.moves)} move(s) not checked."
        )
        return [
            _finding("warning", "INTEL_ABSENT", "moves", msg)
        ]  # no data at all, not only no census
    if intel.host_species != host:
        msg = (
            f"the action data is for {species.label(intel.host_species)}, but your base monster"
            f" is {species.label(host)}."
        )
        return [_finding("error", "INTEL_WRONG_SPECIES", "moves", msg)]
    out = []
    if not intel.has_census:
        why = intel.census_reason or "no census was attached"
        out.append(
            _finding(
                "info",
                "INTEL_ABSENT",
                "moves",
                f"nothing was measured in the game ({why}), so whether it ever enters these "
                f"{len(manifest.moves)} action(s) is unknown, not never.",
            )
        )
    for name, move_def in sorted(manifest.moves.items()):
        if move_def.main is None or move_def.sub is None:
            continue
        location = f"moves.{name}"
        pair = f"({move_def.main},{move_def.sub})"
        pair_intel = intel.pair(move_def.main, move_def.sub)
        if pair_intel is None:
            if intel.has_static and move_def.main in intel.enumerated_mains:
                bindable = intel.bindable(move_def.main, move_def.sub)
                out.append(_finding("error", "MOVE_PAIR_NO_HANDLER", location, bindable.reason))
            else:
                msg = f"nothing is known about action {pair}: not seen is not never entered."
                out.append(_finding("warning", "MOVE_PAIR_UNOBSERVED", location, msg))
            continue
        if intel.has_static and pair_intel.handler is None:
            msg = (
                f"action {pair} has no code of its own the studio can read: "
                "what it does is unknown."
            )
            out.append(_finding("warning", "MOVE_PAIR_NO_HANDLER", location, msg))
        if pair_intel.entered is None:
            if intel.has_census:
                msg = f"the game was measured for this monster, but action {pair} never came up."
                out.append(_finding("warning", "MOVE_PAIR_UNOBSERVED", location, msg))
        elif pair_intel.entered <= 0:
            allowed = move_def.allow_unentered
            out.append(
                _finding(
                    "warning" if allowed else "error",
                    "MOVE_PAIR_NEVER_ENTERED",
                    location,
                    f"the game was watched and never enters action {pair}: forced, it lasts one "
                    "tick and the clip restarts from frame 0 forever."
                    + (f" {pair_intel.note}" if pair_intel.note else "")
                    + (" Allowed by allow_unentered." if allowed else ""),
                )
            )
        elif pair_intel.dwell_ticks and pair_intel.dwell_ticks < MIN_DWELL_TICKS:
            out.append(
                _finding(
                    "warning",
                    "MOVE_PAIR_SHORT_DWELL",
                    location,
                    f"action {pair} lasts only {pair_intel.dwell_ticks:.1f} ticks even when the "
                    "game picks "
                    "it itself.",
                )
            )
        if intel.has_static and pair_intel.handler is not None:
            out += _chain(manifest, name, pair_intel.next)
            if (
                move_def.clip is not None
                and pair_intel.ends_on == "budget"
                and pair_intel.budget.gated
            ):
                seeds = pair_intel.budget.phase0_seeds
                how = (
                    f"Its phase-0 block re-seeds it with {list(seeds)}, so a slot-32 post-hook "
                    "cannot raise it; use the slot-29 seam."
                    if seeds
                    else "A slot-32 post-hook owns the budget, so it can be raised."
                )
                out.append(
                    _finding(
                        "warning",
                        "MOVE_PAIR_BUDGET_GATED",
                        location,
                        f"action {pair} ends on a timer, not with the clip, so a longer clip of "
                        f"yours is cut short. {how}",
                    )
                )
    return out


def _hub(
    manifest: Manifest, intel: SpeciesIntel | None, sources: Mapping[int, int]
) -> list[Finding]:
    """The hub plays its own anim once an own move is over: a move's clip there, unless pinned,
    was put there by the layout and shows as that move, without its attacks."""
    host = manifest.port.host_species
    pair = moves.hub(host)
    known = None
    if intel is not None and intel.host_species == host and pair is not None:
        known = intel.pair(*pair)
    pinned = {clip.slot for clip in manifest.clips.values()}
    out = []
    for action in known.a1 if known is not None else ():
        entry = layout.action(host, action)
        users = sorted(
            name
            for name, move_def in manifest.moves.items()
            if move_def.played
            and move_def.clip is not None
            and manifest.clips[move_def.clip].id == sources.get(entry)
        )
        if users and entry not in pinned:
            msg = f"the hub {pair} plays anim {entry} between moves, and it holds {users[0]}'s clip"
            out.append(_finding("warning", "HUB_PLAYS_A_MOVE", f"moves.{users[0]}", msg))
    return out


def own_moves(
    manifest: Manifest, pac: bytes | None, intel: SpeciesIntel | None, placed: Layout | None
) -> list[Finding]:
    """What the moves module refuses (`mhfu_port.moves.problems` against the layout `placed`
    and the PAC's clips and effect model), and a window that ends past its clip."""
    mine = sorted(
        (move_name, move_def) for move_name, move_def in manifest.moves.items() if move_def.played
    )
    table: Mapping[int, clips.Fingerprint] = {}
    meshes = None
    if pac is not None:
        try:
            table = clips.pac_clip_table(pac)
            meshes = port_model.effect_meshes(Pac.from_bytes(pac))
        except ValueError:
            pass  # `_pac` says so
    attacks = intel.attacks if intel is not None and intel.attacks.present else None
    host = manifest.port.host_species
    out = []
    attacking = any(move_def.attacks for _, move_def in mine)
    if attacking and donors.game(manifest.source.game).brings_records:
        attacks = None
        msg = "the port brings attack records of its own: only the build checks the moves' ids."
        out.append(_finding("info", "OWN_ATTACKS_BROUGHT", "moves", msg))
    elif attacking and attacks is None:
        msg = f"no attack data for {species.label(host)}: own moves' attack ids are not checked."
        out.append(_finding("warning", "OWN_ATTACKS_UNCHECKED", "moves", msg))
    lay = _layout(manifest, table, placed)
    ids = {attack.id for _, move_def in mine for attack in move_def.attacks}
    known = (
        None
        if attacks is None
        else {attack_id for attack_id in ids if attacks.records_for([attack_id], host)}
    )
    unknown = (
        set()
        if placed is not None and placed.entries
        else {move_name for move_name, move_def in mine if _named_only(manifest, move_def)}
    )
    judged = {
        move_name: move_def
        for move_name, move_def in manifest.moves.items()
        if move_name not in unknown
    }
    refused = moves.problems(_among(manifest, judged), lay, known, meshes)
    out += [
        _refusal(manifest, problem)
        for problem in refused
        if problem.code != "BEHAVIOUR_REFUSED"  # `_behaviour` says it
    ]
    for name, move_def in mine:
        entry = (
            lay.entry(manifest.clips[move_def.clip]) if move_def.clip is not None else move_def.anim
        )
        frames = lay.frames.get(entry) if entry is not None else None
        for index, attack in enumerate(move_def.attacks):
            if (
                frames is not None
                and attack.frame < frames
                and attack.end is not None
                and attack.end > frames
            ):
                msg = (
                    f"attack {index} ends at frame {attack.end}, past the clip's {frames}: the "
                    "move ends"
                    " it first."
                )
                out.append(_finding("warning", "OWN_WINDOW_PAST_CLIP", f"moves.{name}", msg))
    return out


def _among(manifest: Manifest, kept: Mapping[str, Move]) -> Manifest:
    """`manifest` with the moves `kept` only, and the graph playing no other."""
    behaviour_graph = manifest.behaviour
    blocks = {
        block_id: dataclasses.replace(
            blk, play=[move_name for move_name in blk.play if move_name in kept]
        )
        for block_id, blk in behaviour_graph.blocks.items()
    }
    nodes = {
        move_name: node for move_name, node in behaviour_graph.moves.items() if move_name in kept
    }
    return dataclasses.replace(manifest, moves=dict(kept), behaviour=Behaviour(blocks, nodes))


def _layout(
    manifest: Manifest, table: Mapping[int, clips.Fingerprint], placed: Layout | None
) -> Layout:
    """What the studio knows of the build: `placed` (else the pins), less the entries the PAC
    lacks, with the PAC's clip lengths (else the manifest's)."""
    known = placed if placed is not None and placed.entries else layout.pinned(manifest)
    entries = {slot: cid for slot, cid in known.entries.items() if not table or slot in table}
    given = {
        clip.slot: clip.frames
        for clip in manifest.clips.values()
        if clip.slot is not None and clip.frames
    }
    frames = {slot: frame_count for slot, (frame_count, _) in table.items()} or given
    return Layout(entries, capacity=known.capacity, frames=frames)


def _refusal(manifest: Manifest, problem: Problem) -> Finding:
    """A move's problem lands on it, on its windows or its clip; the flinch's on Behaviour."""
    path, target, focus = problem.path, None, ""
    if path[:1] == ("moves",) and len(path) > 1 and path[1] in manifest.moves:
        target = ("moves", path[1])
        if path[2:3] == ("attack",):
            focus = MOVE_WINDOWS
        elif problem.code == "CLIP_NO_ENTRY":
            focus = MOVE_CLIP
    elif path == ("rule",):
        target, focus = ("behaviour", ""), BEHAVIOUR
    return _finding("error", "OWN_MOVE_REFUSED", problem.where, problem.text, target, focus)


def _named_only(manifest: Manifest, move_def: Move) -> bool:
    """A clip the packer places: without a layout nobody knows its anim."""
    clip = manifest.clips.get(move_def.clip or "")
    return clip is not None and clip.slot is None


def _rules(manifest: Manifest) -> list[Rule]:
    """What the graph compiles to; none when it does not (`_behaviour` says why)."""
    try:
        return behaviour.compile(manifest)
    except ManifestError:
        return []


def _behaviour(manifest: Manifest) -> list[Finding]:
    """What `compile` refuses: the blocks of a bad path, and more than the seam holds."""
    by_reason: dict[str, list[str]] = {}
    for index, why in behaviour.refused(manifest).items():
        by_reason.setdefault(why, []).append(index)
    out = [
        _finding(
            "error",
            "BEHAVIOUR_PATH_REFUSED",
            f"behaviour blocks {', '.join(ids)}",
            why,
            ("block", ids[0]),
            BEHAVIOUR,
        )
        for why, ids in by_reason.items()
    ]
    cap = graph.capped(manifest)
    if not out and cap is None:
        try:
            behaviour.compile(manifest)
        except ManifestError as error:
            cap = str(error)  # the board's counters or signals
    if cap is not None:
        out.append(
            _finding("error", "BEHAVIOUR_OVER_CAP", "behaviour", cap, ("behaviour", ""), BEHAVIOUR)
        )
    return out


def _chain(manifest: Manifest, name: str, nxt: tuple[Handoff, ...] | None) -> list[Finding]:
    """A forced pair that never ends by itself, and a declared `after` the engine does not take."""
    move_def = manifest.moves[name]
    location, pair = f"moves.{name}", f"({move_def.main},{move_def.sub})"
    out = []
    declared = move_def.after is not None or move_def.hold_max is not None
    budget_only = (
        bool(nxt) and any(map(_needs_budget, nxt or ())) and not any(map(_reliable, nxt or ()))
    )
    if nxt is not None and not declared:
        if not nxt:
            out.append(
                _finding(
                    "warning",
                    "MOVE_PAIR_PARKS",
                    location,
                    f"action {pair} never ends by itself: forced from a script, the monster "
                    "stays in it. Give the move `after` or `hold_max`.",
                )
            )
        elif budget_only:
            other = sorted({handoff.reason for handoff in nxt if not _needs_budget(handoff)})
            situational = (
                f" Its other exit(s), {', '.join(other)}, are situational." if other else ""
            )
            out.append(
                _finding(
                    "warning",
                    "MOVE_PAIR_PARKS",
                    location,
                    f"action {pair} ends when its run timer runs out, which the game sets on the "
                    "way in and a script does not: forced, it stays in its last step with its hit "
                    f"spent.{situational} Give the move `after` or `hold_max`.",
                )
            )
    if budget_only and move_def.clip is not None:
        timed = [
            rule
            for rule in _rules(manifest)
            if rule.from_move == name
            and rule.min_frames > 0
            and not (rule.receding or rule.closing)
            and rule.dist == (0.0, UNLIMITED_DIST)
        ]
        if not timed:
            out.append(
                _finding(
                    "warning",
                    "MOVE_BUDGET_ROOT_MOTION",
                    location,
                    f"action {pair} runs until the clip has travelled far enough, and clip "
                    f"{move_def.clip!r} is yours: if it does not travel, the action never ends. "
                    "Wire "
                    f"this move's while playing to a {KINDS['played_for'].title!r} block that "
                    "plays a move, or give the clip travel.",
                )
            )
    if nxt and move_def.after is not None and move_def.after in manifest.moves:
        previous = manifest.moves[move_def.after]
        engine = sorted({pair for handoff in nxt for pair in handoff.targets})
        if (previous.main, previous.sub) not in engine:
            took = " / ".join(f"({main},{sub})" for main, sub in engine)
            out.append(
                _finding(
                    "info",
                    "MOVE_AFTER_ENGINE",
                    location,
                    f"after = {move_def.after} ({previous.main},{previous.sub}), but the game "
                    "itself goes from "
                    f"{pair} to {took}. Fine if meant.",
                )
            )
    return out


def _parts(manifest: Manifest, intel: SpeciesIntel | None) -> list[Finding]:
    out = []
    by_index: dict[int, list[str]] = {}
    for name, part in sorted(manifest.parts.items()):
        by_index.setdefault(part.index, []).append(name)
    for part_index, names in sorted(by_index.items()):
        if len(names) > 1:
            out.append(
                _finding(
                    "error",
                    "PART_INDEX_DUPLICATE",
                    "parts",
                    f"{', '.join(map(repr, names))} all name breakable part {part_index}: two "
                    "parts that "
                    "are secretly one.",
                    ("part", part_index),
                )
            )
    named = {part.index for part in manifest.parts.values()}
    for index, hurtbox in enumerate(manifest.hurtboxes):
        location = f"hurtbox[{index}]"
        if hurtbox.part is None:
            msg = (
                "no `part`, so it ships as part 0 and a hit here counts toward part 0. The"
                " damage row, `hitzone_row`, is another field."
            )
            out.append(_finding("warning", "HURTBOX_NO_PART", location, msg))
        elif manifest.parts and hurtbox.part not in named:
            msg = f"breakable part {hurtbox.part} has no name in [parts]."
            out.append(_finding("warning", "HURTBOX_PART_UNNAMED", location, msg))
        if hurtbox.is_capsule and hurtbox.far is None:
            msg = 'shape = "capsule" but no `to`: say which you mean.'
            out.append(_finding("error", "HURTBOX_CAPSULE_NO_END", location, msg))
    for index, zone in enumerate(manifest.hitzones):
        if not any(value for row in zone.rows for value in row):
            msg = "every percentage is 0: a monster nothing can hurt."
            out.append(_finding("warning", "HITZONE_ALL_ZERO", f"hitzone[{index}]", msg))
    names = [zone.name for zone in manifest.hitzones]
    for zone_name in sorted({zone_name for zone_name in names if names.count(zone_name) > 1}):
        msg = f"two states are both called {zone_name!r}; the engine picks a state by index."
        out.append(_finding("error", "HITZONE_STATE_DUPLICATE", "hitzone", msg))
    parts_intel = intel.parts if intel is not None else None
    if (
        manifest.hitzones
        and parts_intel is not None
        and parts_intel.has_grid
        and len(manifest.hitzones) != parts_intel.state_count
    ):
        msg = (
            f"{len(manifest.hitzones)} state(s) here but the base monster has "
            f"{parts_intel.state_count}: an extra "
            "one is never used."
        )
        out.append(_finding("warning", "HITZONE_STATE_COUNT", "hitzone", msg))
    if manifest.hurtboxes and not manifest.parts:
        msg = f"{len(manifest.hurtboxes)} hurtbox(es) and no [parts] naming their parts."
        used = sorted({hurtbox.part for hurtbox in manifest.hurtboxes if hurtbox.part is not None})
        target, focus = (("part", used[0]), PART_NAME) if used else (("hurtbox", 0), HURT_PART)
        out.append(_finding("warning", "PARTS_UNNAMED", "parts", msg, target, focus))
    return out


def _tables(manifest: Manifest, intel: SpeciesIntel | None) -> list[Finding]:
    """What `hit_tables.problems` refuses; data the intel does not have is not judged."""
    if not hit_tables.has_tables(manifest):
        return []
    unread = set()
    if intel is None or not intel.attacks.present:
        unread.add("ATTACK_TABLE_UNKNOWN")  # HITBOX_UNCHECKED says it
    if intel is None or not intel.parts.present:
        unread |= {"HURTBOX_SET_UNKNOWN", "HITZONE_GRID_UNKNOWN"}
    out = []
    for problem in hit_tables.problems(manifest, hit_tables.host(intel)):
        if problem.code in unread:
            continue
        where, target = problem.where, None
        match problem.path:
            case ("set", int(index)):
                where, target = "hitbox", ("set", index)
            case ("hurtbox", int(index)):
                where, target = "hurtbox", ("hurtbox", index)
            case ():
                where = TABLE_SECTIONS[problem.code]
        out.append(_finding("error", problem.code, where, problem.text, target))
    return out


def _attacks(manifest: Manifest, intel: SpeciesIntel | None) -> list[Finding]:
    """Advice on hitboxes and attacks: what builds but does nothing, or is a guess."""
    if not (manifest.hitboxes or manifest.attacks):
        return []
    host = manifest.port.host_species
    out = []
    for index, hitbox in enumerate(manifest.hitboxes):
        if hitbox.is_capsule and hitbox.far is None:
            msg = 'shape = "capsule" but no `to`: say which you mean.'
            out.append(_finding("error", "HITBOX_CAPSULE_NO_END", f"hitbox[{index}]", msg))
    for index, attack in enumerate(manifest.attacks):
        if attack.is_empty:
            msg = f"attack {attack.id} changes no stat, so it does nothing."
            out.append(_finding("warning", "ATTACK_EMPTY", f"attack[{index}]", msg))
    attacks = intel.attacks if intel is not None else None
    if attacks is None or not attacks.present:
        msg = (
            f"no attack data for {species.label(host)}: hit groups, attack ids and sizes are "
            "not checked, and Send hitboxes to game refuses until there is."
        )
        out.append(_finding("warning", "HITBOX_UNCHECKED", "hitbox", msg))
        return out
    for set_index in sorted({hitbox.set for hitbox in manifest.hitboxes}):
        host_set = attacks.set(set_index)
        target = ("set", set_index)
        if host_set is None:
            continue  # `_tables` says so
        if not host_set.rigged:
            msg = (
                f"hit group {set_index} is on no joint in the base monster (the attack's own "
                "place): a "
                "joint here changes nothing."
            )
            out.append(_finding("info", "HITBOX_SET_UNRIGGED", "hitbox", msg, target))
        if not attacks.attacks_using(set_index) and not any(
            attack.volume == set_index for attack in manifest.attacks
        ):
            msg = f"no attack uses hit group {set_index}: an [[attack]] can point one at it."
            out.append(_finding("warning", "HITBOX_SET_UNUSED", "hitbox", msg, target))
    if attacks.join != "measured":
        msg = (
            f"for {species.label(host)} the link from code to attack table is {attacks.join}, not"
            " measured: which hit group an action uses is a guess here."
        )
        out.append(_finding("info", "ATTACK_JOIN_INFERRED", "hitbox", msg))
    return out


def report(findings: list[Finding]) -> str:
    if not findings:
        return "OK: no findings."
    counts = {
        level: sum(finding.level == level for finding in findings)
        for level in ("error", "warning", "info")
    }
    tail = (
        f"{len(findings)} finding(s): {counts['error']} error, {counts['warning']} warning, "
        f"{counts['info']} info"
    )
    return "\n".join([*map(str, findings), "", tail])
