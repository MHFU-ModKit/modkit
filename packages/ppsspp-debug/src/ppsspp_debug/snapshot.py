# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A game's memory set aside, and its own functions called on it with no game running.

    with ppsspp.breakpoint(function) as hits:
        hits.next(timeout=10)
        snapshot = Snapshot.take(ppsspp, folder)
    commands = Commands().call(function, entity).read(entity, 0x100)
    replay(snapshot, commands).output

`replay` runs `snapshot_runner`, PPSSPP's interpreter as a program of its own, which
`ppsspp/build.sh --runner` builds. A snapshot is game data.
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Self

from ._launch import cache_home
from ._sync import Client

__all__ = ["RUNNER_ENV", "Commands", "Replay", "Snapshot", "replay", "runner"]

RUNNER_ENV = "SNAPSHOT_RUNNER"
"""The variable that names a `snapshot_runner` other than the one build.sh builds."""
CHUNK = 0x10_0000
RAM = 0x0800_0000  # noaddr: where the PSP maps it
KERNEL_BIT = 0x8000_0000
MEMORIES = {"ram": "ram.bin", "vram": "vram.bin", "sram": "scratchpad.bin"}
GPRS = (
    "zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 "
    "s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra"
).split()
REGISTERS = (
    *GPRS,
    *(f"f{number}" for number in range(32)),
    *(f"S{number >> 2 & 7}{number & 3}{number >> 5 & 3}" for number in range(128)),
)
"""The registers of registers.bin, in its order."""


@dataclass(frozen=True)
class Snapshot:
    """The RAM, video RAM, scratchpad and registers of a game, as files in `folder`."""

    folder: Path

    @classmethod
    def take(cls, client: Client, folder: Path) -> Snapshot:
        """Write what a stopped game holds; the calls of a replay start from its registers."""
        folder.mkdir(parents=True, exist_ok=True)
        ranges: dict[str, list[tuple[int, int]]] = {}
        for one in client.request("memory.mapping")["ranges"]:
            if one["subtype"] == "primary":
                start = one["address"] & ~KERNEL_BIT
                ranges.setdefault(one["type"], []).append((start, one["size"]))
        for kind, name in MEMORIES.items():
            with (folder / name).open("wb") as file:
                for start, size in sorted(ranges[kind]):
                    for at in range(start, start + size, CHUNK):
                        length = min(CHUNK, start + size - at)
                        file.write(client.read(at, length, replacements=False))
        values = client.registers()
        words = [values[name] for name in REGISTERS]
        (folder / "registers.bin").write_bytes(struct.pack(f"<{len(words)}I", *words))
        return cls(folder)

    @property
    def ram(self) -> Path:
        """The file that holds the RAM, from its first byte."""
        return self.folder / MEMORIES["ram"]

    def read(self, address: int, size: int) -> bytes:
        """`size` bytes of the RAM as it was."""
        with self.ram.open("rb") as file:
            file.seek(address - RAM)
            return file.read(size)


@dataclass
class Commands:
    """What a replay does, in order. Each method adds one step and returns the commands."""

    lines: list[str] = field(default_factory=list)

    def _add(self, verb: str, *numbers: int) -> Self:
        self.lines.append(" ".join((verb, *(f"{number:x}" for number in numbers))))
        return self

    def call(self, function: int, *arguments: int, traced: bool = False) -> Self:
        """Call `function` with up to four `arguments`; `traced` notes the RAM it touches."""
        return self._add("trace" if traced else "call", function, *arguments)

    def write(self, address: int, data: bytes) -> Self:
        """Put `data` in memory."""
        self.lines.append(f"write {address:x} {data.hex()}")
        return self

    def read(self, address: int, size: int) -> Self:
        """Append `size` bytes of memory to the replay's output."""
        return self._add("read", address, size)

    def gather(self, pointer: int, offset: int, size: int, count: int = 1, stride: int = 0) -> Self:
        """Append `size` bytes at `offset` from where `pointer` points, for `count` items
        `stride` apart; zeros where it points nowhere."""
        return self._add("gather", pointer, offset, stride, count, size)

    def chain(self, head: int, link: int, count: int, size: int) -> Self:
        """Append `size` bytes of each of the first `count` items of the list `head` points to,
        linked at offset `link`; zeros past its end."""
        return self._add("chain", head, link, count, size)

    def keep(self) -> Self:
        """Set the RAM aside as it is now."""
        return self._add("keep")

    def restore(self) -> Self:
        """Bring back the RAM `keep` set aside."""
        return self._add("restore")


class Replay(NamedTuple):
    """What a replay left."""

    output: bytes
    """What the commands read, in order."""
    reads: list[range]
    """The RAM its traced calls read before any of them wrote it."""
    writes: list[range]
    """The RAM its traced calls wrote."""


def runner() -> Path:
    """The `snapshot_runner` program: `$SNAPSHOT_RUNNER`, else the one build.sh built."""
    given = os.environ.get(RUNNER_ENV)
    path = Path(given) if given else cache_home() / "ppsspp/src/build/snapshot_runner"
    if not path.is_file():
        raise FileNotFoundError(f"no {path}: build it with ppsspp/build.sh --runner")
    return path


def _touched(path: Path) -> list[range]:
    if not path.exists():
        return []
    return [
        range(RAM + found.start(), RAM + found.end())
        for found in re.finditer(rb"\x01+", path.read_bytes())
    ]


def replay(snapshot: Snapshot, commands: Commands) -> Replay:
    """Carry out `commands` on a copy of `snapshot`'s memory. Raises RuntimeError with the line
    that failed, such as a call that never returned."""
    with tempfile.TemporaryDirectory(prefix="replay-") as folder:
        steps, output = Path(folder, "commands"), Path(folder, "output")
        steps.write_text("\n".join(commands.lines))
        done = subprocess.run(
            [runner(), snapshot.folder, steps, output], capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise RuntimeError(done.stderr.strip() or f"exit code {done.returncode}")
        return Replay(
            output.read_bytes(),
            _touched(output.with_name("output.reads")),
            _touched(output.with_name("output.writes")),
        )
