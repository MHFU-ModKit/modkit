# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from types import SimpleNamespace

import pytest
from mhfu import checkout, steering
from mhfu.findings import Finding
from mhfu_ai_script.budget import LIMIT
from mhfu_port import data as game_data
from mhfu_port import donors, layout, manifest, motion, moves, p3files, slots
from mhfu_port.brain import fatigue, own
from mhfu_port.brain.report import summary
from mhfu_port.brain.splice import Spliced
from mhfu_port.cli import main
from mhfu_port.cli.own import describe
from mhfu_port.lua_modules import write
from mhfu_port.rig import Tip

PORTS = checkout.ports()
TEXT = """
schema = 2
[port]
name = "z"
host_species = 75
pac = "z.bin"
[source]
model = 5248
[clips.charge]
source = 61
[brain]
donor = 23
splice = "base_3"
entry = "base_12"
[brain.pairs]
"7,13" = "own"
"""


def brute() -> manifest.Manifest:
    return manifest.load(PORTS / "brute_tigrex.toml")


def test_the_cli_needs_a_brain(tmp_path, capsys):
    path = tmp_path / "x.toml"
    path.write_text(TEXT[: TEXT.index("[brain]")])
    assert main(["own", str(path)]) == 1
    assert "no [brain] table" in capsys.readouterr().err


def test_the_list_shows_the_frames_a_move_plays():
    port_manifest = manifest.loads(
        TEXT + "[moves.p3_7_13]\nclip = 'charge'\nstart = 24\nstop = 86\n"
    )
    assert describe(port_manifest, "p3_7_13", 3).startswith(
        "  p3_7_13 (slot 3)  clip 61 charge  frames 24-86"
    )
    plain = manifest.loads(TEXT + "[moves.p3_7_13]\nclip = 'charge'\nstart = 24\n")
    assert "frames 24-end" in describe(plain, "p3_7_13", 3)
    assert "frames" not in describe(
        manifest.loads(TEXT + "[moves.p3_7_13]\nclip = 'charge'\n"), "p3_7_13", 3
    )


def test_the_list_shows_the_motion_a_move_makes_by_code():
    port_manifest = manifest.loads(TEXT + "[moves.p3_7_13]\nclip = 'charge'\n")
    move = port_manifest.moves["p3_7_13"]
    move.travel = [(0.0, 0.0), (2.0, 5.5)]
    move.lunge = steering.Lunge((0, 8), 1.0, 2.0, -3.0, 5.0)
    move.steer = manifest.Steer(turn="fixed", angle=-90.0, window=(2, 8))
    line = describe(port_manifest, "p3_7_13", 3)
    assert "turns -90 degrees in frames 2-8" in line and "travels 2, 5.5 over 2 samples" in line
    assert "lunges -3 to 2" in line and "rises" not in line
    port_manifest.clips["charge"].lift = [0.0, 3.0, -9.0]
    assert "rises -9" in describe(port_manifest, "p3_7_13", 3)


HEAD = "  p3_7_13 (slot 3)  clip 61 charge"
DESCRIBED = [
    ({}, HEAD),
    ({"anim": 5, "clip": None}, "  p3_7_13 (slot 3)  clip 5 None"),
    ({"steer": manifest.Steer(turn="hunter")}, HEAD + "  turns to the target at the host charge"),
    (
        {"steer": manifest.Steer(turn="hunter", rate=546, window=(10, 40))},
        HEAD + "  turns to the target at 546 in frames 10-40",
    ),
    ({"steer": manifest.Steer(turn="fixed", angle=-90.0)}, HEAD + "  turns -90 degrees"),
    (
        {"steer": manifest.Steer(turn="fixed", angle=45.5, window=(2, 8))},
        HEAD + "  turns 45.5 degrees in frames 2-8",
    ),
    (
        {"steer": manifest.Steer(turn="aim"), "code_turn": [100, 16384]},
        HEAD + "  turns to the target along its code turn  code turn +90 degrees",
    ),
    (
        {"steer": manifest.Steer(turn="aim", angle=120.0, window=(10, 22))},
        HEAD + "  turns to the target in frames 10-22, at most 120 degrees",
    ),
    (
        {"steer": manifest.Steer(turn="aim", angle=-360.0, window=(14, 40))},
        HEAD + "  turns to the target in frames 14-40, always to the right",
    ),
    ({"blend": 3}, HEAD + "  blends in over 3 AI frames"),
    ({"speeds": [(0, 90), (12, 120)]}, HEAD + "  90% speed from frame 0  120% speed from frame 12"),
    (
        {
            "steer": manifest.Steer(
                settles=4,
                slides=[(0x4000, 1.0, 2.0)],
                extras=[manifest.Swing(turn="away", rate=64, hold="only")],
            )
        },
        HEAD + "  turns out what the move before it left and slides"
        "  turns away from the target at 64 while it blends in",
    ),
    ({"travel": [(0.0, 0.0), (2.0, -5.5), (3.0, 4.0)]}, HEAD + "  travels 3, 4 over 3 samples"),
    (
        {"near": steering.Near((114, 126), 800)},
        HEAD + "  ends at frame 114/126 with the target nearer than 800",
    ),
    ({"length": 90}, HEAD + "  90 AI frames"),
    ({"stop": 80}, HEAD + "  frames 0-80"),
]


@pytest.mark.parametrize(("fields", "want"), DESCRIBED)
def test_describe_move(fields, want):
    port_manifest = manifest.loads(TEXT + "[moves.p3_7_13]\nclip = 'charge'\n")
    for key, value in fields.items():
        setattr(port_manifest.moves["p3_7_13"], key, value)
    assert describe(port_manifest, "p3_7_13", 3) == want


PAIRS = '"7,13" = "own"\n"7,12" = "own"\n"2,19" = "own"\n"7,0" = "own"'
DERIVED = """
[moves.p3_7_13]
clip = 'charge'
after = 'p3_7_13_2'
[moves.p3_7_13_2]
clip = 'charge'
[moves.p3_7_12]
clip = 'charge'
after = 'p3_7_13_2'
[moves.p3_2_19]
pick = [[0, 127, 'p3_2_19_a0'], [128, 255, 'p3_2_19_a1']]
[moves.p3_2_19_a0]
clip = 'charge'
after = 'p3_7_13_2'
[moves.p3_2_19_a1]
clip = 'charge'
[moves.p3_7_0]
clip = 'charge'
"""


def test_own_listing(tmp_path, capsys, monkeypatch):
    pairs = TEXT.replace('"7,13" = "own"', PAIRS)
    path = tmp_path / "x.toml"
    path.write_text(pairs + "[moves.p3_7_0]\nclip = 'charge'\n")
    found = [Finding("warning", "W1", "careful"), Finding("error", "E1", "bad")]
    expanded = manifest.loads(pairs + DERIVED)
    monkeypatch.setattr(own, "expand", lambda port, games: (donors.Prepared(expanded), found))
    monkeypatch.setattr(game_data, "from_arguments", lambda args: None)
    assert main(["own", str(path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"own z: MHP3rd 23, 4 pairs, 6 own moves of {manifest.OWN_MOVES}",
        "2,19  p3_2_19 + 2 more",
        "  p3_2_19: picks by the target's bearing, in 256ths of a turn: "
        "0-127 p3_2_19_a0, 128-255 p3_2_19_a1",
        "  p3_2_19_a0 (slot 0)  clip 61 charge",
        "  p3_7_13_2 (slot 5)  clip 61 charge",
        "  p3_2_19_a1 (slot 1)  clip 61 charge",
        "7,0  p3_7_0: the manifest's own move",
        "7,12  p3_7_12 + 1 more",
        "  p3_7_12 (slot 3)  clip 61 charge",
        "  p3_7_13_2 (slot 5)  clip 61 charge  shared with p3_2_19",
        "7,13  p3_7_13 + 1 more",
        "  p3_7_13 (slot 4)  clip 61 charge",
        "  p3_7_13_2 (slot 5)  clip 61 charge  shared with p3_2_19",
        "warning careful [W1]",
        "error bad [E1]",
    ]
    assert main(["own", str(path)]) == 1
    capsys.readouterr()
    monkeypatch.setattr(own, "expand", lambda port, games: (donors.Prepared(expanded), found[:1]))
    assert main(["own", str(path)]) == 0


def test_describe_an_own_record_and_no_slot():
    port_manifest = manifest.loads(TEXT + "[moves.p3_7_13]\nclip = 'charge'\n")
    move = port_manifest.moves["p3_7_13"]
    move.attacks = [manifest.AttackWindow(6, 56, 80, "a"), manifest.AttackWindow(107, 10, 12, "b")]
    assert describe(port_manifest, "p3_7_13", None, records=["b"]).splitlines() == [
        "  p3_7_13 (slot None)  clip 61 charge",
        "      a -> host record 6, frames 56-80",
        "      b -> own record 107, frames 10-12",
    ]


def test_the_list_names_the_pair_and_the_chain_a_step_is_shared_with():
    port_manifest = manifest.loads(
        TEXT + "[moves.p3_7_13]\nclip = 'charge'\nlabel = 'MHP3rd 7,13'\n"
    )
    assert describe(port_manifest, "p3_7_13", 3).endswith("clip 61 charge  (MHP3rd 7,13)")
    assert describe(port_manifest, "p3_7_13", 3, "p3_7_12").endswith(
        "(MHP3rd 7,13)  shared with p3_7_12"
    )


def test_the_cli_lists_the_chains_across_hand_overs(data, capsys):
    path = PORTS / "zinogre.toml"
    code = main(
        ["own", str(path), "--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    )
    out = capsys.readouterr().out
    pairs = own.pairs(manifest.load(path).brain)
    gone = [(2, 15), (2, 19), (2, 32)]  # how it leaves an area, from the donor's script
    assert not set(gone) & set(pairs)
    assert code == 0 and f"{len(pairs) + len(gone)} pairs, " in out
    lines = out.splitlines()
    head = lines.index("7,12  p3_7_12 + 3 more")
    chain = [line.split()[0] for line in lines[head + 1 :] if line.startswith("  p3_")][:4]
    assert chain == ["p3_7_12", "p3_7_12_2", "p3_7_12_3", "p3_7_156"]
    assert any("p3_7_156 (slot" in line and "(MHP3rd 7,156)" in line for line in lines)
    first, *later = [line for line in lines if line.startswith("  p3_7_0_2 (slot")]
    assert later and not first.endswith("shared with p3_7_0")
    assert all(line.endswith("shared with p3_7_0") for line in later)


def test_the_cli_lists_the_moves(data, capsys):
    path = PORTS / "brute_tigrex.toml"
    code = main(
        ["own", str(path), "--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    )
    out = capsys.readouterr().out
    assert code == 0 and "  clip 61 charge" in out
    assert "  p3_2_19: picks by the target's bearing" in out
    assert "0-63 p3_2_19_a0, 64-127 p3_2_19_a1" in out
    assert "donor 21 -> own record 107, frames 135-165" in out
    assert "donor 28 -> own record 108, frames 138-148" in out


def test_the_moves_module_carries_the_derived_moves(data, tmp_path):
    port_manifest = brute()
    donor = motion.moveset(data.p3rd.read(p3files.files(port_manifest.source).anim))
    host = data.mhfu.read(port_manifest.port.host_frame)
    placed = layout.for_manifest(port_manifest, donor, slots.anim_of(host))
    rig = SimpleNamespace(tip=Tip(((45, 43),), (0.0, 0.0, 0.0)))
    seen: list = []
    write(
        donors.of_port(port_manifest).prepared(port_manifest, data, seen.append),
        SimpleNamespace(layout=placed, rig=rig, pac=host, effect_slots={}),
        tmp_path,
        data,
    )  # type: ignore[arg-type]
    text = (tmp_path / moves.module_name(port_manifest)).read_text()
    entry = placed.ids[59]
    assert f"p3_7_14_a0 = {{ entry = {entry}, slot = " in text
    assert "p3_7_14 = " not in text, "a picker has no slot, and no cost: its variants do"
    assert "attacks={{135,107,165},{138,108,148}}" in text
    assert "turn=hunter,rate=546,window={8,40}" in text
    assert 'after = "p3_7_14_a0_2"' in text and any(
        finding.code == "P3_OWN_RECORD" for finding in seen
    )


def test_the_splice_enters_the_derived_moves(data, capsys):
    args = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    assert main(["splice", str(PORTS / "brute_tigrex.toml"), *args]) == 0
    out = capsys.readouterr().out
    assert "pair 7,13 -> own p3_7_13 (slot " in out
    assert "pair 7,14 -> own p3_7_14_a0 (slot " in out and "own p3_7_14_a2 (slot " in out


def test_the_summary_sorts_a_pair_that_turns_then_plays_a_move():

    uses = {
        ((7, 23), (1, 2)): 3,
        ((7, 23), "p3_7_0"): 3,
        ((7, 0), "p3_7_0"): 1,
        ((2, 5), (1, 2)): 4,
    }
    spliced = Spliced(None, [], {}, uses, {"p3_7_0": 5})  # type: ignore[arg-type]
    lines = summary(spliced, SimpleNamespace(image=None), []).splitlines()  # type: ignore[arg-type]
    assert [line for line in lines if "pair" in line] == [
        "  pair 2,5 -> 1,2  x4",
        "  pair 7,0 -> own p3_7_0 (slot 5)  x1",
        "  pair 7,23 -> 1,2  x3",
        "  pair 7,23 -> own p3_7_0 (slot 5)  x3",
    ]


def test_splice_summary():
    spliced = Spliced(None, [], {"r1": "a", "r2": "b"}, {((7, 1), (2, 3)): 5}, {})  # type: ignore[arg-type]
    worst = SimpleNamespace(count=42)
    built = SimpleNamespace(
        image=SimpleNamespace(data=bytes(120)),
        budget=SimpleNamespace(worst=worst),
        lift=SimpleNamespace(base=0x100, end=0x100 + 100),
    )
    found = [Finding("warning", "B", "x"), Finding("info", "A", "y"), Finding("warning", "B", "z")]
    assert summary(spliced, built, found).splitlines() == [  # type: ignore[arg-type]
        f"  2 routines added, +20 bytes, worst run 42 of {LIMIT}",
        "  pair 7,1 -> 2,3  x5",
        "  findings: A 1, B 2",
    ]
    bare = SimpleNamespace(image=None)
    assert summary(spliced, bare, []).splitlines()[0] == "  2 routines added"  # type: ignore[arg-type]
    assert summary(spliced, bare, []).splitlines()[-1] == "  findings: none"  # type: ignore[arg-type]
    quiet = SimpleNamespace(image=SimpleNamespace(), budget=SimpleNamespace(worst=None))
    assert summary(spliced, quiet, []).splitlines()[0] == "  2 routines added"  # type: ignore[arg-type]


def test_summary_fatigue():
    stamina = fatigue.Fatigue(1000, (400, 600), 2250, 500, 15, True, {(1, 5): 15}, {"slam": 20})
    spliced = Spliced(None, [], {}, {}, {})  # type: ignore[arg-type]
    lines = summary(spliced, SimpleNamespace(image=None), [], stamina).splitlines()  # type: ignore[arg-type]
    assert lines[-2] == (
        "  fatigue: 1 pair costs, 1 own moves; stamina 400 or 600 of 1000, tired 2250 frames"
    )
