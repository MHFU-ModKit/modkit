# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu_port import manifest, sequence
from mhfu_port.testing import manifest_head, table_text

HEAD = manifest_head() + table_text("clips.a", slot=1)


def moves(**after: str | None) -> manifest.Manifest:
    """Own moves in the given order, each `after` the move named (None: no `after`)."""
    body = "".join(
        f'[moves.{name}]\nclip = "a"\n' + (f'after = "{successor}"\n' if successor else "")
        for name, successor in after.items()
    )
    return manifest.loads(HEAD + body)


def test_chain():
    port_manifest = moves(c="d", a="b", b="c", d=None, solo=None)
    assert sequence.chain(port_manifest, "a") == ["a", "b", "c", "d"]
    assert sequence.chain(port_manifest, "c") == ["c", "d"]
    assert sequence.chain(port_manifest, "solo") == ["solo"]
    assert sequence.chain(port_manifest, "nope") == []


def test_chain_stops_at_the_first_repeat():
    port_manifest = moves(h="a", a="b", b="c", c="a")
    assert sequence.chain(port_manifest, "h") == ["h", "a", "b", "c"]
    assert sequence.loops(port_manifest, "h")
    assert not sequence.loops(moves(a="b", b=None), "a")


def test_heads():
    port_manifest = moves(c="d", a="b", b="c", d=None, solo=None)
    assert sequence.heads(port_manifest) == ["a", "solo"], "in manifest order"
    assert [sequence.head_of(port_manifest, name) for name in "abcd"] == ["a"] * 4
    assert sequence.head_of(port_manifest, "solo") == "solo"


def test_a_ring_is_headed_by_its_first_name():
    port_manifest = moves(z="y", y="x", x="z", lone=None)
    assert (
        sequence.heads(port_manifest) == ["x", "lone"]
        and sequence.head_of(port_manifest, "y") == "x"
    )
    assert sequence.chain(port_manifest, "x") == ["x", "z", "y"] and sequence.loops(
        port_manifest, "x"
    )


def test_a_join_belongs_to_the_first_head():
    port_manifest = moves(p="join", q="join", join="end", end=None)
    assert sequence.heads(port_manifest) == ["p", "q"]
    assert (
        sequence.head_of(port_manifest, "join") == "p"
        and sequence.head_of(port_manifest, "q") == "q"
    )
    assert sequence.chain(port_manifest, "q") == ["q", "join", "end"]
    assert sequence.groups(port_manifest) == {"p": ["p", "join", "end"], "q": ["q"]}


def test_step_name():
    port_manifest = moves(topple="topple_2", topple_2="topple_4", topple_4=None)
    assert sequence.step_name(port_manifest, "topple") == "topple_3"
    assert sequence.step_name(port_manifest, "fresh") == "fresh_2"
