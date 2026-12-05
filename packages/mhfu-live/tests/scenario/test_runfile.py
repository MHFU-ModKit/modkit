# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mhfu import addresses
from mhfu.scenario import ScenarioError, load_result, model, verdict
from mhfu_live import framework as framework_status
from mhfu_live.scenario import cache, run
from mhfu_live.session import Launcher
from ppsspp_debug import DebuggerError

TEXT = """
schema = 1
name = "filed"
monster = [{ label = "tigrex", species = "Tigrex", summon = { distance = 300.0 }, hold = true }]
[start]
rank = 1
quest = "Giadrome"
[player]
health = 50
position = [10.0, 20.0]
facing = 90.0
weapon = "drawn"
[rng]
seed = 7
[run]
speed = 50
[[expect]]
name = "always"
always = "t >= 0"
"""
TIGREX = addresses.RAM.start + 0x90_0000
PLAYER = addresses.PLAYER_ENTITY


class RecordingRig:
    def __init__(self, session):
        self.session = session
        self.calls = []
        self.guards = []
        self.closed = False

    def teleport(self, *args):
        self.calls.append(("teleport", args))

    def summon(self, monster, **kwargs):
        self.calls.append(("summon", monster.base, kwargs))

    def hold(self, monster):
        self.calls.append(("hold", monster.base))

    def speed(self, *, fast):
        self.calls.append(("speed", fast))

    def pin(self, what, *, cull):
        self.calls.append(("pin", tuple(what), cull))
        self.guards.append(Threaded(self.calls))

    def load(self, state):
        self.calls.append(("load", state))

    def close(self):
        self.closed = True


@pytest.fixture
def game(fake, live_session, clock):
    fake.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 9 + [TIGREX] + [0] * 11))
    fake.poke("I", TIGREX + addresses.ENTITY.VTABLE, addresses.TIGREX_VTABLE)
    fake.poke("B", TIGREX + addresses.ENTITY.SPECIES, 0x4B)
    fake.poke("H", PLAYER + addresses.ENTITY.MAX_HP, 150)
    return fake


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_setup_applies_the_player_the_monsters_and_the_seed(
    game, live_session, monkeypatch, tmp_path
):
    seeds = []
    monkeypatch.setattr(run.timecontrol, "pin_rng", lambda session, seed: seeds.append(seed))
    rig = RecordingRig(live_session)
    world = run.World(rig, model.loads(TEXT), tmp_path)
    run.setup(world)
    run.begin(world, None)
    assert world.monsters["tigrex"].base == TIGREX
    assert rig.calls == [
        ("teleport", (10.0, 20.0)),
        ("summon", TIGREX, {"distance": 300.0, "bearing": None}),
        ("hold", TIGREX),
    ]
    assert game.peek("H", PLAYER + addresses.ENTITY.HP) == (50,)
    assert game.peek("H", PLAYER + addresses.ENTITY.YAW) == (0x4000,)
    assert game.peek("B", addresses.WEAPON_DRAWN) == (1,)
    assert seeds == [7]
    run.begin(world, 99)
    assert seeds == [7, 99]


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_speed_fast_and_percent(game, live_session, tmp_path):
    rig = RecordingRig(live_session)
    fast = model.loads(TEXT.replace("speed = 50", 'speed = "fast"'))
    world = run.World(rig, fast, tmp_path)
    run.setup(world)
    run.begin(world, None)
    assert ("speed", True) in rig.calls
    run._percent(run.World(rig, fast, tmp_path), [])
    assert rig.calls[-1] == ("speed", False)
    run._percent(run.World(rig, fast, tmp_path), [60])
    assert live_session.client.speed().percent == 60


def test_a_missing_species_is_a_run_error(game, live_session, tmp_path, monkeypatch):
    monkeypatch.setattr(run, "BIND_TIMEOUT", 0.5)
    game.poke("21I", addresses.ENTITY_REGISTRY, *([0] * 21))
    world = run.World(RecordingRig(live_session), model.loads(TEXT), tmp_path)
    with pytest.raises(run.RunError, match="Tigrex"):
        run.setup(world)


class Stop(Exception):
    pass


class Threaded:
    """A guard whose thread start is recorded."""

    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        self.calls.append(("thread",))
        return self

    def __exit__(self, *exc):
        return None


def halt(monkeypatch, rig):
    """`_execute` up to its run: the sources arming in `rig.calls`, and the guards the run makes
    the writes of in the list returned."""
    held = []

    class Armed:
        log_lines: list[str] = []

        def __init__(self, *args):
            pass

        def __enter__(self):
            rig.calls.append(("sources",))
            return self

        def __exit__(self, *exc):
            return None

    class Halted:
        samples: list = []
        shots: list = []

        def __init__(self, *args, **kwargs):
            held.extend(kwargs.get("held", []))

        def run(self, frames):
            raise Stop

    monkeypatch.setattr(run, "Sources", Armed)
    monkeypatch.setattr(run, "Execution", Halted)
    monkeypatch.setattr(run.timecontrol, "pin_rng", lambda session, seed: None)
    return held


NO_PRX = TEXT.replace("[rng]", '[build]\nprx = "none"\n[rng]')


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_the_files_acts_come_after_the_sources_arm(game, live_session, monkeypatch, tmp_path):
    rig = RecordingRig(live_session)
    halt(monkeypatch, rig)
    launcher = SimpleNamespace(stick=lambda: tmp_path)
    with pytest.raises(Stop):
        run._execute(
            run.World(rig, model.loads(NO_PRX), tmp_path), launcher, tmp_path, None, run.Outcome()
        )
    assert [call[0] for call in rig.calls] == ["teleport", "sources", "summon", "hold"]


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_lockstep_file_sets_up_stopped_on_its_state_again(
    game, live_session, monkeypatch, tmp_path
):
    rig = RecordingRig(live_session)
    held = halt(monkeypatch, rig)

    class Stepped:
        def __init__(self, session):
            pass

        def __enter__(self):
            rig.calls.append(("frames",))
            return self

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(run.timecontrol, "Frames", Stepped)
    text = NO_PRX.replace("[run]", "[run]\nlockstep = true").replace(
        "weapon", 'pin = ["health"]\nweapon'
    )
    state = tmp_path / "start.ppst"
    outcome = run.Outcome(started=run.Started(rig, "state", "key", 1.0, state))
    launcher = SimpleNamespace(stick=lambda: tmp_path)
    with pytest.raises(Stop):
        run._execute(run.World(rig, model.loads(text), tmp_path), launcher, tmp_path, None, outcome)
    assert [call[0] for call in rig.calls] == [
        "frames",
        "load",
        "teleport",
        "pin",
        "sources",
        "summon",
        "hold",
    ]
    assert rig.calls[1] == ("load", state) and held == rig.guards


def test_alive_needs_every_periodic_beat_to_advance(live_session, clock, monkeypatch, status):
    readings = iter(
        [
            status({name: 1 for name in addresses.FW_THREAD.names}),
            status({name: 1 for name in addresses.FW_THREAD.names} | {"lua_host": 3}),
        ]
    )
    monkeypatch.setattr(framework_status, "status", lambda mem: next(readings))
    ok, why = run.alive(live_session)
    assert not ok and "framework" in why and "lua_exec" not in why
    monkeypatch.setattr(framework_status, "status", lambda mem: None)
    assert run.alive(live_session) == (False, "no framework status block")
    movers = {name: 5 for name in addresses.FW_THREAD.names if name != "lua_exec"}
    readings = iter([status({}), status(movers)])
    monkeypatch.setattr(framework_status, "status", lambda mem: next(readings))
    assert run.alive(live_session) == (True, "")
    readings = iter([status({}), status(movers, layout=99)])
    monkeypatch.setattr(framework_status, "status", lambda mem: next(readings))
    assert not run.alive(live_session)[0]


# --- one run and the file ---


@pytest.fixture
def filed(tmp_path, monkeypatch):
    stick = tmp_path / "stick"
    stick.mkdir()
    monkeypatch.setenv("MHFU_MEMSTICK", str(stick))
    monkeypatch.setenv(cache.CACHE_ENV, str(tmp_path / "cache"))
    path = tmp_path / "filed.toml"
    path.write_text(TEXT.replace("[rng]", '[build]\nprx = "none"\n[rng]'))
    client = SimpleNamespace(
        status=lambda: SimpleNamespace(stepping=False, pc=0x8800000),
        breakpoints=lambda: [SimpleNamespace(address=0x8801000)],
    )
    rig = RecordingRig(SimpleNamespace(client=client))
    started = run.Started(rig, "state", "key", 1.5, tmp_path / "key.ppst")
    outcome = run.Outcome()
    stopped = []
    monkeypatch.setattr(Launcher, "stop", lambda self: stopped.append(self) or 0)
    monkeypatch.setattr(run, "stage", lambda scenario, root, work, port=None: {"mods/a.lua": b"a"})
    monkeypatch.setattr(run, "start", lambda *args, **kwargs: started)
    return SimpleNamespace(path=path, rig=rig, stopped=stopped, tmp=tmp_path, outcome=outcome)


def run_once(filed, execute):
    def fake_execute(world, launcher, out, seed, outcome):
        execute(outcome)

    run._execute = fake_execute
    return run.run_file(
        filed.path, lane=None, out=filed.tmp / "out", launcher=Launcher(docker=True)
    )


@pytest.fixture(autouse=True)
def restore_execute():
    original = run._execute
    yield
    run._execute = original


def passing(outcome):
    outcome.series_sha256 = "abc"
    outcome.checks = [verdict.CheckResult("always", "always", "pass", verdict.Evidence())]
    outcome.emulated = 30.0


def test_a_run_writes_its_result_and_closes_the_rig(filed):
    result = run_once(filed, passing)
    assert result.verdict == "pass" and result.start.mode == "state" and filed.rig.closed
    assert (
        result.series_sha256 == "abc"
        and result.clock.emulated == 30.0
        and result.build.manifest == {"mods/a.lua": run.hashlib.sha256(b"a").hexdigest()}
    )
    assert load_result(filed.tmp / "out/result.json") == result
    assert result.scenario.name == "filed" and result.exit_code == 0


def test_a_debugger_timeout_is_g5_and_restarts_the_lane(filed):
    def timeout(outcome):
        raise TimeoutError("no answer")

    result = run_once(filed, timeout)
    assert result.verdict == "error" and [guard.guard for guard in result.guards] == ["G5"]
    assert len(filed.stopped) == 1 and filed.rig.closed
    assert any("no answer" in line for line in result.log)
    assert "debugger state: stepping False, pc 0x8800000, breakpoints ['0x8801000']" in result.log


def test_a_debugger_error_is_g5_too(filed):
    def refuse(outcome):
        raise DebuggerError("cpu.stepping", "busy")

    assert run_once(filed, refuse).guards[0].guard == "G5"


def test_a_setup_failure_is_an_error_without_a_guard(filed):
    def fail(outcome):
        raise run.RunError("no Tigrex")

    result = run_once(filed, fail)
    assert result.verdict == "error" and result.guards == []
    assert "RunError: no Tigrex" in result.log and filed.rig.closed


def test_a_tripped_invalid_guard_makes_the_run_invalid(filed):
    def died(outcome):
        passing(outcome)
        outcome.trips = [verdict.GuardTrip("G1", "died")]

    result = run_once(filed, died)
    assert result.verdict == "invalid" and result.exit_code == 2


def test_repeat_keeps_every_runs_result_and_aggregates(filed, monkeypatch):
    verdicts = iter(["pass", "fail", "pass"])

    def sometimes(outcome):
        passing(outcome)
        outcome.error = False
        if next(verdicts) == "fail":
            outcome.checks = [verdict.CheckResult("always", "always", "fail", verdict.Evidence())]

    run._execute = lambda world, launcher, out, seed, outcome: sometimes(outcome)
    result = run.run_file(
        filed.path, lane=None, out=filed.tmp / "many", repeat=3, launcher=Launcher(docker=True)
    )
    assert result.verdict == "fail"
    assert result.artifacts == [f"run-{number}/result.json" for number in (1, 2, 3)]
    assert [
        json.loads((filed.tmp / f"many/run-{number}/result.json").read_text())["verdict"]
        for number in (1, 2, 3)
    ] == ["pass", "fail", "pass"]


def test_an_error_stops_the_repeats(filed):
    calls = []

    def fail(outcome):
        calls.append(1)
        raise run.RunError("x")

    run._execute = lambda world, launcher, out, seed, outcome: fail(outcome)
    result = run.run_file(
        filed.path, lane=None, out=filed.tmp / "e", repeat=3, launcher=Launcher(docker=True)
    )
    assert result.verdict == "error" and len(calls) == 1


def test_a_file_that_does_not_check_is_refused(filed):
    filed.path.write_text(TEXT.replace("rank = 1", "rank = 99"))
    with pytest.raises(ScenarioError, match="start.rank"):
        run.run_file(filed.path, lane=None, out=filed.tmp / "o", launcher=Launcher(docker=True))


def test_a_route_without_the_extracted_game_fails_before_a_boot(filed, monkeypatch):
    (filed.tmp / "points").mkdir()
    (filed.tmp / "points" / "map.toml").write_text(
        '[map]\nname = "p"\nrow = 11\n[[point]]\nname = "here"\nstage = 99\nat = [1.0, 0.0, 2.0]\n'
    )
    filed.path.write_text(
        TEXT.replace("position = [10.0, 20.0]", 'map = "points"\npoint = "here"').replace(
            "[rng]", '[build]\nprx = "none"\n[rng]'
        )
    )
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monkeypatch.setattr(run, "start", lambda *args, **kwargs: pytest.fail("booted"))
    with pytest.raises(FileNotFoundError, match="MHFU_DATA"):
        run.run_file(
            filed.path,
            lane=None,
            out=filed.tmp / "o",
            launcher=Launcher(docker=True),
            root=filed.tmp,
        )


def test_checkpoints_are_refused_with_docker(filed):
    filed.path.write_text(TEXT.replace("[rng]", "[record]\ncheckpoints = 5.0\n[rng]"))
    with pytest.raises(ValueError, match="docker"):
        run.run_file(filed.path, lane=None, out=filed.tmp / "o", launcher=Launcher(docker=True))


def test_an_out_dir_in_an_unignored_work_tree_is_refused(filed):
    import subprocess

    subprocess.run(["git", "init", "-q", str(filed.tmp / "repo")], check=True)
    with pytest.raises(ValueError, match="does not ignore"):
        run.run_file(
            filed.path, lane=None, out=filed.tmp / "repo/out", launcher=Launcher(docker=True)
        )


def test_the_lane_argument_picks_the_lane(filed, monkeypatch):
    seen = []
    monkeypatch.setattr(
        run,
        "_one_run",
        lambda scenario, source, launcher, *rest, **kwargs: (
            seen.append(launcher.lane)
            or run._result(
                run.Context(scenario, source, launcher, "k", {}, ("", ""), 0.0), run.Outcome(), []
            )
        ),
    )
    monkeypatch.setattr(Launcher, "stick", lambda self: filed.tmp / "stick")
    run.run_file(filed.path, lane=4, out=filed.tmp / "lane", launcher=Launcher())
    assert seen == [4]


def test_screenshots_are_kept_for_a_run_that_does_not_pass(filed):
    def with_shot(outcome, verdict_name):
        (filed.tmp / "out" / "shots").mkdir(parents=True, exist_ok=True)
        (filed.tmp / "out/shots/0000.png").write_bytes(b"png")
        outcome.shots = ["shots/0000.png"]
        passing(outcome)
        if verdict_name == "fail":
            outcome.checks = [verdict.CheckResult("always", "always", "fail", verdict.Evidence())]

    run._execute = lambda world, launcher, out, seed, outcome: with_shot(outcome, "pass")
    result = run.run_file(
        filed.path, lane=None, out=filed.tmp / "out", launcher=Launcher(docker=True)
    )
    assert result.verdict == "pass" and result.artifacts == []
    assert not (filed.tmp / "out/shots").exists()
    run._execute = lambda world, launcher, out, seed, outcome: with_shot(outcome, "fail")
    result = run.run_file(
        filed.path, lane=None, out=filed.tmp / "out", launcher=Launcher(docker=True)
    )
    assert result.verdict == "fail" and result.artifacts == ["shots/0000.png"]
    assert (filed.tmp / "out/shots/0000.png").exists()


PORTED = TEXT.replace("hold = true }", "hold = true, port = true }")


def test_a_port_reaches_the_stage_and_the_world(filed, monkeypatch):
    (filed.tmp / "ports").mkdir()
    (filed.tmp / "ports/p.toml").write_text("")
    filed.path.write_text(PORTED.replace("[rng]", '[build]\nprx = "none"\n[rng]'))
    staged, worlds = [], []
    monkeypatch.setattr(
        run, "stage", lambda scenario, root, work, port=None: staged.append((work.name, port)) or {}
    )
    monkeypatch.setattr(run, "port_facts", lambda manifest: SimpleNamespace(host_species=0x4B))
    run._execute = lambda world, launcher, out, seed, outcome: (
        worlds.append(world.port_species) or passing(outcome)
    )
    result = run.run_file(
        filed.path,
        lane=None,
        out=filed.tmp / "out",
        launcher=Launcher(docker=True),
        root=filed.tmp,
        port=Path("ports/p.toml"),
    )
    assert result.verdict == "pass" and worlds == [0x4B]
    assert staged == [("filed.p", Path("ports/p.toml"))]


def test_without_a_port_the_native_host_runs(filed, monkeypatch):
    filed.path.write_text(PORTED.replace("[rng]", '[build]\nprx = "none"\n[rng]'))
    worlds = []
    run._execute = lambda world, launcher, out, seed, outcome: (
        worlds.append(world.port_species) or passing(outcome)
    )
    run.run_file(filed.path, lane=None, out=filed.tmp / "out", launcher=Launcher(docker=True))
    assert worlds == [None]


def test_a_port_needs_a_port_monster_and_a_manifest(filed):
    with pytest.raises(ScenarioError, match="port = true"):
        run.run_file(
            filed.path,
            lane=None,
            out=filed.tmp / "o",
            launcher=Launcher(docker=True),
            port=Path("p.toml"),
        )
    filed.path.write_text(PORTED.replace("[rng]", '[build]\nprx = "none"\n[rng]'))
    with pytest.raises(ScenarioError, match="no such manifest"):
        run.run_file(
            filed.path,
            lane=None,
            out=filed.tmp / "o",
            launcher=Launcher(docker=True),
            root=filed.tmp,
            port=Path("none.toml"),
        )


@pytest.mark.parametrize("fake", [True], indirect=True)
def test_a_port_monster_binds_the_ports_host_species(game, live_session, tmp_path):
    scenario = model.loads(PORTED.replace('species = "Tigrex"', 'species = "Giadrome"'))
    world = run.World(RecordingRig(live_session), scenario, tmp_path, port_species=0x4B)
    run.setup(world)
    assert world.monsters["tigrex"].base == TIGREX


def test_start_file_builds_starts_sets_up_and_leaves_the_emulator_up(filed, monkeypatch):
    done = []
    monkeypatch.setattr(run, "setup", lambda world: done.append(world.scenario.name))
    started = run.start_file(filed.path, lane=3, launcher=Launcher(docker=True))
    assert done == ["filed"] and filed.rig.closed and started.mode == "state"
    assert filed.stopped == []  # the emulator is left running


def test_start_file_closes_the_rig_when_setup_fails(filed, monkeypatch):
    def fail(world):
        raise run.RunError("no tigrex")

    monkeypatch.setattr(run, "setup", fail)
    with pytest.raises(run.RunError, match="no tigrex"):
        run.start_file(filed.path, lane=3, launcher=Launcher(docker=True))
    assert filed.rig.closed


def test_start_file_refuses_a_file_that_does_not_check(filed):
    with pytest.raises(ScenarioError, match="--port needs"):
        run.start_file(
            filed.path, lane=3, port=Path("ports/x.toml"), launcher=Launcher(docker=True)
        )
    filed.path.write_text(TEXT.replace("rank = 1", "rank = 99"))
    with pytest.raises(ScenarioError, match="start.rank"):
        run.start_file(filed.path, lane=3, launcher=Launcher(docker=True))
