# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import importlib.util
import json
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest
from mhfu import checkout, codec, inject
from mhfu.scenario import model
from mhfu_ai_script import brainfile
from mhfu_live import stick
from mhfu_live.scenario import run
from ppsspp_debug import CACHE_ENV

SCENARIO = textwrap.dedent(
    """
    schema = 1
    name = "staged"
    [build]
    mods = ["mods/probe.lua"]
    libs = ["libs/helper.lua"]
    [start]
    rank = 1
    quest = "Giadrome"
    [[expect]]
    name = "always"
    always = "t >= 0"
    """
)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "mods").mkdir()
    (tmp_path / "mods/probe.lua").write_text("probe")
    (tmp_path / "libs").mkdir()
    (tmp_path / "libs/helper.lua").write_text("helper")
    (tmp_path / "framework/build").mkdir(parents=True)
    (tmp_path / "framework/build" / checkout.PRX_NAME).write_bytes(b"prx")
    (tmp_path / "framework/plugin.ini").write_text("[games]\n")
    return tmp_path


def scenario(text=SCENARIO, **replace):
    for old, new in replace.items():
        text = text.replace(old, new)
    return model.loads(text)


def test_stage_holds_the_build_and_nothing_else(root, tmp_path):
    tree = run.stage(scenario(), root, tmp_path / "work")
    assert tree == {
        checkout.PRX_NAME: b"prx",
        "plugin.ini": b"[games]\n",
        "mods/probe.lua": b"probe",
        "mods/lib/helper.lua": b"helper",
    }


def test_the_game_alone_has_no_prx_or_ini(root, tmp_path):
    alone = scenario(**{"[build]": '[build]\nprx = "none"'})
    tree = run.stage(alone, root, tmp_path / "work")
    assert set(tree) == {"mods/probe.lua", "mods/lib/helper.lua"}


def test_stage_is_rebuilt_from_scratch(root, tmp_path):
    work = tmp_path / "work"
    run.stage(scenario(), root, work)
    (root / "mods/probe.lua").write_text("changed")
    assert run.stage(scenario(), root, work)["mods/probe.lua"] == b"changed"


def test_a_missing_file_is_a_run_error(root, tmp_path):
    (root / "mods/probe.lua").unlink()
    with pytest.raises(run.RunError, match="probe.lua"):
        run.stage(scenario(), root, tmp_path / "work")


def test_cache_key_follows_the_deployed_bytes(root, tmp_path, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.setenv("MHFU_PPSSPP", sys.executable)
    launcher = run.Launcher(docker=True)
    (tmp_path / "stick").mkdir()
    args = (scenario(), tmp_path / "stick")
    first = run.cache_key(*args, launcher=launcher, root=root)
    assert first == run.cache_key(*args, launcher=launcher, root=root)
    (root / "mods/probe.lua").write_text("changed")
    assert run.cache_key(*args, launcher=launcher, root=root) != first


def test_check_names_what_the_model_cannot(root):
    assert run.check(scenario(), root) == []
    bad = scenario(
        **{
            "mods/probe.lua": "mods/none.lua",
            "rank = 1": "rank = 99",
            "[start]": '[start]\nlanguage = "klingon"',
        }
    )
    found = run.check(bad, root)
    assert any("start.rank" in problem for problem in found)
    assert any("start.language" in problem for problem in found)
    assert any("build.mods" in problem and "none.lua" in problem for problem in found)


@pytest.fixture
def ports(root, tmp_path, monkeypatch):
    """A port manifest and a builder that records its calls and reports `facts`."""
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache"))
    (root / "ports").mkdir()
    manifest = root / "ports/zin.toml"
    manifest.write_text("schema = 2\n")
    state = SimpleNamespace(
        calls=[],
        raw="",
        manifest=manifest,
        facts=inject.PortFacts("zin", "zin.bin", 75, moves=True),
        brain=False,
    )

    def fake_run_inject(path, built):
        state.calls.append(path.name)
        (built / "inject/zin.bin").write_bytes(b"pac")
        (built / "mods/lib/zin_moves.lua").write_text("return {}")
        report = state.raw or json.dumps(codec.encode(state.facts, defaults=True))
        (built / run.PORT_REPORT).write_text(report)
        if state.brain:
            (built / "brain").mkdir(exist_ok=True)
            (built / "brain/zin.mhai").write_bytes(b"MHAI")

    monkeypatch.setattr(run, "_run_inject", fake_run_inject)
    return state


PORT_BUILD = SCENARIO.replace(
    "[build]", '[build]\nports = ["ports/zin.toml"]\nreplaces = ["Giadrome", "75"]'
)


def test_a_port_rides_on_the_facts_the_builder_reports(root, tmp_path, ports):
    tree = run.stage(model.loads(PORT_BUILD), root, tmp_path / "work")
    assert ports.calls == ["zin.toml"]
    assert tree["inject/zin.bin"] == b"pac" and tree["mods/lib/zin_moves.lua"] == b"return {}"
    rider = tree["mods/zin.lua"].decode()
    assert rider == inject.port_mod("zin", "zin.bin", 75, [77, 75])
    assert {"mods/cli_bridge.lua", "mods/lib/mhfu_port.lua"} <= set(tree)


def test_port_assets_come_without_a_rider_or_bridge(root, tmp_path, ports):
    text = SCENARIO.replace("[build]", '[build]\nport_assets = ["ports/zin.toml"]')
    tree = run.stage(model.loads(text), root, tmp_path / "work")
    assert tree["inject/zin.bin"] == b"pac" and "mods/lib/mhfu_port.lua" in tree
    assert not {"mods/zin.lua", "mods/cli_bridge.lua"} & set(tree)


@pytest.fixture
def shipped(monkeypatch):
    """`_ship_brain` with no game data: records each brain file, answers its overlay."""
    paths = []

    def fake_ship_brain(path, stick_root):
        paths.append(path)
        return brainfile.load(path).overlay

    monkeypatch.setattr(run, "_ship_brain", fake_ship_brain)
    return paths


def test_a_port_brings_its_own_brain_container(root, tmp_path, ports, shipped):
    """It goes in by name, for the port's number; nothing ships onto the host's row."""
    ports.brain = True
    tree = run.stage(model.loads(PORT_BUILD), root, tmp_path / "work")
    assert tree["brain/zin.mhai"] == b"MHAI" and not shipped
    assert not [name for name in tree if name.startswith("mods/brain_row")]
    brainfile.save(brainfile.new(75), root / "em75.toml")
    text = PORT_BUILD.replace("[build]", '[build]\nbrains = ["em75.toml"]')
    tree = run.stage(model.loads(text), root, tmp_path / "work")
    assert tree["brain/zin.mhai"] == b"MHAI" and len(shipped) == 1, "the native's brain mod too"


def test_a_port_without_moves_rides_brainless(root, tmp_path, ports):
    ports.facts = dataclasses.replace(ports.facts, moves=False)
    tree = run.stage(model.loads(PORT_BUILD), root, tmp_path / "work")
    assert "moves = {}" in tree["mods/zin.lua"].decode()


def test_a_built_port_is_cached_by_its_manifest(root, tmp_path, ports):
    scenario = model.loads(PORT_BUILD)
    run.stage(scenario, root, tmp_path / "work")
    run.stage(scenario, root, tmp_path / "work")
    assert ports.calls == ["zin.toml"]
    ports.manifest.write_text("schema = 2\n# changed\n")
    run.stage(scenario, root, tmp_path / "work")
    assert ports.calls == ["zin.toml", "zin.toml"]


def test_two_runs_may_build_a_port_at_once(ports, monkeypatch):
    build, other = run._run_inject, []

    def beside_another(path, built):
        monkeypatch.setattr(run, "_run_inject", build)
        other.append(run.built_port(path))
        build(path, built)

    monkeypatch.setattr(run, "_run_inject", beside_another)
    built = run.built_port(ports.manifest)
    assert other == [built] and ports.calls == ["zin.toml"] * 2
    assert (built / "inject/zin.bin").is_file() and list(built.parent.iterdir()) == [built]


def test_an_edited_builder_or_other_game_data_is_a_new_key(root, tmp_path, ports, monkeypatch):
    scenario = model.loads(PORT_BUILD)
    package = tmp_path / "fakebuilder"
    package.mkdir()
    (package / "builder.py").write_text("one = 1\n")
    monkeypatch.setattr(run, "BUILDER_PACKAGES", ("fakebuilder",))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("MHFU_DATA", str(tmp_path / "data_a"))
    run.stage(scenario, root, tmp_path / "work")
    run.stage(scenario, root, tmp_path / "work")
    assert ports.calls == ["zin.toml"]
    (package / "builder.py").write_text("one = 2\n")
    run.stage(scenario, root, tmp_path / "work")
    assert len(ports.calls) == 2
    monkeypatch.setenv("MHFU_DATA", str(tmp_path / "data_b"))
    run.stage(scenario, root, tmp_path / "work")
    assert len(ports.calls) == 3


def test_the_real_builder_packages_are_found_without_importing_them():
    assert all(importlib.util.find_spec(name) for name in run.BUILDER_PACKAGES)
    assert len(run.builder_digest()) == 64


@pytest.mark.parametrize("name", ["MHFU_DATA", "MHP3RD_DATA", "MHFZ_DATA", "MHFZ_UNPACKED"])
def test_a_port_is_built_again_from_other_files(tmp_path, monkeypatch, name):
    monkeypatch.setattr(run, "BUILDER_PACKAGES", ())
    monkeypatch.setenv(name, str(tmp_path / "one"))
    first = run.builder_digest()
    monkeypatch.setenv(name, str(tmp_path / "two"))
    assert run.builder_digest() != first


def test_a_malformed_report_is_a_run_error(root, tmp_path, ports):
    ports.raw = '{"name": 1, "extra": true}'
    with pytest.raises(run.RunError, match="port report"):
        run.stage(model.loads(PORT_BUILD), root, tmp_path / "work")


def test_inject_port_failure_names_the_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 2, "", "no game data"),
    )
    with pytest.raises(run.RunError, match="no game data"):
        run._run_inject(tmp_path / "p.toml", tmp_path)


def test_install_of_a_stage_is_idempotent(root, tmp_path):
    tree = run.stage(scenario(), root, tmp_path / "work")
    first = stick.install(tmp_path / "psp", tree)
    target = stick.framework_dir(tmp_path / "psp") / "mods/probe.lua"
    mtime = target.stat().st_mtime_ns
    assert stick.install(tmp_path / "psp", tree) == first
    assert target.stat().st_mtime_ns == mtime
    assert inject.MODS_SUBDIR.endswith(stick.MODS_DIR)


def test_check_finds_the_files_a_step_names(root):
    text = (
        SCENARIO
        + """
[[step]]
at = 1.0
rig = "rewrite_mod"
args = ["probe.lua", "mods/v2.lua"]
[[step]]
at = 2.0
rig = "push_brain"
args = ["brains/em75.toml"]
"""
    )
    found = run.check(model.loads(text), root)
    assert any("v2.lua" in problem for problem in found)
    assert any("brains/em75.toml" in problem for problem in found)
    (root / "mods/v2.lua").write_text("v2")
    (root / "brains").mkdir()
    (root / "brains/em75.toml").write_text("")
    assert run.check(model.loads(text), root) == []
    other = text.replace('"probe.lua"', '"other.lua"')
    assert any(
        "not a mod of build.mods" in problem for problem in run.check(model.loads(other), root)
    )


POINTED = SCENARIO.replace("[start]", '[player]\nmap = "snow"\n[start]\npoint = "landing"')


def write_points(root, stage=99):
    (root / "snow").mkdir(exist_ok=True)
    (root / "snow/map.toml").write_text(
        f'[map]\nname = "snow"\nrow = 11\n[[point]]\nname = "landing"\nstage = {stage}\n'
        "at = [1.0, 2.0, 3.0]\n"
    )


def test_check_wants_the_start_point_in_the_points_document(root):
    scenario = model.loads(POINTED)
    assert any(
        "no such folder" in problem or "player.map" in problem
        for problem in run.check(scenario, root)
    )
    write_points(root)
    assert run.check(scenario, root) == []
    other = model.loads(POINTED.replace('"landing"', '"missing"'))
    assert any("start.point 'missing'" in problem for problem in run.check(other, root))


def test_editing_the_points_document_gives_a_new_cache_key(root, tmp_path, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.setenv("MHFU_PPSSPP", sys.executable)
    (tmp_path / "stick").mkdir()
    scenario = model.loads(POINTED)
    write_points(root)
    args = (scenario, tmp_path / "stick")
    launcher = run.Launcher(docker=True)
    first = run.cache_key(*args, launcher=launcher, root=root)
    assert first == run.cache_key(*args, launcher=launcher, root=root)
    write_points(root, stage=98)
    assert run.cache_key(*args, launcher=launcher, root=root) != first
    plain = run.cache_key(model.loads(SCENARIO), tmp_path / "stick", launcher=launcher, root=root)
    assert plain != first


PORT_MONSTER = SCENARIO.replace("[build]", '[build]\nnative_mods = ["mods/native.lua"]').replace(
    "[start]", '[[monster]]\nlabel = "port"\nspecies = "Tigrex"\nport = true\n[start]'
)


def test_a_port_monster_rides_the_given_port_or_stands_in_natively(root, tmp_path, ports):
    (root / "mods/native.lua").write_text("native")
    scenario = model.loads(PORT_MONSTER)
    native = run.stage(scenario, root, tmp_path / "work")
    assert native["mods/native.lua"] == b"native" and not ports.calls
    assert not {"mods/zin.lua", "mods/cli_bridge.lua"} & set(native)
    ridden = run.stage(scenario, root, tmp_path / "work", ports.manifest)
    assert ports.calls == ["zin.toml"] and "mods/native.lua" not in ridden
    assert ridden["inject/zin.bin"] == b"pac" and "mods/zin.lua" in ridden


def test_the_port_is_part_of_the_cache_key(root, tmp_path, ports, monkeypatch):
    monkeypatch.setenv("MHFU_PPSSPP", sys.executable)
    (root / "mods/native.lua").write_text("native")
    (tmp_path / "stick").mkdir()
    scenario, launcher = model.loads(PORT_MONSTER), run.Launcher(docker=True)
    args = (scenario, tmp_path / "stick")
    native = run.cache_key(*args, launcher=launcher, root=root)
    ridden = run.cache_key(*args, launcher=launcher, root=root, port=ports.manifest)
    assert native != ridden
    assert ridden == run.cache_key(*args, launcher=launcher, root=root, port=ports.manifest)


@pytest.mark.parametrize(
    "present, bound", [([0x4B, 0x48], 0x48), ([0x4B], 0x4B)], ids=["own_number", "hosts"]
)
def test_the_port_monster_binds_its_own_number_else_the_hosts(monkeypatch, present, bound):
    monsters = [SimpleNamespace(species=number, base=number) for number in present]
    monkeypatch.setattr(run, "big_monsters", lambda session: monsters)
    session = SimpleNamespace(wait=lambda found, timeout, what: found())
    world = SimpleNamespace(
        scenario=model.loads(PORT_MONSTER), session=session, monsters={}, port_species=0x4B
    )
    run._bind(world)
    assert world.monsters["port"].species == bound


@pytest.mark.parametrize("listed", ["ports", "port_assets"])
def test_a_builds_port_on_the_tigrex_is_bound_by_its_number(root, monkeypatch, listed):
    (root / "ports").mkdir(exist_ok=True)
    (root / "ports/own.toml").write_text("[port]\nhost_species = 75\n")
    built = f'[build]\n{listed} = ["ports/own.toml"]\n'
    text = PORT_MONSTER.replace('[build]\nnative_mods = ["mods/native.lua"]\n', built)
    scenario = model.loads(text)
    monsters = [SimpleNamespace(species=number, base=number) for number in (0x4B, 0x48)]
    monkeypatch.setattr(run, "big_monsters", lambda session: monsters)
    monkeypatch.setattr(run, "port_facts", lambda manifest: SimpleNamespace(host_species=75))
    session = SimpleNamespace(wait=lambda found, timeout, what: found())
    world = run._world(SimpleNamespace(session=session), scenario, root, None)
    run._bind(world)
    assert world.monsters["port"].species == 0x48
    assert not [problem for problem in run.check(scenario, root) if "port" in problem]
    unmarked = model.loads(text.replace("port = true\n", ""))
    problems = [problem for problem in run.check(unmarked, root) if "port = true" in problem]
    if listed == "port_assets":  # a mod may leave the port out, or bring a Tigrex beside it
        assert not problems
    else:
        (problem,) = problems
        assert "'port'" in problem and "ports/own.toml" in problem


def test_native_mods_must_exist(root):
    scenario = model.loads(PORT_MONSTER)
    assert any("native_mods" in problem for problem in run.check(scenario, root))


def test_a_build_is_staged_per_port_and_lane(tmp_path, monkeypatch):
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache"))
    scenario = model.loads(PORT_MONSTER)
    places = {
        run.work_dir(scenario),
        run.work_dir(scenario, tmp_path / "zin.toml"),
        run.work_dir(scenario, tmp_path / "zin.toml", 2),
        run.work_dir(scenario, tmp_path / "zin.toml", 5),
    }
    assert len(places) == 4
    assert run.work_dir(scenario, tmp_path / "zin.toml", 2).name == "staged.zin.lane2"


def test_port_facts_read_the_builders_report(root, ports):
    assert run.port_facts(ports.manifest) == ports.facts


def test_the_given_port_rides_on_the_scenarios_choice(root, tmp_path, ports):
    text = PORT_MONSTER.replace("[build]", '[build]\nreplaces = ["Giadrome"]')
    tree = run.stage(model.loads(text), root, tmp_path / "work", ports.manifest)
    assert tree["mods/zin.lua"].decode() == inject.port_mod("zin", "zin.bin", 75, [77])
