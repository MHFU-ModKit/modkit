# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The monster workspace: a port manifest (or a bare monster PAC), its scene in the viewport,
and the docks around it. The panels show; this holds what they share and does what they ask.

Every edit goes through the `PortDocument`, one undo step each; whatever depends on the
manifest (clip names, volumes, the alignment) is re-read once per frame when the document's
manifest is a different object, so an edit, an undo and a save-as all land the same way.

A big monster of the game's own opens with its overlay's brain file (`species_doc`, a
`SpeciesDocument`): the Brain tab edits its AI script through `edit_brain`, the builds come off the
brain worker (`brain_built`, `brain_view`, `brain_outline`, ...), and Send puts the build shown on
the memory stick and into the running game. With a port open there is no such file.
"""

from __future__ import annotations

import dataclasses
import time
import tomllib
from collections.abc import Callable, Hashable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from mhfu import checkout, files, hitzone
from mhfu.em.intel import (
    AttackIntel,
    AttackRecord,
    HostSummary,
    PairIntel,
    PartIntel,
    SpeciesIntel,
)
from mhfu.files import Extracted, em_label
from mhfu.findings import Finding
from mhfu_ai_script import (
    brainfile,
    combat,
    combat_edit,
    combat_model,
    combat_text,
    gamewords,
    ir,
    stick,
)
from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import graph as script_graph
from mhfu_ai_script.brainfile import BrainFileError
from mhfu_ai_script.budget import Budget
from mhfu_ai_script.build import Built
from mhfu_ai_script.container import Container
from mhfu_ai_script.edit import EditError
from mhfu_ai_script.situations import Situations
from mhfu_ai_script.situations import read as read_situations
from mhfu_live import script as live_script
from mhfu_live import script_push
from mhfu_live.script import Trace
from mhfu_port import build, continuity, donors, hit_tables, layout, sequence, slots
from mhfu_port.behaviour import Trigger
from mhfu_port.brain import cells as port_cells
from mhfu_port.data import Data
from mhfu_port.manifest import MOVE_ATTACKS, AttackWindow, Manifest, ManifestError, Move
from mhfu_port.manifest import Clip as ManifestClip
from mhfu_port.model import MHFU, clip_key
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Skeleton
from ppsspp_debug import DebuggerError

from mhfu_studio.monster import (
    actions,
    align,
    authoring,
    behaviour,
    brain,
    brain_edit,
    brain_game,
    brain_graph,
    clip_browser,
    clip_game,
    clips,
    errands,
    hunt,
    inputs,
    move_game,
    previews,
    push,
    rule_game,
    runtime,
    sequences,
    species,
)
from mhfu_studio.monster.attacks import AttackSession
from mhfu_studio.monster.brain import BrainView
from mhfu_studio.monster.clip_browser import ClipBrowser, SourceClip
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.errands import Errand, Errands
from mhfu_studio.monster.panels import viewport
from mhfu_studio.monster.panels.graph import MoveGraph
from mhfu_studio.monster.parts import PartSession
from mhfu_studio.monster.port_build import Made, PortBrain, PortMaker
from mhfu_studio.monster.render.preview import MovePreview
from mhfu_studio.monster.runtime import HitModule
from mhfu_studio.monster.sends import (
    SEND_BRAIN,
    SEND_BRAIN_TIP,
    SEND_HITBOXES,
    SEND_HITBOXES_TIP,
    SEND_PORT,
    SEND_PORT_TIP,
)
from mhfu_studio.monster.species_doc import Builds, SpeciesDocument
from mhfu_studio.monster.tools import HIT, HOST, HURT, NOUN, PORT, VolumeTools, describe
from mhfu_studio.monster.tools import KEYS as VOLUME_KEYS
from mhfu_studio.monster.turn import TURN_KEY, TurnGizmo
from mhfu_studio.shell import places
from mhfu_studio.shell.input import Key, Mod, Pointer
from mhfu_studio.shell.overlay import Overlay
from mhfu_studio.shell.text import keys
from mhfu_studio.shell.workers import Task, Workers
from mhfu_studio.shell.workspace import (
    SEND_KEY,
    Choice,
    Dock,
    Gesture,
    Shelf,
    Shortcut,
    Step,
    Warmup,
    Workspace,
    register,
    save_step,
)

if TYPE_CHECKING:
    import moderngl
    from mhfu.writes import Pushed
    from mhfu_live.session import Session
    from mhfu_port.model import Clip as SceneClip

    from mhfu_studio.monster.render.hitboxes import HitboxOverlay
    from mhfu_studio.monster.render.viewport import MonsterViewport
    from mhfu_studio.shell.studio import Studio

Pair = tuple[int, int]
#: the Timeline's height: its title, the transport and the frame strip; the rest scrolls
TIMELINE_HEIGHT = 120
#: the left docks' width: the Actions table's four columns
ACTIONS_WIDTH = 460
PLAY = Shortcut(("Space",), "Plays the clip, or pauses it")
STEP = Shortcut(("Left", "Right"), "One game frame back, or on")
REWIND = Shortcut(("Home",), "Back to the clip's first frame")
#: `intel_gap`'s subjects in words
WORDS = {"part": "hurtbox", "attack": "attack", "action": "action"}
OPEN_TIP = (
    "Choose a port manifest (.toml), a brain file (emNN.toml) or a monster PAC; the monster"
    " workspace opens it"
)
DEBOUNCE = 0.15
"""Seconds after the last change before the script builds again."""
#: the pools: the host survey and the game reads (Follow, Watch, Count) share one; decodes, scans
#: and builds have their own, so a decode never queues behind the survey
READS, BRAIN = "reads", "brain"
NOT_PLAYED = "not played in the game"
COUNTING = "busy: counting what the monster runs; it ends by itself"
FIRST = " (the first time works out the port's own moves: a minute or two)"
BRAIN_HINT = (
    "Edit the script in the Brain tab: pick a node, then change it in the bar or the palette"
)
FIXES = {
    "OPS_PER_RUN": "Put an enter on the long path: only a move ends a run.",
    "RESTART_LOOP": "Put an enter on the path. Where other branches of the random play, an"
    " rng_step2 is enough.",
    "FALLS_OFF": "End every path with an end or a goto.",
    "DEAD_CODE": "Nothing reaches it: delete it, or move the end that cuts it off.",
    "END_KIND_CONTEXT": "Pick an end that belongs to this routine's list.",
    "GATE_NONZERO": "Set the gate to 0, as the game's own moves have it.",
    "WEIGHT_ZERO": "Give the branch a weight, or take it out.",
    "RANDOM_WEIGHTS": "The weights must add up to 32.",
    "CELL_GONE": "What it was set for is not there: remove it on the Table page.",
    "CELL_FULL": "Give another cell of the column less, or remove it on the Table page.",
    "CORRELATED_DRAW": "Fold the two chances into one pick.",
    "ARM_UNREACHABLE": "Give the branch weight inside its outer branch, or fold the two picks.",
    "PAIR_UNKNOWN": "Pick a pair from the list the bar offers.",
    "PAIR_RANGE": "main is 0 to 7.",
    "DOC_ANCHOR": "Its anchor is gone: remove this edit, or Back to the game's.",
    "DOC_CONFLICT": "These edits cannot go together: undo one.",
    "DOC_BUILD": "The file's edits are for another build of the game.",
}
"""What to do about a build's finding, by code."""


def port_files() -> list[Path]:
    """modkit's `ports/*.toml` and those a folder further down, beside the working directory or the
    studio's own source."""
    roots = [Path.cwd() / "ports", Path.cwd() / "modkit" / "ports"]
    if checkout.root() is not None:
        roots.append(checkout.ports())
    found: dict[Path, None] = {}
    for root in roots:
        for toml_path in [*sorted(root.glob("*.toml")), *sorted(root.glob("*/*.toml"))]:
            found.setdefault(toml_path.resolve())
    return list(found)


def _port_table(path: Path, name: str) -> dict[str, Any]:
    """A manifest's table `name`, unchecked; empty for one that does not read or has none."""
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8")).get(name)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return table if isinstance(table, dict) else {}


def port_game(path: Path) -> str:
    """The game a manifest's donor is from; the usual one where it says none there is."""
    game = _port_table(path, "source").get("game")
    return game if game in donors.GAMES else donors.GAMES[0]


def port_choice(path: Path) -> Choice:
    """A port manifest as the start page lists it: its name, on its base monster."""
    port = _port_table(path, "port")
    name = " ".join(word.capitalize() for word in str(port.get("name", path.stem)).split("_"))
    host = port.get("host_species")
    base = species.label(host if isinstance(host, int) else None)
    return Choice(
        name, f"Opens {path.name}: {name}, built on {base}", path=path, detail=f"on {base}"
    )


def toml_kind(path: Path) -> Literal["port", "brain"] | None:
    """What a TOML file is: a port manifest (a `[port]` table) or a brain file (`schema` and
    `overlay`); a malformed brain file is still one, `open` says what is wrong with it."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # TOMLDecodeError and a bad encoding are ValueErrors
        return None
    if "port" in data:
        return "port"
    return "brain" if "schema" in data and "overlay" in data else None


def species_choice(species_id: int, game: Extracted) -> Choice:
    """A big monster as the start page lists it: its model, with its brain file attached."""
    name = species.short(species_id)
    return Choice(
        name,
        f"Opens {name}'s model and its brain: the AI script as a graph you can edit",
        path=game.path(files.monster_pac(species_id)),
        detail=em_label(species_id),
    )


class _Unchanged(Exception):
    """A gesture that changes nothing: `edit_brain` commits no undo step for it."""


def _finding(finding: Finding, names: Mapping[str, str]) -> Finding:
    """A build's finding for the shell: its routine by name, and what to do about it."""
    where = brain_graph.named(finding.where, names) if finding.where else ""
    return dataclasses.replace(finding, where=where, fix=FIXES.get(finding.code, ""))


class BrainDocument(SpeciesDocument):
    """A species document whose findings include those of the build the Brain tab shows: the
    shell asks the document, and the workspace holds the builds (`extra` reads its cache)."""

    extra: Callable[[], list[Finding]] | None = None

    @classmethod
    def from_document(cls, doc: SpeciesDocument) -> BrainDocument:
        """`doc`, opened and not yet edited, as one that carries the build's findings too."""
        return cls(doc.brainfile, doc.path)

    def findings(self) -> list[Finding]:
        return [*super().findings(), *(self.extra() if self.extra is not None else [])]


@dataclass(frozen=True)
class _Warm:
    """What `warmup` read for `open`."""

    path: Path
    doc: PortDocument
    scene: Scene
    species: int | None
    intel: SpeciesIntel | None


@dataclass(frozen=True)
class _WarmBrain:
    """What `warmup` read for `open` of a monster that has a brain file."""

    path: Path
    scene: Scene
    doc: BrainDocument | None
    serves: dict[int, int] | None
    """The script rows each overlay serves, read to find the file."""
    note: str
    """Why there is no document, when the file was there and did not read."""


@dataclass
class _Shown:
    """A build the Brain tab shows, with what is made from it. One per row and build; the view,
    outline and bar are made on the GUI thread when asked and kept here."""

    built: Built
    proj: script_graph.Projection
    words: cat.Words
    """What the projection was made with."""
    edited: frozenset[str]
    views: dict[str, BrainView] = field(default_factory=dict)
    outlines: dict[tuple[str, tuple[tuple[str, str], ...]], brain_graph.Outline] = field(
        default_factory=dict
    )
    index: ir.Index | None = None
    routines: dict[str, str] | None = None
    """The routine of each node, by id."""
    budget: Task[Budget] | None = None

    def has(self, view: BrainView | None) -> bool:
        return view is not None and any(candidate is view for candidate in self.views.values())


@dataclass(frozen=True)
class _Brain:
    """What the brain worker made for `brain`."""

    view: BrainView
    species: int | None
    """The species of the overlay that serves the row, whose intel labels it."""
    intel: SpeciesIntel | None
    """That intel, read on the worker when the cache had none (building it takes seconds)."""


@dataclass(frozen=True)
class CombatSheets:
    """A program's combat sheets for one header, as the brain worker read them."""

    model: combat_model.Combat
    program: ir.Program
    groups: list[combat_text.Group]
    changes: combat_text.Changes = field(default_factory=dict)
    """What was set in its columns."""


def _sheets_of(program: ir.Program, header: str, changes: combat_text.Changes) -> CombatSheets:
    """On the brain worker: `program` as the header named runs it."""
    picked = next(item for item in program.headers() if item.name == header)
    model = combat.read(program, picked)
    return CombatSheets(model, program, combat_text.groups(model, program), changes)


class MonsterWorkspace(Workspace):
    name = "monster"
    filters = ("Port manifest or brain file", "*.toml", "Monster PAC", "*.bin *.pac")
    send_label = SEND_HITBOXES
    send_tip = SEND_HITBOXES_TIP

    def __init__(self, data: Data | None = None, intel_root: Path | None = None) -> None:
        self._data = data
        #: games handed in stay; else `locate` drops them when `places` finds others
        self._handed = data is not None
        self._found = _roots()
        #: what the last `warmup` read, for `open` to take
        self._warm: _Warm | _WarmBrain | None = None
        #: the manifest as the last Send hitboxes to game sent it
        self._sent: Manifest | None = None
        #: species intel from this directory instead of the cache built from the game
        self.intel_root = intel_root
        self.intel_cache: dict[int, SpeciesIntel | None] = {}
        #: why a species' intel is None in the cache
        self.intel_errors: dict[int, str] = {}
        self.doc: PortDocument | None = None
        #: the brain file open for editing: a monster's own PAC attaches its overlay's, and with
        #: a port open there is none
        self.species_doc: BrainDocument | None = None
        self.scene: Scene | None = None
        self._viewport: MonsterViewport | None = None
        #: a move in miniature, on the 3D view's context (`preview`)
        self._preview: MovePreview | None = None
        #: the model a miniature last read from the game, by its file
        self._model: tuple[Path, Scene] | None = None
        self.message = ""
        #: a dock to bring forward, for the window (`take_focus`)
        self._focus: str | None = None
        #: a finding's control for its panel to land on (`land`)
        self.landing = ""
        self.tools = VolumeTools(self)
        self.turn = TurnGizmo(self)
        self.windows = authoring.WindowDrag(self._window_dragged)
        self._seen: Manifest | None = None
        #: every overlay summarised, once surveyed
        self.hosts: list[HostSummary] | None = None
        self._survey: Task[list[HostSummary]] | None = None
        #: its own until a studio hands it the studio's
        self.workers = Workers()
        #: what goes to the game with the port's own moves worked out
        self.errands = Errands()
        #: the running game, for Play in game
        self.game_session: Callable[[], AbstractContextManager[Session]] = clip_game.attached
        #: asks the running port for an own move (Play in game in Moves)
        self.play_own: Callable[[Session, str, bool, int], bool] = move_game.play_own
        self.game_running: Callable[[], bool] = move_game.Running()
        #: reads the brain's rules from the running game, on a worker (Watch the game)
        self.read_brain: Callable[
            [Callable[[], AbstractContextManager[Session]], int | None], rule_game.Read
        ] = rule_game.fetch
        self.watch = rule_game.Watch()
        #: reads the species row's live monsters, on a worker (Follow the game); `seen` is
        #: Follow's, which finds a container on the stick
        self.read_follow: Callable[
            [
                Callable[[], AbstractContextManager[Session]],
                int,
                Container | None,
                brain_game.Seen,
                bool,
            ],
            brain_game.Read,
        ] = brain_game.fetch
        self.follow = brain_game.Follow()
        #: a timed per-node count of the followed monster, on the same worker as Follow's reads
        self.count = brain_game.Count(self.follow)
        #: runs the dispatch trace in the game (Count), and puts a build into it (Send)
        self.trace_script: Callable[[Session, int, float], Trace] = live_script.trace
        self.push_script: Callable[..., Pushed] = script_push.push
        #: the debounce's clock
        self.clock: Callable[[], float] = time.monotonic
        #: a species row's program and the rows each overlay serves, read from the extracted game
        self.decode_brain: Callable[[Extracted, int], ir.Program] = brain.decode
        self.scan_brain: Callable[[Extracted], dict[int, int]] = brain.rows
        #: why there is no game to read the AI scripts from
        self.brain_note = ""
        #: by game root and species row, then the header asked for
        self._programs: dict[tuple[Path, int], ir.Program] = {}
        self._brain_views: dict[tuple[Path, int, str | None], BrainView] = {}
        self._brain_jobs: dict[tuple[Path, int, str | None], Task[_Brain]] = {}
        self._brain_errors: dict[tuple[Path, int], str] = {}
        self._brain_rows: dict[Path, dict[int, int]] = {}
        self._brain_scans: dict[Path, Task[dict[int, int]]] = {}
        #: the Brain tab's page, `table` or `script`, for the session
        self.brain_page = "table"
        #: what `brain_pairs` gives without a species: one object, as callers compare them
        self._no_pairs: dict[Pair, str] = {}
        maker = PortMaker()
        self.splice_brain: Callable[[Manifest, Data], PortBrain] = maker.splice
        #: everything `mhfu-port inject` writes of a manifest, on the same thread
        self.make_port: Callable[[Manifest, Data], Made] = maker.make
        self._reset()

    def _reset(self) -> None:
        """Per-document view state."""
        self.tools.reset()
        self.turn.cancel()
        self.windows.cancel()
        #: the attack window picked on the Timeline, of the selected own move
        self.picked_window: int | None = None
        #: the attack id a window drawn on the Timeline gets; None: `window_id`'s default
        self.next_window_id: int | None = None
        #: a block a finding named, for the Behaviour tab to pick and frame (`take_block`)
        self._block: str | None = None
        #: what the Behaviour canvas shows: `behaviour.ALL`, or a trigger's key
        self.scope = behaviour.ALL
        #: and what All shows: its rules in order, or the stored canvas
        self.all_view = behaviour.ORDER
        self.watch.reset()
        self.show_joint_ids = False
        self.undriven: dict[int, int] = {}
        self.markers: list[align.Marker] = []
        self.alignment: align.Alignment | None = None
        self.browse: int | None = None
        #: the species row `browse_brain` picked for the Brain tab
        self.brain_pick: int | None = None
        self._reset_brain()
        self.show_host = False
        self.host_scenes: dict[int, Scene | None] = {}
        self.host_clip: int | None = None
        self.pair: Pair | None = None
        self.move: str | None = None
        #: the step of a played sequence on screen (`play_sequence`)
        self.playing_step: str | None = None
        #: the played sequence went on to a step since the Timeline last looked
        self._stepped = False
        #: how the clip picker orders the clips (`sequences.BY`), and the Clips table (id, fit)
        self.pick_by = "fit"
        self.clip_order = "id"
        self.graph = MoveGraph()
        self.clip_filter = ""
        self.show_parts = False
        self.parts_source = HOST
        self.selected_part: int | None = None
        self.selected_volume: int | None = None
        self.only_selected_part = False
        self.part_name_buf = ""
        self.grid_state = 0
        #: a grid state to bring forward next frame (a finding was revealed)
        self.show_state: int | None = None
        self.show_attacks = False
        self.attacks_source = HOST
        self.selected_set: int | None = None
        self.selected_attack_volume: int | None = None
        self.sets_of_move_only = True
        self.attack_label_buf = ""
        self.edit_slot: int | None = None
        self.name_buf = ""
        self.label_buf = ""
        self.part_orphans: tuple[object, ...] = ()
        self.attack_orphans: tuple[object, ...] = ()
        self._vocab: clips.Vocabulary | None = None
        self._coverage: tuple[clips.Coverage, list[str]] | None = None
        self._travel: dict[int, tuple[float, float]] = {}
        self._counts: dict[int, int] | None = None
        self._labels: clips.LabelSession | None = None
        #: the Actions rows and what they were made from
        self._rows: tuple[tuple[object, ...], list[actions.ActionRow]] | None = None
        self._parts: PartSession | None = None
        self._attacks: AttackSession | None = None
        #: the donor clip picked in Clips, by MHP3rd id
        self.edit_clip: int | None = None
        self._browser: ClipBrowser | None = None
        #: why there is no browser
        self.browser_note = ""
        #: the donor's end poses and what they were read for (`ends`)
        self._ends: tuple[object, continuity.Ends | None] | None = None
        #: why there are none
        self.ends_note = ""
        self._previews: dict[int, SceneClip] = {}
        #: the scene and the layout it was built with (`_relayout`)
        self._built_for: Scene | None = None
        self._built: dict[int, int] = {}

    def _drop_builds(self) -> None:
        """Nobody takes the builds under way, the splice or a shown build's budget: their file or
        game is going."""
        self._drop_splice()
        for _, job in self._making.values():
            job.cancel()
        for held in self._shown.values():
            if held.budget is not None:
                held.budget.drop()

    def _reset_brain(self) -> None:
        """The brain editor's state, for the document just loaded."""
        doc = self.species_doc
        self._builds = None if doc is None else Builds(doc)
        #: by species row: the build the tab shows, the one before it, the build under way (and
        #: the document version it was asked at), the version a build failed at and why
        self._shown: dict[int, _Shown] = {}
        self._past: dict[int, _Shown] = {}
        self._making: dict[int, tuple[int, Task[_Shown]]] = {}
        self._failed: dict[int, int] = {}
        self._build_errors: dict[int, str] = {}
        #: one per row and header, so a view draws only the routines an edit changed
        self._renderers: dict[tuple[int, str], brain.Renderer] = {}
        #: the document version the debounce last saw, and when the next build may start
        self._version = -1
        self._due = 0.0
        self._pairs: tuple[tuple[object, ...], dict[Pair, str]] | None = None
        self._words: tuple[tuple[object, ...], cat.Words] | None = None
        #: by row, header and whether it is the port's: the sheets last read (or why there are
        #: none) and of which program, and the read under way
        self._combats: dict[tuple[int, str, bool], tuple[ir.Program, CombatSheets | str]] = {}
        self._combat_jobs: dict[tuple[int, str, bool], tuple[ir.Program, Task[CombatSheets]]] = {}
        #: the splice of the manifest, under way or done
        self._splice: tuple[Manifest, Task[PortBrain] | PortBrain] | None = None
        #: the last one that has a program, and its document
        self._port_last: tuple[object, PortBrain | None] = (None, None)
        self._port_words: tuple[tuple[object, ...], cat.Words] | None = None
        #: the build Send last wrote to the stick
        self._sent_brain: int | None = None
        #: a node a finding or the outline named, where it is, and how often that happened
        self.brain_focus: str | None = None
        self.brain_routine: str | None = None
        self.brain_header: str | None = None
        self.brain_scope = script_graph.ROOT
        self.brain_focused = 0
        self.count.reset()

    # the shell's side

    @property
    def document(self) -> PortDocument | BrainDocument | None:
        """The port's manifest, else the brain file."""
        return self.doc if self.doc is not None else self.species_doc

    @property
    def viewport(self) -> MonsterViewport | None:
        return self._viewport

    def can_open(self, path: Path) -> bool:
        """A port manifest (a TOML with a `[port]` table), a brain file (`emNN.toml`) or a monster
        PAC (one with a skeleton)."""
        try:
            if path.suffix == ".toml":
                return toml_kind(path) is not None
            if path.suffix not in (".bin", ".pac"):
                return False
            return any(Skeleton.sniff(entry) for entry in Pac.from_bytes(path.read_bytes()).entries)
        except (OSError, ValueError):
            return False

    def open(self, path: Path) -> None:
        """A manifest is built in memory from the extracted games, or comes from `warmup`; a
        brain file opens on its overlay's own monster; a PAC is read as it is, and a big
        monster's takes its overlay's brain file."""
        warm, self._warm = self._warm, None
        note = ""
        if warm is not None and warm.path == path:
            if isinstance(warm, _WarmBrain):
                note = self._take(warm)
                self.load(warm.scene, brain=warm.doc)
            else:
                self.load(warm.scene, warm.doc)
        elif path.suffix == ".toml" and toml_kind(path) == "brain":
            doc = BrainDocument.from_document(SpeciesDocument.open(path))
            scene = Scene.from_path(self.extracted().path(files.monster_pac(doc.overlay)))
            self.load(scene, brain=doc)
        elif path.suffix == ".toml":
            port = PortDocument.open(path)
            games = self.games(port.manifest)
            self.load(Scene.from_manifest(port.manifest, None, "port", games), port)
        else:
            got = self._attach(path)
            note = self._take(got)
            self.load(got.scene, brain=got.doc)
        if self.species_doc is not None:
            self.focus("Brain")
        notes = (note, self.errands.drop())
        self.message = "; ".join([f"opened {path.name}", *filter(None, notes)])

    def _attach(self, path: Path) -> _WarmBrain:
        """The monster PAC at `path` and, for a big monster, the brain file of the overlay that
        serves its row. Seconds the first time (the scan of the overlays): `warmup` does it off
        the GUI thread."""
        scene = Scene.from_path(path)
        row = species.of_model_file(path)
        if row is None:
            return _WarmBrain(path, scene, None, None, "")
        try:
            game = self.extracted()
            serves = self.scan_brain(game)
            doc = BrainDocument.from_document(SpeciesDocument.for_species(row, serves))
        except (brain.NoScript, places.Missing):
            return _WarmBrain(path, scene, None, None, "")
        except (OSError, ValueError, LookupError) as error:  # BrainFileError is a ValueError
            return _WarmBrain(path, scene, None, None, f"its brain file was not read: {error}")
        return _WarmBrain(path, scene, doc, serves, "")

    def _take(self, got: _WarmBrain) -> str:
        """What a `_WarmBrain` read becomes known to the workspace; why it has no brain file."""
        if got.doc is not None and got.serves is not None:
            self._brain_rows.setdefault(self.extracted().root, got.serves)
        return got.note

    def load(
        self,
        scene: Scene,
        doc: PortDocument | None = None,
        brain: BrainDocument | None = None,
    ) -> None:
        """Shows `scene`; `doc` is the manifest it was built from, `brain` the brain file open
        beside a monster of the game's own."""
        from mhfu_studio.monster.render.skeleton import undriven_geometry

        self.scene, self.doc = scene, doc
        self.species_doc = brain
        if brain is not None:
            brain.extra = self._brain_findings
        self.send_label, self.send_tip = SEND_HITBOXES, SEND_HITBOXES_TIP
        if doc is None and brain is not None:
            self.send_label, self.send_tip = SEND_BRAIN, SEND_BRAIN_TIP
        elif doc is not None and doc.manifest.brain is not None:
            self.send_label, self.send_tip = SEND_PORT, SEND_PORT_TIP
        self._drop_builds()
        self._reset()
        self._sent = None
        self.undriven = undriven_geometry(scene)
        if doc is not None:
            doc.pac, doc.placed = scene.pac, scene.layout
            doc.intel = self.host_intel()
        if self._viewport is not None:
            self._viewport.set_scene(scene)
        self.sync()

    def setup(self, ctx: moderngl.Context) -> MonsterViewport:
        from mhfu_studio.monster.render.viewport import MonsterViewport

        self._viewport = MonsterViewport(ctx)
        if self.scene is not None:
            self._viewport.set_scene(self.scene)
            self.sync()
        return self._viewport

    def shown(self) -> Hashable | None:
        scene = self.scene
        doc = self.document
        return None if scene is None else (None if doc is None else doc.path, scene.name)

    def start(self) -> Sequence[Shelf]:
        found = port_files()
        note = "" if found else "No ports next to the studio (modkit's ports folder)."
        by_game: dict[str, list[Choice]] = {game: [] for game in donors.GAMES}
        for port_path in found:
            by_game[port_game(port_path)].append(port_choice(port_path))
        first, *others = donors.GAMES
        needs = places.of_port(first)
        return (
            Shelf("Ports", tuple(by_game[first]), note, ("Open\u2026", OPEN_TIP), needs),
            *(
                Shelf(
                    f"Ports from {donors.game(game).name}",
                    tuple(by_game[game]),
                    needs=places.of_port(game),
                )
                for game in others
                if by_game[game]
            ),
            self._monsters(),
        )

    def _monsters(self) -> Shelf:
        """The big monsters, each opened on its model with its brain file."""
        found = places.find(places.MHFU).path
        if found is None:
            note = "The monsters come from the game: choose the MHFU extraction under Setup."
            return Shelf("Monsters", note=note, needs=(places.MHFU,))
        game = Extracted(found)
        choices = sorted(
            (species_choice(species_id, game) for species_id in files.EM_SPECIES),
            key=lambda choice: choice.label,
        )
        note = "A monster's brain is its AI script: edit it as a graph, send it to the game."
        return Shelf("Monsters", tuple(choices), note, needs=(places.MHFU,))

    def warmup(self, path: Path) -> Warmup | None:
        """A port's manifest, its build and its base monster's data, or a monster and its brain
        file, read off the GUI thread."""
        if path.suffix == ".toml" and toml_kind(path) == "brain":
            return None  # the model is one file: `open` reads it
        if path.suffix != ".toml":
            if species.of_model_file(path) is None:
                return None
            return Warmup(
                f"Opening {path.name}: reading its brain file (seconds the first time)",
                lambda: self._attach(path),
                self._warmed,
            )
        try:
            doc = PortDocument.open(path)
            games = self.games(doc.manifest)
        except (OSError, ValueError):
            return None  # `open` says what is wrong or missing
        intel_root, known = self.intel_root, set(self.intel_cache)

        def run() -> _Warm:
            scene = Scene.from_manifest(doc.manifest, None, "port", games)
            species_id = doc.manifest.port.host_species
            root = None if intel_root is not None else games.mhfu.root
            species_intel = (
                None
                if species_id is None or species_id in known
                else species.find(species_id, intel_root, root)
            )
            return _Warm(path, doc, scene, species_id, species_intel)

        def done(got: object) -> None:
            if isinstance(got, _Warm):
                self._warm = got
                if got.species is not None and got.intel is not None:
                    self.intel_cache.setdefault(got.species, got.intel)

        return Warmup(
            f"Opening {path.name}: building it, and its base monster's data the first time"
            " (about ten seconds)",
            run,
            done,
        )

    def _warmed(self, got: object) -> None:
        if isinstance(got, _WarmBrain):
            self._warm = got

    def next_steps(self) -> Sequence[Step]:
        if self.doc is None and self.species_doc is not None:
            return self._brain_steps(self.species_doc)
        doc, manifest = self.doc, self.manifest
        if self.scene is None or doc is None or manifest is None:
            return ()
        changed = doc.dirty or doc.can_undo()
        picked = changed or self.pair is not None or self.edit_slot is not None
        send = Step(self.send_label, self._sent is manifest, SEND_KEY)
        return (
            Step("Pick an action or a clip", picked),
            Step("Change its clip, move or hitboxes", changed),
            save_step(changed, doc.dirty),
            *([send] if self._tables(manifest) else []),
        )

    def steps_on(self, tab: str) -> bool:
        return tab == "Brain" and self.doc is None and self.species_doc is not None

    def docks(self) -> Sequence[Dock]:
        def build(module: str, panel: str) -> Callable[[Studio], Any]:
            """The panel class imported when its dock is first built (Qt loads only then)."""
            return lambda studio: getattr(
                import_module(f"mhfu_studio.monster.panels.{module}"), panel
            )(self, studio)

        return (
            Dock(
                "Actions", "left", build("action", "ActionsPanel"),
                "Which clip plays for each of the base monster's actions: pick one to watch it,"
                " give it another clip, check its timing.",
                size=ACTIONS_WIDTH,
            ),
            Dock(
                "Clips", "left", build("clips", "ClipsPanel"),
                "Every anim, what is really in it, and the name it goes by.",
            ),
            Dock(
                "Moves", "left", build("moves", "MovesPanel"),
                "Your moves: on the base monster's actions, or your own, with their attacks and"
                " turn.",
                shown=False,
            ),
            Dock(
                "Scene", "left", build("scene", "ScenePanel"),
                "What the opened port holds: the model, its skeleton, clips and textures.",
                shown=False,
            ),
            Dock(
                "View", "left", build("scene", "ViewPanel"),
                "What the view shows and how. Changes nothing in the port.",
                shown=False,
            ),
            Dock(
                "Joints", "left", build("scene", "JointsPanel"),
                "The skeleton's bones; pick one to find it on the model.",
                shown=False,
            ),
            Dock(
                "Hitboxes", "right", build("hitboxes", "HitboxesPanel"),
                "Where the monster hits you: its attack spheres and their sizes, to tweak.",
            ),
            Dock(
                "Parts", "right", build("parts", "PartsPanel"),
                "Where the monster can be hit, and how much each spot takes.",
                shown=False,
            ),
            Dock(
                "Behaviour", "centre", build("behaviour", "BehaviourPanel"),
                "When the port plays which move: events, states and conditions wired to your"
                " moves on a canvas; higher blocks are checked first.",
                shown=False,
            ),
            Dock(
                "Brain", "centre", build("brain", "BrainPanel"),
                "The AI script that picks the monster's next move: edit it as a graph and as code"
                " when a brain file is open, read it with a port; follow its calls, find the"
                " line that plays an action.",
                shown=False,
            ),
            Dock(
                "Timeline", "bottom", build("timeline", "TimelinePanel"),
                "Play the clip at the game's own speed, and see where the base monster's action"
                " checks it.",
                alone=True,
                size=TIMELINE_HEIGHT,
            ),
        )  # fmt: skip

    def status(self) -> str:
        """What is open; the last action's outcome is the studio's `message`."""
        scene, species_id = self.scene, self.host_species
        if scene is None:
            return ""
        if self.doc is None and self.species_doc is not None:
            return f"{species.label(self.species_doc.overlay)} brain"
        return scene.name if species_id is None else f"{scene.name} on {species.label(species_id)}"

    def frame(self, delta_time: float) -> None:
        if self.doc is not None and self.doc.manifest is not self._seen:
            self.sync()
        if self._viewport is not None:
            self._viewport.tick(delta_time)
            self._advance_sequence()
            self.light_live()

    def animating(self) -> bool:
        viewport = self._viewport
        if viewport is None or viewport.actor is None:
            return False
        ref = viewport.reference
        return viewport.actor.playback.playing or (ref is not None and ref.playback.playing)

    def refresh(self) -> None:
        self.tools.cancel()  # an undo under a drag: the drag's start is gone
        self.turn.cancel()
        self.windows.cancel()
        self.sync()

    def take_focus(self) -> str | None:
        label, self._focus = self._focus, None
        return label

    def focus(self, dock: str) -> None:
        """Brings the dock labelled `dock` to the front after this change."""
        self._focus = dock

    def pointer(self, event: Pointer) -> Gesture:
        """The turn gizmo's handle, then picking and the volume gizmo (`tools`); a drag off a
        handle stays the camera's."""
        got = self.turn.pointer(event)
        return self.tools.pointer(event) if got is None else got

    def key(self, event: Key) -> bool:
        """The turn gizmo's, the picked volume's keys, then the transport's while a clip is on
        screen."""
        if event.mods == Mod.NONE and event.name == "Escape" and self.turn.dragged is not None:
            self.turn.cancel()
            return True
        if event.mods == Mod.NONE and event.name == TURN_KEY.keys[0]:
            self.turn.shown = not self.turn.shown
            self.turn.cancel()
            return True
        if self.tools.key(event):
            return True
        acts: dict[str, Callable[[], None]] = {
            PLAY.keys[0]: self.play_pause,
            STEP.keys[0]: lambda: self.step(-1),
            STEP.keys[1]: lambda: self.step(1),
            REWIND.keys[0]: self.rewind,
        }
        action = acts.get(event.name)
        if (
            action is None
            or event.mods != Mod.NONE
            or self._viewport is None
            or self._viewport.clip is None
        ):
            return False
        action()
        return True

    def shortcuts(self) -> Sequence[Shortcut]:
        return (PLAY, STEP, REWIND, TURN_KEY, *VOLUME_KEYS)

    def hint(self) -> str:
        scene, viewport = self.scene, self._viewport
        if scene is None:
            return "Pick a port on the start page, or open one with File > Open"
        if self.doc is None and self.species_doc is not None:
            return BRAIN_HINT
        bits = []
        clip = None if viewport is None else viewport.clip
        if viewport is None or clip is None:
            bits.append("Pick an action in Actions, or a clip in Clips, to play it")
        else:
            found = self.manifest_clip(clip.slot)
            name = f" {found[0]}" if found else ""
            bits += [
                f"clip {clip.slot}{name}",
                f"{keys(PLAY.keys)} {'pause' if viewport.playback.playing else 'play'}",
                f"{keys(STEP.keys)} step a frame",
                f"{keys(REWIND.keys)} rewind",
            ]
        picked = self.tools.hint()
        target = self.turn.target()
        if picked:
            bits.append(picked)
        elif self.selected_set is not None:
            bits.append(f"hit group {self.selected_set}: pick one of its hitboxes in Hitboxes")
        elif target is not None and target.writes is not None:
            bits.append(f"drag the ring's handle to set the turn \u00b7 {keys(TURN_KEY.keys)} hide")
        return " \u00b7 ".join(bits)

    def paint(self, overlay: Overlay) -> None:
        viewport.joint_labels(self, overlay)
        self.turn.paint(overlay)
        self.tools.paint(overlay)

    def reveal(self, target: Hashable, focus: str = "") -> None:
        """A finding's `(section, key)`: select it, bring its panel forward and land on `focus`.
        With a brain file open, `("node", id)` or `("routine", name)` of the script."""
        if not isinstance(target, tuple) or len(target) != 2:
            return
        self.landing = focus
        section, key = target
        manifest = self.manifest
        if manifest is None:
            if self.species_doc is not None:
                self._reveal_brain(section, key)
            return
        if section == "clips" and isinstance(key, str) and key in manifest.clips:
            slot = clips.anim_of(manifest.clips[key], self.sources())
            if slot is None:
                self.play_source(manifest.clips[key].id)
            else:
                self.play_slot(slot)
            self.focus("Clips")
        elif section == "moves" and isinstance(key, str) and key in manifest.moves:
            self.select_move(key)
            self.focus("Moves" if manifest.moves[key].own else "Actions")
        elif section == "block" and isinstance(key, str) and key in manifest.behaviour.blocks:
            self._block = key
            self.focus("Behaviour")
        elif section == "behaviour":
            self.focus("Behaviour")
        elif section == "hurtbox" and isinstance(key, int) and key < len(manifest.hurtboxes):
            self.show_parts, self.parts_source = True, PORT
            self.sync_hitboxes()
            self.select_volume(key)
            part = manifest.hurtboxes[key].part
            if part is not None:
                self.select_part(part & hitzone.PART_MASK)
            self.focus("Parts")
        elif section == "part" and isinstance(key, int):
            self.show_parts, self.parts_source = True, PORT
            self.sync_hitboxes()
            self.select_part(key)
            self.focus("Parts")
        elif section == "hitzone" and isinstance(key, int):
            self.parts_source, self.show_state = PORT, key
            self.focus("Parts")
        elif section == "hitbox" and isinstance(key, int) and key < len(manifest.hitboxes):
            self.show_attacks, self.attacks_source = True, PORT
            self.select_set(manifest.hitboxes[key].set)
            self.sync_attacks()
            self.select_attack_volume(key)
            self.focus("Hitboxes")
        elif section == "set" and isinstance(key, int):
            self.edit_set(key)
        elif section == "attack" and isinstance(key, int) and key < len(manifest.attacks):
            attack, host = manifest.attacks[key], self.host_attacks()
            rec = None if host is None else host.attack(attack.id)
            known = (
                host is not None
                and attack.volume is not None
                and host.set(attack.volume) is not None
            )
            vol = attack.volume if known else None if rec is None else rec.volume
            self.show_attacks, self.attacks_source = True, PORT
            if vol is not None:
                self.select_set(vol)
            self.sync_attacks()
            self.focus("Hitboxes")
        elif section == "effect" and isinstance(key, int) and key < len(manifest.effects):
            effect = manifest.effects[key]
            if self._viewport is not None:
                self._viewport.select_joint(effect.bone)
            if (
                effect.move in manifest.moves
                and (pair := manifest.moves[effect.move].pair) is not None
            ):
                self.select_action(*pair, effect.move)
            self.focus("Actions")

    def close(self) -> None:
        if self._preview is not None:
            self._preview.release()
            self._preview = None
        if self._viewport is not None:
            self._viewport.release()
            self._viewport = None
        self.errands.drop()
        self.workers.shutdown(READS, BRAIN, errands.POOL)

    # what the document says

    @property
    def manifest(self) -> Manifest | None:
        return None if self.doc is None else self.doc.manifest

    def sync(self) -> None:
        """Re-reads everything the manifest decides."""
        self._relayout()
        manifest = self.manifest
        self._seen = manifest
        if self._splice is not None and self._splice[0] is not manifest:
            self._drop_splice()
        if self.scene is not None and manifest is not None:
            self.scene.attach_manifest(manifest)
        self._vocab = None
        if self.pair is None and manifest is not None and self.move not in manifest.moves:
            self.move = None  # an undo took the own move away
        move_def = self.own_move()
        if move_def is None or not 0 <= (self.picked_window or 0) < len(move_def.attacks):
            self.picked_window = None
        self.sync_steer()
        self.sync_hitboxes()
        self.sync_attacks()
        self.recompute_alignment()

    def edit(self, what: str, action: Callable[[], object]) -> bool:
        """Runs a session call, a refusal reported instead of raised; `what` (or the call's own
        message) goes to the status bar."""
        try:
            got = action()
        except ManifestError as error:
            self.message = str(error)
            return False
        self.sync()
        self.message = got if isinstance(got, str) and not what else what
        return True

    def edit_volume(self, which: str, index: int, **fields: Any) -> bool:
        """Fields of volume `index` of `which` (`HURT`, `HIT`), one undo step: the forms' and the
        gizmo's one way in."""
        sess = self.part_session if which == HURT else self.attack_session
        if sess is None:
            self.message = "no manifest to write to"
            return False
        msg = f"{NOUN[which]} {index}: {describe(fields)}"
        return self.edit(msg, lambda: sess.edit_volume(index, **fields))

    def save(self) -> None:
        doc = self.document
        if doc is None:
            self.message = "this scene has no manifest file"
            return
        try:
            self.message = f"saved {doc.save()}"
        except (OSError, ManifestError, BrainFileError) as error:
            self.message = f"{type(error).__name__}: {error}"

    def revert(self) -> None:
        if self.doc is not None:
            self.doc.revert()
        elif self.species_doc is not None:
            self.species_doc.revert()
        else:
            return
        self.sync()
        self.message = "back to the file on disk"

    # the runtime module: the manifest as it is now, saved or not (its header says which)

    def exportable(self) -> bool:
        """The manifest has tables the runtime module carries, or its donor can give it some."""
        return self.manifest is not None and self._tables(self.manifest)

    @staticmethod
    def _tables(manifest: Manifest) -> bool:
        return hit_tables.has_tables(manifest) or runtime.derives(manifest)

    def _module(self) -> Callable[[], HitModule]:
        """Takes the document as it is now. Called, it derives what the port's donor adds from the
        games, so only an errand's `make` calls it."""
        if self.doc is None:
            raise ValueError("no port manifest open")
        manifest, host = self.doc.manifest, hit_tables.host(self.host_intel())
        source = f"{layout.source_of(manifest)}, unsaved edits" if self.doc.dirty else ""
        games = self.games(manifest) if runtime.derives(manifest) else Data()
        return lambda: runtime.expanded(manifest, host, games, source)

    def _start(self, errand: Errand[Any]) -> None:
        """Runs `errand` on its worker unless one is under way; `finished` takes what came of
        it."""
        if self.errands.busy is not None:
            self.message = f"{errand.failed}: {self.errands.busy}"
            return
        ahead = self.workers.running(errands.POOL)
        self.errands.start(self.workers, errand)
        first = self.manifest is not None and runtime.walks(self.manifest)
        why = f" (waits until this ends: {ahead})" if ahead else FIRST if first else ""
        self.message = f"{errand.what}\u2026{why}"

    def finished(self) -> Callable[[], object] | None:
        return self._take_errand if self.errands.done() else None

    def _take_errand(self) -> None:
        self.message = self.errands.take()

    def export_hit(self) -> None:
        """`<name>_hit.lua` in the working directory."""

        def send(module: HitModule) -> str:
            path = runtime.export(module).resolve()
            return f"wrote {path} (id {hit_tables.content_id(module.manifest, module.brought)})"

        try:
            make = self._module()
        except (OSError, ValueError) as error:
            self.message = f"not written: {error}"
            return
        self._start(Errand("writing the hitboxes to a file", "not written", make, send))

    def deploy_hit(self) -> None:
        """Exported fresh into the studio's cache, then copied with a stale `mhfu_port.lua`
        to the memory stick's mods folder."""
        mods, shown = self.mods_dir(), self.manifest

        def send(module: HitModule) -> str:
            manifest = module.manifest
            out = runtime.cache_dir() / hit_tables.module_name(manifest)
            dep = runtime.ship(module, out, mods_dir=mods)
            lib = "" if dep.library is None else f" and {runtime.LIB_SUBDIR}/{runtime.LIBRARY}"
            return (
                f"sent {dep.module.name}{lib} to {_home(dep.module.parent)}; it applies when a mod"
                f" defines the port '{manifest.port.name}' and the monster is in the area (id"
                f" {hit_tables.content_id(manifest, module.brought)})"
            )

        def sent() -> None:
            self._sent = shown  # not `send`'s: with a `[brain]` that is a derived copy

        self._start(Errand("sending the hitboxes", "send failed", self._module(), send, sent))

    @staticmethod
    def mods_dir() -> Path:
        """The memory stick's mods folder; FileNotFoundError says why there is none."""
        return places.mods_dir()

    def send_blocker(self) -> str | None:
        manifest = self.manifest
        if manifest is None and self.species_doc is not None:
            return self.brain_send_blocker()
        if self.errands.busy is not None:
            return self.errands.busy
        if manifest is None:
            if self.scene is None:
                return "no port open: open a port manifest (ports/<name>.toml)"
            return "a bare PAC has no hit tables: open its port manifest (.toml) instead"
        if not self._tables(manifest):
            return (
                "nothing to send yet: your port has no hitboxes, hurtboxes or damage grid. Copy"
                " the base monster's in Hitboxes or Parts first."
            )
        if gap := self._games_gap(manifest):
            return f"cannot send: {gap}"
        try:
            if hit_tables.has_tables(manifest):  # a derived table is checked when it is made
                hit_tables.check(manifest, hit_tables.host(self.host_intel()))
        except ManifestError as error:
            return self._cannot("send", manifest, error)
        if manifest.brain is not None and self.count.busy:
            return COUNTING
        return self._stick_gap()

    def _stick_gap(self) -> str | None:
        """Why nothing can go onto the memory stick."""
        try:
            self.mods_dir()
        except places.Missing as error:
            return f"no memory stick to send to: {error.words}"
        except FileNotFoundError as error:
            return f"the framework is not on the memory stick ({error}): install it there first"
        return None

    def send(self) -> None:
        """What is open to the game, no save needed: a brain file's script (`send_brain`), a port
        with a `[brain]` (`send_port`), the hit tables of one without (`deploy_hit`)."""
        manifest = self.manifest
        if manifest is None and self.species_doc is not None:
            self.send_brain()
            return
        try:
            if manifest is not None and manifest.brain is not None:
                self.send_port(manifest)
            else:
                self.deploy_hit()
        except (OSError, ValueError) as error:
            self.message = f"send failed: {error}"

    def send_port(self, manifest: Manifest) -> None:
        """`manifest`'s script and modules onto the memory stick (`move_game.deploy`), and the
        script into a hunt with the port in it."""
        games, mods, to_hunt = self.games(manifest), self.mods_dir(), self._to_hunt()

        def send(made: Made) -> str:
            assert made.brain is not None
            if gap := move_game.other_model(made, mods):
                raise ValueError(gap)
            move_game.deploy(made, games, mods)
            return hunt.said(None, to_hunt(made.brain, manifest.port.name))

        def sent() -> None:
            self._sent = manifest

        self._start(
            Errand(
                "sending the port",
                "send failed",
                lambda: self.make_port(manifest, games),
                send,
                sent,
            )
        )

    def _to_hunt(self) -> Callable[[Built, str], hunt.Told | None]:
        """`hunt.put` for the game that runs when it is called; None from it when none does."""
        running, attach, push = self.game_running, self.game_session, self.push_script
        return lambda built, port: hunt.put(attach, push, built, port) if running() else None

    def _games_gap(self, manifest: Manifest) -> str | None:
        """What is missing of the games `_module` reads, None for a port it needs none for."""
        if not runtime.derives(manifest):
            return None
        try:
            self.games(manifest)
        except places.Missing as error:
            return error.words
        except (OSError, ValueError) as error:
            return str(error)
        return None

    def _cannot(self, verb: str, manifest: Manifest, error: ManifestError) -> str:
        """Why the tables cannot go: the missing intel when that is it, else `error`."""
        attacks = bool(manifest.hitboxes or manifest.attacks)
        gap = self.intel_gap("attack" if attacks else "part")
        what = "hitboxes or attacks" if attacks else "hurtboxes or the damage grid"
        return f"cannot {verb} {what}. {gap}" if gap else f"cannot {verb}: {error}"

    def push_blocker(self) -> str | None:
        """Why "Push to game" cannot run now; a game not attached is found by the push."""
        manifest = self.manifest
        if self.errands.busy is not None or manifest is None or not self._tables(manifest):
            return self.send_blocker()
        if gap := self._games_gap(manifest):
            return f"cannot push: {gap}"
        try:
            if hit_tables.has_tables(manifest):
                hit_tables.check(manifest, hit_tables.host(self.host_intel()))
        except ManifestError as error:
            return self._cannot("push", manifest, error)
        return None

    def push(self) -> None:
        """The hit tables straight into the running game, read back; no save, no stick."""
        try:
            make = self._module()
        except (OSError, ValueError) as error:
            self.message = f"push failed: {error}"
            return

        def send(module: HitModule) -> str:
            return push.to_game(module).describe()

        self._start(Errand("pushing the hitboxes into the game", "push failed", make, send))

    # the games and the intel

    def games(self, manifest: Manifest) -> Data:
        """What the port reads; `places.Missing` says which folder of its donor's is not there."""
        if self._data is None:
            self._data = places.games()
        self._data.ready(manifest.source.game)
        return self._data

    def extracted(self) -> Extracted:
        return self._data.mhfu if self._data is not None else places.extracted()

    def locate(self) -> None:
        """Other games from `places`: what was read from the old ones goes."""
        found = _roots()
        if self._handed or found == self._found:
            return
        self._found, self._data = found, None
        self.errands.drop()
        self._drop_builds()
        for held in (self._shown, self._past, self._making, self._failed, self._build_errors):
            held.clear()
        self.intel_cache.clear()
        self.intel_errors.clear()
        self.host_scenes.clear()
        if self._survey is not None:
            self._survey.cancel()
        self.hosts, self._survey = None, None
        self._coverage = self._vocab = self._ends = None
        if self.doc is not None:
            self.doc.intel = self.host_intel()

    def intel_of(self, species_id: int | None) -> SpeciesIntel | None:
        if species_id is None:
            return None
        if species_id not in self.intel_cache:
            try:
                root = None if self.intel_root is not None else self.extracted().root
                self.intel_cache[species_id] = species.load(species_id, self.intel_root, root)
            except places.Missing as error:
                self.intel_errors[species_id] = error.words
                self.intel_cache[species_id] = None
            except LookupError as error:
                self.intel_errors[species_id] = str(error)
                self.intel_cache[species_id] = None
            except (OSError, ValueError) as error:
                self.intel_errors[species_id] = f"reading or building it failed ({error})"
                self.message = (
                    f"no data for {species.label(species_id)}: {self.intel_errors[species_id]}"
                )
                self.intel_cache[species_id] = None
        return self.intel_cache[species_id]

    def intel_gap(self, what: str, species_id: int | None = None) -> str:
        """Why `species_id`'s (the base monster's by default) `what` intel ("part", "attack",
        "action") is missing, and what to do; empty when it is there."""
        species_id = self.host_species if species_id is None else species_id
        if species_id is None:
            return "No base monster: a bare PAC names none. Open its port manifest (.toml) instead."
        species_intel = self.intel_of(species_id)
        if species_intel is None:
            why = self.intel_errors.get(species_id, "it was not loaded")
            return f"No {WORDS[what]} data for {species.label(species_id)}: {why}."
        if what == "part" and not species_intel.parts.present:
            why = species_intel.parts.grid_reason
        elif what == "attack" and not species_intel.attacks.present:
            why = species_intel.attacks.reason
        else:
            return ""
        name = species.label(species_id)
        return f"No {WORDS[what]} data for {name}: its code has none the studio reads ({why})."

    @property
    def host_species(self) -> int | None:
        manifest = self.manifest
        return None if manifest is None else manifest.port.host_species

    def host_intel(self) -> SpeciesIntel | None:
        return self.intel_of(self.host_species)

    def host_parts(self) -> PartIntel | None:
        """The host's part intel: the volumes the port rides, whatever overlay is browsed."""
        species_intel = self.host_intel()
        return (
            species_intel.parts
            if species_intel is not None and species_intel.parts.present
            else None
        )

    def host_attacks(self) -> AttackIntel | None:
        species_intel = self.host_intel()
        return (
            species_intel.attacks
            if species_intel is not None and species_intel.attacks.present
            else None
        )

    @property
    def browsing_species(self) -> int | None:
        return self.host_species if self.browse is None else self.browse

    @property
    def browsing_the_host(self) -> bool:
        return self.browsing_species == self.host_species

    @property
    def intel(self) -> SpeciesIntel | None:
        """The overlay the Actions panel shows: the host's unless browsing another."""
        return self.intel_of(self.browsing_species)

    def browse_species(self, species_id: int) -> None:
        """Another overlay's action table: comparing, not re-hosting (host_species also picks
        the host PAC the porter files clips into, so changing it is a rebuild)."""
        self.browse = int(species_id)
        self.clear_pair()
        self.sync_reference()

    def host_options(self) -> list[HostSummary] | None:
        """Every overlay summarised, surveyed in the background on first ask (building the
        cache takes a minute); None until it is done."""
        if self.hosts is not None:
            return self.hosts
        if self._survey is None:
            try:
                root = None if self.intel_root is not None else self.extracted().root
            except places.Missing as error:
                self.message = f"could not compare the monsters: {error.words}"
                self.hosts = []
                return self.hosts
            self._survey = self.workers.submit(
                READS, "survey the monsters", species.survey, self.intel_root, root
            )
        if not self._survey.done():
            return None
        try:
            self.hosts = self._survey.result()
        except (OSError, ValueError) as error:
            self.message = f"could not compare the monsters: {error}"
            self.hosts = []
        return self.hosts

    # the AI script

    @property
    def brain_species(self) -> int | None:
        """The species row the Brain tab shows: the one `browse_brain` picked, else the port's
        base monster, else the opened monster PAC's."""
        if self.brain_pick is not None:
            return self.brain_pick
        if self.host_species is not None:
            return self.host_species
        path = None if self.scene is None else self.scene.path
        return None if path is None else species.of_model_file(path)

    def browse_brain(self, row: int) -> None:
        self.brain_pick = int(row)
        self.count.reset()

    def brain_model(self, row: int) -> Path | None:
        """The model to open, with its overlay's brain file, when the Brain tab picks species row
        `row`: a monster of the game's own is open and its brain file does not take edits for
        `row`. None to read `row` in place: a port is open, the open file serves it, or there is
        no such model."""
        if self.doc is not None or self.species_doc is None or self.brain_editable(row):
            return None
        game = self._brain_game()
        path = None if game is None else game.path(files.monster_pac(row))
        return path if path is not None and path.is_file() else None

    def _brain_game(self) -> Extracted | None:
        """The game the scripts are read from; None, `brain_note` saying why, without one."""
        try:
            game = self.extracted()
        except places.Missing as error:
            self.brain_note = error.words
            return None
        self.brain_note = ""
        return game

    def brain_rows(self) -> dict[int, int] | None:
        """The script rows the overlays serve, each with its overlay's species: what the choice
        of species lists. The first call starts the scan (seconds, on the brain worker, behind
        any decode asked before it); None until it is done."""
        game = self._brain_game()
        if game is None:
            return None
        root = game.root
        if root not in self._brain_rows:
            scan = self._brain_scans.get(root)
            if scan is None:
                self._brain_scans[root] = self.workers.submit(
                    BRAIN, "list the AI scripts", self.scan_brain, game
                )
                return None
            if not scan.done():
                return None
            del self._brain_scans[root]
            try:
                self._brain_rows[root] = scan.result()
            except (OSError, ValueError, LookupError) as error:
                self.message = f"could not list the AI scripts: {error}"
                self._brain_rows[root] = {}
        return self._brain_rows[root]

    def brain_headers(self, row: int) -> list[brain.Variant]:
        """The row's headers and the map types each runs; empty until its program is decoded."""
        game = self._brain_game()
        program = None if game is None else self._programs.get((game.root, row))
        return [] if program is None else brain.variants(program)

    def brain_error(self, row: int) -> str:
        """Why `row` has no script view: a sentence; empty while it is on its way or there."""
        game = self._brain_game()
        if game is None:
            return self.brain_note
        return self._brain_errors.get((game.root, row)) or self._build_errors.get(row, "")

    def brain(self, row: int, header: str | None = None) -> BrainView | None:
        """Species row `row`'s script as `header` runs it: by default the header most map types
        use, and an unknown one is the default. None until the brain worker has decoded it
        (seconds for the biggest): ask again from the next sync, until `brain_error` has a
        reason. Another header of a decoded row is quick."""
        game = self._brain_game()
        if game is None:
            return None
        root = game.root
        asked = (root, row, header)
        decoded = self._programs.get((root, row))
        key = asked if decoded is None else (root, row, brain.pick_header(decoded, header))
        if key in self._brain_views:
            return self._brain_views[key]
        if (root, row) in self._brain_errors:
            return None
        job = self._brain_jobs.get(asked)
        if job is None:
            known = frozenset(self.intel_cache)
            self._brain_jobs[asked] = self.workers.submit(
                BRAIN, f"decode {species.label(row)}", self._make_brain, game, row, header, known
            )
            return None
        if not job.done():
            return None
        del self._brain_jobs[asked]
        label = species.label(row)
        try:
            built = job.result()
        except brain.NoScript:
            self._brain_errors[root, row] = f"{label} has no AI script the studio reads"
            return None
        except (OSError, ValueError, LookupError) as error:
            self._brain_errors[root, row] = f"reading the AI script of {label} failed ({error})"
            return None
        if built.species is not None and built.intel is not None:
            self.intel_cache.setdefault(built.species, built.intel)
        self._label_brain(built.view, built.species)
        self._brain_views[key] = self._brain_views[root, row, built.view.header] = built.view
        return built.view

    def _make_brain(
        self, game: Extracted, row: int, header: str | None, known: frozenset[int]
    ) -> _Brain:
        """On the brain worker: the program (decoded once per row) as `header` runs it, and the
        intel that labels it unless `known` has it."""
        program = self._programs.get((game.root, row))
        if program is None:
            program = self._programs[game.root, row] = self.decode_brain(game, row)
        view = brain.view(program, brain.pick_header(program, header))
        species_id = row if row in files.EM_SPECIES else self.scan_brain(game).get(row)
        species_intel = None
        if species_id is not None and species_id not in known:
            root = None if self.intel_root is not None else game.root
            try:
                species_intel = species.find(species_id, self.intel_root, root)
            except (OSError, ValueError):
                pass  # intel_of says why, on the GUI thread
        return _Brain(view, species_id, species_intel)

    def _label_brain(self, view: BrainView, species_id: int | None) -> None:
        """What each `enter` line plays, from the intel of the overlay that serves the row."""
        if species_id is None or self.intel_of(species_id) is None:
            return
        for line, (main, sub) in view.enters.items():
            view.labels[line] = self.plays(main, sub, species=species_id).text()

    def poll_follow(self, view: BrainView | None) -> bool:
        """One step of Follow the game, at most one read a second; True when its marks changed.
        A view of an edited build is marked from that build's image."""
        heads = [] if view is None else self.brain_headers(view.row)
        return self.follow.poll(
            view, heads, self.game_running(), self._ask_follow, self._followed(view)
        )

    def place_follow(self, view: BrainView | None) -> bool:
        """Marks `view`, a new one, from the last read of the game; True when they changed."""
        heads = [] if view is None else self.brain_headers(view.row)
        return self.follow.place(view, heads, self._followed(view))

    def _ask_follow(self, row: int, known: Container | None) -> Task[brain_game.Read]:
        return self.workers.submit(
            READS,
            "follow the game",
            self.read_follow,
            self.game_session,
            row,
            known,
            self.follow.seen,
            self.manifest is not None and row == self.host_species,
            periodic=True,
        )

    def _followed(self, view: BrainView | None) -> Built | None:
        """The build `view` shows: Follow and Count read the monster against its image."""
        if view is None:
            return None
        for held in (self._shown.get(view.row), self._past.get(view.row)):
            if held is not None and held.has(view):
                return held.built
        return None

    def count_brain(self, seconds: float = brain_game.SECONDS, *, port: bool = False) -> bool:
        """Counts the followed monster's script by node for `seconds` emulated seconds, on the
        worker Follow reads on (`count` holds the answer), against the build shown, with `port`
        the open port's; False, `count.status` in `message`, when it cannot start."""
        if self.errands.busy is not None:
            self.message = f"not counted: {self.errands.busy}"
            return False
        row = self.brain_species
        lift = None if row is None else self.brain_lift(row)
        built = self._shown_build(row, port=port)
        started = self.count.start(built, self._run_trace, seconds, lift)
        if not started:
            self.message = self.count.status
        return started

    def poll_count(self, *, port: bool = False) -> bool:
        """Takes a finished count; True when what the tab shows changed."""
        return self.count.poll(self._shown_build(self.brain_species, port=port))

    def table_counts(self, row: int, *, port: bool = False) -> brain_game.Counted | None:
        """The last count, when it is of the combat tables shown."""
        got = self.count.result
        return got if got is not None and got.id in self._shown_ids(row, port=port) else None

    def hunt_line(self, row: int, *, port: bool = False) -> str:
        """Whether the monster followed runs the combat tables shown, else what Follow says."""
        target, ids = self.follow.target, self._shown_ids(row, port=port)
        if target is None:
            return self.follow.status
        who = f"The {target.port or species.short(row)} in the hunt"
        known = target.id is not None or target.runs == brain_game.NATIVE
        if known and target.id in ids:
            return f"{who} runs these tables"
        sends = self.manifest.port.name if port and self.manifest is not None else ""
        if target.port != sends or not (port or self.brain_editable(row)):
            return f"{who} runs a script of its own, not these tables"
        if not ids:
            return f"{who} does not run these tables: {brain_game.NOT_BUILT}"
        return f"{who} does not run these tables yet: Send puts them in"

    def _shown_build(self, row: int | None, *, port: bool = False) -> Built | None:
        """The build shown for `row`; with `port` the open port's."""
        if port:
            spliced = self.port_shown()
            return None if spliced is None else spliced.built
        held = None if row is None else self._shown.get(row)
        return None if held is None else held.built

    def _shown_ids(self, row: int, *, port: bool = False) -> set[int | None]:
        """The container ids of the scripts that have the tables shown, None for the game's own;
        empty for a build with errors."""
        built = self._shown_build(row, port=port)
        own = not port and (built is None or built.edits.is_empty())
        ids: set[int | None] = {None} if own else set()
        return ids if built is None or built.id is None else ids | {built.id}

    def _run_trace(self, entity: int, seconds: float) -> Task[Trace]:
        return self.workers.submit(READS, f"count {seconds:g} s", self._trace, entity, seconds)

    def _trace(self, entity: int, seconds: float) -> Trace:
        with self.game_session() as session:
            return self.trace_script(session, entity, seconds)

    # the brain editor: a brain file's builds, and what the Brain tab draws from them

    def brain_editable(self, row: int) -> bool:
        """The open brain file takes edits for species row `row`: its overlay serves it."""
        doc = self.species_doc
        if doc is None:
            return False
        if row == doc.overlay:
            return True
        game = self._brain_game()
        serves = None if game is None else self._brain_rows.get(game.root)
        return serves is not None and serves.get(row) == doc.overlay

    def brain_lift(self, row: int) -> ir.Program | None:
        """The game's own program of `row`, as the worker decoded it; None until then. The
        gestures edit against it."""
        game = self._brain_game()
        return None if game is None else self._programs.get((game.root, row))

    def brain_names(self, row: int) -> dict[str, str]:
        """The display names the file gives routines of `row`, by routine name."""
        edit_set = None if self.species_doc is None else self.species_doc.brainfile.edits(row)
        return {} if edit_set is None else dict(edit_set.names)

    def brain_notes(self, row: int) -> dict[str, str]:
        """The notes the file gives nodes, inserts and routines of `row`, by id."""
        edit_set = None if self.species_doc is None else self.species_doc.brainfile.edits(row)
        return {} if edit_set is None else dict(edit_set.notes)

    def brain_pairs(self, row: int | None = None) -> dict[Pair, str]:
        """What names a move pair of `row`'s script (the open file's overlay without one): the
        file's own names where it takes edits for the row, else what the species' intel says
        plays (`plays`). Labels the graph and the bar's pair list."""
        doc = self.species_doc
        if doc is not None and (row is None or self.brain_editable(row)):
            overlay: int | None = doc.overlay
            named = doc.brainfile.pairs
        else:
            overlay, named = None if row is None else self._overlay_of(row), {}
        if overlay is None:
            return self._no_pairs
        species_intel = self.intel_cache.get(overlay)
        key = (overlay, id(species_intel), id(self.manifest), *sorted(named.items()))
        if self._pairs is None or self._pairs[0] != key:
            labels: dict[Pair, str] = {}
            if species_intel is not None:
                for pair_intel in species_intel:
                    what = self.plays(pair_intel.main, pair_intel.sub, species=overlay)
                    if what.slot is not None:
                        labels[pair_intel.main, pair_intel.sub] = what.text()
            self._pairs = (key, labels | named)
        return self._pairs[1]

    def _overlay_of(self, row: int) -> int | None:
        """The species whose overlay serves script row `row`."""
        game = self._brain_game()
        if row in files.EM_SPECIES or game is None:
            return row if row in files.EM_SPECIES else None
        return self._brain_rows.get(game.root, {}).get(row)

    def brain_words(self, row: int) -> cat.Words:
        """What the numbers of `row`'s script are called (`gamewords.read`): one object while what
        it is made of stays."""
        doc, game = self.species_doc, self._brain_game()
        pairs = self.brain_pairs(row)
        key = (row, game, id(doc), None if doc is None else doc.version, id(pairs))
        if self._words is None or self._words[0] != key:
            brain_file = None if doc is None else doc.brainfile
            names = self.brain_names(row)
            self._words = (key, gamewords.read(game, row, pairs, names, brain_file))
        return self._words[1]

    # the combat sheets

    def brain_combat(
        self, row: int, header: str | None = None, *, port: bool = False
    ) -> CombatSheets | None:
        """The combat sheets of `row` as `header` runs them: of the build shown with a brain file
        open, else of the game's program, or of the port's spliced brain. Read on the brain
        worker, once per program and header; while another program's are read the last ones
        stay. None until the first, and `brain_combat_error` says why there will be none."""
        found = self._combat_source(row, header, port)
        if found is None:
            return None
        program, changes = found
        key = (row, brain.pick_header(program, header), port)
        job = self._combat_jobs.get(key)
        if job is not None and job[1].done():
            del self._combat_jobs[key]
            try:
                self._combats[key] = (job[0], job[1].result())
            except (OSError, ValueError, LookupError) as error:
                self._combats[key] = (job[0], f"reading the combat sheets failed ({error})")
            job = None
        held = self._combats.get(key)
        if job is None and (held is None or held[0] is not program):
            label = f"read the combat sheets of {species.label(row)}"
            task = self.workers.submit(BRAIN, label, _sheets_of, program, key[1], changes)
            self._combat_jobs[key] = (program, task)
        return held[1] if held is not None and isinstance(held[1], CombatSheets) else None

    def brain_combat_error(self, row: int, header: str | None = None, *, port: bool = False) -> str:
        """Why `brain_combat` has no sheets to give; empty while they are on their way."""
        found = self._combat_source(row, header, port)
        if found is None:
            return ""
        held = self._combats.get((row, brain.pick_header(found[0], header), port))
        return held[1] if held is not None and isinstance(held[1], str) else ""

    def brain_combat_pending(self) -> bool:
        """Some combat sheets are still being read."""
        return bool(self._combat_jobs)

    def _combat_source(
        self, row: int, header: str | None, port: bool
    ) -> tuple[ir.Program, combat_text.Changes] | None:
        """The program whose sheets show, and what was set in them."""
        if port:
            spliced = self.port_shown()
            if spliced is None or spliced.built is None:
                return None
            return spliced.built.program, spliced.built.applied.shares
        if self.brain_view(row, header) is None:  # the decode, or the build
            return None
        if self.brain_editable(row):
            built = self._shown[row].built
            return built.program, built.applied.shares
        lift = self.brain_lift(row)
        return None if lift is None else (lift, {})

    def table_misfits(self, row: int, *, port: bool = False) -> tuple[str, ...]:
        """What is set in the combat tables of `row` but fits no more, as messages."""
        if port:
            spliced = self.port_shown()
            return () if spliced is None else spliced.misfits
        return tuple(brain_edit.misfits_of(self._shown_findings(row)).values())

    def table_stalls(self, row: int, *, port: bool = False) -> frozenset[str]:
        """The columns of the combat tables of `row` where every combo can play nothing."""
        if port:
            spliced = self.port_shown()
            return frozenset() if spliced is None else spliced.stalls
        return brain_edit.stalls_of(self._shown_findings(row))

    def _shown_findings(self, row: int) -> Sequence[Finding]:
        held = self._shown.get(row) if self.brain_editable(row) else None
        return () if held is None else held.built.findings

    def table_combos(self, row: int, *, port: bool = False) -> brain_edit.Combos:
        """The combos of the modder's own for the tables of `row`, or of the open port."""
        if port:
            brain = None if self.manifest is None else self.manifest.brain
            return {} if brain is None else combat_edit.combo_lines(brain.combo)
        doc = self.species_doc if self.brain_editable(row) else None
        held = None if doc is None else doc.brainfile.edits(row)
        return {} if held is None else dict(held.combos)

    def table_situations(self, row: int, *, port: bool = False) -> Situations:
        """The tables of `row`, or of the open port, that are for a situation."""
        if port:
            brain = None if self.manifest is None else self.manifest.brain
            return read_situations({} if brain is None else brain.table)
        doc = self.species_doc if self.brain_editable(row) else None
        held = None if doc is None else doc.brainfile.edits(row)
        return Situations() if held is None else held.tables.copy()

    def table_moves(self, *, port: bool = False) -> port_cells.Moves:
        """The moves that only the script shown has, by what a combo calls them."""
        spliced = self.port_shown() if port else None
        return {} if spliced is None else spliced.moves

    def edit_tables(self, gesture: brain_edit.Shares, row: int, *, port: bool = False) -> bool:
        """`edit_brain` for a gesture on the combat tables; of the open port with `port`, whose
        manifest keeps what is set by the donor's addresses."""
        if not port:
            return self.edit_brain(gesture, row)
        doc, spliced = self.doc, self.port_shown()
        if doc is None or spliced is None or (built := spliced.built) is None:
            self.message = f"{gesture.label}: the port's brain is not spliced yet"
            return False

        def change(manifest: Manifest) -> None:
            assert manifest.brain is not None
            after = gesture.on_port(built, manifest.brain, spliced.moves)
            if after is manifest.brain:
                raise _Unchanged
            manifest.brain = after

        if not self._commits(gesture, lambda: doc.edit(change)):
            return False
        self.splice_port()
        return True

    def _commits(self, gesture: brain_edit.Gesture, commit: Callable[[], None]) -> bool:
        """Whether a gesture changed its document; `message` says what came of it."""
        why = ""
        try:
            commit()
        except _Unchanged:
            why = "nothing changes"
        except (EditError, BrainFileError, ManifestError) as error:
            why = str(error)
        self.message = f"{gesture.label}: {why}" if why else gesture.label
        return not why

    def splices(self, row: int) -> bool:
        """The open port has a `[brain]` of its own for `row`: the base monster's script with the
        donor's moves spliced in."""
        manifest = self.manifest
        return manifest is not None and manifest.brain is not None and row == self.host_species

    def splice_port(self) -> None:
        """Starts splicing the open port's `[brain]`, unless it is already for this manifest."""
        manifest = self.manifest
        if manifest is None or manifest.brain is None:
            return
        if self._splice is not None and self._splice[0] is manifest:
            return
        if gap := self._games_gap(manifest):
            self._splice = (manifest, PortBrain(errors=(gap,)))
            return
        label, games = f"splice the brain of {manifest.port.name}", self.games(manifest)
        task = self.workers.submit(errands.POOL, label, self.splice_brain, manifest, games)
        self._splice = (manifest, task)

    def _drop_splice(self) -> None:
        """Nobody takes the splice; one not started yet no longer holds up a Send."""
        if self._splice is not None and isinstance(self._splice[1], Task):
            self._splice[1].cancel()
        self._splice = None

    def splicing(self) -> bool:
        """`splice_port` is under way."""
        return self.port_brain() is None and self._splice is not None

    def port_brain(self) -> PortBrain | None:
        """What `splice_port` came to; None while it runs, before it is asked, and after the
        manifest changed."""
        if self._splice is None:
            return None
        manifest, made = self._splice
        if manifest is not self.manifest:
            self._drop_splice()
            return None
        if isinstance(made, PortBrain):
            return made
        if not made.done():
            return None
        self._splice = None  # what is no refusal is raised once, not at every look
        try:
            got = made.result()
        except errands.REFUSED as error:
            got = PortBrain(errors=(str(error),))
        self._splice = (manifest, got)
        return got

    def port_shown(self) -> PortBrain | None:
        """The newest brain that the open manifest was spliced to; while the next one is made the
        last stays."""
        made = self.port_brain()
        if made is not None and made.program is not None:
            self._port_last = (self.doc, made)
        doc, last = self._port_last
        return last if doc is self.doc else None

    def port_words(self, row: int) -> cat.Words:
        """`brain_words` for the port's spliced brain: its own moves named."""
        spliced, game = self.port_shown(), self._brain_game()
        made = None if spliced is None else spliced.brain_file
        pairs = self.brain_pairs(row)
        key = (row, game, id(made), id(pairs))
        if self._port_words is None or self._port_words[0] != key:
            named = pairs if made is None else pairs | made.pairs
            self._port_words = (key, gamewords.read(game, row, named, {}, made))
        return self._port_words[1]

    def brain_built(self, row: int) -> Built | None:
        """The newest build of `row` that is done: while the next computes this one stays, and
        `brain_pending` says there is one. None until the first, and for a row the file does not
        edit. Call it from the panel's sync, and from its timer while `brain_pending`."""
        held = self._advance(row)
        return None if held is None else held.built

    def brain_pending(self, row: int) -> bool:
        """What `brain_built` shows is not the build of the file as it is now: a change is
        waiting out the debounce, or its build is computing. False once it failed."""
        doc = self.species_doc
        if doc is None or self._builds is None or not self.brain_editable(row):
            return False
        if self._failed.get(row) == doc.version or self.brain_error(row):
            return False
        held = self._shown.get(row)
        return held is None or self._builds.current(row) is not held.built

    def brain_projection(self, row: int) -> script_graph.Projection | None:
        """The graphs of the build shown, one projection per build (the overview is made on the
        worker)."""
        held = self._shown.get(row)
        if held is None:
            return None
        words = self.brain_words(row)
        if words != held.words:
            held.proj = script_graph.Projection(held.built.applied, held.edited, words)
            held.words = words
            held.outlines.clear()
        return held.proj

    def brain_view(self, row: int, header: str | None = None) -> BrainView | None:
        """The script of `row` as `header` runs it, for the Brain tab: with a brain file that
        edits the row, the build shown (rows flagged `edited`, one view per build and header);
        else the game's own (`brain`). None until it is made; ask again from the next sync."""
        if not self.brain_editable(row):
            return self.brain(row, header)
        held = self._advance(row)
        if held is None:
            return None
        picked_header = brain.pick_header(held.built.program, header)
        if picked_header not in held.views:
            renderer = self._renderers.setdefault((row, picked_header), brain.Renderer())
            view = brain.view(held.built.program, picked_header, held.edited, renderer)
            self._label_brain(view, None if self.species_doc is None else self.species_doc.overlay)
            held.views[picked_header] = view
        return held.views[picked_header]

    def brain_outline(self, row: int, header: str | None = None) -> brain_graph.Outline | None:
        """The outline of the build shown, with the file's names and the build's findings."""
        proj = self.brain_projection(row)
        held = self._shown.get(row)
        if proj is None or held is None:
            return None
        picked_header = brain.pick_header(held.built.program, header)
        names = self.brain_names(row)
        key = (picked_header, tuple(sorted(names.items())))
        if key not in held.outlines:
            held.outlines[key] = brain_graph.outline(
                proj.overview(), picked_header, names, held.built.findings
            )
        return held.outlines[key]

    def brain_routine_graph(
        self, row: int, routine: str, header: str | None = None
    ) -> script_graph.RoutineGraph | None:
        """The graph of one routine of the build shown, its links through `header`."""
        proj, held = self.brain_projection(row), self._shown.get(row)
        if proj is None or held is None or routine not in proj.routines:
            return None
        return proj.routine(routine, brain.pick_header(held.built.program, header))

    def brain_plan(
        self, row: int, routine: str, scope: str = script_graph.ROOT, header: str | None = None
    ) -> brain_graph.Plan | None:
        """The nodes of one scope of a routine, before they are placed: the file's names and the
        build's findings counted on them."""
        routine_graph, held = self.brain_routine_graph(row, routine, header), self._shown.get(row)
        if routine_graph is None or held is None or scope not in routine_graph.scopes:
            return None
        return brain_graph.plan(
            routine_graph, scope, findings=held.built.findings, labels=self.brain_names(row)
        )

    def brain_bar(self, row: int, ref: str, header: str | None = None) -> brain_edit.Bar | None:
        """The operand bar of a node or arm of the build shown (`ref` is its id). The
        gestures' ids are this program's."""
        held = self._shown.get(row)
        if held is None or self.species_doc is None:
            return None
        try:
            node = self._index(held).node(ref)
        except KeyError:
            return None
        block = self._index(held).block_of(ref) if isinstance(node, ir.Arm) else None
        try:
            return brain_edit.bar(
                node,
                held.built.program,
                block=block,
                header=header,
                words=self.brain_words(row),
                fresh=sorted(held.built.edits.routines),
            )
        except EditError as error:
            self.message = str(error)
            return None

    def _index(self, held: _Shown) -> ir.Index:
        """The build's index, made once per build."""
        if held.index is None:
            held.index = ir.Index(held.built.program)
        return held.index

    def brain_move(self, row: int, ref: str) -> Pair | None:
        """The pair node `ref` of the build shown plays; None for a node that is no Move."""
        held = self._shown.get(row)
        if held is None:
            return None
        try:
            return brain.pair_of(self._index(held).node(ref))
        except KeyError:
            return None

    def move_reel(self, row: int, main: int, sub: int) -> previews.Reel:
        """What the miniature of row `row`'s move `(main, sub)` shows: named as the operand bar
        names it, the anims the action plays on the row's own model."""
        title = cat.pair_text(main, sub, self.brain_words(row).pairs)
        doc = self.species_doc
        if doc is None:
            return previews.Reel(title, why="No brain file is open")
        try:
            scene = self._model_of(row)
        except (OSError, ValueError, LookupError) as error:
            return previews.Reel(title, why=f"No model for {species.label(row)}: {error}")
        return previews.reel(title, scene, self.plays(main, sub, species=doc.overlay))

    def _model_of(self, row: int) -> Scene:
        """Species row `row`'s model: the one open when it is, else read from the game and kept
        for the next ask."""
        scene = self.scene
        if (
            scene is not None
            and scene.path is not None
            and species.of_model_file(scene.path) == row
        ):
            return scene
        path = self.extracted().path(files.monster_pac(row))
        if self._model is None or self._model[0] != path:
            self._model = (path, Scene.from_path(path))
        return self._model[1]

    def preview(self) -> MovePreview | None:
        """The miniature, on the 3D view's context, made the first time; None while the view
        has none. Call it inside `Studio.gl_current`."""
        if self._preview is None and self._viewport is not None:
            self._preview = MovePreview(self._viewport.ctx)
        return self._preview

    def brain_budget(self, row: int) -> Budget | None:
        """The build's run budget (`brain.budget_text`), worked out on the brain worker the first
        time it is asked, as it is the slow part of a check; None until then."""
        held = self._shown.get(row)
        if held is None:
            return None
        if held.budget is None:
            built = held.built
            held.budget = self.workers.submit(BRAIN, "work out the budget", lambda: built.budget)
        if not held.budget.done():
            return None
        try:
            return held.budget.result()
        except (LookupError, ValueError):
            return None

    def _advance(self, row: int) -> _Shown | None:
        """Takes a finished build of `row` and starts the next when the file has changed and the
        debounce has run out (the first build starts at once); the build shown, if any."""
        doc, builds = self.species_doc, self._builds
        if doc is None or builds is None or not self.brain_editable(row):
            return None
        if self.brain(row) is None:  # the decode and the intel, on the worker
            return None
        lift = self.brain_lift(row)
        if lift is None:
            return None
        now = self.clock()
        if doc.version != self._version:
            self._version, self._due = doc.version, now + DEBOUNCE
        making = self._making.get(row)
        if making is not None and making[1].done():
            del self._making[row]
            self._took(row, *making)
            making = None
        held = self._shown.get(row)
        stale = held is None or builds.current(row) is not held.built
        if making is None and stale and self._failed.get(row) != doc.version:
            if held is None or now >= self._due:
                job = self.workers.submit(
                    BRAIN,
                    f"build {species.label(row)}",
                    self._make_build,
                    builds,
                    row,
                    lift,
                    self.intel_cache.get(doc.overlay),
                    self.brain_words(row),
                )
                self._making[row] = (doc.version, job)
        return held

    def _took(self, row: int, version: int, job: Task[_Shown]) -> None:
        try:
            got = job.result()
        except (LookupError, ValueError, OSError) as error:
            self._build_errors[row] = f"building the script failed ({error})"
            self._failed[row] = version
            return
        self._build_errors.pop(row, None)
        self._failed.pop(row, None)
        if row in self._shown:
            self._past[row] = self._shown[row]
            budget = self._past[row].budget
            if budget is not None:
                budget.drop()  # `brain_budget` asks only for the build shown
        self._shown[row] = got

    @staticmethod
    def _make_build(
        builds: Builds,
        row: int,
        lift: ir.Program,
        intel: SpeciesIntel | None,
        words: cat.Words,
    ) -> _Shown:
        """On the brain worker: the row built, and its projection warmed so the outline costs
        the GUI thread nothing."""
        built = builds.get(row, lift, intel)
        edited = script_graph.edited_ids(built.applied)
        proj = script_graph.Projection(built.applied, edited, words)
        proj.overview()
        return _Shown(built, proj, words, edited)

    # gestures

    def edit_brain(self, gesture: brain_edit.Gesture, row: int | None = None) -> bool:
        """One gesture on the open brain file, one undo step. False, the reason in `message`, and
        nothing committed when it is refused or changes nothing, or when the view lags the file
        over new code (its ids follow its place, which a change renumbers; the game's ids hold,
        so those gestures go through while a build is pending). The panel runs it in
        `studio.act(g.label, ...)`."""
        doc = self.species_doc
        row = self.brain_species if row is None else row
        lift = None if row is None else self.brain_lift(row)
        if doc is None or row is None or not self.brain_editable(row):
            self.message = f"{gesture.label}: no brain file takes edits for this monster"
            return False
        if lift is None or self._lagging(row):
            self.message = f"{gesture.label}: the script is still building; try again in a moment"
            return False

        def change(brain_file: brainfile.BrainFile) -> None:
            before = brainfile.dumps(brain_file)
            gesture.edit(brain_file, row, lift)
            if brainfile.dumps(brain_file) == before:
                raise _Unchanged

        if not self._commits(gesture, lambda: doc.edit(change)):
            return False
        self._version, self._due = doc.version, self.clock() + DEBOUNCE
        return True

    def _lagging(self, row: int) -> bool:
        """The build shown is behind the file, or there is none, and one of them has new code."""
        if not self.brain_pending(row):
            return False
        held = self._shown.get(row)
        if held is None or self.species_doc is None:
            return True
        now = self.species_doc.brainfile.edits(row)
        return any(
            edit_set is not None and (edit_set.inserts or edit_set.routines)
            for edit_set in (now, held.built.edits)
        )

    # findings and where they are

    def _brain_findings(self) -> list[Finding]:
        """The findings of the build shown, for the shell: read from what the worker made, never
        computed here."""
        row = self.brain_species
        if row is None:
            return []
        held, names = self._shown.get(row), self.brain_names(row)
        found = (
            [] if held is None else [_finding(finding, names) for finding in held.built.findings]
        )
        if row in self._build_errors:
            found.append(Finding("error", "BUILD", self._build_errors[row]))
        return found

    def _reveal_brain(self, section: object, key: object) -> None:
        if section == "node" and isinstance(key, str):
            self.show_brain_node(key)
        elif section == "routine" and isinstance(key, str):
            self.show_brain_node(None, key)

    def show_brain_node(self, node: str | None, routine: str | None = None) -> bool:
        """Points the Brain tab at a node of the build shown (or a routine's start): sets
        `brain_focus` (the node's id), `brain_routine`, `brain_header` and `brain_scope`, the scope
        that draws it (`brain_graph.scope_for`), counts `brain_focused` and brings the tab
        forward. False, `message` saying why, when this script has no such place."""
        row = self.brain_species
        held = None if row is None else self._shown.get(row)
        if row is None or held is None:
            self.message = "the script is not built yet"
            return False
        if held.routines is None:
            held.routines = {
                x.id: routine.name
                for routine in held.built.program.routines()
                for x in ir.walk(routine.body)
                if x.id
            }
        name = routine if node is None else held.routines.get(node)
        proj = self.brain_projection(row)
        if name is None or proj is None or name not in proj.routines:
            self.message = f"{node or routine} is not in this script"
            return False
        runs = proj.reach.get(name, ())
        header = self.brain_header if self.brain_header in runs else next(iter(runs), None)
        header = brain.pick_header(held.built.program, header)
        routine_graph = proj.routine(name, header)
        here = self.brain_scope if self.brain_routine == name else script_graph.ROOT
        scope = (
            script_graph.ROOT if node is None else brain_graph.scope_for(routine_graph, node, here)
        )
        if scope is None:
            self.message = f"{node} is not in this script"
            return False
        self.brain_focus, self.brain_routine = node, name
        self.brain_header, self.brain_scope = header, scope
        self.brain_focused += 1
        self.focus("Brain")
        return True

    # Send

    def _brain_blocker(self) -> str | None:
        """Why the build shown cannot go anywhere: none, still building, or with errors."""
        row = self.brain_species
        held = None if row is None else self._shown.get(row)
        if row is None or not self.brain_editable(row):
            return "no brain file takes edits for this monster: open its brain file"
        if held is None or self.brain_pending(row):
            return "the script is still building; try again in a moment"
        if not held.built.ok:
            first = next(finding for finding in held.built.findings if finding.level == "error")
            return f"the script has errors, which Findings lists: {first.message}"
        return None

    def brain_send_blocker(self) -> str | None:
        """Why the brain can go neither to the memory stick nor to a running game now; whether its
        monster is in there is found by the send."""
        why = self._brain_blocker() or self.errands.busy or (COUNTING if self.count.busy else None)
        gap = self._stick_gap()
        return why or (gap if gap is not None and not self.game_running() else None)

    def send_brain(self) -> None:
        """The build shown onto the memory stick (`stick.ship`), for every quest from the next on,
        and into a hunt with its monster in it; no save is needed."""
        why = self.brain_send_blocker()
        row = self.brain_species
        held = None if row is None else self._shown.get(row)
        if why is not None or held is None:
            self.message = f"not sent: {why}"
            return
        built, gap, to_hunt = held.built, self._stick_gap(), self._to_hunt()
        root = None if gap is not None else places.path(places.MEMSTICK)

        def send(script: Built) -> str:
            if root is not None:
                stick.ship(script, root)
            return hunt.said(gap, to_hunt(script, ""))

        def sent() -> None:
            self._sent_brain = built.id

        self._start(Errand("sending the brain", "send failed", lambda: built, send, sent))

    def _brain_steps(self, doc: BrainDocument) -> Sequence[Step]:
        row = self.brain_species
        held = None if row is None else self._shown.get(row)
        build = None if held is None else held.built.id
        changed = doc.dirty or doc.can_undo()
        return (
            Step("Pick a node in the Brain tab", changed or self.brain_focus is not None),
            Step("Change it", changed),
            save_step(changed, doc.dirty),
            Step(self.send_label, build is not None and build == self._sent_brain, SEND_KEY),
        )

    # sessions

    @property
    def label_session(self) -> clips.LabelSession | None:
        if self._labels is None and self.doc is not None and self.scene is not None:
            sources = self.coverage()[0].sources()
            self._labels = clips.LabelSession(
                self.doc, self.clip_table(), self.scene.build_id, sources
            )
        return self._labels

    @property
    def part_session(self) -> PartSession | None:
        if self._parts is None and self.doc is not None and self.scene is not None:
            self._parts = PartSession(self.doc, self.scene.rig.joint_count)
        return self._parts

    @property
    def attack_session(self) -> AttackSession | None:
        if self._attacks is None and self.doc is not None and self.scene is not None:
            self._attacks = AttackSession(self.doc, self.scene.rig.joint_count)
        return self._attacks

    # clips

    def clip_table(self) -> Mapping[int, clips.Fingerprint]:
        """The open build's fingerprints."""
        scene = self.scene
        if scene is None:
            return {}
        if scene.game == MHFU and scene.pac is not None:
            return clips.pac_clip_table(scene.pac)
        return scene.clip_table()

    def coverage(self) -> tuple[clips.Coverage, list[str]]:
        """What is in each slot: needs the donor moveset and the host pack, and says so."""
        if self._coverage is None:
            self._coverage = self._measure_coverage()
        return self._coverage

    def _measure_coverage(self) -> tuple[clips.Coverage, list[str]]:
        scene, manifest, notes = self.scene, self.manifest, []
        if scene is None or scene.pac is None or scene.game != MHFU:
            cov = clips.Coverage()
            for clip in [] if scene is None else scene.clips:
                cov.slots[clip.slot] = clips.SlotCoverage(
                    clip.slot, clips.UNKNOWN, clip.frames, clip.loop
                )
            notes.append("this is the original's pack: the kinds describe a built port")
            return cov, notes
        port = slots.anim_of(scene.pac)
        if manifest is None:
            notes.append(
                "no manifest: anims cannot be sorted into kinds, and a name typed here has "
                "nowhere to go"
            )
            return clips.coverage(port), notes
        try:
            games = self.games(manifest)
        except FileNotFoundError as error:
            notes.append(f"no base monster's pack and no original moveset: {error}")
            return clips.coverage(port), notes
        host = donor = placed = None
        try:
            host = build.host(manifest, games)
        except (OSError, ValueError) as error:
            notes.append(f"base monster's pack unreadable ({error})")
        try:
            donor = inputs.donor(manifest, games)
        except (OSError, ValueError) as error:
            notes.append(f"original moveset unreadable ({error})")
        if host is not None and donor is not None:
            try:
                placed = donor.layout(manifest, host)
            except ValueError as error:
                notes.append(f"no clip layout ({error}): each anim read as its own clip id")
        return clips.coverage(
            port,
            None if host is None else host.anim,
            None if donor is None else donor.moveset(manifest.build).clips,
            placed,
        ), notes

    def vocabulary(self) -> clips.Vocabulary:
        if self._vocab is None:
            cov, notes = self.coverage()
            build = None if self.scene is None else self.scene.build_id
            self._vocab = clips.survey(self.manifest, self.clip_table(), cov, build, notes)
        return self._vocab

    def sources(self) -> dict[int, int]:
        """The open build's layout, entry -> donor id; empty without one (the pins say)."""
        placed = None if self.scene is None else self.scene.layout
        return {} if placed is None else placed.entries

    def manifest_clip(self, slot: int) -> tuple[str, ManifestClip] | None:
        manifest = self.manifest
        return None if manifest is None else clips.entry(manifest, slot, self.sources())

    def pick_clip(self, slot: int) -> None:
        """Selects `slot` for naming and loads its name and label into the boxes."""
        self.edit_slot = slot
        found = self.manifest_clip(slot)
        self.name_buf = found[0] if found else clip_key(slot)
        self.label_buf = found[1].label if found else ""

    def play_slot(self, slot: int) -> None:
        """Plays `slot` from frame 0, the host beside restarted with it."""
        if self.scene is None or self._viewport is None:
            return
        try:
            self._viewport.play_clip(self.scene.clip(slot))
        except KeyError:
            self.message = f"anim {slot} is not in this PAC"
            return
        self._viewport.playback.play()
        self.pick_clip(slot)
        self.sync_steer()
        self.recompute_alignment()

    def label(self) -> None:
        """Names the picked clip: the one in the picked anim, else a clip in none (by id)."""
        port_session, browser, cid = self.label_session, self.browser(), self.edit_clip
        if self.edit_slot is None and browser is not None and cid is not None:
            build = None if self.scene is None else self.scene.build_id
            self.edit("", lambda: browser.name(cid, self.name_buf, self.label_buf, build))
            return
        if port_session is None or self.edit_slot is None:
            self.message = "no manifest to write to"
            return
        slot = self.edit_slot
        self.edit(
            f"clips.{self.name_buf}",
            lambda: port_session.label(slot, self.name_buf, self.label_buf),
        )

    def set_impact_here(self) -> None:
        """The current frame becomes this clip's `impact_frame`."""
        port_session, viewport = self.label_session, self._viewport
        if port_session is None:
            self.message = "impact frames live in the manifest: open a port manifest"
            return
        if viewport is None or viewport.clip is None:
            self.message = "no clip is playing"
            return
        slot, frame = viewport.clip.slot, int(round(viewport.playback.phase))
        found = self.manifest_clip(slot)
        name = found[0] if found else self.name_buf or clip_key(slot)
        label = found[1].label if found else self.label_buf
        if self.edit("", lambda: port_session.label(slot, name, label, impact_frame=frame)):
            self.message = f"impact = frame {frame}.  {self.message}"

    def travel(self, slot: int) -> tuple[float, float]:
        """`root_travel`, once per clip: it samples the clip."""
        from mhfu_studio.monster.render.playback import root_travel

        if slot not in self._travel and self.scene is not None:
            self._travel[slot] = root_travel(self.scene, self.scene.clip(slot))
        return self._travel.get(slot, (0.0, 0.0))

    def joint_counts(self) -> dict[int, int]:
        from mhfu_studio.monster.render.skeleton import vertex_counts

        if self._counts is None:
            self._counts = {} if self.scene is None else vertex_counts(self.scene)
        return self._counts

    # the action

    def port_rig(self) -> align.PortRig | None:
        scene = self.scene
        if scene is None:
            return None
        driven = {joint for clip in scene.clips for joint in clip.driven}
        return align.PortRig(scene.rig.joint_count, driven, self.joint_counts())

    def select_pair(self, main: int, sub: int, move: str | None = None) -> None:
        """The action against the clip on screen, which keeps playing."""
        self.pair, self.move = (int(main), int(sub)), move
        self.recompute_alignment()
        self.follow_action()

    def action_rows(self) -> list[actions.ActionRow]:
        """The Actions rows, made again when the manifest, the intel or the coverage changes."""
        manifest, species_intel = self.manifest, self.host_intel()
        if manifest is None:
            return []
        cov = self.coverage()[0]
        made = (manifest, species_intel, cov)
        if self._rows is None or any(
            attack is not new_row for attack, new_row in zip(self._rows[0], made, strict=True)
        ):
            self._rows = (
                made,
                actions.rows(manifest, species_intel, cov, self.host_attacks(), self.host_species),
            )
        return self._rows[1]

    def plays(
        self, main: int, sub: int, move: str | None = None, species: int | None = None
    ) -> actions.Plays:
        """What plays in this port while the game is in the base monster's `(main, sub)`. For
        another `species`, what its own intel says: no port, so no clip names."""
        if species is not None and species != self.host_species:
            other = self.intel_of(species)
            pair_intel = None if other is None else other.pair(main, sub)
            return actions.plays_now(None, pair_intel, main, sub, None, clips.Coverage())
        species_intel = self.host_intel()
        pair_intel = None if species_intel is None else species_intel.pair(main, sub)
        return actions.plays_now(self.manifest, pair_intel, main, sub, move, self.coverage()[0])

    def select_action(self, main: int, sub: int, move: str | None = None) -> None:
        """The one way to pick an action (a row, the graph, the table of every action): `move`,
        else the one bound on it; what plays now from frame 0, the base monster's anim beside."""
        main, sub = int(main), int(sub)
        move = move if move is not None else actions.bound_move(self.manifest, main, sub)
        self.pair, self.move = (main, sub), move
        self.graph.picked = self.pair
        now = self.plays(main, sub, move) if self.browsing_the_host else None
        if now is not None and now.playable and now.slot is not None:
            self.play_slot(now.slot)
        elif self._viewport is not None and self._viewport.clip is not None:
            self.rewind()
            if now is not None:
                self.message = (
                    f"anim {now.slot} is not in this build: the game finds no clip for"
                    f" ({main},{sub})"
                    if now.slot is not None
                    else f"({main},{sub}) names no anim: the game keeps the clip it was playing"
                )
        self.recompute_alignment()
        self.follow_action()

    def clear_pair(self) -> None:
        self.pair, self.move, self.alignment, self.markers = None, None, None, []

    def recompute_alignment(self) -> None:
        """The host pair against the clip on screen; its length from the SCENE, since a
        rebuild moves clips and a stale length gives the wrong answer."""
        manifest = self.manifest
        if manifest is None or self.pair is None:
            self.alignment, self.markers = None, []
            return
        clip = None if self._viewport is None else self._viewport.clip
        found = None if clip is None else self.manifest_clip(clip.slot)
        move_def = manifest.moves.get(self.move or "")
        self.alignment = align.align_pair(
            manifest,
            self.pair[0],
            self.pair[1],
            self.intel,
            move=self.move,
            clip=found[0] if found else (clip.name if clip else None),
            slot=None if clip is None else clip.slot,
            clip_frames=None if clip is None else clip.frames,
            impact=found[1].impact_frame if found else None,
            allow_unentered=move_def.allow_unentered if move_def is not None else False,
            rig=self.port_rig(),
        )
        self.markers = self.alignment.markers

    def bind_move(self, name: str = "") -> None:
        """The clip on screen for the selected action, as `[moves.<name>]`: by default the
        selected move, updated in place (its claim kept), else a new
        `move_<main>_<sub>`; an unnamed clip gets a name."""
        alignment, port_session = self.alignment, self.label_session
        if alignment is None or port_session is None:
            return
        name = name.strip() or self.move or f"move_{alignment.main}_{alignment.sub}"
        if self.edit(
            "", lambda: port_session.bind_move(name, alignment.main, alignment.sub, alignment.slot)
        ):
            self.select_pair(alignment.main, alignment.sub, name)

    def unbind(self) -> None:
        """Removes the selected move: the action plays the base monster's anim again."""
        doc, name, pair = self.doc, self.move, self.pair
        if doc is None or name is None or pair is None:
            return
        if self.edit("", lambda: clips.drop_move(doc, name)):
            self.select_action(*pair)

    def rename_move(self, new: str) -> None:
        doc, old = self.doc, self.move
        if doc is not None and old is not None:
            if self.edit("", lambda: clips.rename_move(doc, old, new)):
                self.move = new.strip()

    # own moves (the Moves panel, the Timeline's attack lanes, the turn gizmo)

    def own_move(self) -> Move | None:
        """The selected move when it is an own move."""
        manifest, name = self.manifest, self.move
        move_def = None if manifest is None or name is None else manifest.moves.get(name)
        return move_def if move_def is not None and move_def.own else None

    def move_slot(self, move_def: Move) -> int | None:
        """The anim `move_def`'s clip plays in, or the preview of a clip in none
        (`preview_slot`)."""
        manifest = self.manifest
        if move_def.clip is None or manifest is None or move_def.clip not in manifest.clips:
            return move_def.anim
        clip = manifest.clips[move_def.clip]
        slot = clips.anim_of(clip, self.sources())
        return slot if slot is not None else clip_browser.preview_slot(clip.id)

    def own_move_on_screen(self) -> Move | None:
        """The selected own move while its clip is the one on screen."""
        move_def, viewport = self.own_move(), self._viewport
        if move_def is None or viewport is None or viewport.clip is None:
            return None
        return move_def if self.move_slot(move_def) == viewport.clip.slot else None

    def clip_name_on_screen(self) -> str | None:
        """The manifest's name for the clip on screen."""
        viewport, manifest = self._viewport, self.manifest
        if viewport is None or viewport.clip is None or manifest is None:
            return None
        if viewport.clip.slot < 0:
            return layout.holder(manifest, -1 - viewport.clip.slot)
        found = self.manifest_clip(viewport.clip.slot)
        return None if found is None else found[0]

    def select_move(self, name: str) -> None:
        """A move: a pair's as Actions picks it; an own one plays its clip, turning as it
        steers."""
        manifest = self.manifest
        move_def = None if manifest is None else manifest.moves.get(name)
        if move_def is None:
            self.message = f"no move {name!r}"
            return
        if move_def.pair is not None:
            self.select_action(*move_def.pair, name)
            return
        self.clear_pair()
        self.move, self.picked_window, self.next_window_id = name, None, None
        self.graph.picked = None
        self.play_move_clip(move_def)
        self.sync_steer()

    def play_move_clip(self, move_def: Move) -> None:
        """Plays `move_def`'s clip from frame 0."""
        slot = self.move_slot(move_def)
        if slot is not None and slot < 0:
            self.play_source(-1 - slot)
        elif slot is not None:
            self.play_slot(slot)

    def new_move(self, name: str = "") -> None:
        """An own move playing the clip on screen, named after it unless `name`; selected."""
        doc, viewport, manifest = self.doc, self._viewport, self.manifest
        if doc is None or manifest is None or viewport is None or viewport.clip is None:
            self.message = "play a clip first: a new move plays the clip on screen"
            return
        slot, held = viewport.clip.slot, self.clip_name_on_screen()
        base = held or (clip_key(slot) if slot >= 0 else "")
        name = name.strip() or authoring.free_name(manifest, base or "move")
        port_session = self.label_session
        if slot >= 0 and port_session is not None:
            done = self.edit("", lambda: port_session.own_move(name, slot))
        elif held is not None:
            done = self.edit("", lambda: authoring.new_move(doc, name, held))
        else:
            self.message = "this clip is in no anim: place it in Clips, then make a move of it"
            return
        if done:
            self.select_move(name)

    def delete_move(self) -> None:
        """The selected move goes; refused while another move, a block or an effect names it."""
        doc, name, pair = self.doc, self.move, self.pair
        if doc is None or name is None:
            return
        if self.edit("", lambda: clips.drop_move(doc, name)):
            if pair is not None:
                self.select_action(*pair)
            else:
                self.move = None
                self.sync_steer()

    def set_move(self, **fields: Any) -> bool:
        """`authoring.FIELDS` of the selected own move, one undo step."""
        doc, name = self.doc, self.move
        if doc is None or name is None:
            return False
        return self.edit("", lambda: authoring.set_fields(doc, name, **fields))

    def set_steer(self, **fields: Any) -> bool:
        """The selected own move's steer, one undo step; `fixed` starts over the clip's AI
        frames."""
        doc, name, viewport = self.doc, self.move, self._viewport
        if doc is None or name is None:
            return False
        hint = 1
        if viewport is not None and viewport.clip is not None and viewport.actor is not None:
            hint = max(1, round(viewport.clip.frames / max(viewport.playback.speed, 1e-6)))
        return self.edit("", lambda: authoring.set_steer(doc, name, hint, **fields))

    def sync_steer(self) -> None:
        """The view turns the port as the own move on screen steers, else as its clip does."""
        if self._viewport is not None:
            move_def = self.own_move_on_screen()
            self._viewport.set_steer(None if move_def is None else move_def.steer)

    def clip_turn(self) -> tuple[float, bool] | None:
        """Degrees the clip on screen turns YAW by its end, and whether the manifest sets it."""
        from mhfu_studio.monster.render.playback import end_turn

        viewport, manifest, held = self._viewport, self.manifest, self.clip_name_on_screen()
        if viewport is None or viewport.clip is None or viewport.scene is None:
            return None
        given = manifest is not None and held is not None and manifest.clips[held].turn is not None
        return end_turn(viewport.scene, viewport.clip), given

    def set_turn(self, deg: float | None) -> bool:
        """The turn the gizmo shows: a fixed steer's angle, else the clip on screen's `turn`
        (None: its own body's)."""
        target = self.turn.target()
        if target is not None and target.writes == "steer" and deg is not None:
            return self.set_steer(angle=deg)
        return self.set_clip_turn(deg)

    def set_clip_turn(self, deg: float | None) -> bool:
        """`[clips.x] turn` of the clip on screen, naming it when it has no name."""
        doc, viewport, held = self.doc, self._viewport, self.clip_name_on_screen()
        if doc is None or viewport is None or viewport.clip is None:
            self.message = "no clip of a port on screen"
            return False
        if held is not None:

            def change(manifest: Manifest) -> None:
                manifest.clips[held].turn = deg

            word = "its own body's" if deg is None else f"{deg:+g} degrees"
            ok = self.edit(f"clips.{held}: turns {word}", lambda: doc.edit(change))
        else:
            port_session, slot = self.label_session, viewport.clip.slot
            if port_session is None or slot < 0 or deg is None:
                self.message = "this clip is in no anim: place it in Clips first"
                return False
            ok = self.edit(
                "", lambda: port_session.label(slot, port_session.default_name(slot), turn=deg)
            )
        if ok:
            viewport.repose()
        return ok

    # sequences (the Moves panel, the Timeline's bar, the Clips table)

    def sequence_of(self, name: str | None = None) -> list[str]:
        """The moves of the sequence `name` (else the selected move) is in, in order."""
        manifest, name = self.manifest, name or self.move
        if manifest is None or name is None or name not in manifest.moves:
            return []
        return sequence.chain(manifest, sequence.head_of(manifest, name))

    def step_of(self, name: str) -> sequences.Step:
        """Move `name` as the strip and the bar show it: its clip's frames, else the scene's."""
        manifest = self.manifest
        assert manifest is not None
        move_def = manifest.moves[name]
        clip = manifest.clips.get(move_def.clip or "")
        frames = None if clip is None else clip.frames
        slot = self.move_slot(move_def)
        if frames is None and self.scene is not None and slot is not None and slot >= 0:
            frames = next((clip.frames for clip in self.scene.clips if clip.slot == slot), None)
        return sequences.Step(
            name, move_def.clip, frames, clip.label if clip else move_def.label, move_def.own
        )

    def ends(self) -> continuity.Ends | None:
        """The donor's clips' end poses, read once per donor; None with `ends_note` saying why."""
        manifest = self.manifest
        if manifest is None:
            return None
        key = (manifest.source, manifest.build)
        if self._ends is None or self._ends[0] != key:
            found, note = None, ""
            try:
                found = continuity.donor_ends(manifest, self.games(manifest))
            except (OSError, ValueError) as error:
                note = f"no original moveset to rate the clips ({error})"
            self._ends, self.ends_note = (key, found), note
        return self._ends[1]

    def fits_after(self, cid: int | None = None) -> dict[int, float]:
        """Degrees from the end of donor clip `cid` (else the one on screen) to the start of
        each donor clip, best first; empty without the donor or the clip."""
        cid = self.playing_clip() if cid is None else cid
        ends = self.ends()
        if ends is None or cid is None or cid not in ends.ids:
            return {}
        return dict(continuity.fits_after(ends, cid, itself=True))

    def pick_rows(self, after: str | None) -> list[sequences.PickRow]:
        """The clips of the manifest as a step after clip `after`, in the picker's order."""
        manifest = self.manifest
        return (
            []
            if manifest is None
            else sequences.pick_rows(manifest, self.ends(), after, self.pick_by)
        )

    def add_step(self, clip: str) -> None:
        """A step playing `clip` after the selected move; selected."""
        doc, manifest, after = self.doc, self.manifest, self.move
        if doc is None or manifest is None or after is None:
            return
        new = sequence.step_name(manifest, sequence.head_of(manifest, after))
        if self.edit("", lambda: sequences.append_step(doc, after, clip)):
            self.select_move(new)

    def remove_step(self) -> None:
        """The selected step goes; the one before it, else after it, is selected."""
        doc, name, steps = self.doc, self.move, self.sequence_of()
        if doc is None or name not in steps:
            return
        index = steps.index(name)
        near = steps[index - 1] if index else steps[1] if len(steps) > 1 else None
        if self.edit("", lambda: sequences.remove_step(doc, name)):
            if near is not None:
                self.select_move(near)
            else:
                self.move = None
                self.sync_steer()

    def move_step(self, delta: int) -> None:
        """The selected step one place earlier (-1) or later (1)."""
        doc, name = self.doc, self.move
        if doc is not None and name is not None:
            self.edit("", lambda: sequences.move_step(doc, name, delta))

    def split_step(self) -> None:
        """The selected step starts a sequence of its own."""
        doc, name = self.doc, self.move
        if doc is not None and name is not None:
            self.edit("", lambda: sequences.split(doc, name))

    def set_step_clip(self, clip: str) -> None:
        """The selected step plays `clip` instead, from its start."""
        doc, name = self.doc, self.move
        if (
            doc is not None
            and name is not None
            and self.edit("", lambda: sequences.set_clip(doc, name, clip))
        ):
            self.select_move(name)

    def play_sequence(self) -> None:
        """Plays the selected move's sequence from its head, step after step."""
        steps = self.sequence_of()
        if not steps:
            self.message = "pick a move first"
            return
        self._play_step(steps[0])

    def _play_step(self, name: str) -> None:
        """Plays move `name` once through, turning as it steers."""
        manifest, viewport = self.manifest, self._viewport
        assert manifest is not None
        move_def = manifest.moves[name]
        self.select_move(name)
        if move_def.pair is not None:
            self.play_move_clip(move_def)
        if viewport is not None and viewport.clip is not None:
            viewport.playback.loop = False
            viewport.playback.play()
            self.playing_step = name

    def _advance_sequence(self) -> None:
        """The played sequence on to the step its step hands to once that has ended: the clip
        played out, or the move's Length reached. Something else picked or played stops it."""
        manifest, viewport, name = self.manifest, self._viewport, self.playing_step
        move_def = None if manifest is None or name is None else manifest.moves.get(name)
        if move_def is None or viewport is None or viewport.clip is None:
            self.playing_step = None
            return
        if self.move != name or self.move_slot(move_def) != viewport.clip.slot:
            self.playing_step = None
            return
        playback = viewport.playback
        if not (
            playback.at_end
            or (move_def.length and playback.phase >= move_def.length * playback.speed)
        ):
            return
        self.playing_step = None
        self._stepped = True
        if move_def.after is not None:
            self._play_after(move_def.after)

    def _play_after(self, name: str) -> None:
        """Plays step `name` where the step on screen stands: facing as it faces, from its root."""
        from mhfu_studio.monster.render.playback import carry_after

        viewport = self._viewport
        assert viewport is not None and viewport.actor is not None and viewport.clip is not None
        actor, clip, phase = viewport.actor, viewport.clip, viewport.playback.phase
        was = actor.steer, actor.carry
        self._play_step(name)
        if self.playing_step == name and viewport.clip is not None:
            carry = carry_after(
                actor.scene,
                clip,
                phase,
                viewport.clip,
                strip_root=actor.strip_root,
                steer=was[0],
                speed=viewport.playback.speed,
                carry=was[1],
            )
            viewport.set_carry(carry)

    def take_stepped(self) -> bool:
        """Whether the played sequence went on (or ended) since the last ask."""
        stepped, self._stepped = self._stepped, False
        return stepped

    # the attack windows of the selected own move

    def window_frames(self) -> int:
        """Clip frames the lanes span: the own move's clip, on screen."""
        viewport = self._viewport
        on_screen = (
            self.own_move_on_screen() is not None
            and viewport is not None
            and viewport.clip is not None
        )
        return (
            viewport.clip.frames
            if on_screen and viewport is not None and viewport.clip is not None
            else 0
        )

    def window_id(self) -> int:
        """The attack a new window gets: the one set for it, else the picked window's, else
        the base monster's first record with a hit group."""
        move_def = self.own_move()
        if self.next_window_id is not None:
            return self.next_window_id
        if move_def is not None and move_def.attacks:
            index = self.picked_window
            return move_def.attacks[index if index is not None else -1].id
        host = self.host_attacks()
        off = None if host is None else host.id_offset(self.host_species or 0)
        recs = [] if host is None or host.primary is None or off is None else host.primary.attacks
        return next((record.id - (off or 0) for record in recs if not record.is_blank), 0)

    def press_window(self, lane: int, frame: float, slop: float = 0.5) -> bool:
        """A press on the Timeline's attack lanes, in clip frames (`authoring.WindowDrag`)."""
        move_def = self.own_move_on_screen()
        if move_def is None:
            return False
        self.windows.frames, self.windows.id = self.window_frames(), self.window_id()
        if lane < len(move_def.attacks):
            self.picked_window = lane
        if len(move_def.attacks) >= MOVE_ATTACKS and lane >= len(move_def.attacks):
            self.message = f"the move player holds {MOVE_ATTACKS} attacks a move"
            return False
        return self.windows.press(move_def.attacks, lane, frame, slop)

    def _window_dragged(self, index: int | None, window: AttackWindow) -> None:
        doc, name = self.doc, self.move
        if doc is None or name is None:
            return
        if index is None:
            if self.edit("", lambda: authoring.add_window(doc, name, window)):
                move_def = self.own_move()
                self.picked_window = None if move_def is None else len(move_def.attacks) - 1
                self.message = f"attack {window.id} from frame {window.frame}" + (
                    "" if window.end is None else f" to {window.end}"
                )
            return
        self.set_window(index, frame=window.frame, end=window.end)

    def set_window(self, index: int, **fields: Any) -> bool:
        doc, name = self.doc, self.move
        if doc is None or name is None:
            return False
        return self.edit("", lambda: authoring.set_window(doc, name, index, **fields))

    def remove_window(self, index: int | None = None) -> bool:
        """The picked window, by default."""
        doc, name = self.doc, self.move
        window_index = self.picked_window if index is None else index
        if doc is None or name is None or window_index is None:
            return False
        if self.edit("", lambda: authoring.remove_window(doc, name, window_index)):
            self.picked_window = None
            return True
        return False

    def live_windows(self) -> list[int]:
        """The own move's windows whose attack is out at the playhead."""
        move_def, viewport = self.own_move_on_screen(), self._viewport
        if move_def is None or viewport is None or viewport.actor is None:
            return []
        return authoring.live(move_def.attacks, viewport.playback.phase)

    def attack_record(self, attack: int) -> AttackRecord | None:
        """The base monster's record `attack` a move spawns; None for none or a blank one."""
        host = self.host_attacks()
        recs = [] if host is None else host.records_for([attack], self.host_species)
        return recs[0] if recs else None

    def attack_set(self, attack: int) -> int | None:
        """The hit group attack record `attack` spawns: the port's [[attack]] volume, else the
        base monster's record's."""
        manifest = self.manifest
        mine = (
            None
            if manifest is None
            else next((candidate for candidate in manifest.attacks if candidate.id == attack), None)
        )
        if mine is not None and mine.volume is not None:
            return mine.volume
        rec = self.attack_record(attack)
        return None if rec is None else rec.volume

    def light_live(self) -> None:
        """While an own move plays with the hit groups shown, its live attack's group is lit."""
        viewport, move_def = self._viewport, self.own_move_on_screen()
        overlay = None if viewport is None or not self.show_attacks else viewport.attacks
        if overlay is None or move_def is None or self.selected_set is not None:
            return
        sets = [self.attack_set(move_def.attacks[index].id) for index in self.live_windows()]
        overlay.set_selected_group(
            next((set_index for set_index in sets if set_index is not None), None)
        )

    def host_pair(self) -> PairIntel | None:
        """The selected pair's intel when it is the host's; None while browsing."""
        if self.pair is None or not self.browsing_the_host:
            return None
        species_intel = self.host_intel()
        return None if species_intel is None else species_intel.pair(*self.pair)

    def pair_sets(self) -> list[int]:
        """The volume sets the selected pair's handler hits with, or the own move's attacks."""
        move_def = self.own_move()
        if move_def is not None:
            return sorted(
                {
                    set_index
                    for attack in move_def.attacks
                    if (set_index := self.attack_set(attack.id)) is not None
                }
            )
        host, pair_intel = self.host_attacks(), self.host_pair()
        if host is None or pair_intel is None or not pair_intel.attack_ids:
            return []
        return host.sets_for(pair_intel.attack_ids, self.host_species)

    # the transport (the Timeline and the keys)

    def play_pause(self) -> None:
        if self._viewport is not None and self._viewport.clip is not None:
            self._viewport.play_pause()

    def step(self, frames: int) -> None:
        """Whole game frames at the clip's speed; pauses."""
        if self._viewport is not None and self._viewport.clip is not None:
            self._viewport.playback.step(frames)
            self._viewport.set_pose(self._viewport.clip, self._viewport.playback.phase)

    def rewind(self) -> None:
        if self._viewport is not None and self._viewport.clip is not None:
            self._viewport.restart()

    def seek(self, frame: float) -> None:
        if self._viewport is not None and self._viewport.clip is not None:
            self._viewport.playback.seek(frame)
            self._viewport.set_pose(self._viewport.clip, self._viewport.playback.phase)

    # the host reference

    def host_scene(self) -> Scene | None:
        """The browsed species' own model PAC, read once; None with the reason in `message`."""
        species_id = self.browsing_species
        if species_id is None:
            return None
        if species_id not in self.host_scenes:
            scene = None
            try:
                data = self.extracted().read(files.monster_pac(species_id))
                scene = Scene.from_bytes(data, em_label(species_id))
            except (OSError, ValueError) as error:
                self.message = f"no model for {species.label(species_id)}: {error}"
            self.host_scenes[species_id] = scene
        return self.host_scenes[species_id]

    def host_clip_table(self) -> dict[int, tuple[int, bool]]:
        scene = self.host_scene()
        return {} if scene is None else scene.clip_table()

    def set_show_host(self, enabled: bool) -> None:
        """The browsed species' own model beside the port, playing the selected action."""
        self.show_host = enabled
        self.sync_reference()

    def sync_reference(self) -> None:
        """The viewport's reference follows the toggle and the browsed species."""
        viewport = self._viewport
        if viewport is None:
            return
        want = self.host_scene() if self.show_host else None
        have = None if viewport.reference is None else viewport.reference.scene
        if want is have:
            return
        self.host_clip = None
        if want is None:
            viewport.clear_reference(frame_camera=True)
            return
        viewport.set_reference(want)
        self.follow_action()
        viewport.sync_focus("hitboxes")

    def host_entries(self) -> list[int]:
        """The entries the pair's actions play."""
        alignment = self.alignment
        if alignment is None or alignment.pair is None or self.manifest is None:
            return []
        host = self.manifest.port.host_species
        return [layout.action(host, action) for action in alignment.pair.a1]

    def follow_action(self) -> None:
        """The reference plays the first a1 of the pair that its pack populates."""
        viewport = self._viewport
        if viewport is None or viewport.reference is None:
            return
        table = self.host_clip_table()
        a1 = next((candidate for candidate in self.host_entries() if candidate in table), None)
        if a1 is not None:
            self.play_host_clip(a1)

    def play_host_clip(self, a1: int) -> None:
        viewport = self._viewport
        if viewport is None or viewport.reference is None:
            return
        self.host_clip = a1
        viewport.play_reference_clip(viewport.reference.scene.clip(a1), 0.0)

    # volumes

    def sync_hitboxes(self) -> None:
        """The chosen source's hurtboxes into the viewport; the host actor draws the host's."""
        from mhfu_studio.monster.render.hitboxes import volumes

        viewport = self._viewport
        if viewport is None or viewport.scene is None:
            return
        if not self.show_parts:
            viewport.clear_hitboxes()
            self.part_orphans = ()
            return
        host = self.host_parts()
        if self.parts_source == PORT:
            sess = self.part_session
            vols = volumes(sess.volumes() if sess is not None else [])
        else:
            vols = volumes(host.spheres() if host is not None else [])
        overlay = viewport.set_hitboxes(vols)
        self.part_orphans = () if overlay is None else overlay.orphans
        if overlay is not None:
            overlay.set_selected_group(self.selected_part)
            overlay.set_selected_volume(self.selected_volume)
        viewport.set_reference_hitboxes(volumes(host.spheres()) if host is not None else [])

    def select_volume(self, index: int | None) -> None:
        """Hurtbox `index` of the source shown; the base monster's too, to look at."""
        self.selected_volume = index
        self.tools.last = HURT
        overlay = self._overlay(HURT)
        if overlay is not None:
            overlay.set_selected_volume(index)

    def select_part(self, part: int | None) -> None:
        self.selected_part = part
        sess = self.part_session
        self.part_name_buf = "" if sess is None or part is None else sess.name_of(part)
        overlay = self._overlay("hitboxes")
        if overlay is not None and self._viewport is not None:
            overlay.set_selected_group(part)
            self._viewport.sync_focus("hitboxes")

    def visible_sets(self) -> list[int] | None:
        """The selected set; else the selected move's; else all authored on the port, none on
        the host (a whole overlay's sets at once is two hundred volumes of fog)."""
        if self.selected_set is not None:
            return [self.selected_set]
        pair_sets = self.pair_sets()
        if pair_sets and self.sets_of_move_only:
            return pair_sets
        return None if self.attacks_source == PORT else []

    def sync_attacks(self) -> None:
        from mhfu_studio.monster.render.hitboxes import attack_volumes, volumes

        viewport = self._viewport
        if viewport is None or viewport.scene is None:
            return
        if not self.show_attacks:
            viewport.clear_attacks()
            self.attack_orphans = ()
            return
        host = self.host_attacks()
        if self.attacks_source == PORT:
            sess = self.attack_session
            vols = volumes(sess.volumes() if sess is not None else [])
        else:
            vols = attack_volumes(host.sets) if host is not None else []
        overlay = viewport.set_attacks(vols)
        self.attack_orphans = () if overlay is None else overlay.orphans
        if overlay is not None:
            overlay.set_visible(self.visible_sets())
            overlay.set_selected_group(self.selected_set)
            overlay.set_selected_volume(self.selected_attack_volume)
        viewport.set_reference_attacks(attack_volumes(host.sets) if host is not None else [])
        viewport.sync_focus("attacks")

    def select_set(self, index: int | None) -> None:
        self.selected_set = index
        self.selected_attack_volume = None
        overlay = self._overlay("attacks")
        if overlay is not None and self._viewport is not None:
            overlay.set_visible(self.visible_sets())
            overlay.set_selected_group(index)
            overlay.set_selected_volume(None)
            self._viewport.sync_focus("attacks")

    def edit_set(self, index: int) -> None:
        """Attack set `index` in Hitboxes: the port's copy when it has one, else the host's."""
        sess = self.attack_session
        self.show_attacks = True
        self.attacks_source = PORT if sess is not None and sess.volumes_of(index) else HOST
        self.select_set(index)
        self.sync_attacks()
        self.focus("Hitboxes")

    def select_attack_volume(self, index: int | None) -> None:
        """Hitbox `index` of the source shown; the base monster's too, to look at."""
        self.selected_attack_volume = index
        self.tools.last = HIT
        overlay = self._overlay(HIT)
        if overlay is not None:
            overlay.set_selected_volume(index)

    def _overlay(self, which: str) -> HitboxOverlay | None:
        viewport = self._viewport
        return (
            None
            if viewport is None
            else viewport.hitboxes
            if which == "hitboxes"
            else viewport.attacks
        )

    # every donor clip by MHP3rd id (the Clips panel)

    def browser(self) -> ClipBrowser | None:
        """None without a manifest or the games; `browser_note` says why."""
        if self._browser is None and not self.browser_note and self.doc is not None:
            manifest = self.doc.manifest
            try:
                games = self.games(manifest)
                donor, host = inputs.donor(manifest, games), build.host(manifest, games)
                moveset = donor.moveset(manifest.build).clips
            except (OSError, ValueError) as error:
                self.browser_note = (
                    f"no original moveset to list ({error}): the anims of this build"
                )
                return None
            self._browser = ClipBrowser(
                self.doc, moveset, lambda manifest: donor.layout(manifest, host)
            )
        return self._browser

    def source_rows(self) -> list[SourceClip]:
        """Every donor clip by id, then the build's anims that hold none; every anim of the
        build without the donor or a layout."""
        scene, browser = self.scene, self.browser()
        if scene is None:
            return []
        own = [self._anim_row(clip.slot) for clip in scene.clips]
        if browser is None:
            return own
        try:
            held = browser.layout().entries
        except ManifestError as error:
            self.browser_note = f"no layout ({error}): the anims of this build"
            return own
        placed = {entry for entry, cid in held.items() if cid in browser.donor}
        return browser.rows(row for row in own if row.entry not in placed)

    def _anim_row(self, slot: int) -> SourceClip:
        assert self.scene is not None
        clip, found = self.scene.clip(slot), self.manifest_clip(slot)
        name, label = (found[0], found[1].label) if found else ("", "")
        used = tuple(sequences.used_in(self.manifest, name)) if name and self.manifest else ()
        return SourceClip(None, slot, clip.frames, clip.loop, name, label, used)

    def source_clip(self, cid: int) -> SceneClip:
        """What plays donor clip `cid`: the open build's anim holding it, else its preview."""
        browser, scene = self.browser(), self.scene
        if browser is None or scene is None or self.doc is None or cid not in browser.donor:
            raise KeyError(f"no clip {cid} of the original here")
        layout_entry = browser.layout().ids.get(cid)
        if layout_entry is not None:
            clip = next((clip for clip in scene.clips if clip.slot == layout_entry), None)
            if clip is not None and (clip.frames, clip.loop) == browser.prints[cid]:
                return clip
        if cid not in self._previews:
            self._previews[cid] = clip_browser.preview(
                self.doc.manifest, self.games(self.doc.manifest), cid
            )
        return self._previews[cid]

    def play_source(self, cid: int) -> None:
        """Plays donor clip `cid` from frame 0 and picks it for naming."""
        from mhfu_studio.monster.render.playback import root_travel

        try:
            clip = self.source_clip(cid)
        except (OSError, ValueError, KeyError) as error:
            self.message = f"clip {cid} does not play: {error}"
            return
        self.edit_clip = cid
        if clip.slot >= 0:
            self.play_slot(clip.slot)
            self.pick_clip(clip.slot)
            return
        assert self.scene is not None
        self._travel.setdefault(clip.slot, root_travel(self.scene, clip))
        held = None if self.manifest is None else layout.holder(self.manifest, cid)
        manifest_clip = None if held is None or self.manifest is None else self.manifest.clips[held]
        self.edit_slot, self.name_buf, self.label_buf = (
            None,
            held or "",
            manifest_clip.label if manifest_clip else "",
        )
        if self._viewport is not None:
            self._viewport.play_clip(clip)
            self._viewport.playback.play()
        self.sync_steer()
        self.recompute_alignment()

    def playing_clip(self) -> int | None:
        """The donor clip on screen, by id."""
        clip = None if self._viewport is None else self._viewport.clip
        if clip is None:
            return None
        if clip.slot < 0:
            return -1 - clip.slot
        return self.coverage()[0].sources().get(clip.slot)

    def picked_clip(self) -> int | None:
        """The donor clip picked for naming, by id: the one in the picked anim, else a clip in
        none (`edit_clip`)."""
        browser = self.browser()
        if browser is None:
            return None
        if self.edit_slot is not None:
            return browser.layout().entries.get(self.edit_slot)
        return self.edit_clip

    def place_clip(self, entry: int) -> None:
        """The picked clip into anim `entry`, under the typed name if it has none; the port is
        built again."""
        browser, cid = self.browser(), self.picked_clip()
        if browser is None or cid is None:
            self.message = "pick one of the original's clips first"
            return
        layout_entry = browser.layout().ids.get(cid)
        typed = self.name_buf.strip()
        name = (
            clip_key(entry)
            if typed in ("", clip_key(layout_entry if layout_entry is not None else -1))
            else typed
        )
        if self.edit("", lambda: browser.place(cid, entry, name)):
            said, self.message = self.message, ""
            self.play_source(cid)
            self.message = said

    def _relayout(self) -> None:
        """The port built again when an edit or its undo moved a clip; the view follows."""
        from mhfu_studio.monster.render.skeleton import undriven_geometry

        manifest, current_scene, browser = self.manifest, self.scene, self.browser()
        if manifest is None or current_scene is None or browser is None:
            return
        try:
            now = browser.layout().entries
        except ManifestError:
            return
        if self._built_for is not current_scene:
            self._built_for, self._built = current_scene, now
            return
        if now == self._built:
            return
        self._built = now
        try:
            scene = Scene.from_manifest(manifest, None, "port", self.games(manifest))
        except (OSError, ValueError) as error:
            self.message = f"not built again ({error}): the view shows the last build"
            return
        cid = self.playing_clip()
        self.scene = self._built_for = scene
        if self.doc is not None:
            self.doc.pac, self.doc.placed = scene.pac, scene.layout
        self.undriven = undriven_geometry(scene)
        self._coverage = self._vocab = self._labels = self._rows = self._counts = None
        self._travel, self._previews = {}, {}
        viewport = self._viewport
        if viewport is not None:
            strip, speed = (
                viewport.strip_root,
                None if viewport.actor is None else viewport.playback.speed,
            )
            viewport.set_scene(scene, frame_camera=False)
            viewport.strip_root = strip
            if speed is not None:
                viewport.playback.speed = speed
        if cid is not None:
            self.play_source(cid)

    def game_entry(self) -> int:
        """The anim Play in game forces: the picked clip's (`entry_in_game`)."""
        browser, cid, doc = self.browser(), self.picked_clip(), self.doc
        if browser is None or cid is None or doc is None:
            if self.edit_slot is None:
                raise LookupError("pick a clip first")
            return self.edit_slot
        return self.entry_in_game(cid)

    def entry_in_game(self, cid: int) -> int:
        """Donor clip `cid`'s anim, refused while it differs from the saved manifest's: the game
        holds the build injected from the file."""
        browser, doc = self.browser(), self.doc
        if browser is None or doc is None:
            raise LookupError(self.browser_note or "no layout: open a port manifest")
        now = browser.layout().ids.get(cid)
        saved = browser.lay_out(doc.saved_manifest).ids.get(cid)
        if now is None:
            raise LookupError(f"clip {cid} has no anim in this layout: place it first")
        if now != saved:
            raise LookupError(
                f"clip {cid} is anim {now} here but {saved} in the saved manifest: save, then"
                " build and inject the port (mhfu-port inject) before playing it in the game"
            )
        return now

    def play_in_game(self) -> None:
        """Holds the picked clip's anim on the running game's big monster (`clip_game`)."""
        try:
            entry = self.game_entry()
            with self.game_session() as session:
                held = clip_game.force(session, entry, self.host_species)
        except (LookupError, OSError, ValueError, DebuggerError) as error:
            self.message = f"not played in the game: {error}"
            return
        self.message = held.says()

    def release_in_game(self) -> None:
        """Lets the big monster's own brain pick again."""
        try:
            with self.game_session() as session:
                slot, acked = clip_game.release(session, self.host_species)
        except (LookupError, OSError, ValueError, DebuggerError) as error:
            self.message = f"not released: {error}"
            return
        self.message = f"monster {slot} released" + ("" if acked else "; no ack")

    # the behaviour graph (the Behaviour tab)

    def take_block(self) -> str | None:
        """The block a finding named, once; the tab picks and frames it."""
        block, self._block = self._block, None
        return block

    # Watch the game (the Behaviour tab's marks)

    @property
    def fires(self) -> dict[int, int] | None:
        """How often the game fired each rule, by rank; None when there is nothing to show."""
        return self.watch.fires

    def poll_game(self) -> bool:
        """One step of Watch the game, at most one read a second; True when the marks changed."""
        return self.watch.poll(self.manifest, self.game_running(), self._ask_brain)

    def fire_blocker(self, trigger: Trigger) -> str | None:
        """Why Fire cannot raise `trigger` in the game now; None when it can."""
        if self.manifest is None:
            return "no port manifest open"
        if trigger.kind not in rule_game.FIRE:
            return "nothing in the studio raises this trigger"
        return self.watch.blocker()

    def fire(self, trigger: Trigger) -> None:
        """Raises `trigger` in the running game (`rule_game.FIRE`) at the brain Watch the game
        found. The game is not the document: no undo step, and the status says what was done."""
        manifest, config, why = self.manifest, self.watch.config, self.fire_blocker(trigger)
        if why is not None or manifest is None or config is None:
            self.message = f"not fired: {why}"
            return
        try:
            with self.game_session() as session:
                self.message = rule_game.FIRE[trigger.kind](session, config, manifest, trigger)
        except (LookupError, OSError, ValueError, DebuggerError) as error:
            self.message = f"not fired: {error}"

    def _ask_brain(self, config: int | None) -> Task[rule_game.Read]:
        return self.workers.submit(
            READS, "watch the game", self.read_brain, self.game_session, config, periodic=True
        )

    # Play in game for an own move (the Moves panel)

    def play_move_blocker(self, name: str | None = None) -> str | None:
        """Why Play in game cannot play `name` (the selected move) now; a game that does not
        answer is found by the play."""
        manifest, name = self.manifest, name or self.move
        move_def = None if manifest is None or name is None else manifest.moves.get(name)
        if manifest is None or move_def is None:
            return "pick a move first"
        if not move_def.own:
            return (
                f"{name} rides the base monster's ({move_def.main},{move_def.sub}): the game plays "
                "it when"
                " its brain enters that action. Play in game in Clips holds its clip."
            )
        try:
            self.games(manifest)
            self.mods_dir()
        except places.Missing as error:
            return f"nothing to build or send the moves module with: {error.words}"
        except FileNotFoundError as error:
            return f"the framework is not on the memory stick ({error}): install it there first"
        if not self.game_running():
            return "no game running: start PPSSPP with the port in a quest"
        return self.errands.busy

    def play_move_in_game(self, force: bool = False) -> None:
        """Saves, sends the port's clips and moves modules to the memory stick
        (`move_game.deploy`) and asks the running port to play the selected own move; `force`
        plays it at once even before combat. All but the save in the background."""
        why = self.play_move_blocker()
        doc, name = self.doc, self.move
        if why is not None or doc is None or name is None:
            self.message = f"{NOT_PLAYED}: {why}"
            return
        clip = doc.manifest.moves[name].clip
        try:
            if clip is not None:
                self.entry_in_game(doc.manifest.clips[clip].id)
            doc.save()
            manifest, games, mods = doc.manifest, self.games(doc.manifest), self.mods_dir()
        except (LookupError, OSError, ValueError) as error:
            self.message = f"{NOT_PLAYED}: {error}"
            return
        attach, play_own = self.game_session, self.play_own

        def send(made: Made) -> str:
            sent, module = move_game.deploy(made, games, mods)
            with attach() as session:
                took = play_own(session, name, force, module)
            if not took:
                return (
                    f"the game did not take {name}: no port rides its big monster, or the port has"
                    " no own move by that name"
                )
            news = (
                f"{', '.join(path.name for path in sent)} sent to the memory stick"
                if sent
                else "the memory stick's modules were current"
            )
            return f"{name} plays in the game; saved, {news}"

        self._start(
            Errand(
                f"playing {name} in the game",
                NOT_PLAYED,
                lambda: self.make_port(manifest, games),
                send,
            )
        )


def _roots() -> tuple[Path | None, ...]:
    """Where the games are now."""
    return tuple(places.find(place).path for place in places.GAMES.values())


def _home(path: Path) -> str:
    """`path` with the home directory as `~`."""
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except ValueError:
        return str(path)


register("monster", MonsterWorkspace)
