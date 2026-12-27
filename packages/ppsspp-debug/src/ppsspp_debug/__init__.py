# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A typed client for PPSSPP's WebSocket debugger, blocking (`Client`) and asyncio (`AsyncClient`).

from ppsspp_debug import Client

with Client.connect() as ppsspp:
    ppsspp.read_u32(address)
    with ppsspp.watchpoint(address, 2) as hits:
        hit = hits.next(timeout=30)
        ppsspp.registers()
        ppsspp.resume()
"""

from ._client import AsyncClient, Stream
from ._errors import DebuggerError, Disconnected, NotStarted, Unsupported
from ._lane import AppEmulator, Lane, hold_lock
from ._launch import (
    CACHE_ENV,
    DockerEmulator,
    LocalEmulator,
    cache_home,
    emulators,
    find_debuggers,
)
from ._sync import Client, SyncStream
from ._types import (
    BUTTONS,
    Breakpoint,
    Button,
    CpuStatus,
    Event,
    FrameStats,
    GameEvent,
    GameInfo,
    Hit,
    Instruction,
    LogLine,
    Module,
    RawEvent,
    Resumed,
    Screenshot,
    Speed,
    Stepping,
    Thread,
    Watchpoint,
    parse_hit,
)

__all__ = [
    "BUTTONS",
    "CACHE_ENV",
    "AppEmulator",
    "AsyncClient",
    "Breakpoint",
    "Button",
    "Client",
    "CpuStatus",
    "DebuggerError",
    "Disconnected",
    "DockerEmulator",
    "Event",
    "FrameStats",
    "GameEvent",
    "GameInfo",
    "Hit",
    "Instruction",
    "Lane",
    "LocalEmulator",
    "LogLine",
    "Module",
    "NotStarted",
    "RawEvent",
    "Resumed",
    "Screenshot",
    "Speed",
    "Stepping",
    "Stream",
    "SyncStream",
    "Thread",
    "Unsupported",
    "Watchpoint",
    "cache_home",
    "emulators",
    "find_debuggers",
    "hold_lock",
    "parse_hit",
]
