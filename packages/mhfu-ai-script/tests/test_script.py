# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
import struct

import mhfu_ai_script as script
import pytest
from mhfu.cli import main
from mhfu.files import EM_SPECIES
from mhfu.memory import Unmapped
from mhfu.overlay import Overlay
from mhfu.testing import overlay_image
from mhfu_ai_script import BadScript, Flow, Header, Ref, Shape, Source

BASE = 0x0010_0000


def reader(*parts: str, base: int = BASE):
    """A byte reader over hex strings laid end to end; past them is unmapped."""
    blob = bytes.fromhex("".join(parts))

    def read(address: int) -> int:
        if not base <= address < base + len(blob):
            raise Unmapped(f"0x{address:08X}")
        return blob[address - base]

    return read


def names(routine: script.Routine) -> list[str]:
    return [insn.mnemonic for insn in routine.insns]


LENGTHS = [
    ("04", 1),
    ("05031b00", 4),
    ("0601000a", 4),
    ("060300010203", 5),
    ("0f0102030405", 6),
    ("8203ff", 3),
    ("ff01", 2),
    ("3900", 2),
    ("3901", 2),
    ("3902", 2),
    ("0b0007", 3),
    ("0b01", 2),
    ("0e000102", 4),
    ("1c0002", 3),
    ("1c0105", 3),
    ("1c02", 2),
    ("1c03", 2),
    ("1500", 3),
    ("15010074", 4),
    ("790001", 4),
    ("24000a", 3),
    ("2401", 2),
    ("80ff", 2),
    ("800003", 3),
    ("800108", 3),
    ("850002ff", 4),
    ("830002", 3),
    ("8301", 2),
    ("83ff", 2),
    ("6200", 2),
    ("62ff", 2),
    ("3907", 1),
]


@pytest.mark.parametrize(("hexed", "length"), LENGTHS)
def test_length(hexed, length):
    assert script.length(reader(hexed + "ee" * 8), BASE) == length


def test_unknown_opcode():
    for code in ("00", "23", "37", "95", "98", "fe"):
        with pytest.raises(BadScript, match="no case"):
            script.length(reader(code + "00"), BASE)


def test_table():
    assert len(script.OPCODES) == 130
    for code, opcode in script.OPCODES.items():
        assert opcode.code == code
        assert opcode.kind in {"flow", "condition", "action", "state", "random", "wait", "other"}
        assert opcode.marker in script.OPCODES
        if opcode.coded:
            marks = script.BLOCKS[opcode.shape]
            assert set(opcode.lengths) == {0, *marks}
            assert list(marks.values()).count("end") == 1
    assert len({opcode.name for opcode in script.OPCODES.values()}) == 130
    assert script.OPCODES[0x85].marker == 0x80
    assert {opcode.code for opcode in script.OPCODES.values() if opcode.flow is Flow.GOTO} == {
        0x04,
        0x07,
    }


def test_roles():
    opcode = script.OPCODES[0x1C]
    assert [opcode.role(slot) for slot in (0, 1, 2, 3, 4, None)] == [
        "open",
        "mid",
        "mid",
        "close",
        None,
        None,
    ]
    assert opcode.mnemonic(2) == "switch_hp.default" and opcode.mnemonic(0) == "switch_hp"
    assert script.OPCODES[0x80].mnemonic(0xFF) == "random.end"
    assert script.OPCODES[0x05].role(None) is None


def test_fetch():
    ins = script.fetch(reader("0e00ff74"), BASE)
    assert (ins.opcode.name, ins.sub, ins.args, ins.length) == (
        "if_in_section",
        0,
        {"section": 0xFF74},
        4,
    )
    assert script.fetch(reader("0603aabbcc"), BASE).args == {
        "kind": 3,
        "a": 0xAA,
        "section": 0xBBCC,
    }
    assert script.fetch(reader("0601aabbcc"), BASE).args == {"kind": 1, "a": 0xAA, "b": 0xBB}
    assert script.fetch(reader("420020"), BASE).args == {"deg": 0x20}
    assert script.fetch(reader("420080"), BASE).args == {"deg": -128}
    assert script.fetch(reader("ff00"), BASE).mnemonic == "end.base"


def test_fetch_refs():
    assert script.fetch(reader("0f0102030405"), BASE).refs == (
        Ref("stages", 2, 3),
        Ref("walk", 2, 4),
        Ref("walk", 2, 5),
    )
    assert script.fetch(reader("820304"), BASE).refs == (Ref("call", 18, 4),)
    assert script.fetch(reader("1605"), BASE).refs == (Ref("call", 9, 5),)
    assert script.fetch(reader("04"), BASE).refs == (Ref("goto", 0, 0),)


def test_if_else():
    routine = script.decode(reader("3900", "05000100", "3901", "05000200", "3902", "ff00"), BASE)
    assert routine.clean and names(routine) == [
        "if_latch",
        "enter",
        "if_latch.else",
        "enter",
        "if_latch.end",
        "end.base",
    ]
    assert [insn.depth for insn in routine.insns] == [0, 1, 0, 1, 0, 0]
    head = routine.insns[0]
    assert head.succ == (BASE + 2, BASE + 8)  # the true body and the else's body
    assert routine.insns[2].succ == (BASE + 14,)  # reaching else skips to after the end
    assert routine.insns[-1].succ == ()


def test_if_nested_same_op():
    code = ("3900", "3900", "ff00", "3902", "3901", "05000100", "3902", "ff00")
    routine = script.decode(reader(*code), BASE)
    assert routine.clean
    assert (
        routine.insns[0].succ[1] == BASE + 2 + 2 + 2 + 2 + 2
    )  # past the outer else, not the inner end
    assert [insn.depth for insn in routine.insns] == [0, 1, 2, 1, 0, 1, 0, 0]
    assert script.markers(reader(*code), BASE) == [BASE + 8, BASE + 14]


def test_if_unlike_ops_nest():
    routine = script.decode(reader("3900", "0b0000", "0b02", "ff00", "3902", "ff00"), BASE)
    assert routine.clean and [insn.depth for insn in routine.insns] == [0, 1, 1, 1, 0, 0]


def test_if_no_else():
    routine = script.decode(reader("3900", "ff00", "3902", "ff00"), BASE)
    assert routine.insns[0].succ == (BASE + 2, BASE + 6)
    assert len(routine.insns) == 4


SWITCH = ("1c0002", "1c0105", "05000100", "1c0109", "05000200", "1c02", "05000300", "1c03", "ff00")


def test_switch():
    routine = script.decode(reader(*SWITCH), BASE)
    assert routine.clean and len(routine.insns) == 9
    assert names(routine)[:2] == ["switch_hp", "switch_hp.case"]
    assert [insn.depth for insn in routine.insns] == [0, 0, 1, 0, 1, 0, 1, 0, 0]
    assert routine.insns[0].args == {"n": 2}
    assert routine.insns[1].args == {"case": 5}
    # the header reaches each case body and the default's; the default catches whatever
    # matches no case, so the end is reached only by falling through
    assert routine.insns[0].succ == (BASE + 6, BASE + 13, BASE + 19)
    assert routine.insns[2].succ == (BASE + 10,)  # a body runs into the next case's marker ...
    assert routine.insns[3].succ == (BASE + 25,)  # ... which skips to the end


def test_switch_no_default():
    routine = script.decode(
        reader("1c0002", "1c0105", "05000100", "1c0109", "05000200", "1c03", "ff00"), BASE
    )
    end = BASE + 3 + 3 + 4 + 3 + 4 + 2
    assert routine.clean and end in routine.insns[0].succ


def test_switch_section_labels():
    routine = script.decode(reader("150001", "15010074", "05000100", "1503", "ff00"), BASE)
    assert routine.clean and routine.insns[1].args == {"section": 0x74}


def test_random():
    routine = script.decode(
        reader("800002", "800110", "05000100", "800210", "05000200", "80ff", "ff00"), BASE
    )
    assert routine.clean and routine.insns[0].kind == "random"
    assert routine.insns[0].succ == (BASE + 6, BASE + 13)  # each branch's body; no fall-through
    assert [insn.depth for insn in routine.insns] == [0, 0, 1, 0, 1, 0, 0]
    assert routine.insns[1].args == {"weight": 16}


def test_random_shifted():
    routine = script.decode(
        reader("85000205", "800110", "05000100", "800210", "05000200", "80ff", "ff00"), BASE
    )
    assert routine.clean and names(routine)[:2] == ["random_shifted", "random.branch"]
    assert routine.insns[0].args == {"n": 2, "shift": 5}


def test_frontier():
    branches = [f"80{arm:02x}02" for arm in range(1, 17)]
    raw = reader("570002", "57010001", "570101a0", "5703", "800010", *branches, "80ff", "ff00")
    routine = script.decode(raw, BASE, script.FRONTIER)
    assert routine.clean
    assert [insn.args["case"] for insn in routine.insns[1:3]] == [0x0001, 0x01A0]
    assert names(routine).count("random.branch") == 16
    assert not script.decode(raw, BASE).clean


def test_range():
    routine = script.decode(
        reader("830001", "8301", "05000100", "8302", "05000200", "83ff", "ff00"), BASE
    )
    assert routine.clean and names(routine)[1] == "switch_range.bucket"
    assert routine.insns[0].succ == (BASE + 5, BASE + 11)


def test_zone():
    routine = script.decode(reader("6200", "05000100", "6202", "05000200", "62ff", "ff00"), BASE)
    assert routine.clean and routine.insns[0].succ == (BASE + 2, BASE + 8)


def test_repeat():
    routine = script.decode(reader("240003", "05000100", "2401", "ff00"), BASE)
    assert routine.clean and routine.insns[2].succ == (
        BASE + 9,
        BASE + 3,
    )  # on, and back to the body
    assert [insn.depth for insn in routine.insns] == [0, 1, 0, 0]


def test_calls_and_gotos():
    routine = script.decode(reader("8103", "820102", "1604", "0f0102030405", "07", "02"), BASE)
    assert [insn.succ for insn in routine.insns[:4]] == [
        (BASE + 2,),
        (BASE + 5,),
        (BASE + 7,),
        (BASE + 13,),
    ]
    assert routine.insns[4].succ == () and routine.clean
    assert len(routine.insns) == 5  # the byte after a goto is not code


def test_end_kinds():
    for kind in (0, 3, 5, 0xF5, 0xFB, 0xFF):
        assert script.decode(reader(f"ff{kind:02x}"), BASE).clean
    routine = script.decode(reader("ff07"), BASE)
    assert [problem.kind for problem in routine.problems] == ["end"] and not routine.insns


def test_unknown_opcode_problem():
    routine = script.decode(reader("3900", "05000100", "00", "3902", "ff00"), BASE)
    assert (
        not routine.clean and routine.unknown == 1
    )  # the scan and the path both find it: one problem
    assert routine.problems[0].pc == BASE + 6
    assert names(routine) == ["if_latch", "enter"]


def test_bad_sub_code():
    routine = script.decode(reader("3907"), BASE)
    assert [problem.kind for problem in routine.problems] == ["sub-code"] and routine.unknown == 0


def test_unclosed_block():
    routine = script.decode(reader("3900", "05000100", "ff00", "95"), BASE)
    assert [problem.kind for problem in routine.problems] == ["structure"]
    assert names(routine) == ["if_latch", "enter", "end.base"]


def test_runs_off_the_end():
    routine = script.decode(reader("05000100", "0b00"), BASE)
    assert [problem.kind for problem in routine.problems] == ["unmapped"] and len(
        routine.insns
    ) == 1
    (problem,) = routine.problems
    assert (problem.pc, problem.text) == (BASE + 4, f"0x{BASE + 6:08X}")  # where it read, and what


def test_sentinel_stops_scan():
    with pytest.raises(BadScript, match="no end"):
        script.markers(reader("3900", "95", "3902"), BASE)


def problem_of(raw, call):
    with pytest.raises(BadScript) as error:
        call(reader(*raw), BASE)
    problem = error.value.problem
    return problem.kind, problem.pc - BASE, problem.text.replace(f"{BASE:08X}", "BASE")


@pytest.mark.parametrize(
    ("raw", "call", "want"),
    [
        (("3900", "95"), script.markers, ("structure", 0, "no end for the block at 0xBASE")),
        (
            ("1c09", "0000"),
            script.fetch,
            ("sub-code", 0, "switch_hp at 0xBASE has no sub-code 0x09"),
        ),
        (
            ("ff07", "00"),
            script.fetch,
            ("end", 0, "end 0x07 at 0xBASE is no kind the game acts on"),
        ),
    ],
    ids=["no_end", "sub_code", "end_kind"],
)
def test_bad_script_problems(raw, call, want):
    assert problem_of(raw, call) == want


def test_stats():
    code = ("3900", "05000100", "3901", "05000100", "3902", "0b0001", "ff00", "0b02", "ff00")
    stats = script.Stats.from_routines([script.decode(reader(*code), BASE)])
    assert (stats.routines, stats.instructions, stats.unknown, stats.unterminated) == (1, 9, 0, 0)
    assert stats.by_kind == {"condition": 2, "action": 2, "flow": 2}  # markers are not counted
    assert stats.enters == {(0, 1): 2} and stats.conditions == {0x39: 1, 0x0B: 1}
    assert stats.by_op == {0x05: 2, 0x0B: 1, 0x39: 1, 0xFF: 2}
    assert stats.as_dict()["conditions"] == {
        "0x0B": {"name": "if_combat_mode", "count": 1},
        "0x39": {"name": "if_latch", "count": 1},
    }


def test_stats_share():
    decoded = script.decode(reader("ff00"), BASE)
    assert script.Stats.from_routines([decoded, decoded]).instructions == 1


def overlay(data: bytes) -> Overlay:
    return overlay_image("", bytes(0x40), data, load=BASE, bss=0x100, overlay_id=7)


def synthetic() -> tuple[Overlay, dict[str, int]]:
    """A header whose base routine calls, calls an empty slot, walks and goes to itself."""
    routines = {
        "base": "810081050f01020100020700",
        "call": "ff01",
        "step": "10fffe",
        "arrive": "ffff",
        "int10": "fffd",
    }
    slots = {"base": 2, "call": 2, "walk": 4, "int10": 2}  # the lists, in field order
    addresses: dict[str, int] = {}
    lists: list[int] = []
    pos = BASE + 0x80  # the data follows the 0x40 header and the 0x40 of text
    for slot_size in slots.values():
        lists.append(pos)
        pos += 4 * slot_size
    addresses["header"] = pos
    pos += 4 * 15
    code = b""
    for name, hexed in routines.items():
        addresses[name], code = pos + len(code), code + bytes.fromhex(hexed)
    addresses["array"] = pos + len(code)
    code += bytes([1, 2, 3, 0, 0, 0, 0, 0])
    words = [
        [addresses["base"], 0],
        [addresses["call"], 0],
        [addresses["step"], addresses["array"], addresses["arrive"], addresses["array"]],
        [addresses["int10"], 0],
    ]
    data = b"".join(struct.pack(f"<{len(word_list)}I", *word_list) for word_list in words)
    fields = struct.pack("<15I", *lists, *[0] * 11)
    return overlay(data + fields + code), addresses


def test_header():
    ovl, addresses = synthetic()
    header = Header.read(ovl, addresses["header"])
    assert len(header.fields) == 15 and set(header.lists) == {0, 1, 2, 3}
    assert header.lists[0] == (addresses["base"], 0)
    assert header.interrupts == {0x10: addresses["int10"]}
    assert [(str(slot), word) for slot, word in header.entries()][:3] == [
        ("base[0]", addresses["base"]),
        ("call[0]", addresses["call"]),
        ("walk[0]", addresses["step"]),
    ]
    assert header.target(Ref("call", 1, 0)) == addresses["call"]
    assert header.target(Ref("call", 1, 1)) is None and header.target(Ref("call", 1, 9)) is None
    assert header.target(Ref("call", 40, 0)) is None


def test_header_rejects_data():
    ovl, addresses = synthetic()
    with pytest.raises(BadScript, match="not a script header"):
        Header.read(ovl, addresses["base"])


def test_disassemble():
    ovl, addresses = synthetic()
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    assert set(listing.routines) == {
        addresses[key] for key in ("base", "call", "step", "arrive", "int10")
    }
    assert all(routine.clean for routine in listing.routines.values())
    assert listing.sources[addresses["step"]] == (Source(2, 0),)
    assert listing.sources[addresses["arrive"]] == (Source(2, 2),)
    assert listing.stages == (addresses["array"],)
    assert [str(slot) for slot in listing.idle] == [
        "walk[3]"
    ]  # nothing names the second array's slot
    assert [(ref.field, ref.index) for _, ref in listing.unresolved] == [(1, 5)]
    assert "walk_loop" in listing.text() and "; call -> ?" in listing.text()
    assert (
        listing.text([addresses["call"]]).splitlines()[0]
        == f"; routine 0x{addresses['call']:08X}  call[0]"
    )
    assert json.dumps(listing.to_dict())


def test_listing_as_data():
    ovl, addresses = synthetic()
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    data = listing.to_dict()
    assert set(data) == {"header", "interrupts", "routines", "stats"}
    assert data["header"] == addresses["header"] and data["interrupts"] == {
        "0x10": addresses["int10"]
    }
    assert data["stats"] == listing.stats().as_dict()
    first = data["routines"][0]
    assert [routine["entry"] for routine in data["routines"]] == sorted(listing.routines)
    assert set(first) == {"entry", "sources", "clean", "problems", "insns"}
    assert (first["entry"], first["sources"], first["clean"], first["problems"]) == (
        addresses["base"],
        ["base[0]"],
        True,
        [],
    )
    assert first["insns"][0] == {
        "pc": addresses["base"],
        "op": 0x81,
        "name": "call",
        "sub": None,
        "raw": "8100",
        "args": {"routine": 0},
        "length": 2,
        "kind": "flow",
        "depth": 0,
        "succ": [addresses["base"] + 2],
        "refs": [{"kind": "call", "field": 1, "index": 0, "target": addresses["call"]}],
    }
    assert first["insns"][1]["refs"][0]["target"] is None
    only = listing.to_dict([addresses["call"]])
    assert [routine["entry"] for routine in only["routines"]] == [addresses["call"]]
    assert only["routines"][0]["sources"] == ["call[0]"]
    assert only["stats"] == listing.stats([addresses["call"]]).as_dict()


def test_listing_text():
    ovl, addresses = synthetic()
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    base, call, step, arrive, int10, array = (
        addresses[key] for key in ("base", "call", "step", "arrive", "int10", "array")
    )
    assert listing.text() == "\n".join(
        [
            f"; routine 0x{base:08X}  base[0]",
            f"{base:08X}  81 00                 call routine=0  ; call -> {call:08X}",
            f"{base + 2:08X}  81 05                 call routine=5  ; call -> ?",
            f"{base + 4:08X}  0f 01 02 01 00 02     walk mode=1 limit=2 stages=1 step=0 arrive=2"
            f"  ; stages -> {array:08X}  ; walk -> {step:08X}  ; walk -> {arrive:08X}",
            f"{base + 10:08X}  07 00                 goto routine=0  ; goto -> {base:08X}",
            "",
            f"; routine 0x{call:08X}  call[0]",
            f"{call:08X}  ff 01                 end.return",
            "",
            f"; routine 0x{step:08X}  walk[0]",
            f"{step:08X}  10                    walk_next",
            f"{step + 1:08X}  ff fe                 end.walk_step",
            "",
            f"; routine 0x{arrive:08X}  walk[2]",
            f"{arrive:08X}  ff ff                 end.walk_loop",
            "",
            f"; routine 0x{int10:08X}  int_0x10[0]",
            f"{int10:08X}  ff fd                 end.int_0x10",
            "",
        ]
    )


def test_unclean_text():
    ovl, addresses = synthetic()
    ovl.write(addresses["call"] - 2, bytes([0x10, 0x10]))
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    base, call = addresses["base"], addresses["call"]
    lines = listing.text([base]).splitlines()
    assert lines[0] == f"; routine 0x{base:08X}  base[0]  UNCLEAN"
    assert lines[-1] == f"; overlap: runs into the routine at 0x{call:08X}"
    (problem,) = listing.to_dict()["routines"][0]["problems"]
    assert problem == {
        "kind": "overlap",
        "pc": base,
        "text": f"runs into the routine at 0x{call:08X}",
    }


def test_stats_as_data():
    ovl, addresses = synthetic()
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    assert listing.stats().as_dict() == {
        "routines": 5,
        "instructions": 9,
        "unknown": 0,
        "unterminated": 0,
        "by_kind": {"flow": 8, "state": 1},
        "by_op": {
            "0x07": {"name": "goto", "count": 1},
            "0x0F": {"name": "walk", "count": 1},
            "0x10": {"name": "walk_next", "count": 1},
            "0x81": {"name": "call", "count": 2},
            "0xFF": {"name": "end", "count": 4},
        },
        "enters": {},
        "conditions": {},
    }


def test_problem_as_data():
    ovl, addresses = synthetic()
    ovl.write(addresses["call"] - 2, bytes([0x10, 0x10]))
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    (problem,) = listing.to_dict()["routines"][0]["problems"]
    assert problem["kind"] == "overlap" and not listing.to_dict()["routines"][0]["clean"]


def test_overlap():
    ovl, addresses = synthetic()
    ovl.write(addresses["call"] - 2, bytes([0x10, 0x10]))  # base no longer ends: it runs into call
    listing = script.disassemble(ovl.u8, Header.read(ovl, addresses["header"]))
    assert [problem.kind for problem in listing.routines[addresses["base"]].problems] == ["overlap"]
    assert listing.routines[addresses["call"]].clean


def test_game(game):
    unresolved = 0
    for species in EM_SPECIES:
        listings = script.Scripts(game, species).listings()
        for header_address, listing in listings.items():
            assert listing.header.address == header_address
            stats = listing.stats()
            assert stats.routines > 15 and stats.unknown == 0 and stats.unterminated == 0, (
                species,
                header_address,
            )
            assert set(listing.header.interrupts) <= {0x02 << bit for bit in range(7)}
            unresolved += len(listing.unresolved)
    assert unresolved == 1  # em82 calls a slot that is empty


def test_game_tigrex(game):
    scripts = script.Scripts(game, 75)
    assert list(scripts.variants()) == [scripts.header_at(0)]
    listing = scripts.disassemble()
    base = listing.header.lists[0][0]
    assert listing.routines[base].insns[0].mnemonic == "if_latch"
    assert listing.header.interrupts[0x08] in listing.routines
    notice = listing.routines[listing.header.interrupts[0x20]]
    assert notice.insns[-1].mnemonic == "end.notice"


def test_game_rows(game):
    scripts = script.Scripts(game, 75)
    for row in (76, 81, 88):
        assert scripts.stats(row).unterminated == 0
    assert scripts.stats(70).unterminated == 0  # a species whose header sits in game_task


def test_game_variant(game):
    scripts = script.Scripts(game, 1)
    assert len(scripts.variants()) > 1
    with pytest.raises(ValueError, match="map type"):
        scripts.header_at(17)
    with pytest.raises(ValueError, match="not in the table"):
        scripts.header_at(0, row=100_000)
    with pytest.raises(ValueError, match="neither game_task nor em01"):
        scripts.header(0, row=0)


def test_cli(game, capsys):
    data = str(game.root)
    assert main(["script", "75", "--stats", "--data", data]) == 0
    assert "0 unknown opcodes, 0 unterminated" in capsys.readouterr().out
    scripts = script.Scripts(game, 75)
    entry = scripts.header().lists[0][0]
    assert main(["script", "em75", "--routine", hex(entry), "--json", "--data", data]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert [routine["entry"] for routine in doc["routines"]] == [entry]
    assert doc["stats"]["routines"] == 1
    assert main(["script", "75", "--routine", hex(entry), "--data", data]) == 0
    assert capsys.readouterr().out.startswith(f"; routine 0x{entry:08X}  base[0]")


def test_cli_all(game, capsys):
    assert main(["script", "--all", "--data", str(game.root)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(EM_SPECIES) and lines[0].startswith("em01  headers 7")
    assert all("unknown 0  unterminated 0" in line for line in lines)


def test_cli_needs_species(game):
    assert main(["script", "--data", str(game.root)]) == 1


def test_shapes():
    assert {opcode.shape for opcode in script.OPCODES.values()} == set(Shape)
