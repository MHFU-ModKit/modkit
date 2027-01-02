# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober

import pytest
from mhfu import checkout
from mhfu_port import build, hosts, layout, manifest, p3monster, travel
from mhfu_port.manifest import Clip as Named
from mhfu_port.motion import frames
from mhp_formats import fu
from mhp_formats.anim import Channel, Clip, Keyframe, Track

PORTS = checkout.ports()
TIGREX = 75


def host(entries: set[int], partial: set[int] = frozenset(), slots: int = 100) -> fu.Anim:
    """Three parts filling `entries` (under 100), part 1 alone filling `partial`."""
    streams: list[list[Clip | None]] = [[None] * slots for _ in range(6)]
    clip = Clip()
    for entry in entries:
        for index in range(3):
            streams[2 * index][entry] = clip
    for entry in partial:
        streams[2][entry] = clip
    return fu.Anim(streams)


def test_capacity():
    assert layout.capacity(host({1}), TIGREX) == 123
    assert layout.capacity(host({1}), 99) == 100
    assert layout.capacity(host({1}), 1) == 101
    assert layout.capacity(host({1}, slots=10), TIGREX) == 10
    odd = host({1})
    odd.streams[1][30] = odd.streams[3][30] = odd.streams[5][30] = Clip()
    assert layout.capacity(odd, 99) == 131


def test_partial():
    assert layout.partial(host({1, 2}, {24, 25}), 123) == {24, 25}


def test_pack():
    """Ids under the capacity in their own entries, past the partial one; the rest by id into
    the free entries the host fills, then the lowest others."""
    got = layout.plan({}, {1, 2, 4, 6, 100, 101, 205}, host({1, 2, 3, 5}, {4}), TIGREX)
    assert got.entries == {1: 1, 2: 2, 3: 4, 5: 205, 6: 6, 100: 100, 101: 101}
    assert (got.placed, got.partial, got.unplaced, got.ids[205]) == (set(), {4}, (), 5)


def test_manifest_first():
    named = {"run": Named(3, source=205), "idle": Named(2), "howl": Named(1, source=206)}
    got = layout.plan(named, {1, 2, 205, 206}, host({1, 2, 3}), TIGREX)
    assert got.entries == {0: 1, 1: 206, 2: 2, 3: 205}
    assert got.placed == {1, 2, 3}


def test_pin_swaps():
    """A pin takes the entry; the clip the packer had there takes the entry the pin freed."""
    ids, host_info = {1, 2, 4, 6, 100, 101, 205}, host({1, 2, 3, 5}, {4})
    base = layout.plan({}, ids, host_info, TIGREX)
    got = layout.plan({"a": Named(1, source=205)}, ids, host_info, TIGREX)
    assert layout.moved(base, got) == {1: (1, 5), 205: (5, 1)}
    chain = {"a": Named(1, source=205), "b": Named(5, source=101)}
    assert layout.moved(base, layout.plan(chain, ids, host_info, TIGREX)) == {
        1: (1, 101),
        101: (101, 5),
        205: (5, 1),
    }


def test_pin_to_empty():
    ids, host_info = {1, 2, 100, 101, 205}, host({1, 2, 3, 5})
    base = layout.plan({}, ids, host_info, TIGREX)
    got = layout.plan({"a": Named(40, source=100)}, ids, host_info, TIGREX)
    assert layout.moved(base, got) == {100: (100, 40)}


def test_pin_from_full():
    """A pinned clip the packer had no entry for leaves the one it takes over unplaced."""
    ids, host_info = {0, 1, 2, 100}, host({0}, slots=3)
    base = layout.plan({}, ids, host_info, TIGREX)
    got = layout.plan({"a": Named(1, source=100)}, ids, host_info, TIGREX)
    assert (base.unplaced, got.unplaced, got.entries[1]) == ((100,), (1,), 100)


def going(pace: float, loop: bool = True) -> Clip:
    """A clip of 10 frames that goes `pace` forward in each."""
    return Clip([Track([Channel(0x100, [Keyframe(0, 0), Keyframe(round(160 * pace), 10)])])], loop)


STANDS = going(0)


@pytest.mark.parametrize(
    ("donor", "named", "want"),
    [
        ({3: STANDS, 4: going(5), 7: going(2)}, {}, {3: 4, 4: 3, 7: 7}),
        ({3: STANDS, 4: going(1), 7: going(9)}, {}, {3: 7, 4: 4, 7: 3}),
        ({3: going(4), 4: going(40)}, {}, {3: 3, 4: 4}),
        ({3: STANDS, 4: going(4, loop=False), 5: going(-4)}, {}, {3: 3, 4: 4, 5: 5}),
        ({3: STANDS, 4: going(4)}, {"stand": Named(3)}, {3: 3, 4: 4}),
        ({3: STANDS, 4: going(4), 5: going(9)}, {"run": Named(4)}, {3: 5, 4: 4, 5: 3}),
        ({3: STANDS, 4: going(4)}, {"walk": Named(source=4)}, {3: 4, 4: 3}),
        ({4: going(4)}, {}, {3: 4, 4: 4}),
    ],
    ids=["swaps", "by_ratio", "keeps", "none_walks", "pinned", "others_pin", "a_name", "empty"],
)
def test_a_clip_that_walks_is_where_the_host_walks(donor, named, want):
    host_info = host({1, 2, 3})
    host_info.streams[0][3] = going(4)
    got = layout.laid(named, donor, host_info, TIGREX)
    assert got.entries == want
    assert got.ids.keys() == donor.keys()


@pytest.mark.parametrize(
    ("donor", "named", "want"),
    [
        ({3: STANDS, 4: going(5), 7: going(8), 10: STANDS}, {}, {3: 4, 4: 3, 7: 10, 10: 7}),
        ({3: going(4), 10: STANDS}, {}, {3: 3, 10: 10}),
        ({3: going(4), 4: going(8), 10: STANDS}, {"rest": Named(10)}, {3: 3, 4: 4, 10: 10}),
    ],
    ids=["each", "one_walks", "pinned"],
)
def test_a_clip_that_walks_is_where_the_host_limps(donor, named, want):
    host_info = host({1, 2, 3, 10})
    host_info.streams[0][3], host_info.streams[0][10] = going(4), going(7)
    assert layout.laid(named, donor, host_info, TIGREX).entries == want


def test_a_host_whose_walk_is_not_known_keeps_the_packing():
    donor = {3: STANDS, 4: going(4)}
    host_info = host({3})
    assert layout.laid({}, donor, host_info, TIGREX).entries == {3: 3, 4: 4}, "his stands"
    host_info.streams[0][3] = going(4)
    assert layout.laid({}, donor, host_info, 99).entries == {3: 3, 4: 4}, "no row"


def test_place():
    port_manifest = manifest.loads(HEAD + "[clips.run]\nslot = 1\n")
    ids, host_info = {1, 2, 205}, host({1, 2, 3})
    now = layout.for_manifest(port_manifest, ids, host_info)
    layout.place(port_manifest, now, 205, 1, "dash")
    assert {name: (clip.slot, clip.id) for name, clip in port_manifest.clips.items()} == {
        "run": (3, 1),
        "dash": (1, 205),
    }
    layout.place(port_manifest, layout.for_manifest(port_manifest, ids, host_info), 205, 2, "rush")
    assert set(port_manifest.clips) == {"run", "rush"} and port_manifest.clips["rush"].slot == 2
    full = layout.plan({}, {0, 1, 2, 100}, host({0}, slots=3), TIGREX)
    with pytest.raises(layout.LayoutError, match="clip 100 has no entry"):
        layout.place(manifest.loads(HEAD + "[clips.a]\nslot = 1\n"), full, 100, 1, "b")
    with pytest.raises(manifest.ManifestError, match="clips.run already names clip 1"):
        layout.pin(port_manifest, "run", 205, 2)


def test_place_over_a_name():
    """A clip named but not pinned is the packer's to move: only the placed clip pins."""
    port_manifest = manifest.loads(HEAD + "[clips.run]\nsource = 1\n")
    ids, host_info = {1, 2, 205}, host({1, 2, 3})
    layout.place(port_manifest, layout.for_manifest(port_manifest, ids, host_info), 205, 1, "dash")
    assert port_manifest.clips["run"].slot is None and port_manifest.clips["dash"].slot == 1
    assert layout.for_manifest(port_manifest, ids, host_info).entries == {1: 205, 2: 2, 3: 1}


def test_name_clip():
    port_manifest = manifest.loads(HEAD + "[clips.run]\nslot = 3\nsource = 205\n")
    layout.name_clip(port_manifest, "walk", 2)
    layout.name_clip(port_manifest, "dash", 205)
    assert port_manifest.clips == {"walk": Named(source=2), "dash": Named(3, source=205)}
    assert (
        manifest.loads(manifest.dumps(port_manifest)) == port_manifest
        and "slot"
        not in manifest.dumps(port_manifest).split("[clips.walk]")[1].split("[clips.dash]")[0]
    )
    ids, host_info = {1, 2, 205}, host({1, 2, 3})
    got = layout.for_manifest(port_manifest, ids, host_info)
    assert got.placed == {3} and layout.names(port_manifest, got) == {
        1: "clip_01",
        2: "walk",
        3: "dash",
    }
    assert (
        layout.where(port_manifest.clips["walk"], got.ids) == 2
        and layout.where(port_manifest.clips["walk"], {}) is None
    )
    assert layout.pinned(port_manifest).entries == {3: 205}
    assert layout.pinned(port_manifest).capacity == hosts.HOSTS[75].entries
    with pytest.raises(manifest.ManifestError, match="needs a source or a slot"):
        manifest.loads(HEAD + "[clips.a]\nlabel = 'x'\n")
    with pytest.raises(layout.LayoutError, match="clips.a: the donor has no clip 7"):
        layout.plan({"a": Named(source=7)}, ids, host_info, TIGREX)


CUTS = (
    "[clips.a]\nslot = 1\nsource = 7\nstart = 0\nframes = 2\n"
    "[clips.b]\nslot = 2\nsource = 7\nstart = 2\nframes = 5\n"
)


def test_cuts():
    """Two cuts of one source: they free its entry once, the second clip they displace takes a
    free one."""
    port_manifest = manifest.loads(HEAD + CUTS)
    got = layout.for_manifest(port_manifest, {1, 2, 6, 7, 100}, host({1, 2, 3, 5}, {4}))
    assert got.entries == {1: 7, 2: 7, 3: 2, 6: 6, 7: 1, 100: 100}
    assert (got.cuts, got.placed, got.ids[7]) == ({1: (0, 2), 2: (2, 5)}, {1, 2}, 1)
    assert [layout.names(port_manifest, got)[entry] for entry in (1, 2, 3)] == ["a", "b", "clip_03"]
    assert (
        layout.where(port_manifest.clips["b"], got.ids) == 2
        and layout.pinned(port_manifest).cuts == got.cuts
    )
    assert "  b = 2,  -- MHP3rd 7, frames 2..7" in layout.lua(port_manifest, got)


def test_clips():
    port_manifest = manifest.loads(HEAD + CUTS)
    got = layout.for_manifest(port_manifest, {1, 2, 6, 7, 100}, host({1, 2, 3, 5}, {4}))
    keyed = Clip([Track([Channel(0x008, [Keyframe(0, 0), Keyframe(9, 9)])])])
    donor = {cid: keyed for cid in (1, 2, 6, 7, 100)}
    clips = layout.clips(got, donor)
    assert clips[6] is keyed and [frames(clips[entry]) for entry in (1, 2)] == [2, 5]
    with pytest.raises(layout.LayoutError, match="entry 2, clip 7: frames 2..7"):
        layout.clips(got, donor | {7: Clip([Track([Channel(0x008, [Keyframe(0, 6)])])])})


def test_full():
    got = layout.plan({}, {0, 1, 2, 100, 101}, host({0}, slots=3), TIGREX)
    assert (got.capacity, got.unplaced) == (3, (100, 101))


@pytest.mark.parametrize(
    ("named", "why"),
    [
        (Named(3, source=7), "the donor has no clip 7"),
        (Named(4), "entry 4 on some body parts only"),
        (Named(123), "entry 123 is past the host's 123"),
    ],
)
def test_refuses(named, why):
    with pytest.raises(layout.LayoutError, match=f"clips.x: .*{why}"):
        layout.plan({"x": named}, {1, 2, 4, 123}, host({1}, {4}), TIGREX)


def lifted(slot: int, source: int = 2, frames: int = 10) -> Named:
    return Named(
        slot,
        source=source,
        start=0,
        frames=frames,
        lift=[float(frame) for frame in range(frames + 1)],
    )


def test_a_lifted_copy_takes_its_own_entry_and_leaves_its_source_where_it_is():
    ids, host_info = {1, 2, 100, 205}, host({1, 2, 3})
    base = layout.plan({}, ids, host_info, TIGREX)
    copy = lifted(60)
    got = layout.plan({"air": copy}, ids, host_info, TIGREX)
    assert got.entries == {**base.entries, 60: 2} and got.ids[2] == base.ids[2]
    assert (got.cuts[60], got.lifts[60], got.placed) == ((0, 10), tuple(copy.lift or ()), {60})
    assert layout.moved(base, got) == {} and layout.pinned(manifest.loads(HEAD + COPY)).lifts == {
        60: tuple(float(frame) for frame in range(11))
    }


COPY = (
    "[clips.air]\nslot = 60\nsource = 2\nstart = 0\nframes = 10\nlift = "
    + str([float(frame) for frame in range(11)])
    + "\n"
)


def test_the_entries_a_copy_may_take_are_those_nothing_holds():
    ids, host_info = {1, 2, 100, 205}, host({1, 2, 3, 50})
    free = layout.spare({}, ids, host_info, TIGREX)
    assert free[:3] == [0, 4, 5] and free[-1] == 50, "the entries the host fills come last"
    assert 3 not in free and 1 not in free and 100 not in free  # held by the packer
    assert layout.spare({"air": lifted(60)}, ids, host_info, TIGREX) == free


@pytest.mark.parametrize(
    ("copy", "why"),
    [(lifted(1), "entry 1 holds clip 1"), (lifted(4), "entry 4 on some body parts only")],
)
def test_a_copy_refuses_an_entry_that_is_taken(copy, why):
    with pytest.raises(layout.LayoutError, match=f"clips.air: .*{why}"):
        layout.plan({"air": copy}, {1, 2, 4}, host({1, 2}, {4}), TIGREX)


@pytest.mark.parametrize("copy", [COPY, COPY.split("lift")[0] + "copy = true\n"])
def test_the_holder_of_a_clip_is_never_its_copy(copy):
    port_manifest = manifest.loads(HEAD + copy.replace("air", "a") + "[clips.whole]\nsource = 2\n")
    assert layout.holder(port_manifest, 2) == "whole"


def test_a_copy_displaces_the_clip_in_its_entry_and_leaves_its_source():
    ids, host_info = {1, 2, 100, 205}, host({1, 2, 3})
    base = layout.plan({}, ids, host_info, TIGREX)
    taken = base.ids[205]
    copy = Named(taken, source=2, start=0, frames=10, copy=True)
    got = layout.plan({"rest": copy, "whole": Named(source=2)}, ids, host_info, TIGREX)
    assert (got.entries[taken], got.cuts[taken], got.ids[2]) == (2, (0, 10), base.ids[2])
    assert got.ids[205] not in base.entries and got.unplaced == ()


HEAD = '[port]\nname = "t"\nhost_species = 75\npac = "t.bin"\n[source]\nmodel = 5248\n'


def test_manifest_source():
    head = HEAD
    port_manifest = manifest.loads(head + "[clips.a]\nslot = 3\nsource = 205\n")
    assert (
        port_manifest.clips["a"].id,
        manifest.loads(manifest.dumps(port_manifest)) == port_manifest,
    ) == (205, True)
    with pytest.raises(manifest.ManifestError, match="clip 3 is placed by clips.a too"):
        manifest.loads(head + "[clips.a]\nslot = 3\n[clips.b]\nslot = 4\nsource = 3\n")
    with pytest.raises(manifest.ManifestError, match="source is 0 or more"):
        manifest.loads(head + "[clips.a]\nslot = 3\nsource = -1\n")


def test_lua():
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'
        "[clips.dash-stop]\nslot = 1\n[clips.clip_02]\nslot = 3\nsource = 7\n"
    )
    got = layout.Layout({1: 1, 2: 205, 3: 7})
    text = layout.lua(port_manifest, got)
    assert layout.module_name(port_manifest) == "z_clips.lua" and "MHP3rd file 5341" in text
    body = [line for line in text.splitlines() if " = " in line]
    # entry 2's own name is taken by the clip in entry 3, so it goes unnamed
    assert body == ['  ["dash-stop"] = 1,  -- MHP3rd 1', "  clip_02 = 3,  -- MHP3rd 7"]


def test_lua_names_the_action_that_plays_the_entry():
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 1\npac = "z.bin"\n[source]\nmodel = 5339\n'
    )
    turn = travel.Turn(4, (0, 0x2000), 0, 90.0)
    got = layout.Layout({4: 4, 5: 5}, turns={5: turn})
    text = layout.lua(port_manifest, got)
    assert "clip_04 = 4," in text and "clip_05 = 6," in text
    assert '[6] = "00002000"' in layout.turns_lua(port_manifest, got)


def test_turns_lua():
    port_manifest = manifest.loads(
        '[port]\nname = "z"\nhost_species = 75\npac = "z.bin"\n[source]\nmodel = 5339\n'
    )
    turn = travel.Turn(4, (0, 0x2000, 0x4000), 0, 90.0)
    text = layout.turns_lua(port_manifest, layout.Layout({3: 7}, turns={3: turn}))
    assert layout.turns_module_name(port_manifest) == "z_turns.lua"
    assert text.endswith('return {\n  [3] = "000020004000",\n}\n')


@pytest.mark.parametrize(("name", "clips", "odd"), [("zinogre", 102, 20), ("brute_tigrex", 77, 4)])
def test_ports(data, name, clips, odd):
    """Every source clip in an entry, a cut one in each cut: under the capacity in its own but
    the Tigrex's partial 24 and 25, the pinned and those a pin displaced, the host's walks and the
    clips they displaced, the manifest's where it says, the rest packed."""
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    pins = {clip.slot for clip in port_manifest.clips.values() if clip.slot is not None}
    donor_info, host_info = (
        p3monster.read(port_manifest.source, data),
        build.host(port_manifest, data),
    )
    got = donor_info.layout(port_manifest, host_info)
    assert got.frames.keys() == got.entries.keys()
    held = list(got.entries.values())
    cut = len(held) - len(set(held))
    assert (len(donor_info.clips), len(held) - cut, got.unplaced) == (clips, clips, ())
    assert set(held) == set(donor_info.clips) and got.placed == pins
    assert got.partial == {24, 25} and not got.partial & set(got.entries)
    assert sum(entry >= 100 for entry in got.entries) == odd and max(got.entries) < got.capacity
    own = {
        clip_id
        for clip_id in donor_info.clips
        if clip_id < got.capacity and clip_id not in got.partial
    }
    walks = {hosts.HOSTS[TIGREX].walk, hosts.HOSTS[TIGREX].limp}
    moved = pins | {got.entries[entry] for entry in (*pins, *walks)} | walks
    assert all(got.ids[clip_id] == clip_id for clip_id in own - moved)
    assert all(travel.pace(donor_info.clips[got.entries[walk]]) > 4 for walk in walks)
    assert all(
        clip.slot is None or got.entries[clip.slot] == clip.id
        for clip in port_manifest.clips.values()
    )
    assert set(layout.names(port_manifest, got).values()) >= set(port_manifest.clips)


@pytest.mark.parametrize("name", ["zinogre", "brute_tigrex"])
def test_naming_moves_nothing(data, name):
    """Naming each clip, one after another, pins none and changes no entry; neither does
    pinning each where the layout has it."""
    port_manifest = manifest.load(PORTS / f"{name}.toml")
    donor_info, host_info = (
        p3monster.read(port_manifest.source, data),
        build.host(port_manifest, data),
    )
    base = donor_info.layout(port_manifest, host_info)
    for cid in sorted(base.ids):
        layout.name_clip(port_manifest, f"c{cid}", cid)
        assert (
            layout.for_manifest(port_manifest, donor_info.clips, host_info.anim).entries
            == base.entries
        ), cid
    assert {clip.id for clip in port_manifest.clips.values()} == set(donor_info.clips)
    assert (
        layout.for_manifest(port_manifest, donor_info.clips, host_info.anim).placed == base.placed
    )
    for cid, entry in sorted(base.ids.items()):
        layout.pin(port_manifest, f"c{cid}", cid, entry)
        assert (
            layout.for_manifest(port_manifest, donor_info.clips, host_info.anim).entries
            == base.entries
        ), cid


def test_a_clip_in_two_entries_is_known_by_the_whole_one_then_the_lowest():
    entries = {77: 225, 79: 225, 5: 9, 64: 9}
    assert layout.ids_of(entries) == {225: 77, 9: 5}
    assert layout.ids_of(entries, {77: (0, 44)}) == {225: 79, 9: 5}
    assert layout.Layout(entries).ids == layout.ids_of(entries)
