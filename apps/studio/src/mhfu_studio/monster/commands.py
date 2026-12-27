# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The `studio port` commands (scene, clips, align, check, hit, push, rate, pick), `studio
render monster` and `studio render sheets`."""

from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu.files import em_label
from mhfu.writes import Refused
from mhfu_port import data

from mhfu_studio.cli import Groups
from mhfu_studio.harness import flags
from mhfu_studio.shell import places

if TYPE_CHECKING:
    from mhfu.em.intel import SpeciesIntel
    from mhfu.findings import Finding
    from mhfu_port.data import Data
    from mhfu_port.hit_tables import Host
    from mhfu_port.manifest import Manifest

    from mhfu_studio.monster.inputs import Built
    from mhfu_studio.monster.render.sheets import Index


VIEWS = ("front", "back", "side", "other_side", "three", "top")
SHADINGS = ("textured", "flat", "vgroup")


def register(groups: Groups) -> None:
    """Adds this area's commands; nothing heavy may be imported at module level."""
    _render(groups)
    parser = groups.port.add_parser("scene", help="what is in a monster PAC, a port or its donor")
    parser.add_argument("target", type=Path, help="a model PAC, or a port manifest")
    parser.add_argument("--pac", type=Path, help="the built PAC (default: build it in memory)")
    parser.add_argument("--side", choices=("port", "source"), default="port")
    parser.add_argument("--em-id", type=int, help="the donor's em id, for a bare MHP3rd PAC")
    parser.add_argument("--clips", action="store_true", help="list every clip")
    parser.add_argument("--groups", action="store_true", help="list every mesh group")
    parser.add_argument("--slot", type=int, help="pose this clip and report what moved")
    parser.add_argument("--frame", type=float, help="frame for --slot (default: mid-clip)")
    parser.add_argument("--top", type=int, default=6)
    data.add_arguments(parser)
    parser.set_defaults(run=run_scene)

    parser = groups.port.add_parser("clips", help="slot coverage and label health of a port")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--pac", type=Path, help="the built PAC (default: build it in memory)")
    parser.add_argument("--slots", action="store_true", help="one line per slot")
    parser.add_argument("--import-labels", type=Path, metavar="FILE", help="`N -> text` lines")
    parser.add_argument(
        "--labels-from", metavar="BUILD", help="the build those labels were made on"
    )
    parser.add_argument("--overwrite", action="store_true", help="replace labels already there")
    parser.add_argument("--all-slots", action="store_true", help="also label non-CARRIED slots")
    parser.add_argument("--write", action="store_true", help="save the manifest (default: report)")
    data.add_arguments(parser)
    parser.set_defaults(run=run_clips)

    parser = groups.port.add_parser("align", help="the host action's frames against a port's clips")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--move", help="one move (default: all)")
    parser.add_argument("--pair", metavar="M,S", help="a pair not bound yet")
    parser.add_argument("--slot", type=int, help="with --pair: the clip slot to align")
    parser.add_argument("--impact", type=float, help="with --pair: the clip's contact frame")
    parser.add_argument("--pac", type=Path, help="a built PAC, for the clips' real lengths")
    parser.add_argument("--species", type=int, help="read another overlay's pairs (not re-hosting)")
    _intel_arguments(parser)
    data.add_arguments(parser)
    parser.set_defaults(run=run_align)

    parser = groups.port.add_parser("check", help="check a port against its build and host intel")
    parser.add_argument("manifest", type=Path, nargs="+")
    parser.add_argument("--pac", type=Path, help="the built PAC (default: build it in memory)")
    parser.add_argument("--no-pac", action="store_true", help="skip the build and its checks")
    parser.add_argument("--strict", action="store_true", help="warnings fail too")
    _intel_arguments(parser)
    data.add_arguments(parser)
    parser.set_defaults(run=run_check)

    parser = groups.port.add_parser(
        "rate", help="rate a port: static checks, sheets, live fights; one scorecard"
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--parts",
        type=_parts,
        default=("static", "render", "live"),
        metavar="P,P,..",
        help="static, render, live (default: all)",
    )
    parser.add_argument("--lanes", type=_ints, default=(4, 5), metavar="N,N", help="default: 4,5")
    parser.add_argument("--runs", type=int, default=5, help="live runs (default: 5)")
    parser.add_argument("--max-runs", type=int, default=9, help="most runs when undecided")
    parser.add_argument(
        "--out", type=Path, help="never a repository (default: ~/.cache/modkit/ratings)"
    )
    parser.add_argument("--against", type=Path, metavar="CARD", help="compare with this card")
    parser.add_argument("--partial", action="store_true", help="an incomplete part is no exit 2")
    parser.add_argument("--scenarios", type=Path, help="default: scenarios/ beside ports/")
    parser.add_argument(
        "--original", type=Path, metavar="DIR", help="hit censuses of the original's fights"
    )
    _intel_arguments(parser)
    data.add_arguments(parser)
    parser.set_defaults(run=run_rate)

    parser = groups.port.add_parser("pick", help="the clips of a rated port for a person to rate")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, help="the ratings (default: ~/.cache/modkit/ratings)")
    parser.set_defaults(run=run_pick)

    parser = groups.port.add_parser("hit", help="export a port's hit tables as its Lua module")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("-o", "--out", type=Path, help="default: ./<name>_hit.lua")
    parser.add_argument("--print", action="store_true", help="print the module instead")
    parser.add_argument("--deploy", action="store_true", help="copy it to the memory stick")
    parser.add_argument(
        "--library", type=Path, help="the mhfu_port.lua to sync (default: checkout)"
    )
    parser.add_argument("--capacity", type=int, help="host set record count (default: intel)")
    _intel_arguments(parser)
    data.add_arguments(parser)
    parser.set_defaults(run=run_hit)

    parser = groups.port.add_parser("push", help="write a port's hit tables into the running game")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--dry", action="store_true", help="list the writes, touch nothing")
    _intel_arguments(parser)
    data.add_arguments(parser)
    parser.set_defaults(run=run_push)


def _render(groups: Groups) -> None:
    parser = groups.render.add_parser(
        "monster", help="a monster PAC or a port, posed, to PNGs and statistics goldens"
    )
    parser.add_argument("target", type=Path, help="a model PAC, or a port manifest")
    parser.add_argument("--pac", type=Path, help="the built PAC (default: build it in memory)")
    parser.add_argument("--side", choices=("port", "source"), default="port")
    parser.add_argument("--em-id", type=int, help="the donor's em id, for a bare MHP3rd PAC")
    parser.add_argument("--clip", help="a clip name or slot (default: the viewport's opening pose)")
    parser.add_argument("--slot", type=int, help="the clip in this slot")
    parser.add_argument("--frames", type=_floats, metavar="F,F,..", help="default: mid-clip")
    parser.add_argument("--frame", type=float, help="one frame")
    parser.add_argument(
        "--bind", action="store_true", help="the bind pose: it cannot show skinning"
    )
    parser.add_argument("--view", type=_views, default=("three",), metavar="V,V,..")
    parser.add_argument("--shading", choices=SHADINGS, default="textured")
    parser.add_argument("--wireframe", action="store_true")
    parser.add_argument("--in-place", action="store_true", help="hold the clip's travel at frame 0")
    parser.add_argument("--no-bones", action="store_true", help="hide the joint overlay")
    parser.add_argument("--no-grid", action="store_true", help="hide the ground plane")
    parser.add_argument(
        "--hilite", type=_ints, default=(), metavar="J,J,..", help="paint joints red"
    )
    parser.add_argument(
        "--only", choices=("tagged", "rest"), help="draw only --hilite, or the rest"
    )
    parser.add_argument("--severed", action="store_true", help="the stump: the tail tip hidden")
    data.add_arguments(parser)
    flags.add_flags(parser)
    parser.set_defaults(run=run_render)

    parser = groups.render.add_parser(
        "sheets", help="a port against its donor, a contact sheet per clip, to OUT/sheets"
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--pac", type=Path, help="the built PAC (default: build it in memory)")
    parser.add_argument("--out", type=Path, required=True, help="never a repository")
    parser.add_argument(
        "--derived",
        action="store_true",
        help="derive the own moves first: derived slots get a donor row (minutes on a big brain)",
    )
    parser.add_argument("--samples", type=int, default=flags.SAMPLES, help="MSAA samples")
    data.add_arguments(parser)
    parser.set_defaults(run=run_sheets)


def _floats(text: str) -> tuple[float, ...]:
    return tuple(float(piece) for piece in text.split(",") if piece.strip())


def _ints(text: str) -> tuple[int, ...]:
    return tuple(int(piece) for piece in text.split(",") if piece.strip())


def _views(text: str) -> tuple[str, ...]:
    got = tuple(piece.strip() for piece in text.split(",") if piece.strip())
    bad = [piece for piece in got if piece not in VIEWS]
    if bad or not got:
        raise argparse.ArgumentTypeError(f"views are {', '.join(VIEWS)}; got {text!r}")
    return got


def run_render(args: argparse.Namespace) -> int:
    from mhfu_studio.monster.core.scene import Scene
    from mhfu_studio.monster.render import shots

    flags.check_args(args)
    if args.clip is not None and args.slot is not None:
        raise ValueError("--clip and --slot both name the clip: give one")
    if args.frames is not None and args.frame is not None:
        raise ValueError("--frames and --frame: give one")
    clip: int | str | None = args.slot if args.slot is not None else args.clip
    if isinstance(clip, str) and clip.isdigit():
        clip = int(clip)
    frames = (args.frame,) if args.frame is not None else args.frames
    if args.target.suffix == ".toml":
        games = None if args.pac and args.side == "port" else _games(args)
        scene = Scene.from_manifest(_manifest(args.target), args.pac, args.side, games)
    else:
        scene = Scene.from_path(args.target, args.em_id)
    options = shots.Options(
        views=args.view,
        clip=clip,
        frames=frames,
        bind=args.bind,
        shading=args.shading,
        wireframe=args.wireframe,
        in_place=args.in_place,
        bones=not args.no_bones,
        grid=not args.no_grid,
        hilite=args.hilite,
        only=args.only,
        severed=args.severed,
    )
    return flags.finish(args, shots.render(scene, options, args.size, args.samples))


def draw_sheets(
    manifest: Manifest,
    games: Data,
    out: Path,
    *,
    pac: Path | None = None,
    derived: bool = False,
    samples: int = flags.SAMPLES,
) -> Index:
    """The sheets of `manifest`'s build under `out`; `pac` is the built PAC (else it is built in
    memory), `derived` derives the own moves first (minutes on a big brain)."""
    from mhfu_studio.monster import inputs, runtime
    from mhfu_studio.monster.core.scene import Scene
    from mhfu_studio.monster.render import sheets

    if derived:
        manifest, _ = runtime.expanded(manifest, lambda: games)
    port = Scene.from_manifest(manifest, pac, "port", games)
    donor = Scene.from_manifest(manifest, side="source", data=games)
    return sheets.write_sheets(port, donor, inputs.placed(manifest, games), out, samples=samples)


def run_sheets(args: argparse.Namespace) -> int:
    from mhfu_studio.monster.render import sheets

    started = time.perf_counter()
    home = sheets.folder(flags.check_out(args.out))
    index = draw_sheets(
        _manifest(args.manifest),
        _games(args),
        args.out,
        pac=args.pac,
        derived=args.derived,
        samples=args.samples,
    )
    seconds = time.perf_counter() - started
    print(f"{len(index.sheets)} sheets of {index.build} in {home}, {seconds:.0f} s")
    scored = sorted(
        (sheet for sheet in index.sheets if sheet.silhouette_iou is not None),
        key=lambda sheet: sheet.silhouette_iou or 0.0,
    )
    if scored:
        print(f"  lowest silhouette IoU {scored[0].silhouette_iou:.4f}  {scored[0].file}")
    for sheet in scored:
        if (sheet.silhouette_iou or 0.0) < sheets.IOU_FLOOR:
            print(f"  below {sheets.IOU_FLOOR}: {sheet.file}  {sheet.silhouette_iou:.4f}")
    alone = [sheet.file for sheet in index.sheets if not sheet.iou and not sheet.severed]
    if alone:
        print(f"  no donor clip in the layout: {', '.join(alone)}")
    return 0


def _parts(text: str) -> tuple[str, ...]:
    got = tuple(piece.strip() for piece in text.split(",") if piece.strip())
    bad = [piece for piece in got if piece not in ("static", "render", "live")]
    if bad or not got:
        raise argparse.ArgumentTypeError(f"parts are static, render, live; got {text!r}")
    return got


def run_rate(args: argparse.Namespace) -> int:
    """Exit 0 pass or warn, 1 a fail or a regression, 2 incomplete, 3 an error."""
    # by name: the rating imports this area, so this one must not import it back
    rate = import_module("mhfu_studio.rating.rate")
    options = rate.Options(
        parts=args.parts,
        lanes=args.lanes,
        runs=args.runs,
        max_runs=args.max_runs,
        out=args.out or rate.DEFAULT_OUT,
        against=args.against,
        partial=args.partial,
        scenarios=args.scenarios,
        intel=args.intel,
        original=args.original,
    )
    try:
        outcome = rate.rate(args.manifest, options, _games(args))
    except Exception as error:  # noqa: BLE001 - every failure to rate is exit 3, said once
        print(f"studio port rate: {type(error).__name__}: {error}", file=sys.stderr)
        return 3
    from mhfu_port.rating.markdown import markdown

    print(markdown(outcome.card), end="")
    for note in outcome.notes:
        print(f"not compared: {note}")
    print(f"card: {outcome.directory / rate.CARD}")
    return int(outcome.exit_code)


def run_pick(args: argparse.Namespace) -> int:
    # by name: as in run_rate
    rate = import_module("mhfu_studio.rating.rate")
    pick = import_module("mhfu_studio.rating.pick")
    try:
        card, picks = pick.pick_port(args.manifest, args.out or rate.DEFAULT_OUT)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"studio port pick: {type(error).__name__}: {error}", file=sys.stderr)
        return 3
    print(card.build.id)
    for item in picks:
        print(f"{item.reason:<8}{item.clip.score:>6.1f}  {item.clip.sheet}")
    return 0


def _intel_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--intel", type=Path, metavar="DIR", help="species intel (default: cache)")


def _intel(args: argparse.Namespace, species: int) -> SpeciesIntel | None:
    from mhfu_studio.monster import species as monster_species

    return monster_species.find(species, args.intel, args.data)


def _games(args: argparse.Namespace) -> Data:
    """--data and --p3rd-data over the places."""
    return places.games(args.data, args.p3rd_data)


def _manifest(path: Path) -> Manifest:
    from mhfu_port import manifest

    return manifest.load(path)


def _sources(args: argparse.Namespace, manifest: Manifest) -> dict[int, int]:
    """The manifest's layout, entry -> MHP3rd id; its pins alone without the games."""
    from mhfu_studio.monster.inputs import placed

    try:
        games = _games(args)
    except FileNotFoundError:
        games = None
    return placed(manifest, games).entries


def _built(args: argparse.Namespace, manifest: Manifest) -> Built:
    from mhfu_studio.monster.inputs import built

    return built(manifest, args.pac, None if args.pac else _games(args))


def run_scene(args: argparse.Namespace) -> int:
    import numpy as np

    from mhfu_studio.monster.core.scene import Scene

    if args.target.suffix == ".toml":
        games = None if args.pac and args.side == "port" else _games(args)
        scene = Scene.from_manifest(_manifest(args.target), args.pac, args.side, games)
    else:
        scene = Scene.from_path(args.target, args.em_id)
    print(scene.summary())
    if args.groups:
        print("\n  idx  verts  tris  tex  infl")
        for group in scene.groups:
            tex = "-" if group.texture is None else group.texture
            print(
                f"  {group.index:4d} {group.vertex_count:6d} {group.face_count:5d} {tex!s:>4} "
                f"{group.skin.joints.shape[1]:5d}"
            )
    if args.clips:
        print("\n  slot  frames  loop  tracks  driven  name")
        for clip in scene.clips:
            partial = "" if clip.whole_rig else "   [partial]"
            print(
                f"  {clip.slot:4d} {clip.frames:7d} {clip.loop!s:>5} {clip.tracks:7d} "
                f"{len(clip.driven):7d}  "
                f"{clip.name}{partial}"
            )
    if args.slot is not None:
        clip = scene.clip(args.slot)
        frame = clip.frames / 2 if args.frame is None else args.frame
        pose = scene.pose(clip, frame)
        moved = np.linalg.norm(pose.joints - scene.rig.bind_joints, axis=1)
        far = np.argsort(-moved)[: args.top]
        print(
            f"\nclip {clip.name}  frame {frame:g}/{clip.frames}  ({len(clip.driven)} driven joints)"
        )
        print(
            f"  joints displaced from bind: {int((moved > 1e-6).sum())} of {len(moved)}, "
            f"max {moved.max():.1f} u"
        )
        print("  furthest: " + ", ".join(f"j{joint} {moved[joint]:+.0f}u" for joint in far))
        distances = np.linalg.norm(pose.skin(scene.merged) - scene.merged.positions, axis=1)
        print(
            f"  vertices displaced: {int((distances > 1e-6).sum())} of {len(distances)}, max "
            f"{distances.max():.1f} u"
        )
    return 0


def run_clips(args: argparse.Namespace) -> int:
    from mhfu_port import layout, slots

    from mhfu_studio.monster import clips, inputs
    from mhfu_studio.monster.document import PortDocument

    doc = PortDocument.open(args.manifest)
    manifest = doc.manifest
    games = _games(args)
    built_port = _built(args, manifest)
    port = slots.anim_of(built_port.pac)
    table = clips.clip_table(port)
    host, donor = inputs.host_anim(manifest, games), inputs.donor_clips(manifest, games)
    cov = clips.coverage(port, host, donor, layout.for_manifest(manifest, donor, host))
    if args.import_labels:
        labels = slots.read_labels(args.import_labels.read_text(encoding="utf-8"))
        provenance = args.labels_from or clips.UNRECORDED.format(args.import_labels.name)
        only = None if args.all_slots else cov
        done = clips.import_labels(
            doc, labels, table, provenance, only, args.overwrite, cov.sources()
        )
        print(
            f"{args.import_labels}: {len(labels)} label(s), {len(done)} land on a slot this "
            f"manifest does not name yet\n  recorded as labelled against: {provenance}"
        )
        if args.write and done:
            print(f"wrote {doc.save()}")
        elif done:
            import difflib

            from mhfu_port.manifest import dumps

            before = dumps(doc.saved_manifest).splitlines(keepends=True)
            after = dumps(doc.manifest).splitlines(keepends=True)
            name = str(args.manifest)
            print("".join(difflib.unified_diff(before, after, name, f"{name} (proposed)")))
            print("not written; pass --write")
        return 0
    if args.slots:
        for slot in sorted(table):
            slot_coverage = cov.slots[slot]
            got = cov.sources()
            named = (
                ",".join(
                    name
                    for name, clip in manifest.clips.items()
                    if clips.anim_of(clip, got) == slot
                )
                or "-"
            )
            print(f"a1 {slot:<4d} {slot_coverage.kind:<8} {named:<14} {slot_coverage.why()}")
        return 0
    print(clips.report(manifest.port.name, clips.survey(manifest, table, cov, built_port.id)))
    return 0


def run_align(args: argparse.Namespace) -> int:
    from mhfu_port import layout

    from mhfu_studio.monster import align, clips

    manifest = _manifest(args.manifest)
    intel = _intel(args, args.species if args.species is not None else manifest.port.host_species)
    ends = None
    if args.pac:
        ends = {
            slot: fingerprint[0]
            for slot, fingerprint in clips.pac_clip_table(args.pac.read_bytes()).items()
        }
    sources = _sources(args, manifest)
    if args.pair:
        main, sub = (int(x) for x in args.pair.split(","))
        found = clips.entry(manifest, args.slot, sources) if args.slot is not None else None
        impact = (
            args.impact if args.impact is not None else found[1].impact_frame if found else None
        )
        alignment = align.align_pair(
            manifest,
            main,
            sub,
            intel,
            clip=found[0] if found else None,
            slot=args.slot,
            clip_frames=None if ends is None or args.slot is None else ends.get(args.slot),
            impact=impact,
        )
        print(alignment.report())
        return 0
    if not manifest.moves:
        print(f"{args.manifest} declares no moves yet; try --pair M,S --slot N")
        return 0
    ids = layout.ids_of(sources)
    moves = [args.move] if args.move else None
    for alignment in align.align_all(manifest, intel, ends, ids=ids, moves=moves):
        print(alignment.report() + "\n")
    own = [name for name in align.own_moves(manifest) if args.move in (None, name)]
    if own:
        print(f"not aligned, own moves ride no host action: {', '.join(own)}")
    return 0


def run_check(args: argparse.Namespace) -> int:
    from mhfu.findings import worst

    from mhfu_studio.monster import validate

    if args.pac and len(args.manifest) > 1:
        raise ValueError("--pac names one built PAC: check one manifest at a time")
    status = 0
    for path in args.manifest:
        manifest = _manifest(path)
        built_port = None if args.no_pac else _built(args, manifest)
        pac, sources = None, {}
        if built_port is not None:
            pac = built_port.pac
            sources = (
                built_port.layout.entries
                if built_port.layout is not None
                else _sources(args, manifest)
            )
        found = validate.validate(manifest, pac, _intel(args, manifest.port.host_species), sources)
        print(f"== {path} ({manifest.port.name} on {em_label(manifest.port.host_species)})")
        print(validate.report(found) + "\n")
        level = worst(found)
        if level == "error" or (args.strict and level == "warning"):
            status = 1
    return status


def _host(args: argparse.Namespace, manifest: Manifest) -> Host | None:
    from mhfu_port import hit_tables

    host = hit_tables.host(_intel(args, manifest.port.host_species))
    if host is not None and getattr(args, "capacity", None) is not None:
        host = dataclasses.replace(host, capacity=args.capacity)
    return host


def _expanded(args: argparse.Namespace, manifest: Manifest) -> tuple[Manifest, str]:
    """`runtime.expanded`: a port with a `[brain]` also ships the spare attack records its own
    moves play; what the derivation says about them goes to stderr."""
    from mhfu_studio.monster import runtime

    def say(finding: Finding) -> None:
        if finding.level != "info" or finding.code == "P3_OWN_SPARE":
            print(finding, file=sys.stderr)

    return runtime.expanded(manifest, lambda: _games(args), report=say)


def run_hit(args: argparse.Namespace) -> int:
    from mhfu_port import hit_tables

    from mhfu_studio.monster import runtime

    manifest, source = _expanded(args, _manifest(args.manifest))
    host = _host(args, manifest)
    if args.print:
        print(hit_tables.lua(manifest, host, source), end="")
        return 0
    path = args.out or Path(hit_tables.module_name(manifest))
    dep = (
        runtime.ship(manifest, path, host, library_path=args.library, source=source)
        if args.deploy
        else None
    )
    if dep is None:
        runtime.export(manifest, path, host, source)
    print(
        f"wrote {path} ({len(manifest.hurtboxes)} volume(s), {len(manifest.hitzones)} state(s), "
        f"{len(hit_tables.sets_of(manifest))} attack set(s), {len(manifest.attacks)} attack "
        "record(s), "
        f"id {hit_tables.content_id(manifest)})"
    )
    for note in hit_tables.plan(manifest, host, source).notes:
        print(note)
    if dep is not None:
        print(f"deployed {dep.describe()}")
    return 0


def run_push(args: argparse.Namespace) -> int:
    from mhfu_port import hit_tables

    from mhfu_studio.monster import push

    manifest, source = _expanded(args, _manifest(args.manifest))
    host = _host(args, manifest)
    if args.dry:
        for write in hit_tables.plan(manifest, host, source).writes:
            print(
                f"0x{write.address:08X} {len(write.data):5d} B  {write.what}  ({len(write.guards)} "
                "guard(s))"
            )
        return 0
    try:
        print(push.to_game(manifest, host, source).describe())
    except Refused as error:
        print(f"refused: {error}")
        return 1
    return 0
