# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import hashlib
import json

import pytest
from mhfu import checkout, codec, inject
from mhfu_port import build, constraints, hit_tables, layout, manifest, moves, verify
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
BUILT = {
    "brute_tigrex": "5e7e83f9955cabe50e28f7173061ea215c5a525ffed750d220678a99d29e29ba",
    "zinogre": "2c1be4023ceea38755abc5d28fc37b4ba31a000352de7b06e12162d9dba4493c",
}
"""sha256 of each manifest's build: changes only with an intended change to the port."""
HEAD = '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'


def clip(tracks: int) -> Clip:
    return Clip([Track() for _ in range(tracks)])


def donor(bones: int, *tracks: int, em: int | None = None) -> build.Donor:
    skeleton = Skeleton([Bone(parent=index - 1) for index in range(bones)])
    clips = {index + 1: clip(track_count) for index, track_count in enumerate(tracks)}
    return build.Donor(p3rd.Pmo(), skeleton, None, clips, em)


@pytest.mark.parametrize(("em_id", "want"), [(None, 58), (40, 40), (-1, None)])
def test_em(em_id, want):
    text = HEAD + (f"em_id = {em_id}\n" if em_id is not None else "")
    assert build.em_of(manifest.loads(text)) == want


def test_em_unknown_model():
    assert build.em_of(manifest.loads(HEAD.replace("5248", "7"))) is None


def test_record_map():
    donor_info = donor(6, 3, 3)
    assert build.record_map(donor_info, Build()) == {2: 0, 3: 1, 4: 2}
    assert build.record_map(donor_info, Build(bone_offset=0, skip_bones=[1])) == {0: 0, 2: 1, 3: 2}


def test_record_map_disagrees():
    with pytest.raises(ValueError, match="record count"):
        build.record_map(donor(6, 3, 4), Build())


@pytest.mark.parametrize(
    ("given", "records", "want"),
    [(None, {1: 0, 5: 3}, 6), (None, {}, 10), (4, {1: 0}, 4), (0, {}, 10), (12, {}, 10)],
)
def test_animated(given, records, want):
    assert build.animated(Build(animated=given), records, 10) == want


def anim(*widths: int) -> fu.Anim:
    streams: list[list[Clip | None]] = []
    for width in widths:
        streams += [[clip(width), None, clip(width)] if width else [None], [None]]
    return fu.Anim(streams)


def rig(streams: list[int], declared: int) -> Rig:
    parts = [stream for stream, width in enumerate(streams) for _ in range(width)]
    bones = [Bone(parent=index - 1, stream=stream) for index, stream in enumerate(parts)]
    skeleton = Skeleton(bones, params=[0, declared])
    return Rig(skeleton, [], [], streams, {}, 0, [])


def host() -> build.Host:
    entries = [b"skel", b"pmo", b"tmh", b"anim", b"rest"]
    return build.Host(Pac(entries, 16, b"tail"), Skeleton(), None, anim(2, 1))


def test_a_layout_knows_how_long_its_clips_are():
    donor_info = donor(1, 1, 1)
    donor_info.clips[2].tracks[0].channels.append(Channel(0x008, [Keyframe(0, 0), Keyframe(9, 9)]))
    got = build.layout(manifest.loads(HEAD), donor_info, host())
    assert got.frames == {entry: {1: 0, 2: 9}[clip_id] for entry, clip_id in got.entries.items()}


def test_pac():
    host_info, new = host(), anim(2, 1)
    out = Pac.from_bytes(build.pac(host_info, rig([2, 1], 3), pmo.Pmo(), b"textures", new))
    assert out.entries[TEXTURES:] == [b"textures", new.to_bytes(), b"rest"]
    assert out.tail == b"tail"
    assert Skeleton.from_bytes(out.entries[SKELETON]).params == [0, 3]
    keep = Pac.from_bytes(build.pac(host_info, rig([2, 1], 3), pmo.Pmo(), None, new))
    assert keep.entries[TEXTURES] == b"tmh"


@pytest.mark.parametrize(("streams", "declared"), [([2, 1], 4), ([2, 2], 4)])
def test_pac_disagrees(streams, declared):
    with pytest.raises(constraints.ConstraintError):
        build.pac(host(), rig(streams, declared), pmo.Pmo(), None, anim(2, 1))


def part(weighted: bool) -> Part:
    return Part([(0.0, 0.0, 0.0)], [], [], [], [], [[(1, 1.0)] if weighted else []], 0)


def binding(mode: build.Mode, bone_of: dict[int, int | None] | None = None) -> build.Binding:
    return build.Binding(mode, rig([2, 1], 3), bone_of or {}, {}, frozenset())


@pytest.mark.parametrize(
    ("asked", "mode", "weighted", "host_model", "want"),
    [
        ("auto", "source_skeleton", True, False, "source"),
        ("auto", "retarget", True, False, "auto"),
        ("source", "retarget", True, False, "source"),
        ("source", "source_skeleton", False, False, "auto"),
        ("transfer", "retarget", True, True, "transfer"),
        ("transfer", "retarget", True, False, "auto"),
    ],
)
def test_skin(monkeypatch, asked, mode, weighted, host_model, want):
    called: list[str] = []
    for name in ("source", "auto", "transfer"):
        monkeypatch.setattr(
            build.skins,
            name,
            lambda *args, track_count=name, **stream: called.append(track_count) or [],
        )
    monkeypatch.setattr(build.skins, "weld", lambda *args, **stream: called.append("weld"))
    host_info = build.Host(Pac(), Skeleton(), pmo.Pmo() if host_model else None, fu.Anim())
    _, used = build.skin([part(weighted)], Build(skin=asked), binding(mode), host_info)
    assert used == want
    assert called == (["auto", "weld"] if want == "auto" else [want])


def test_binding_retarget(monkeypatch):
    monkeypatch.setattr(build.rigs, "from_host", lambda host: rig([2, 1], 3))
    match = {0: 5, 1: None, 2: 5, 3: None}
    monkeypatch.setattr(build.retarget, "match", lambda donor, host: match)
    binding = build.binding(Build(), donor(6, 3), host(), 3)
    assert (binding.mode, binding.bone_of, binding.joint_of, binding.dead) == (
        "retarget",
        match,
        {5: 0},
        {1},
    )


def test_animation(monkeypatch):
    loc_y = next(bit for bit, kind in CHANNEL_BITS.items() if kind == ("loc", 1))
    lifted = Clip([Track([Channel(loc_y, [Keyframe(0, 0), Keyframe(0, 4)])]), Track()])
    donor_info = donor(3, 2)
    donor_info.clips[1] = lifted
    seen = {}
    monkeypatch.setattr(build.motion, "build", lambda *args: seen.update(args=args) or fu.Anim())
    bind = binding("retarget", {0: 1, 1: None, 2: 2})
    placed = layout.Layout({4: 1, 5: 1}, cuts={5: (1, 2)})
    build.animation(donor_info, host(), bind, {1: 0, 2: 1}, placed, 2.0)
    clips, entries, _, streams, track_of, keep = seen["args"]
    assert (entries, streams, track_of, keep) == ({4: 4, 5: 5}, [2, 1], {0: 0, 2: 1}, True)
    keys = clips[5].tracks[0].channels[0].keyframes
    assert clips[4].tracks[0].channels[0].keyframes[0].value == 32 and keys[-1] == (32, 2, 0, 0)


@pytest.mark.parametrize("name", sorted(BUILT))
def test_port(data, name):
    built = build.build(manifest.load(PORTS / f"{name}.toml"), data)
    assert (built.summary.mode, built.summary.skin) == ("source_skeleton", "source")
    assert built.summary.size == len(built.pac)
    entries = built.layout.entries
    assert built.summary.placed == len(entries) == len(list(verify.Port(built.pac).distinct()))
    assert built.summary.clips == len(set(entries.values()))
    assert hashlib.sha256(built.pac).hexdigest() == BUILT[name]


def test_cli(data, tmp_path):
    toml = PORTS / "brute_tigrex.toml"
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    out = tmp_path / "built" / "out.bin"
    out.parent.mkdir()
    assert main(["build", str(toml), "-o", str(out), *games]) == 0
    lib = tmp_path / "lib"
    assert main(["inject", str(toml), "--dir", str(tmp_path), "--lib", str(lib), *games]) == 0
    port_manifest = manifest.load(toml)
    port = port_manifest.port
    assert (tmp_path / port.pac).read_bytes() == out.read_bytes()
    assert (tmp_path / port.orig).read_bytes() == data.mhfu.read(port.host_frame)
    for module in (
        layout.module_name(port_manifest),
        layout.turns_module_name(port_manifest),
        moves.module_name(port_manifest),
        hit_tables.module_name(port_manifest),
    ):
        assert (lib / module).read_text() == (out.parent / module).read_text()
    assert (
        "  charge = 101,  -- MHP3rd 61\n" in (lib / layout.module_name(port_manifest)).read_text()
    )
    stamp = (lib / moves.module_name(port_manifest)).stat().st_mtime_ns
    assert main(["inject", str(toml), "--dir", str(tmp_path), "--lib", str(lib), *games]) == 0
    assert (lib / moves.module_name(port_manifest)).stat().st_mtime_ns == stamp, (
        "unchanged, not rewritten"
    )


def test_inject_writes_the_brain_splice_writes(data, tmp_path):
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    toml = PORTS / "brute_tigrex.toml"
    args = ["--dir", str(tmp_path), "--lib", str(tmp_path / "lib"), *games]
    assert main(["inject", str(toml), *args, "--brain", str(tmp_path / "inject.toml")]) == 0
    assert main(["splice", str(toml), "-o", str(tmp_path / "splice.toml"), *games]) == 0
    assert (tmp_path / "inject.toml").read_text() == (tmp_path / "splice.toml").read_text()


def test_inject_reports_the_manifests_facts(data, tmp_path):
    toml = PORTS / "brute_tigrex.toml"
    games = ["--data", str(data.mhfu.root), "--p3rd-data", str(data.p3rd.root)]
    report = tmp_path / "port.json"
    args = ["inject", str(toml), "--dir", str(tmp_path), "--lib", str(tmp_path / "lib")]
    assert main([*args, "--report", str(report), *games]) == 0
    problems: list[str] = []
    facts = codec.decode(inject.PortFacts, json.loads(report.read_text()), "report", problems)
    port = manifest.load(toml).port
    assert not problems
    assert facts == inject.PortFacts(
        port.name, port.pac, port.host_species, list(port.replace), moves=True
    )
