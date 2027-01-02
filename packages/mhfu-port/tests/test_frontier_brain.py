# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct
from pathlib import Path

import pytest
from mhfu_ai_script import brainfile, build, edit, ir, source
from mhfu_ai_script.opcodes import FIRST_DEEP
from mhfu_port import manifest, p3monster
from mhfu_port.brain import cells, frontier, splice
from mhfu_port.cli import main
from mhfu_port.data import Data
from mhfu_port.games.frontier import CLIENT, LIBRARY

IMAGE, SECTION, STAMP, SPECIES = 0x1000_0000, 0x1000, 0x1234, 2
DATA = IMAGE + SECTION
TABLE, VARIANT, HEADER = DATA, DATA + 0x10, DATA + 0x100
BASE, CALL, DEEP = DATA + 0x200, DATA + 0x240, DATA + 0x280
CODE = DATA + 0x400


def library(routines: dict[str, str], stamp: int = STAMP, flags: int = 0x40) -> bytes:
    """A client with one species' script: `<base|call|deep3>_<index>` to its code as hex."""
    data = bytearray(0x800)
    lists = {"base": BASE, "call": CALL, "deep3": DEEP}
    fields = [0] * (FIRST_DEEP + 4)
    fields[0], fields[1], fields[FIRST_DEEP + 3] = BASE, CALL, DEEP
    struct.pack_into("<I", data, TABLE - DATA, VARIANT)
    struct.pack_into("<I", data, VARIANT - DATA + 4 * SPECIES, HEADER)
    struct.pack_into(f"<{len(fields)}I", data, HEADER - DATA, *fields)
    struct.pack_into("<f", data, HEADER - DATA + 4 * len(fields), 0.5)
    code = CODE
    for name, text in routines.items():
        kind, index = name.split("_")
        raw = bytes.fromhex(text)
        struct.pack_into("<I", data, lists[kind] - DATA + 4 * int(index), code)
        data[code - DATA : code - DATA + len(raw)] = raw
        code += len(raw)
    head = bytearray(0x200)
    struct.pack_into("<I", head, 0x3C, 0x40)
    struct.pack_into("<4s2xHI8xH", head, 0x40, b"PE\0\0", 1, stamp, 0x60)
    struct.pack_into("<I", head, 0x58 + 28, IMAGE)
    section = (len(data) + 0x100, SECTION, len(data), len(head))
    struct.pack_into("<8s4I12xI", head, 0x58 + 0x60, b".data", *section, flags)
    return bytes(head + data)


def enter(main_: int, sub: int) -> str:
    return f"05{main_:02x}{sub:02x}00"


SCRIPT = {
    "base_3": f"13 3500 {enter(1, 1)} 3501 8102 3502 ff00",
    "call_2": f"830001 8301 820301 8302 140014 {enter(1, 0)} 1402 83ff ff01",
    "deep3_1": f"800003 80011f {enter(3, 3)} 800201 {enter(3, 4)} 800300 {enter(9, 9)} 80ff ff02",
}
PAIRS = {"1,0": (1, 2), "1,1": (1, 3), "3,3": (3, 6), "3,4": [(3, 6), (3, 0)], "9,9": (0, 5)}


@pytest.fixture
def client(monkeypatch, tmp_path) -> Path:
    monkeypatch.setattr(frontier, "HEADERS", {STAMP: TABLE})
    path = tmp_path / LIBRARY
    path.write_bytes(library(SCRIPT))
    return path


def spec(**changes: object) -> manifest.Brain:
    fields = {"donor": SPECIES, "splice": "base_3", "entry": "base_3", "pairs": PAIRS}
    return manifest.Brain(**fields | changes)


def lines(nodes: list[ir.Node]) -> list[str]:
    return [line.text for line in source.render_nodes(nodes)]


def translated(path: Path, brain: manifest.Brain | None = None):
    translator = frontier.Translator(frontier.lift(path, SPECIES), brain or spec())
    return lines(translator.paste("base_3", "base_3")), translator


def test_lift(client):
    script = frontier.lift(client, SPECIES)
    assert set(script.routines) == {"base_3", "call_2", "deep3_1"}


def test_translate(client):
    pasted, translator = translated(client)
    assert pasted == [
        "target_remembered",
        "if_enraged",
        "  enter 1 3 0",
        "else",
        "  call @fz_call_2",
    ]
    assert not translator.findings
    assert lines(translator.routines["fz_call_2"]) == [
        "switch_range",
        "bucket",
        "  call_deep 3 @fz_deep3_1",
        "bucket",
        "  if_off_facing 20",
        "    enter 1 2 0",
        "end return",
    ]
    assert lines(translator.routines["fz_deep3_1"]) == [
        "random",
        "branch 31",
        "  enter 3 6 0",
        "branch 1",
        "  enter 3 6 0",
        "  enter 3 0 0",
        "end return2",
    ]


def test_wide_random(client):
    arms = " ".join(f"80{arm:02x}02 {enter(3, 3)}" for arm in range(1, 17))
    client.write_bytes(library({"base_3": f"800010 {arms} 80ff ff00"}))
    pasted, translator = translated(client)
    assert [finding.level for finding in translator.findings] == ["info"]
    assert pasted.count("random") + pasted.count("  random") > 1
    assert sum(line.endswith("enter 3 6 0") for line in pasted) == 16


def test_a_random_keeps_its_addresses(client):
    translator = frontier.Translator(frontier.lift(client, SPECIES), spec())
    translator.paste("base_3", "base_3")
    script = frontier.lift(client, SPECIES).routines["deep3_1"].body
    wanted, made = (
        next(node for node in nodes if node.opcode.name == "random")
        for nodes in (script, translator.routines["fz_deep3_1"])
    )
    assert made.origin == cells.address(SPECIES, wanted.pc)
    assert [arm.origin for arm in made.arms] == [
        cells.address(SPECIES, arm.pc) for arm in wanted.arms if arm.args["weight"]
    ]


@pytest.mark.parametrize(
    ("code", "pairs", "want"),
    [
        (enter(1, 1), {}, "P3_PAIR_UNMAPPED"),
        ("150001 15010074 1503", PAIRS, "P3_UNSUPPORTED"),
        ("8105", PAIRS, "P3_UNSUPPORTED"),
    ],
)
def test_findings(client, code, pairs, want):
    client.write_bytes(library({"base_3": f"{code} ff00"}))
    _, translator = translated(client, spec(pairs=pairs))
    assert [finding.code for finding in translator.findings] == [want]


def test_other_clients(client):
    client.write_bytes(library(SCRIPT, stamp=STAMP + 1))
    with pytest.raises(ValueError, match="script table is not known"):
        frontier.lift(client, SPECIES)
    for raw in (b"MZ", b"\0" * 0x400, library(SCRIPT, flags=frontier.CODE)):
        client.write_bytes(raw)
        with pytest.raises(ValueError, match="not a Windows library"):
            frontier.lift(client, SPECIES)


def test_the_library_or_its_folder(client, tmp_path):
    assert CLIENT.usable(tmp_path) == CLIENT.usable(client) == client


def two_maps() -> ir.Program:
    """A host whose two headers have a `base_3` each, the second's with more in it."""
    calls = edit.if_("if_enraged", then=[edit.insn("call", 0)], else_=[edit.insn("call", 0)])
    items: list[ir.Item] = []
    for index, prefix in enumerate(("", "h1_")):
        body = [edit.insn("target_remembered"), *edit.clone([calls] * (index + 1))]
        items += [
            ir.Header(f"h{index}", [f"{prefix}base_l", f"{prefix}call_l", *[None] * 16, "deep3_l"]),
            ir.Table(f"{prefix}base_l", ["base_0", None, None, f"{prefix}base_3"]),
            ir.Table(f"{prefix}call_l", ["call_0"]),
            ir.Routine(f"{prefix}base_3", [*body, edit.insn("end", 0)]),
        ]
    items += [
        ir.Table("deep3_l", ["deep3_0"]),
        ir.Routine("base_0", [edit.insn("enter", 0, 1, 0), edit.insn("end", 0)]),
        ir.Routine("call_0", [edit.insn("end", 1)]),
        ir.Routine("deep3_0", [edit.insn("end", 2)]),
    ]
    program = ir.Program(1, 0, items, 0, "ab" * 20)
    nodes = [node for routine in program.routines() for node in edit.everything(routine.body)]
    for number, node in enumerate(nodes):
        node.id = f"1:{number:08X}"
    return program


def test_graft_on_every_map(client):
    host = two_maps()
    translator = frontier.Translator(frontier.lift(client, SPECIES), spec())
    spliced = splice.graft(host, translator)
    assert not spliced.findings
    assert spliced.edits.notes["u1"].startswith("Frontier em002 base_3 0x")
    built = build.Built.from_lift(host, spliced.edits)
    assert built.ok, built.findings
    bodies = {routine.name: lines(routine.body) for routine in built.program.routines()}
    assert bodies["base_3"] == bodies["h1_base_3"]
    assert "  enter 1 3 0" in bodies["base_3"]


MANIFEST = """[port]
name = "t"
host_species = 1
pac = "t.bin"
[source]
model = 2
game = "frontier"
[brain]
donor = 2
splice = "base_3"
entry = "base_3"
[brain.pairs]
"1,1" = [1, 3]
"""


@pytest.mark.parametrize(
    ("old", "new", "text"),
    [
        ('"1,1" = [1, 3]', '"1,1" = "own"', "is for an MHP3rd donor"),
        ("donor = 2", "donor = 2\ncharge = true", "brain.charge: is for an MHP3rd donor"),
        ("[brain.pairs]", "[brain.queries]\n4 = 1\n[brain.pairs]", "brain.queries: is for"),
        ("[brain]", "[build]\nground_lift = 2.0\n[brain]", "build.ground_lift: is for"),
        ("[brain]", "[build]\nanimated = 4\n[brain]", "build.animated: is for"),
        ("[brain]", "[build]\nbone_offset = 0\n[brain]", "build.bone_offset: is for"),
        ("[brain]", "[build]\nskip_bones = [1]\n[brain]", "build.skip_bones: is for"),
        ("[brain]", "[build]\ndrop_joints = [1]\n[brain]", "build.drop_joints: is for"),
        ('"frontier"', '"mhp4u"', "game"),
    ],
)
def test_manifest(old, new, text):
    manifest.check(manifest.loads(MANIFEST))
    with pytest.raises(manifest.ManifestError, match=text):
        manifest.check(manifest.loads(MANIFEST.replace(old, new)))


def test_an_mhp3rd_reader_refuses_it(data: Data):
    with pytest.raises(manifest.ManifestError, match="needs an MHP3rd donor"):
        p3monster.read(manifest.loads(MANIFEST).source, data)


def test_command(client, tmp_path, mhfu_data, capsys):
    """Over a real Rathian."""
    pairs = "".join(f'"{key}" = {json.dumps(value)}\n' for key, value in PAIRS.items())
    path, out = tmp_path / "t.toml", tmp_path / "em01.toml"
    path.write_text(MANIFEST[: MANIFEST.index('"1,1"')] + pairs)
    games = ["--data", str(mhfu_data), "--frontier-data", str(client)]
    assert main(["splice", str(path), "--source", "-o", str(out), *games]) == 0
    text = capsys.readouterr().out
    assert "Frontier 2 base_3 into em1 base_3" in text and "routine h6_base_3" in text
    edits = brainfile.load(out).edits(1)
    assert edits is not None and set(edits.routines) == {"fz_call_2", "fz_deep3_1"}
