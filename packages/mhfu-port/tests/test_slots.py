# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import csv
import io

import pytest
from mhfu import checkout, files
from mhfu.em.moveset import Moveset
from mhfu.files import monster_pac
from mhfu_port import build as builds
from mhfu_port import manifest, motion, slots
from mhfu_port.cli import main, parser
from mhfu_port.cli import slots as slots_cli
from mhfu_port.cli.slots import run_labels, run_slots
from mhfu_port.layout import Layout
from mhfu_port.testing import manifest_head, model_pac, table_text
from mhp_formats import Channel, Clip, Keyframe, Pac, Track, fu, p3rd

ROT_X = 0x008
BRUTE_MOVESET = 5250
TIGREX = 75
PORTS = checkout.ports()


def clip(length, loop=0):
    return Clip([Track([Channel(ROT_X, [Keyframe(0, 0), Keyframe(0, length)])])], loop)


def reread(anim):
    return type(anim).from_bytes(anim.to_bytes())


@pytest.fixture
def donor():
    """Clips 1-4 and 100: stream 0 lacks slot 0, stream 2 is empty."""
    anim = p3rd.Anim([[None, clip(10), clip(20), clip(30, 1), clip(40)], [clip(5)], []])
    return motion.moveset(anim.to_bytes())


LAYOUT = Layout({1: 1, 2: 2, 3: 3, 4: 4, 100: 100})


def build(donor, occupancy, size):
    """An older build: donor clip N in entry N, the donor's first in the rest."""
    fill = donor[min(donor)]
    streams = [
        [donor.get(slot, fill) if slot in used else None for slot in range(size)]
        for used in occupancy
    ]
    return reread(fu.Anim(streams))


@pytest.fixture
def port(donor):
    """Entry 4 plays a foreign clip, entry 5 lives in part 1 only, entry 100 in stream 1."""
    anim = build(donor, [{1, 2, 3, 4, 6}, set(), set(), set()], 7)
    anim.streams[0][4] = clip(99)
    anim.streams[2][5] = clip(10)
    anim.streams[2][2] = clip(7)  # a shorter part of entry 2's clip
    anim.streams[1][0] = donor[100]
    return reread(anim)


def test_correspondence(port, donor):
    got = {slot: str(source) for slot, source in slots.correspondence(port, donor, LAYOUT).items()}
    assert got == {
        1: "same 1",
        2: "same 2",
        3: "same 3",
        4: "unknown",
        5: "fill 1",
        6: "fill 1",
        100: "same 100",
    }
    with pytest.raises(ValueError, match="no clips"):
        slots.correspondence(port, {}, LAYOUT)


def test_loop_tells_apart(donor):
    port = build(donor, [{3}], 4)
    port.streams[0][3] = clip(30)
    assert slots.correspondence(port, donor, LAYOUT)[3].match == "unknown"


def test_entries(port):
    assert slots.shared(port) == {1: 2, 2: 1, 3: 1, 4: 1, 5: 1, 6: 2, 100: 1}
    assert (slots.streams_of(port, 2), slots.streams_of(port, 100)) == ((0, 2), (1,))
    assert slots.slot_count(port) == 107


def test_anim_of(port):
    other = bytes(range(32))
    pac = Pac([other, port.to_bytes(), other]).to_bytes()
    assert slots.anim_of(pac).to_bytes() == port.to_bytes()
    with pytest.raises(ValueError, match="this one 0"):
        slots.anim_of(Pac([other]).to_bytes())


def test_catalog(port, donor):
    host = reread(fu.Anim([[clip(8) if slot in (1, 2, 7) else None for slot in range(8)]]))
    drivers = {2: [(1, 0), (0, 3)], 7: [(2, 1)], 99: [(4, 4)]}
    rows = {row.slot: row for row in slots.catalog(host, drivers, port, donor, LAYOUT, {2: "bite"})}
    assert sorted(rows) == [1, 2, 3, 4, 5, 6, 7]
    two = rows[2]
    assert (two.pairs, two.host_streams, two.port_streams) == (((0, 3), (1, 0)), (0,), (0, 2))
    assert (two.host_frames, two.port_frames, str(two.source)) == (8, 20, "same 2")
    assert (rows[7].port_frames, rows[7].source, rows[5].shared) == (None, None, 1)
    out = io.StringIO()
    slots.write_catalog(rows.values(), out)
    lines = out.getvalue().splitlines()
    assert lines[0] == ",".join(slots.CATALOG)
    assert lines[2] == '2,"(0,3) (1,0)",2,0,0 2,8,20,1,same 2,bite'


def test_labels(port, donor):
    text = "# a note\n1 -> idle\n 5 ->  roar \nnot a label\n9 -> nothing\n"
    labels = slots.read_labels(text)
    assert labels == {1: "idle", 5: "roar", 9: "nothing"}
    other = build(donor, [{1, 5, 9}], 10)
    rows = slots.verdicts(labels, {"a": port, "b": other}, donor, LAYOUT, {5: [(0, 1)]})
    assert [row.transfers for row in rows] == [("a", "b"), (), ()]
    assert str(rows[1].builds["a"]) == "fill 1" and rows[2].builds["a"] is None
    out = io.StringIO()
    slots.write_verdicts(rows, ["a", "b"], out)
    assert out.getvalue().splitlines()[1:3] == [
        "1,idle,,same 1,same 1,a b",
        '5,roar,"(0,1)",fill 1,fill 1,',
    ]


def test_commands():
    args = parser().parse_args(
        ["labels", "l.txt", "a.bin", "b.bin", "--host", "75", "--donor", "1"]
    )
    assert (args.run, len(args.ports)) == (run_labels, 2)
    assert parser().parse_args(["slots", "--host", "75"]).run is run_slots
    assert main(["slots"]) == 1


def test_driven(data):
    driven = slots.driven(Moveset(data.mhfu.species_overlay(TIGREX)), TIGREX)
    assert driven[24] == ((0, 8),) and driven[25] == (
        (0, 9),
    )  # one handler, told apart by its case


def test_cli(data, tmp_path, capsys):
    host = Pac.from_bytes(data.mhfu.read(monster_pac(TIGREX)))
    donor = motion.moveset(data.p3rd.read(BRUTE_MOVESET))
    anim = next(index for index, entry in enumerate(host.entries) if fu.Anim.sniff(entry))
    streams = fu.Anim.from_bytes(host.entries[anim]).streams
    used = [
        {slot for slot, slot_clip in enumerate(stream) if slot_clip is not None}
        for stream in streams
    ]
    host.entries[anim] = build(donor, used, len(streams[0])).to_bytes()
    port = tmp_path / "port.bin"
    port.write_bytes(host.to_bytes())
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    common = ["--host", str(TIGREX), "--donor", str(BRUTE_MOVESET), *games]

    out = tmp_path / "slots.csv"
    assert main(["slots", str(port), *common, "-o", str(out)]) == 0
    rows = list(csv.DictReader(out.open()))
    assert {row["source"].split()[0] for row in rows if row["source"]} == {
        "same",
        "fill",
        "unknown",
    }
    # the older build's partial entries, and the limp's with the one it changes places with, hold a
    # clip the layout puts elsewhere
    assert [row["slot"] for row in rows if row["source"] == "unknown"] == ["8", "10", "24", "25"]
    same = [row for row in rows if row["source"] == f"same {row['slot']}"]

    labels = tmp_path / "labels.txt"
    labels.write_text(f"{same[0]['slot']} -> seen\n")
    out = tmp_path / "labels.csv"
    assert main(["labels", str(labels), str(port), *common, "-o", str(out)]) == 0
    (row,) = csv.DictReader(out.open())
    assert row["port"] == f"same {same[0]['slot']}" and row["transfers"] == "port"

    named = tmp_path / "named.csv"
    brute = str(PORTS / "brute_tigrex.toml")
    assert main(["slots", str(port), "--manifest", brute, *games, "-o", str(named)]) == 0
    pinned = {
        name: str(port_clip.slot)
        for name, port_clip in manifest.load(brute).clips.items()
        if port_clip.slot is not None
    }
    got = {row["clip"]: row["slot"] for row in csv.DictReader(named.open()) if row["clip"]}
    assert got == pinned | {"charge": "101"}


def test_the_host_s_walk_has_the_clip_the_build_gave_it(data, tmp_path):
    path, port, out = PORTS / "lagombi.toml", tmp_path / "port.bin", tmp_path / "slots.csv"
    port.write_bytes(builds.build(manifest.load(path), data).pac)
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["slots", str(port), "--manifest", str(path), *games, "-o", str(out)]) == 0
    sources = {row["slot"]: row["source"] for row in csv.DictReader(out.open())}
    assert (sources["3"], sources["7"]) == ("same 7", "same 3")


DRIVEN = {1: ((7, 13),), 2: ((7, 1), (7, 14)), 3: ((2, 2),), 9: ((2, 3),), 5000: ((2, 9),)}


@pytest.fixture
def games(tmp_path, donor, monkeypatch):
    """Two extracted roots with a host PAC (entries 1 to 3 filled, 5 long) and the donor's
    moveset; no overlay, the pairs that drive the entries are `DRIVEN`."""
    for root in ("fu", "p3"):
        (tmp_path / root / "data_files").mkdir(parents=True)
    host = Pac.from_bytes(model_pac())
    host.entries[3] = build(donor, [{1, 2, 3}, set(), set()], 5).to_bytes()
    (tmp_path / "fu" / "data_files" / f"file_{monster_pac(TIGREX):05d}.bin").write_bytes(
        host.to_bytes()
    )
    anim = p3rd.Anim([[None, clip(10), clip(20), clip(30, 1), clip(40)], [clip(5)], []])
    (tmp_path / "p3" / "data_files" / f"file_{BRUTE_MOVESET:05d}.bin").write_bytes(anim.to_bytes())
    monkeypatch.setattr(files.Extracted, "species_overlay", lambda self, species: None)
    monkeypatch.setattr(slots_cli, "Moveset", lambda overlay: None)
    monkeypatch.setattr(slots, "driven", lambda moveset, species: DRIVEN)
    return [
        "--host",
        str(TIGREX),
        "--donor",
        str(BRUTE_MOVESET),
        "--data",
        str(tmp_path / "fu"),
        "--p3rd-data",
        str(tmp_path / "p3"),
    ]


def test_slots_listing(games, capsys):
    assert main(["slots", *games]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "slot,driven_by,pairs,host_streams,port_streams,host_frames,port_frames,shared,source,clip",
        '1,"(7,13)",1,0,,10,,,,',
        '2,"(7,1) (7,14)",2,0,,20,,,,',
        '3,"(2,2)",1,0,,30,,,,',
        '9,"(2,3)",1,,,,,,,',
    ]
    assert captured.err.splitlines() == [
        "4 slots, 4 driven by a (main, sub) pair",
        "  1 driven slots have no host clip, so their pairs cannot animate:",
        "    9",
        "  1 driven ids name no slot of the 105: 5000",
    ]


def test_slots_with_a_port(games, tmp_path, capsys, donor):
    host = Pac.from_bytes(model_pac())
    host.entries[3] = build(donor, [{1, 2, 3, 4}, set(), set()], 5).to_bytes()
    port = tmp_path / "port.bin"
    port.write_bytes(host.to_bytes())
    out = tmp_path / "slots.csv"
    assert main(["slots", str(port), *games, "-o", str(out)]) == 0
    assert out.read_text().splitlines() == [
        "slot,driven_by,pairs,host_streams,port_streams,host_frames,port_frames,shared,source,clip",
        '1,"(7,13)",1,0,0,10,10,1,same 1,',
        '2,"(7,1) (7,14)",2,0,0,20,20,1,same 2,',
        '3,"(2,2)",1,0,0,30,30,1,same 3,',
        "4,,0,,0,,40,1,same 4,",
        '9,"(2,3)",1,,,,,,,',
    ]
    assert capsys.readouterr().err.splitlines() == [
        "5 slots, 4 driven by a (main, sub) pair",
        "  1 driven slots have no host clip, so their pairs cannot animate:",
        "    9",
        "  1 driven ids name no slot of the 105: 5000",
        "  0 port slots share their clip (at most 1)",
        "  port: 4 own donor clip, 0 the fill, 0 unknown",
    ]


def test_slots_needs_host(games, capsys):
    assert main(["slots", *games[2:]]) == 1
    assert capsys.readouterr().err == "mhfu-port slots: give --host or --manifest\n"


def test_labels_per_build(games, tmp_path, capsys, donor):
    labels = tmp_path / "labels.txt"
    labels.write_text("1 -> seen\n2 -> other\n")
    builds = []
    for name, used in (("old", {1}), ("new", {1, 2})):
        host = Pac.from_bytes(model_pac())
        host.entries[3] = build(donor, [used, set(), set()], 5).to_bytes()
        builds.append(tmp_path / f"{name}.bin")
        builds[-1].write_bytes(host.to_bytes())
    out = tmp_path / "labels.csv"
    assert main(["labels", str(labels), *map(str, builds), *games, "-o", str(out)]) == 0
    assert out.read_text().splitlines() == [
        "slot,label,driven_by,old,new,transfers",
        '1,seen,"(7,13)",same 1,same 1,old new',
        '2,other,"(7,1) (7,14)",empty,same 2,new',
    ]
    assert capsys.readouterr().err.splitlines() == [
        "2 labels over 2 builds",
        "  old: 1 hold their own donor clip",
        "  new: 2 hold their own donor clip",
        "  1 under every build",
    ]
    twice = [builds[0], tmp_path / "sub" / "old.bin"]
    (tmp_path / "sub").mkdir()
    twice[1].write_bytes(builds[0].read_bytes())
    assert main(["labels", str(labels), *map(str, twice), *games]) == 1
    assert capsys.readouterr().err == "mhfu-port labels: two builds named old\n"


def test_slots_from_manifest(games, tmp_path, capsys):
    path = tmp_path / "port.toml"
    path.write_text(manifest_head(model=5248, species=TIGREX) + table_text("clips.walk", source=1))
    roots = games[4:]
    assert main(["slots", "--manifest", str(path), *roots]) == 0
    from_manifest = capsys.readouterr()
    assert main(["slots", *games]) == 0
    explicit = capsys.readouterr()
    assert from_manifest.out.splitlines()[0] == explicit.out.splitlines()[0]
    assert [row.split(",")[-1] for row in from_manifest.out.splitlines()[1:]] == [
        "walk",
        "",
        "",
        "",
    ]
    assert from_manifest.err.splitlines()[0] == explicit.err.splitlines()[0]
    other = ["--manifest", str(path), "--host", "0", *roots]
    assert main(["slots", *other]) == 1
    assert capsys.readouterr().err.startswith("mhfu-port slots: ")
