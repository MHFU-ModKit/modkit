# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The behaviour graph as document edits, and what the canvas reads of it."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu_port import behaviour as model
from mhfu_port import manifest
from mhfu_port.behaviour import KINDS, Block, Kind, Param, Rule
from mhfu_port.manifest import Manifest, ManifestError
from mhfu_studio.monster import behaviour, clips
from mhfu_studio.monster.document import PortDocument

BODY = """
[clips.walk]
slot = 1
frames = 10
[parts.head]
index = 1
[moves.charge]
main = 1
sub = 4
clip = "walk"
[moves.stamp]
clip = "walk"
after = "stamp_2"
[moves.stamp_2]
clip = "walk"
[moves.flinch_head]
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
def document(doc: Open) -> PortDocument:
    return doc(BODY)


def undone(document: PortDocument, before: Manifest) -> bool:
    document.undo()
    return document.manifest == before


def wired(port_manifest: Manifest) -> set[behaviour.Wire]:
    return set(behaviour.wires(port_manifest))


def test_every_kind_starts_valid(document: PortDocument) -> None:
    before = document.manifest
    for number, kind in enumerate(KINDS, 2):
        behaviour.add_block(document, kind, (number, 2 * number))
    blocks = document.manifest.behaviour.blocks
    ids = dict(zip(KINDS, (f"b{number}" for number in range(2, len(KINDS) + 2)), strict=True))
    assert list(blocks) == ["b1", *ids.values()]
    number = list(KINDS).index("on_flinch") + 2
    assert blocks[ids["on_flinch"]].position == (float(number), float(2 * number))
    params = {kind_name: blocks[block_id].params for kind_name, block_id in ids.items()}
    assert params["host_state"] == {"mains": [0]}
    assert params["distance"] == {"lo": 0.0}, "the optional far end starts as none"
    assert params["played_for"] == {"frames": 1} and params["hunter_moving"] == {"way": "away"}
    assert params["on_flinch"] == {} and params["force"] == {} and params["mode"] == {"mode": 0}
    assert params["any_time"] == params["idle"] == {} and params["rage"] == {"state": "enraged"}
    assert params["monster_hp"] == {"lo": 0} and params["chance"] == {"percent": 1}
    assert params["part_broken"] == {"part": 0, "state": "broken"}
    assert params["hunter_side"] == {"sides": ["front"]} and params["on_signal"] == {
        "name": "signal1"
    }
    counters = [params[kind_name] for kind_name in ("counter_is", "counter_add", "counter_set")]
    assert sorted(entry["counter"] for entry in counters) == ["counter1", "counter2", "counter3"]
    flags = [params[kind_name] for kind_name in ("flag_is", "flag_set")]
    assert sorted(entry["flag"] for entry in flags) == ["flag1", "flag2"], (
        "a new name is never taken"
    )
    assert params["counter_add"]["by"] == 1 and params["counter_set"]["to"] == 0
    assert params["flag_is"]["state"] == params["flag_set"]["state"] == "set"
    assert params["counter_is"] | {"counter": 0} == {"counter": 0, "test": "at least", "value": 1}
    for _ in KINDS:
        document.undo()
    assert document.manifest == before


def test_add_refuses_an_unknown_kind(document: PortDocument) -> None:
    with pytest.raises(ManifestError, match="not a kind"):
        behaviour.add_block(document, "nope", (0, 0))


def test_the_four_links(document: PortDocument) -> None:
    before = document.manifest
    behaviour.add_block(document, "on_part_broken", (0, 100))
    behaviour.add_block(document, "distance", (200, 100))
    made = document.manifest
    assert (
        behaviour.link(document, "b2", "out", "b3", "in") == "On part break feeds Hunter distance"
    )
    assert document.manifest.behaviour.blocks["b2"].next == ["b3"] and undone(document, made)
    behaviour.link(document, "b3", "out", behaviour.move_id("flinch_head"), "play")
    assert document.manifest.behaviour.blocks["b3"].play == ["flinch_head"] and undone(
        document, made
    )
    behaviour.link(document, behaviour.move_id("stamp"), "while playing", "b3", "in")
    node = document.manifest.behaviour.moves["stamp"]
    assert node.during == ["b3"] and node.position == behaviour.spots(made)["stamp"], (
        "it stays where it sat"
    )
    assert undone(document, made) and "stamp" not in document.manifest.behaviour.moves
    behaviour.link(
        document, behaviour.move_id("stamp_2"), "then", behaviour.move_id("flinch_head"), "play"
    )
    assert document.manifest.moves["stamp_2"].after == "flinch_head" and undone(document, made)
    document.undo()
    document.undo()
    assert document.manifest == before


def test_then_replaces_the_old_one(document: PortDocument) -> None:
    assert document.manifest.moves["stamp"].after == "stamp_2"
    behaviour.link(
        document, behaviour.move_id("stamp"), "then", behaviour.move_id("flinch_head"), "play"
    )
    assert document.manifest.moves["stamp"].after == "flinch_head"
    assert behaviour.Wire("move:stamp", "then", "move:stamp_2", "play") not in wired(
        document.manifest
    )
    assert behaviour.set_then(document, "stamp", None) == "stamp hands to no move"
    assert document.manifest.moves["stamp"].after is None


@pytest.mark.parametrize(
    ("wire", "why"),
    [
        (("move:stamp", "while playing", "move:charge", "play"), "cannot feed"),
        (("move:stamp", "then", "b1", "in"), "cannot feed"),
        (("b1", "out", "b1", "in"), "leads back"),
        (("b1", "out", "move:stamp", "play"), "already feeds"),
        (("b9", "out", "b1", "in"), "no block b9"),
        (("b1", "out", "move:nope", "play"), "no move 'nope'"),
        (("move:stamp", "then", "move:stamp", "play"), "itself"),
    ],
)
def test_a_wire_no_graph_holds_is_refused(
    document: PortDocument, wire: tuple[str, str, str, str], why: str
) -> None:
    before = document.manifest
    with pytest.raises(ManifestError, match=why):
        behaviour.link(document, *wire)
    assert document.manifest is before


def test_unlink_clears_each_kind(document: PortDocument) -> None:
    before = document.manifest
    for wire in behaviour.wires(before):
        behaviour.unlink(document, *wire)
    assert behaviour.wires(document.manifest) == []
    for _ in range(len(behaviour.wires(before))):
        document.undo()
    assert document.manifest == before
    with pytest.raises(ManifestError, match="does not feed"):
        behaviour.unlink(document, "b1", "out", behaviour.move_id("flinch_head"), "play")
    with pytest.raises(ManifestError, match="does not hand to"):
        behaviour.unlink(
            document, behaviour.move_id("stamp"), "then", behaviour.move_id("flinch_head"), "play"
        )


def test_set_param_and_its_undo(document: PortDocument) -> None:
    before = document.manifest
    behaviour.set_param(document, "b1", "frames", 30)
    assert document.manifest.behaviour.blocks["b1"].params == {"frames": 30} and undone(
        document, before
    )
    behaviour.add_block(document, "distance", (0, 0))
    behaviour.set_param(document, "b2", "hi", 800)
    assert document.manifest.behaviour.blocks["b2"].params == {"lo": 0.0, "hi": 800.0}
    behaviour.set_param(document, "b2", "hi", None)
    assert document.manifest.behaviour.blocks["b2"].params == {"lo": 0.0}
    behaviour.add_block(document, "host_state", (0, 0))
    behaviour.set_param(document, "b3", "mains", (5, 1, 5))
    assert document.manifest.behaviour.blocks["b3"].params == {"mains": [1, 5]}
    behaviour.add_block(document, "on_flinch", (0, 0))
    behaviour.set_param(document, "b4", "part", 1)
    assert document.manifest.behaviour.blocks["b4"].params == {"part": 1}


def test_set_param_refusals(document: PortDocument) -> None:
    before = document.manifest
    with pytest.raises(ManifestError, match="cannot be none"):
        behaviour.set_param(document, "b1", "frames", None)
    with pytest.raises(ManifestError, match="no 'hi'"):
        behaviour.set_param(document, "b1", "hi", 3)
    with pytest.raises(ManifestError, match="under 1"):
        behaviour.set_param(document, "b1", "frames", 0)
    assert behaviour.set_param(document, "b1", "frames", 20) == "Played for at least: unchanged"
    assert document.manifest is before, "no edit, no undo step"


def test_notes_and_places(document: PortDocument) -> None:
    before = document.manifest
    behaviour.set_label(document, "b1", "  just past you ")
    assert document.manifest.behaviour.blocks["b1"].label == "just past you" and undone(
        document, before
    )
    behaviour.set_label(document, behaviour.move_id("stamp"), "the stamp")
    assert document.manifest.moves["stamp"].label == "the stamp" and undone(document, before)
    assert behaviour.set_label(document, "b1", "") == "Played for at least: unchanged"
    behaviour.move_nodes(
        document,
        {
            "b1": (300.04, 1.0),
            behaviour.move_id("stamp"): (5.0, 6.0),
            behaviour.move_id("charge"): (7.0, 8.0),
        },
    )
    port_manifest = document.manifest
    assert port_manifest.behaviour.blocks["b1"].position == (300.0, 1.0)
    assert port_manifest.behaviour.moves["stamp"].position == (5.0, 6.0), (
        "a move's first drag writes its node"
    )
    assert port_manifest.behaviour.moves["charge"].position == (
        7.0,
        8.0,
    ) and port_manifest.behaviour.moves["charge"].during == ["b1"]
    assert undone(document, before)
    assert (
        behaviour.move_nodes(document, {"b1": (260.0, 0.0)}) == "unchanged"
        and document.manifest is before
    )


def test_delete_cleans_every_reference(document: PortDocument) -> None:
    behaviour.add_block(document, "distance", (0, 0))
    behaviour.add_block(document, "on_noticed", (0, 50))
    behaviour.link(document, "b1", "out", "b2", "in")
    behaviour.link(document, "b3", "out", "b1", "in")
    behaviour.link(document, behaviour.move_id("stamp"), "while playing", "b2", "in")
    full = document.manifest
    msg = behaviour.delete(document, ["b2"])
    port_manifest = document.manifest
    assert msg == "1 block deleted" and "b2" not in port_manifest.behaviour.blocks
    assert port_manifest.behaviour.blocks["b1"].next == [] and port_manifest.behaviour.blocks[
        "b3"
    ].next == ["b1"]
    assert port_manifest.behaviour.moves["stamp"].during == []
    assert undone(document, full)


def test_a_move_node_is_not_deleted_here(document: PortDocument) -> None:
    with pytest.raises(ManifestError, match="Moves dock"):
        behaviour.delete(document, [behaviour.move_id("stamp")])
    assert behaviour.delete(document, ["b1", behaviour.move_id("stamp")]).endswith(
        "delete them in the Moves dock"
    )
    assert "stamp" in document.manifest.moves and "b1" not in document.manifest.behaviour.blocks
    with pytest.raises(ManifestError, match="no block b7"):
        behaviour.delete(document, ["b7"])


def test_a_gesture_is_one_undo_step(document: PortDocument) -> None:
    behaviour.add_block(document, "on_noticed", (0, 50))
    behaviour.link(document, "b2", "out", "b1", "in")
    before = document.manifest
    gesture = behaviour.Gesture(document)
    gesture.run(lambda edits: behaviour.unlink(edits, "b2", "out", "b1", "in"))
    gesture.run(
        lambda edits: behaviour.link(edits, "b2", "out", behaviour.move_id("flinch_head"), "play")
    )
    assert document.manifest is before, "nothing is applied before the commit"
    assert (
        gesture.commit()
        == "On notice no longer feeds Played for at least; On notice feeds flinch_head"
    )
    assert document.manifest.behaviour.blocks[
        "b2"
    ].next == [] and document.manifest.behaviour.blocks["b2"].play == ["flinch_head"]
    assert undone(document, before)


def test_a_refused_edit_refuses_the_gesture(document: PortDocument) -> None:
    before = document.manifest
    gesture = behaviour.Gesture(document)
    gesture.run(lambda edits: behaviour.set_label(edits, "b1", "kept?"))
    gesture.run(lambda edits: behaviour.link(edits, "b1", "out", "b1", "in"))
    gesture.run(lambda edits: behaviour.set_label(edits, "b1", "after"))
    with pytest.raises(ManifestError, match="leads back"):
        gesture.commit()
    assert document.manifest is before


def test_the_users_example(document: PortDocument) -> None:
    behaviour.add_block(document, "on_part_broken", (0, 100))
    behaviour.set_param(document, "b2", "part", document.manifest.parts["head"].index)
    behaviour.link(document, "b2", "out", behaviour.move_id("flinch_head"), "play")
    rules = model.compile(document.manifest)
    assert Rule("flinch_head", event="part_broken", part=1) in rules
    assert len(rules) == 2


def test_moves_without_a_node_sit_in_a_column_in_sequence_order(document: PortDocument) -> None:
    x = 260.0 + model.COLUMN
    want = {
        name: (x, float(number * model.ROW))
        for number, name in enumerate(["stamp", "stamp_2", "flinch_head"], 1)
    }
    assert behaviour.spots(document.manifest) == {"charge": (0.0, 0.0), **want}
    behaviour.move_nodes(document, {behaviour.move_id("stamp"): (1.0, 2.0)})
    assert behaviour.spots(document.manifest) == {"charge": (0.0, 0.0), **want, "stamp": (1.0, 2.0)}


def test_what_the_graph_says_of_itself(document: PortDocument) -> None:
    behaviour.add_block(document, "on_noticed", (0, 50))
    behaviour.add_block(document, "cooldown", (0, 100))
    behaviour.add_block(document, "cooldown", (0, 150))
    behaviour.link(document, "b2", "out", "b3", "in")
    behaviour.link(document, "b3", "out", "b4", "in")
    behaviour.link(document, "b4", "out", behaviour.move_id("flinch_head"), "play")
    reading = behaviour.read(document.manifest)
    assert [rule_path.play for rule_path in reading.paths] == ["stamp", "flinch_head"]
    assert reading.priority == {"b1": [1], "b4": [2]} and reading.loose == []
    assert set(reading.refused) == {"b2", "b3", "b4"}
    assert all("two 'Then wait' blocks" in why for why in reading.refused.values())
    assert reading.capped is None


def test_a_block_that_plays_twice_shows_both_places(document: PortDocument) -> None:
    document.edit(
        lambda port_manifest: port_manifest.behaviour.blocks["b1"].play.append("flinch_head")
    )
    rule = behaviour.read(document.manifest)
    assert sorted(rule_path.play for rule_path in rule.paths) == ["flinch_head", "stamp"]
    assert rule.priority == {"b1": [1, 2]}


def test_spread_keeps_the_order(document: PortDocument) -> None:
    behaviour.add_block(document, "on_noticed", (100, 50))
    before = document.manifest
    assert behaviour.spread(document) == "3 nodes spread out"
    behaviour_graph = document.manifest.behaviour
    assert behaviour_graph.blocks["b1"].position == (390.0, 0.0) and behaviour_graph.blocks[
        "b2"
    ].position == (
        150.0,
        85.0,
    )
    assert behaviour_graph.moves["charge"].position == (0.0, 0.0)
    assert undone(document, before)


def test_spread_keeps_every_priority(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    order = [
        (rule_path.blocks, rule_path.play, rule_path.during)
        for rule_path in model.paths(z.manifest)
    ]
    rules = model.compile(z.manifest)
    for _ in range(3):
        behaviour.spread(z)
        assert [
            (rule_path.blocks, rule_path.play, rule_path.during)
            for rule_path in model.paths(z.manifest)
        ] == order
    assert model.compile(z.manifest) == rules


def test_spread_keeps_a_tie_a_tie(document: PortDocument) -> None:
    behaviour.add_block(document, "on_noticed", (260.0, 0.0))
    behaviour.add_block(document, "on_flinch", (100.0, 0.0))

    def order() -> list[tuple[tuple[str, ...], str]]:
        return [(rule_path.blocks, rule_path.play) for rule_path in model.paths(document.manifest)]

    before = order()
    behaviour.spread(document)
    assert order() == before


def test_the_cap(document: PortDocument) -> None:
    def many(port_manifest: Manifest) -> None:
        for index in range(model.SEAM_RULES + 1):
            port_manifest.behaviour.blocks[f"e{index}"] = model.Block(
                "on_noticed", (0.0, float(index)), play=["stamp"]
            )

    document.edit(many)
    assert (
        behaviour.read(document.manifest).capped
        == f"{model.SEAM_RULES + 2} paths, the seam holds {model.SEAM_RULES}"
    )


def test_the_palette_offers_every_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    offered = [kind for _, kinds in behaviour.palette() for kind, _, _ in kinds]
    assert sorted(offered) == sorted(KINDS)
    titles = [title for title, _ in behaviour.palette()]
    assert titles[:4] == ["Events", "State", "Conditions", "Modifiers"]
    assert titles[4:] in ([], ["Effects"])
    tips = {kind: (title, tip) for _, kinds in behaviour.palette() for kind, title, tip in kinds}
    assert tips["force"] == (KINDS["force"].title, KINDS["force"].tip)
    monkeypatch.setitem(
        KINDS,
        "wounded",
        Kind("wounded", "condition", "Wounded", (Param("hp", "float", "HP"),), "hurt"),
    )
    assert "wounded" in [kind for _, kinds in behaviour.palette() for kind, _, _ in kinds]


def test_the_zinogre_reads(ports: Path) -> None:
    port_manifest = manifest.load(ports / "zinogre.toml")
    reading = behaviour.read(port_manifest)
    assert len(port_manifest.behaviour.blocks) == 17 and len(reading.paths) == 10
    assert sorted(rank for ranks in reading.priority.values() for rank in ranks) == list(
        range(1, 11)
    )
    assert reading.loose == [] and reading.refused == {} and reading.capped is None
    assert [rule_path.blocks[-1] for rule_path in reading.paths if rule_path.play is None] == [
        "b15",
        "b17",
    ]
    assert [rule_path.play is None for rule_path in reading.paths] == [True] * 2 + [False] * 8, (
        "bookkeeping runs first"
    )
    assert model.names(port_manifest, "var") == ["in_combat"]
    skid = reading.paths[2]  # while the lunge plays: past the hunter, a skid
    assert (skid.blocks, skid.during, skid.play) == (
        ("b1", "b2", "b3", "b4"),
        "lunge",
        "lunge_stop",
    )
    assert behaviour.natural_rage(port_manifest) and not [
        block for block in port_manifest.behaviour.blocks.values() if block.kind == "enrage"
    ]
    assert min(block.position[0] for block in port_manifest.behaviour.blocks.values()) == model.LEFT
    assert {wire.dst for wire in behaviour.wires(port_manifest) if wire.dst_port == "play"} >= {
        "move:flinch_head"
    }
    assert len(behaviour.spots(port_manifest)) == len(port_manifest.moves)


def test_renaming_a_move_keeps_its_paths(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    before = model.compile(z.manifest)
    clips.rename_move(z, "notice_howl", "greet")
    clips.rename_move(z, "lunge", "lunge_fwd")
    assert {"greet", "lunge_fwd"} <= set(z.manifest.behaviour.moves)
    names = {"greet": "notice_howl", "lunge_fwd": "lunge"}
    back = [
        dataclasses.replace(
            rule,
            play=names.get(rule.play, rule.play),
            from_move=names.get(rule.from_move or "", rule.from_move),
        )
        for rule in model.compile(z.manifest)
    ]
    assert back == before and behaviour.read(z.manifest).loose == []
    z.undo()
    z.undo()
    assert model.compile(z.manifest) == before


def test_renaming_a_move_the_brain_plays_follows_its_pairs(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    brain_section = z.manifest.brain
    assert brain_section is not None and brain_section.users("dash") == ["2,4", "7,29", "7,30"]
    clips.rename_move(z, "dash", "rush")
    assert z.manifest.brain is not None
    assert z.manifest.brain.targets((2, 4)) == ["rush"]
    assert z.manifest.brain.targets((7, 29)) == ["p3_7_29", "rush"]
    assert clips.move_users(z.manifest, "rush") == [
        "brain.pairs.2,4",
        "brain.pairs.7,29",
        "brain.pairs.7,30",
    ]
    z.undo()
    assert z.manifest.brain is not None and z.manifest.brain.users("dash") == [
        "2,4",
        "7,29",
        "7,30",
    ]


def test_a_move_the_brain_plays_is_not_deleted(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    with pytest.raises(ManifestError, match="brain.pairs.2,4"):
        clips.drop_move(z, "dash")


def test_a_move_in_use_is_not_deleted(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    with pytest.raises(ManifestError, match="block b18 plays it"):
        clips.drop_move(z, "flinch_head")
    with pytest.raises(ManifestError, match="while lunge plays"):
        clips.drop_move(z, "lunge")
    clips.drop_move(z, "idle")
    assert "idle" not in z.manifest.moves


# ---- effects, names and sides ---------------------------------------------------------------- #


class Bare:
    """An `Edits` over a manifest that is never validated: the new param types' checks are the
    package's."""

    def __init__(self, port_manifest: Manifest) -> None:
        self.manifest = port_manifest

    def edit(self, change: Callable[[Manifest], object]) -> None:
        change(self.manifest)


def test_the_palette_has_an_effects_group(new_kinds: tuple[Kind, ...]) -> None:
    groups = dict(behaviour.palette())
    assert list(groups) == ["Events", "State", "Conditions", "Modifiers", "Effects"]
    effects = {kind.name for kind in KINDS.values() if kind.role == "effect"}
    assert effects >= {"counter_add", "flag_set", new_kinds[0].name, new_kinds[1].name}
    assert {kind for kind, _, _ in groups["Effects"]} == effects
    assert new_kinds[2].name in [kind for kind, _, _ in groups["Events"]]
    assert new_kinds[3].name in [kind for kind, _, _ in groups["Conditions"]]


def test_new_blocks_start_with_fresh_names_and_a_side(
    new_kinds: tuple[Kind, ...], make: Callable[[str], Manifest], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        KINDS,
        "t_pair",
        Kind(
            "t_pair",
            "event",
            "Pair",
            (Param("a", "signal", "A"), Param("b", "signal", "B")),
            "two signals",
        ),
    )
    document = Bare(make(""))
    for kind in ("t_count", "t_count", "t_flag", "t_signal", "t_side", "t_pair", "t_signal"):
        behaviour.add_block(document, kind, (0, 0))
    got = [blk.params for blk in document.manifest.behaviour.blocks.values()]
    assert got == [
        {"counter": "counter1", "by": 1},
        {"counter": "counter2", "by": 1},
        {"flag": "flag1"},
        {"name": "signal1"},
        {"sides": ["front"]},
        {"a": "signal2", "b": "signal3"},
        {"name": "signal4"},
    ]
    assert behaviour.fresh("x", {"x1", "x3"}) == "x2"


def test_sides_are_stored_in_the_order_of_the_choices(
    new_kinds: tuple[Kind, ...], make: Callable[[str], Manifest]
) -> None:
    document = Bare(make(""))
    behaviour.add_block(document, "t_side", (0, 0))
    behaviour.set_param(document, "b1", "sides", ("behind", "front", "front"))
    assert document.manifest.behaviour.blocks["b1"].params == {"sides": ["front", "behind"]}
    behaviour.set_param(document, "b1", "sides", ())
    assert document.manifest.behaviour.blocks["b1"].params == {
        "sides": []
    }  # the loader refuses this
    behaviour.add_block(document, "t_flag", (0, 0))
    behaviour.set_param(document, "b2", "flag", "armor_2")
    assert document.manifest.behaviour.blocks["b2"].params == {"flag": "armor_2"}


def test_a_path_that_plays_nothing_ranks_on_its_last_block(
    document: PortDocument, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [model.Path(("b2", "b3"), None, None), model.Path(("b1",), "stamp", "charge")]
    monkeypatch.setattr(model, "paths", lambda port_manifest: paths)
    monkeypatch.setattr(model, "refused", lambda port_manifest: {})
    monkeypatch.setattr(model, "loose", lambda port_manifest: [])
    reading = behaviour.read(document.manifest)
    assert reading.priority == {"b3": [1], "b1": [2]} and reading.capped is None


# rules: what a trigger's rows edit


def trigger(port_manifest: Manifest, key: str) -> model.Trigger:
    return next(candidate for candidate in model.triggers(port_manifest) if candidate.key == key)


def two_rules(document: PortDocument) -> PortDocument:
    """The `document` rule, and a second one from charge's while-playing port below it."""
    document.edit(
        lambda port_manifest: (
            port_manifest.behaviour.blocks.update(
                {
                    "b2": model.Block(
                        "played_for", (260.0, 200.0), {"frames": 60}, play=["stamp_2"]
                    ),
                    "b3": model.Block(
                        "played_for", (260.0, 400.0), {"frames": 90}, play=["flinch_head"]
                    ),
                }
            ),
            port_manifest.behaviour.moves["charge"].during.extend(["b2", "b3"]),
        )
    )
    return document


def plays(port_manifest: Manifest) -> list[str]:
    return [rule_path.play for rule_path in model.paths(port_manifest)]


def test_open_rules_are_the_chains_that_play_nothing_yet(document: PortDocument) -> None:
    assert behaviour.open_rules(document.manifest) == []
    document.edit(
        lambda port_manifest: port_manifest.behaviour.blocks.update(
            {
                "b2": model.Block("on_noticed", (260.0, 200.0), next=["b3"]),
                "b3": model.Block("force", (460.0, 200.0)),
            }
        )
    )
    [rule] = behaviour.open_rules(document.manifest)
    assert (rule.blocks, rule.play, rule.during) == (("b2", "b3"), "", None)
    assert model.trigger_key(document.manifest, rule) == "on_noticed"


def test_a_new_rule_for_an_event_is_checked_last_and_plays_nothing(document: PortDocument) -> None:
    before = document.manifest
    behaviour.add_rule(document, trigger(document.manifest, "on_flinch"))
    blk = document.manifest.behaviour.blocks["b2"]
    assert (blk.kind, blk.params, blk.position) == (
        "on_flinch",
        {},
        (float(model.LEFT), float(model.ROW)),
    )
    assert model.paths(document.manifest) == model.paths(before), "no move yet: no rule yet"
    [rule] = behaviour.open_rules(document.manifest)
    assert rule.blocks == ("b2",) and model.trigger_key(document.manifest, rule) == "on_flinch"
    behaviour.set_play(document, "b2", None, "flinch_head")
    assert plays(document.manifest) == ["stamp", "flinch_head"], "it ranks last"
    assert model.compile(document.manifest)[-1].play == "flinch_head"
    document.undo()
    document.undo()
    assert document.manifest == before


def test_a_new_rule_for_a_signal_carries_its_name(document: PortDocument) -> None:
    document.edit(
        lambda port_manifest: port_manifest.behaviour.blocks.update(
            {"b2": model.Block("on_signal", (260.0, 200.0), {"name": "roar"}, play=["stamp"])}
        )
    )
    behaviour.add_rule(document, trigger(document.manifest, "on_signal:roar"))
    made = document.manifest.behaviour.blocks["b3"]
    assert (made.kind, made.params) == ("on_signal", {"name": "roar"})
    [rule] = behaviour.open_rules(document.manifest)
    assert model.trigger_key(document.manifest, rule) == "on_signal:roar"
    behaviour.set_play(document, "b3", None, "flinch_head")
    assert [
        compiled_rule.signal
        for compiled_rule in model.compile(document.manifest)
        if compiled_rule.event is None and compiled_rule.signal is not None
    ] == [0, 0]


def test_a_rule_that_ends_at_an_effect_is_complete_not_open(document: PortDocument) -> None:
    document.edit(
        lambda port_manifest: port_manifest.behaviour.blocks.update(
            {
                "b2": model.Block("on_noticed", (260.0, 200.0), next=["b3"]),
                "b3": model.Block("counter_add", (460.0, 200.0), {"counter": "hits"}),
            }
        )
    )
    assert behaviour.open_rules(document.manifest) == []
    assert [(rule_path.blocks, rule_path.play) for rule_path in model.paths(document.manifest)][
        0
    ] == (("b2", "b3"), None)


def test_a_reorder_that_no_play_first_forbids_is_refused_and_says_so(
    document: PortDocument,
) -> None:
    document.edit(
        lambda port_manifest: port_manifest.behaviour.blocks.update(
            {
                "b2": model.Block("on_noticed", (260.0, 200.0), play=["stamp"]),
                "b3": model.Block("on_noticed", (260.0, 400.0), next=["b4"]),
                "b4": model.Block("counter_add", (460.0, 400.0), {"counter": "hits"}),
            }
        )
    )
    rules = [rule_path for _, rule_path in trigger(document.manifest, "on_noticed").rules]
    assert [rule_path.play for rule_path in rules] == [None, "stamp"], (
        "the rule that plays nothing is first"
    )
    before = document.manifest
    with pytest.raises(ManifestError, match="rules that play nothing go first"):
        behaviour.move_rule(document, rules, 1, 0)
    assert document.manifest is before


def test_a_new_rule_for_a_state_has_the_states_values(document: PortDocument) -> None:
    behaviour.add_rule(document, trigger(document.manifest, "host_state"))
    assert document.manifest.behaviour.blocks["b2"].params == {"mains": [0]}


def test_a_new_rule_for_a_move_hangs_from_its_while_playing_port(document: PortDocument) -> None:
    behaviour.add_rule(document, trigger(document.manifest, "during:charge"))
    port_manifest = document.manifest
    assert port_manifest.behaviour.blocks[
        "b2"
    ].kind == "played_for" and port_manifest.behaviour.moves["charge"].during == [
        "b1",
        "b2",
    ]
    assert [
        model.trigger_key(port_manifest, open_rule)
        for open_rule in behaviour.open_rules(port_manifest)
    ] == ["during:charge"]


def test_a_new_rule_for_a_kind_with_by_carries_the_value(
    document: PortDocument, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = Kind(
        "on_x",
        "event",
        "On x",
        (Param("name", "choice", "Name", choices=("a", "b")),),
        "x",
        lambda params: params["name"],
        trigger_param="name",
    )
    monkeypatch.setitem(KINDS, "on_x", named)
    behaviour.add_rule(document, model.Trigger("on_x:b", "event", "on_x", "b"))
    assert document.manifest.behaviour.blocks["b2"].params == {"name": "b"}
    assert [
        model.trigger_key(document.manifest, open_rule)
        for open_rule in behaviour.open_rules(document.manifest)
    ] == ["on_x:b"]


def test_a_block_goes_in_after_another_and_a_play_moves_to_the_new_end(
    document: PortDocument,
) -> None:
    before = document.manifest
    behaviour.insert_block(document, "b1", "cooldown", None, "stamp")
    blocks = document.manifest.behaviour.blocks
    assert (blocks["b1"].next, blocks["b1"].play) == (["b2"], [])
    assert (blocks["b2"].kind, blocks["b2"].next, blocks["b2"].play) == ("cooldown", [], ["stamp"])
    assert [rule_path.blocks for rule_path in model.paths(document.manifest)] == [("b1", "b2")]
    behaviour.insert_block(document, "b1", "distance", "b2", None)
    blocks = document.manifest.behaviour.blocks
    assert (
        blocks["b1"].next == ["b3"]
        and blocks["b3"].next == ["b2"]
        and blocks["b3"].kind == "distance"
    )
    assert [rule_path.blocks for rule_path in model.paths(document.manifest)] == [
        ("b1", "b3", "b2")
    ]
    document.undo()
    document.undo()
    assert document.manifest == before


def test_an_insert_refuses_what_is_not_a_block_of_a_rule(document: PortDocument) -> None:
    with pytest.raises(ManifestError, match="not a block a rule holds"):
        behaviour.insert_block(document, "b1", "on_noticed", None, "stamp")
    with pytest.raises(ManifestError, match="does not play"):
        behaviour.insert_block(document, "b1", "cooldown", None, "stamp_2")
    with pytest.raises(ManifestError, match="no block b9"):
        behaviour.insert_block(document, "b1", "cooldown", "b9", None)


def chain(document: PortDocument) -> PortDocument:
    """b1 -> b2 -> b3, b3 plays stamp."""
    behaviour.insert_block(document, "b1", "cooldown", None, "stamp")
    behaviour.insert_block(document, "b2", "limit", None, "stamp")
    return document


def test_a_block_in_a_rule_closes_the_chain_up(document: PortDocument) -> None:
    chain(document)
    mid = document.manifest
    behaviour.drop_block(document, "b2")
    blocks = document.manifest.behaviour.blocks
    assert "b2" not in blocks and blocks["b1"].next == ["b3"] and blocks["b3"].play == ["stamp"]
    assert undone(document, mid)
    behaviour.drop_block(document, "b3")
    blocks = document.manifest.behaviour.blocks
    assert blocks["b2"].next == [] and blocks["b2"].play == ["stamp"] and "b3" not in blocks
    assert [rule_path.blocks for rule_path in model.paths(document.manifest)] == [("b1", "b2")]


def test_the_first_block_of_a_rule_goes_with_the_rule(document: PortDocument) -> None:
    with pytest.raises(ManifestError, match="goes with the rule"):
        behaviour.drop_block(document, "b1")


def test_a_rule_goes_with_the_blocks_only_it_ran_through(document: PortDocument) -> None:
    before = chain(document).manifest
    behaviour.drop_rule(document, ("b1", "b2", "b3"), "stamp")
    assert document.manifest.behaviour.blocks == {}
    assert document.manifest.behaviour.moves["charge"].during == []
    document.undo()
    assert document.manifest == before


def test_a_rule_that_shares_its_start_leaves_the_shared_blocks(document: PortDocument) -> None:
    document.edit(
        lambda port_manifest: (
            port_manifest.behaviour.blocks["b1"].next.append("b2")
            or port_manifest.behaviour.blocks.__setitem__(
                "b2", model.Block("cooldown", (460.0, 0.0), {"frames": 5}, play=["stamp_2"])
            )
        )
    )
    assert [rule_path.blocks for rule_path in model.paths(document.manifest)] == [
        ("b1",),
        ("b1", "b2"),
    ]
    behaviour.drop_rule(document, ("b1", "b2"), "stamp_2")
    blocks = document.manifest.behaviour.blocks
    assert list(blocks) == ["b1"] and blocks["b1"].next == [] and blocks["b1"].play == ["stamp"]
    behaviour.drop_rule(document, ("b1",), "stamp")
    assert (
        document.manifest.behaviour.blocks == {}
        and document.manifest.behaviour.moves["charge"].during == []
    )


def test_an_unfinished_rule_goes_too(document: PortDocument) -> None:
    behaviour.add_rule(document, trigger(document.manifest, "on_noticed"))
    behaviour.drop_rule(document, ("b2",), None)
    assert list(document.manifest.behaviour.blocks) == ["b1"]


def test_the_move_a_rule_plays_is_changed_added_and_taken_away(document: PortDocument) -> None:
    before = document.manifest
    behaviour.set_play(document, "b1", "stamp", "stamp_2")
    assert document.manifest.behaviour.blocks["b1"].play == ["stamp_2"]
    behaviour.set_play(document, "b1", "stamp_2", None)
    assert document.manifest.behaviour.blocks["b1"].play == [] and [
        rule_path.blocks for rule_path in behaviour.open_rules(document.manifest)
    ] == [("b1",)]
    behaviour.set_play(document, "b1", None, "flinch_head")
    assert document.manifest.behaviour.blocks["b1"].play == ["flinch_head"]
    for _ in range(3):
        document.undo()
    assert document.manifest == before
    with pytest.raises(ManifestError, match="no longer plays"):
        behaviour.set_play(document, "b1", "stamp_2", "flinch_head")
    with pytest.raises(ManifestError, match="no move"):
        behaviour.set_play(document, "b1", "stamp", "nope")


def test_a_move_cannot_be_played_twice_by_a_block(document: PortDocument) -> None:
    behaviour.set_play(document, "b1", None, "stamp_2")
    with pytest.raises(ManifestError, match="one twice"):
        behaviour.set_play(document, "b1", "stamp_2", "stamp")


def test_a_rule_takes_another_rules_place(document: PortDocument) -> None:
    two_rules(document)
    rules = trigger(document.manifest, "during:charge").rules
    assert plays(document.manifest) == ["stamp", "stamp_2", "flinch_head"]
    paths = [rule_path for _, rule_path in rules]
    before = document.manifest
    behaviour.move_rule(document, paths, 2, 0)
    assert plays(document.manifest) == ["flinch_head", "stamp", "stamp_2"]
    blocks = document.manifest.behaviour.blocks
    assert [blocks[block_id].position for block_id in ("b1", "b2", "b3")] == [
        (260.0, 200.0),
        (260.0, 400.0),
        (260.0, 0.0),
    ]
    assert (
        document.manifest.behaviour.moves["charge"].position
        == before.behaviour.moves["charge"].position
    )
    assert undone(document, before)
    behaviour.move_rule(document, paths, 0, 1)
    assert plays(document.manifest) == ["stamp_2", "stamp", "flinch_head"]


def test_a_move_to_the_same_place_is_no_change(document: PortDocument) -> None:
    two_rules(document)
    paths = [rule_path for _, rule_path in trigger(document.manifest, "during:charge").rules]
    before = document.manifest
    assert behaviour.move_rule(document, paths, 1, 1) == "unchanged"
    assert document.manifest is before


def test_a_rule_that_would_keep_its_place_is_refused(document: PortDocument) -> None:
    two_rules(document)
    document.edit(
        lambda port_manifest: setattr(
            port_manifest.behaviour.blocks["b2"], "position", (260.0, 0.0)
        )
    )  # level with b1
    paths = [rule_path for _, rule_path in trigger(document.manifest, "during:charge").rules]
    before = document.manifest
    with pytest.raises(ManifestError, match="would not change the rule's rank"):
        behaviour.move_rule(document, paths, 1, 0)
    assert document.manifest is before


def test_rules_that_share_their_first_block_cannot_be_reordered(document: PortDocument) -> None:
    document.edit(lambda port_manifest: port_manifest.behaviour.blocks["b1"].play.append("stamp_2"))
    paths = [rule_path for _, rule_path in trigger(document.manifest, "during:charge").rules]
    assert len(paths) == 2
    with pytest.raises(ManifestError, match="same block"):
        behaviour.move_rule(document, paths, 0, 1)


def test_a_reorder_leaves_the_other_triggers_ranks_alone(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    before = model.compile(z.manifest)
    ranks = trigger(z.manifest, "during:lunge").ranks
    paths = [rule_path for _, rule_path in trigger(z.manifest, "during:lunge").rules]
    behaviour.move_rule(z, paths, 0, 0)
    assert model.compile(z.manifest) == before, "a no-op changes nothing"
    behaviour.move_rule(z, paths, 0, 1)
    after = model.compile(z.manifest)
    low, high = ranks[0] - 1, ranks[1] - 1
    assert after[low] == before[high] and after[high] == before[low]
    assert [rule for index, rule in enumerate(after) if index not in (low, high)] == [
        rule for index, rule in enumerate(before) if index not in (low, high)
    ]
    z.undo()
    assert model.compile(z.manifest) == before


def test_a_rule_made_and_taken_away_leaves_the_zinogres_rules_alone(ports: Path) -> None:
    z = PortDocument(manifest.load(ports / "zinogre.toml"))
    before = model.compile(z.manifest)
    old = set(z.manifest.behaviour.blocks)
    anchor = next(
        block_id
        for block_id, block in z.manifest.behaviour.blocks.items()
        if "flinch_head" in block.play
    )
    behaviour.add_rule(z, trigger(z.manifest, "on_flinch"))
    [new] = set(z.manifest.behaviour.blocks) - old
    assert model.compile(z.manifest) == before, "no move yet"
    behaviour.set_play(z, new, None, "flinch_head")
    after = model.compile(z.manifest)
    [made] = [rule for rule in after if rule.event == "flinch" and rule.play == "flinch_head"]
    assert [rule for rule in after if rule is not made] == before
    behaviour.insert_block(z, anchor, "cooldown", None, "flinch_head")
    [inserted] = set(z.manifest.behaviour.blocks) - old - {new}
    behaviour.drop_block(z, inserted)
    behaviour.drop_rule(z, (new,), "flinch_head")
    assert model.compile(z.manifest) == before


def lit(document: PortDocument, *ids: str) -> behaviour.Focus | None:
    return behaviour.focus(document.manifest, model.paths(document.manifest), ids)


def test_focus_lights_every_rule_through_a_node_and_the_moves_they_hand_to(
    document: PortDocument,
) -> None:
    def more(port_manifest: Manifest) -> None:
        behaviour_graph = port_manifest.behaviour
        behaviour_graph.blocks["b2"] = Block("on_flinch", (260.0, 160.0), play=["stamp"])
        behaviour_graph.blocks["b3"] = Block("on_noticed", (260.0, 320.0), play=["flinch_head"])
        behaviour_graph.blocks["b4"] = Block("distance", (260.0, 480.0), {"lo": 0.0})

    document.edit(more)
    stamp, step, charge = (behaviour.move_id(name) for name in ("stamp", "stamp_2", "charge"))
    focus = lit(document, "b2")
    assert focus is not None and focus.nodes == {"b2", stamp, step}
    assert focus.wires == {
        behaviour.Wire("b2", "out", stamp, "play"),
        behaviour.Wire(stamp, "then", step, "play"),
    }
    focus = lit(document, stamp)
    assert focus is not None and focus.nodes == {"b1", "b2", stamp, step, charge}
    assert behaviour.Wire(charge, "while playing", "b1", "in") in focus.wires
    assert behaviour.Wire("b3", "out", behaviour.move_id("flinch_head"), "play") not in focus.wires
    focus = lit(document, step)
    assert focus is not None and focus.nodes == {"b1", "b2", stamp, step, charge}, (
        "a move reached by then"
    )


def test_focus_keeps_a_node_on_no_rule_and_a_chain_whole(document: PortDocument) -> None:
    def chain(port_manifest: Manifest) -> None:
        port_manifest.behaviour.blocks["b2"] = Block("on_noticed", (260.0, 160.0), next=["b3"])
        port_manifest.behaviour.blocks["b3"] = Block(
            "cooldown", (460.0, 160.0), {"frames": 5}, play=["stamp"]
        )
        port_manifest.behaviour.blocks["b4"] = Block("distance", (260.0, 320.0), {"lo": 1.0})

    document.edit(chain)
    focus = lit(document, "b4")
    assert focus is not None and focus.nodes == {"b4"} and not focus.wires
    focus = lit(document, "b2")
    assert (
        focus is not None
        and {"b2", "b3"} <= focus.nodes
        and behaviour.Wire("b2", "out", "b3", "in") in focus.wires
    )
    assert "b1" not in focus.nodes
    assert lit(document) is None


def test_focus_reads_a_ring_of_moves_once(document: PortDocument) -> None:
    document.edit(lambda port_manifest: setattr(port_manifest.moves["stamp_2"], "after", "stamp"))
    stamp, step = behaviour.move_id("stamp"), behaviour.move_id("stamp_2")
    focus = lit(document, "b1")
    assert focus is not None and {stamp, step} <= focus.nodes
    assert {
        behaviour.Wire(stamp, "then", step, "play"),
        behaviour.Wire(step, "then", stamp, "play"),
    } <= focus.wires


def test_then_is_the_sequence_after_a_move_and_a_ring_ends_where_it_hands_back(
    document: PortDocument,
) -> None:
    assert behaviour.then(document.manifest, "stamp") == ["stamp_2"]
    assert (
        behaviour.then(document.manifest, "stamp_2") == []
        and behaviour.then(document.manifest, "nope") == []
    )
    document.edit(lambda port_manifest: setattr(port_manifest.moves["stamp_2"], "after", "stamp"))
    assert behaviour.then(document.manifest, "stamp") == ["stamp_2", "stamp"]
    assert behaviour.then(document.manifest, "stamp_2") == ["stamp", "stamp_2"]
