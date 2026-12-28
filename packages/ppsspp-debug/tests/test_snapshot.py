# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Snapshots off the fake debugger, and replays of a made-up program where the runner is built."""

import os
import struct

import pytest
from ppsspp_debug import Client
from ppsspp_debug.snapshot import RAM, REGISTERS, RUNNER_ENV, Commands, Snapshot, replay, runner
from ppsspp_debug.testing import ThreadedFake

BASE = 0x2000_0000
RAM_SIZE = 0x0200_0000
ADD = RAM + 0x80_4000
HANG = ADD + 0x40
ASK = ADD + 0x80
DATA = RAM + 0x90_0000
POINTER = DATA + 0x100
# v1 = [a0]; v1 += a1; [a0 + 4] = v1; return
ADD_CODE = (0x8C830000, 0x00651821, 0x03E00008, 0xAC830004)
HANG_CODE = (0x1000FFFF, 0)
# s0 = a0, which a system call does not keep; v0 = 5; the system call; [s0] = v0; return
ASK_CODE = (0x00808021, 0x24020005, 0x0000004C, 0x03E00008, 0xAE020000)


def words(*values):
    return struct.pack(f"<{len(values)}I", *values)


def memory(kind, address, size, subtype="primary"):
    return {"type": kind, "subtype": subtype, "name": kind, "address": address, "size": size}


@pytest.fixture
def made_up(tmp_path):
    if RUNNER_ENV not in os.environ:
        pytest.skip(f"set {RUNNER_ENV} to the program ppsspp/build.sh --runner builds")
    ram = bytearray(RAM_SIZE)
    for address, code in ((ADD, ADD_CODE), (HANG, HANG_CODE), (ASK, ASK_CODE)):
        ram[address - RAM : address - RAM + 4 * len(code)] = words(*code)
    ram[DATA - RAM : DATA - RAM + 4] = words(40)
    ram[POINTER - RAM : POINTER - RAM + 4] = words(DATA)
    (tmp_path / "ram.bin").write_bytes(ram)
    (tmp_path / "vram.bin").write_bytes(bytes(0x20_0000))
    (tmp_path / "scratchpad.bin").write_bytes(bytes(0x4000))
    (tmp_path / "registers.bin").write_bytes(bytes(4 * len(REGISTERS)))
    return Snapshot(tmp_path)


def test_take_writes_every_memory(tmp_path):
    with ThreadedFake(base=BASE, size=0x300) as threaded:
        threaded.put(BASE, b"R" * 0x100 + b"V" * 0x100 + b"S" * 0x100)
        threaded.fake.regs = {name: index for index, name in enumerate(REGISTERS)}
        threaded.fake.mapping = [
            memory("vram", BASE + 0x100, 0x100),
            memory("vram", BASE, 0x100, "mirror"),
            memory("ram", BASE + 0x80, 0x80),
            memory("ram", BASE, 0x80),
            memory("sram", BASE + 0x200, 0x100),
        ]
        with Client.connect(port=threaded.fake.port) as client:
            snapshot = Snapshot.take(client, tmp_path / "taken")
    files = {path.name: path.read_bytes() for path in snapshot.folder.iterdir()}
    assert files == {
        "ram.bin": b"R" * 0x100,
        "vram.bin": b"V" * 0x100,
        "scratchpad.bin": b"S" * 0x100,
        "registers.bin": words(*range(len(REGISTERS))),
    }


def test_read_counts_from_the_start_of_ram(tmp_path):
    (tmp_path / "ram.bin").write_bytes(b"abcdef")
    assert Snapshot(tmp_path).read(RAM + 2, 3) == b"cde"


def test_commands_are_lines_of_hex():
    steps = Commands().write(DATA, b"\x01\xff").call(ADD, DATA, 16).call(ADD, traced=True)
    steps.read(DATA, 16).gather(POINTER, 4, 12, count=3, stride=0x250)
    steps.chain(POINTER, 8, 2, 12).keep().restore()
    assert steps.lines == [
        "write 8900000 01ff",
        "call 8804000 8900000 10",
        "trace 8804000",
        "read 8900000 10",
        "gather 8900100 4 250 3 c",
        "chain 8900100 8 2 c",
        "keep",
        "restore",
    ]


def test_runner_names_the_build_script(monkeypatch, tmp_path):
    monkeypatch.setenv(RUNNER_ENV, str(tmp_path / "none"))
    with pytest.raises(FileNotFoundError, match="--runner"):
        runner()


def test_replay_calls_the_code(made_up):
    steps = Commands().call(ADD, DATA, 2).read(DATA, 8).write(DATA, words(1)).call(ADD, DATA, 2)
    assert replay(made_up, steps.read(DATA, 8)).output == words(40, 42, 1, 3)
    assert made_up.read(DATA, 8) == words(40, 0)


def test_restore_brings_back_what_keep_set_aside(made_up):
    steps = Commands().write(DATA, words(7)).keep().call(ADD, DATA, 1).read(DATA, 8)
    assert replay(made_up, steps.restore().read(DATA, 8)).output == words(7, 8, 7, 0)


def test_gather_follows_a_pointer(made_up):
    steps = Commands().gather(POINTER, 0, 4, count=2, stride=0x100).gather(DATA, 0, 4)
    assert replay(made_up, steps).output == words(40, DATA, 0)


def test_chain_walks_a_list_to_its_end(made_up):
    second = DATA + 0x20
    steps = Commands().write(DATA + 4, words(second)).write(second, words(41, 0))
    assert replay(made_up, steps.chain(POINTER, 4, 3, 4)).output == words(40, 41, 0)


def test_trace_tells_what_a_call_touches(made_up):
    done = replay(made_up, Commands().call(ADD, DATA, 2, traced=True))
    assert done.reads == [range(DATA, DATA + 4)]
    assert done.writes == [range(DATA + 4, DATA + 8)]


def test_a_system_call_answers_zero(made_up):
    assert replay(made_up, Commands().call(ASK, DATA).read(DATA, 4)).output == words(0)


def test_an_error_names_the_line(made_up):
    with pytest.raises(RuntimeError, match=r"line 2: no such memory"):
        replay(made_up, Commands().read(DATA, 4).read(0x10, 4))


def test_a_call_that_never_returns_is_an_error(made_up):
    with pytest.raises(RuntimeError, match=r"line 1: did not return"):
        replay(made_up, Commands().call(HANG))
