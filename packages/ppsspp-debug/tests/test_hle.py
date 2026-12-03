# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The kernel's threads and modules (hle.thread.list, hle.module.list), typed."""

import pytest
from ppsspp_debug import DebuggerError, Module
from ppsspp_debug.testing import thread

DELAY, SEMA = 2, 3
PC, IMAGE = 0x1000_4000, 0x1000_8000


async def test_threads(client, fake):
    fake.threads = [
        thread("mhfu_lua_host", tid=7, wait_type=DELAY, pc=PC),
        thread("mhfu_lua_exec", tid=8, wait_type=SEMA),
        thread("user_main", tid=9, status=1),
    ]
    host, exec_thread, main = await client.threads()
    assert (host.id, host.name, host.pc, host.statuses, host.wait) == (
        7,
        "mhfu_lua_host",
        PC,
        ("wait",),
        "delay",
    )
    assert (exec_thread.wait, main.statuses, main.wait) == ("sema", ("running",), "none")


async def test_unknown_wait_type_keeps_its_number(client, fake):
    fake.threads = [thread("odd", wait_type=99)]
    assert [entry.wait for entry in await client.threads()] == ["99"]


async def test_modules(client, fake):
    fake.modules = [{"name": "mhfu_framework", "address": IMAGE, "size": 0x8F000, "isActive": True}]
    assert await client.modules() == [Module("mhfu_framework", IMAGE, 0x8F000, True)]


async def test_before_the_game(client, fake):
    fake.game = None
    fake.threads = [thread("early")]
    assert await client.threads() == []
    with pytest.raises(DebuggerError, match="CPU not active"):
        await client.modules()
