# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import json
import os
from pathlib import Path

import pytest
from mhfu import addresses, files, names, symbols
from mhfu.files import Extracted
from mhfu.memory import Image
from mhfu.names import Module
from mhfu.names.decomp import Decomp, placeholder, reach
from mhfu.names.demangle import demangle
from mhfu.names.match import Side
from mhfu.overlay import TEXT
from mhfu.testing import overlay_image, words_text
from modkit_testing import mips as asm

JP_LOAD, EU_LOAD = 0x0010_0000, 0x0010_4C80
JP_DATA, EU_DATA = 0x0020_0000, 0x0020_4F30


@pytest.mark.parametrize(
    ("symbol", "cpp"),
    [
        ("act_ck__7ObjBaseFUcUc", "ObjBase::act_ck(unsigned char, unsigned char)"),
        ("draw__7ObjBaseFv", "ObjBase::draw()"),
        ("__ct__7ObjBaseFv", "ObjBase::ObjBase()"),
        ("__dt__Q23std9exceptionFv", "std::exception::~exception()"),
        ("what__Q23std9exceptionCFv", "std::exception::what() const"),
        ("printfSJIS__10SystemFontFssPce", "SystemFont::printfSJIS(short, short, char*, ...)"),
        ("drawLayer__10SystemFontFSc", "SystemFont::drawLayer(signed char)"),
        ("__DecodeSignedNumber__FPcPi", "__DecodeSignedNumber(char*, int*)"),
        ("objectPtr__24Singleton<11TaskManager>", "Singleton<TaskManager>::objectPtr"),
        ("f__FPCcRA4_i", "f(const char*, int[4]&)"),
        (
            "setFixMemoryMap__10ObjManagerFPQ210ObjManager8MapEntry",
            "ObjManager::setFixMemoryMap(ObjManager::MapEntry*)",
        ),
        ("memset", "memset"),
        ("__sinit_stage266.cpp", "__sinit_stage266.cpp"),
        ("objectPtr__16Singleton<5Shift>", "objectPtr__16Singleton<5Shift>"),  # a bad length
        ("f__FVc", "f(volatile char)"),
        ("f__FVPc", "f(char* volatile)"),
        ("f__FCPc", "f(char* const)"),
        ("f__FPVc", "f(volatile char*)"),
        ("f__FCi", "f(const int)"),
        ("f__FRPCc", "f(const char*&)"),
        ("f__FUi", "f(unsigned int)"),
        ("f__FSi", "f(signed int)"),
        ("f__FPFii_v", "f(void (int, int)*)"),
        ("f__FPFv_i", "f(int ()*)"),
        ("f__FM7ObjBasei", "f(int ObjBase::*)"),
        ("f__FMQ23std9exceptionFi_v", "f(void (int) std::exception::*)"),
        ("f__FA4_i", "f(int[4])"),
        ("f__FA4i", "f__FA4i"),  # an array without its underscore
        ("f__FA_i", "f__FA_i"),  # an array without its length
        ("f__FZ", "f__FZ"),  # no such type
        ("f__FPFi", "f__FPFi"),  # a function type without its return
        ("f__FM", "f__FM"),
        ("f__FQ", "f__FQ"),
        ("f__FQ2", "f__FQ2"),
    ],
)
def test_demangle(symbol, cpp):
    assert demangle(symbol) == cpp


def test_placeholder():
    assert placeholder("func_eboot_08865CB0") and placeholder("D_em75_09D2F5A8")
    assert not placeholder("method_08865A5C__7ObjBaseFUi")
    assert reach("em75") == ("em75", "eboot", "game_task", "game_sub")
    assert reach("game_sub") == ("game_sub", "eboot")


def _overlay(load, words, bss=0):
    text = words_text(words, lead=0x40)
    return overlay_image("", text, load=load, bss=bss)


def _caller(address_of):
    return [
        asm.addiu("sp", "sp", -0x10),
        asm.sw("ra", 0, "sp"),
        asm.lui("a0", asm.hi(address_of("DATA"))),
        asm.addiu("a0", "a0", asm.lo(address_of("DATA"))),
        asm.jal(address_of("leaf")),
        asm.NOP,
        asm.jal(address_of("grown")),
        asm.NOP,
        asm.lw("ra", 0, "sp"),
        asm.RET,
        asm.addiu("sp", "sp", 0x10),
    ]


def _const(*values):
    return lambda _: [
        *(asm.li(f"v{index % 2}", value) for index, value in enumerate(values)),
        asm.RET,
        asm.NOP,
    ]


def _build(load, data, funcs, bss=0):
    """An overlay of `funcs` (name, body), each body given a lookup of the addresses."""
    addresses = {"DATA": data}
    address = load + TEXT + 0x40
    for name, body in funcs:
        addresses[name] = address
        address += 4 * len(body(lambda _: 0))
    return _overlay(
        load, [word for _, body in funcs for word in body(addresses.__getitem__)], bss
    ), addresses


def _sides(bss=0, jp_data=JP_DATA, eu_data=EU_DATA):
    leaf = ("leaf", lambda _: [asm.lw("v0", 0x10, "a0"), asm.RET, asm.NOP])
    tail = ("tail", lambda _: [asm.lbu("v0", 0x1E8, "a0"), asm.RET, asm.NOP])
    jp_funcs = [
        ("caller", _caller),
        leaf,
        ("grown", _const(1, 2, 3, 4)),
        tail,
        ("tweak", _const(5, 6)),
    ]
    eu_funcs = [("caller", _caller), leaf, ("new1", _const(7)), ("new2", _const(8))]
    eu_funcs += [("grown", _const(1, 2, 3, 9)), tail, ("tweak", _const(5, 7))]
    return _build(JP_LOAD, jp_data, jp_funcs, bss), _build(EU_LOAD, eu_data, eu_funcs, bss)


def test_match():
    (jp_overlay, jp_addresses), (eu_overlay, eu_addresses) = _sides()
    mod = Module("eboot", jp_overlay, eu_overlay)
    assert (
        mod.jp_side.starts[jp_addresses["caller"]].words
        == mod.eu_side.starts[eu_addresses["caller"]].words
    )
    how = {
        name: mod.matches.get(jp_addresses[name])
        for name in ("caller", "leaf", "grown", "tail", "tweak")
    }
    assert {
        name: match and (match.how, match.eu_start == eu_addresses[name])
        for name, match in how.items()
    } == {
        "caller": ("exact", True),
        "leaf": ("exact", True),
        "grown": None,  # a stretch that changed length
        "tail": ("exact", True),
        "tweak": ("order", True),
    }
    assert names._propagate({"eboot": mod}) == {"agree": 2}
    grown = mod.matches[jp_addresses["grown"]]
    assert (grown.how, grown.eu_start, grown.ratio) == ("call", eu_addresses["grown"], 0.833)
    assert mod.to_eu(jp_addresses["caller"] + 8) == (
        eu_addresses["caller"] + 8,
        mod.matches[jp_addresses["caller"]],
    )
    assert mod.to_eu(jp_addresses["tweak"] + 4) is None  # inside a function that changed


class FakeDecomp:
    """The decomp's answers for the one module that names anything: `eboot`."""

    commit = "c0ffee"

    def __init__(self, code, data):
        self.code, self.data, self.checked, self.asked = code, data, [], 0

    def check(self, name, blob):
        self.checked.append((name, blob))

    def names(self, spans):
        self.asked += 1
        return {
            name: dict(self.code if self.asked == 1 else self.data) if name == "eboot" else {}
            for name in spans
        }


class FakeGame:
    def __init__(self, overlays):
        self.overlays = overlays
        self.releases = []

    def code(self, release):
        self.releases.append(release)
        return dict(self.overlays)


def test_build_joins_the_decomp_names_to_eu(tmp_path):
    jp_sides, eu_sides = {}, {}
    for module in names.MODULES:
        (jp_sides[module], jp_addresses), (eu_sides[module], eu_addresses) = _sides(
            0x2000, JP_LOAD + 0x1000, EU_LOAD + 0x1000
        )
    jp_data, eu_data = JP_LOAD + 0x1000, EU_LOAD + 0x1000
    decomp = FakeDecomp(
        {
            jp_addresses["caller"]: "draw__7ObjBaseFv",
            jp_addresses["tweak"]: "what__Q23std9exceptionCFv",
        },
        {jp_data: "objectPtr__24Singleton<11TaskManager>"},
    )
    steps = []
    eu_game, jp_game = FakeGame(eu_sides), FakeGame(jp_sides)
    table = names.build(eu_game, jp_game, decomp, steps.append)
    assert (eu_game.releases, jp_game.releases) == ([files.EU_RELEASE], [files.JP_RELEASE])
    assert steps[0] == "matching eboot" and len(steps) == len(names.MODULES)
    assert [name for name, _ in decomp.checked] == list(names.MODULES)
    assert decomp.checked[0][1] == jp_sides["eboot"].file
    assert table["source"].endswith("c0ffee: ULJM-05500 code matched to ULES-01213")
    caller_eu = f"0x{eu_addresses['caller']:08X}"
    tweak_eu = f"0x{eu_addresses['tweak']:08X}"
    assert table["names"][tweak_eu]["name"] == "std::exception::what() const"
    assert table["names"][tweak_eu]["how"] == "order"
    assert {key: value for key, value in table["names"].items() if key != tweak_eu} == {
        caller_eu: {
            "name": "ObjBase::draw()",
            "symbol": "draw__7ObjBaseFv",
            "how": "exact",
            "jp": f"0x{jp_addresses['caller']:08X}",
            "module": "eboot",
        }
    }
    last_module = list(names.MODULES)[-1]
    assert table["functions"][caller_eu] == {
        "jp": f"0x{jp_addresses['caller']:08X}",
        "module": last_module,  # every module here has the same addresses
        "how": "exact",
        "ratio": 1.0,
    }
    assert table["functions"][f"0x{eu_addresses['grown']:08X}"] == {
        "jp": f"0x{jp_addresses['grown']:08X}",
        "module": last_module,
        "how": "call",
        "ratio": 0.833,
    }
    assert list(table["functions"]) == sorted(table["functions"])
    assert table["coverage"]["eboot"] == {
        "jp_functions": 6,  # the zero padding before the first function counts as one
        "eu_functions": 8,
        "matched": {"call": 1, "exact": 4, "order": 1},
        "named": 2,
        "named_mapped": 2,
    }
    assert table["coverage"]["calls"] == {"agree": 2 * len(names.MODULES)}
    (data_row,) = table["data"].values()
    assert (data_row["name"], data_row["jp"], data_row["module"]) == (
        "Singleton<TaskManager>::objectPtr",
        f"0x{jp_data:08X}",
        "eboot",
    )
    assert table["data"][f"0x{eu_data:08X}"] is data_row
    assert (data_row["votes"], data_row["refs"]) == (1, 1)


def test_write_round_trips_the_table(tmp_path):
    table = {"names": {"0x00100000": {"name": "f"}}, "functions": {}}
    path = names.write(table, tmp_path / "deep" / "names.json")
    assert json.loads(path.read_text()) == table and path.read_text().endswith("}\n")
    assert (
        path.read_text()
        == '{\n "names": {\n  "0x00100000": {\n   "name": "f"\n  }\n },\n "functions": {}\n}\n'
    )


def test_outbound_counts_calls_leaving_the_overlay():
    outside = addresses.ACT_SET
    ovl = _overlay(
        JP_LOAD,
        [
            asm.jal(outside),
            asm.NOP,
            asm.jal(outside),
            asm.NOP,
            asm.jal(JP_LOAD + TEXT + 0x40),  # its own first word
            asm.NOP,
            asm.RET,
            asm.NOP,
        ],
    )
    assert names.outbound(ovl) == {outside: 2}


def test_decomp(tmp_path):
    config = tmp_path / "config"
    (config / "em").mkdir(parents=True)
    (config / "eboot.symbol_addrs.txt").write_text(
        "act_ck__7ObjBaseFUcUc = 0x0010; // type:func\nfunc_eboot_00000020 = 0x0020;\n"
    )
    (config / "em" / "em75.symbol_addrs.txt").write_text(
        "draw__7ObjBaseFv = 0x0030; // type:func\nother = 0x0010;\nown = 0x0110;\nfar = 0x0300;\n"
    )
    blob = b"BOOT"
    (config / "eboot.sha1").write_text(f"{hashlib.sha1(blob).hexdigest()}  modules/eboot.elf\n")
    (config / "overlays.sha1").write_text(f"{'0' * 40}  modules/em/em75.ovl\n")
    decomp = Decomp.find(tmp_path)
    texts = {"eboot": range(0, 0x100), "em75": range(0x100, 0x200)}
    assert decomp.names(texts) == {
        "eboot": {0x10: "act_ck__7ObjBaseFUcUc", 0x30: "draw__7ObjBaseFv"},
        "em75": {0x110: "own"},
    }
    decomp.check("eboot", blob)
    with pytest.raises(ValueError, match="not the decomp's"):
        decomp.check("eboot", b"other")
    with pytest.raises(FileNotFoundError):
        Decomp.find(tmp_path / "config")


def test_blank_boot(tmp_path):
    (tmp_path / "data_files").mkdir()
    (tmp_path / "PSP_GAME" / "SYSDIR").mkdir(parents=True)
    (tmp_path / "PSP_GAME" / "SYSDIR" / "BOOT.BIN").write_bytes(bytes(64))
    with pytest.raises(FileNotFoundError, match="decrypted EBOOT"):
        Extracted.find(tmp_path).code(files.JP_RELEASE)
    assert files.JP_RELEASE.species_file(75) == 6056 and files.EU_RELEASE.species_file(
        75
    ) == files.em_overlay(75)


def test_symbols_lookups(tmp_path, monkeypatch):
    path = tmp_path / "names.json"
    monkeypatch.setenv("MHFU_NAMES", str(path))
    symbols.functions.cache_clear()
    assert symbols.functions() == {}
    names.write({"names": {}, "functions": {"0x00100000": {"jp": "0x00F00000"}}}, path)
    symbols.functions.cache_clear()
    assert symbols.functions() == {0x0010_0000: {"jp": "0x00F00000"}}
    symbols.functions.cache_clear()
    assert symbols.own(addresses.ACT_SET) == "ACT_SET"


def _need(var: str) -> Path:
    if not os.environ.get(var):
        pytest.skip(f"{var} is not set")
    return Path(os.environ[var])


@pytest.fixture(scope="module")
def table(game):
    jp_data = Extracted.find(_need("MHP2G_DATA"))
    return names.build(game, jp_data, Decomp.find(_need("MHP2G_DECOMP")))


ACT_CK = 0x08865CB8  # noaddr: ObjBase::act_ck, which act_set calls


def test_anchors(table):
    act_ck = table["names"][f"0x{ACT_CK:08X}"]
    assert act_ck["name"] == "ObjBase::act_ck(unsigned char, unsigned char)"
    assert table["functions"][f"0x{addresses.ACTION_EXECUTOR:08X}"]["jp"] == "0x09AC04F8"  # noaddr
    assert table["functions"][f"0x{addresses.ACT_SET:08X}"]["jp"] == "0x09AC3960"  # noaddr
    task = table["data"]["0x08A8B1E8"]  # noaddr
    assert task["name"] == "Singleton<TaskManager>::objectPtr"
    assert int(task["jp"], 16) + 0x4F30 == 0x08A8B1E8  # noaddr
    assert table["coverage"]["calls"]["disagree"] < 10


def masked_words(*body):
    """The relocation-masked words of one function (a prologue, `body`, a return)."""
    words = [asm.PROLOGUE, *body, asm.RET, asm.NOP]
    load = EU_LOAD
    side = Side(Image(words_text(words), load), range(load, load + 4 * len(words)))
    return side.functions[0].words[1 : 1 + len(body)]


def test_masked_call_and_lui():
    assert masked_words(asm.jal(0x0010_0100)) == (asm.jal(0),)
    assert masked_words(asm.jal(0x0010_0100)) == masked_words(asm.jal(0x0020_0200))
    assert masked_words(asm.lui("t0", 0x1234)) == (asm.lui("t0", 0),)
    assert masked_words(asm.lui("t0", 0x1234)) != masked_words(asm.lui("t1", 0x1234))
    assert masked_words(asm.lw("v0", 0x10, "a0")) == (asm.lw("v0", 0x10, "a0"),)


def test_masked_inner_jump():
    def jump_to(target):
        branch = asm.beq("a0", "zero", EU_LOAD + 20, EU_LOAD + 4)  # makes word 5 a label
        return masked_words(branch, asm.NOP, asm.j(target), asm.NOP)

    inside = jump_to(EU_LOAD + 20)
    assert inside[2] == asm.j(20)  # five words past the function's own start
    assert inside[2] != jump_to(EU_LOAD + 24)[2]
    outside = jump_to(0x0030_0000)
    assert outside[2] == asm.j(0) | 0x03FF_FFFF
    assert outside == jump_to(0x0040_0000)


def test_masked_lui_registers():
    base = (asm.lui("t0", 0x12), asm.lw("v0", 0x10, "t0"))
    assert masked_words(*base)[1] == asm.lw("v0", 0, "t0")
    summed = (asm.lui("t0", 0x12), asm.addu("t1", "t0", "a1"), asm.lw("v0", 0x10, "t1"))
    assert masked_words(*summed)[2] == asm.lw("v0", 0, "t1")
    reversed_sum = (asm.lui("t0", 0x12), asm.addu("t1", "a1", "t0"), asm.lw("v0", 0x10, "t1"))
    assert masked_words(*reversed_sum)[2] == asm.lw("v0", 0, "t1")
    unrelated = (asm.lui("t0", 0x12), asm.addu("t1", "a0", "a1"), asm.lw("v0", 0x10, "t1"))
    assert masked_words(*unrelated)[2] == asm.lw("v0", 0x10, "t1")
    overwritten = (asm.lui("t0", 0x12), asm.addiu("t0", "a0", 5), asm.lw("v0", 0x10, "t0"))
    assert masked_words(*overwritten)[1:] == (
        asm.addiu("t0", "a0", 5),
        asm.lw("v0", 0x10, "t0"),
    )
    reused = (asm.lui("t1", 0x12), asm.lui("t0", 0x13), asm.addiu("t0", "t0", 8))
    assert masked_words(*reused)[2] == asm.addiu("t0", "t0", 0)
    stale = (asm.lui("t1", 0x12), asm.addu("t1", "a0", "a1"), asm.addiu("a2", "t1", 8))
    assert masked_words(*stale)[2] == asm.addiu("a2", "t1", 8)
    store = (asm.lui("t0", 0x12), asm.sw("v0", 0x10, "t0"))
    assert masked_words(*store)[1] == asm.sw("v0", 0, "t0")
