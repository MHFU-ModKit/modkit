# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Synthetic manifests, intel documents and PACs, and the real games and builds."""

import time
import typing
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from mhfu import files, inject
from mhfu import fixtures as mhfu_fixtures
from mhfu.em import intel
from mhfu.em.intel import HostSummary, SpeciesIntel
from mhfu.files import Extracted
from mhfu.testing import write_game
from mhfu_ai_script import edit, ir
from mhfu_ai_script.opcodes import BY_NAME
from mhfu_ai_script.testing import shared_list_program
from mhfu_live.brain import UNLIMITED, Slot
from mhfu_port import behaviour, build, donors, hit_tables, lua_modules, manifest
from mhfu_port import fixtures as port_fixtures
from mhfu_port.data import Data
from mhfu_port.manifest import Brain, Manifest
from mhfu_port.testing import manifest_head, model_pac
from mhfu_studio.monster import rule_game
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.document import PortDocument
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell import places
from mhfu_studio.shell.testing import Clock
from mhp_formats import Channel, Clip, Keyframe, Track

shipped = mhfu_fixtures.game
games = port_fixtures.data

#: the `[port]` and `[source]` tables every synthetic port starts with
HEAD = manifest_head(name="t", model=5248)
BASE = HEAD
ESPINAS = Path("frontier") / "espinas.toml"


@pytest.fixture
def make() -> Callable[[str], Manifest]:
    """A manifest from TOML appended to a minimal port."""
    return lambda body="": manifest.loads(BASE + body)


@pytest.fixture
def doc(tmp_path: Path) -> Callable[[str], PortDocument]:
    """A document over a manifest file in tmp_path."""

    def open_(body: str = "") -> PortDocument:
        path = tmp_path / "t.toml"
        path.write_text(BASE + body, encoding="utf-8")
        return PortDocument.open(path)

    return open_


def pair(main: int, sub: int, **over: Any) -> dict[str, Any]:
    record = {
        "main": main,
        "sub": sub,
        "handler": "0x100",
        "a1": [14],
        "ends_on": "clip",
        "event_frames": [],
        "window_frames": [],
        "budget": {"gated": False, "phase0_seeds": [], "post_hook_owns": None},
        "effects": [],
        "measured": None,
    }
    return record | over


@pytest.fixture
def species() -> Callable[..., SpeciesIntel]:
    """`species(pairs, census=False, **doc)`: an em75 document; `pair(m, s, **fields)` builds
    the pair records, and a measured block is `{"entered": n, "dwell_ticks": t}`."""

    def make_(pairs: list[dict[str, Any]], census: bool = False, **over: Any) -> SpeciesIntel:
        doc = {
            "schema": intel.SCHEMA,
            "host_species": 75,
            "main_states": [
                {"main": 0, "sub_states": 34, "enumerated": True},
                {"main": 1, "sub_states": 20, "enumerated": True},
                {"main": 5, "sub_states": None, "enumerated": False},
            ],
            "static": {"present": True},
            "census": {"present": census, "reason": "" if census else "no census"},
            "pairs": pairs,
        }
        return SpeciesIntel(doc | over)

    return make_


@pytest.fixture
def clock() -> Clock:
    """The debounce's clock: a test moves it."""
    return Clock()


@pytest.fixture
def make_pair() -> Callable[..., dict[str, Any]]:
    return pair


def clip(frames: int, loop: int = 0, tracks: int = 2, value: int = 0) -> Clip:
    """`tracks` tracks, each one rotation channel keyed at 0 and `frames`."""
    keys = [Keyframe(0, 0), Keyframe(value, frames)]
    return Clip([Track([Channel(0x008, list(keys))]) for _ in range(tracks)], loop)


@pytest.fixture
def make_clip() -> Callable[..., Clip]:
    return clip


@pytest.fixture
def synthetic_pac() -> bytes:
    """An MHFU model PAC: 3 joints in two parts (0, 0, 1), one textured group of 3 vertices,
    a 2x2 texture; slot 1 plays on both parts and turns joint 1 by 90 degrees about Y by frame 10,
    slot 2 only on part 1."""
    return model_pac()


@pytest.fixture
def carried_pac() -> bytes:
    """`synthetic_pac` as a carried build has it: joint 0's child is the root the engine moves
    by (joint 1), and slot 1 leaves the turn to YAW, so it carries none."""
    return model_pac(carried=True)


@pytest.fixture(scope="session")
def built(games: Data, ports: Path) -> Callable[[str], bytes]:
    """The port's model PAC, built once per session."""
    cache: dict[str, bytes] = {}

    def get(name: str) -> bytes:
        if name not in cache:
            cache[name] = build.build(manifest.load(ports / f"{name}.toml"), games).pac
        return cache[name]

    return get


@pytest.fixture(scope="session")
def em75(shipped: Extracted) -> SpeciesIntel:
    return SpeciesIntel(intel.build(intel.Game(shipped), 75))


#: a port with a clip, a move chain and a behaviour graph of one block, for the behaviour tests
BODY = """
[clips.walk]
slot = 1
frames = 10
[parts.head]
index = 1
[moves.charge]
main = 1
sub = 4
clip = "walk"
[moves.stamp]
clip = "walk"
after = "stamp_2"
[moves.stamp_2]
clip = "walk"
[moves.flinch_head]
clip = "walk"
[behaviour.blocks.b1]
kind = "played_for"
at = [260.0, 0.0]
frames = 20
play = ["stamp"]
[behaviour.moves.charge]
at = [0.0, 0.0]
during = ["b1"]
"""

# ---- a synthetic port: every panel branch without game data ----

PORT = (
    HEAD
    + """
[clips.walk]
slot = 1
frames = 10
loop = true

[moves.charge]
main = 1
sub = 4
clip = "walk"

[parts.head]
index = 1

[[hurtbox]]
bone = 1
radius = 9.0
part = 1

[[hurtbox]]
bone = 40
radius = 9.0
part = 2

[[hitbox]]
bone = 2
radius = 30.0
set = 2

[[attack]]
id = 6
power = 40
volume = 2

[[effect]]
move = "charge"
frame = 3
id = 5
bone = 2
"""
)


def rule_slots(
    rules: Sequence[behaviour.Rule], fired: Sequence[int], cooldown_shift: int = 0
) -> tuple[Slot, ...]:
    """The slots a game that runs `rules` shows, each fired `fired[index]` times."""
    return tuple(
        Slot(
            index,
            rule_game.kind(rule.event),
            -1 if rule.signal is None else rule.signal,
            bool(rule.play),
            rule.min_frames,
            rule.cooldown + cooldown_shift,
            count,
            UNLIMITED,
            0,
        )
        for index, (rule, count) in enumerate(zip(rules, fired, strict=True))
    )


def chain_pairs(pair: Callable[..., dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        pair(
            1,
            4,
            a1=[1],
            attack_ids=[6],
            event_frames=[5, 40],
            window_frames=[8],
            next=[
                {"to": [[0, 3]], "guards": ["phase==3", "!collided", "budget spent"]},
                {"to": [[0, 6]], "guards": ["phase==3", "collided"], "mode": 1},
            ],
            prev=[],
        ),
        pair(1, 3, a1=[2], next=[{"to": [[0, 1], [0, 2]], "guards": ["phase==1"]}], prev=[]),
        pair(0, 3, a1=[9], next=[{"to": [[0, 1], [0, 2]], "guards": ["phase==1"]}], prev=[[1, 4]]),
        pair(0, 6, next=[{"to": [[0, 1], [0, 2]], "guards": []}], prev=[[1, 4]]),
        pair(0, 1, next=[], prev=[[0, 3]]),
        pair(0, 2, next=[], prev=[[0, 3]]),
        pair(3, 9, attack_ids=[7], next=[{"to": [[0, 1]], "guards": ["phase==2"]}], prev=[]),
        pair(3, 10, attack_ids=[7], next=[{"to": [[0, 1]], "guards": ["phase==2"]}], prev=[]),
    ]


def sphere(
    bone: int, part: int = 0, row: int = 0, radius: float = 20.0, **kwargs: Any
) -> dict[str, Any]:
    return {"bone": bone, "part": part, "hitzone_row": row, "radius": radius, **kwargs}


def hurtbox_set(address: str, species: list[int], spheres: list[dict[str, Any]]) -> dict[str, Any]:
    """An intel document's hurtbox set."""
    return {"va": address, "kind": "hurtbox", "species": species, "spheres": spheres}


PARTS = {
    "present": True,
    "active_set": "0x1000",
    "sets": [
        hurtbox_set(
            "0x1000",
            [75],
            [sphere(1, 1, 1), sphere(2, 2, 2, shape="capsule", b=[0, 0, 30]), sphere(125)],
        ),
        hurtbox_set("0x2000", [76], [sphere(1, 3, 3)]),
    ],
    "grid": {
        "present": True,
        "states": [{"va": "0x3000", "rows": [[row] * 10 for row in range(7)]}],
    },
}
#: as an overlay has them: sets from 0, records from 0 with record 0 (and here 1-5) blank
ATTACKS = {
    "present": True,
    "spawner": "0x4000",
    "join": "measured",
    "id_offsets": {"75": 0},
    "tables": [
        {
            "handle": "0x5000",
            "records": "0x6000",
            "volume_table": "0x7800",
            "primary": True,
            "sets": [
                {"index": 0, "va": "0x6F00", "spheres": [sphere(1)]},
                {"index": 1, "va": "0x6F10", "spheres": [sphere(1)]},
                {"index": 2, "va": "0x7000", "spheres": [sphere(2, radius=40.0), sphere(1)]},
                {"index": 3, "va": "0x7100", "spheres": [sphere(127, radius=50.0)]},
            ],
            "attacks": [
                *({"id": index, "raw": "00" * 24} for index in range(6)),
                {"id": 6, "power": 64, "element": "0x10", "volume": 2, "raw": "0140" + "00" * 22},
                {"id": 7, "power": 30, "volume": 3, "raw": "011e" + "00" * 22},
            ],
        }
    ],
}


@pytest.fixture
def intel75(
    species: Callable[..., SpeciesIntel], make_pair: Callable[..., dict[str, Any]]
) -> SpeciesIntel:
    return species(
        chain_pairs(make_pair),
        chain={"hubs": [[0, 1], [0, 2]]},
        parts=PARTS,
        attacks=ATTACKS,
        unattributed_effects=[{"sites": [{"id": 5, "bone": 2, "frame": 10}]}],
    )


@pytest.fixture
def port_doc(tmp_path: Path) -> PortDocument:
    path = tmp_path / "t.toml"
    path.write_text(PORT, encoding="utf-8")
    return PortDocument.open(path)


def _workspace(
    gl_funcs: Any,
    doc: PortDocument,
    pac: bytes,
    intel: SpeciesIntel,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Any]:
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monkeypatch.delenv("MHP3RD_DATA", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monster_workspace = MonsterWorkspace()
    monster_workspace.intel_cache[75] = intel
    monster_workspace.hosts = [HostSummary.from_species_intel(intel)]
    monster_workspace.setup(gl_funcs)
    scene = Scene.from_bytes(pac, "t", manifest=doc.manifest, path=tmp_path / "t.bin")
    monster_workspace.load(scene, doc)
    monster_workspace.host_scenes[75] = Scene.from_bytes(pac, "em75")
    yield monster_workspace
    monster_workspace.close()


@pytest.fixture
def workspace(
    gl_context: Any,
    port_doc: PortDocument,
    synthetic_pac: bytes,
    intel75: SpeciesIntel,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Any]:
    """The workspace on a viewport, the port loaded, the host em75 its intel and its own PAC
    the synthetic one; no game data is looked for."""
    yield from _workspace(gl_context, port_doc, synthetic_pac, intel75, monkeypatch, tmp_path)


def warm_up(workspace: MonsterWorkspace, path: Path) -> None:
    """Runs the warmup of `path` to its end, as its worker would, and hands it to the workspace."""
    warm = workspace.warmup(path)
    assert warm is not None and warm.done is not None
    warm.done(warm.run())


@pytest.fixture(scope="module")
def espinas(mhfu_data: Path, mhfz_data: Path, mhfz_unpacked: Path, ports: Path) -> MonsterWorkspace:
    """A workspace with the port from Frontier open, over its games."""
    given = {"MHFU_DATA": mhfu_data, "MHFZ_DATA": mhfz_data, "MHFZ_UNPACKED": mhfz_unpacked}
    workspace = MonsterWorkspace(places.games(given))
    warm_up(workspace, ports / ESPINAS)
    workspace.open(ports / ESPINAS)
    return workspace


def built_hit(port_manifest: manifest.Manifest, games: Data, container: bytes | None = None) -> str:
    """The hit table module `mhfu-port build` writes, with the script's `container` `inject`."""
    prepared = donors.of_port(port_manifest).prepared(port_manifest, games)
    model = build.build(prepared.manifest, games)
    made = lua_modules.texts(prepared, model, games, container=container)
    return made[hit_tables.module_name(port_manifest)]


def hit_lines(module: str) -> list[str]:
    """A hit table module without its header, which says who wrote it."""
    return [line for line in module.splitlines() if not line.startswith("--")]


def until_done(workspace: MonsterWorkspace) -> None:
    """Waits for what is on its way to the game, and leaves taking it to the caller."""
    while workspace.errands.busy is not None and not workspace.errands.done():
        time.sleep(0.005)


def await_errand(workspace: MonsterWorkspace) -> None:
    """Waits for what is on its way to the game and takes what came of it, as `Studio.poll`
    does; nothing when it was refused before it left."""
    until_done(workspace)
    take = workspace.finished()
    if take is not None:
        take()


def load_port(
    document: PortDocument, pac: bytes, intel: SpeciesIntel, path: Path
) -> MonsterWorkspace:
    """A workspace with `document` loaded over `pac` (saved at `path`) and no viewport."""
    monster_workspace = MonsterWorkspace()
    monster_workspace.intel_cache[75] = intel
    scene = Scene.from_bytes(pac, "t", manifest=document.manifest, path=path)
    monster_workspace.load(scene, document)
    return monster_workspace


@pytest.fixture
def loaded_workspace(
    port_doc: PortDocument, synthetic_pac: bytes, intel75: SpeciesIntel, tmp_path: Path
) -> MonsterWorkspace:
    """The workspace with the port loaded and no viewport."""
    return load_port(port_doc, synthetic_pac, intel75, tmp_path / "t.bin")


@pytest.fixture
def bare_brain(loaded_workspace: MonsterWorkspace) -> MonsterWorkspace:
    """A port with a `[brain]` and no table of its own."""

    def change(port_manifest: Manifest) -> None:
        for field_name in ("hurtboxes", "hitzones", "hitboxes", "attacks", "effects"):
            setattr(port_manifest, field_name, [])
        port_manifest.brain = Brain(donor=23)

    assert loaded_workspace.doc is not None
    loaded_workspace.doc.edit(change)
    return loaded_workspace


@pytest.fixture
def carried(
    gl_context: Any,
    port_doc: PortDocument,
    carried_pac: bytes,
    intel75: SpeciesIntel,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Any]:
    """`workspace` on `carried_pac`: a rig YAW turns."""
    yield from _workspace(gl_context, port_doc, carried_pac, intel75, monkeypatch, tmp_path)


@pytest.fixture
def zinogre_toml(ports: Path, tmp_path: Path) -> Path:
    """A copy of the Zinogre's manifest named only welcome_howl and the clips its moves play: the
    shipped names change as the owner names clips, so the tests keep their own."""
    port_manifest = manifest.load(ports / "zinogre.toml")
    howl = manifest.Clip(source=2, label="the howling he does when he notices you")
    used = {move.clip for move in port_manifest.moves.values()}
    port_manifest.clips = {
        "welcome_howl": howl,
        **{name: clip_entry for name, clip_entry in port_manifest.clips.items() if name in used},
    }
    return manifest.save(port_manifest, tmp_path / "zinogre.toml")


SIDES = ("front", "left", "right", "behind")
#: small kinds of the effect role and of the var, signal and sides param types; named apart
#: from the package's own, which are none of their business
NEW_KINDS = (
    behaviour.Kind(
        "t_count",
        "effect",
        "Test count",
        (
            behaviour.Param("counter", "var", "Counter", tip="which counter"),
            behaviour.Param("by", "int", "By", 1, tip="how much"),
        ),
        "Adds to a counter",
    ),
    behaviour.Kind(
        "t_flag",
        "effect",
        "Test flag",
        (behaviour.Param("flag", "var", "Flag", tip="which flag"),),
        "Sets a flag",
    ),
    behaviour.Kind(
        "t_signal",
        "event",
        "Test signal",
        (behaviour.Param("name", "signal", "Signal", tip="which signal"),),
        "A signal from Lua",
    ),
    behaviour.Kind(
        "t_side",
        "condition",
        "Test side",
        (behaviour.Param("sides", "sides", "Sides", choices=SIDES, tip="which sides"),),
        "The hunter stands on one of these sides",
    ),
)


@pytest.fixture
def new_kinds(monkeypatch: pytest.MonkeyPatch) -> tuple[behaviour.Kind, ...]:
    """`NEW_KINDS` in `behaviour.KINDS`, the effect role in `Role`, and the loader's checks of
    the new param types where the package has none yet. Ask for it before a panel is built."""
    roles = typing.get_args(behaviour.Role)
    if "effect" not in roles:
        monkeypatch.setattr(behaviour, "Role", typing.Literal[(*roles, "effect")])
    if not {"var", "signal", "sides"} <= set(typing.get_args(behaviour.ParamType)):
        real = behaviour._check_value

        def check(param: behaviour.Param, value: object, where: str) -> None:
            if param.type in ("var", "signal"):
                ok = isinstance(value, str) and behaviour.ID.fullmatch(value) is not None
                behaviour.need(ok, where, f"{value!r} is not a name")
            elif param.type == "sides":
                ok = (
                    isinstance(value, list)
                    and bool(value)
                    and all(choice in param.choices for choice in value)
                )
                behaviour.need(ok, where, f"{value!r} is not a list of sides")
            else:
                real(param, value, where)

        monkeypatch.setattr(behaviour, "_check_value", check)
    for kind in NEW_KINDS:
        monkeypatch.setitem(behaviour.KINDS, kind.name, kind)
    return NEW_KINDS


# ---- a tiny AI script by hand: two headers, a list both share, a data item, a blob


def ins(name: str, **args: int) -> ir.Insn:
    values: dict[str, ir.Value] = dict(args)
    return ir.Insn(BY_NAME[name], values)


def enter(main: int, sub: int) -> ir.Insn:
    return ins("enter", main=main, sub=sub, gate=0)


def end(kind: int = 1) -> ir.Insn:
    return ins("end", kind=kind)


def routine(name: str, *body: ir.Node, address: int) -> ir.Routine:
    return ir.Routine(name, list(body), address=address)


def header(name: str, variants: tuple[int, ...], **lists: str | None) -> ir.Header:
    """A header whose fields are the lists named by `slot=table` (base, call, int_0x10, ...)."""
    names = ("base", "call", "walk", "int_0x10", "int_0x20", "stages")
    fields: list[ir.Entry] = [lists.get(list_name) for list_name in names]
    return ir.Header(name, fields, variants, address=0x3000)


def program() -> ir.Program:
    """r_a is in both headers' base lists; its `goto 1` leads to r_b for h0 and to r_d for h1.
    r_c is the shared call list's; r_i is h0's interrupt; r_x is in no list."""
    routine_a = routine(
        "r_a",
        ir.Block(
            BY_NAME["if_latch"],
            {},
            [enter(3, 0), ins("call", routine=0)],
            [ir.Arm(1, {}, [enter(1, 4)])],
        ),
        ins("goto", routine=1),
        address=0x2000,
    )
    items: list[ir.Item] = [
        routine_a,
        routine("r_b", enter(0, 3), end(), address=0x2040),
        routine("r_c", ins("wait", frames=5), end(), address=0x2060),
        routine("r_d", enter(7, 7), end(), address=0x2080),
        routine("r_i", end(0xFD), address=0x20A0),
        routine("r_x", end(), address=0x20C0),
        ir.Table("h0_base_l", ["r_a", "r_b"], 0x2100),
        ir.Table("h1_base_l", ["r_a", "r_d"], 0x2110),
        ir.Table("call_l", ["r_c", None], 0x2120),
        ir.Table("stages_l", ["d1"], 0x2130),
        ir.Table("int_l", ["r_i"], 0x2134),
        ir.Table("lonely_l", ["r_x"], 0x2138),
        ir.Blob(bytes(8), 0x2140),
        ir.Data("d0", bytes(range(20)), {"d0": 0, "d1": 16}, 0x2150),
        ir.Data("o0", bytes(4), {"o0": 0}, 0x2170),
        header(
            "h0", (0, 1, 2, 3), base="h0_base_l", call="call_l", int_0x10="int_l", stages="stages_l"
        ),
        header("h1", (4, 5, 6, 8), base="h1_base_l", call="call_l"),
    ]
    brain_program = ir.Program(75, 0x2000, items)
    for index, node in enumerate(brain_program.nodes()):
        node.id, node.pc = f"n{index}", 0x1000 + 4 * index
    return brain_program


def world(row: int = 1) -> ir.Program:
    """Routines of every shape of node, two headers that share their lists."""
    top = edit.if_(
        "if_latch", then=[enter(0, 1), enter(0, 2)], else_=[edit.insn("wait", 3), enter(0, 3)]
    )
    pick = edit.random([(16, [enter(1, 0)]), (8, [enter(1, 1), enter(1, 2)])])
    switch = edit.switch(
        "switch_hp", cases=[(1, [enter(2, 0)]), (2, [enter(2, 1)])], default=[enter(2, 2)]
    )
    deep = edit.if_("if_aware", then=[edit.random([(20, [enter(4, 0)]), (12, [enter(4, 1)])])])
    return shared_list_program(
        row,
        [
            ir.Routine("base_0", [top, pick, edit.insn("call", 0), edit.insn("end", 0)]),
            ir.Routine("base_1", [enter(5, 0), enter(5, 1), enter(5, 2), edit.insn("goto", 0)]),
            ir.Routine(
                "call_0", [switch, deep, edit.repeat(3, [enter(3, 0)]), edit.insn("end", 1)]
            ),
            ir.Routine(
                "call_1",
                [
                    enter(6, 0),
                    enter(6, 1),
                    enter(6, 2),
                    edit.switch("switch_range", cases=[([enter(6, 3)],), ([enter(6, 4)],)]),
                    edit.insn("end", 1),
                ],
            ),
        ],
    )


@pytest.fixture
def pak(tmp_path: Path, synthetic_pac: bytes, monkeypatch: pytest.MonkeyPatch) -> Extracted:
    """An extraction with Tigrex's and its sibling's model PAC; no stick, a cache of its own."""
    write_game(tmp_path, {files.monster_pac(species_id): synthetic_pac for species_id in (75, 76)})
    monkeypatch.setattr(inject, "MEMSTICK_ROOTS", (str(tmp_path / "no-stick"),))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    return Extracted(tmp_path)


@pytest.fixture
def edit_ws(pak: Extracted, intel75: SpeciesIntel, clock: Clock) -> Iterator[MonsterWorkspace]:
    """The Tigrex open on an empty brain file, over a fake decode of `world`."""
    workspace = MonsterWorkspace(Data(pak, pak))
    workspace.intel_cache[75] = intel75
    workspace.decode_brain = lambda game, row: world(row)
    workspace.scan_brain = lambda game: {75: 75, 76: 75}
    workspace.clock = clock
    workspace.open(pak.path(files.monster_pac(75)))
    yield workspace
    workspace.close()


@pytest.fixture
def decoded() -> list[tuple[Path, int]]:
    """What `brain_ws` decoded, as (game root, species row)."""
    return []


@pytest.fixture
def brain_ws(
    tmp_path: Path, intel75: SpeciesIntel, decoded: list[tuple[Path, int]]
) -> Iterator[MonsterWorkspace]:
    """A workspace on an empty game folder whose decode is `program()` and whose scan serves
    rows 75, 76 and 88 from em75, noting what it decoded."""
    game = Extracted(tmp_path)
    monster_workspace = MonsterWorkspace(Data(game, game))
    monster_workspace.intel_cache[75] = intel75

    def decode(extracted: Extracted, row: int) -> ir.Program:
        decoded.append((extracted.root, row))
        decoded_program = program()
        decoded_program.row = row
        return decoded_program

    monster_workspace.decode_brain = decode
    monster_workspace.scan_brain = lambda game: {75: 75, 76: 75, 88: 75}
    yield monster_workspace
    monster_workspace.close()
