# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import csv
import io
import struct
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu.memory import Image
from mhfu.mips import Code
from mhfu.overlay import Overlay
from mhfu.testing import overlay_image
from mhfu_port import p3moveset
from mhfu_port.cli import main
from mhfu_port.cli.p3moveset import COLUMNS
from mhfu_port.p3moveset import SPECIES, Attack, Moveset, Stance
from mhp_formats import p3rd
from modkit_testing import mips as asm

LOAD = 0x0010_0000
TEXT = LOAD + 0x40
Item = int | str | Callable[[dict[str, int], int], int]
"""A word, a label, or a word that needs the labels and its own address."""
PROLOGUE = asm.PROLOGUE
EPILOGUE = asm.EPILOGUE
RECORD = next(iter(p3moveset.RECORDS))
REACTION = p3moveset.REACTIONS[0]
LEAVE = next(iter(p3moveset.END))


def beq(rs, rt, label):
    return lambda labels, address: asm.beq(rs, rt, labels[label], address)


def bne(rs, rt, label):
    return lambda labels, address: asm.bne(rs, rt, labels[label], address)


def jal(label):
    return lambda labels, address: asm.jal(labels[label])


def j(label):
    return lambda labels, address: asm.j(labels[label])


def la(reg, label):
    return (
        lambda labels, address: asm.lui(reg, asm.hi(labels[label])),
        lambda labels, address: asm.addiu(reg, reg, asm.lo(labels[label])),
    )


def addr(label):
    return lambda labels, address: labels[label]


def switch(offset, count, table, default):
    """The tick's and a dispatcher's jump through `table` on the byte at `offset`."""
    length = len(asm.switch_dispatch(0, offset, count, 0, 0))
    return tuple(
        lambda labels, address, index=index: asm.switch_dispatch(
            address - 4 * index, offset, count, labels[table], labels[default]
        )[index]
        for index in range(length)
    )


def handler(label, *body):
    return (label, PROLOGUE, *body, *EPILOGUE)


def play(clip):
    return asm.li("a1", clip), asm.jal(p3moveset.EXECUTOR), asm.NOP


def inline(label, *body):
    return (label, *body, j("d1_end"), asm.NOP)


TICK = (
    "tick",
    *switch(p3moveset.MAIN, 2, "mains", "tick_end"),
    "tick_end",
    asm.RET,
    asm.NOP,
    "m0",
    jal("d0"),
    asm.NOP,
    j("tick_end"),
    asm.NOP,
    "m1",
    jal("d1"),
    asm.NOP,
    j("tick_end"),
    asm.NOP,
)
THREE_WAY_SWITCH = (
    "d0",
    *switch(p3moveset.SUB, 3, "d0_subs", "d0_end"),
    "d0_end",
    asm.RET,
    asm.NOP,
    "d0_0",
    j("h00"),
    asm.NOP,
    "d0_1",
    j("h01"),
    asm.NOP,
    "d0_2",
    j("h02"),
    asm.NOP,
)
HANDLERS = (
    *handler(
        "h00",
        *play(5),
        asm.li("a1", 2),
        asm.li("a2", 7),
        asm.jal(p3moveset.ATTACK0),
        asm.NOP,
        asm.li("a1", 1),
        asm.li("a2", 2),
        asm.jal(p3moveset.ACT_SET),
        asm.NOP,
    ),
    *handler(
        "h01",
        *play(6),
        asm.li("a1", 3),
        asm.li("a2", 11),
        asm.li("a3", 1),
        asm.jal(p3moveset.ATTACK),
        asm.NOP,
    ),
    *handler("h02", asm.lbu("a1", 0x18E, "a0"), asm.jal(p3moveset.EXECUTOR), asm.NOP),
)
FIVE_WAY_SWITCH = (
    "d1",
    *switch(p3moveset.SUB, 5, "d1_subs", "d1_end"),
    "d1_end",
    asm.RET,
    asm.NOP,
    *inline("d1_0", *play(9)),
    *inline("d1_1", *play(10)),
    *inline("d1_2", *la("a1", "rec"), asm.jal(RECORD), asm.NOP),
    *inline("d1_3", *la("a1", "steps"), asm.jal(REACTION), asm.NOP),
    *inline("d1_4", asm.jal(LEAVE), asm.NOP),
)
TRANSLATOR = (
    "xlate",
    asm.lbu("v1", 0, "a1"),
    bne("v1", "zero", "x1"),
    asm.NOP,
    asm.lbu("v0", 0, "a2"),  # main 0, sub 2: sub 1 when the entity says so
    asm.li("at", 2),
    bne("v0", "at", "x_end"),
    asm.NOP,
    asm.lbu("a0", 0x585, "a0"),
    beq("a0", "zero", "x_end"),
    asm.NOP,
    asm.li("at", 1),
    asm.sb("at", 0, "a2"),
    asm.RET,
    asm.NOP,
    "x1",
    asm.li("v0", 1),
    bne("v1", "v0", "x_end"),
    asm.NOP,
    asm.lbu("v0", 0, "a2"),  # main 1, sub 7: sub 0
    asm.li("at", 7),
    bne("v0", "at", "x_end"),
    asm.NOP,
    asm.sb("zero", 0, "a2"),
    "x_end",
    asm.RET,
    asm.NOP,
)
DATA = (
    "vtable",
    addr("tick"),
    *[0] * 32,
    addr("tick"),  # +0x84
    addr("xlate"),  # +0x88
    "mains",
    addr("m0"),
    addr("m1"),
    "d0_subs",
    addr("d0_0"),
    addr("d0_1"),
    addr("d0_2"),
    "d1_subs",
    *(addr(f"d1_{index}") for index in range(5)),
    "rec",
    0,
    0,
    0,
    0,
    12,  # a descriptor at +0x10: clip 12
    0,
    0,
    0,
    0,
    "steps",
    0,
    addr("clip13"),
    1,
    addr("clip14"),
    0xFF,
    0,
    "clip13",
    13,
    "clip14",
    14,
)


def assemble(text: tuple[Item, ...], data: tuple[Item, ...]) -> tuple[bytes, bytes, dict[str, int]]:
    """The words of text and data, and the address of each label."""
    labels: dict[str, int] = {}
    count = sum(not isinstance(item, str) for item in text)
    for start, items in ((TEXT, text), (TEXT + 4 * count, data)):
        address = start
        for item in items:
            if isinstance(item, str):
                labels[item] = address
            else:
                address += 4
    out = []
    for start, items in ((TEXT, text), (TEXT + 4 * count, data)):
        words = []
        for item in (item for item in items if not isinstance(item, str)):
            words.append(item(labels, start + 4 * len(words)) if callable(item) else item)
        out.append(struct.pack(f"<{len(words)}I", *words))
    return out[0], out[1], labels


def overlay(text: tuple[Item, ...], data: tuple[Item, ...]) -> tuple[Overlay, dict[str, int]]:
    code, tables, labels = assemble(text, data)
    return overlay_image("em000m0.ovl", code, tables, load=LOAD, overlay_id=0), labels


@pytest.fixture(scope="module")
def species() -> tuple[Moveset, dict[str, int]]:
    """Two mains: main 0 tail-calls a handler per sub, main 1 runs its subs inline."""
    ovl, labels = overlay(TICK + THREE_WAY_SWITCH + HANDLERS + FIVE_WAY_SWITCH + TRANSLATOR, DATA)
    return Moveset(ovl), labels


def test_dispatch(species):
    moveset, address_of = species
    assert (
        moveset.main_count == 2
        and moveset.vtable == address_of["vtable"]
        and moveset.tick_entry == address_of["tick"]
    )
    assert sorted(moveset.pairs) == [
        (0, 0),
        (0, 1),
        (0, 2),
        (1, 0),
        (1, 1),
        (1, 2),
        (1, 3),
        (1, 4),
        (1, 7),
    ]
    assert [moveset.pairs[0, sub].handler for sub in range(3)] == [
        address_of["h00"],
        address_of["h01"],
        address_of["h02"],
    ]
    assert moveset.pairs[1, 2].handler == address_of["d1_2"]  # an inline case


def test_clips(species):
    moveset, _ = species
    got = {pair: (entry.clips, entry.kind, entry.computed) for pair, entry in moveset.pairs.items()}
    assert got[0, 0] == ((5,), "move", False)
    assert got[0, 1] == ((6,), "move", False)
    assert got[0, 2] == ((), "move", True)  # an id from a load
    assert got[1, 0] == ((9,), "move", False)
    assert got[1, 2][0] == (12,)  # a descriptor record
    assert got[1, 3] == ((13, 14), "reaction", False)  # a step list


def test_what_a_pair_does(species):
    moveset, _ = species
    assert moveset.pairs[0, 0].next == ((1, 2),)
    assert moveset.pairs[0, 1].attacks == (Attack(3, 11, 1),)
    assert moveset.pairs[0, 0].attacks == (Attack(2, 7, 0),)  # the spawner that takes no flags
    assert moveset.pairs[1, 4].next == tuple(sorted(p3moveset.END[LEAVE]))
    assert moveset.pairs[1, 4].clips == ()


def test_sites(species):
    moveset, _ = species
    assert len(moveset.sites) == 7 and not moveset.orphans
    assert moveset.pairs[1, 3].sites <= moveset.sites and len(moveset.pairs[1, 3].sites) == 1


def test_pair_sites(species):
    moveset, address_of = species
    after = {"h00": "h01", "h01": "h02", "h02": "d1", "d1_0": "d1_1", "d1_1": "d1_2"}
    after |= {"d1_2": "d1_3", "d1_3": "d1_4"}
    for pair, label in {
        (0, 0): "h00",
        (0, 1): "h01",
        (0, 2): "h02",
        (1, 0): "d1_0",
        (1, 1): "d1_1",
        (1, 2): "d1_2",
        (1, 3): "d1_3",
        (1, 7): "d1_0",
    }.items():
        inside = {
            site for site in moveset.sites if address_of[label] <= site < address_of[after[label]]
        }
        assert len(inside) == 1 and moveset.pairs[pair].sites == inside, pair
    assert moveset.pairs[1, 4].sites == frozenset()


def test_translator(species):
    moveset, _ = species
    assert moveset.translator == {(0, 2): {(0, 1), (0, 2)}, (1, 7): {(1, 0)}}
    alias, target = moveset.pairs[1, 7], moveset.pairs[1, 0]
    assert (alias.handler, alias.clips, alias.next) == (target.handler, target.clips, target.next)
    assert moveset.pairs[0, 2].computed  # a conditional rewrite leaves the pair its own row


def species_of(
    translator: tuple[Item, ...] = TRANSLATOR,
    query: tuple[Item, ...] = (),
    data: tuple[Item, ...] = (),
    species: int | None = None,
) -> Moveset:
    """The two mains with another translator, and `query` at the vtable's VT_QUERY."""
    table = list(DATA)
    if query:
        at = table.index("mains")
        table[at:at] = [0, 0, 0, 0, addr("query")]  # +0x8C .. +0x9C
    text = TICK + THREE_WAY_SWITCH + HANDLERS + FIVE_WAY_SWITCH + translator + query
    return Moveset(overlay(text, (*table, *data))[0], species)


def test_translator_learns_equality():
    code = (
        "xlate",
        asm.lbu("v1", 0, "a1"),
        asm.lbu("a0", 0x585, "a0"),  # unknown
        bne("a0", "v1", "x_end"),
        asm.NOP,
        asm.sb("a0", 0, "a2"),  # sub = main where the two compared equal
        "x_end",
        asm.RET,
        asm.NOP,
    )
    assert species_of(code).translator[1, 9] == {(1, 9), (1, 1)}


@pytest.mark.parametrize(
    ("species", "into"), [(None, {(1, 9), (1, 17)}), (43, {(1, 9)}), (44, {(1, 17)})]
)
def test_translator_knows_the_species(species, into):
    """Monsters that share an overlay are told apart by their id."""
    code = (
        "xlate",
        asm.lbu("v1", SPECIES, "a0"),
        asm.li("v0", 44),
        bne("v1", "v0", "x_end"),
        asm.li("at", 17),
        asm.sb("at", 0, "a2"),
        "x_end",
        asm.RET,
        asm.NOP,
    )
    assert species_of(code, species=species).translator.get((1, 9), {(1, 9)}) == into


def test_translator_through_a_jump_table():
    code = (
        "xlate",
        asm.lbu("t0", 0, "a2"),
        asm.addiu("t0", "t0", -4),
        asm.sltiu("at", "t0", 2),
        beq("at", "zero", "x_end"),
        asm.NOP,
        *la("t1", "cases"),
        asm.sll("t2", "t0", 2),
        asm.addu("t2", "t2", "t1"),
        asm.lw("t2", 0, "t2"),
        asm.jr("t2"),
        asm.NOP,
        "x_case",
        asm.li("t3", 8),
        asm.sb("t3", 0, "a1"),
        "x_end",
        asm.RET,
        asm.NOP,
    )
    translator = species_of(code, data=("cases", addr("x_case"), addr("x_case"))).translator
    assert translator[0, 4] == {(8, 4)} and translator[0, 5] == {(8, 5)}
    assert (0, 3) not in translator and (0, 6) not in translator


def test_translator_forks_on_a_call():
    code = (
        "xlate",
        PROLOGUE,
        asm.addu("s0", "a2", "zero"),  # a call clobbers a2
        jal("callee"),
        asm.NOP,
        beq("v0", "zero", "x_end"),
        asm.NOP,
        asm.li("at", 5),
        asm.sb("at", 0, "s0"),
        "x_end",
        *EPILOGUE,
        asm.NOP,
        "callee",
        *asm.LEAF,
    )
    assert species_of(code).translator[0, 0] == {(0, 0), (0, 5)}


def test_translator_evaluates_nor():
    code = (
        "xlate",
        asm.lbu("v1", 0, "a1"),
        asm.lbu("a0", 0, "a2"),
        0x00600027 | (4 << 16) | (2 << 11),  # nor v0, v1, a0
        asm.sb("v0", 0, "a2"),
        asm.RET,
        asm.NOP,
    )
    assert species_of(code).translator[1, 9] == {(1, 0xF6)}


@pytest.mark.parametrize(
    ("answers", "stance"),
    [((0, 1), Stance((0xF50, 1), {1: 0, 0: 1})), ((3, 4), Stance((0xF50, 1), {4: 0, 3: 1}))],
)
def test_a_question_that_goes_by_one_byte_is_the_stance(answers, stance):
    code = (
        "query",
        asm.addiu("a3", "a0", 0xF50),
        asm.lbu("v1", 0, "a3"),
        asm.li("v0", 1),
        beq("v1", "v0", "q_one"),
        asm.NOP,
        asm.li("v0", answers[1]),
        asm.RET,
        asm.NOP,
        "q_one",
        asm.li("v0", answers[0]),
        asm.RET,
        asm.NOP,
    )
    got = species_of(query=code).stance(0)
    assert got == stance and list(got.values.values()) == [0, 1]


ELSEWHERE = 0x09C00000  # noaddr: a function the reader does not know


@pytest.mark.parametrize(
    ("function", "answer"), [(p3moveset.PLAIN[0], 1), (ELSEWHERE, None)], ids=["plain", "other"]
)
def test_what_a_question_answers_in_a_plain_fight(function, answer):
    code = (
        "query",
        PROLOGUE,
        asm.jal(function),
        asm.NOP,
        asm.sltiu("v0", "v0", 1),
        *EPILOGUE,
        asm.NOP,
    )
    assert species_of(query=code).usual(7) == answer


def test_a_question_with_a_path_that_does_not_return_has_no_usual_answer():
    """The counted loop's exit is never taken twice, so the walk cuts that path."""
    code = (
        "query",
        asm.lbu("v1", 0xF50, "a0"),
        beq("v1", "zero", "q_count"),
        asm.NOP,
        asm.li("v0", 0xFF),
        asm.RET,
        asm.NOP,
        "q_count",
        asm.li("s1", 0),
        "q_loop",
        asm.addiu("s1", "s1", 1),
        asm.li("v0", 3),
        beq("s1", "v0", "q_done"),
        asm.NOP,
        j("q_loop"),
        asm.NOP,
        "q_done",
        asm.RET,
        asm.NOP,
    )
    assert species_of(query=code).usual(0) is None


@pytest.mark.parametrize(
    "asked",
    [
        (asm.li("v0", 0), asm.NOP),
        (asm.lbu("v0", 0xF50, "a0"), asm.NOP),
        (asm.lbu("v1", 0xF50, "a0"), asm.lbu("v0", 0xF51, "a0")),
    ],
    ids=["always the same", "a number", "two bytes"],
)
def test_any_other_question_is_none(asked):
    code = ("query", *asked, beq("v0", "zero", "q_end"), asm.NOP, "q_end", asm.RET, asm.NOP)
    assert species_of(query=code).stance(0) is None


BASE = 0x0010_0000


@pytest.fixture
def written(tmp_path: Path, species) -> Path:
    ovl, _ = overlay(TICK + THREE_WAY_SWITCH + HANDLERS + FIVE_WAY_SWITCH + TRANSLATOR, DATA)
    path = tmp_path / "em000m0.ovl"
    path.write_bytes(ovl.file)
    return path


def test_cli(written, tmp_path, capsys):
    out = tmp_path / "pairs.csv"
    assert main(["p3moveset", "--overlay", str(written), "-o", str(out)]) == 0
    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    assert tuple(rows[0]) == COLUMNS and len(rows) == 9
    by_pair = {(row["main"], row["sub"]): row for row in rows}
    assert by_pair["1", "3"]["clips"] == "13 14" and by_pair["1", "3"]["kind"] == "reaction"
    assert by_pair["0", "1"]["attacks"] == "3:11:1" and by_pair["0", "0"]["next"] == "1:2"
    assert by_pair["0", "2"]["computed"] == "yes" and by_pair["0", "2"]["rewrites"] == "0:1 0:2"
    assert "9 pairs" in capsys.readouterr().err


def test_cli_needs_one_overlay(written, capsys):
    assert main(["p3moveset"]) == 1
    assert main(["p3moveset", "23", "--overlay", str(written)]) == 1
    assert "monster id or --overlay" in capsys.readouterr().err


def test_cli_not_an_em_overlay(tmp_path, capsys):
    ovl, _ = overlay((asm.RET, asm.NOP), ())
    path = tmp_path / "x.ovl"
    path.write_bytes(ovl.file)
    assert main(["p3moveset", "--overlay", str(path)]) == 1
    assert "no action tick" in capsys.readouterr().err


BRUTE, BRUTE_PACK = 5246, 5250
ZINOGRE, ZINOGRE_PACK = 5337, 5341
LAGOMBI = 5352


def pack_ids(path: Path) -> set[int]:
    anim = p3rd.Anim.from_bytes(path.read_bytes())
    return {
        stream_index * 100 + slot
        for stream_index, stream in enumerate(anim.streams)
        for slot, slot_clip in enumerate(stream)
        if slot_clip
    }


@pytest.fixture(scope="module")
def brute(mhp3rd_data: Path) -> Moveset:
    return Moveset(Overlay.from_path(mhp3rd_data / f"file_{BRUTE:05d}.bin"))


@pytest.fixture(scope="module")
def zinogre(mhp3rd_data: Path) -> Moveset:
    return Moveset(Overlay.from_path(mhp3rd_data / f"file_{ZINOGRE:05d}.bin"))


def test_brute(brute, mhp3rd_data):
    pairs = brute.pairs.values()
    ids = {clip_id for entry in pairs for clip_id in entry.clips}
    assert len(brute.pairs) == 131 and sum(bool(entry.clips) for entry in pairs) == 128
    assert not any(entry.computed for entry in pairs) and len(ids) == 75
    assert ids <= pack_ids(mhp3rd_data / f"file_{BRUTE_PACK:05d}.bin")
    assert len(brute.sites) == 145 and not brute.orphans
    into = {(1, 0): (1, 1), (2, 0): (2, 1), (2, 25): (2, 3)}
    assert brute.translator == {src: {src, target} for src, target in into.items()}


def test_brute_variants_ride_the_entry(brute):
    ids = {pair: brute.pairs[pair].entry[0] for pair in ((2, 4), (2, 20), (2, 23))}
    assert ids == {(2, 4): 0, (2, 20): 2, (2, 23): 3}  # one handler, a variant per pair
    assert brute.pairs[7, 15].attacks == (Attack(0, 22, 0),)


def test_zinogre(zinogre, mhp3rd_data):
    pairs = zinogre.pairs.values()
    ids = {clip_id for entry in pairs for clip_id in entry.clips}
    assert len(zinogre.pairs) == 301 and sum(bool(entry.clips) for entry in pairs) == 294
    assert [pair for pair, entry in zinogre.pairs.items() if entry.computed] == [(7, 90), (7, 91)]
    assert len(zinogre.sites) == 206 and len(zinogre.orphans) == 10
    assert len(ids - pack_ids(mhp3rd_data / f"file_{ZINOGRE_PACK:05d}.bin")) == 2
    assert {main_id for main_id, _ in zinogre.translator} == {7}  # the sources are main 7, not 10


def test_zinogre_alias(zinogre):
    alias, target = zinogre.pairs[7, 203], zinogre.pairs[7, 0]
    assert zinogre.translator[7, 203] == {(7, 0)}
    assert (alias.handler, alias.clips) == (target.handler, target.clips)
    assert target.clips == (221, 222, 223)  # a variant's row of a constant id table
    assert zinogre.pairs[7, 1].clips == (218, 219, 220)


def test_monsters_that_share_an_overlay(mhp3rd_data):
    """em042 to em044 run one code; em044 alone rolls, and then every pair is its (1, 17)."""

    def moves(species):
        return Moveset(Overlay.from_path(mhp3rd_data / f"file_{LAGOMBI:05d}.bin"), species)

    lagombi, volvidon = moves(43), moves(44)
    assert not lagombi.translator and volvidon.translator[7, 0] == {(7, 0), (1, 17)}


def test_cli_by_monster_id(mhp3rd_data, capsys):
    assert main(["p3moveset", "23", "--p3rd-data", str(mhp3rd_data)]) == 0
    out, err = capsys.readouterr()
    assert len(list(csv.reader(io.StringIO(out)))) == 1 + 131
    assert "145 of 145 play calls reached" in err
    assert main(["p3moveset", "23", "--slot", "9", "--p3rd-data", str(mhp3rd_data)]) == 1


class Table:
    """The overlay's memory as `table_ids` reads it: the table at one address."""

    def __init__(self, address: int, ids: list[int]) -> None:
        self.address, self.ids, self.asked = address, ids, []

    def read(self, address: int, count: int) -> bytes:
        self.asked.append((address, count))
        return bytes(self.ids) if address == self.address else bytes(count)


def table_ids(*body: int, entry=(), spill: int | None = 0, ids=(11, 12, 13, 21, 22, 23)):
    """`Moveset.table_ids` over a handler that copies the table at 0x200040 to its stack (the
    word `spill` bytes up) and plays a byte of it; `body` replaces the load of a1."""
    words = [
        asm.PROLOGUE,
        asm.lui("v0", 0x20),
        asm.lw("v1", 0x40, "v0"),
        *([] if spill is None else [asm.sw("v1", spill, "sp")]),
        *body,
        asm.jal(p3moveset.EXECUTOR),
        asm.NOP,
        *asm.EPILOGUE,
    ]
    blob = struct.pack(f"<{len(words)}I", *words)
    site = BASE + 4 * (len(words) - 4)
    memory = Table(0x200040, list(ids))
    code = Code(Image(blob, BASE), range(BASE, BASE + len(blob)))
    moveset = SimpleNamespace(code=code, ovl=memory)
    return Moveset.table_ids(moveset, site, entry), memory.asked  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("entry", "want"),
    [
        ((), [11, 12, 13, 21, 22, 23]),
        ((None, 3), [11, 12, 13, 21, 22, 23]),
        ((0,), [11, 12, 13]),
        ((1,), [21, 22, 23]),
        ((2,), [11, 12, 13, 21, 22, 23]),
    ],
)
def test_table_ids_by_variant(entry, want):
    got, asked = table_ids(asm.lbu("a1", 4, "sp"), entry=entry)
    assert got == want and asked == [(0x200040, p3moveset.VARIANTS * p3moveset.PHASES)]


def test_table_ids_needs_a_copy():
    assert table_ids(asm.li("a1", 5))[0] is None
    assert table_ids(asm.lbu("a1", 4, "sp"), spill=4)[0] is None
    assert table_ids(asm.lbu("a1", 4, "sp"), spill=None)[0] is None


def alias_pair(handler=0x100, clips=(), kind="move", entry=(1,), **fields):
    values = {
        "main": 0,
        "sub": 0,
        "handler": handler,
        "clips": clips,
        "computed": False,
        "kind": kind,
        "attacks": (),
        "next": (),
        "sites": frozenset(),
        "entry": entry,
    }
    return p3moveset.Pair(**{**values, **fields})


def test_alias_merges_pairs():
    first = alias_pair(
        clips=(7, 5), attacks=(Attack(1, 2, 0),), next=((3, 1),), sites=frozenset([0x10])
    )
    second = alias_pair(
        clips=(5, 9),
        computed=True,
        kind="reaction",
        attacks=(Attack(1, 2, 0), Attack(2, 3, 1)),
        next=((1, 1),),
        sites=frozenset([0x20]),
    )
    got = p3moveset._alias((4, 8), [first, second])
    assert got == p3moveset.Pair(
        4,
        8,
        0x100,
        (5, 7, 9),
        True,
        "reaction",
        (Attack(1, 2, 0), Attack(2, 3, 1)),
        ((1, 1), (3, 1)),
        frozenset([0x10, 0x20]),
        (1,),
    )
    assert p3moveset._alias((4, 8), [first]).kind == "move"


def test_alias_differing_pairs():
    got = p3moveset._alias((4, 8), [alias_pair(0x100, entry=(1,)), alias_pair(0x200, entry=(2,))])
    assert (got.handler, got.entry) == (None, ())
