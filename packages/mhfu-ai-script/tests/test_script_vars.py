# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json

import mhfu_ai_script as script
import pytest
from mhfu import addresses
from mhfu.cli import main
from mhfu.files import EM_SPECIES
from mhfu.overlay import Overlay
from mhfu.testing import overlay_image, words_text
from mhfu_ai_script import brainfile, edit, ir, vars
from mhfu_ai_script.opcodes import BY_NAME
from mhfu_ai_script.vars import Kind

LOAD = 0x100000
SB, SH, SW, LBU = 0x28, 0x29, 0x2B, 0x24
OFFSET = {1: 0x4B6, 2: 0x52B, 3: 0x4B4, 4: 0x52E}


@pytest.fixture(autouse=True)
def cold_scan():
    """No test sees a scan another test (or the parent of a mutation run) kept."""
    vars._SCANNED.clear()


def program(*body: ir.Node) -> ir.Program:
    items: list[ir.Item] = [
        ir.Header("h0", ["base_l"], (0,)),
        ir.Table("base_l", ["base_0"]),
        ir.Routine("base_0", [*body, edit.insn("end", 0)]),
    ]
    return ir.Program(75, 0, items, 0, "ab" * 20)


def word(opcode: int, offset: int) -> int:
    """`opcode $zero, offset($s0)`."""
    return opcode << 26 | 16 << 21 | offset & 0xFFFF


def overlay(*words: int) -> Overlay:
    text = words_text(words)
    return overlay_image("em75.ovl", text, load=LOAD)


def kinds(survey: dict[int, vars.Var]) -> dict[int, Kind]:
    return {variable: x.kind for variable, x in survey.items()}


# ---- the table


def test_bytes_are_the_entity_fields():
    assert dict(vars.BYTE) == OFFSET
    assert addresses.ENTITY.SCRIPT_VAR_2 == 0x52B and addresses.ENTITY.SCRIPT_VAR_3 == 0x4B4


def test_every_variable_is_a_byte_or_species_code():
    assert sorted({*vars.BYTE, *vars.CODE}) == list(range(1, script.catalogue.VARS + 1))


# ---- the script


def test_var_of_names_the_variable_a_node_sets_or_tests():
    pairs = [
        (edit.insn("set_var", 4, 1), 4),
        (edit.insn("reset_var", 2), 2),
        (edit.if_("if_var", 7, 1, then=[]), 7),
        (edit.if_("if_var3_zero", then=[]), 3),
        (edit.insn("set_var", 0, 1), None),
        (edit.insn("wait", 3), None),
    ]
    assert [vars.var_of(node.opcode, node.args) for node, _ in pairs] == [
        variable for _, variable in pairs
    ]


def test_uses_count_the_nodes_that_name_a_variable():
    ir_program = program(
        edit.insn("set_var", 4, 1),
        edit.if_("if_var", 4, 1, then=[edit.insn("reset_var", 4)], else_=[edit.insn("wait", 1)]),
        edit.if_("if_var3_zero", then=[edit.insn("set_var", 6, 2)]),
    )
    survey = vars.survey(ir_program)
    assert {variable: x.uses for variable, x in survey.items() if x.uses} == {3: 1, 4: 3, 6: 1}


def test_a_script_with_no_variable_has_two_free_bytes():
    survey = vars.survey(program(edit.insn("wait", 1)), overlay(0))
    assert kinds(survey) == {
        1: Kind.ENGINE,
        2: Kind.FREE,
        3: Kind.ENGINE,
        4: Kind.FREE,
        **dict.fromkeys(range(5, 10), Kind.CODE),
    }
    assert vars.free(survey) == [2, 4]


def test_a_variable_the_script_names_is_the_scripts():
    survey = vars.survey(program(edit.insn("set_var", 4, 1)), overlay(0))
    assert survey[4].kind is Kind.SCRIPT and vars.free(survey) == [2]


def test_the_engine_owns_a_variable_whatever_the_script_does():
    survey = vars.survey(program(edit.insn("set_var", 1, 1)), overlay(0))
    assert survey[1].kind is Kind.ENGINE and survey[1].uses == 1 and survey[1].why


def test_clear_counters_is_a_reset_not_a_use():
    survey = vars.survey(
        program(edit.insn("clear_counters"), edit.insn("clear_counters")), overlay(0)
    )
    assert survey[2].kind is Kind.FREE and survey[2].uses == 0
    assert any("(2 in this script)" in line for line in survey[2].why)
    assert not any("this script" in line for line in vars.survey(program(), overlay(0))[2].why)


def test_species_code_has_no_byte():
    survey = vars.survey(program(edit.insn("set_var", 5, 1)))
    assert (
        survey[5].kind is Kind.CODE and survey[5].uses == 1 and "vtable +0x94" in survey[5].why[0]
    )


def test_reasons_lead_with_what_the_script_does():
    survey = vars.survey(
        program(edit.insn("set_var", 4, 1), edit.insn("set_var", 4, 2)), overlay(0)
    )
    assert survey[4].reasons == ("2 script nodes name it",)
    assert (
        survey[2].reasons[0] == "no script node names it" and survey[2].reasons[1:] == survey[2].why
    )
    one = vars.survey(program(edit.insn("set_var", 1, 1)), overlay(0))
    assert one[1].reasons[0] == "1 script node names it"


def test_every_variable_is_in_the_survey():
    assert list(vars.survey(program())) == list(range(1, 10))


# ---- the species overlay


@pytest.mark.parametrize(
    ("words", "hit"),
    [
        ([word(SB, 0x52B)], True),
        ([word(SH, 0x52B)], True),
        ([word(SW, 0x52B)], True),
        ([word(SH, 0x52A)], False),
        ([word(SW, 0x528)], False),
        ([word(SB, 0x52C)], False),
        ([word(LBU, 0x52B)], False),
    ],
)
def test_a_store_at_the_byte_counts(words, hit):
    assert vars.scan(overlay(*words)).stores.get(2, 0) == hit


def test_the_scan_counts_each_variable():
    ovl = overlay(word(SB, 0x4B6), word(SB, 0x4B6), word(SB, 0x4B4), word(SB, 0x52E))
    assert vars.scan(ovl).stores == {1: 2, 3: 1, 4: 1}


def jal(target: int) -> int:
    return 3 << 26 | target >> 2 & 0x3FFFFFF


def test_the_scan_counts_calls_of_a_helper():
    ovl = overlay(
        jal(addresses.GAUGE_A_LATCH),
        jal(addresses.GAUGE_A_LATCH),
        jal(addresses.SET_SCRIPT_VAR_1),
        jal(addresses.MONSTER_STEP),
    )
    assert vars.scan(ovl).calls == {addresses.GAUGE_A_LATCH: 2, addresses.SET_SCRIPT_VAR_1: 1}


def test_a_species_store_makes_a_variable_the_species():
    survey = vars.survey(program(), overlay(word(SB, 0x52B)))
    assert survey[2].kind is Kind.SPECIES and "1 store in the species overlay" in survey[2].why[-1]
    assert vars.free(survey) == [4]


def test_a_species_that_calls_the_gauge_latch_owns_variable_2():
    survey = vars.survey(
        program(), overlay(jal(addresses.GAUGE_A_LATCH), jal(addresses.GAUGE_A_LATCH))
    )
    assert survey[2].kind is Kind.SPECIES and vars.free(survey) == [4]
    assert survey[2].why[-1].startswith("2 calls to GAUGE_A_LATCH in the species overlay")


def test_a_call_of_the_var_1_helper_leaves_it_the_engines():
    survey = vars.survey(program(), overlay(jal(addresses.SET_SCRIPT_VAR_1)))
    assert survey[1].kind is Kind.ENGINE and "1 call to SET_SCRIPT_VAR_1" in survey[1].why[-1]
    assert survey[2].kind is Kind.FREE


def test_the_species_outranks_the_script_and_the_engine_the_species():
    survey = vars.survey(
        program(edit.insn("set_var", 4, 1)), overlay(word(SB, 0x52E), word(SB, 0x4B6))
    )
    assert survey[4].kind is Kind.SPECIES and survey[4].uses == 1
    assert survey[1].kind is Kind.ENGINE and "1 store" in survey[1].why[-1]


def test_without_an_overlay_the_species_is_not_known():
    survey = vars.survey(program())
    assert survey[2].kind is Kind.FREE and survey[2].why[-1] == "the species overlay is not scanned"
    assert all("not scanned" not in line for line in survey[1].why)


def test_the_scan_is_kept_per_overlay_content():
    first = vars.scan(overlay(word(SB, 0x52B)))
    assert vars.scan(overlay(word(SB, 0x52B))) is first
    assert first.stores == {2: 1} and vars.scan(overlay(word(SB, 0x52E))).stores == {4: 1}


# ---- with the game


def test_em75(game):
    scripts = script.Scripts(game, 75)
    survey = vars.survey(script.lift.lift(scripts), scripts.ovl)
    assert kinds(survey) == {
        1: Kind.ENGINE,
        2: Kind.FREE,
        3: Kind.ENGINE,
        4: Kind.SCRIPT,
        **dict.fromkeys(range(5, 10), Kind.CODE),
    }
    assert vars.free(survey) == [2]
    found = vars.scan(scripts.ovl)
    assert found.stores.get(1, 0) > 0 and found.stores.get(3, 0) > 0
    assert 2 not in found.stores and 4 not in found.stores
    assert found.calls == {addresses.SET_SCRIPT_VAR_1: 2}
    assert survey[4].uses > 0 and survey[2].uses == 0


def test_em01_owns_variable_2(game):
    scripts = script.Scripts(game, 1)
    survey = vars.survey(script.lift.lift(scripts), scripts.ovl)
    assert survey[2].kind is Kind.SPECIES and vars.free(survey) == []
    assert vars.scan(scripts.ovl).calls[addresses.GAUGE_A_LATCH] > 0


SPECIES_OWN_2 = (1, 15, 20, 54, 59, 82)
SCRIPT_NAMES_4 = (1, 15, 17, 20, 21, 40, 54, 59, 75, 82)


def test_variable_2_is_free_unless_the_species_calls_the_gauge_latch(game):
    for species in EM_SPECIES:
        scripts = script.Scripts(game, species)
        survey = vars.survey(script.lift.lift(scripts), scripts.ovl)
        assert (survey[2].kind is Kind.SPECIES) == (species in SPECIES_OWN_2), species
        assert (survey[4].kind is Kind.SCRIPT) == (species in SCRIPT_NAMES_4), species
        assert survey[1].kind is survey[3].kind is Kind.ENGINE, species


def test_cli_vars(game, capsys):
    assert main(["script", "75", "--vars", "--data", str(game.root)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:3] for line in lines] == [
        ["var", str(variable), kind]
        for variable, kind in enumerate("engine free engine script".split() + ["code"] * 5, 1)
    ]
    assert "MONSTER_STEP" in lines[0] and "CLEAR_COUNTERS" in lines[1]
    assert main(["script", "75", "--vars", "--json", "--data", str(game.root)]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["kind"] for row in rows][:4] == ["engine", "free", "engine", "script"]
    assert all(set(row) == {"var", "kind", "uses", "why"} for row in rows)


def test_cli_vars_of_a_brain_file(game, tmp_path, capsys):
    doc = brainfile.save(brainfile.new(75), tmp_path / "em75.toml")
    argv = ["script", "75", "--doc", str(doc), "--vars", "--data", str(game.root)]
    assert main(argv) == 0
    assert capsys.readouterr().out.splitlines()[1].split()[:3] == ["var", "2", "free"]


def test_the_ops_with_a_var_operand():
    named = {"set_var", "reset_var", "if_var", "if_var3_zero"}
    seen = {
        name
        for name, opcode in BY_NAME.items()
        if any(
            operand.fmt is script.catalogue.Fmt.VAR
            for operand in script.catalogue.entry(opcode).operands
        )
    }
    assert seen | {"if_var3_zero"} == named
