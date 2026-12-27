# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Several PPSSPPs on one machine, each with its own memory stick, debugger port and game image.

PPSSPP keeps its memory stick in `$HOME/.config/ppsspp` on macOS and Linux, so a lane is a HOME
of its own. On macOS a lane starts through LaunchServices, never takes focus, and is hidden once
its window is up (`open -j` alone leaves a cold boot's window on screen). A process
started that way cannot read ~/Desktop, ~/Documents or ~/Downloads without a permission prompt
nobody sees (PPSSPP reports the game as an empty file), so the lane boots its own clone of the
game image.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType

import psutil

from ._launch import LocalEmulator, StrPath, _listening, _wait_for_port, lanes_root

PORT = 45100
"""Lane n listens on PORT + n."""
STICK = Path("~/.config/ppsspp/PSP").expanduser()
"""The memory stick a lane is cloned from."""
LOCK_NAME = "lane.lock"
"""The file in a lane's home that `Lane.lock` takes."""
CLONED = ("SAVEDATA", "PLUGINS", "PPSSPP_STATE")
SETTINGS = {
    "RemoteDebuggerOnStartup": "True",
    "PauseOnLostFocus": "False",
    "PauseWhenMinimized": "False",
    "FileLogging": "False",
}
"""Set in a lane's ini on every start; a lane cloned from a debug-logging stick wrote GBs of
`SYSTEM/DUMP/log.txt` per session."""


@dataclass(frozen=True)
class Lane:
    number: int
    root: Path = field(default_factory=lanes_root)

    @property
    def home(self) -> Path:
        return self.root / str(self.number)

    @property
    def stick(self) -> Path:
        return self.home / ".config/ppsspp/PSP"

    @property
    def port(self) -> int:
        return PORT + self.number

    @property
    def game(self) -> Path:
        return self.home / "game.iso"

    def prepare(self, game: StrPath, stick: StrPath = STICK, *, fresh: bool = False) -> Lane:
        """Clone in the game image and the stick's saves, plugins and states, once (again with
        `fresh`); set the ini every time, since PPSSPP rewrites it on exit."""
        src = Path(stick).expanduser()
        (self.stick / "SYSTEM").mkdir(parents=True, exist_ok=True)
        if fresh or not self.game.exists():
            _clone(Path(game), self.game)
        for name in CLONED:
            if (src / name).exists() and (fresh or _empty(self.stick / name)):
                _clone(src / name, self.stick / name)
        controls = self.stick / "SYSTEM/controls.ini"
        if (src / "SYSTEM/controls.ini").exists() and (fresh or not controls.exists()):
            _clone(src / "SYSTEM/controls.ini", controls)
        ini = self.stick / "SYSTEM/ppsspp.ini"
        base = ini if ini.exists() and not fresh else src / "SYSTEM/ppsspp.ini"
        text = base.read_text(encoding="utf-8") if base.exists() else "[General]\n"
        ini.write_text(settings(text, {**SETTINGS, "RemoteISOPort": str(self.port)}), "utf-8")
        return self

    def emulator(
        self, binary: StrPath, *, state: StrPath | None = None, args: Sequence[str] = ()
    ) -> LocalEmulator | AppEmulator:
        """Hidden through LaunchServices where `binary` sits in a macOS app, else a child
        process with this lane's HOME."""
        if sys.platform == "darwin" and _bundle(binary) is not None:
            return AppEmulator(binary, self.game, home=self.home, state=state, args=args)
        env = {"HOME": os.fspath(self.home)}
        return LocalEmulator(binary, self.game, state=state, args=args, env=env)

    def lock(self) -> AbstractContextManager[None]:
        """Hold this lane for the block, across processes; BlockingIOError if another holds it."""
        return hold_lock(self.home / LOCK_NAME)

    def processes(self) -> list[psutil.Process]:
        """The processes booting this lane's game image."""
        game = os.fspath(self.game)
        found = []
        for proc in psutil.process_iter(["cmdline"]):
            if game in (proc.info["cmdline"] or ()):
                found.append(proc)
        return found

    def debuggers(self) -> list[int]:
        """The ports this lane's emulator listens on."""
        return sorted(set().union(*map(_listening, self.processes())))

    def stop(self, grace: float = 3.0) -> int:
        """Stop this lane's emulator; returns how many processes."""
        return _terminate(self.processes(), grace)


class AppEmulator:
    """PPSSPP started in the background through LaunchServices (`open -j -g -n`), found again by
    its arguments since `open` returns before the app runs, and hidden once it listens."""

    host = "127.0.0.1"

    def __init__(
        self,
        binary: StrPath,
        game: StrPath,
        *,
        home: StrPath,
        state: StrPath | None = None,
        args: Sequence[str] = (),
    ) -> None:
        bundle = _bundle(binary)
        if bundle is None:
            raise ValueError(f"{binary} is not inside a macOS app")
        self.bundle, self.home = bundle, Path(home)
        self.args = [*([f"--state={os.fspath(state)}"] if state else []), *args, os.fspath(game)]
        self._proc: psutil.Process | None = None

    def start(self, timeout: float = 15.0) -> None:
        if self.running():
            return
        env = f"HOME={self.home}"
        subprocess.run(
            ["open", "-j", "-g", "-n", "--env", env, "-a", self.bundle, "--args", *self.args],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + timeout
        while (proc := self._find()) is None:
            if time.monotonic() > deadline:
                raise RuntimeError(f"PPSSPP did not start within {timeout:g}s")
            time.sleep(0.1)
        self._proc = proc

    def _find(self) -> psutil.Process | None:
        for proc in psutil.process_iter(["cmdline"]):
            if (proc.info["cmdline"] or [])[1:] == self.args:
                return proc
        return None

    def running(self) -> bool:
        try:
            return self._proc is not None and self._proc.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    def port(self, timeout: float = 30.0) -> int:
        """The debugger port, once the emulator listens on one."""
        if self._proc is None:
            raise RuntimeError("the emulator was not started")
        proc = self._proc
        port = _wait_for_port(
            lambda: None if self.running() else "PPSSPP exited",
            lambda: sorted(_listening(proc)),
            timeout,
        )
        hide(proc.pid)
        return port

    def stop(self, grace: float = 3.0) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            _terminate([proc], grace)

    def __enter__(self) -> AppEmulator:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        exc_traceback: TracebackType | None,
    ) -> None:
        self.stop()


def settings(ini: str, values: Mapping[str, str]) -> str:
    """`ini` with each key set to its value; a key it lacks goes under [General]."""
    missing = dict(values)
    lines = []
    for line in ini.splitlines():
        key = line.partition("=")[0].strip()
        if key in missing:
            line = f"{key} = {missing.pop(key)}"
        lines.append(line)
    if missing:
        position = next(
            (index + 1 for index, text in enumerate(lines) if text.strip() == "[General]"), None
        )
        if position is None:
            lines[:0], position = ["[General]"], 1
        lines[position:position] = [f"{name} = {value}" for name, value in missing.items()]
    return "\n".join(lines) + "\n"


@contextmanager
def hold_lock(path: StrPath) -> Iterator[None]:
    """Hold the exclusive lock on the file `path` (made, with its folder, if need be) for the
    block, across processes; BlockingIOError at once if another holds it."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _empty(path: Path) -> bool:
    return not path.exists() or (path.is_dir() and not any(path.iterdir()))


def hide(pid: int) -> bool:
    """Hides an app's windows, as Command-H does; False where macOS refuses (no Automation
    permission for System Events). A hidden lane runs and answers at full speed."""
    script = (
        'tell application "System Events" to set visible of '
        f"(first process whose unix id is {pid}) to false"
    )
    try:
        return subprocess.run(["osascript", "-e", script], capture_output=True).returncode == 0
    except OSError:
        return False


def _bundle(binary: StrPath) -> Path | None:
    return next((parent for parent in Path(binary).parents if parent.suffix == ".app"), None)


def _clone(src: Path, dst: Path) -> None:
    """Copy, as an APFS clone where the system can: free in space and time."""
    if dst.is_dir():
        shutil.rmtree(dst)
    elif dst.exists():
        dst.unlink()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        subprocess.run(["cp", "-cR", os.fspath(src), os.fspath(dst)], check=True)
    elif src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def _terminate(procs: list[psutil.Process], grace: float) -> int:
    for proc in procs:
        try:
            proc.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(procs, timeout=grace)
    for proc in alive:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    return len(procs)
