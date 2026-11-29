# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct

import pytest
from mhfu import addresses, files, hitzone
from mhfu.cli import main
from mhfu.em import census as em_census
from mhfu.em import intel
from mhfu.memory import Image
from mhfu.mips import Code
from modkit_testing import mips as asm

BASE = 0x0010_0000
PROLOGUE = asm.addiu("sp", "sp", -0x10)


def word_address(index):
    return BASE + 4 * index


def function_words(*body):
    return [PROLOGUE, *body, asm.RET, asm.NOP]


SPAWN = addresses.ATTACK_SPAWNERS
CODE = [
    *function_words(asm.jal(word_address(5)), asm.NOP),  # 0 A calls B
    *function_words(asm.j(word_address(10)), asm.NOP),  # 5 B tail-calls C
    *function_words(
        asm.jal(addresses.EFFECT_SPAWN), asm.li("a1", 40), asm.jal(word_address(17)), asm.NOP
    ),  # 10 C calls D
    *function_words(asm.jal(addresses.EFFECT_SPAWN), asm.li("a1", 41)),  # 17 D, three calls from A
    # 22 E, which no one calls; its jal makes C a function start, as a j alone does not
    *function_words(
        asm.jal(word_address(10)),
        asm.NOP,
        *(word for index in (1, 2, 3) for word in (asm.jal(SPAWN), asm.li("a2", index))),
    ),
]


def code():
    blob = struct.pack(f"<{len(CODE)}I", *CODE)
    return Code(Image(blob, BASE), range(BASE, BASE + 4 * len(CODE)))


def test_reach():
    graph = intel.call_graph(code())
    assert (
        graph[word_address(0)] == {word_address(5)}
        and graph[word_address(5)] == {word_address(10)}
        and graph[word_address(10)] == {word_address(17)}
    )
    assert intel.reachable(graph, word_address(0), 2) == {
        word_address(0),
        word_address(5),
        word_address(10),
    }


def test_credit():
    credit = intel.Credit.from_code(code())
    assert [effect["id"] for effect in credit.effects_of(word_address(0))] == [40]
    assert credit.effects_of(word_address(0))[0] == {
        "id": 40,
        "bone": None,
        "frame": None,
        "site": "0x0010002C",  # noaddr: a synthetic site
        "via": "biased",
        "fn": "0x00100028",  # noaddr: a synthetic function
    }
    (orphan,) = credit.unattributed()
    assert orphan["fn"] == intel.hex32(word_address(17)) and [
        site["id"] for site in orphan["sites"]
    ] == [41]
    assert credit.attacks_of(word_address(0)) == ([], 0, 0)
    assert credit.attacks_of(word_address(22)) == ([1, 2, 3], 3, 0) and credit.attacks_credited


def test_census_block(tmp_path):
    absent = intel.census(None, "no census log given")
    assert not absent["present"] and absent["reason"] == "no census log given"
    log = tmp_path / "framework.log"
    log.write_text("[state] main=0 sub=1 (a1=5) t=1 d=1\n[state] main=0 sub=2 (a1=6) t=4 d=2\n")
    census, _ = em_census.load(log)
    assert census is not None
    doc = intel.census(intel.Measured(census, log), "")
    assert doc["present"] and doc["transitions"] == 2 and doc["observed_pairs"] == 1


def test_game(game):
    task = game.overlay(files.GAME_TASK)
    tigrex = game.species_overlay(75)
    tigrex_code = Code(tigrex, tigrex.text)
    parts = intel.parts(task, tigrex, 75, "game_task")
    assert parts["active_set"] in {set_entry["va"] for set_entry in parts["sets"]}
    assert parts["grid"]["present"] and len(parts["grid"]["columns"]) == 10
    hits = intel.attacks(tigrex, tigrex_code, 75, intel.Credit.from_code(tigrex_code))
    assert hits["present"] and hits["join"] == "measured"
    assert sum(table["primary"] for table in hits["tables"]) == 1
    em01 = game.species_overlay(1)
    none = intel.attacks(
        em01, Code(em01, em01.text), 1, intel.Credit.from_code(Code(em01, em01.text))
    )
    assert not none["present"] and none["spawner"] is None


def test_build(game, tmp_path):
    doc = intel.build(intel.Game(game), 33)
    assert doc["schema"] == intel.SCHEMA and doc["host_species"] == 33
    assert not doc["census"]["present"] and doc["census"]["reason"]
    handled = [pair_doc for pair_doc in doc["pairs"] if pair_doc["handler"]]
    assert handled and all(pair_doc["measured"] is None for pair_doc in doc["pairs"])
    assert all(pair_doc["provenance"]["entered"] == intel.ABSENT for pair_doc in doc["pairs"])
    assert {pair_doc["ends_on"] for pair_doc in handled} <= {
        "clip",
        "clip+cursor",
        "budget",
        "cursor",
        "unknown",
    }
    assert intel.summarise(doc).startswith("em33.ovl")
    assert not doc["events"]["present"] and "animation events" not in intel.summarise(doc)

    log = tmp_path / "framework.log"
    states = [(0, 0, 1), (99, 0, 3), (0, 0, 9)]
    log.write_text(
        "".join(
            f"[state] main={main_state} sub={sub} (a1=1) t={seconds} d=0\n"
            for main_state, sub, seconds in states
        )
    )
    census, _ = em_census.load(log)
    assert census is not None
    doc = intel.build(intel.Game(game), 33, intel.Measured(census, log))
    pairs = {(pair_doc["main"], pair_doc["sub"]): pair_doc for pair_doc in doc["pairs"]}
    assert (
        pairs[0, 0]["measured"]["entered"] == 1
        and pairs[0, 0]["provenance"]["entered"] == "measured"
    )
    assert pairs[0, 1]["measured"]["entered"] == 0  # looked, and never saw it
    assert "not in the overlay's" in pairs[99, 0]["note"]  # only the census knows it


def test_events(game):
    doc = intel.build(intel.Game(game), 75)
    species_intel = intel.SpeciesIntel(doc)
    assert species_intel.has_events and len(species_intel.events) == 71
    assert species_intel.events[46].spawn_frames == [120.0]
    assert "animation events: 71 entry(ies), 19 spawning" in intel.summarise(doc)
    old = intel.SpeciesIntel({key: value for key, value in doc.items() if key != "events"})
    assert not old.has_events and old.events == {}


def test_cli(game, tmp_path, capsys):
    data = ["--data", str(game.root)]
    assert main(["intel", "33", "--out", str(tmp_path), "-q", *data]) == 0
    doc = json.loads((tmp_path / "em33.json").read_text())
    assert doc["census"]["reason"] == "no census log given (--log)"
    assert main(["effects", "33", "--census", *data]) == 0
    assert main(["attacks", "1", "33", "--census", *data]) == 0
    assert "no_spawner" in capsys.readouterr().out


# the reader


def pair(main, sub, **over):
    pair_doc = {
        "main": main,
        "sub": sub,
        "handler": "0x00100000",  # noaddr: synthetic
        "a1": [14, 15],
        "ends_on": "clip",
        "event_frames": [],
        "budget": {"gated": False, "phase0_seeds": [], "post_hook_owns": None},
        "effects": [],
        "measured": None,
    }
    return pair_doc | over


def doc(pairs, census=None, **over):
    return {
        "schema": intel.SCHEMA,
        "host_species": 75,
        "main_states": [
            {"main": 0, "sub_states": 34, "enumerated": True},
            {"main": 5, "sub_states": None, "enumerated": False},
        ],
        "static": {"present": True},
        "census": census or {"present": False, "reason": "no [state] lines"},
        "pairs": pairs,
        "unattributed_effects": [],
    } | over


def measured(entered, dwell=0.0, a1=(), note=""):
    return {"entered": entered, "dwell_ticks": dwell, "a1": list(a1), "note": note}


CENSUS = {"present": True, "transitions": 1613}


def test_unmeasured_is_not_zero():
    species_intel = intel.SpeciesIntel(doc([pair(4, 15)]))
    pair_intel = species_intel.pair(4, 15)
    assert pair_intel.entered is None and not pair_intel.measured and not pair_intel.never_entered
    assert (
        not species_intel.has_census
        and species_intel.has_static
        and species_intel.pair(0, 3) is None
    )


def test_measured_zero():
    pair_intel = intel.SpeciesIntel(
        doc([pair(4, 15, measured=measured(0, note="0 of 1613"))], CENSUS)
    )
    successor = pair_intel.pair(4, 15)
    assert (
        successor.entered == 0
        and successor.never_entered
        and "1613" in successor.note
        and pair_intel.has_census
    )


def test_notes_apart():
    species_intel = intel.SpeciesIntel(
        doc([pair(1, 12, handler=None, note="inline", measured=measured(0, note="census"))])
    )
    pair_intel = species_intel.pair(1, 12)
    assert (pair_intel.note, pair_intel.static_note) == ("census", "inline")


def test_static_fields():
    effects = [
        {"id": 24, "bone": 37, "frame": 56, "site": "0x10", "via": "framed", "fn": "0x20"},
        {"id": 79, "bone": 37, "frame": None},
    ]
    pair_intel = intel.PairIntel.read(
        pair(
            0,
            19,
            a1=[97],
            ends_on="budget",
            event_frames=[60.0, None],
            window_frames=[-5.0, 40.0, None],
            budget={"gated": True, "phase0_seeds": [150], "post_hook_owns": False},
            effects=effects,
        )
    )
    assert pair_intel.handler == 0x100000 and pair_intel.a1 == pair_intel.a1_static == (97,)
    assert pair_intel.fixed_event_frames == [60.0] and pair_intel.tested_frames == [
        -5.0,
        40.0,
        60.0,
    ]
    assert not pair_intel.ends_on_clip and pair_intel.budget.phase0_seeds == (150,)
    assert [str(effect) for effect in pair_intel.effects] == ["24@b37@f56", "79@b37"]
    assert pair_intel.a1_provenance == intel.STATIC


def test_measured_a1_wins():
    pair_intel = intel.PairIntel.read(pair(2, 8, a1=[14, 15], measured=measured(46, 23.7, [15])))
    assert (
        pair_intel.a1 == (15,)
        and pair_intel.a1_static == (14, 15)
        and pair_intel.a1_provenance == intel.MEASURED
    )


def test_bind():
    species_intel = intel.SpeciesIntel(
        doc(
            [
                pair(2, 8, measured=measured(46, 23.7)),
                pair(4, 15, measured=measured(0)),
                pair(3, 6, measured=measured(120, 1.0)),
                pair(1, 12, handler=None),
            ],
            CENSUS,
        )
    )
    bindable = species_intel.bindable(4, 15)
    assert not bindable and bindable.code == intel.BIND_NEVER_ENTERED and not bindable.overridden
    bindable = species_intel.bindable(4, 15, override=True)
    assert bindable and bindable.overridden
    assert (
        species_intel.bindable(2, 8).code == intel.BIND_OK
        and not species_intel.bindable(2, 8).unverified
    )
    assert (
        species_intel.bindable(3, 6).code == intel.BIND_SHORT_DWELL
        and species_intel.bindable(3, 6).unverified
    )
    assert species_intel.bindable(1, 12).code == intel.BIND_NO_HANDLER and species_intel.bindable(
        1, 12
    )
    bindable = species_intel.bindable(0, 99)
    assert not bindable and bindable.code == intel.BIND_NO_HANDLER and "34" in bindable.reason
    assert (
        species_intel.bindable(5, 2).code == intel.BIND_UNKNOWN_PAIR
        and species_intel.bindable(5, 2).unverified
    )


def test_bind_unmeasured():
    bindable = intel.SpeciesIntel(doc([pair(4, 15)])).bindable(4, 15)
    assert (
        bindable
        and bindable.unverified
        and bindable.code == intel.BIND_UNMEASURED
        and "UNKNOWN" in bindable.reason
    )


def test_parts():
    part_intel = intel.PartIntel.read(
        {
            "present": True,
            "active_set": "0x1000",
            "sets": [
                {
                    "va": "0x1000",
                    "kind": "hurtbox",
                    "spheres": [
                        {"bone": 2, "part": 1, "hitzone_row": 1, "radius": 97.0},
                        {"bone": 3, "part": 1, "hitzone_row": 2, "radius": 90.0},
                        {
                            "bone": 6,
                            "part": 4,
                            "hitzone_row": 5,
                            "radius": 65.0,
                            "shape": "capsule",
                            "a": [35, 0, 0],
                            "b": [330, 0, 0],
                            "flags": "0x101",
                        },
                    ],
                },
                {"va": "0x2000", "kind": "hurtbox", "spheres": [{"bone": 9, "radius": 1.0}]},
                {"va": "0x3000", "kind": "volume", "spheres": [{"bone": 10, "radius": 150.0}]},
            ],
            "grid": {
                "present": True,
                "columns": list(hitzone.COLUMNS),
                "column_provenance": {"cut": "disassembly", "thunder": "inferred: bit"},
                "states": [{"va": "0x4000", "rows": [[0, 75] + [0] * 7 + [110]] * 7}],
                "note": "the grid is SHARED",
            },
        }
    )
    assert (
        len(part_intel.hurtboxes) == 2 and part_intel.capacity == 3 and part_intel.parts() == [1, 4]
    )
    assert part_intel.rows_of_part(1) == [1, 2] and part_intel.bones_of_part(1) == [2, 3]
    cap = part_intel.spheres()[2]
    assert cap.is_capsule and cap.far == (330.0, 0.0, 0.0) and cap.flags == 0x101
    assert len(part_intel.all_spheres()) == 4
    assert part_intel.states[0].value(0, "cut") == 75 and part_intel.states[0].value(0, "ko") == 110
    assert part_intel.inferred_columns() == ["thunder"] and part_intel.grid_note
    empty = intel.SpeciesIntel({"host_species": 75}).parts
    assert not empty.present and empty.spheres() == [] and not empty.has_grid


ATTACKS = {
    "present": True,
    "spawner": "0x0010",
    "join": "measured",
    "id_offsets": {"75": 0, "76": 33},
    "tables": [
        {
            "handle": "0x10",
            "records": "0x20",
            "volume_table": "0x30",
            "primary": True,
            "sets": [
                {"index": 0, "va": "0x40", "spheres": [{"bone": 35, "radius": 180.0}]},
                {
                    "index": 1,
                    "va": "0x50",
                    "rigged": False,
                    "spheres": [{"bone": 126, "shape": "capsule", "radius": 1.0, "b": [0, 0, 1]}],
                },
                {
                    "index": 2,
                    "va": "0x60",
                    "spheres": [
                        {"bone": 10, "radius": 150.0},
                        {"bone": 125, "radius": 0.0},
                        {"bone": 43, "radius": 120.0},
                    ],
                },
            ],
            "attacks": [
                {"id": 0, "power": 0, "element": "0x00", "volume": 0, "raw": "00" * 24},
                {"id": 1, "power": 30, "element": "0x21", "volume": 0, "raw": "001e" + "00" * 22},
                {"id": 6, "power": 64, "element": "0x21", "volume": 2, "raw": "0040" + "00" * 22},
                {"id": 31, "power": 30, "element": "0x01", "volume": 2, "raw": "001e" + "00" * 22},
            ],
        },
        {"handle": "0x70", "records": "0x80", "volume_table": "0x90", "rigged": False},
    ],
}


def test_attacks():
    attack_intel = intel.AttackIntel.read(ATTACKS)
    assert attack_intel.primary is attack_intel.tables[0] and [
        attack.id for attack in attack_intel.attacks
    ] == [1, 6, 31]
    assert (
        attack_intel.attack(0).is_blank
        and attack_intel.attack(99) is None
        and attack_intel.attack(6).element == 0x21
    )
    attack_set = attack_intel.set(2)
    assert (
        attack_set.capacity == 3
        and attack_set.bones == [10, 43]
        and attack_set.rigged
        and not attack_intel.set(1).rigged
    )
    assert attack_intel.capacity(7) is None
    assert attack_intel.sets_for([6, 31]) == [2] and [
        attack.id for attack in attack_intel.attacks_using(2)
    ] == [6, 31]
    assert attack_intel.sets_for([0]) == []
    assert (
        attack_intel.id_offset(81) is None
        and attack_intel.records_for([6], entity_species=81) == []
    )
    assert attack_intel.records_for([1], entity_species=76) == []
    absent = intel.AttackIntel.read({"present": False, "reason": "no setter"})
    assert absent.reason == "no setter" and absent.primary is None and absent.sets == []


def test_hitting_with():
    species_intel = intel.SpeciesIntel(
        doc(
            [pair(1, 4, attack_ids=[6, 31]), pair(3, 9, attack_ids=[1]), pair(0, 0)],
            attacks=ATTACKS,
        )
    )
    assert [
        (pair_intel.main, pair_intel.sub) for pair_intel in species_intel.pairs_hitting_with(2)
    ] == [(1, 4)]
    assert [
        (pair_intel.main, pair_intel.sub) for pair_intel in species_intel.pairs_hitting_with(0)
    ] == [(3, 9)]


def nxt(target, guards, mode=0):
    return {
        "site": "0x10",
        "kind": "enter",
        "mode": mode,
        "via": ["0x30"],
        "to": target,
        "guards": guards,
    }


CHAIN = doc(
    [
        pair(
            1,
            4,
            next=[
                nxt([[0, 3]], ["phase==3", "!collided", "budget spent"]),
                nxt([[0, 6]], ["phase==3", "collided"], 1),
            ],
        ),
        pair(0, 3, next=[nxt([[0, 1], [0, 2]], ["phase==1"])], prev=[[1, 4]]),
        pair(0, 6, next=[], prev=[[1, 4]]),
        pair(0, 1, next=[], prev=[[0, 3]]),
        pair(0, 2, next=[], prev=[[0, 3]]),
        pair(9, 9),
    ],
    chain={"hubs": [[0, 1], [0, 2]]},
)


def test_chain():
    species_intel = intel.SpeciesIntel(CHAIN)
    assert species_intel.has_chain and species_intel.hubs == [(0, 1), (0, 2)]
    pair_intel = species_intel.pair(1, 4)
    assert pair_intel.successors == [(0, 3), (0, 6)] and pair_intel.ends_itself
    next_entry = pair_intel.next[0]
    assert (
        next_entry.phase == 3
        and next_entry.via == (0x30,)
        and next_entry.raw_reason == "!collided & budget spent"
    )
    assert next_entry.reason == "!collided & run budget spent"
    assert str(next_entry) == "(0,3)  [phase==3 & !collided & run budget spent]"
    assert (
        species_intel.pair(0, 6).ends_itself is False
        and species_intel.pair(9, 9).ends_itself is None
    )
    assert [(successor.main, successor.sub) for successor in species_intel.predecessors(0, 3)] == [
        (1, 4)
    ]
    walk = [(successor.main, successor.sub) for successor in species_intel.chain_from(1, 4)]
    assert walk == [(1, 4), (0, 3), (0, 6), (0, 1), (0, 2)]
    assert [(successor.main, successor.sub) for successor in species_intel.chain_from(0, 1)] == [
        (0, 1)
    ]
    assert [(successor.main, successor.sub) for successor in species_intel.entries()] == [
        (1, 4)
    ] and species_intel.chain_from(7, 7) == []


def test_guards():
    describe = intel.describe_guard
    assert (
        describe("+0x280!=0") == "reaction pending"
        and describe("+0x280==0") == "no reaction pending"
    )
    assert (
        describe("+0x324==1002") == "playing a1 2"
        and describe("+0x324!=1017") == "not playing a1 17"
    )
    assert (
        describe("+0x414<=0") == "frame budget spent"
        and describe("!budget spent") == "run budget left"
    )
    assert describe("+0xBE==0") == "clip done" and describe("+0x637==1") == "run budget armed"
    assert describe("+0x29A==99") == "section==99" and describe("+0x6DB!=0") == "+0x6DB!=0"
    assert describe("phase==3") == "phase==3"


def test_summary(tmp_path):
    path = tmp_path / "em75.json"
    path.write_text(json.dumps(doc([pair(0, 1, event_frames=[40.0]), pair(1, 2, handler=None)])))
    species_intel = intel.SpeciesIntel.load(path)
    assert species_intel.source == str(path) and len(species_intel) == 2
    summary = intel.HostSummary.from_species_intel(species_intel)
    assert (
        summary.pairs,
        summary.handled,
        summary.timed,
        summary.free_timing,
        summary.opaque_mains,
    ) == (2, 1, 1, 1, 1)


@pytest.fixture(scope="module")
def em75(game):
    return intel.SpeciesIntel(intel.build(intel.Game(game), 75))


def test_em75_parts(em75):
    part_intel = em75.parts
    assert part_intel.active is not None and part_intel.capacity == 42
    assert part_intel.rows_of_part(6) == [5] and part_intel.rows_of_part(1) == [1, 2]
    assert part_intel.parts() == list(range(8)) and all(
        part_intel.bones_of_part(pair_intel) for pair_intel in part_intel.parts()
    )
    assert {"thunder", "ko"} <= set(
        part_intel.inferred_columns()
    ) and "cut" not in part_intel.inferred_columns()
    assert (
        part_intel.state_count == 2
        and part_intel.states[0].value(0, "cut") == 75
        and part_intel.grid_note
    )


def test_em75_charge(em75):
    attack_intel = em75.attacks
    assert attack_intel.join == "measured" and 6 in em75.pair(1, 4).attack_ids
    assert attack_intel.sets_for(em75.pair(1, 4).attack_ids) == [2]
    assert attack_intel.attack(6).power == 64 and attack_intel.set(2).capacity == 10
    assert attack_intel.set(2).bones == [2, 4, 10, 18, 34, 41, 42, 43]
    assert attack_intel.id_offsets == {75: 0, 76: 33, 88: 70}
    assert sum(not table.primary for table in attack_intel.tables) == 4
