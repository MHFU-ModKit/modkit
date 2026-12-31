# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The poller thread: a few batched reads per cycle, parsed through mhfu views into a snapshot.

PPSSPP stops the CPU for every debugger read (about 10 ms), so a poll reads a handful of
regions sized from the fields it uses, and the views read those copies (`Image`, `Space`):
globals, area index and the player always; in a quest also the quest, the carve count and the
registry, one read per monster, and one per species the first time it is seen.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any, TypeVar

from mhfu import addresses
from mhfu.addresses import Field
from mhfu.memory import Image, Memory, Space
from mhfu.species import read_block
from mhfu.structs import (
    TARGET_GROUPS,
    Entity,
    Game,
    Player,
    Quest,
    QuestTarget,
    Screen,
    Species,
    vtable_class,
)
from mhfu.views import Value, View, ptr, ptrs, u8, u16, u16s, u32, u32s, vec3
from ppsspp_debug import Client, DebuggerError

from .calibration import SectionMap
from .monster_db import identify
from .state import (
    BagSlot,
    Cell,
    Context,
    GameSnapshot,
    MonsterHUD,
    PlayerHUD,
    SpeciesRow,
    Vec3,
)

T = TypeVar("T")

DEBUGGER_ERRORS = (DebuggerError, ConnectionError, TimeoutError)
QUEST_MAP = "snowy_mountains"
"""The only map with anchors; the tracker assumes it, as the map panel does."""
SNAP_DIST = 1500.0
"""Entry points land within ~30 units of their anchor, so this is generous."""
SETTLE_SECONDS = 0.6
"""After a gate load, wait this long before trusting the player to stand on an entry point."""
STATUS_EVERY = 20
PORT_RETRY = 15
"""Polls before a species row without a port is asked again."""
"""Polls between game.status checks; it is slow and rarely changes."""

HP_MAX_FALLBACK = 150
STAMINA_MAX_FALLBACK = 320
HP_MAX_SANE = 1000
"""Above this a player cell holds zone-load garbage, which must not latch into a running max."""
STAMINA_MAX_SANE = 2000
SHARPNESS_SANE = 4000
SHARPNESS_TIERS = 7
SCALE_SANE = (0.05, 10.0)
WORLD_SANE = 1e7


class HudGame(Game):
    """Game plus the player stats Game has no descriptor for."""

    bag = u32s(addresses.PLAYER_BAG)
    sharpness = u16(addresses.SHARPNESS)
    sharpness_max = u16(addresses.SHARPNESS_MAX)
    sharpness_tier = u8(addresses.SHARPNESS_TIER)


class _Peek(Memory):
    """Memory over `read`, which brings an `Image`; nothing is written."""

    def __init__(self, read: Callable[[int, int], Image]) -> None:
        self._fetch = read

    def read(self, address: int, size: int) -> bytes:
        return self._fetch(address, size).read(address, size)

    def write(self, address: int, data: bytes) -> None:
        raise NotImplementedError


class HudEntity(Entity):
    """Entity plus the AI cells the inspector lists."""

    draw_node = ptr(addresses.ENTITY.DRAW_NODE)
    frame_counter = u8(addresses.ENTITY.FRAME_COUNTER)
    clip_flags = u16(addresses.ENTITY.CLIP_FLAGS)
    slot_count = u16(addresses.ENTITY.SLOT_COUNT)
    slot_inputs = u16s(addresses.ENTITY.SLOT_INPUTS)
    phase = u8(addresses.ENTITY.PHASE)
    target_acquired = u8(addresses.ENTITY.TARGET_ACQUIRED)
    target = ptr(addresses.ENTITY.TARGET)
    stimulus_tag = u16(addresses.ENTITY.STIMULUS_TAG)
    condition_flags = u32(addresses.ENTITY.CONDITION_FLAGS)
    action_budget = u32(addresses.ENTITY.ACTION_BUDGET)
    tick_main = u8(addresses.ENTITY.TICK_MAIN)
    tick_sub = u8(addresses.ENTITY.TICK_SUB)
    ai_timer_first = u16(addresses.ENTITY.AI_TIMER_A)
    ai_timer_second = u16(addresses.ENTITY.AI_TIMER_B)
    stress = u16(addresses.ENTITY.STRESS)
    flags = u32(addresses.ENTITY.FLAGS)
    flee = u8(addresses.ENTITY.FLEE)
    herd_rally = vec3(addresses.ENTITY.HERD_RALLY)
    herd_members = ptrs(addresses.ENTITY.HERD_MEMBERS)


E, S, G = HudEntity, Species, HudGame
AI_CELLS: tuple[Value[Any], ...] = (
    E.main_state,
    E.sub_state,
    E.phase,
    E.tick_main,
    E.tick_sub,
    E.anim_input,
    E.anim_mode,
    E.anim_speed,
    E.slot_inputs,
    E.slot_count,
    E.clip,
    E.clip_flags,
    E.frame_counter,
    E.action_table,
    E.action_list,
    E.freeze_gate,
    E.flags,
    E.condition_flags,
    E.action_budget,
    E.stimulus_tag,
    E.ai_timer_first,
    E.ai_timer_second,
    E.stress,
    E.engage,
    E.target,
    E.target_acquired,
    E.section,
    E.yaw,
    E.hitzone_state,
    E.flee,
    E.herd_rally,
)
"""The entity cells AI_MOD lists, in its order."""
SMALL_ONLY = "small monsters:"
"""How addresses.toml marks an ENTITY field only small monsters fill."""
BIG_CELLS = tuple(
    value_spec for value_spec in AI_CELLS if not value_spec.where.doc.startswith(SMALL_ONLY)
)
SPECIES_CELLS: tuple[Value[Any], ...] = (
    S.sight_radius,
    S.sight_radius_1,
    S.hurtbox_set,
    S.hitzone_states,
)


def get(view: View, value: Value[T]) -> T:
    """`value` read from `view`, for a field picked at run time."""
    return value.__get__(view, type(view))


def cells(view: View, values: Iterable[Value[Any]]) -> tuple[Cell, ...]:
    out = []
    for value_spec in values:
        assert isinstance(value_spec.where, Field)
        out.append(Cell(value_spec.where, get(view, value_spec)))
    return tuple(out)


def _fields(view: type[View]) -> list[Value[Any]]:
    return [
        value_spec
        for view_class in view.__mro__
        for value_spec in vars(view_class).values()
        if isinstance(value_spec, Value)
    ]


def region(fields: Iterable[tuple[int, Value[Any]]]) -> tuple[int, int]:
    """(start, size) of the bytes holding every (base, field)."""
    spans = [
        (base + value_spec.where, base + value_spec.where + value_spec.format.size)
        for base, value_spec in fields
    ]
    first = min(start for start, _ in spans)
    return first, max(end for _, end in spans) - first


GLOBALS = region(
    (0, value_spec) for value_spec in (G.scene, G.screen_state, G.stamina, G.map_subsection)
)
AREA = region([(0, G.area_index)])
PLAYER = region(
    [
        (addresses.PLAYER_ENTITY, value_spec)
        for value_spec in (Player.vtable_word, Player.rotation, Player.position, Player.health)
    ]
    + [(addresses.PLAYER_ENTITY, value_spec) for value_spec in (Player.hp_cap, Player.max_hp)]
    + [
        (0, value_spec)
        for value_spec in (G.bag, G.sharpness, G.sharpness_max, G.sharpness_tier, G.weapon_drawn)
    ]
)
"""PLAYER_ENTITY through SHARPNESS: the entity, the bag and the weapon stats in one read."""
QUEST = region(
    [(addresses.QUEST_SINGLETON, Quest.timer)]
    + [
        (
            addresses.QUEST_SINGLETON
            + addresses.QUEST.TARGETS
            + group * addresses.QUEST_TARGET.step,
            value_spec,
        )
        for group in range(TARGET_GROUPS)
        for value_spec in (QuestTarget.em_id, QuestTarget.count)
    ]
)
CARVE = region([(0, G.carve_count)])
REGISTRY = region([(0, G.registry)])
ENTITY = region((0, value_spec) for value_spec in _fields(HudEntity))
"""Every HudEntity field, through the herd table at the far end."""
SPECIES_ROW = region((0, value_spec) for value_spec in _fields(Species))


def classify(screen: int, scene: int, player_vtable: int) -> Context:
    """The layout for a SCREEN_STATE, scene and player vtable.

    The player's vtable says village or quest (the village reads BOOT like the logos); MENU with
    the player in memory is a zone load.
    """
    if player_vtable in (addresses.PLAYER_ENTITY_VTABLE, addresses.PLAYER_QUEST_VTABLE):
        if screen == Screen.MENU:
            return Context.LOADING
        return Context.QUEST if player_vtable == addresses.PLAYER_QUEST_VTABLE else Context.VILLAGE
    if screen == Screen.BOOT and scene != addresses.SCENE_LANGUAGE_MENU:
        return Context.BOOT
    return Context.MENU


def _vec(values: Sequence[float]) -> Vec3:
    x, y, z = values
    return Vec3(x, y, z)


def _finite(vec: Vec3) -> bool:
    return all(
        math.isfinite(component) and abs(component) < WORLD_SANE
        for component in (vec.x, vec.y, vec.z)
    )


class SectionTracker:
    """The labelled section the player is in: AREA_INDEX looked up in the known pairs, else
    the nearest entry-point anchor once a gate load has settled, which learns the pair."""

    def __init__(self, sections: SectionMap) -> None:
        self.sections = sections
        self.learnt: dict[int, int | None] = {}
        self.section: int | None = None
        self.source = "init"
        self._last_screen = -1
        self._settle_at = 0.0
        self._initial = True

    def override(self, section: int | None) -> None:
        self.section, self.source = section, "override"
        self._initial, self._settle_at = False, 0.0

    def reset(self) -> None:
        self.section, self.source = None, "init"
        self._initial, self._settle_at = True, 0.0

    def _lookup(self, area_index: int) -> tuple[int | None, bool]:
        if area_index in self.learnt:
            return self.learnt[area_index], True
        return self.sections.lookup(area_index)

    def update(
        self, context: Context, screen: int, area_index: int, pos: Vec3, loaded: bool, now: float
    ) -> None:
        last, self._last_screen = self._last_screen, screen
        if context != Context.QUEST or self.source == "override":
            return
        in_area = screen == Screen.IN_AREA
        if in_area:
            section, found = self._lookup(area_index)
            if found:
                self.section, self.source = section, "area_index"
        if in_area and last not in (-1, Screen.IN_AREA):
            self._settle_at = now + SETTLE_SECONDS
        elif in_area and loaded and self._initial:
            self._settle_at, self._initial = now + SETTLE_SECONDS, False
        if not self._settle_at or now < self._settle_at:
            return
        self._settle_at = 0.0
        section, _ = self.sections.snap(pos.x, pos.z, SNAP_DIST)
        if section is None:
            return
        if not self._lookup(area_index)[1]:
            self.learnt[area_index] = section
        if self.source != "area_index" or self.section is None:
            self.section, self.source = section, "transition"


class MemoryReader:
    """Owns the debugger connection and the polling thread; `snapshot` is the latest poll."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        poll_hz: float = 3.0,
        sections: SectionMap | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.poll_interval = 1.0 / max(0.5, poll_hz)
        self._client: Client | None = None
        self._client_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._snapshot = GameSnapshot()
        self._poll_count = 0
        self._hp_max = 0
        self._stamina_max = 0
        self._game_title = ""
        self._game_loaded = False
        self._tracker = SectionTracker(sections or SectionMap((), {}))
        self._section_requests: queue.SimpleQueue[tuple[str, int | None]] = queue.SimpleQueue()
        self._species: dict[int, SpeciesRow] = {}
        self._ports: dict[int, tuple[str | None, int]] = {}
        """By number: the port its row led to, and the poll that asked."""
        self._subscribers: list[queue.SimpleQueue[GameSnapshot]] = []

    # --- lifecycle ---

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="mhfu-reader", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._drop()  # a poll waiting on a reply then fails at once instead of timing out
        if self._thread:
            self._thread.join(timeout=2.0)

    def _drop(self) -> None:
        """Close the client once, whichever thread gets here first: two closes deadlock."""
        with self._client_lock:
            client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    @property
    def snapshot(self) -> GameSnapshot:
        with self._lock:
            return self._snapshot

    @property
    def client(self) -> Client | None:
        """The connection, for the writer; None while disconnected."""
        return self._client

    def subscribe(self) -> queue.SimpleQueue[GameSnapshot]:
        """A queue that gets every snapshot published from now on."""
        subscriber_queue: queue.SimpleQueue[GameSnapshot] = queue.SimpleQueue()
        with self._lock:
            self._subscribers.append(subscriber_queue)
        return subscriber_queue

    def _publish(self, snap: GameSnapshot) -> None:
        with self._lock:
            self._snapshot = snap
            for subscriber_queue in self._subscribers:
                subscriber_queue.put(snap)

    def set_section_override(self, section: int | None) -> None:
        """Pin the tracked section until reset; safe from any thread."""
        self._section_requests.put(("override", section))

    def reset_section_tracking(self) -> None:
        """Drop the override and re-snap on the next settled poll; safe from any thread."""
        self._section_requests.put(("reset", None))

    # --- thread ---

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._client is None or self._client.closed:
                self._connect()
                if self._stop.is_set():
                    break
            start = time.monotonic()
            try:
                self._publish(self.poll())
            except DEBUGGER_ERRORS as error:
                self._drop()
                self._publish(GameSnapshot(status_text=f"connection lost: {error}"))
            except Exception as error:  # keep polling: a dead thread would freeze the HUD unseen
                self._publish(replace(self.snapshot, status_text=f"poll failed: {error!r}"))
            self._stop.wait(max(0.0, self.poll_interval - (time.monotonic() - start)))

    def _connect(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            attempt += 1
            text = f"waiting for PPSSPP debugger (attempt {attempt})..."
            self._publish(GameSnapshot(status_text=text))
            try:
                client = Client.connect(self.host or "127.0.0.1", self.port, timeout=2.0)
            except DEBUGGER_ERRORS:
                self._stop.wait(2.0)
                continue
            self.host, self.port = client.host, client.port
            with self._client_lock:
                if not self._stop.is_set():
                    self._client = client
                    return
            client.close()  # stopped while connecting
            return

    # --- one poll ---

    def _read(self, start: int, size: int) -> Image:
        client = self._client
        if client is None:
            raise ConnectionError("closed")
        return Image(client.read(start, size), start)

    def poll(self) -> GameSnapshot:
        """One poll cycle on the connected client."""
        client = self._client
        if client is None:
            raise ConnectionError("closed")
        start_time = time.monotonic()
        self._poll_count += 1
        if self._poll_count == 1 or self._poll_count % STATUS_EVERY == 0:
            try:
                game = client.game()
            except DEBUGGER_ERRORS:
                game = None
            self._game_title, self._game_loaded = (game.title, True) if game else ("", False)
        if not self._game_loaded:
            idle = GameSnapshot(connected=True, context=Context.BOOT, status_text="no game running")
            return self._meta(idle, start_time)

        images = [self._read(*GLOBALS), self._read(*AREA), self._read(*PLAYER)]
        hud_game = HudGame(Space(images))
        screen, scene, area_index = hud_game.screen_state, hud_game.scene, hud_game.area_index
        hud_player = hud_game.player
        loaded = hud_player.loaded
        context = classify(screen, scene, hud_player.vtable)

        quest_timer = carve = 0
        targets: frozenset[int] = frozenset()
        monsters: tuple[MonsterHUD, ...] = ()
        if context == Context.QUEST:
            images += [self._read(*QUEST), self._read(*CARVE), self._read(*REGISTRY)]
            hud_game = HudGame(Space(images))
            quest_timer, carve = hud_game.quest.timer, hud_game.carve_count
            targets = hud_game.quest.target_species
            monsters = self._monsters(hud_game, targets)
        else:
            self._species.clear()
            self._ports.clear()

        player = self._player(hud_game, loaded, context)
        self._update_sections(context, screen, area_index, player)
        return self._meta(
            GameSnapshot(
                connected=True,
                context=context,
                game_title=self._game_title,
                status_text="ok",
                screen_state=screen,
                map_subsection=hud_game.map_subsection,
                area_index=area_index,
                scene=scene,
                tracked_section=self._tracker.section,
                tracked_section_source=self._tracker.source,
                learnt_sections=dict(self._tracker.learnt),
                quest_timer_frames=quest_timer,
                carve_count=carve,
                player=player,
                monsters=monsters,
                species_rows=dict(self._species),
            ),
            start_time,
        )

    def _meta(self, snap: GameSnapshot, start_time: float) -> GameSnapshot:
        return replace(
            snap,
            game_title=snap.game_title or self._game_title,
            poll_latency_ms=(time.monotonic() - start_time) * 1000.0,
            poll_count=self._poll_count,
            timestamp=time.time(),
        )

    def _player(self, hud_game: HudGame, loaded: bool, context: Context) -> PlayerHUD:
        hud_player = hud_game.player
        health, hp_cap, max_hp, stamina = (
            hud_player.health,
            hud_player.hp_cap,
            hud_player.max_hp,
            hud_game.stamina,
        )
        # latch the running maxima only on a settled screen: a zone load leaves garbage here
        if context in (Context.QUEST, Context.VILLAGE) and loaded:
            if 0 < max_hp <= HP_MAX_SANE:
                self._hp_max = max(self._hp_max, max_hp)
            if 0 < stamina <= STAMINA_MAX_SANE:
                self._stamina_max = max(self._stamina_max, stamina)
        if not loaded:
            return PlayerHUD(
                hp_max=self._hp_max or HP_MAX_FALLBACK,
                stamina=stamina if stamina <= STAMINA_MAX_SANE else None,
                stamina_max=self._stamina_max or STAMINA_MAX_FALLBACK,
            )
        sharp, sharp_max, tier = hud_game.sharpness, hud_game.sharpness_max, hud_game.sharpness_tier
        bag = tuple(
            BagSlot(slot, raw & 0xFFFF, (raw >> 16) & 0xFF, raw >> 24)
            for slot, raw in enumerate(hud_game.bag)
        )
        return PlayerHUD(
            loaded=True,
            pos=_vec(hud_player.position),
            facing_rad=hud_player.facing,
            health=health if health <= HP_MAX_SANE else None,
            hp_recov=hp_cap if hp_cap <= HP_MAX_SANE else None,
            hp_max=(max_hp if 0 < max_hp <= HP_MAX_SANE else self._hp_max) or HP_MAX_FALLBACK,
            stamina=stamina if stamina <= STAMINA_MAX_SANE else None,
            stamina_max=self._stamina_max or STAMINA_MAX_FALLBACK,
            weapon_drawn=bool(hud_game.weapon_drawn),
            sharpness=sharp if 0 < sharp <= SHARPNESS_SANE else None,
            sharpness_max=sharp_max if 0 < sharp_max <= SHARPNESS_SANE else None,
            sharpness_tier=tier if tier < SHARPNESS_TIERS else None,
            bag=bag,
        )

    def _monsters(self, hud_game: HudGame, targets: frozenset[int]) -> tuple[MonsterHUD, ...]:
        out = []
        for slot, entity in hud_game.monsters().items():
            try:
                img = self._read(entity.base + ENTITY[0], ENTITY[1])
            except DEBUGGER_ERRORS:
                continue
            monster = self._monster(slot, HudEntity(img, entity.base), targets)
            if monster is not None:
                out.append(monster)
        return tuple(out)

    def _vtable(self, entity: HudEntity) -> int:
        """vtable_class, a copy's source read from the game: it lies outside the entity's
        image."""
        word = entity.vtable_word
        try:
            return vtable_class(lambda address: self._read(address, 4).u32(address), word)
        except DEBUGGER_ERRORS:
            return word

    def _monster(self, slot: int, entity: HudEntity, targets: frozenset[int]) -> MonsterHUD | None:
        vtable = self._vtable(entity)
        if not addresses.VTABLE_BAND <= vtable < addresses.VTABLE_BAND_END:
            return None
        pos = _vec(entity.position)
        if not _finite(pos):
            return None
        number, health = entity.species, entity.health
        big = number in targets
        name, slug = identify(vtable, number, self._port(number))
        scale = entity.render_scale[0]
        low, high = SCALE_SANE
        self._species_row(number)
        return MonsterHUD(
            slot=slot,
            ptr=entity.base,
            vtable=vtable,
            species=number,
            entity_id=entity.id,
            name=name,
            icon_slug=slug,
            big=big,
            pos=pos,
            health=health,
            hp_max=max(entity.max_hp, health),
            render_scale=scale if low < scale < high else None,
            drawn=entity.draw_node != 0,
            anim_input=entity.anim_input,
            actions=entity.slot_actions,
            state=(entity.main_state, entity.sub_state),
            cells=cells(entity, BIG_CELLS if big else AI_CELLS),
            herd=() if big else tuple(member for member in entity.herd_members if member),
        )

    def _port(self, number: int) -> str | None:
        """The port whose block the row of `number` leads to. A miss is asked again after
        PORT_RETRY polls: the row of a port in its host's place changes in the area."""
        held = self._ports.get(number)
        if held is None or (held[0] is None and self._poll_count - held[1] >= PORT_RETRY):
            try:
                block = read_block(_Peek(self._read), number)
            except DEBUGGER_ERRORS:
                return None
            port = None if block is None else block.port
            held = self._ports[number] = (port, self._poll_count)
        return held[0]

    def _species_row(self, species: int) -> None:
        """Read a species row the first time it is seen this quest."""
        if species in self._species:
            return
        base = addresses.SPECIES_TABLE + species * addresses.SPECIES.step
        try:
            img = self._read(base + SPECIES_ROW[0], SPECIES_ROW[1])
        except DEBUGGER_ERRORS:
            return
        row = Species(img, base)
        self._species[species] = SpeciesRow(species, base, cells(row, SPECIES_CELLS))

    def _update_sections(
        self, context: Context, screen: int, area_index: int, player: PlayerHUD
    ) -> None:
        while not self._section_requests.empty():
            kind, section = self._section_requests.get()
            if kind == "override":
                self._tracker.override(section)
            else:
                self._tracker.reset()
        self._tracker.update(
            context, screen, area_index, player.pos, player.loaded, time.monotonic()
        )
