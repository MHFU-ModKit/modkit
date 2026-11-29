# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Watch the game: which rules a brain's slots are, and the state of the toggle."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from typing import Any

import pytest
from mhfu import addresses
from mhfu_live.brain import RAGE_OFF, RAGE_ON, UNLIMITED, Brain, Slot
from mhfu_port import behaviour as model
from mhfu_port.behaviour import Block, Trigger
from mhfu_port.manifest import Manifest, ManifestError
from mhfu_studio.monster import rule_game
from mhfu_studio.monster.document import PortDocument

BODY = """
[clips.walk]
slot = 1
frames = 10
[moves.charge]
main = 1
sub = 4
clip = "walk"
[moves.stamp]
clip = "walk"
[moves.howl]
clip = "walk"
[behaviour.blocks.b1]
kind = "played_for"
at = [260.0, 0.0]
frames = 20
play = ["stamp"]
[behaviour.moves.charge]
at = [0.0, 0.0]
during = ["b1"]
"""
Open = Callable[[str], PortDocument]


@pytest.fixture
def port_manifest(doc: Open) -> Manifest:
    document = doc(BODY)

    def more(x: Manifest) -> None:
        behaviour_graph = x.behaviour
        behaviour_graph.blocks["b2"] = Block("on_flinch", (260.0, 160.0), play=["howl"])
        behaviour_graph.blocks["b3"] = Block("on_noticed", (260.0, 320.0), next=["b4"])
        behaviour_graph.blocks["b4"] = Block(
            "cooldown", (460.0, 320.0), {"frames": 30}, play=["stamp"]
        )

    document.edit(more)
    return document.manifest


CFG = 0x1000


def brain(port_manifest: Manifest, fired: list[int], ticks: int = 100) -> Brain:
    """The slots a game that runs `port_manifest` shows."""
    return Brain(
        CFG,
        ticks,
        tuple(
            Slot(
                index,
                rule_game.kind(rule.event),
                -1 if rule.signal is None else rule.signal,
                bool(rule.play),
                rule.min_frames,
                rule.cooldown,
                count,
                UNLIMITED,
                0,
            )
            for index, (rule, count) in enumerate(
                zip(model.compile(port_manifest), fired, strict=True)
            )
        ),
    )


@pytest.fixture
def signal_manifest(port_manifest: Manifest) -> Manifest:
    """`port_manifest` and a rule on the signal roar and a rule on a tail cut that only counts."""
    behaviour_graph = port_manifest.behaviour
    behaviour_graph.blocks["b5"] = Block(
        "on_signal", (260.0, 480.0), {"name": "roar"}, play=["howl"]
    )
    behaviour_graph.blocks["b6"] = Block("on_tail_cut", (260.0, 640.0), next=["b7"])
    behaviour_graph.blocks["b7"] = Block(
        "counter_add", (460.0, 640.0), {"counter": "cuts", "by": 1}
    )
    return port_manifest


# ---- match ----------------------------------------------------------------------------------- #


def test_the_slots_of_these_rules_give_each_rules_count_by_rank(port_manifest: Manifest) -> None:
    assert len(model.compile(port_manifest)) == 3
    assert rule_game.match(brain(port_manifest, [4, 0, 9]), port_manifest) == {1: 4, 2: 0, 3: 9}


def test_a_slot_that_differs_in_any_field_is_another_build(port_manifest: Manifest) -> None:
    good = brain(port_manifest, [1, 2, 3])
    for field, value in (
        ("event", rule_game.kind("noticed")),
        ("signal", 0),
        ("plays", False),
        ("min_frames", 21),
        ("cooldown", 5),
    ):
        slots = list(good.slots)
        slots[1] = replace(slots[1], **{field: value})
        assert (
            rule_game.match(replace(good, slots=tuple(slots)), port_manifest)
            == rule_game.OTHER_BUILD
        ), field


def test_a_rule_with_no_play_in_the_game_is_not_the_rule_that_plays(
    port_manifest: Manifest,
) -> None:
    good = brain(port_manifest, [0, 0, 0])
    slots = (replace(good.slots[0], plays=False), *good.slots[1:])
    assert rule_game.match(replace(good, slots=slots), port_manifest) == rule_game.OTHER_BUILD


def test_fewer_slots_than_rules_is_another_build_and_more_are_not_looked_at(
    port_manifest: Manifest,
) -> None:
    good = brain(port_manifest, [1, 2, 3])
    assert (
        rule_game.match(replace(good, slots=good.slots[:2]), port_manifest) == rule_game.OTHER_BUILD
    )
    extra = Slot(5, rule_game.kind("tail_cut"), -1, True, 0, 0, 99, UNLIMITED, 0)
    assert rule_game.match(replace(good, slots=(*good.slots, extra)), port_manifest) == {
        1: 1,
        2: 2,
        3: 3,
    }


def test_a_signal_rule_and_a_rule_that_plays_nothing_match_what_the_slots_say(
    signal_manifest: Manifest,
) -> None:
    rules = model.compile(signal_manifest)
    signal_index = next(index for index, rule in enumerate(rules) if rule.signal is not None)
    idle = next(index for index, rule in enumerate(rules) if not rule.play)
    good = brain(signal_manifest, list(range(10, 10 + len(rules))))
    assert (
        good.slots[signal_index].signal == model.signals(signal_manifest)["roar"]
        and not good.slots[idle].plays
    )
    assert rule_game.match(good, signal_manifest) == {
        index + 1: 10 + index for index in range(len(rules))
    }
    for index, field, value in (
        (signal_index, "signal", model.signals(signal_manifest)["roar"] + 1),
        (signal_index, "signal", -1),
        (idle, "plays", True),
        (0, "signal", 0),
    ):
        slots = list(good.slots)
        slots[index] = replace(slots[index], **{field: value})
        assert (
            rule_game.match(replace(good, slots=tuple(slots)), signal_manifest)
            == rule_game.OTHER_BUILD
        ), (
            index,
            field,
        )


def test_a_changed_manifest_no_longer_matches(port_manifest: Manifest) -> None:
    good = brain(port_manifest, [1, 2, 3])
    port_manifest.behaviour.blocks["b4"].params["frames"] = 31
    assert rule_game.match(good, port_manifest) == rule_game.OTHER_BUILD


def test_rules_that_do_not_compile_say_so(
    port_manifest: Manifest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_: Manifest) -> Any:
        raise ManifestError("b1: no")

    read = brain(port_manifest, [1, 2, 3])
    monkeypatch.setattr(model, "compile", boom)
    got = rule_game.match(read, port_manifest)
    assert isinstance(got, str) and got.startswith("these rules do not compile")


def test_an_event_is_its_place_in_the_kinds_the_game_counts_from_one() -> None:
    assert (
        rule_game.kind(None) == 0
        and rule_game.kind("noticed") == 1
        and rule_game.kind("flinch") == 4
    )
    assert [rule_game.kind(event) for event in model.EVENTS] == list(
        range(1, len(model.EVENTS) + 1)
    )


# ---- the state of the toggle ----------------------------------------------------------------- #


class Game:
    """What `Watch.poll` asks: a clock, and a reader that answers each ask at once."""

    def __init__(self, port_manifest: Manifest) -> None:
        self.time = 0.0
        self.asked: list[tuple[float, int | None]] = []
        self.answer: Callable[[], rule_game.Read] = lambda: rule_game.Read(
            CFG, brain(port_manifest, [0, 0, 0])
        )
        self.watch = rule_game.Watch(clock=lambda: self.time)

    def ask(self, config: int | None) -> Future[rule_game.Read]:
        self.asked.append((self.time, config))
        future: Future[rule_game.Read] = Future()
        try:
            future.set_result(self.answer())
        except Exception as error:
            future.set_exception(error)
        return future

    def poll(self, port_manifest: Manifest, running: bool = True, delta_time: float = 0.0) -> bool:
        self.time += delta_time
        return self.watch.poll(port_manifest, running, self.ask)

    def show(self, port_manifest: Manifest, fired: list[int], ticks: int = 100) -> None:
        read = rule_game.Read(CFG, brain(port_manifest, fired, ticks))
        self.answer = lambda: read

    def feed(self, port_manifest: Manifest, fired: list[int], ticks: int = 100) -> None:
        """The game now shows `fired`, and the watch has taken it."""
        self.show(port_manifest, fired, ticks)
        self.poll(port_manifest, delta_time=1.0)
        self.poll(port_manifest, delta_time=1.0)


@pytest.fixture
def game(port_manifest: Manifest) -> Game:
    fake_game = Game(port_manifest)
    fake_game.watch.set(True)
    return fake_game


def test_nothing_is_asked_while_off(port_manifest: Manifest) -> None:
    fake_game = Game(port_manifest)
    assert (
        not fake_game.poll(port_manifest)
        and fake_game.asked == []
        and fake_game.watch.fires is None
        and fake_game.watch.status == ""
    )


def test_turning_it_on_says_it_is_reading_and_the_first_poll_asks(
    game: Game, port_manifest: Manifest
) -> None:
    assert game.watch.status == rule_game.READING
    game.poll(port_manifest)
    assert [config for _, config in game.asked] == [None]


def test_no_game_running_is_said_and_nothing_is_asked(game: Game, port_manifest: Manifest) -> None:
    assert game.poll(port_manifest, running=False) and game.watch.status == rule_game.NO_GAME
    assert game.watch.fires is None and game.asked == []
    assert not game.poll(port_manifest, running=False, delta_time=5)


def test_the_counts_come_by_rank_with_the_tick_in_the_status(
    game: Game, port_manifest: Manifest
) -> None:
    game.show(port_manifest, [3, 0, 7], ticks=1234)
    game.poll(port_manifest)  # asks
    assert game.poll(port_manifest, delta_time=1.0)  # takes it
    assert game.watch.fires == {1: 3, 2: 0, 3: 7}
    assert game.watch.status == "watching · AI tick 1234"


def test_it_asks_at_most_once_a_second_and_remembers_where_the_brain_is(
    game: Game, port_manifest: Manifest
) -> None:
    for _ in range(100):
        game.poll(port_manifest, delta_time=0.1)
    times = [moment for moment, _ in game.asked]
    assert 9 <= len(times) <= 11
    assert all(
        behaviour_graph - earlier >= rule_game.PERIOD - 1e-9
        for earlier, behaviour_graph in zip(times, times[1:], strict=False)
    )
    assert [config for _, config in game.asked] == [None, *[CFG] * (len(times) - 1)]


def test_a_read_that_is_not_done_is_waited_for_not_asked_again(
    game: Game, port_manifest: Manifest
) -> None:
    pending: Future[rule_game.Read] = Future()
    asked: list[float] = []

    def ask(config: int | None) -> Future[rule_game.Read]:
        asked.append(game.time)
        return pending

    for index in range(30):
        game.time = index * 0.5
        game.watch.poll(port_manifest, True, ask)
    assert asked == [0.0]
    pending.set_result(rule_game.Read(CFG, brain(port_manifest, [1, 1, 1])))
    game.time = 20.0
    assert game.watch.poll(port_manifest, True, ask) and game.watch.fires == {1: 1, 2: 1, 3: 1}


def test_a_brain_not_found_is_said_and_looked_for_again_only_after_a_while(
    game: Game, port_manifest: Manifest
) -> None:
    game.answer = lambda: rule_game.Read(None, None)
    for _ in range(40):
        game.poll(port_manifest, delta_time=0.5)
    assert game.watch.status == rule_game.NOT_FOUND and game.watch.fires is None
    times = [moment for moment, _ in game.asked]
    assert len(times) == 2 and times[1] - times[0] >= rule_game.RETRY


def test_a_game_that_does_not_answer_is_said_and_found_again(
    game: Game, port_manifest: Manifest
) -> None:
    def broken() -> rule_game.Read:
        raise OSError("connection refused")

    game.feed(port_manifest, [1, 2, 3])
    assert game.watch.fires == {1: 1, 2: 2, 3: 3}
    game.answer = broken
    game.poll(port_manifest, delta_time=1.0)
    game.poll(port_manifest, delta_time=1.0)
    assert game.watch.status == "the game did not answer: connection refused"
    assert game.watch.fires is None
    game.show(port_manifest, [1, 2, 3])
    game.poll(port_manifest, delta_time=1.0)
    assert game.asked[-1][1] is None, "a new attach finds the brain again"


def test_another_build_clears_the_counts_and_says_why(game: Game, port_manifest: Manifest) -> None:
    game.feed(port_manifest, [1, 2, 3])
    assert game.watch.fires == {1: 1, 2: 2, 3: 3}
    port_manifest.behaviour.blocks["b4"].params["frames"] = 31
    game.poll(port_manifest, delta_time=1.0)
    assert game.watch.fires is None and game.watch.status == rule_game.OTHER_BUILD


def test_a_count_that_rose_lights_its_rank_for_a_moment(
    game: Game, port_manifest: Manifest
) -> None:
    game.feed(port_manifest, [1, 2, 3])
    assert game.watch.lit() == frozenset(), "the first read is no rise"
    game.feed(port_manifest, [1, 5, 3])
    assert game.watch.fires == {1: 1, 2: 5, 3: 3} and game.watch.lit() == frozenset({2})
    game.time += rule_game.FLASH - 0.1
    assert game.watch.lit() == frozenset({2})
    game.time += 0.2
    assert game.watch.lit() == frozenset()


def test_a_count_that_fell_is_taken_and_the_status_says_since_when(
    game: Game, port_manifest: Manifest
) -> None:
    game.feed(port_manifest, [10, 20, 30], ticks=5000)
    game.feed(port_manifest, [0, 1, 0], ticks=40)
    assert game.watch.fires == {1: 0, 2: 1, 3: 0}
    assert game.watch.status == "watching · since AI tick 40"
    assert game.watch.lit() == frozenset(), "a reset is no fire"


def test_off_forgets_everything_and_stops_asking(game: Game, port_manifest: Manifest) -> None:
    game.feed(port_manifest, [1, 2, 3])
    game.watch.set(False)
    ask_count = len(game.asked)
    assert game.watch.fires is None and game.watch.status == ""
    assert not game.poll(port_manifest, delta_time=5) and len(game.asked) == ask_count


def test_poll_says_whether_the_marks_changed(game: Game, port_manifest: Manifest) -> None:
    game.show(port_manifest, [1, 2, 3])
    assert game.poll(port_manifest) is False  # asked, nothing to show yet
    assert game.poll(port_manifest, delta_time=1.0) is True
    game.show(port_manifest, [1, 2, 3])
    game.poll(port_manifest, delta_time=1.0)
    assert game.poll(port_manifest, delta_time=0.2) is False


def test_the_game_may_be_written_to_only_when_its_brain_is_found_and_runs_these_rules(
    game: Game, port_manifest: Manifest
) -> None:
    off = rule_game.Watch()
    assert off.blocker() is not None and "Watch the game" in off.blocker()  # type: ignore[operator]
    assert game.watch.blocker() == "Watch the game has not read the game yet"
    game.poll(port_manifest, running=False)
    assert game.watch.blocker() == rule_game.NO_GAME
    game.answer = lambda: rule_game.Read(None, None)
    game.poll(port_manifest, running=True, delta_time=1.0)
    game.poll(port_manifest, delta_time=1.0)
    assert game.watch.blocker() == rule_game.NOT_FOUND
    game.watch.reset()
    game.feed(port_manifest, [1, 2, 3])
    assert game.watch.blocker() is None and game.watch.config == CFG
    port_manifest.behaviour.blocks["b4"].params["frames"] = 31
    game.poll(port_manifest, delta_time=1.0)
    assert game.watch.blocker() == rule_game.OTHER_BUILD


class Board:
    """A session whose memory records the bytes written."""

    def __init__(self) -> None:
        self.mem = self
        self.writes: list[tuple[int, int]] = []

    def write_u8(self, address: int, value: int) -> None:
        self.writes.append((address, value))


@pytest.mark.parametrize(
    ("kind", "byte"), [("on_enraged", RAGE_ON), ("on_calmed", RAGE_OFF)], ids=["enrage", "calm"]
)
def test_enraged_and_calmed_write_the_boards_rage_byte(
    port_manifest: Manifest, kind: str, byte: int
) -> None:
    board = Board()
    said = rule_game.FIRE[kind](board, CFG, port_manifest, Trigger(kind, "event", kind))  # type: ignore[arg-type]
    assert board.writes == [
        (CFG + int(addresses.EM_BLOCK.BOARD) + int(addresses.EM_BOARD.RAGE), byte)
    ]
    assert said.startswith("asked the game to ")


def test_fire_has_an_entry_for_a_signal_enraged_and_calmed_only() -> None:
    assert set(rule_game.FIRE) == {"on_signal", "on_enraged", "on_calmed"}
