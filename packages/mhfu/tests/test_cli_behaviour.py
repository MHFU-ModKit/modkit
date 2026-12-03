# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu import addresses, files
from mhfu.cli import main
from mhfu.em import census as em_census
from mhfu.em import events, intel
from mhfu.em.chain import Chain
from mhfu.em.moveset import Moveset, Walker, known
from mhfu.files import Extracted
from mhfu.overlay import TEXT
from mhfu.testing import LOAD, em_files, overlay_image, run_command, write_game
from modkit_testing import mips as asm

PROLOGUE = asm.addiu("sp", "sp", -0x10)
EPILOGUE = asm.addiu("sp", "sp", 0x10)
STATE = addresses.ENTITY.MAIN_STATE
SUB = addresses.ENTITY.SUB_STATE


def switch(at, name, operand, case_words, register="v0"):
    """A function switching on `register` (set by `operand`) through its jump table, one case
    per entry of `case_words`: (words, targets), the table named `table:<name>`."""
    table = at[f"table:{name}"]
    head = [
        PROLOGUE,
        operand,
        asm.sltiu("at", register, len(case_words)),
        0,  # the bound branch, to the default
        asm.NOP,
        asm.lui("t0", asm.hi(table)),
        asm.addiu("t0", "t0", asm.lo(table)),
        asm.sll("v1", register, 2),
        asm.addu("v1", "v1", "t0"),
        asm.lw("v1", 0, "v1"),
        asm.jr("v1"),
        asm.NOP,
        asm.RET,  # the default
        EPILOGUE,
    ]
    head[3] = asm.beq("at", "zero", at[name] + 4 * 12, at[name] + 4 * 3)
    words, targets = list(head), []
    for case in case_words:
        targets.append(at[name] + 4 * len(words))
        words += [*case, asm.RET, EPILOGUE]
    return words, targets


def function(*body):
    return [PROLOGUE, *body, asm.RET, EPILOGUE]


class Layout:
    """Code and jump tables of named functions; two passes, so one may call a later one."""

    def __init__(self, builders):
        self.at = defaultdict(int)
        self.tables = {}
        for _ in range(2):
            address = LOAD + TEXT
            code = {}
            for name, build in builders.items():
                self.at[name] = address
                made = build(self.at)
                words, targets = made if isinstance(made, tuple) else (made, None)
                code[name] = words
                if targets is not None:
                    self.tables[name] = targets
                address += 4 * len(words)
            self.text = [word for words in code.values() for word in words]
            table_at = address
            for name, targets in self.tables.items():
                self.at[f"table:{name}"] = table_at
                table_at += 4 * len(targets)
        self.data = b"".join(struct.pack(f"<{len(row)}I", *row) for row in self.tables.values())

    def overlay(self, name="em75.ovl"):
        text = struct.pack(f"<{len(self.text)}I", *self.text)
        return overlay_image(name, text, self.data)


def moveset_layout():
    """Pairs: (0,0) plays clip 10 until it ends; (0,1) seeds a budget, plays 11 and sets (1,0);
    (0,2) enters (1,1) through a helper and ENTER_ACTION; (1,0) sets (0,0) once its clip
    reached a frame; (1,1) enters an id read from the entity; (1,2) has no handler."""

    def dispatcher(label, handlers):
        return lambda at: switch(
            at,
            label,
            asm.lbu("v0", SUB, "a0"),
            [[asm.jal(at[handler]), asm.NOP] if handler else [asm.NOP] for handler in handlers],
        )

    def act_set(main, sub, clip):
        return lambda at: function(
            asm.li("a1", clip),
            asm.jal(addresses.ACTION_EXECUTOR),
            asm.NOP,
            asm.li("a1", main),
            asm.li("a2", sub),
            asm.jal(addresses.ACT_SET),
            asm.NOP,
        )

    def translator(main, subs):
        return lambda at: switch(
            at,
            f"translate{main}",
            asm.NOP,
            [
                [
                    asm.li("a1", target_main),
                    asm.li("a2", target_sub),
                    asm.jal(addresses.ACT_SET),
                    asm.NOP,
                ]
                for target_main, target_sub in subs
            ],
            register="a2",
        )

    return Layout(
        {
            "tick": lambda at: switch(
                at,
                "tick",
                asm.lbu("v0", STATE, "a0"),
                [[asm.jal(at["main0"]), asm.NOP], [asm.jal(at["main1"]), asm.NOP]],
            ),
            "main0": dispatcher("main0", ["h00", "h01", "h02"]),
            "main1": dispatcher("main1", ["h10", "h11", None]),
            "h00": lambda at: function(
                asm.lhu("v0", addresses.ENTITY.CLIP_FLAGS, "a0"),
                asm.li("a1", 10),
                asm.jal(addresses.ACTION_EXECUTOR),
                asm.NOP,
            ),
            "h01": lambda at: function(
                asm.sb("zero", addresses.ENTITY.PHASE, "a0"),
                asm.li("v0", 90),
                asm.sw("v0", addresses.ENTITY.ACTION_BUDGET, "a0"),
                asm.beq("zero", "zero", at["h01"] + 4 * 7, at["h01"] + 4 * 4),
                asm.NOP,
                asm.NOP,  # never run: the branch skips it
                asm.lw("v1", addresses.ENTITY.ACTION_BUDGET, "a0"),
                *act_set(1, 0, 11)(at)[1:-2],
            ),
            "h02": lambda at: function(asm.jal(at["helper"]), asm.NOP),
            "helper": lambda at: function(
                asm.li("a1", 1), asm.li("a2", 1), asm.jal(addresses.ENTER_ACTION), asm.NOP
            ),
            "h10": lambda at: function(
                asm.li("a1", 3),
                asm.jal(addresses.CLIP_CURSOR_REACHED),
                asm.NOP,
                asm.beq("v0", "zero", at["h10"] + 4 * 10, at["h10"] + 4 * 4),
                asm.NOP,
                asm.li("a1", 0),
                asm.li("a2", 0),
                asm.jal(addresses.ACT_SET),
                asm.NOP,
            ),
            "h11": lambda at: function(
                asm.lw("v1", addresses.ENTITY.ACTION_BUDGET, "a0"),
                asm.lbu("a2", 0x10, "a0"),
                asm.li("a1", 1),
                asm.jal(addresses.ENTER_ACTION),
                asm.NOP,
            ),
            "enter": lambda at: switch(
                at,
                "enter",
                asm.NOP,
                [[asm.jal(at["translate0"]), asm.NOP], [asm.jal(at["translate1"]), asm.NOP]],
                register="a1",
            ),
            "translate0": translator(0, [(0, 1), (0, 2)]),
            "translate1": translator(1, [(1, 0), (1, 1)]),
            "brain": lambda at: function(
                asm.li("a1", 1), asm.li("a2", 0), asm.jal(addresses.ENTER_ACTION), asm.NOP
            ),
        }
    )


@pytest.fixture(scope="module")
def layout():
    return moveset_layout()


@pytest.fixture
def data(tmp_path, layout):
    return write_game(tmp_path, em_files(layout.overlay(), [75]))


def test_moveset(capsys, data, layout):
    code, out, _ = run_command(capsys, "moveset", "75", "--data", data)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "em75.ovl: action tick 0x00100040"
    at = layout.at
    assert f"main 0: 0x{at['main0']:08X}  3 subs" in lines
    assert f"main 1: 0x{at['main1']:08X}  3 subs" in lines
    assert any(line.startswith(f"  (0,  0)  0x{at['h00']:08X}  anim 10") for line in lines)
    assert any(line.startswith("  (0,  1)") and "anim 11" in line for line in lines)
    assert any(line.startswith("  (0,  2)") and "anim -" in line for line in lines)
    assert any(line.startswith("  (1,  2)  inline at 0x") for line in lines)
    only = run_command(capsys, "moveset", "75", "--main", "1", "--data", data)[1]
    assert "main 0:" not in only and "(0," not in only and "(1,  1)" in only


def test_moveset_without_a_tick(capsys, tmp_path):
    bare = Layout({"nothing": lambda at: function(asm.NOP)}).overlay()
    code, out, _ = run_command(
        capsys, "moveset", "75", "--data", write_game(tmp_path, em_files(bare, [75]))
    )
    assert (code, out) == (1, "em75.ovl: no switch on the main state\n")


@pytest.mark.parametrize("command", ["moveset", "phases", "chain"])
def test_species_without_an_overlay(command, capsys, data):
    assert main([command, "3", "--data", data]) == 1
    assert "no big-monster overlay for species 3" in capsys.readouterr().err


def test_phases(capsys, data):
    out = run_command(capsys, "phases", "75", "--data", data)[1]
    rows = {
        line.split()[0] + line.split()[1]: line for line in out.splitlines() if "reached" in line
    }
    assert "clip " in rows["(0,0)"] and "clip 1  budget 0" in rows["(0,0)"]
    assert "budget" in rows["(0,1)"] and "budget 1" in rows["(0,1)"]
    assert "cursor " in rows["(1,0)"] and "reached ?" in rows["(1,0)"]
    assert out.splitlines()[-1].strip() == "2 budget, 1 clip, 1 unknown, 1 cursor"
    only = run_command(capsys, "phases", "75", "--main", "1", "--data", data)[1]
    assert "(0," not in only and only.splitlines()[-1].strip() == "1 cursor, 1 budget"


def test_phases_budget_names_who_owns_it(capsys, data, layout):
    out = run_command(capsys, "phases", "75", "--budget", "--data", data)[1]
    owners = [line.split("  ", 3)[-1] for line in out.splitlines()]
    assert owners == [
        f"0x{layout.at['h01']:08X}  phase 0 seeds [90]",
        f"0x{layout.at['h11']:08X}  a post-hook owns it",
    ]


def test_chain_summary(capsys, data, layout):
    out = run_command(capsys, "chain", "75", "--data", data)[1].splitlines()
    assert (
        out[0]
        == f"em75.ovl: 5 pairs with a handler, 4 hand off; enter-action 0x{layout.at['enter']:08X}"
    )
    assert out[1:] == [
        "  (0,  1) -> (1,0)",
        "  (0,  2) -> (1,1)",
        "  (1,  0) -> (0,0)",
        "  (1,  1) -> -  +1 computed",
    ]


def test_chain_one_pair(capsys, data):
    out = run_command(capsys, "chain", "75", "1", "0", "--data", data)[1].splitlines()
    assert out[0].startswith("(1,0) handler 0x")
    assert out[1].startswith("    act_set(0,0,None) -> (0,0)  [cursor reached ?]  @0x")
    out = run_command(capsys, "chain", "75", "0", "2", "--data", data)[1].splitlines()
    assert out[1].startswith("    enter(1,1,None) -> (1,1) via 0x")


def test_chain_computed_edge_and_missing_pair(capsys, data):
    assert (
        "enter(1,None,None) -> (computed)"
        in run_command(capsys, "chain", "75", "1", "1", "--data", data)[1]
    )
    code, out, _ = run_command(capsys, "chain", "75", "1", "2", "--data", data)
    assert (code, out) == (1, "(1,2) has no handler\n")


def test_chain_pair_needs_two_numbers(capsys, data):
    assert main(["chain", "75", "1", "--data", data]) == 1
    assert "a pair is MAIN SUB" in capsys.readouterr().err


def test_chain_brain_and_enter_table(capsys, data, layout):
    out = (
        run_command(capsys, "chain", "75", "--brain", "--data", data)[1]
        .rstrip()
        .replace("\n    ", "\n    ")
        .split("\n0x")
    )
    out = [out[0]] + ["0x" + part for part in out[1:]]
    assert out == [
        f"0x{layout.at[name]:08X}: 1 edge(s)\n    enter(1,{sub},None) -> (1,{sub})  @0x{site:08X}"
        for name, sub, site in (
            ("helper", 1, layout.at["helper"] + 12),
            ("brain", 0, layout.at["brain"] + 12),
        )
    ]
    out = run_command(capsys, "chain", "75", "--enter", "--data", data)[1].splitlines()
    assert out == [
        "  enter(0,  0) -> (0, 1)",
        "  enter(0,  1) -> (0, 2)",
        "  enter(1,  0) -> (1, 0)",
        "  enter(1,  1) -> (1, 1)",
    ]


def test_chain_as_another_species(layout):
    moves = Moveset(layout.overlay())
    assert Chain(moves).species == 75 and Chain(moves, 81).cells[addresses.ENTITY.SPECIES] == 81
    assert Chain(moves).predecessors() == {
        (1, 0): [(0, 1)],
        (1, 1): [(0, 2)],
        (0, 0): [(1, 0)],
    }


# --- the species document of the same overlay ---


def hexa(address):
    return f"0x{address:08X}"


@pytest.fixture
def species_game(tmp_path, layout, monkeypatch):
    """The layout as species 75 with a one-function game_task and no entity vtable."""
    task_text = struct.pack("<2I", PROLOGUE, asm.RET)
    task = overlay_image("game_task.ovl", task_text, load=addresses.EFFECT_SPAWN - TEXT)
    root = write_game(tmp_path, em_files(layout.overlay(), [75]) | {files.GAME_TASK: task})
    monkeypatch.setattr(intel.Game, "engine", SimpleNamespace(owners={}))
    return intel.Game(Extracted(Path(root)))


@pytest.fixture
def species_doc(species_game):
    return intel.build(species_game, 75)


def pair_rows(doc):
    return {(row["main"], row["sub"]): row for row in doc["pairs"]}


def test_build_header(species_doc, layout):
    at = layout.at
    assert species_doc["schema"] == intel.SCHEMA and species_doc["host_species"] == 75
    assert species_doc["generated_by"] == "mhfu intel"
    assert species_doc["generated_at"].endswith("Z") and len(species_doc["generated_at"]) == 20
    overlay = species_doc["overlay"]
    assert (
        overlay["name"] == "em75.ovl" and overlay["file"] == f"file_{files.em_overlay(75):05d}.bin"
    )
    assert overlay["load"] == hexa(LOAD) and overlay["text"] == [
        hexa(at["tick"]),
        overlay["text"][1],
    ]
    assert len(overlay["sha1"]) == 40 and overlay["effect_id_bias"] == 0
    assert overlay["region"] == f"MHFU {addresses.REGION.upper()} ({addresses.GAME_ID})"
    assert species_doc["action_tick"] == hexa(at["tick"])
    assert species_doc["static"] == {
        "present": True,
        "source": "overlay disassembly",
        "tools": ["mhfu.em.moveset", "mhfu.em.phases", "mhfu.em.effects"],
        "note": species_doc["static"]["note"],
        "effect_call_depth": intel.EFFECT_CALL_DEPTH,
        "effect_sites": 0,
        "effect_sites_computed": 0,
    }
    assert species_doc["unattributed_effects"] == []


def test_build_main_states(species_doc, layout):
    at = layout.at
    assert species_doc["main_states"] == [
        {
            "main": number,
            "dispatcher": hexa(at[f"main{number}"]),
            "sub_states": 3,
            "enumerated": True,
            "first_sub": 0,
            "note": "",
        }
        for number in (0, 1)
    ]


def test_build_handled_pairs(species_doc, layout):
    at = layout.at
    rows = pair_rows(species_doc)
    assert list(rows) == [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]
    clip = rows[0, 0]
    assert clip["handler"] == hexa(at["h00"]) and clip["a1"] == [10] and not clip["a1_computed"]
    assert (clip["ends_on"], clip["clip_done_reads"], clip["budget_reads"]) == ("clip", 1, 0)
    assert clip["budget"] == {"gated": False, "phase0_seeds": [], "post_hook_owns": None}
    assert clip["next"] == [] and clip["prev"] == [[1, 0]] and clip["measured"] is None
    assert (clip["event_frames"], clip["window_frames"], clip["windows"]) == ([], [], 0)
    assert (clip["effects"], clip["attack_ids"], clip["attack_sites"]) == ([], [], 0)
    assert clip["attack_sites_computed"] == 0
    seeded = rows[0, 1]
    assert seeded["a1"] == [11] and seeded["ends_on"] == "budget" and seeded["budget_reads"] == 1
    assert seeded["budget"] == {"gated": True, "phase0_seeds": [90], "post_hook_owns": False}
    assert seeded["prev"] == []
    cursor = rows[1, 0]
    assert cursor["ends_on"] == "cursor" and cursor["event_frames"] == [None]
    assert cursor["prev"] == [[0, 1]] and cursor["a1"] == []
    owned = rows[1, 1]
    assert owned["budget"] == {"gated": True, "phase0_seeds": [], "post_hook_owns": True}
    assert rows[0, 2]["ends_on"] == "unknown" and rows[0, 2]["budget"]["post_hook_owns"] is None


def test_build_hand_offs(species_doc, layout):
    at = layout.at
    rows = pair_rows(species_doc)
    (act_set,) = rows[0, 1]["next"]
    assert act_set == {
        "site": hexa(at["h01"] + 0x34),
        "kind": "act_set",
        "main": 1,
        "id": 0,
        "mode": None,
        "via": [],
        "guards": [],
        "to": [[1, 0]],
        "computed": False,
        "alts": [],
    }
    (enter,) = rows[0, 2]["next"]
    assert enter["kind"] == "enter" and enter["to"] == [[1, 1]] and enter["id"] == 1
    assert enter["via"] == [hexa(at["helper"])] and enter["site"] == hexa(at["helper"] + 0xC)
    assert rows[1, 0]["next"][0]["guards"] == ["cursor reached ?"]
    (computed,) = rows[1, 1]["next"]
    assert computed["computed"] is True and computed["id"] is None and computed["to"] == []


def test_build_inline_pair(species_doc):
    inline = pair_rows(species_doc)[1, 2]
    assert inline["handler"] is None and "runs inline" in inline["note"]
    assert inline["provenance"] == {
        "handler": intel.STATIC,
        "entered": intel.ABSENT,
        "dwell_ticks": intel.ABSENT,
        "move_per_tick": intel.ABSENT,
    }
    assert "next" not in inline and inline["measured"] is None


def test_build_provenance(species_doc):
    handled_provenance = pair_rows(species_doc)[0, 0]["provenance"]
    static_keys = "handler a1 ends_on event_frames window_frames effects budget next prev".split()
    assert handled_provenance == {
        **dict.fromkeys(static_keys, intel.STATIC),
        **dict.fromkeys(("entered", "dwell_ticks", "move_per_tick"), intel.ABSENT),
    }


def test_build_chain(species_doc, layout):
    at = layout.at
    chain = species_doc["chain"]
    assert chain["source"] == "mhfu.em.chain" and chain["enter_action"] == hexa(at["enter"])
    assert chain["species_byte"] == 75 and chain["hubs"] == []
    assert set(chain["brain"]) == {hexa(at["helper"]), hexa(at["brain"])}
    assert [edge["to"] for edge in chain["brain"][hexa(at["brain"])]] == [[[1, 0]]]
    assert chain["translators"] == {
        "0": {"0": [[0, 1]], "1": [[0, 2]]},
        "1": {"0": [[1, 0]], "1": [[1, 1]]},
    }


def test_build_blocks_without_data(species_doc):
    assert species_doc["parts"]["present"] is True and species_doc["parts"]["sets"] == []
    assert species_doc["parts"]["grid"]["present"] is False
    assert species_doc["attacks"]["present"] is False and species_doc["attacks"]["spawner"] is None
    assert species_doc["events"] == {"present": False, "function": None, "entries": []}
    assert species_doc["census"]["present"] is False


def test_build_summary(species_doc):
    lines = intel.summarise(species_doc).splitlines()
    assert lines[:5] == [
        "em75.ovl  species 75  6 pair(s), 5 with a handler",
        "  ends on: budget=2, clip=1, cursor=1, unknown=1",
        "  hands off: 4 pair(s), 3 to a resolved pair; hubs -",
        "  0 pair(s) carry effects (0 site(s) unattributed in 0 function(s))",
        "  2 budget-gated, 1 of them ownable by a slot-32 post-hook",
    ]
    assert lines[5].startswith(
        "  parts: 0 hurtbox set(s), 0 sphere(s); grid ABSENT (species 75 has no"
    )
    assert lines[6].startswith("  attacks: ABSENT (this overlay never calls the table setter")
    assert lines[7] == "  census: ABSENT (no census supplied)"


def test_build_hubs(species_game):
    chain = Chain(Moveset(species_game.game.species_overlay(75)))
    assert intel.hubs(chain, least=1) == [[0, 0], [1, 0], [1, 1]]
    assert intel.hubs(chain, least=2) == []
    assert intel.hubs(chain) == []


def test_build_census(species_game, tmp_path):
    log = tmp_path / "framework.log"
    log.write_text(
        "[state] main=0 sub=0 (a1=10) t=1 d=1\n[state] main=0 sub=1 (a1=11) t=4 d=2\n"
        "[state] main=9 sub=9 (a1=3) t=9 d=3\n[state] main=0 sub=0 (a1=10) t=12 d=4\n"
    )
    tally, _ = em_census.load(log)
    doc = intel.build(species_game, 75, intel.Measured(tally, log, since=7), "ignored")
    block = doc["census"]
    assert block["present"] is True and block["log"] == str(log) and block["since"] == 7
    assert block["log_bytes"] == log.stat().st_size and block["log_mtime"] == int(
        log.stat().st_mtime
    )
    assert (block["transitions"], block["forced_skipped"], block["observed_pairs"]) == (4, 0, 3)
    assert "reason" not in block and block["attributed_by"].startswith("--census-species")
    rows = pair_rows(doc)
    assert rows[0, 0]["measured"]["entered"] == 1 and rows[0, 0]["measured"]["a1"] == [10]
    assert rows[0, 2]["measured"]["entered"] == 0 and rows[1, 2]["measured"]["entered"] == 0
    assert rows[9, 9]["handler"] is None and "not in the overlay" in rows[9, 9]["note"]
    assert rows[9, 9]["provenance"] == dict.fromkeys(
        ("entered", "dwell_ticks", "move_per_tick", "measured_a1"), intel.MEASURED
    )
    assert rows[0, 0]["provenance"] == {
        **dict.fromkeys(
            "handler a1 ends_on event_frames window_frames effects budget next prev".split(),
            intel.STATIC,
        ),
        **dict.fromkeys(("entered", "dwell_ticks", "move_per_tick", "measured_a1"), intel.MEASURED),
    }
    assert "measured_a1" not in rows[0, 2]["provenance"]
    assert intel.summarise(doc).splitlines()[-1] == (
        "  census: 4 transitions (0 forced, skipped), 3 pair(s) observed"
    )


def test_build_census_reason(species_game):
    assert intel.build(species_game, 75, reason="because")["census"]["reason"] == "because"


def test_build_events_fn(species_game, layout, monkeypatch):
    slots = [0] * (events.SLOT + 1)
    slots[events.SLOT] = layout.at["h00"]
    owner = SimpleNamespace(vtable=SimpleNamespace(slots=slots))
    monkeypatch.setattr(intel.Game, "engine", SimpleNamespace(owners={75: owner}))
    assert intel.build(species_game, 75)["events"] == {
        "present": False,
        "function": hexa(layout.at["h00"]),
        "entries": [],
    }
    monkeypatch.setattr(intel.Game, "engine", SimpleNamespace(owners={76: owner}))
    assert intel.build(species_game, 75)["events"]["function"] is None


# --- the walker through a jump table ---

EXECUTOR = addresses.ACTION_EXECUTOR


def plays(clip):
    return [asm.li("a1", clip), asm.jal(EXECUTOR), asm.NOP]


def played(walker, entry, **kwargs):
    """(guards, clip) of every executor call the walk from `entry` reaches, in a stable order."""
    sites = walker.run(entry, **kwargs)
    return sorted((site.guards, site.args[0]) for site in sites)


def walker_over(layout, **kwargs):
    code = Moveset(layout.overlay()).code
    return Walker(code, {EXECUTOR: "anim"}, **kwargs)


def test_unknown_switch(layout):
    walker = walker_over(layout)
    assert played(walker, layout.at["main0"]) == [
        (("sub_state==0",), 10),
        (("sub_state==1",), 11),
    ]
    assert played(walker_over(layout, guards=False), layout.at["main0"]) == [((), 10), ((), 11)]


def test_known_index(layout):
    walker = walker_over(layout)
    for sub, clip in ((0, 10), (1, 11)):
        sites = walker.run(layout.at["main0"], facts=known({addresses.ENTITY.SUB_STATE: sub}))
        assert [(site.guards, site.args[0]) for site in sites] == [((), clip)]
    outside = walker.run(layout.at["main0"], facts=known({addresses.ENTITY.SUB_STATE: 3}))
    assert outside == []  # past the table, the bound check leaves for the default


def test_shared_label():
    def build(at):
        words, targets = switch(
            at,
            "shared",
            asm.lbu("v0", SUB, "a0"),
            [plays(20), plays(21), plays(99), plays(23)],
        )
        targets[2] = targets[1]  # values 1 and 2 reach the same code
        return words, targets

    walker = walker_over(Layout({"shared": build}))
    at = Layout({"shared": build}).at["shared"]
    assert played(walker, at) == [
        (("sub_state in {1, 2}",), 21),
        (("sub_state==0",), 20),
        (("sub_state==3",), 23),
    ]
    only = walker.run(at, facts=known({SUB: 2}))
    assert [(site.guards, site.args[0]) for site in only] == [((), 21)]


def test_unnamed_switch():
    def build(at):
        return switch(at, "bare", asm.NOP, [plays(30), plays(31)], register="a1")

    layout = Layout({"bare": build})
    assert played(walker_over(layout), layout.at["bare"]) == [((), 30), ((), 31)]
