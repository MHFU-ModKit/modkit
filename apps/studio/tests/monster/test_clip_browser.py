# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import random
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from mhfu_port import hosts, layout
from mhfu_port.data import Data
from mhfu_port.manifest import Clip as Named
from mhfu_port.manifest import ManifestError
from mhfu_studio.monster import clip_browser
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhp_formats import Channel, Clip, Keyframe, Track, fu


def open_port(games: Data, path: Path) -> MonsterWorkspace:
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None  # the clips need no intel
    workspace.open(path)
    return workspace


@pytest.fixture
def zinogre(games: Data, zinogre_toml: Path) -> Iterator[MonsterWorkspace]:
    """The Zinogre opened from a copy of its manifest."""
    workspace = open_port(games, zinogre_toml)
    yield workspace
    workspace.close()


def entries(workspace: MonsterWorkspace) -> dict[int, int]:
    browser = workspace.browser()
    assert browser is not None
    return browser.layout().entries


def test_rows(zinogre):
    rows = zinogre.source_rows()
    assert len(rows) == 102 and all(row.id is not None and row.entry is not None for row in rows)
    assert all(row.place == divmod(row.id, 100) for row in rows)
    by_stream = {stream: sum(row.place[0] == stream for row in rows) for stream in (0, 1, 2)}
    assert by_stream == {0: 42, 1: 21, 2: 39}
    assert {row.entry for row in rows if row.id in (248, 253, 257, 258)} == {50, 53, 55, 56}
    named = {row.name: row.id for row in rows if row.name}
    assert named["welcome_howl"] == 2 and len(named) == len(zinogre.doc.manifest.clips)


def pins(workspace: MonsterWorkspace) -> list[str]:
    return sorted(
        name for name, clip in workspace.doc.manifest.clips.items() if clip.slot is not None
    )


def test_name_every_clip(zinogre):
    """All 102 named, one after another, from their own rows: none pinned, no entry moves, the
    saved manifest opens on the same layout and names; then a placement pins only itself."""
    workspace, before = zinogre, entries(zinogre)
    for row in workspace.source_rows():
        workspace.play_source(row.id)
        assert workspace.edit_slot == row.entry and workspace.edit_clip == row.id
        workspace.name_buf, workspace.label_buf = f"c{row.id}", f"clip {row.id}"
        workspace.label()
        assert workspace.message == f"clips.c{row.id}", workspace.message
    port_manifest = workspace.doc.manifest
    assert (
        entries(workspace) == before and len(port_manifest.clips) == 102 and pins(workspace) == []
    )
    workspace.save()
    again = open_port(workspace.games(workspace.doc.manifest), workspace.doc.path)
    assert entries(again) == before and again.doc.manifest == port_manifest
    assert {row.name for row in again.source_rows()} == {f"c{cid}" for cid in before.values()}
    assert "slot" not in again.doc.path.read_text(encoding="utf-8").split("[clips.")[1]
    workspace.play_source(248)
    workspace.place_clip(2)
    assert workspace.message == "clip 2 anim 2 -> anim 50; clip 248 anim 50 -> anim 2"
    assert pins(workspace) == ["c248"] and entries(workspace) == {**before, 2: 248, 50: 2}
    workspace.save()
    assert entries(
        open_port(workspace.games(workspace.doc.manifest), workspace.doc.path)
    ) == entries(workspace)


def test_place(zinogre):
    """A placement swaps with the named clip there, builds the port again, round-trips, and
    undo takes it back."""
    workspace, before = zinogre, entries(zinogre)
    workspace.play_source(248)
    workspace.name_buf = "slam"
    workspace.place_clip(2)
    assert workspace.message == "clip 2 anim 2 -> anim 50; clip 248 anim 50 -> anim 2"
    now = entries(workspace)
    assert now == {**before, 2: 248, 50: 2}
    port_manifest = workspace.doc.manifest
    assert (
        port_manifest.clips["slam"].slot,
        port_manifest.clips["slam"].source,
        pins(workspace),
    ) == (2, 248, ["slam"])
    assert workspace.manifest_clip(50)[0] == "welcome_howl", (
        "the packer moved the name with its clip"
    )
    assert (
        workspace.scene.clip(2).frames,
        workspace.scene.clip(2).loop,
    ) == workspace.browser().prints[248]
    assert workspace.source_clip(248).slot == 2, "the rebuilt port plays it"
    workspace.save()
    assert entries(open_port(workspace.games(workspace.doc.manifest), workspace.doc.path)) == now
    workspace.doc.undo()
    workspace.refresh()
    assert (
        entries(workspace) == before
        and workspace.scene.clip(2).frames == workspace.browser().prints[2][0]
    )


def test_place_to_an_empty_anim(zinogre):
    """Nothing else moves, and an unnamed clip takes its new anim's clip_NN."""
    workspace, before = zinogre, entries(zinogre)
    free = next(entry for entry in range(123) if entry not in before and entry not in (24, 25))
    current_anim = layout.Layout(before).ids[209]
    workspace.play_source(209)
    workspace.place_clip(free)
    assert workspace.message == f"clip 209 anim {current_anim} -> anim {free}"
    assert entries(workspace) == {
        **{entry: clip_id for entry, clip_id in before.items() if entry != current_anim},
        free: 209,
    }
    assert workspace.doc.manifest.clips[f"clip_{free:02d}"].source == 209


def test_place_refusals(zinogre):
    workspace, before = zinogre, entries(zinogre)
    workspace.play_source(209)
    workspace.place_clip(24)
    assert "some body parts only" in workspace.message and entries(workspace) == before
    workspace.place_clip(123)
    assert "past the host's 123" in workspace.message and entries(workspace) == before


def test_unplaced(games, ports, tmp_path, monkeypatch, zinogre_toml):
    """A host with 100 anims leaves 4 Zinogre clips out: listed, played from a preview, named
    without an anim; a placement over a pinned clip has nowhere to send it."""
    monkeypatch.setitem(hosts.HOSTS, 75, dataclasses.replace(hosts.HOSTS[75], entries=100))
    path = zinogre_toml
    workspace = open_port(games, path)
    out = [row.id for row in workspace.source_rows() if row.entry is None]
    assert len(out) == 4 and len(workspace.scene.clips) == 98
    cid = out[0]
    workspace.play_source(cid)
    clip = workspace.source_clip(cid)
    assert (
        clip.slot == clip_browser.preview_slot(cid)
        and workspace.edit_slot is None
        and workspace.edit_clip == cid
    )
    assert workspace.travel(clip.slot)[1] >= 0.0
    workspace.name_buf, workspace.label_buf = "spare", "a clip with no anim"
    workspace.label()
    assert (
        workspace.doc.manifest.clips["spare"].slot is None
        and workspace.doc.manifest.clips["spare"].id == cid
    )
    workspace.play_source(7)
    workspace.place_clip(7)
    workspace.play_source(cid)
    workspace.place_clip(7)
    assert "holds clips.clip_07, and clip" in workspace.message, "a pinned clip has nowhere to go"
    workspace.place_clip(5)
    lay = workspace.browser().layout()
    assert lay.ids[cid] == 5 and 5 in lay.unplaced and pins(workspace) == ["clip_07", "spare"]


def test_preview_matches_the_build(zinogre):
    workspace = zinogre
    for cid in (2, 24, 209, 248):
        built = workspace.source_clip(cid)
        preview = clip_browser.preview(
            workspace.doc.manifest, workspace.games(workspace.doc.manifest), cid
        )
        assert (preview.frames, preview.loop) == (built.frames, built.loop)
        for frame in (0.0, built.frames / 2, float(built.frames)):
            assert np.array_equal(
                workspace.scene.pose(preview, frame).world, workspace.scene.pose(built, frame).world
            )


def test_browser_place_alone(doc):
    """`ClipBrowser.place` on a synthetic host: the named clip there swaps, a name in use is
    refused."""
    document = doc("[clips.run]\nslot = 1\n")
    filled = [None, _clip(5), _clip(5), _clip(5), *[None] * 6]
    host = fu.Anim([list(filled), [], list(filled), [], list(filled)])
    donor = {1: _clip(10), 2: _clip(20), 205: _clip(30)}
    browser = clip_browser.ClipBrowser(
        document, donor, lambda port: layout.for_manifest(port, donor, host)
    )
    assert browser.layout().entries == {1: 1, 2: 2, 3: 205}
    assert browser.place(205, 1, "dash") == "clip 1 anim 1 -> anim 3; clip 205 anim 3 -> anim 1"
    assert (
        document.manifest.clips["run"] == Named(3, source=1)
        and document.manifest.clips["dash"].frames == 30
    )
    with pytest.raises(ManifestError, match="clips.run already names clip 1"):
        browser.place(2, 4, "run")


def _clip(frames: int) -> Clip:
    return Clip([Track([Channel(0x008, [Keyframe(0, 0), Keyframe(0, frames)])])])


def test_place_every_clip(games, ports, tmp_path, zinogre_toml):
    """All 102 placed into a shuffled layout, one after another: each lands where it was put
    and stays, the saved manifest loads on that layout, and the port builds on it."""
    from mhfu_port import build, manifest, p3monster
    from mhfu_studio.monster.clips import pac_clip_table
    from mhfu_studio.monster.document import PortDocument

    path = zinogre_toml
    doc = PortDocument.open(path)
    host = build.host(doc.manifest, games)
    donor = p3monster.read(doc.manifest.source, games)
    browser = clip_browser.ClipBrowser(doc, donor.clips, lambda port: donor.layout(port, host))
    base = browser.layout().entries
    spots = sorted(base)
    random.Random(97).shuffle(spots)
    want = dict(zip(sorted(base.values()), spots, strict=True))
    for cid, entry in want.items():
        browser.place(cid, entry, f"c{cid}")
        assert browser.layout().ids[cid] == entry
    assert browser.layout().ids == want and len(doc.manifest.clips) == 102
    doc.save()
    port_manifest = manifest.load(path)
    assert layout.for_manifest(port_manifest, donor.clips, host.anim).ids == want
    table = pac_clip_table(build.build(port_manifest, games).pac)
    assert all(table[entry] == browser.prints[cid] for cid, entry in want.items())


def test_view_follows_a_placement(gl_context, games, ports, tmp_path, zinogre_toml):
    """On a viewport: the placed clip plays on in its new anim, and undo brings the old build
    back on screen."""
    path = zinogre_toml
    workspace = MonsterWorkspace(games)
    workspace.intel_cache[75] = None
    workspace.setup(gl_context)
    try:
        workspace.open(path)
        workspace.play_source(248)
        workspace.viewport.strip_root = True
        assert workspace.viewport.clip.slot == 50 and workspace.playing_clip() == 248
        workspace.place_clip(7)
        assert (
            workspace.viewport.scene is workspace.scene
            and workspace.viewport.clip is workspace.scene.clip(7)
        )
        assert (
            workspace.playing_clip() == 248
            and workspace.viewport.playback.playing
            and workspace.viewport.strip_root
        )
        workspace.doc.undo()
        workspace.refresh()
        assert (
            workspace.viewport.scene is workspace.scene
            and workspace.viewport.clip is workspace.scene.clip(50)
        )
        assert workspace.playing_clip() == 248 and workspace.browser().layout().entries[7] == 7
    finally:
        workspace.close()
