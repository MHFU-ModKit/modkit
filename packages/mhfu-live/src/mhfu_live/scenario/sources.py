# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A scenario's event sources, counted while it runs: each is an instrument that already exists.

    with Sources(session, scenario, log_file, monsters) as sources:
        sources.poll()                      # drain the traces, read the log and the ring
        sources.observe(sample.values)      # `changes` counts sampled changes
        sources.counts()                    # `Source.key` -> count, None where it cannot report

`log` reads the new lines of the stick's framework.log on the host; `executes` and `writes` are
one log-only trace (`Client.trace`); `monster_events` reads the framework's ring; `hits` counts the
hunter's HP drops through the hit census's own line format; `changes` counts sampled changes.
`[record] census` arms the hit census of one monster beside them (`sources.census()` is its
accounting) and then also counts the `hits` from it: one trace, not two.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
from types import TracebackType
from typing import Any

from mhfu import addresses
from mhfu.memory import Unmapped
from mhfu.scenario import verdict
from mhfu.scenario.model import Scenario
from mhfu.structs import BigMonster, Player
from ppsspp_debug import Hit, SyncStream

from mhfu_live import hits, monster_events
from mhfu_live.session import Session

WRAP = hits.WRAP

__all__ = ["LogTail", "Sources"]

DRAIN = 0.005
"""Seconds a poll waits for one more trace hit before it counts the stream as drained."""


class LogTail:
    """The new lines of a file that a game appends to, from where it was when this was made."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._offset = self._size()
        self._partial = b""

    def _size(self) -> int:
        return self.path.stat().st_size if self.path is not None and self.path.is_file() else 0

    def read(self) -> list[str]:
        """The whole lines written since the last read; a shorter file starts over."""
        if self.path is None or not self.path.is_file():
            return []
        if self._size() < self._offset:
            self._offset, self._partial = 0, b""
        with self.path.open("rb") as handle:
            handle.seek(self._offset)
            data = self._partial + handle.read()
            self._offset = handle.tell()
        *whole, self._partial = data.split(b"\n")
        return [line.decode("utf-8", errors="replace") for line in whole]


class Sources:
    """The counts of every source a scenario names, armed for the block."""

    def __init__(
        self,
        session: Session,
        scenario: Scenario,
        log_file: Path | None,
        monsters: Mapping[str, BigMonster],
    ) -> None:
        self.session = session
        # a control and the count it guards share a key, so one instrument counts for both
        self.sources = list({source.key: source for source in scenario.sources()}.values())
        self.monsters = monsters
        self.log_lines: list[str] = []
        """Every new line of framework.log since the block began."""
        self._tail = LogTail(log_file)
        self._counts: dict[str, int | None] = {}
        self._stack = ExitStack()
        self._trace: SyncStream[Hit] | None = None
        self._hit_stream: SyncStream[Hit] | None = None
        self._exec: dict[int, str] = {}
        self._spans: list[tuple[int, int, str]] = []
        self._ring: tuple[int, int] | None = None
        """(block address, head) of the monster-event ring once found."""
        self._series: dict[str, list[Any]] = {}
        self._hit_start = 0
        self._hit_entity = int(addresses.PLAYER_ENTITY)
        self._census_label = scenario.record.census
        self._census_target: hits.Target | None = None
        self._census_stream: SyncStream[Hit] | None = None
        self._census_events: list[hits.Event] = []
        self._census_skipped = 0
        self.census_warnings: list[str] = []
        """Why the census is absent or short: an unarmed breakpoint, a species it cannot read."""

    def __enter__(self) -> Sources:
        for source in self.sources:
            self._counts[source.key] = 0 if source.kind != "monster_events" else None
        self._arm_trace()
        self._arm_census()
        self._arm_hits()
        self._find_ring()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stack.close()

    def _view(self, target: str) -> tuple[Any, str]:
        root, _, name = target.partition(".")
        view = Player(self.session.mem, addresses.PLAYER_ENTITY) if root == "player" else None
        return (view or self.monsters[root]), name

    def _arm_trace(self) -> None:
        for source in self.sources:
            if source.kind == "executes":
                text = source.executes or ""
                where = addresses.table().addresses.get(text)
                self._exec[int(where) if where is not None else int(text, 16)] = source.key
            elif source.kind == "writes":
                view, name = self._view(source.writes or "")
                value = getattr(type(view), name)
                self._spans.append((value.address(view), value.format.size, source.key))
        if self._exec or self._spans:
            spans = [(start, size) for start, size, _ in self._spans]
            self._trace = self._stack.enter_context(
                self.session.client.trace(list(self._exec), writes=spans)
            )

    def _arm_census(self) -> None:
        """The census trace of the `[record] census` monster: the four breakpoints in one."""
        if self._census_label is None:
            return
        monster = self.monsters[self._census_label]
        try:
            aim = hits.target(monster.vtable)
        except hits.NoSpawner as error:
            self.census_warnings.append(str(error))
            return
        client = self.session.client
        self._hit_start = client.evaluate("usec")
        self._hit_entity = monster.base
        player = int(addresses.PLAYER_ENTITY)
        condition = f"a0 == {monster.base:#x} || a1 == {monster.base:#x} || a0 == {player:#x}"
        self._census_stream = self._stack.enter_context(
            client.trace(aim.kinds, condition=condition, log_format=hits.log_format(monster.base))
        )
        self._census_target = aim
        missing = set(aim.kinds) - {armed.address for armed in client.breakpoints()}
        if missing:
            where = ", ".join(f"{address:#x}" for address in sorted(missing))
            self.census_warnings.append(f"breakpoints not armed: {where}")

    def _arm_hits(self) -> None:
        if self._census_stream is not None or not any(
            source.kind == "hits" for source in self.sources
        ):
            return
        entity = next(iter(self.monsters.values()), None)
        base = entity.base if entity is not None else int(addresses.PLAYER_ENTITY)
        self._hit_start = self.session.client.evaluate("usec")
        self._hit_entity = base
        self._hit_stream = self._stack.enter_context(
            self.session.client.trace(
                [int(addresses.APPLY_HP_DELTA)], log_format=hits.log_format(base)
            )
        )

    def _find_ring(self) -> None:
        if self._ring is not None or not any(
            source.kind == "monster_events" for source in self.sources
        ):
            return
        try:
            address = monster_events.block(self.session.mem)
        except (ConnectionError, Unmapped):
            return
        head, _ = monster_events.read(self.session.mem, address=address)
        self._ring = (address, head)

    def _add(self, key: str, amount: int = 1) -> None:
        self._counts[key] = (self._counts.get(key) or 0) + amount

    def poll(self) -> None:
        """Take what the instruments hold now."""
        self._drain_trace()
        self._drain_census()
        self._drain_hits()
        self._read_log()
        self._read_ring()

    def _drain(self, stream: SyncStream[Hit] | None) -> list[Hit]:
        found: list[Hit] = []
        while stream is not None:
            try:
                found.append(stream.next(DRAIN))
            except TimeoutError:
                break
        return found

    def _drain_trace(self) -> None:
        for hit in self._drain(self._trace):
            if hit.kind == "exec":
                key = self._exec.get(hit.pc or 0 if hit.start is None else hit.start)
                if key is not None:
                    self._add(key)
            else:
                for start, size, key in self._spans:
                    if 0 <= hit.address - start < size:
                        self._add(key)

    def _drain_hits(self) -> None:
        kinds = {int(addresses.APPLY_HP_DELTA): hits.HP}
        for hit in self._drain(self._hit_stream):
            event = hits.parse(hit, self._hit_start, self._hit_entity, kinds)
            if event is not None and (event.delta or 0) < 0:
                self._count_hits()

    def _drain_census(self) -> None:
        target = self._census_target
        if target is None:
            return
        for hit in self._drain(self._census_stream):
            event = hits.parse(hit, self._hit_start, self._hit_entity, target.kinds)
            if event is None:
                self._census_skipped += 1
                continue
            self._census_events.append(event)
            if event.kind == hits.HP and (event.delta or 0) < 0:
                self._count_hits()

    def _count_hits(self) -> None:
        for source in self.sources:
            if source.kind == "hits":
                self._add(source.key)

    def _read_log(self) -> None:
        lines = self._tail.read()
        self.log_lines += lines
        for source in self.sources:
            if source.kind == "log":
                self._add(source.key, verdict.count_log(source, lines))

    def _read_ring(self) -> None:
        self._find_ring()
        if self._ring is None:
            return
        address, since = self._ring
        head, events = monster_events.read(self.session.mem, since, address)
        self._ring = (address, head)
        for source in self.sources:
            if source.kind != "monster_events":
                continue
            monster = self.monsters.get(source.label or "")
            wanted = [
                event
                for event in events
                if event.kind == source.monster_events
                and monster is not None
                and event.entity == monster.base
            ]
            self._counts[source.key] = (self._counts.get(source.key) or 0) + len(wanted)

    def observe(self, values: Mapping[str, Any]) -> None:
        """Record the sampled value of each `changes` expression; None says nothing."""
        for source in self.sources:
            if source.kind == "changes" and (now := values.get(source.changes or "")) is not None:
                self._series.setdefault(source.changes or "", []).append(now)

    def counts(self) -> dict[str, int | None]:
        """Each source's count by `Source.key`; None for one whose instrument is not there."""
        counts = dict(self._counts)
        for source in self.sources:
            if source.kind == "changes":
                counts[source.key] = verdict.changes(self._series.get(source.changes or "", []))
        return counts

    def census(self) -> hits.Census | None:
        """The accounting of the census monster over the block so far; None when it is not armed
        (no census asked, or `census_warnings` says why not)."""
        if self._census_target is None:
            return None
        used = ((self.session.client.evaluate("usec") - self._hit_start) % WRAP) / 1e6
        found = hits.census(self._census_events, used, hits.REACH, self._census_target.tag)
        found.skipped = self._census_skipped
        found.dropped = self._census_stream.dropped if self._census_stream is not None else 0
        return found
