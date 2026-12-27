# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import TracebackType

import psutil

StrPath = str | os.PathLike[str]

CACHE_ENV = "MODKIT_CACHE"
"""The variable that moves `cache_home`."""
CACHE = Path("~/.cache/modkit").expanduser()


def cache_home() -> Path:
    """Where modkit keeps lanes, cached states and builds: `$MODKIT_CACHE`, else
    `~/.cache/modkit`."""
    given = os.environ.get(CACHE_ENV)
    return Path(given) if given else CACHE


def lanes_root() -> Path:
    """Where each `Lane` keeps its HOME."""
    return cache_home() / "lanes"


def find_debuggers() -> list[int]:
    """Debugger ports of the PPSSPP processes on this machine outside a lane, read from their
    own sockets.

    PPSSPP silently takes a random port when its configured one is busy and saves that port
    back to ppsspp.ini, so the process is the only reliable source.
    """
    ports: set[int] = set()
    for proc in emulators():
        ports.update(_listening(proc))
    return sorted(ports)


def emulators() -> list[psutil.Process]:
    """The PPSSPP processes on this machine that no `Lane` owns."""
    found = []
    for proc in psutil.process_iter(["name", "cmdline"]):
        if "ppsspp" in (proc.info["name"] or "").lower() and not _in_lane(proc.info["cmdline"]):
            found.append(proc)
    return found


def _in_lane(cmdline: Sequence[str] | None) -> bool:
    """An argument points into a lane, of this process's cache or of the machine's usual one."""
    roots = tuple(f"{root}{os.sep}" for root in (lanes_root(), CACHE / "lanes"))
    return any(arg.startswith(roots) for arg in cmdline or ())


def _listening(proc: psutil.Process) -> set[int]:
    try:
        conns = proc.net_connections("tcp")
    except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
        return set()
    return {
        connection.laddr.port for connection in conns if connection.status == psutil.CONN_LISTEN
    }


def _wait_for_port(
    exit_reason: Callable[[], str | None], ports: Callable[[], Sequence[int]], timeout: float
) -> int:
    """The first port `ports` reports; `exit_reason` gives a message once the emulator died."""
    deadline = time.monotonic() + timeout
    while True:
        if (reason := exit_reason()) is not None:
            raise RuntimeError(reason)
        if found := ports():
            return found[0]
        if time.monotonic() > deadline:
            raise TimeoutError(
                f"PPSSPP opened no debugger port within {timeout:g}s; "
                "is RemoteDebuggerOnStartup = True in ppsspp.ini?"
            )
        time.sleep(0.1)


class LocalEmulator:
    """PPSSPP as a child process of this one.

    PPSSPP opens the debugger at startup only with `RemoteDebuggerOnStartup = True` in its
    ppsspp.ini. A `state` launch skips the cold boot: a PRX plugin runs only if the state was
    saved with it running.
    """

    host = "127.0.0.1"

    def __init__(
        self,
        binary: StrPath,
        game: StrPath | None = None,
        *,
        state: StrPath | None = None,
        args: Sequence[str] = (),
        log_file: StrPath | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.env = {**os.environ, **env} if env else None
        self.command = [
            os.fspath(binary),
            *(["-v", f"--log={os.fspath(log_file)}"] if log_file else []),
            *([f"--state={os.fspath(state)}"] if state else []),
            *args,
            *([os.fspath(game)] if game else []),
        ]
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.running():
            return
        self._proc = subprocess.Popen(
            self.command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=self.env,
        )

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def port(self, timeout: float = 30.0) -> int:
        """The debugger port, once the emulator listens on one."""
        if self._proc is None:
            raise RuntimeError("the emulator was not started")
        return _wait_for_port(self._exit_reason, self._ports, timeout)

    def _exit_reason(self) -> str | None:
        assert self._proc is not None
        code = self._proc.poll()
        return None if code is None else f"PPSSPP exited with code {code}"

    def _ports(self) -> list[int]:
        assert self._proc is not None
        try:
            proc = psutil.Process(self._proc.pid)
            return sorted(set().union(*map(_listening, [proc, *proc.children(True)])))
        except psutil.NoSuchProcess:
            return []

    def stop(self, grace: float = 3.0) -> None:
        """Terminate the emulator and its helpers, killing them after `grace` seconds."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        _signal(proc, signal.SIGTERM)
        try:
            proc.wait(grace)
        except subprocess.TimeoutExpired:
            _signal(proc, signal.SIGKILL if sys.platform != "win32" else signal.SIGTERM)
            proc.wait(grace)

    def __enter__(self) -> LocalEmulator:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        exc_traceback: TracebackType | None,
    ) -> None:
        self.stop()


def _signal(proc: subprocess.Popen[bytes], signal_number: int) -> None:
    if sys.platform == "win32":
        proc.terminate()
        return
    try:
        os.killpg(proc.pid, signal_number)
    except ProcessLookupError:
        pass


class DockerEmulator:
    """PPSSPP in the modkit's container (ppsspp/docker), driven through its `ppsspp-ctl`.

    `game` and `state` are paths inside the container. `ppsspp-ctl` pins the debugger port and
    reports ready only once the new process owns it.
    """

    def __init__(
        self,
        container: str = "ppsspp",
        *,
        game: str | None = None,
        state: str | None = None,
        host: str = "127.0.0.1",
        port: int = 12345,
        docker: str = "docker",
        tries: int = 4,
        settle: float = 2.5,
    ) -> None:
        """`settle` is how long a launch must survive to count, and the pause between tries."""
        self.container = container
        self.host = host
        self._port = port
        self._docker = docker
        self._launch = [
            *([f"--state={state}"] if state else []),
            *([f"--iso={game}"] if game else []),
        ]
        self._tries = tries
        self._settle = settle

    def _ctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self._docker, "exec", self.container, "ppsspp-ctl", *args],
            capture_output=True,
            text=True,
        )

    def start(self) -> None:
        """Start the emulator unless it already runs; that one may be anywhere in the game."""
        self._start("start")

    def restart(self) -> None:
        """Stop any running emulator and cold boot a new one."""
        self._start("restart")

    def _start(self, verb: str) -> None:
        # a Vulkan device pick on a virtual display can kill PPSSPP a second after it reports
        # ready, so check that it survived and relaunch if not
        last = ""
        for attempt in range(self._tries):
            result = self._ctl(verb, *self._launch)
            if result.returncode == 0:
                time.sleep(self._settle)
                if self.running():
                    return
                last = self.log()[-2000:]
            else:
                last = result.stdout + result.stderr
            self._ctl("stop")
            verb = "start"
            if attempt + 1 < self._tries:
                time.sleep(self._settle)
        raise RuntimeError(
            f"no live emulator in {self.container} after {self._tries} tries:\n{last}"
        )

    def running(self) -> bool:
        return self._ctl("status").stdout.startswith("running")

    def port(self, timeout: float = 30.0) -> int:
        """The pinned debugger port; `start()` returns only once it is open."""
        return self._port

    def stop(self) -> None:
        self._ctl("stop")

    def log(self) -> str:
        """The emulator's recent output."""
        return self._ctl("log").stdout

    def screenshot(self) -> bytes:
        """The container's display as a PNG; works where the debugger's screenshot does not."""
        command = [self._docker, "exec", self.container, "ppsspp-ctl", "screenshot"]
        return subprocess.run(command, capture_output=True, check=True).stdout

    def __enter__(self) -> DockerEmulator:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        exc_traceback: TracebackType | None,
    ) -> None:
        self.stop()
