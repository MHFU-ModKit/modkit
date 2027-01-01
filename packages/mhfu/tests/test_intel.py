# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct

import pytest
from mhfu import addresses, files, hitbox, hitzone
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
    assert intel.census(None, "")["reason"] == "no census supplied"
    assert absent["source"] == "mhfu.em.census" and absent["how"].startswith("deploy the")
    assert "UNKNOWN" in absent["consequence"] and absent["note"].startswith("the ONLY source")
    log = tmp_path / "framework.log"
    log.write_text("[state] main=0 sub=1 (a1=5) t=1 d=1\n[state] main=0 sub=2 (a1=6) t=4 d=2\n")
    census, _ = em_census.load(log)
    assert census is not None
    block = intel.census(intel.Measured(census, log, since=12), "ignored")
    assert block["present"] and block["transitions"] == 2 and block["observed_pairs"] == 1
    assert block["log"] == str(log) and block["since"] == 12 and block["forced_skipped"] == 0
    assert block["log_bytes"] == log.stat().st_size and block["log_mtime"] == int(
        log.stat().st_mtime
    )
    assert block["source"] == "mhfu.em.census" and "reason" not in block
    assert block["attributed_by"].startswith("--census-species")
    assert intel.Measured(census, log).since == 0


def test_game(game):
    task = game.overlay(files.GAME_TASK)
    tigrex = game.species_overlay(75)
    tigrex_code = Code(tigrex, tigrex.text)
    parts = intel.parts(task, tigrex, 75, "game_task")
    assert parts["active_set"] in {set_entry["va"] for set_entry in parts["sets"]}
    assert parts["grid"]["present"] and len(parts["grid"]["columns"]) == 10
    hits = intel.attacks(
        hitbox.tables(tigrex), tigrex_code, 75, intel.Credit.from_code(tigrex_code)
    )
    assert hits["present"] and hits["join"] == "measured"
    assert sum(table["primary"] for table in hits["tables"]) == 1
    rathian = intel.hits(intel.Game(game), 1)["attacks"]
    assert rathian["present"] and rathian["join"] == "consistent"


def test_build(game, tmp_path):
    doc = intel.build(intel.Game(game), 33)
    hits = intel.hits(intel.Game(game), 33)
    for part in (hits, doc):  # only a full build credits the sites to handlers
        del part["attacks"]["attack_sites_uncredited"]
    assert hits == {key: doc[key] for key in ("schema", "host_species", "parts", "attacks")}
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
    assert capsys.readouterr().out.count("  consistent") == 2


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


# the readers, field by field

EFFECT_DOC = {"id": 7, "bone": 3, "frame": 12, "site": "0x20", "via": "framed", "fn": "0x30"}


def test_effect_read():
    assert intel.EffectRecipe.read(EFFECT_DOC) == intel.EffectRecipe(7, 3, 12, 0x20, "framed", 0x30)
    assert intel.EffectRecipe.read({"id": "7"}) == intel.EffectRecipe(7, None, None, None, "", None)
    assert str(intel.EffectRecipe(7)) == "7@b?" and str(intel.EffectRecipe(7, 0)) == "7@b0"


def test_budget_read():
    assert intel.Budget.read({"gated": 1, "phase0_seeds": ["5", 6], "post_hook_owns": True}) == (
        intel.Budget(True, (5, 6), True)
    )
    assert intel.Budget.read(None) == intel.Budget.read({}) == intel.Budget()


def test_handoff_read():
    handoff = intel.Handoff.read(
        {
            "to": [[1, 2], ["3", 4]],
            "guards": ["phase==2", "x"],
            "mode": 1,
            "site": "0x10",
            "via": ["0x30", None, ""],
            "alts": [["a", "b"], ["c"]],
        }
    )
    assert handoff == intel.Handoff(
        ((1, 2), (3, 4)), ("phase==2", "x"), 1, 0x10, (0x30,), (("a", "b"), ("c",))
    )
    assert intel.Handoff.read({}) == intel.Handoff(())
    assert str(intel.Handoff(((1, 2), (3, 4)), ("phase==2", "x"))) == "(1,2)/(3,4)  [phase==2 & x]"
    assert str(intel.Handoff(())) == "(computed)"
    assert intel.Handoff((), ("phase==2",)).phase == 2
    assert intel.Handoff((), ("phase==x",)).phase is None
    assert intel.Handoff((), ("phase==10", "phase==2")).phase == 10
    assert (
        intel.Handoff((), ("x",)).phase is None and intel.Handoff((), ("phase!=3",)).phase is None
    )


PAIR_FULL = {
    "main": "3",
    "sub": "9",
    "handler": "0x100",
    "a1": [14, 15],
    "a1_computed": True,
    "ends_on": "budget",
    "event_frames": [1, None, 2.5],
    "window_frames": [-1, None],
    "windows": 2,
    "budget": {"gated": True, "phase0_seeds": [4], "post_hook_owns": False},
    "effects": [EFFECT_DOC],
    "attack_ids": ["6", 7],
    "attack_sites": 3,
    "attack_sites_computed": 4,
    "next": [{"to": [[0, 1]], "guards": ["g"]}],
    "prev": [[5, 6]],
    "note": "inline note",
    "measured": {
        "entered": 8,
        "dwell_ticks": 4.5,
        "a1": [15],
        "note": "census note",
        "move_per_tick": 1.5,
        "move_samples": 6,
    },
    "provenance": {"a1": "static"},
}


def test_pair_read():
    pair_intel = intel.PairIntel.read(PAIR_FULL)
    assert pair_intel == intel.PairIntel(
        3,
        9,
        8,
        4.5,
        (15,),
        "census note",
        0x100,
        (14, 15),
        True,
        "budget",
        (1.0, None, 2.5),
        (-1.0, None),
        2,
        intel.Budget(True, (4,), False),
        (intel.EffectRecipe(7, 3, 12, 0x20, "framed", 0x30),),
        (6, 7),
        3,
        4,
        (intel.Handoff(((0, 1),), ("g",)),),
        ((5, 6),),
        "inline note",
        (15,),
        1.5,
        6,
        {"a1": "static"},
    )


def test_pair_defaults():
    assert intel.PairIntel.read({"main": 1, "sub": 2}) == intel.PairIntel(1, 2)
    only_static = intel.PairIntel.read(
        {"main": 1, "sub": 2, "note": "n", "measured": {"entered": 0}}
    )
    assert only_static.note == "n" and only_static.entered == 0 and only_static.a1_measured == ()
    assert intel.PairIntel.read({"main": 1, "sub": 2, "measured": {"entered": 1}}).note == ""
    assert intel.PairIntel.read({"main": 1, "sub": 2, "measured": {"move_samples": 2}}).entered == 0
    assert intel.PairIntel(1, 2, handler=0x20).__str__().startswith("(1,2)  0x00000020")
    assert str(intel.PairIntel(1, 2, a1=(4, 5), ends_on="clip", event_frames=(3.0, None))) == (
        "(1,2)  inline  a1=4,5  ends:clip  f@3  entered=?"
    )
    assert str(intel.PairIntel(1, 2, entered=0, effects=(intel.EffectRecipe(7, 3),))) == (
        "(1,2)  inline  fx 7@b3  entered=0"
    )


def test_pair_frames():
    pair_intel = intel.PairIntel(
        1, 2, event_frames=(5.0, None, 5.0), window_frames=(7.0, 5.0, None)
    )
    assert pair_intel.fixed_event_frames == [5.0, 5.0]
    assert pair_intel.fixed_window_frames == [5.0, 7.0] and pair_intel.tested_frames == [5.0, 7.0]
    assert intel.PairIntel(1, 2, ends_on="clip+cursor").ends_on_clip
    assert not intel.PairIntel(1, 2, ends_on="cursor").ends_on_clip
    assert intel.PairIntel(1, 2, a1_static=(1,)).a1_provenance == intel.STATIC
    assert intel.PairIntel(1, 2).a1_provenance == intel.ABSENT
    assert intel.PairIntel(1, 2, next=()).successors == []


SPHERE_DOC = {
    "bone": "5",
    "part": 2,
    "hitzone_row": 3,
    "radius": 4,
    "shape": "capsule",
    "a": [1, 2, 3],
    "b": [4, 5, 6],
    "flags": "0x11",
}
SPHERE = intel.HitSphere(5, 2, 3, 4.0, "capsule", (1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 0x11)


def test_sphere_read():
    assert intel.HitSphere.read(SPHERE_DOC) == SPHERE
    assert intel.HitSphere.read({"bone": 9}) == intel.HitSphere(9, 0, 0, 0.0)
    assert not SPHERE.is_marker and intel.HitSphere(0x7E, 0, 0, 1.0).is_marker
    assert not intel.HitSphere(5, 0, 0, 1.0).is_capsule and SPHERE.is_capsule


def test_hitbox_set_read():
    hitbox_set = intel.HitboxSet.read(
        {
            "va": "0x40",
            "kind": "hurtbox",
            "spheres": [SPHERE_DOC, {"bone": 1, "part": 7}],
            "species": ["75"],
        }
    )
    assert hitbox_set == intel.HitboxSet(
        0x40, "hurtbox", (SPHERE, intel.HitSphere(1, 7, 0, 0.0)), (75,)
    )
    assert hitbox_set.parts == [2, 7] and hitbox_set.bones == [1, 5]
    assert intel.HitboxSet.read({}) == intel.HitboxSet(0, "")


def test_part_read_full():
    grid = {
        "present": True,
        "columns": ["a", "b"],
        "column_provenance": {"a": "inferred: x"},
        "species_row": "0x500",
        "state_table": "0x600",
        "states": [{"va": "0x700", "rows": [[1, 2], [3, 4]]}],
        "note": "shared",
    }
    part_intel = intel.PartIntel.read(
        {
            "present": True,
            "sets": [{"va": "0x40", "kind": "hurtbox"}],
            "grid": grid,
            "unclassified_runs": 3,
            "active_set": "0x40",
            "sphere_table_field": "0x800",
        }
    )
    assert part_intel == intel.PartIntel(
        True,
        (intel.HitboxSet(0x40, "hurtbox"),),
        (intel.GridState(0x700, ((1, 2), (3, 4))),),
        ("a", "b"),
        {"a": "inferred: x"},
        0x500,
        0x600,
        "",
        "shared",
        3,
        0x40,
        0x800,
    )
    assert (
        part_intel.state_count == 1
        and part_intel.has_grid
        and part_intel.inferred_columns() == ["a"]
    )
    assert part_intel.capacity == 0 and part_intel.active is part_intel.sets[0]


def test_part_read_sparse():
    sparse = intel.PartIntel.read({"present": True, "grid": {"reason": "no table"}})
    assert sparse == intel.PartIntel(present=True, grid_reason="no table")
    assert intel.PartIntel.read({"present": True}) == intel.PartIntel(present=True)
    present = intel.PartIntel.read({"present": True, "grid": {"present": True, "reason": "stale"}})
    assert present.grid_reason == ""
    bare_state = intel.PartIntel.read({"present": True, "grid": {"states": [{}]}})
    assert bare_state.states == (intel.GridState(0, ()),)
    assert intel.PartIntel.read(None) == intel.PartIntel(grid_reason="no parts block")
    assert intel.PartIntel.read({"reason": "why"}).grid_reason == "why"
    assert intel.PartIntel.read({"present": False, "reason": "why"}).present is False


def test_part_active_set():
    hurt = intel.HitboxSet(0x40, "hurtbox", (SPHERE,))
    other = intel.HitboxSet(0x80, "hurtbox", (intel.HitSphere(1, 7, 4, 1.0),))
    volume = intel.HitboxSet(0xC0, "volume", (intel.HitSphere(2, 9, 6, 1.0),))
    plain = intel.PartIntel(True, (hurt, other, volume))
    assert plain.hurtboxes == [hurt, other] and plain.active is None and plain.capacity is None
    assert plain.spheres() == plain.all_spheres() == [*hurt.spheres, *other.spheres]
    assert (
        plain.parts() == [2, 7] and plain.bones_of_part(7) == [1] and plain.rows_of_part(7) == [4]
    )
    named = intel.PartIntel(True, (hurt, other, volume), active_set_va=0x80)
    assert named.spheres() == list(other.spheres) and named.capacity == 1
    assert named.parts() == [7] and named.bones_of_part(2) == [] and named.rows_of_part(2) == []
    assert intel.GridState(0, ((1, 2),)).value(0, "cut") == 2


ATTACK_SET_DOC = {"index": 3, "va": "0x50", "spheres": [{"bone": 9}, {"bone": 0x7E}]}
ATTACK_RECORD_DOC = {
    "id": "6",
    "va": "0x60",
    "power": 64,
    "element": "0x21",
    "volume": 2,
    "kind": 1,
    "flags": "0x04",
    "angle": 90,
    "tag": "0x07",
    "status": 12,
    "amount": 13,
    "active": 15,
    "stun": 14,
    "raw": "00ff10",
}


def test_attack_set_read():
    attack_set = intel.AttackSet.read(ATTACK_SET_DOC)
    assert attack_set == intel.AttackSet(
        3, 0x50, (intel.HitSphere(9, 0, 0, 0.0), intel.HitSphere(0x7E, 0, 0, 0.0)), True
    )
    only_markers = intel.AttackSet.read({"spheres": [{"bone": 0x7E}]})
    assert only_markers == intel.AttackSet(0, 0, (intel.HitSphere(0x7E, 0, 0, 0.0),), False)
    assert intel.AttackSet.read({"rigged": False, "spheres": [{"bone": 9}]}).rigged is False
    assert intel.AttackSet.read({}) == intel.AttackSet(0, 0, (), False)


def test_attack_set_text():
    attack_set = intel.AttackSet(
        0,
        0,
        (intel.HitSphere(5, 0, 0, 90.0), intel.HitSphere(6, 0, 0, 1.5, "capsule", (1.4, 0.0, 2.6))),
    )
    assert attack_set.describe() == "bone5 r=90, bone6/cap r=1.5 @(1, 0, 3)"
    assert attack_set.capacity == 2 and attack_set.bones == [5, 6]


def test_attack_record_read():
    record = intel.AttackRecord.read(ATTACK_RECORD_DOC)
    assert record == intel.AttackRecord(
        6, 0x60, 64, 0x21, 2, 1, 4, 90, 7, 12, 13, 15, 14, bytes.fromhex("00ff10")
    )
    assert intel.AttackRecord.read({"id": 1}) == intel.AttackRecord(1, 0, 0, 0, 0)
    assert intel.AttackRecord.read({"id": 1, "raw": ""}).raw == b""
    assert not record.is_blank and intel.AttackRecord(1, 0, 0, 0, 0, raw=bytes(3)).is_blank
    assert record.describe() == "power 64, element 0x21, set 2"


def test_attack_table_read():
    table = intel.AttackTable.read(
        {
            "handle": "0x10",
            "records": "0x20",
            "volume_table": "0x30",
            "primary": True,
            "rigged": False,
            "sets": [ATTACK_SET_DOC],
            "attacks": [ATTACK_RECORD_DOC, {"id": 7, "volume": 3, "raw": "01"}],
        }
    )
    assert table.handle_va == 0x10 and table.records_va == 0x20 and table.volume_table_va == 0x30
    assert table.primary and not table.rigged
    assert table.set(3) is table.sets[0] and table.set(0) is None
    assert table.attack(7) is table.attacks[1] and table.attack(0) is None
    assert table.volume_for(7) is table.sets[0] and table.volume_for(6) is None
    assert table.volume_for(99) is None
    assert table.attacks_using(2) == [table.attacks[0]] and table.attacks_using(3) == [
        table.attacks[1]
    ]
    blank = intel.AttackTable.read({})
    assert blank == intel.AttackTable(0, 0, None, False, True)


def test_attack_intel_read():
    attack_intel = intel.AttackIntel.read(
        {
            "present": True,
            "spawner": "0x70",
            "join": "measured",
            "join_provenance": "traced",
            "id_offsets": {"75": 0, "76": "33"},
            "field_provenance": {"power": "known"},
            "tables": [{"handle": "0x10", "primary": False}, {"handle": "0x20", "primary": True}],
            "attack_sites": 4,
            "attack_sites_uncredited": 2,
            "note": "n",
        }
    )
    assert attack_intel == intel.AttackIntel(
        True,
        "",
        0x70,
        "measured",
        "traced",
        {75: 0, 76: 33},
        {"power": "known"},
        (intel.AttackTable(0x10, 0, None), intel.AttackTable(0x20, 0, None, True)),
        4,
        2,
        "n",
    )
    assert attack_intel.primary is attack_intel.tables[1]
    assert intel.AttackIntel.read({"present": True}) == intel.AttackIntel(present=True)
    absent = intel.AttackIntel.read({"reason": "none", "spawner": "0x70"})
    assert absent == intel.AttackIntel(reason="none", spawner=0x70)
    assert intel.AttackIntel.read(None).reason == "no attacks block"
    assert intel.AttackIntel.read({"present": False}).reason == "no attacks block"


def test_attack_intel_without_a_primary():
    first, second = intel.AttackTable(1, 0, None), intel.AttackTable(2, 0, None)
    assert intel.AttackIntel(tables=(first, second)).primary is first
    assert intel.AttackIntel().primary is None and intel.AttackIntel().attacks == []
    assert intel.AttackIntel().set(0) is None and intel.AttackIntel().attack(0) is None
    assert intel.AttackIntel().attacks_using(0) == [] and intel.AttackIntel().capacity(0) is None


def test_attack_offset():
    attack_intel = intel.AttackIntel.read(ATTACKS)
    assert attack_intel.id_offset(76) == 33 and attack_intel.id_offset(75) == 0
    assert [record.id for record in attack_intel.records_for([6, 31, 0, 99])] == [6, 31]
    assert attack_intel.records_for([6], entity_species=75) == attack_intel.records_for([6])
    assert attack_intel.records_for([6], entity_species=88) == []
    assert attack_intel.sets_for([1, 6]) == [0, 2]
    assert attack_intel.capacity(2) == 3 and attack_intel.capacity(1) == 1


SPECIES_DOC = {
    "host_species": 33,
    "pairs": [pair(1, 2), pair(0, 5)],
    "census": {"present": True, "reason": "r", "transitions": 7},
    "static": {"present": True},
    "main_states": [
        {"main": 0, "sub_states": 3, "enumerated": True},
        {"main": 1, "sub_states": None, "enumerated": False},
    ],
    "unattributed_effects": [{"fn": "0x10"}],
    "overlay": {"name": "em33.ovl"},
    "chain": {"hubs": [[0, 1]]},
    "events": {},
}


def test_species_read():
    species_intel = intel.SpeciesIntel(SPECIES_DOC, "em33.json")
    assert species_intel.source == "em33.json" and species_intel.host_species == 33
    assert [(found.main, found.sub) for found in species_intel] == [(0, 5), (1, 2)]
    assert species_intel.has_census and species_intel.has_static and species_intel.has_events
    assert species_intel.census_reason == "r" and species_intel.census_transitions == 7
    assert species_intel.main_states == SPECIES_DOC["main_states"]
    assert species_intel.enumerated_mains == {0}
    assert species_intel.unattributed_effects == [{"fn": "0x10"}]
    assert species_intel.overlay == {"name": "em33.ovl"} and species_intel.chain == {
        "hubs": [[0, 1]]
    }
    assert species_intel.doc is SPECIES_DOC and species_intel.events == {}


def test_species_defaults():
    species_intel = intel.SpeciesIntel({})
    assert (
        species_intel.host_species == -1 and species_intel.source == "" and len(species_intel) == 0
    )
    assert not species_intel.has_census and not species_intel.has_static
    assert species_intel.census_reason == "" and species_intel.census_transitions == 0
    assert species_intel.main_states == [] and species_intel.enumerated_mains == set()
    assert species_intel.unattributed_effects == [] and species_intel.overlay == {}
    assert (
        species_intel.chain == {} and not species_intel.has_events and not species_intel.has_chain
    )
    nulls = intel.SpeciesIntel(
        {"census": None, "static": None, "main_states": None, "overlay": None}
    )
    assert nulls.census_transitions == 0 and nulls.main_states == [] and nulls.overlay == {}


def test_species_load_reads_utf8(tmp_path):
    path = tmp_path / "em33.json"
    path.write_text(
        json.dumps({"host_species": 33, "census": {"reason": "caf\u00e9"}}), encoding="utf-8"
    )
    assert intel.SpeciesIntel.load(str(path)).census_reason == "caf\u00e9"


def bind_species(**census):
    pairs = [
        pair(2, 8, measured=measured(46, 23.7)),
        pair(4, 15, measured=measured(0)),
        pair(3, 6, measured=measured(120, 3.0)),
        pair(7, 7, measured=measured(5, 1.25)),
        pair(1, 12, handler=None),
        pair(6, 6),
    ]
    return intel.SpeciesIntel(doc(pairs, census or CENSUS))


def test_bind_results():
    species_intel = bind_species()
    ok = species_intel.bindable(2, 8)
    assert ok.ok is True and not ok.unverified and not ok.overridden
    assert ok.reason == "the engine entered (2,8) 46 time(s) and held it 23.7 tick(s)."
    assert species_intel.bindable(3, 6).code == intel.BIND_OK  # exactly the minimum dwell
    short = species_intel.bindable(7, 7)
    assert short.ok is True and short.unverified and short.code == intel.BIND_SHORT_DWELL
    assert (
        short.reason
        == "(7,7) holds for only 1.2 ticks (0.6 s at 2 Hz) even when the ENGINE picks it."
    )
    never = species_intel.bindable(4, 15)
    assert never.ok is False and never.code == intel.BIND_NEVER_ENTERED and not never.unverified
    assert never.reason.startswith("the census says the engine enters (4,15) ZERO times.")
    assert never.reason.endswith("411 of 411 did.")
    forced = species_intel.bindable(4, 15, override=True)
    assert forced.ok is True and forced.overridden and forced.reason == never.reason
    assert not species_intel.bindable(4, 15, True).unverified


def test_bind_without_evidence():
    species_intel = bind_species()
    inline = species_intel.bindable(1, 12)
    assert inline.ok is True and inline.unverified and inline.code == intel.BIND_NO_HANDLER
    assert inline.reason == (
        "the dispatcher's case for (1,12) runs inline and calls no handler, so "
        "nothing offline can say what it does."
    )
    unknown = species_intel.bindable(9, 9)
    assert unknown.ok is True and unknown.unverified and unknown.code == intel.BIND_UNKNOWN_PAIR
    assert unknown.reason == (
        "nothing is known about (9,9): it is neither in the overlay's jump "
        "tables nor in the census."
    )
    unmeasured = species_intel.bindable(6, 6)
    assert (
        unmeasured.ok is True and unmeasured.unverified and unmeasured.code == intel.BIND_UNMEASURED
    )
    assert unmeasured.reason == (
        "no census covers (6,6), so whether the engine ever enters it is UNKNOWN \u2014 not zero."
    )


def test_bind_missing_sub():
    species_intel = bind_species()
    missing = species_intel.bindable(0, 99)
    assert missing.ok is False and missing.code == intel.BIND_NO_HANDLER and not missing.unverified
    assert missing.reason == (
        "main 0 dispatches 34 sub_state(s) and 99 is not one of them \u2014 "
        "act_set would land on nothing."
    )
    assert species_intel.bindable(5, 1).ok is True  # a main with no jump table is not enumerable
    no_static = intel.SpeciesIntel(doc([], static={"present": False}))
    assert no_static.bindable(0, 99).code == intel.BIND_UNKNOWN_PAIR


def test_bind_names_the_census_reason():
    species_intel = intel.SpeciesIntel(doc([pair(6, 6)]))
    assert species_intel.bindable(6, 6).reason.endswith("UNKNOWN \u2014 not zero. no [state] lines")
    quiet = intel.SpeciesIntel(doc([pair(6, 6)], census={"present": False}))
    assert quiet.bindable(6, 6).reason.endswith("UNKNOWN \u2014 not zero.")


def summary_doc(**over):
    handled_pair = pair(
        0,
        1,
        ends_on="budget",
        budget={"gated": True, "phase0_seeds": [], "post_hook_owns": True},
        effects=[EFFECT_DOC],
        attack_ids=[1],
        next=[{"to": [[0, 2]]}],
    )
    pairs = [
        handled_pair,
        pair(0, 2, ends_on="clip", next=[{"to": []}], effects=[]),
        pair(0, 3, ends_on="clip", next=[]),
        pair(1, 1, handler=None),
    ]
    fields = dict(
        census={"present": True, "transitions": 40, "forced_skipped": 3, "observed_pairs": 5},
        overlay={"name": "em75.ovl"},
        chain={"hubs": [[0, 1], [1, 2]]},
        unattributed_effects=[{"sites": [1, 2, 3]}, {"sites": [4]}],
        parts={
            "sets": [
                {"kind": "hurtbox", "count": 4},
                {"kind": "volume", "count": 9},
                {"kind": "hurtbox", "count": 2},
            ],
            "grid": {"present": True, "states": [{}, {}]},
        },
        attacks={
            "present": True,
            "spawner": "0x0010",
            "join": "measured",
            "tables": [
                {"primary": False, "n_records": 1, "n_sets": 1},
                {"primary": True, "n_records": 33, "n_sets": 7},
            ],
        },
    )
    return doc(pairs, **(fields | over))


def test_summarise_full():
    assert intel.summarise(summary_doc()).splitlines() == [
        "em75.ovl  species 75  4 pair(s), 3 with a handler",
        "  ends on: budget=1, clip=2",
        "  hands off: 2 pair(s), 1 to a resolved pair; hubs (0,1) (1,2)",
        "  1 pair(s) carry effects (4 site(s) unattributed in 2 function(s))",
        "  1 budget-gated, 1 of them ownable by a slot-32 post-hook",
        "  parts: 2 hurtbox set(s), 6 sphere(s); grid 2 state(s)",
        "  attacks: 2 table(s); moveset 33 records / 7 set(s); spawner 0x0010 (measured), 1 pair(s)"
        " name an attack",
        "  census: 40 transitions (3 forced, skipped), 5 pair(s) observed",
    ]


def test_summarise_gaps():
    gaps = summary_doc(
        chain={"hubs": []},
        parts={"sets": [], "grid": {"present": False, "reason": "no table"}},
        attacks={"present": False, "reason": "no setter"},
        census={"present": False, "reason": "no log"},
        events={
            "entries": [
                {"entry": 1, "gates": [], "attacks": [[5, 10.0], [6, 12.0]]},
                {"entry": 2, "gates": [["reached", 3.0]], "attacks": []},
            ]
        },
    )
    lines = intel.summarise(gaps).splitlines()
    assert "hubs -" in lines[2]
    assert lines[5] == "  parts: 0 hurtbox set(s), 0 sphere(s); grid ABSENT (no table)"
    assert lines[6] == "  attacks: ABSENT (no setter)"
    assert lines[7] == (
        "  animation events: 2 entry(ies), 1 spawning 2 attack(s), keyed by the playing entry"
    )
    assert lines[8] == "  census: ABSENT (no log)"


def test_summarise_no_primary():
    only = summary_doc(
        attacks={"present": True, "spawner": None, "join": "no_spawner", "tables": []}
    )
    assert "attacks: 0 table(s); moveset - records / - set(s); spawner - (no_spawner), 1 pair" in (
        intel.summarise(only)
    )


@pytest.mark.parametrize(
    ("guard", "text"),
    [
        ("budget spent", "run budget spent"),
        ("!budget spent", "run budget left"),
        ("+0x637!=0", "run budget armed"),
        ("+0x637==1", "run budget armed"),
        ("+0x637==0", "run budget unarmed"),
        ("+0x637!=1", "run budget unarmed"),
        ("+0x637==2", "run budget armed==2"),
        ("+0xBC!=0", "clip playing"),
        ("+0xBC==0", "clip ended"),
        ("+0xBE!=0", "clip busy"),
        ("+0xbe!=1", "clip done"),
        ("+0x280>3", "reaction pending>3"),
        ("+0x280<=-2", "reaction pending<=-2"),
        ("+0x414<=0", "frame budget spent"),
        ("+0x414>0", "frame budget left"),
        ("+0x414<0", "frame budget<0"),
        ("+0x414<=1", "frame budget<=1"),
        ("+0x414==0", "frame budget==0"),
        ("+0x324==1000", "playing a1 0"),
        ("+0x324==1199", "playing a1 199"),
        ("+0x324!=1005", "not playing a1 5"),
        ("+0x324==1200", "+0x324==1200"),
        ("+0x324==999", "+0x324==999"),
        ("+0x324<1005", "+0x324<1005"),
        ("+0x1E8==75", "species==75"),
        ("+0x1D7==1", "phase3==1"),
        ("+0x29A==99", "section==99"),
        ("+0x6DB!=0", "+0x6DB!=0"),
        ("cursor reached 3", "cursor reached 3"),
        ("phase==3", "phase==3"),
    ],
)
def test_guard_text(guard, text):
    assert intel.describe_guard(guard) == text


def code_of(*words):
    blob = struct.pack(f"<{len(words)}I", *words)
    return Code(Image(blob, BASE), range(BASE, BASE + 4 * len(words)))


def test_credit_effect_order():
    credit = intel.Credit.from_code(
        code_of(
            *function_words(
                asm.li("t0", 6),
                asm.jal(addresses.EFFECT_SPAWN),
                asm.li("a1", 44),
                asm.lbu("t0", 0x24, "a0"),
                asm.jal(addresses.EFFECT_SPAWN),
                asm.li("a1", 44),
                asm.li("t0", 0),
                asm.jal(addresses.EFFECT_SPAWN),
                asm.li("a1", 44),
                asm.li("t0", 8),
                asm.jal(addresses.EFFECT_SPAWN),
                asm.li("a1", 9),
            )
        )
    )
    effects = credit.effects_of(word_address(0))
    assert [(found["id"], found["bone"]) for found in effects] == [
        (9, 8),
        (44, None),
        (44, 0),
        (44, 6),
    ]
    assert credit.unattributed() == []
    assert intel.Credit.from_code(credit.code).unattributed()[0]["sites"][0].keys() == {
        "id",
        "bone",
        "frame",
        "site",
        "via",
    }


def test_credit_attack_sites():
    credit = intel.Credit.from_code(
        code_of(
            *function_words(
                *(word for index in (0, 1, 2) for word in (asm.jal(SPAWN), asm.li("a2", index))),
                asm.lbu("a2", 0x10, "a0"),
                asm.jal(SPAWN),
                asm.NOP,
            )
        )
    )
    assert credit.attacks_of(word_address(0)) == ([0, 1, 2], 4, 1)
    assert len(credit.attacks_credited) == 4
    assert credit.attacks_of(word_address(30)) == ([], 0, 0)


def test_unattributed_fn():
    credit = intel.Credit.from_code(
        code_of(*function_words(asm.jal(addresses.EFFECT_SPAWN), asm.li("a1", 40)))
    )
    (group,) = credit.unattributed()
    assert group["fn"] == intel.hex32(word_address(0))
    assert all("fn" not in site for site in group["sites"])
    assert intel.effect(credit.effects[0])["fn"] == intel.hex32(word_address(0))


@pytest.mark.parametrize(
    ("value", "address"),
    [(None, None), ("", None), ("0x1C", 0x1C), ("28", 28), (28, 28), ("0X10", 16), (0, 0)],
)
def test_address_field(value, address):
    assert intel._address(value) == address


def test_summary_of_a_host():
    species_intel = intel.SpeciesIntel(
        doc(
            [
                pair(0, 1, event_frames=[40.0], budget={"gated": True}, effects=[EFFECT_DOC]),
                pair(1, 2, handler=None),
                pair(1, 3, budget={"gated": True}),
            ]
        )
    )
    assert intel.HostSummary.from_species_intel(species_intel) == intel.HostSummary(
        species=75, pairs=3, handled=2, timed=1, budget=2, effects=1, opaque_mains=1
    )


def test_species_id_offset():
    table = {**ATTACKS["tables"][0]}
    table["attacks"] = [*table["attacks"], {"id": 34, "power": 9, "volume": 2, "raw": "01"}]
    attack_intel = intel.AttackIntel.read({**ATTACKS, "tables": [table]})
    assert [record.id for record in attack_intel.records_for([1], entity_species=76)] == [34]
    assert attack_intel.sets_for([1], entity_species=76) == [2]
    assert attack_intel.sets_for([1]) == [0]
    species_intel = intel.SpeciesIntel(
        doc(
            [pair(1, 4, attack_ids=[1]), pair(3, 9, attack_ids=[2])],
            attacks={**ATTACKS, "tables": [table]},
        )
    )
    assert [found.main for found in species_intel.pairs_hitting_with(2, entity_species=76)] == [1]
    assert [found.main for found in species_intel.pairs_hitting_with(2)] == []
    assert [found.main for found in species_intel.pairs_hitting_with(0)] == [1]


def test_chain_from():
    def chained(*links, hubs=()):
        pairs = [pair(0, number, next=[{"to": list(target)}]) for number, target in links]
        return intel.SpeciesIntel(doc(pairs, chain={"hubs": [list(hub) for hub in hubs]}))

    def walk(species_intel, start=(0, 1), **kwargs):
        return [(found.main, found.sub) for found in species_intel.chain_from(*start, **kwargs)]

    line = chained((1, [[0, 2]]), (2, [[0, 3]]), (3, [[0, 4]]), (4, []))
    assert walk(line) == [(0, 1), (0, 2), (0, 3), (0, 4)]
    assert walk(line, depth=0) == [(0, 1)]
    assert walk(line, depth=2) == [(0, 1), (0, 2), (0, 3)]
    assert walk(chained((1, [[0, 2]]), (2, [[0, 3]]), (3, []), hubs=[(0, 2)])) == [
        (0, 1),
        (0, 2),
    ]
    assert walk(chained((1, [[0, 2]]), (2, [[0, 3]]), (3, []), hubs=[(0, 1)])) == [
        (0, 1),
        (0, 2),
        (0, 3),
    ]
    cycle = chained((1, [[0, 2]]), (2, [[0, 1]]))
    assert walk(cycle) == [(0, 1), (0, 2)]
    missing = chained((1, [[0, 9], [0, 2], [0, 2]]), (2, []))
    assert walk(missing) == [(0, 1), (0, 2)]
    both = chained((1, [[0, 2], [0, 3]]), (2, []), (3, []))
    assert walk(both) == [(0, 1), (0, 2), (0, 3)]
