# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import json
from collections.abc import Sequence
from functools import partial
from types import SimpleNamespace

import pytest
from mhfu import checkout, codec, inject
from mhfu_ai_script.container import Head
from mhfu_port import (
    build,
    constraints,
    hit_tables,
    install,
    layout,
    manifest,
    mesh,
    moves,
    p3monster,
    verify,
)
from mhfu_port.brain import report
from mhfu_port.cli import main
from mhfu_port.manifest import Build
from mhfu_port.mesh import Part
from mhfu_port.model import SKELETON, TEXTURES
from mhfu_port.rig import Rig
from mhp_formats import fu, p3rd, pmo
from mhp_formats.anim import CHANNEL_BITS, Channel, Clip, Keyframe, Track
from mhp_formats.pac import Pac
from mhp_formats.skeleton import Bone, Skeleton

PORTS = checkout.ports()
HEAD = '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'


def clip(tracks: int) -> Clip:
    return Clip([Track() for _ in range(tracks)])


def donor(bones: int, *tracks: int) -> p3monster.Monster:
    skeleton = Skeleton([Bone(parent=index - 1) for index in range(bones)])
    clips = {index + 1: clip(track_count) for index, track_count in enumerate(tracks)}
    return p3monster.Monster(p3rd.Pmo(), skeleton, None, clips)


def test_record_map():
    donor_info = donor(3, 3, 3)
    assert p3monster.record_map(donor_info, Build()) == {0: 0, 1: 1, 2: 2}
    assert p3monster.record_map(donor_info, Build(bone_offset=1)) == {1: 0, 2: 1}


def test_record_map_disagrees():
    with pytest.raises(ValueError, match="record count"):
        p3monster.record_map(donor(6, 3, 4), Build())


@pytest.mark.parametrize(
    ("given", "records", "want"),
    [(None, {1: 0, 5: 3}, 6), (None, {}, 10), (4, {1: 0}, 4), (0, {}, 10), (12, {}, 10)],
)
def test_animated(given, records, want):
    assert p3monster.animated(Build(animated=given), records, 10) == want


def anim(*widths: int) -> fu.Anim:
    streams: list[list[Clip | None]] = []
    for width in widths:
        streams += [[clip(width), None, clip(width)] if width else [None], [None]]
    return fu.Anim(streams)


def rig(streams: list[int], roots: Sequence[int] = (0,)) -> Rig:
    parts = [stream for stream, width in enumerate(streams) for _ in range(width)]
    bones = [Bone(parent=index - 1, stream=stream) for index, stream in enumerate(parts)]
    skeleton = Skeleton(bones, params=list(roots))
    return Rig(skeleton, [], [], streams, {}, 0, [])


def host() -> build.Host:
    entries = [b"skel", b"pmo", b"tmh", b"anim", b"rest"]
    return build.Host(Pac(entries, 16, b"tail"), Skeleton(), anim(2, 1))


def test_a_layout_knows_how_long_its_clips_are():
    donor_info = donor(1, 1, 1)
    donor_info.clips[2].tracks[0].channels.append(Channel(0x008, [Keyframe(0, 0), Keyframe(9, 9)]))
    got = donor_info.layout(manifest.loads(HEAD), host())
    assert got.frames == {entry: {1: 0, 2: 9}[clip_id] for entry, clip_id in got.entries.items()}


def test_pac():
    host_info, new = host(), anim(2, 1)
    out = Pac.from_bytes(build.pac(host_info.pac, rig([2, 1]), pmo.Pmo(), b"textures", new))
    assert out.entries[TEXTURES:] == [b"textures", new.to_bytes(), b"rest"]
    assert out.tail == b"tail"
    assert Skeleton.from_bytes(out.entries[SKELETON]).params == [0]
    keep = Pac.from_bytes(build.pac(host_info.pac, rig([2, 1]), pmo.Pmo(), None, new))
    assert keep.entries[TEXTURES] == b"tmh"


@pytest.mark.parametrize(("streams", "roots"), [([2, 1], [0, 4]), ([2, 2], [0])])
def test_pac_disagrees(streams, roots):
    with pytest.raises(constraints.ConstraintError):
        build.pac(host().pac, rig(streams, roots), pmo.Pmo(), None, anim(2, 1))


def weighted_part(positions, influences) -> Part:
    return Part(list(positions), [], [(0.0, 0.0)] * len(positions), [], [], influences, 0)


def test_skin():
    part = weighted_part(
        [(0.0, 0.0, 0.0)] * 4,
        [[(4, 0.5), (7, 0.5)], [(7, 1.0)], [(4, 0.0), (5, 1.0)], [(4, 0.25), (6, 0.25), (5, 0.5)]],
    )
    (out,) = p3monster.skin([part], {4: 1, 5: 3, 6: 1})
    assert out.part is part
    assert out.influences == [[(1, 1.0)], [(0, 1.0)], [(3, 1.0)], [(1, 0.5), (3, 0.5)]]


def test_skin_cap():
    out_of = mesh.PALETTE
    kept = [[(joint, 1.0)] for joint in range(out_of)]
    rows = [*kept, *kept, [(out_of, 1.0)], [(0, 0.5), (out_of, 0.5)], [(0, 1.0), (1, 3.0)]]
    (out,) = p3monster.skin(
        [weighted_part([(0.0, 0.0, 0.0)] * len(rows), rows)], {bone: bone for bone in range(9)}
    )
    assert len(mesh.palette(out)) == mesh.PALETTE and out.influences[:out_of] == kept
    # a vertex left with none goes to the heaviest joint; what stays sums to one
    assert out.influences[-3:] == [[(1, 1.0)], [(0, 1.0)], [(0, 0.25), (1, 0.75)]]


def test_rigged():
    bones = [Bone(parent=index - 1) for index in range(4)] + [Bone(parent=-1)]
    source = dataclasses.replace(donor(5), skeleton=Skeleton(bones, [0, 4]))
    records = {bone: bone for bone in range(4)}
    whole = p3monster.rigged(Build(), source, host(), records)
    assert whole.animated == 4 + whole.lead_pad and len(whole.joint_of) == 5


def test_a_donor_without_weights_is_refused(monkeypatch):
    skeleton = Pac([Skeleton([Bone()]).to_bytes()]).to_bytes()
    data = SimpleNamespace(p3rd=SimpleNamespace(read=lambda file: skeleton))
    bare = weighted_part([(0.0, 0.0, 0.0)], [[]])
    monkeypatch.setattr(p3monster.mesh, "donor", lambda raw, geo: p3rd.Pmo())
    monkeypatch.setattr(p3monster.mesh, "parts", lambda model: [bare])
    with pytest.raises(ValueError, match="file 5249 carries no skin weights"):
        p3monster.read(manifest.loads(HEAD).source, data)


def test_animation(monkeypatch):
    loc_y = next(bit for bit, kind in CHANNEL_BITS.items() if kind == ("loc", 1))
    lifted = Clip([Track([Channel(loc_y, [Keyframe(0, 0), Keyframe(0, 4)])]), Track()])
    donor_info = donor(3, 2)
    donor_info.clips[1] = lifted
    seen = {}
    monkeypatch.setattr(
        p3monster.motion, "build", lambda *args: seen.update(args=args) or fu.Anim()
    )
    moved = dataclasses.replace(rig([2, 1]), joint_of={1: 0, 2: 2})
    moved.skeleton.bones[0].child = 1  # the root travel is carried on
    placed = layout.Layout({4: 1, 5: 1}, cuts={5: (1, 2)})
    p3monster.animation(donor_info, host(), moved, {1: 0, 2: 1}, placed, 2.0)
    clips, entries, _, streams, track_of = seen["args"]
    assert (entries, streams, track_of) == ({4: 4, 5: 5}, [2, 1], {0: 0, 2: 1})
    keys = clips[5].tracks[0].channels[0].keyframes
    assert clips[4].tracks[0].channels[0].keyframes[0].value == 32 and keys[-1] == (32, 2, 0, 0)


def test_summary(data):
    built = build.build(manifest.load(PORTS / "brute_tigrex.toml"), data)
    assert built.summary.size == len(built.pac)
    entries = built.layout.entries
    assert built.summary.placed == len(entries) == len(list(verify.Port(built.pac).distinct()))
    assert built.summary.clips == len(set(entries.values()))


def test_cli(data, tmp_path):
    toml = PORTS / "brute_tigrex.toml"
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    out = tmp_path / "built" / "out.bin"
    out.parent.mkdir()
    assert main(["build", str(toml), "-o", str(out), *games]) == 0
    lib = tmp_path / "lib"
    assert (
        main(["inject", str(toml), "--dir", str(tmp_path / "inject"), "--lib", str(lib), *games])
        == 0
    )
    port_manifest = manifest.load(toml)
    port = port_manifest.port
    assert (tmp_path / "inject" / port.pac).read_bytes() == out.read_bytes()
    held = Head.parse((tmp_path / "brain" / f"{port.name}.mhai").read_bytes())
    named = f"  brain_id = 0x{held.id:08X},\n"  # the id of the container beside them
    assert named in (lib / hit_tables.module_name(port_manifest)).read_text()
    for module in (
        layout.module_name(port_manifest),
        layout.turns_module_name(port_manifest),
        moves.module_name(port_manifest),
        hit_tables.module_name(port_manifest),
    ):  # `build` makes no container, so its module names none
        assert (lib / module).read_text().replace(named, "") == (out.parent / module).read_text()
    assert (
        "  charge = 101,  -- MHP3rd 61\n" in (lib / layout.module_name(port_manifest)).read_text()
    )
    stamp = (lib / moves.module_name(port_manifest)).stat().st_mtime_ns
    assert (
        main(["inject", str(toml), "--dir", str(tmp_path / "inject"), "--lib", str(lib), *games])
        == 0
    )
    assert (lib / moves.module_name(port_manifest)).stat().st_mtime_ns == stamp, (
        "unchanged, not rewritten"
    )


def test_inject_writes_nothing_when_the_splice_fails(data, tmp_path, capsys):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    text = (PORTS / "zinogre.toml").read_text(encoding="utf-8")
    assert "\nfatigue = true\n" in text
    (tmp_path / "zinogre.toml").write_text(text, encoding="utf-8")
    stick = tmp_path / "stick"
    args = ["--dir", str(stick / "inject"), "--lib", str(stick / "mods" / "lib"), *games]
    assert main(["inject", str(tmp_path / "zinogre.toml"), *args]) == 0

    def held():
        return {
            path.relative_to(stick): path.read_bytes()
            for path in stick.rglob("*")
            if path.is_file()
        }

    before = held()
    broken = text.replace("\nfatigue = true\n", "\n")
    (tmp_path / "zinogre.toml").write_text(broken, encoding="utf-8")
    capsys.readouterr()
    assert main(["inject", str(tmp_path / "zinogre.toml"), *args]) == 1
    assert "the splice has errors" in capsys.readouterr().err
    assert held() == before


def test_inject_writes_the_brain_splice_writes(data, tmp_path):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    toml = PORTS / "brute_tigrex.toml"
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(tmp_path / "lib"), *games]
    assert main(["inject", str(toml), *args, "--brain", str(tmp_path / "inject.toml")]) == 0
    assert main(["splice", str(toml), "-o", str(tmp_path / "splice.toml"), *games]) == 0
    assert (tmp_path / "inject.toml").read_text() == (tmp_path / "splice.toml").read_text()


def test_inject_says_a_leftover_brain_mod_of_the_host(data, tmp_path, capsys):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    lib = tmp_path / "mods" / "lib"
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(lib), *games]
    toml = PORTS / "brute_tigrex.toml"
    assert main(["inject", str(toml), *args]) == 0
    assert "still changes" not in capsys.readouterr().out
    stale = tmp_path / "mods" / inject.brain_module(75)
    stale.write_text("-- an earlier deploy\n")
    assert main(["inject", str(toml), *args]) == 0
    assert f"{stale} still changes em75's script" in capsys.readouterr().out
    assert stale.is_file()


def test_inject_reports_the_manifests_facts(data, tmp_path):
    toml = PORTS / "brute_tigrex.toml"
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    path = tmp_path / "port.json"
    args = ["inject", str(toml), "--dir", str(tmp_path / "inject"), "--lib", str(tmp_path / "lib")]
    assert main([*args, "--report", str(path), *games]) == 0
    problems: list[str] = []
    facts = codec.decode(inject.PortFacts, json.loads(path.read_text()), "report", problems)
    port = manifest.load(toml).port
    assert not problems
    assert facts == inject.PortFacts(port.name, port.pac, port.host_species, moves=True)


def test_the_install_chooses_who_the_port_replaces(data, tmp_path, capsys):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    mods = tmp_path / "mods"
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(mods / "lib"), *games]
    toml = PORTS / "brute_tigrex.toml"

    def install(*choice):
        assert main(["inject", str(toml), *args, *choice]) == 0
        return capsys.readouterr().out, inject.read_port_mod(mods / "brute_tigrex.lua")[1]

    said, chosen = install()
    assert chosen == [] and f"replaces nothing: mhfu-port inject {toml} --replace NAME" in said
    said, chosen = install("--replace", "Giadrome", "--replace", "75")
    assert chosen == [77, 75] and "brute_tigrex replaces Giadrome, Tigrex" in said
    said, chosen = install()
    assert chosen == [77, 75] and "brute_tigrex still replaces Giadrome, Tigrex" in said
    said, chosen = install("--replace", "none")
    assert chosen == [] and "replaces nothing" in said
    inject.write_port_mod(mods, "arzuros", "arzuros.bin", 75, [77])
    assert f"{mods / 'arzuros.lua'} is a port on the Tigrex too" in install()[0]
    assert (mods / "lib" / "mhfu_port.lua").read_bytes() == checkout.port_runtime().read_bytes()


@pytest.mark.parametrize("choice", [(), ("--replace", "Giadrome")])
def test_a_hand_written_mod_stops_the_install(data, tmp_path, capsys, choice):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    mods = tmp_path / "mods"
    mods.mkdir()
    mine = mods / "brute_tigrex.lua"
    mine.write_text("-- mine\n")
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(mods / "lib"), *games]
    toml = str(PORTS / "brute_tigrex.toml")
    assert main(["inject", toml, *args, *choice]) == 1
    assert "is not a generated mod, so it is not written over: move it away, or pass --no-mod" in (
        capsys.readouterr().err
    )
    assert mine.read_text() == "-- mine\n" and list(tmp_path.rglob("*")) == [mods, mine]
    if not choice:
        assert main(["inject", toml, *args, "--no-mod"]) == 0
        assert mine.read_text() == "-- mine\n"


def test_an_unknown_monster_name_lists_the_close_ones(capsys):
    with pytest.raises(SystemExit):
        main(["inject", "x.toml", "--replace", "Giadrom"])
    assert "unknown monster 'Giadrom': Giadrome" in capsys.readouterr().err


def test_the_container_goes_before_the_modules_and_neither_alone(monkeypatch, tmp_path):
    lib, box = tmp_path / "lib", tmp_path / "t.mhai"
    module, there = lib / "t_hit.lua", []

    def ship(*_):
        there.append(module.exists())
        return box

    def refuse(*_):
        raise OSError("stick full")

    monkeypatch.setattr(report, "ship_brain", ship)
    place = partial(report.place_port, (object(), tmp_path), object())
    assert place({module.name: "old"}, lib) == [box, module]
    assert place({module.name: "old"}, lib) == [box] and there == [False, True]
    monkeypatch.setattr(report, "ship_brain", refuse)
    with pytest.raises(OSError, match="stick full"):
        place({module.name: "new"}, lib)
    assert module.read_text() == "old" and list(lib.iterdir()) == [module]
    monkeypatch.setattr(report, "ship_brain", lambda *_: pytest.fail("the container went"))
    (lib / "t_moves.lua.tmp").mkdir()
    with pytest.raises(OSError):
        place({module.name: "new", "t_moves.lua": "new"}, lib)
    assert module.read_text() == "old"


def chosen(tmp_path, host, replaces=(), small=()):
    port = SimpleNamespace(name="zin", pac="zin.bin", host_species=host)
    return install.Choice(port, tmp_path, list(replaces), False, "choose so", list(small))


def test_a_port_on_another_host_takes_every_one_of_it(tmp_path, capsys):
    inject.write_port_mod(tmp_path, "arz", "arz.bin", 75, [77])
    install.place(chosen(tmp_path, 1), tmp_path / "lib")
    said = capsys.readouterr().out
    assert "every Rathian becomes zin" in said
    assert "replaces nothing" not in said and "arz.lua" not in said
    inject.write_port_mod(tmp_path, "esp", "esp.bin", 1, [])
    install.place(chosen(tmp_path, 1, [77], [77]), tmp_path / "lib")
    said = capsys.readouterr().out
    assert "zin replaces Giadrome" in said and "esp.lua is a port on the Rathian too" in said
    assert "Giadrome is never a quest's big monster: zin will not come up in its place" in said


def test_an_install_outside_a_checkout_names_the_library(tmp_path, capsys, monkeypatch):
    def none():
        raise FileNotFoundError("no checkout")

    monkeypatch.setattr(checkout, "port_runtime", none)
    install.place(None, tmp_path)
    assert f"{tmp_path / 'mhfu_port.lua'} may be missing or older" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


def test_a_species_no_quest_has_as_big_monster_is_named(data):
    assert install._never_big(data.mhfu, 70) and not install._never_big(data.mhfu, 75)
    assert install._never_big(data.mhfu, 200)


def test_the_ports_own_number_is_not_replaced(capsys):
    with pytest.raises(SystemExit):
        main(["inject", "x.toml", "--replace", "72"])
    assert "the number a port gets" in capsys.readouterr().err


@pytest.mark.parametrize("mine", ["ported_brute.lua", "older_rig.lua"])
def test_another_mod_that_defines_the_port_stops_the_install(data, tmp_path, capsys, mine):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    mods = tmp_path / "mods"
    mods.mkdir()
    examples = checkout.port_runtime().parents[3] / "lua" / "examples"
    text = (examples / "ported_brute.lua").read_text()
    (mods / mine).write_text(text)
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(mods / "lib"), *games]
    toml = str(PORTS / "brute_tigrex.toml")
    assert main(["inject", toml, *args]) == 1
    assert f"{mods / mine} defines brute_tigrex too" in capsys.readouterr().err
    assert list(tmp_path.rglob("*")) == [mods, mods / mine]
    assert main(["inject", toml, *args, "--no-mod"]) == 0
    assert (mods / "lib" / "mhfu_port.lua").is_file()


def test_the_mod_is_written_before_the_report(data, tmp_path):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    mods = tmp_path / "mods"
    args = ["--dir", str(tmp_path / "inject"), "--lib", str(mods / "lib"), *games]
    path = tmp_path / "none" / "port.json"
    assert main(["inject", str(PORTS / "brute_tigrex.toml"), *args, "--report", str(path)]) == 1
    assert (mods / "brute_tigrex.lua").is_file()
