# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A fake PPSSPP debugger for tests, with the real one's quirks.

    async with FakePPSSPP() as fake:
        async with AsyncClient.connect(port=fake.port) as ppsspp:
            ...

`ThreadedFake` serves one on its own loop thread, for a blocking client.

Quirks it keeps: cpu.stepping and cpu.resume answer with a broadcast instead of a reply, errors
come back with the request's ticket, an unknown event is an error, cpu.stepping on a stopped CPU
does nothing, log lines held while the log was switched off arrive when it is switched on,
gpu.stats.get never answers while stopped, and input.buttons.press answers only once the button
is released. Like stock PPSSPP 1.20.4, a breakpoint stop comes without its reason, and the log
goes only to the newest connection and stops for all when any closes.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from types import TracebackType
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request

from ._errors import NotStarted

__all__ = ["FakePPSSPP", "ThreadedFake", "thread"]

Handler = Callable[[ServerConnection, dict[str, Any]], Awaitable[None]]

# one transparent pixel, enough to stand in for a frame
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


class FakePPSSPP:
    """A PPSSPP debugger server on a free local port, with `size` bytes of memory at `base`.

    `patched` makes it the modkit's PPSSPP build instead of stock 1.20.4: stops say why, the
    log goes to every connection, and it has game.speed.get/set and the savestate commands.
    `hit_events` makes it a newer PPSSPP instead: the same without savestates, plus a
    cpu.breakpoint.hit for every hit and the hit on each stop. `handshake_delay` stalls each
    WebSocket upgrade, as PPSSPP's startup phone-home does.
    """

    def __init__(
        self,
        *,
        base: int = 0x1000_0000,
        size: int = 0x1_0000,
        patched: bool = False,
        hit_events: bool = False,
        handshake_delay: float = 0.0,
    ) -> None:
        self.base = base
        self.hit_events = hit_events
        self._fixed = patched or hit_events
        self.memory = bytearray(size)
        self.patched = patched
        self.handshake_delay = handshake_delay
        self.stepping = False
        self.pc = base
        self.ticks = 0
        self.regs: dict[str, int] = {"zero": 0, "a0": 0, "a1": 0, "ra": 0, "sp": 0}
        self.game: dict[str, str] | None = {"id": "TEST00000", "version": "1.00", "title": "Test"}
        self.cpu_started = True
        """False: requests that need the CPU (memory, evaluate, stepping) answer NotStarted."""
        self.breakpoints: dict[int, dict[str, Any]] = {}
        self.watchpoints: dict[tuple[int, int], dict[str, Any]] = {}
        self.speed = 60
        """The frame rate frame_stats reports."""
        self.percent: int | None = None
        self.fast_forward = False
        self.states: dict[str, bytes] = {}
        self.threads: list[dict[str, Any]] = []
        """hle.thread.list's entries, as PPSSPP sends them (`thread()` makes one)."""
        self.modules: list[dict[str, Any]] = []
        """hle.module.list's entries, as PPSSPP sends them."""
        self.mapping: list[dict[str, Any]] = []
        """memory.mapping's ranges, as PPSSPP sends them; their addresses lie in `memory`."""
        self.received: list[dict[str, Any]] = []
        self.port = 0
        self.connections: list[ServerConnection] = []
        self._config: dict[ServerConnection, dict[str, bool]] = {}
        self._log_owner: ServerConnection | None = None
        self._server: Server | None = None
        self._held: dict[ServerConnection, list[dict[str, Any]]] = {}
        self._hits = 0
        self._table = self._handlers()

    async def __aenter__(self) -> FakePPSSPP:
        self._server = await serve(
            self._serve, "127.0.0.1", self.port, process_request=self._handshake
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        exc_traceback: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handshake(self, conn: ServerConnection, request: Request) -> None:
        await asyncio.sleep(self.handshake_delay)

    @property
    def disallowed(self) -> dict[str, bool]:
        """The broadcast switches of the first open connection."""
        return self._config[self.connections[0]]

    async def _serve(self, websocket: ServerConnection) -> None:
        self.connections.append(websocket)
        kinds = ["logger", "game", "input", "stepping"] + ["breakpoint"] * self.hit_events
        self._config[websocket] = dict.fromkeys(kinds, False)
        self._held[websocket] = []
        if not self._fixed:
            self._log_owner = websocket
        try:
            async for raw in websocket:
                msg = json.loads(raw)
                self.received.append(msg)
                handler = self._table.get(msg["event"])
                if handler is None:
                    await self._fail(websocket, msg, "Bad message: unknown event")
                elif not self.cpu_started and _needs_cpu(msg["event"]):
                    await self._fail(websocket, msg, NotStarted.MESSAGE)
                else:
                    await handler(websocket, msg)
        except ConnectionClosed:
            pass
        finally:
            self.connections.remove(websocket)
            del self._config[websocket], self._held[websocket]
            self._log_owner = None

    # what tests drive

    async def broadcast(self, msg: dict[str, Any]) -> None:
        """Send an event to every client that has not switched its kind off."""
        name = msg["event"]
        switch = {
            "log": "logger",
            "cpu.stepping": "stepping",
            "cpu.resume": "stepping",
            "cpu.breakpoint.hit": "breakpoint",
        }.get(name, name.partition(".")[0])
        if switch == "logger":
            owners = self.connections if self._fixed else [self._log_owner]
            for websocket in [owner for owner in owners if owner is not None]:
                if self._config[websocket]["logger"]:
                    self._held[websocket] = [*self._held[websocket], msg][-1024:]
                else:
                    await websocket.send(json.dumps(msg))
            return
        for websocket in list(self.connections):
            if not self._config[websocket].get(switch, False):
                await websocket.send(json.dumps(msg))

    async def log(self, message: str, channel: str = "MEMMAP") -> None:
        await self.broadcast(
            {
                "event": "log",
                "timestamp": "00:00:000",
                "header": "",
                "message": message + "\n",
                "level": 1,
                "channel": channel,
            }
        )

    async def stop(
        self, reason: str | None = None, related: int = 0, hit: dict[str, Any] | None = None
    ) -> None:
        """Enter stepping, as a breakpoint or a pause does."""
        self.stepping = True
        self.pc = related if reason == "cpu.breakpoint" else self.pc
        msg: dict[str, Any] = {"event": "cpu.stepping", "pc": self.pc, "ticks": self.ticks}
        if reason is not None:
            msg |= {"reason": reason, "relatedAddress": related}
        if hit is not None:
            msg["hit"] = hit
        await self.broadcast(msg)

    async def _stop_at(self, reason: str, related: int, hit: dict[str, Any]) -> None:
        """A breakpoint stop, with as much as this PPSSPP says about it."""
        if not self._fixed:
            return await self.stop()
        await self.stop(reason, related, hit if self.hit_events else None)

    async def _hit(self, hit: dict[str, Any]) -> None:
        self._hits += 1
        await self.broadcast({"event": "cpu.breakpoint.hit", "sequence": self._hits, "hit": hit})

    async def execute(self, pc: int) -> None:
        """Run the instruction at `pc`, tripping a breakpoint there."""
        self.pc, self.ticks = pc, self.ticks + 1
        breakpoint_entry = self.breakpoints.get(pc)
        if breakpoint_entry is None or self.stepping:
            return
        hit = {
            "kind": "exec",
            "pc": pc,
            "address": pc,
            "logged": breakpoint_entry["log"],
            "paused": breakpoint_entry["enabled"],
            "breakpoint": {"start": pc, "end": pc},
        }
        if self.hit_events:
            await self._hit(hit)
        if breakpoint_entry["log"]:
            text = (
                f": {breakpoint_entry['logFormat']}"
                if breakpoint_entry.get("logFormat")
                else " (z_un_test)"
            )
            await self.log(f"BKP PC={pc:08x}{text}", "JIT")
        if breakpoint_entry["enabled"]:
            await self._stop_at("cpu.breakpoint", pc, hit)

    async def access(self, address: int, size: int = 4, *, write: bool = True, pc: int = 0) -> None:
        """A memory access by the game at `pc`, tripping a watchpoint that covers it."""
        self.pc, self.ticks = pc or self.pc, self.ticks + 1
        for (start, length), watchpoint_entry in self.watchpoints.items():
            if (
                not (start <= address < start + length)
                or not watchpoint_entry["write" if write else "read"]
            ):
                continue
            hit = {
                "kind": "memory",
                "pc": self.pc,
                "address": address,
                "logged": watchpoint_entry["log"],
                "paused": watchpoint_entry["enabled"],
                "size": size,
                "access": "write" if write else "read",
                "source": "CPU",
                "breakpoint": {"start": start, "end": start + length},
            }
            if self.hit_events and not self.stepping:
                await self._hit(hit)
            if watchpoint_entry["log"]:
                kind = f"{'Write' if write else 'Read'}{size * 8}(CPU) at {address:08x}"
                text = (
                    f": {watchpoint_entry['logFormat']}"
                    if watchpoint_entry.get("logFormat")
                    else f" (data), PC={self.pc:08x} (z_un_test)"
                )
                await self.log(f"CHK {kind}{text}")
            if watchpoint_entry["enabled"] and not self.stepping:
                await self._stop_at("memory.breakpoint", start, hit)

    # protocol

    async def _reply(self, websocket: ServerConnection, msg: dict[str, Any], **data: Any) -> None:
        out = {"event": msg["event"], **data}
        if "ticket" in msg:
            out["ticket"] = msg["ticket"]
        await websocket.send(json.dumps(out))

    async def _fail(self, websocket: ServerConnection, msg: dict[str, Any], message: str) -> None:
        out: dict[str, Any] = {"event": "error", "message": message, "level": 2}
        if "ticket" in msg:
            out["ticket"] = msg["ticket"]
        await websocket.send(json.dumps(out))

    def _span(self, address: int, size: int) -> slice | None:
        start = address - self.base
        return (
            slice(start, start + size) if 0 <= start and start + size <= len(self.memory) else None
        )

    def _handlers(self) -> dict[str, Handler]:
        handlers: dict[str, Handler] = {
            "version": self._version,
            "broadcast.config.set": self._broadcast_config,
            "memory.read": self._read,
            "memory.write": self._write,
            "memory.readString": self._read_string,
            "memory.disasm": self._disasm,
            "memory.mapping": self._mapping,
            "cpu.status": self._status,
            "cpu.stepping": self._pause,
            "cpu.resume": self._resume,
            "cpu.stepInto": self._step,
            "cpu.stepOver": self._step,
            "cpu.stepOut": self._step,
            "cpu.runUntil": self._step,
            "cpu.getAllRegs": self._all_regs,
            "cpu.getReg": self._get_reg,
            "cpu.setReg": self._set_reg,
            "cpu.evaluate": self._evaluate,
            "cpu.breakpoint.add": self._add_breakpoint,
            "cpu.breakpoint.remove": self._remove_breakpoint,
            "cpu.breakpoint.list": self._list_breakpoints,
            "memory.breakpoint.add": self._add_watchpoint,
            "memory.breakpoint.remove": self._remove_watchpoint,
            "memory.breakpoint.list": self._list_watchpoints,
            "input.buttons.send": self._ok,
            "input.buttons.press": self._press,
            "input.analog.send": self._ok,
            "game.status": self._game_status,
            "hle.thread.list": self._thread_list,
            "hle.module.list": self._module_list,
            "game.reset": self._ok,
            "gpu.stats.get": self._stats,
            "gpu.buffer.screenshot": self._screenshot,
        }
        for width in (8, 16, 32):
            handlers[f"memory.read_u{width}"] = self._read_int
            handlers[f"memory.write_u{width}"] = self._write_int
        if self._fixed:
            handlers |= {"game.speed.get": self._speed, "game.speed.set": self._speed}
        if self.patched:
            handlers |= {"savestate.save": self._save_state, "savestate.load": self._load_state}
            handlers["screenshot.save"] = self._save_screenshot
        return handlers

    async def _ok(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg)

    async def _version(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        version = "newer-fake" if self.hit_events else "v1.20.4-fake"
        await self._reply(websocket, msg, name="PPSSPP", version=version)

    async def _broadcast_config(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        disallowed = msg.get("disallowed", {})
        for key in disallowed:
            if key not in self._config[websocket]:
                return await self._fail(
                    websocket, msg, f"Unsupported 'disallowed' object key '{key}'"
                )
        self._config[websocket] |= disallowed
        await self._reply(websocket, msg, disallowed=self._config[websocket])
        if not self._config[websocket]["logger"]:
            held, self._held[websocket] = self._held[websocket], []
            for line in held:
                await websocket.send(json.dumps(line))

    async def _read(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        span = self._span(msg["address"], msg["size"])
        if span is None:
            return await self._fail(websocket, msg, "Invalid address or size")
        await self._reply(websocket, msg, base64=base64.b64encode(self.memory[span]).decode())

    async def _write(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        data = base64.b64decode(msg["base64"])
        span = self._span(msg["address"], len(data))
        if span is None:
            return await self._fail(websocket, msg, "Invalid address or size")
        self.memory[span] = data
        await self._reply(websocket, msg)

    async def _read_int(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        width = int(msg["event"].rpartition("u")[2]) // 8
        span = self._span(msg["address"], width)
        if span is None:
            return await self._fail(websocket, msg, "Invalid address")
        await self._reply(websocket, msg, value=int.from_bytes(self.memory[span], "little"))

    async def _write_int(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        width = int(msg["event"].rpartition("u")[2]) // 8
        span = self._span(msg["address"], width)
        if span is None:
            return await self._fail(websocket, msg, "Invalid address")
        self.memory[span] = int(msg["value"]).to_bytes(width, "little")
        await self._reply(websocket, msg, value=msg["value"])

    async def _read_string(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        span = self._span(msg["address"], 1)
        if span is None:
            return await self._fail(websocket, msg, "Invalid address")
        raw = self.memory[span.start :].split(b"\0", 1)[0]
        await self._reply(websocket, msg, value=raw.decode())

    async def _disasm(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        start = msg["address"]
        lines = [
            {
                "type": "opcode",
                "address": start + 4 * index,
                "addressSize": 4,
                "encoding": 0,
                "name": "nop",
                "params": "",
            }
            for index in range(msg.get("count", 1))
        ]
        await self._reply(websocket, msg, range={"start": start}, branchGuides=[], lines=lines)

    async def _mapping(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, ranges=self.mapping)

    async def _status(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(
            websocket, msg, stepping=self.stepping, paused=False, pc=self.pc, ticks=self.ticks
        )

    async def _pause(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if not self.stepping:
            await self.stop()

    async def _resume(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if not self.stepping:
            return await self._fail(websocket, msg, "CPU not stepping")
        self.stepping = False
        await self.broadcast({"event": "cpu.resume"})

    async def _step(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if not self.stepping:
            return await self._fail(websocket, msg, "CPU currently running (cpu.stepping first)")
        self.pc = msg.get("address", self.pc + 4)
        await self.stop()

    async def _all_regs(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        names = [*self.regs, "pc"]
        values = [*self.regs.values(), self.pc]
        category = {"id": 0, "name": "GPR", "registerNames": names, "uintValues": values}
        await self._reply(
            websocket, msg, categories=[category | {"floatValues": ["0"] * len(names)}]
        )

    async def _get_reg(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["name"] not in self.regs:
            return await self._fail(websocket, msg, "Invalid 'name' parameter")
        await self._reply(websocket, msg, category=0, register=0, uintValue=self.regs[msg["name"]])

    async def _set_reg(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if not self.stepping:
            return await self._fail(websocket, msg, "CPU currently running (cpu.stepping first)")
        value = msg["value"]
        self.regs[msg["name"]] = value if isinstance(value, int) else int(float(value))
        await self._reply(websocket, msg, category=0, register=0, uintValue=self.regs[msg["name"]])

    async def _evaluate(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, uintValue=int(msg["expression"], 0), floatValue="0")

    async def _add_breakpoint(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        self.breakpoints[msg["address"]] = {
            "address": msg["address"],
            "enabled": msg.get("enabled", True),
            "log": msg.get("log", False),
            "condition": msg.get("condition"),
            "logFormat": msg.get("logFormat"),
            "symbol": None,
            "code": "nop",
        }
        await self._reply(websocket, msg)

    async def _remove_breakpoint(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        self.breakpoints.pop(msg["address"], None)
        await self._reply(websocket, msg)

    async def _list_breakpoints(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, breakpoints=list(self.breakpoints.values()))

    async def _add_watchpoint(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        key = (msg["address"], msg["size"])
        self.watchpoints[key] = {
            "address": msg["address"],
            "size": msg["size"],
            "enabled": msg.get("enabled", True),
            "log": msg.get("log", False),
            "read": msg.get("read", False),
            "write": msg.get("write", False),
            "change": msg.get("change", False),
            "condition": msg.get("condition"),
            "logFormat": msg.get("logFormat"),
            "symbol": None,
        }
        await self._reply(websocket, msg)

    async def _remove_watchpoint(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        self.watchpoints.pop((msg["address"], msg["size"]), None)
        await self._reply(websocket, msg)

    async def _list_watchpoints(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, breakpoints=list(self.watchpoints.values()))

    async def _press(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        async def release() -> None:
            await asyncio.sleep(msg.get("duration", 1) / 60)
            await self._reply(websocket, msg)

        asyncio.get_running_loop().create_task(release())

    async def _thread_list(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, threads=self.threads if self.game else [])

    async def _module_list(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if self.game is None:
            return await self._fail(websocket, msg, "CPU not active")
        await self._reply(websocket, msg, modules=self.modules)

    async def _game_status(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        await self._reply(websocket, msg, game=self.game, paused=False)

    async def _stats(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if not self.stepping:
            rate = {"actual": 59.94 * self.speed / 60, "target": 59.94}
            await self._reply(websocket, msg, fps=rate, vblanksPerSecond=rate, info="", timing={})

    async def _screenshot(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        uri = "data:image/png;base64," + base64.b64encode(_PNG).decode()
        await self._reply(websocket, msg, width=1, height=1, uri=uri)

    async def _save_screenshot(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        try:
            Path(msg["path"]).write_bytes(_PNG)
        except OSError:
            return await self._fail(websocket, msg, "Could not write the file")
        await self._reply(websocket, msg)

    async def _save_state(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        self.states[msg["path"]] = bytes(self.memory)
        await self._reply(websocket, msg)

    async def _load_state(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["path"] not in self.states:
            return await self._fail(websocket, msg, "Failed to load state")
        self.memory[:] = self.states[msg["path"]]
        await self._reply(websocket, msg)

    async def _speed(self, websocket: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["event"] == "game.speed.set":
            self.fast_forward = msg.get("fastForward", self.fast_forward)
            self.percent = msg.get("percent", self.percent)
            self.speed = 60 * (self.percent or 100) // 100
        limit = 0 if self.fast_forward else self.speed
        state = {"fastForward": self.fast_forward, "percent": self.percent, "limitFps": limit}
        await self._reply(websocket, msg, **state)


def _needs_cpu(event: str) -> bool:
    """PPSSPP answers this event only once the CPU runs."""
    return event.startswith("memory.") or event in ("cpu.evaluate", "cpu.stepping", "cpu.resume")


def thread(
    name: str, *, tid: int = 1, wait_type: int = 0, pc: int = 0, status: int = 4
) -> dict[str, Any]:
    """An hle.thread.list entry: a thread waiting (status 4) on `wait_type`, PPSSPP's number."""
    names = ("running", "ready", "wait", "suspend", "dormant", "dead")
    return {
        "id": tid,
        "name": name,
        "status": status,
        "statuses": [label for bit, label in enumerate(names) if status & (1 << bit)],
        "pc": pc,
        "entry": pc,
        "initialStackSize": 0x1000,
        "currentStackSize": 0x1000,
        "priority": 0x18,
        "waitType": wait_type,
        "isCurrent": False,
    }


def _poll(test: Callable[[], bool], timeout: float) -> bool:
    """Whether `test` held within `timeout` seconds, checked every 5 ms."""
    deadline = time.monotonic() + timeout
    while not test():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


class ThreadedFake:
    """A `FakePPSSPP` on its own loop thread, so a blocking client can talk to it.

    `fake` is the server to run, else one is made from `options` (`base`, `size`, ...).
    `timeout` bounds `run`; None waits as long as it takes. Memory helpers take absolute
    addresses.
    """

    def __init__(
        self, fake: FakePPSSPP | None = None, *, timeout: float | None = None, **options: Any
    ) -> None:
        self.timeout = timeout
        self.fake = fake if fake is not None else FakePPSSPP(**options)
        self.tripped: list[dict[str, Any]] = []
        """The breakpoint each `trip` found armed."""
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.run(self.fake.__aenter__())

    def run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        """Run a coroutine on the loop thread and wait for it."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=self.timeout)

    def close(self) -> None:
        """Stop the fake and its loop thread."""
        self.run(self.fake.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=self.timeout)
        self.loop.close()

    def __enter__(self) -> ThreadedFake:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def put(self, address: int, data: bytes) -> None:
        """Write `data` into the fake's memory at `address`."""
        offset = address - self.fake.base
        self.fake.memory[offset : offset + len(data)] = data

    def get(self, address: int, size: int) -> bytes:
        """Read `size` bytes of the fake's memory at `address`."""
        offset = address - self.fake.base
        return bytes(self.fake.memory[offset : offset + size])

    def events(self) -> list[str]:
        """The event of every request the fake received, in order."""
        return [message["event"] for message in self.fake.received]

    def until(self, test: Callable[[], bool], timeout: float = 5.0) -> None:
        """Wait until `test` holds, or fail after `timeout` seconds."""
        assert _poll(test, timeout), "timed out"

    def watch(
        self, ready: Callable[[], bool], action: Callable[[], None], timeout: float = 5.0
    ) -> threading.Thread:
        """Call `action` on a thread once `ready()` holds, giving up after `timeout` seconds."""

        def wait_then_act() -> None:
            if _poll(ready, timeout):
                action()

        thread = threading.Thread(target=wait_then_act, daemon=True)
        thread.start()
        return thread

    def trip(self, address: int, timeout: float = 5.0) -> threading.Thread:
        """Execute `address` as soon as the code under test arms a breakpoint there."""

        def execute() -> None:
            self.tripped.append(dict(self.fake.breakpoints[address]))
            self.run(self.fake.execute(address))

        return self.watch(lambda: address in self.fake.breakpoints, execute, timeout)
