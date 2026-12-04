# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A running game: launch or attach to PPSSPP, read it through typed views, press its buttons.

    with Session.launch(cold=True) as s:      # MHFU_* environment, see Launcher
        s.game.screen_state
        s.press("cross")
        s.wait(lambda: s.game.scene == addresses.SCENE_MAIN_MENU, 30, "the main menu")

Every wait in `mhfu_live` goes through `Session.now`/`Session.sleep`, so tests can swap the clock.
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TypeVar

import psutil
from mhfu import inject
from mhfu.memory import Live
from mhfu.structs import Game
from ppsspp_debug import (
    AppEmulator,
    Button,
    Client,
    DockerEmulator,
    Lane,
    LocalEmulator,
    emulators,
    find_debuggers,
)

__all__ = ["DOCKER_STICK", "LAUNCHER_ENV", "Launcher", "POLL", "Session", "USEC_WRAP"]

T = TypeVar("T")
Emulator = LocalEmulator | AppEmulator | DockerEmulator

POLL = 0.1  # seconds between reads; every read stops the CPU, so faster polling stalls the game
DOCKER_STICK = "/config/ppsspp/PSP"
"""Where the container sees the memory stick the host reaches as `Launcher.stick()`."""
USEC_WRAP = 1 << 32
"""PPSSPP's `usec`, the emulated clock in microseconds, wraps at 32 bits (about 71.6 min)."""

# PPSSPP binaries tried, in order, when MHFU_PPSSPP is unset
BINARIES = (
    "~/.cache/modkit/ppsspp/src/build/PPSSPPSDL.app/Contents/MacOS/PPSSPPSDL",  # ppsspp/build.sh
    "PPSSPPSDL",
    "PPSSPPQt",
    "ppsspp",
    "/Applications/PPSSPPSDL.app/Contents/MacOS/PPSSPPSDL",
)

_KIND_ENV = "MHFU_LAUNCHER"
_PPSSPP_ENV = "MHFU_PPSSPP"
_ISO_ENV = "MHFU_ISO"
_CONTAINER_ENV = "MHFU_CONTAINER"
_DOCKER_ENV = "MHFU_DOCKER"
LAUNCHER_ENV = (_KIND_ENV, _PPSSPP_ENV, _ISO_ENV, _CONTAINER_ENV, _DOCKER_ENV, inject.LANE_ENV)
"""The environment variables `Launcher.from_env` reads."""


@dataclass(frozen=True)
class Launcher:
    """How to start PPSSPP. Paths are as the emulator sees them: inside the container for docker.

    Environment defaults: MHFU_LAUNCHER (local or docker), MHFU_PPSSPP (binary), MHFU_ISO
    (without it, docker boots the first image in /iso), MHFU_CONTAINER, MHFU_DOCKER (the CLI),
    MHFU_LANE (a local `Lane`: its own hidden PPSSPP, stick and port).
    """

    docker: bool = False
    ppsspp: str | None = None
    iso: str | None = None
    container: str = "ppsspp"
    docker_cli: str = "docker"
    lane: int | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Launcher:
        env = os.environ if env is None else env
        launcher = env.get(_KIND_ENV, "local")
        if launcher not in ("local", "docker"):
            raise ValueError(f"{_KIND_ENV} is {launcher!r}, not local or docker")
        return cls(
            docker=launcher == "docker",
            ppsspp=env.get(_PPSSPP_ENV),
            iso=env.get(_ISO_ENV),
            container=env.get(_CONTAINER_ENV, "ppsspp"),
            docker_cli=env.get(_DOCKER_ENV, "docker"),
            lane=lane_info.number if (lane_info := inject.lane(env)) else None,
        )

    def binary(self) -> str:
        """The local PPSSPP binary: MHFU_PPSSPP, else the first of BINARIES found."""
        for name in [self.ppsspp] if self.ppsspp else BINARIES:
            name = os.path.expanduser(name)
            found = shutil.which(name) or (name if Path(name).is_file() else None)
            if found:
                return found
        raise FileNotFoundError(f"no PPSSPP binary at {self.ppsspp or BINARIES}; set {_PPSSPP_ENV}")

    def stick(self) -> Path:
        """The memory stick (the PSP folder) this launcher's emulator uses, as this process sees
        it: the lane's, else `inject.memstick()`."""
        return Lane(self.lane).stick if self.lane is not None else inject.memstick()

    def seen(self, path: str | os.PathLike[str]) -> Path:
        """`path` as the emulator sees it: under the stick, in the container's mount for docker."""
        if self.docker:
            with suppress(ValueError):
                return Path(DOCKER_STICK) / Path(path).relative_to(self.stick())
        return Path(path)

    def docker_emulator(self, state: str | os.PathLike[str] | None = None) -> DockerEmulator:
        path = os.fspath(state) if state is not None else None
        return DockerEmulator(self.container, game=self.iso, state=path, docker=self.docker_cli)

    def local_emulator(
        self, state: str | os.PathLike[str] | None = None
    ) -> LocalEmulator | AppEmulator:
        """PPSSPP on this machine, in its lane if it has one (whose own image serves without
        MHFU_ISO); `state` loads at launch and skips the cold boot."""
        lane = Lane(self.lane) if self.lane is not None else None
        iso = self.iso or (lane.game if lane and lane.game.exists() else None)
        if iso is None:
            raise FileNotFoundError("no game image; set MHFU_ISO or pass iso=")
        if lane is not None:
            return lane.prepare(iso).emulator(self.binary(), state=state)
        return LocalEmulator(self.binary(), iso, state=state)

    def stop(self) -> int:
        """Stop the container's emulator, this lane's, or every PPSSPP on this machine outside a
        lane; returns how many."""
        if self.lane is not None:
            return Lane(self.lane).stop()
        if self.docker:
            emulator = DockerEmulator(self.container, docker=self.docker_cli)
            running = emulator.running()
            emulator.stop()
            return int(running)
        return stop_local()


def stop_local(grace: float = 3.0) -> int:
    """Terminate every PPSSPP process of this user outside a lane, killing those alive after
    `grace` s."""
    stopped = []
    for process in emulators():
        try:
            process.terminate()
            stopped.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(stopped, timeout=grace)
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    return len(stopped)


class Session:
    """A connected game: `game` reads and writes memory, `press` sends input.

    With `stop_on_exit`, closing also stops the emulator this session started.
    """

    def __init__(
        self, client: Client, emulator: Emulator | None = None, *, stop_on_exit: bool = False
    ) -> None:
        self.client = client
        self.emulator = emulator
        self.stop_on_exit = stop_on_exit
        self.mem = Live(client)
        self.game = Game(self.mem)
        self._clock: int | None = None
        self._clock_read = 0

    @classmethod
    def attach(
        cls,
        port: int | None = None,
        host: str = "127.0.0.1",
        *,
        timeout: float = 30.0,
        wait_for_game: bool = True,
    ) -> Session:
        """Connect to a running PPSSPP; without a port, the one on this machine."""
        client = Client.connect(host, port, timeout=timeout)
        try:
            if wait_for_game:
                # the debugger answers before the game has booted, and RAM is garbage until then
                client.wait_for_game(timeout)
        except BaseException:
            client.close()
            raise
        return cls(client)

    @classmethod
    def launch(
        cls,
        launcher: Launcher | None = None,
        *,
        state: str | os.PathLike[str] | None = None,
        cold: bool = False,
        timeout: float = 60.0,
        stop_on_exit: bool = True,
    ) -> Session:
        """Start the game, or attach to the one running.

        `cold` restarts a running emulator, since plugins load on a cold boot. A `state` launch
        always restarts, because PPSSPP reads it at startup only; it skips the cold boot, so a
        plugin runs only if the state was saved with it running.
        """
        launcher = launcher or Launcher.from_env()
        fresh = cold or state is not None
        owned = True
        emulator: Emulator
        if launcher.docker:
            docker = launcher.docker_emulator(state)
            if fresh:
                docker.restart()
            else:
                owned = not docker.running()
                docker.start()
            emulator = docker
        else:
            lane = Lane(launcher.lane) if launcher.lane is not None else None
            if ports := lane.debuggers() if lane else find_debuggers():
                if not fresh:
                    one = lane is not None or len(ports) == 1
                    return cls.attach(ports[0] if one else None, timeout=timeout)
                launcher.stop()
            emulator = launcher.local_emulator(state)
            emulator.start()
        try:
            session = cls.attach(emulator.port(timeout), emulator.host, timeout=timeout)
        except BaseException:
            if owned:
                emulator.stop()
            raise
        session.emulator = emulator if owned else None
        session.stop_on_exit = stop_on_exit
        return session

    def close(self) -> None:
        """Disconnect, and stop the emulator if this session started it and `stop_on_exit`."""
        self.client.close()
        if self.emulator is not None and self.stop_on_exit:
            self.emulator.stop()

    def __enter__(self) -> Session:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def port(self) -> int:
        return self.client.port

    def press(self, button: Button, frames: int = 5) -> None:
        """Hold `button` for `frames` emulated frames; returns once it is released."""
        self.client.press(button, frames)

    def emulated(self) -> float:
        """Emulated seconds, continuous within this session across `usec` wraps and loads.

        Each reading is taken as the one nearest the last, so read at least every 35 emulated
        minutes; a state loaded from less than that back reads as time going back.
        """
        reading = self.client.evaluate("usec")
        if self._clock is None:
            self._clock = reading
        else:
            half = USEC_WRAP // 2
            self._clock += (reading - self._clock_read + half) % USEC_WRAP - half
        self._clock_read = reading
        return self._clock / 1e6

    @staticmethod
    def now() -> float:
        return time.monotonic()

    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(seconds)

    def wait(self, done: Callable[[], T], timeout: float, what: str, poll: float = POLL) -> T:
        """Poll `done` until it returns something truthy, and return that."""
        deadline = self.now() + timeout
        while True:
            if value := done():
                return value
            if self.now() >= deadline:
                raise TimeoutError(f"no {what} within {timeout:g}s")
            self.sleep(poll)

    def holds(self, done: Callable[[], object], seconds: float, poll: float = POLL) -> bool:
        """True if `done` stays truthy for `seconds`; False at the first read that is not."""
        end = self.now() + seconds
        while True:
            if not done():
                return False
            if self.now() >= end:
                return True
            self.sleep(poll)

    def press_until(
        self,
        done: Callable[[], T],
        what: str,
        button: Button = "cross",
        *,
        frames: int = 5,
        attempts: int = 12,
        window: float = 0.9,
    ) -> T:
        """Press `button` until `done` returns something truthy, and return that.

        Menus swallow a press sent while they animate or debounce, so a single press is never
        enough: each press gets `window` seconds to take before the next.
        """
        for _ in range(attempts):
            if value := done():
                return value
            self.press(button, frames)
            try:
                return self.wait(done, window, what)
            except TimeoutError:
                continue
        if value := done():
            return value
        raise TimeoutError(f"no {what} after {attempts} {button} presses")
