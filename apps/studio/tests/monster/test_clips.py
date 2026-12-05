# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port import layout, manifest, slots
from mhfu_port.manifest import ManifestError
from mhfu_studio.monster import clips
from mhfu_studio.monster.inputs import donor_clips, host_anim
from mhp_formats import fu

LABELS = """
[clips.charge]
slot = 61
frames = 382
loop = false
label = "charge"
labelled_build = "b.bin@1"

[moves.charge]
main = 2
sub = 8
clip = "charge"
"""


def pack(**slots):
    """`slotN=clip` keyword arguments -> one stream."""
    count = max(int(key[4:]) for key in slots) + 1
    stream = [slots.get(f"slot{index}") for index in range(count)]
    return fu.Anim([stream])


@pytest.fixture
def packs(make_clip):
    idle, own, host4, donor_five, port_five, extra = (
        make_clip(frames, looping)
        for frames, looping in ((100, 1), (50, 0), (70, 0), (30, 0), (31, 0), (90, 0))
    )
    donor = {1: idle, 2: own, 5: donor_five, 6: make_clip(100, 1), 7: extra}
    port = pack(slot1=idle, slot2=own, slot3=idle, slot4=host4, slot5=port_five, slot6=idle)
    host = pack(
        slot1=make_clip(20),
        slot2=make_clip(20),
        slot3=make_clip(20),
        slot4=host4,
        slot5=make_clip(20),
        slot6=make_clip(20),
    )
    return port, host, donor


def test_coverage(packs):
    port, host, donor = packs
    cov = clips.coverage(port, host, donor, layout.Layout({1: 1, 2: 2, 5: 5, 6: 6}))
    kinds = {slot: entry.kind for slot, entry in cov.slots.items()}
    assert kinds == {
        1: clips.CARRIED,
        2: clips.CARRIED,
        3: clips.FILLER,
        4: clips.HOST,
        5: clips.ALTERED,
        6: clips.CARRIED,
    }
    assert cov.dropped == {7: (90, False)} and cov.slots[2].scriptable
    assert cov.counts()[clips.DROPPED] == 1 and "1 donor clip(s) DROPPED" in cov.summary()
    assert "idle copy" in cov.slots[3].why().lower()
    assert cov.sources() == {1: 1, 2: 2, 5: 5, 6: 6}
    moved = clips.coverage(port, host, donor, layout.Layout({2: 6, 6: 2}))
    assert (moved.kind(2), moved.kind(6), moved.slots[2].clip) == (clips.ALTERED, clips.FILLER, 6)


def test_coverage_without_evidence(packs):
    port, _, donor = packs
    cov = clips.coverage(port)
    assert {entry.kind for entry in cov.slots.values()} == {
        clips.UNKNOWN
    } and "all UNKNOWN" in cov.summary()
    no_host = clips.coverage(port, donor=donor)
    assert no_host.kind(4) == clips.ALTERED and not no_host.dropped
    assert "no host pack" in no_host.summary()


def test_tables(packs):
    port, _, _ = packs
    assert clips.clip_table(port)[1] == (100, True) and clips.clip_table(port)[2] == (50, False)
    assert clips.build_id("z.bin", b"x") == "z.bin@11f6ad8e"


def test_tracks(make):
    port_manifest = make(
        LABELS + "\n[clips.walk]\nslot = 5\nframes = 40\n\n[clips.raw]\nslot = 9\n"
    )
    table = {61: (382, False), 5: (12, False), 6: (40, True), 9: (1, False)}
    track = {x.name: x for x in clips.track_labels(port_manifest, table, "b.bin@1")}
    assert track["charge"].status == clips.CURRENT and track["charge"].trusted
    assert track["walk"].status == clips.MOVED and track["walk"].now_at == 6
    assert track["raw"].status == clips.UNCHECKABLE
    assert clips.track_labels(port_manifest, table, "other")[0].status == clips.STILL_VALID
    table[7] = (40, False)
    walk = next(x for x in clips.track_labels(port_manifest, table) if x.name == "walk")
    assert walk.status == clips.AMBIGUOUS and walk.candidates == (6, 7)
    lost = next(
        x for x in clips.track_labels(port_manifest, {61: (1, False)}) if x.name == "charge"
    )
    assert lost.status == clips.LOST and not lost.trusted
    assert clips.unlabelled_slots(port_manifest, table) == [6, 7]


def test_label(doc):
    document = doc(LABELS)
    session = clips.LabelSession(
        document, {61: (382, False), 5: (120, True)}, "new.bin@2", {61: 61, 5: 205}
    )
    assert session.default_name(5) == "clip_05" and session.default_name(61) == "charge"
    session.label(5, "walk", "slow walk", impact_frame=40)
    clip = document.manifest.clips["walk"]
    assert (clip.frames, clip.loop, clip.labelled_build, clip.impact_frame) == (
        120,
        True,
        "new.bin@2",
        40,
    )
    assert (clip.slot, clip.source, document.manifest.clips["charge"].slot) == (None, 205, 61), (
        "names pin nothing"
    )
    session.label(61, "rush")
    assert (
        "charge" not in document.manifest.clips and document.manifest.moves["charge"].clip == "rush"
    )
    assert document.manifest.clips["rush"].label == ""
    document.undo()
    assert document.manifest.moves["charge"].clip == "charge"
    for bad, why in (("a b", "not a name"), ("walk", "already exists"), ("", "not a name")):
        with pytest.raises(ManifestError, match=why):
            session.label(61, bad)
    with pytest.raises(ManifestError, match="not populated"):
        session.label(7, "nothing")
    session.table[8] = (10, False)
    with pytest.raises(ManifestError, match="anim 8 holds none of the original's clips"):
        session.label(8, "host")


REBIND = (
    LABELS
    + """hold_max = 40
latch = 3
label = "the rush"
anim = 9
after = "stop"

[moves.stop]
main = 0
sub = 3
clip = "charge"
"""
)


def test_bind_move(doc):
    document = doc(LABELS)
    session = clips.LabelSession(document, {61: (382, False)})
    assert session.bind_move("rush", 1, 4, 61) == "moves.rush = (1,4) on charge"
    assert document.manifest.moves["rush"].main == 1
    with pytest.raises(ManifestError, match="not populated"):
        session.bind_move("x", 1, 4, 7)


def test_rebind_keeps_the_move(doc):
    document = doc(REBIND)
    session = clips.LabelSession(document, {61: (382, False), 5: (30, False)})
    assert session.bind_move("charge", 1, 4, 5) == "moves.charge = (1,4) on clip_05"
    move = document.manifest.moves["charge"]
    assert (move.main, move.sub, move.clip, move.anim) == (1, 4, "clip_05", None)
    assert (move.hold_max, move.latch, move.label, move.after) == (40, 3, "the rush", "stop")
    assert document.manifest.clips["clip_05"].frames == 30, "the unnamed slot is named"
    document.undo()
    assert "clip_05" not in document.manifest.clips and document.manifest.moves["charge"].main == 2


GRAPH = """
[behaviour.blocks.b1]
kind = "played_for"
at = [0.0, 0.0]
frames = 5
play = ["stop"]
[behaviour.moves.charge]
at = [0.0, 0.0]
during = ["b1"]
[behaviour.moves.stop]
at = [9.0, 9.0]
"""


def test_unbind_and_rename(doc):
    document = doc(REBIND + GRAPH)
    session = clips.LabelSession(document, {61: (382, False)})
    with pytest.raises(
        ManifestError, match="stop is still used by moves.charge .after., block b1 plays it"
    ):
        session.unbind_move("stop")
    assert session.rename_move("stop", "skid") == "moves.stop is now moves.skid"
    port_manifest = document.manifest
    assert port_manifest.moves["charge"].after == "skid" and "stop" not in port_manifest.moves
    assert port_manifest.behaviour.blocks["b1"].play == ["skid"]
    assert list(port_manifest.behaviour.moves) == ["charge", "skid"], "its node follows"
    assert session.rename_move("charge", "rush") and port_manifest is not document.manifest
    assert document.manifest.behaviour.moves["rush"].during == ["b1"]
    with pytest.raises(ManifestError, match="already exists"):
        session.rename_move("rush", "skid")
    document.undo()
    document.undo()
    with pytest.raises(ManifestError, match="still used by .*while charge plays"):
        session.unbind_move("charge")
    document.edit(lambda port_manifest: port_manifest.behaviour.blocks["b1"].play.clear())
    document.edit(lambda port_manifest: setattr(port_manifest.moves["charge"], "after", None))
    assert session.unbind_move("stop") == "moves.stop removed" and list(
        document.manifest.moves
    ) == ["charge"]
    assert list(document.manifest.behaviour.moves) == ["charge"], "its node goes"
    with pytest.raises(ManifestError, match="no move"):
        session.unbind_move("stop")


def test_import(doc, packs):
    port, host, donor = packs
    document = doc(LABELS)
    table = {**clips.clip_table(port), 61: (382, False)}
    labels = {2: "bite", 3: "idle again", 61: "rush", 99: "nowhere"}
    done = clips.import_labels(
        document, labels, table, clips.UNRECORDED.format("f.txt"), clips.coverage(port, host, donor)
    )
    assert done == [2]
    clip = document.manifest.clips["clip_02"]
    assert clip.label == "bite" and clip.labelled_build.startswith("unrecorded: f.txt")
    assert clips.import_labels(document, labels, table, "b", overwrite=True) == [2, 3, 61]
    assert document.manifest.clips["charge"].label == "rush"


def test_report(make, packs):
    port, host, donor = packs
    port_manifest = make("\n[clips.bite]\nslot = 2\nframes = 50\nloop = false\n")
    surveyed = clips.survey(
        port_manifest, clips.clip_table(port), clips.coverage(port, host, donor), "p.bin@1"
    )
    text = clips.report("t", surveyed)
    assert "p.bin@1" in text and "1 trustworthy" in text and "CARRIED: 1, 6" in text
    assert (
        surveyed.track(2).name == "bite"
        and surveyed.kind(3) == clips.FILLER
        and not surveyed.suspect
    )


def test_zinogre(games, built, ports):
    port_manifest = manifest.load(ports / "zinogre.toml")
    port = slots.anim_of(built("zinogre"))
    host, donor = host_anim(port_manifest, games), donor_clips(port_manifest, games)
    cov = clips.coverage(port, host, donor, layout.for_manifest(port_manifest, donor, host))
    count = cov.counts()
    assert (
        len(cov.slots) == count[clips.CARRIED] == 103
        and count[clips.FILLER] == count[clips.DROPPED] == 0
    )
    assert all(
        track.trusted
        for track in clips.track_labels(
            port_manifest, clips.clip_table(port), sources=cov.sources()
        )
    )
    pinned = {name for name, clip in port_manifest.clips.items() if clip.slot is not None}
    got = {
        track.name: track.status
        for track in clips.track_labels(port_manifest, clips.clip_table(port))
    }
    assert {
        clip_name: status for clip_name, status in got.items() if status != clips.UNCHECKABLE
    } == dict.fromkeys(pinned, clips.STILL_VALID), "without a layout only a pin is checkable"


def test_brute(built):
    table = clips.pac_clip_table(built("brute_tigrex"))
    assert len(table) == 77 and (382, False) in table.values() and 24 not in table


@pytest.fixture
def parses(monkeypatch):
    """The PACs `pac_clip_table` parsed, with a table that says which."""
    seen: list[bytes] = []
    monkeypatch.setattr(slots, "anim_of", lambda pac: seen.append(pac) or pac)
    monkeypatch.setattr(clips, "clip_table", lambda pack: {1: (len(pack), True)})
    clips.pac_clip_table.cache_clear()
    yield seen
    clips.pac_clip_table.cache_clear()


def test_a_pac_is_parsed_once_whoever_asks(parses):
    pac = b"a pac"
    first = clips.pac_clip_table(pac)
    assert (
        clips.pac_clip_table(pac) is first and clips.pac_clip_table(bytes(bytearray(pac))) is first
    )
    assert parses == [pac]


def test_other_bytes_are_another_table(parses):
    one, two = clips.pac_clip_table(b"one"), clips.pac_clip_table(b"three")
    assert one is not two and dict(one) == {1: (3, True)} and dict(two) == {1: (5, True)}
    assert parses == [b"one", b"three"]


def test_the_table_is_shared_so_no_caller_can_change_it(parses):
    table = clips.pac_clip_table(b"pac")
    with pytest.raises(TypeError):
        table[2] = (1, False)
    with pytest.raises(TypeError):
        del table[1]
    assert dict(clips.pac_clip_table(b"pac")) == {1: (3, True)}


def test_an_unreadable_pac_is_not_remembered(monkeypatch):
    tries = []

    def broken(pac):
        tries.append(pac)
        raise ValueError("no clips")

    monkeypatch.setattr(slots, "anim_of", broken)
    clips.pac_clip_table.cache_clear()
    for _ in range(2):
        with pytest.raises(ValueError, match="no clips"):
            clips.pac_clip_table(b"bad")
    assert len(tries) == 2
    clips.pac_clip_table.cache_clear()


def test_a_donor_clip_in_two_entries_is_found_in_the_first():
    named = manifest.Clip(source=225)
    sources = {77: 225, 79: 225}
    assert clips.anim_of(named, sources) == 77
    assert clips.anim_of(named, dict(reversed(sources.items()))) == 77
    assert clips.anim_of(manifest.Clip(slot=79, source=225), {}) == 79
