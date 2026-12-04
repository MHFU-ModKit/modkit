# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import inspect
from types import SimpleNamespace

import pytest
from mhfu import addresses
from mhfu.scenario import model, names
from mhfu_live import boot
from mhfu_live.rig import Rig
from mhfu_live.scenario import run

PLAYER_HP = addresses.PLAYER_ENTITY + addresses.ENTITY.HP
LOOP = """
schema = 1
name = "looped"
[start]
rank = 1
quest = "Giadrome"
[run]
seconds = 3.0
sample_hz = 1.0
[record]
shots_every = 1.0
shots_keep = 2
film = [[1.0, 2.0]]
[[step]]
at = 1.0
write = "player.health"
value = 77
[[step]]
at = 2.0
rig = "teleport"
args = [5.0, 6.0]
[[expect]]
name = "ends"
at_end = "t >= 0"
"""


@pytest.fixture
def loop(live_session, fake, clock, monkeypatch, tmp_path):
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 21))
    fake.poke("H", PLAYER_HP, 100)
    fake.poke("H", addresses.AREA_INDEX, 98)
    monkeypatch.setattr(live_session, "emulated", lambda: clock.now)
    shots, films = [], []

    def shoot(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        shots.append(path)
        return path

    rig = SimpleNamespace(session=live_session, teleports=[], shot=shoot)
    rig.teleport = lambda *args: rig.teleports.append(args)
    rig.film = lambda folder, seconds, fps: films.append((folder.name, seconds, fps))
    scenario = model.loads(LOOP)
    world = run.World(rig, scenario, tmp_path)
    sources = SimpleNamespace(log_lines=[], observe=lambda values: None, poll=lambda: None)
    return SimpleNamespace(
        execution=run.Execution(world, sources, tmp_path, None), rig=rig, shots=shots, films=films
    )


def test_the_timeline_fires_steps_and_samples_in_order(loop, fake):
    covered = loop.execution.run(None)
    assert covered >= 3.0
    assert [sample.time for sample in loop.execution.samples] == [0.0, 1.0, 2.0, 3.0]
    assert fake.peek("H", PLAYER_HP) == (77,)
    assert loop.rig.teleports == [(5.0, 6.0)]


def test_a_lockstep_run_makes_the_guards_writes_at_each_stop(loop, clock):
    order = []

    class Frames:
        def step(self, frames):
            order.append(("step", frames))
            clock.now += frames / run.FRAMES_PER_SECOND

    loop.execution.held = [SimpleNamespace(once=lambda now: order.append(("guard", now)))]
    loop.execution.run(Frames())
    kinds = [kind for kind, _ in order]
    assert kinds == ["guard", "step"] * 3
    assert [value for kind, value in order if kind == "guard"] == pytest.approx([0.0, 1.0, 2.0])


def test_shots_are_a_ring_and_a_film_window_starts_once(loop):
    loop.execution.run(None)
    assert (
        len(loop.execution.shots) == 2 and len(list((loop.execution.out / "shots").iterdir())) == 2
    )
    for thread in loop.execution.films:
        thread.join()
    assert loop.films == [("00", 1.0, run.FILM_FPS)]


def test_a_guard_trip_ends_the_run_early(loop, fake):
    fake.poke("H", PLAYER_HP, 0)
    loop.execution.run(None)
    assert [trip.guard for trip in loop.execution.trips] == ["G1"]
    assert len(loop.execution.samples) == 1


def test_the_wall_limit_ends_a_stuck_clock(loop, monkeypatch):
    monkeypatch.setattr(loop.execution.world.session, "emulated", lambda: 0.0)
    monkeypatch.setattr(run, "WALL_SLACK", -1000.0)
    with pytest.raises(run.RunError, match="wall limit"):
        loop.execution.run(None)


def test_goto_resets_the_area_baseline(loop, fake, monkeypatch):
    world = loop.execution.world
    monkeypatch.setitem(
        run.ACTIONS, "goto", lambda world, args: fake.poke("H", addresses.AREA_INDEX, 99)
    )
    assert run.fire(world, model.Step(at=1.0, rig="goto", args=["p"]), None) is True
    assert run.fire(world, model.Step(at=1.0, rig="teleport", args=[1.0, 2.0]), None) is False


def test_a_press_runs_at_the_games_own_speed(loop, monkeypatch):
    pressed = []
    session = loop.execution.world.session
    monkeypatch.setattr(session, "press", lambda button, frames: pressed.append((button, frames)))
    monkeypatch.setattr(boot, "is_fast", lambda session: False)
    run.fire(loop.execution.world, model.Step(at=1.0, press="triangle", frames=3), None)
    assert pressed == [("triangle", 3)]


CALL_SHAPE = {
    # action: (positional arguments the runner supplies itself, the keyword its one argument sets)
    "teleport": (0, None),
    "summon": (0, None),
    "hold": (0, None),
    "aim": (0, None),
    "goto": (1, None),
    "speed": (0, "fast"),
    "rewrite_mod": (0, None),
    "push_brain": (0, None),
}


def binds(method, supplied, keyword, count):
    """Whether `method` can be called with `count` step arguments as the runner calls it."""
    signature = inspect.signature(method)
    try:
        if keyword is None:
            signature.bind(None, *[0] * (count + supplied))
        else:
            signature.bind(None, *[0] * supplied, **({keyword: 0} if count else {}))
    except TypeError:
        return False
    return True


@pytest.mark.parametrize("action", sorted(names.ACTIONS))
def test_every_step_action_is_a_rig_method_of_that_arity(action):
    spec = names.ACTIONS[action]
    supplied, keyword = CALL_SHAPE[action]
    method = getattr(Rig, action)
    for count in range(spec.least, spec.most + 1):
        assert binds(method, supplied, keyword, count), f"{action} with {count} arguments"
    if spec.least:
        assert not binds(method, supplied, keyword, spec.least - 1)


def test_the_runner_has_an_action_for_each_name_and_no_other():
    assert set(run.ACTIONS) == set(names.ACTIONS)
