# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
from pathlib import Path

import pytest
from mhfu import addresses
from mhfu_port import behaviour as B
from mhfu_port import manifest as M
from mhfu_port import sequence
from mhfu_port.behaviour import Block, ManifestError, MoveNode, Rule

PORTS = Path(__file__).parents[3] / "ports"

BASE = """
[port]
name = "x"
host_species = 75
pac = "x.bin"
[source]
model = 100
[moves.m]
main = 1
sub = 4
anim = 17
[moves.n]
main = 1
sub = 5
anim = 18
[moves.o]
anim = 46
"""


def blk(kind, x=0, y=0, *, nxt=(), play=(), label="", **params):
    return Block(kind, (x, y), params, list(nxt), list(play), label)


def graph(blocks, moves=None, extra=""):
    port_manifest = M.loads(BASE + extra)
    port_manifest.behaviour = B.Behaviour(blocks, moves or {})
    return port_manifest


def plays(port_manifest):
    return [rule.play for rule in B.compile(port_manifest)]


# the schema


def test_kinds_are_the_events():
    events = {kind_name for kind_name, kind_spec in B.KINDS.items() if kind_spec.role == "event"}
    assert events == {f"on_{event}" for event in M.EVENTS} | {"on_signal"}
    assert [B.event_of(kind_name) for kind_name in ("on_flinch", "on_signal", "force")] == [
        "flinch",
        None,
        None,
    ]
    titles = {event: B.KINDS[f"on_{event}"].title for event in M.EVENTS}
    assert titles == {
        "noticed": "On notice",
        "combat_entered": "On combat start",
        "combat_left": "On combat end",
        "flinch": "On flinch",
        "part_broken": "On part break",
        "tail_cut": "On tail cut",
        "enraged": "On enraged",
        "calmed": "On calmed",
    }
    for event in M.EVENTS:
        has_part = bool(B.KINDS[f"on_{event}"].params)
        assert has_part == (event in M.PART_EVENTS)


def test_every_kind_has_a_rule_field():
    rest = {kind_name for kind_name, kind_spec in B.KINDS.items() if kind_spec.role != "event"}
    assert rest == set(B._APPLY) | set(B._CONDS) | set(B._EFFECTS)
    assert not set(B._APPLY) & B.REPEATS


def _sink(way):
    chain = [
        ("on_part_broken", {"part": 1}),
        ("host_state", {"mains": [1, 2]}),
        ("played_for", {"frames": 5}),
        ("distance", {"lo": 10, "hi": 20}),
        ("hunter_moving", {"way": way}),
        ("mode", {"mode": 3}),
        ("force", {}),
        ("cooldown", {"frames": 7}),
        ("limit", {"times": 2}),
    ]
    return B.compile(_chain(*(blk(kind, **params) for kind, params in chain)))[0]


def test_kinds_cover_the_rule():
    away, closer = _sink("away"), _sink("closer")
    assert (away.receding, away.closing, closer.receding, closer.closing) == (1, 0, 0, 1)
    base = Rule("")
    moved = {
        field.name
        for field in dataclasses.fields(Rule)
        if getattr(away, field.name) != getattr(base, field.name)
        or getattr(closer, field.name) != getattr(base, field.name)
    }
    ops = {"conds", "effects", "signal"}
    assert (
        moved == {field.name for field in dataclasses.fields(Rule)} - {"from_move", "label"} - ops
    )


def test_params_dont_shadow_a_field():
    fields = {field.name for field in dataclasses.fields(Block)}
    assert not {param.name for kind_spec in B.KINDS.values() for param in kind_spec.params} & fields


def test_kinds_have_titles_and_tips():
    for kind_spec in B.KINDS.values():
        assert kind_spec.title and kind_spec.tip, kind_spec.name
        assert all(param.title and param.tip for param in kind_spec.params), kind_spec.name
    assert B.KINDS["force"].params == ()


def test_defaults_fill_in():
    assert B.params(blk("distance")) == {"lo": 0.0}
    assert B.params(blk("distance", hi=9, lo=2)) == {"lo": 2, "hi": 9}


# summaries

WORDS = [
    ("on_noticed", {}, "sees the hunter"),
    ("on_combat_entered", {}, "enters combat"),
    ("on_combat_left", {}, "leaves combat"),
    ("on_flinch", {}, "any part"),
    ("on_flinch", {"part": 3}, "part 3"),
    ("on_part_broken", {"part": 0}, "head"),
    ("on_tail_cut", {}, "tail cut off"),
    ("on_enraged", {}, "becomes enraged"),
    ("on_calmed", {}, "calms down"),
    ("on_signal", {"name": "roar"}, "roar"),
    ("any_time", {}, "between moves"),
    ("idle", {}, "between moves"),
    ("host_state", {"mains": [1, 4]}, "states 1, 4"),
    ("played_for", {"frames": 15}, "15 frames or more"),
    ("played_for", {"frames": 1}, "1 frame or more"),
    ("distance", {"lo": 250.0, "hi": 1000.0}, "250 \u2013 1000"),
    ("distance", {"lo": 250.5}, "from 250.5"),
    ("distance", {}, "any distance"),
    ("hunter_moving", {"way": "away"}, "moving away"),
    ("cooldown", {"frames": 30}, "30 frames"),
    ("limit", {"times": 1}, "1 time"),
    ("limit", {"times": 3}, "3 times"),
    ("force", {}, "plays at once"),
    ("mode", {"mode": 3}, "mode 3"),
    ("monster_hp", {"lo": 30, "hi": 50}, "30 \u2013 50 %"),
    ("monster_hp", {"lo": 30}, "30 % or more"),
    ("monster_hp", {}, "any HP"),
    ("part_broken", {"part": 0}, "head broken"),
    ("part_broken", {"part": 0, "state": "not broken"}, "head not broken"),
    ("rage", {}, "enraged"),
    ("hunter_side", {"sides": ["front", "left"]}, "front, left"),
    ("chance", {"percent": 30}, "30 %"),
    ("counter_is", {"counter": "hits"}, "hits at least 1"),
    ("counter_is", {"counter": "hits", "test": "below", "value": 3}, "hits below 3"),
    ("flag_is", {"flag": "in_combat"}, "in_combat is set"),
    ("counter_add", {"counter": "hits"}, "hits +1"),
    ("counter_add", {"counter": "hits", "by": -3}, "hits -3"),
    ("counter_set", {"counter": "hits", "to": 0}, "hits to 0"),
    ("flag_set", {"flag": "in_combat", "state": "clear"}, "in_combat to clear"),
    ("enrage", {}, "starts the rage"),
    ("calm", {}, "ends the rage"),
]


def test_every_kind_words_its_own_summary():
    assert [
        kind_name for kind_name, kind_spec in B.KINDS.items() if kind_spec.summary is None
    ] == []
    assert {kind_name for kind_name, _, _ in WORDS} == set(B.KINDS)


@pytest.mark.parametrize(("kind", "values", "says"), WORDS)
def test_a_block_is_summed_up_in_words(kind, values, says):
    port_manifest = graph({}, extra="[parts.head]\nindex = 0\n")
    assert B.summary(port_manifest, blk(kind, **values)) == says


def test_a_kind_without_words_gets_the_generic_ones():
    bare = dataclasses.replace(B.KINDS["distance"], summary=None)
    assert B._generic(bare)({"lo": 2.0, "hi": 9}) == "nearest 2, farthest 9"
    assert B._generic(bare)({"lo": 0.0}) == "nearest 0"


def test_part_labels_name_the_part_first_then_number_the_rest():
    port_manifest = graph(
        {}, extra="[parts.head]\nindex = 0\n[parts.neck]\nindex = 0\n[parts.tail]\nindex = 5\n"
    )
    labels = B.part_labels(port_manifest)
    assert list(labels)[:2] == [0, 5] and labels[0] == "head" and labels[5] == "tail"
    assert labels[1] == "part 1" and set(labels) == set(B.PARTS)


# paths


# sources and triggers


def test_sources_are_the_roots_of_the_paths():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b2"]),
            "b2": blk("force", play=["m"]),
            "b3": blk("host_state", mains=[1], play=["n"]),
            "b4": blk("played_for", frames=5, play=["n"]),
            "b5": blk("force"),
        },
        {"m": MoveNode((0, 0), ["b4"])},
    )
    assert B.sources(port_manifest) == [("b1", None), ("b3", None), ("b4", "m")]
    assert {path.blocks[0] for path in B.paths(port_manifest)} == {
        block_id for block_id, _ in B.sources(port_manifest)
    }


def test_triggers_list_every_kind_and_group_the_zinogre_by_what_starts_it():
    port_manifest = M.load(PORTS / "zinogre.toml")
    triggers = B.triggers(port_manifest)
    events = [trigger.key for trigger in triggers if trigger.section == "event"]
    assert events == [
        *(
            kind_name
            for kind_name, kind_spec in B.KINDS.items()
            if kind_spec.role == "event" and not kind_spec.by
        ),
        "on_signal:roar",  # a signal is a trigger per name
    ]
    assert [trigger.key for trigger in triggers if trigger.section == "state"] == [
        kind_name for kind_name, kind_spec in B.KINDS.items() if kind_spec.role == "state"
    ]
    held = {trigger.key: trigger.ranks for trigger in triggers if trigger.ranks}
    assert held == {
        "on_combat_entered": (1,),
        "on_combat_left": (2,),
        "during:lunge": (3, 4),
        "on_noticed": (5,),
        "on_part_broken": (6, 7, 8, 9),
        "on_signal:roar": (10,),
    }
    assert [trigger.key for trigger in triggers if trigger.section == "move"] == ["during:lunge"]
    by_rank = sorted((rank, path) for trigger in triggers for rank, path in trigger.rules)
    assert [path for _, path in by_rank] == B.paths(port_manifest) and [
        rank for rank, _ in by_rank
    ] == list(range(1, 11))


def test_a_flinch_of_any_part_is_one_trigger():
    port_manifest = graph(
        {
            "b1": blk("on_flinch", 0, 0, part=1, play=["m"]),
            "b2": blk("on_flinch", 0, 100, play=["n"]),
        }
    )
    [flinch] = [trigger for trigger in B.triggers(port_manifest) if trigger.key == "on_flinch"]
    assert flinch.ranks == (1, 2) and [path.blocks for _, path in flinch.rules] == [
        ("b1",),
        ("b2",),
    ]


def test_a_move_with_a_while_playing_port_is_a_trigger_even_without_rules():
    port_manifest = graph({"b1": blk("played_for", frames=5)}, {"m": MoveNode((0, 0), ["b1"])})
    [trigger] = [trigger for trigger in B.triggers(port_manifest) if trigger.section == "move"]
    assert (trigger.key, trigger.name, trigger.rules) == ("during:m", "m", ())


def test_a_kind_with_by_has_a_trigger_per_value_in_use(monkeypatch):
    on_x = B.Kind(
        "on_x",
        "event",
        "On x",
        (B.Param("name", "choice", "Name", choices=("a", "b", "c")),),
        "an x",
        lambda kind_spec: kind_spec["name"],
        by="name",
    )
    monkeypatch.setitem(B.KINDS, "on_x", on_x)
    port_manifest = graph({})
    [none] = [trigger for trigger in B.triggers(port_manifest) if trigger.kind == "on_x"]
    assert (none.key, none.name, none.rules) == ("on_x", "", ())
    port_manifest = graph(
        {
            "b1": blk("on_x", 0, 0, name="c", play=["m"]),
            "b2": blk("on_x", 0, 100, name="a", play=["m"]),
            "b3": blk("on_x", 0, 200, name="c", play=["n"]),
        }
    )
    named = [
        (trigger.key, trigger.name, trigger.ranks)
        for trigger in B.triggers(port_manifest)
        if trigger.kind == "on_x"
    ]
    assert named == [("on_x:a", "a", (2,)), ("on_x:c", "c", (1, 3))]


def test_each_signal_is_a_trigger_of_its_own():
    port_manifest = graph(
        {
            "b1": blk("on_signal", 0, 0, name="roar", play=["m"]),
            "b2": blk("on_signal", 0, 100, name="calm", play=["n"]),
            "b3": blk("on_signal", 0, 200, name="roar", play=["n"]),
        }
    )
    named = [
        (trigger.key, trigger.name, trigger.ranks)
        for trigger in B.triggers(port_manifest)
        if trigger.kind == "on_signal"
    ]
    assert named == [("on_signal:calm", "calm", (2,)), ("on_signal:roar", "roar", (1, 3))]
    [bare] = [trigger for trigger in B.triggers(graph({})) if trigger.kind == "on_signal"]
    assert (bare.key, bare.name, bare.rules) == ("on_signal", "", ())


def test_a_shared_block_gives_each_path_to_its_own_trigger():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", 0, 0, nxt=["b3"]),
            "b2": blk("played_for", 0, 100, frames=5, nxt=["b3"]),
            "b3": blk("cooldown", 0, 200, frames=9, play=["n"]),
        },
        {"m": MoveNode((0, 0), ["b2"])},
    )
    held = {
        trigger.key: [path.blocks for _, path in trigger.rules]
        for trigger in B.triggers(port_manifest)
        if trigger.rules
    }
    assert held == {"on_noticed": [("b1", "b3")], "during:m": [("b2", "b3")]}


def test_a_chain_is_a_path():
    port_manifest = graph({"b1": blk("on_noticed", nxt=["b2"]), "b2": blk("force", play=["m"])})
    assert B.paths(port_manifest) == [B.Path(("b1", "b2"), "m", None)]
    assert B.compile(port_manifest) == [Rule("m", on="noticed", force=True)]


def test_fan_out_and_play_lists():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b2", "b3"]),
            "b2": blk("force", play=["m", "n"]),
            "b3": blk("limit", times=1, play=["o"]),
        }
    )
    assert len(B.paths(port_manifest)) == 3
    assert sorted(path.play for path in B.paths(port_manifest)) == ["m", "n", "o"]


def test_a_block_that_plays_and_feeds():
    port_manifest = graph(
        {"b1": blk("on_noticed", nxt=["b2"], play=["m"]), "b2": blk("force", play=["n"])}
    )
    assert [(path.blocks, path.play) for path in B.paths(port_manifest)] == [
        (("b1",), "m"),
        (("b1", "b2"), "n"),
    ]


def test_fan_in():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b3"]),
            "b2": blk("host_state", y=100, nxt=["b3"], mains=[1]),
            "b3": blk("cooldown", x=200, frames=9, play=["m"]),
        }
    )
    assert [path.blocks for path in B.paths(port_manifest)] == [("b1", "b3"), ("b2", "b3")]


def test_diamond():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b2", "b3"]),
            "b2": blk("force", x=100, y=0, nxt=["b4"]),
            "b3": blk("limit", x=100, y=100, times=1, nxt=["b4"]),
            "b4": blk("cooldown", x=200, frames=9, play=["m"]),
        }
    )
    assert [path.blocks for path in B.paths(port_manifest)] == [
        ("b1", "b2", "b4"),
        ("b1", "b3", "b4"),
    ]


def test_during_feeds_a_chain():
    port_manifest = graph(
        {"b1": blk("played_for", frames=20, play=["n"])},
        {"m": MoveNode((0, 0), ["b1"])},
    )
    assert B.paths(port_manifest) == [B.Path(("b1",), "n", "m")]
    assert B.compile(port_manifest) == [Rule("n", from_move="m", min_frames=20)]


def test_one_block_in_two_moves():
    port_manifest = graph(
        {"b1": blk("on_noticed", play=["o"])},
        {"m": MoveNode((0, 0), ["b1"]), "n": MoveNode((0, 100), ["b1"])},
    )
    assert [(path.during, path.play) for path in B.paths(port_manifest)] == [("m", "o"), ("n", "o")]
    assert [rule.from_move for rule in B.compile(port_manifest)] == ["m", "n"]
    assert B.loose(port_manifest) == []


def test_a_fed_event_is_not_a_source():
    port_manifest = graph(
        {"b1": blk("host_state", mains=[1], nxt=["b2"]), "b2": blk("on_noticed", play=["m"])}
    )
    assert [path.blocks for path in B.paths(port_manifest)] == [("b1", "b2")]


def test_labels_join():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b2", "b3"], label="a"),
            "b2": blk("force", play=["m"], label="b"),
            "b3": blk("limit", times=2, play=["m"]),
        }
    )
    assert [rule.label for rule in B.compile(port_manifest)] == ["a; b", "a"]


# priority


def test_higher_on_the_canvas_first():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", y=200, play=["m"]),
            "b2": blk("on_combat_left", y=0, play=["n"]),
            "b3": blk("on_tail_cut", y=100, play=["o"]),
        }
    )
    assert plays(port_manifest) == ["n", "o", "m"]
    port_manifest.behaviour.blocks["b1"].at = (0, -5)
    assert plays(port_manifest) == ["m", "n", "o"]


def test_left_wins_a_row():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", x=300, play=["m"]),
            "b2": blk("on_combat_entered", x=100, play=["n"]),
        }
    )
    assert plays(port_manifest) == ["n", "m"]


def test_later_blocks_and_moves_break_ties():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", nxt=["b2", "b3"]),
            "b2": blk("force", y=50, play=["m"]),
            "b3": blk("limit", y=10, times=1, play=["n"]),
            "b4": blk("on_combat_left", x=500, play=["m", "n"]),
        },
        {"n": MoveNode((0, 0)), "m": MoveNode((0, 100))},
    )
    assert [(path.blocks, path.play) for path in B.paths(port_manifest)] == [
        (("b1", "b3"), "n"),
        (("b1", "b2"), "m"),
        (("b4",), "n"),
        (("b4",), "m"),
    ]
    port_manifest.behaviour.moves["m"].at = (0, -1)
    assert [path.play for path in B.paths(port_manifest)][2:] == ["m", "n"]


# loose


def test_loose_is_a_finding_not_an_error():
    port_manifest = graph(
        {
            "b1": blk("played_for", frames=3, nxt=["b2"]),
            "b2": blk("cooldown", frames=3, play=["m"]),
            "b3": blk("on_noticed"),
            "b4": blk("on_combat_left", play=["n"]),
        }
    )
    assert B.loose(port_manifest) == ["b1", "b2", "b3"]
    assert plays(port_manifest) == ["n"]
    back = M.loads(M.dumps(port_manifest))
    assert back == port_manifest and B.loose(back) == ["b1", "b2", "b3"]


# path errors


def test_a_path_with_a_kind_twice():
    port_manifest = graph({"b1": blk("on_noticed", nxt=["b2"]), "b2": blk("force", nxt=["b3"])})
    port_manifest.behaviour.blocks["b3"] = blk("force", play=["m"])
    with pytest.raises(ManifestError, match="b1 > b2 > b3 plays m: has two 'Right away' blocks"):
        B.compile(port_manifest)


def test_a_path_with_two_events():
    port_manifest = graph({"b1": blk("on_noticed", nxt=["b2"]), "b2": blk("on_flinch", play=["o"])})
    with pytest.raises(ManifestError, match="more than one event"):
        B.compile(port_manifest)


def _chain(*blocks, play="m", moves=None):
    """The blocks wired in a line, the last playing `play` (None: it plays nothing)."""
    ids = [f"b{index}" for index in range(1, len(blocks) + 1)]
    for here, there in zip(ids, ids[1:], strict=False):
        blocks[ids.index(here)].next.append(there)
    if play is not None:
        blocks[-1].play.append(play)
    return graph(dict(zip(ids, blocks, strict=True)), moves)


@pytest.mark.parametrize(
    ("port_manifest", "why"),
    [
        (_chain(blk("on_noticed"), blk("distance", lo=5, hi=5)), "dist needs 0 <= lo < hi"),
        (_chain(blk("on_noticed"), blk("distance", lo=9, hi=5)), "dist needs 0 <= lo < hi"),
        (_chain(blk("on_noticed"), blk("distance", lo=0, hi=0)), "dist needs 0 <= lo < hi"),
        (_chain(blk("on_noticed"), blk("mode", mode=1), play="o"), "mode is a pair's"),
        (_chain(blk("on_flinch"), play="m"), "on = flinch plays an own move"),
        (
            _chain(blk("played_for", frames=1), play="m", moves={"m": MoveNode((0, 0), ["b1"])}),
            "from and play are the same move",
        ),
    ],
)
def test_path_errors(port_manifest, why):
    M.check(port_manifest)  # the graph loads; its paths do not compile
    with pytest.raises(ManifestError, match=why):
        B.compile(port_manifest)


def test_refused_names_each_block_of_a_bad_path():
    port_manifest = graph({"b1": blk("on_noticed", nxt=["b2"]), "b2": blk("force", nxt=["b3"])})
    port_manifest.behaviour.blocks["b3"] = blk("force", play=["m"])
    port_manifest.behaviour.blocks["b4"] = blk("on_flinch", play=["o"])
    why = {block_id: "has two 'Right away' blocks" for block_id in ("b1", "b2", "b3")}
    assert B.refused(port_manifest) == why
    with pytest.raises(ManifestError, match=why["b1"]):
        B.compile(port_manifest)
    assert B.refused(graph({"b1": blk("on_noticed", play=["m"])})) == {}


def test_a_block_keeps_the_first_reason():
    port_manifest = graph({"b1": blk("on_noticed", nxt=["b2", "b3"], play=["m"])})
    port_manifest.behaviour.blocks["b2"] = blk("distance", lo=5, hi=5, play=["m"])
    port_manifest.behaviour.blocks["b3"] = blk("mode", mode=1, play=["o"])
    assert B.refused(port_manifest) == {
        "b1": "dist needs 0 <= lo < hi",
        "b2": "dist needs 0 <= lo < hi",
        "b3": "mode is a pair's: an own move enters its carrier",
    }


def test_the_seam_holds_so_many_paths():
    blocks = {f"b{index}": blk("on_noticed", y=index, play=["m"]) for index in range(M.SEAM_RULES)}
    assert len(B.compile(graph(blocks))) == M.SEAM_RULES
    blocks["more"] = blk("on_flinch", play=["o"])
    with pytest.raises(ManifestError, match=f"{M.SEAM_RULES + 1} paths, the seam holds"):
        B.compile(graph(blocks))


# editing


def test_new_id_is_the_lowest_free():
    behaviour = B.Behaviour()
    assert B.new_id(behaviour) == "b1"
    behaviour.blocks |= {"b1": blk("force"), "b3": blk("force")}
    assert B.new_id(behaviour) == "b2"
    del behaviour.blocks["b1"]
    assert B.new_id(behaviour) == "b1"


def _wired():
    return graph(
        {"b1": blk("on_noticed", play=["m", "o"]), "b2": blk("force", play=["n"])},
        {"m": MoveNode((0, 0), ["b2"]), "o": MoveNode((0, 9))},
    )


def test_uses():
    port_manifest = _wired()
    assert B.uses(port_manifest, "m") == ["block b1 plays it", "while m plays"]
    assert B.uses(port_manifest, "n") == ["block b2 plays it"]
    assert B.uses(port_manifest, "o") == ["block b1 plays it"]
    assert B.uses(graph({}), "m") == []


def test_rename_move():
    port_manifest = _wired()
    B.rename_move(port_manifest, "m", "k")
    assert port_manifest.behaviour.blocks["b1"].play == ["k", "o"]
    assert list(port_manifest.behaviour.moves) == ["k", "o"] and port_manifest.behaviour.moves[
        "k"
    ].during == ["b2"]
    with pytest.raises(ManifestError, match="already exists"):
        B.rename_move(port_manifest, "k", "o")


def test_drop_move():
    port_manifest = _wired()
    B.drop_move(port_manifest, "m")
    assert port_manifest.behaviour.blocks["b1"].play == ["o"] and list(
        port_manifest.behaviour.moves
    ) == ["o"]
    assert B.uses(port_manifest, "m") == []


# conditions and effects

CONDS = [
    ("monster_hp", {"lo": 20}, [("hp_at_least", 0, 20)]),
    ("monster_hp", {"hi": 30}, [("hp_below", 0, 30)]),
    ("monster_hp", {"lo": 20, "hi": 30}, [("hp_at_least", 0, 20), ("hp_below", 0, 30)]),
    ("monster_hp", {}, []),
    ("part_broken", {"part": 4}, [("broken", 4, 0)]),
    ("part_broken", {"part": 4, "state": "not broken"}, [("not_broken", 4, 0)]),
    ("rage", {}, [("enraged", 0, 0)]),
    ("rage", {"state": "calm"}, [("calm", 0, 0)]),
    ("hunter_side", {"sides": ["front"]}, [("side", 1, 0)]),
    ("hunter_side", {"sides": ["behind", "left", "left"]}, [("side", 10, 0)]),
    ("hunter_side", {"sides": list(B.SIDES)}, [("side", 15, 0)]),
    ("chance", {"percent": 25}, [("chance", 0, 25)]),
    ("counter_is", {"counter": "n"}, [("var_at_least", 0, 1)]),
    ("counter_is", {"counter": "n", "test": "below", "value": -3}, [("var_below", 0, -3)]),
    ("counter_is", {"counter": "n", "test": "exactly", "value": 2}, [("var_equal", 0, 2)]),
    ("flag_is", {"flag": "n"}, [("var_at_least", 0, 1)]),
    ("flag_is", {"flag": "n", "state": "clear"}, [("var_below", 0, 1)]),
]
EFFECTS = [
    ("counter_add", {"counter": "n"}, [("var_add", 0, 1)]),
    ("counter_add", {"counter": "n", "by": -2}, [("var_add", 0, -2)]),
    ("counter_set", {"counter": "n"}, [("var_set", 0, 0)]),
    ("counter_set", {"counter": "n", "to": 7}, [("var_set", 0, 7)]),
    ("flag_set", {"flag": "n"}, [("var_set", 0, 1)]),
    ("flag_set", {"flag": "n", "state": "clear"}, [("var_set", 0, 0)]),
    ("enrage", {}, [("enrage", 0, 0)]),
    ("calm", {}, [("calm", 0, 0)]),
]


@pytest.mark.parametrize(("kind", "params", "ops"), CONDS)
def test_a_condition_compiles(kind, params, ops):
    rule = B.compile(_chain(blk("on_noticed"), blk(kind, **params)))[0]
    assert (rule.conds, rule.effects, rule.signal) == (ops, [], None)


@pytest.mark.parametrize(("kind", "params", "ops"), EFFECTS)
def test_an_effect_compiles(kind, params, ops):
    rule = B.compile(_chain(blk("on_noticed"), blk(kind, **params)))[0]
    assert (rule.conds, rule.effects, rule.play) == ([], ops, "m")


def test_every_op_of_the_contract_is_made():
    assert {opcode for _, _, ops in CONDS for opcode, _, _ in ops} == set(addresses.EM_COND.names)
    assert {opcode for _, _, ops in EFFECTS for opcode, _, _ in ops} == set(
        addresses.EM_EFFECT.names
    )


def test_idle_and_any_time_are_main_states():
    assert B.compile(_chain(blk("idle")))[0].from_main == [B.IDLE_MAIN] == [0]
    assert B.compile(_chain(blk("any_time")))[0].from_main == list(B.MAIN_STATES)


def test_idle_and_any_time_say_they_wait_for_own_moves():
    for kind_name in ("any_time", "idle"):
        assert (
            B.KINDS[kind_name].summary({}) == "between moves"
            and "no own move plays" in B.KINDS[kind_name].tip
        )


def test_one_state_block_a_path():
    port_manifest = _chain(blk("idle"), blk("host_state", mains=[1]))
    with pytest.raises(ManifestError, match="b1 > b2 plays m: has more than one state block"):
        B.compile(port_manifest)
    with pytest.raises(ManifestError, match="has two 'Idle' blocks"):
        B.compile(_chain(blk("idle"), blk("idle")))


def _repeat(count, kind, **params):
    return _chain(blk("on_noticed"), *[blk(kind, **params) for _ in range(count)])


def test_conditions_and_effects_repeat_within_the_caps():
    rule = B.compile(_repeat(B.SEAM_CONDS, "chance", percent=50))[0]
    assert len(rule.conds) == B.SEAM_CONDS == addresses.EM_RULE.CONDS.count
    rule = B.compile(_repeat(B.SEAM_EFFECTS, "counter_add", counter="n"))[0]
    assert len(rule.effects) == B.SEAM_EFFECTS == addresses.EM_RULE.EFFECTS.count


def test_the_caps_are_refused():
    count = B.SEAM_CONDS + 1
    with pytest.raises(ManifestError, match=f"{count} conditions, a rule holds {B.SEAM_CONDS}"):
        B.compile(_repeat(count, "chance", percent=50))
    count = B.SEAM_EFFECTS + 1
    with pytest.raises(ManifestError, match=f"{count} effects, a rule holds {B.SEAM_EFFECTS}"):
        B.compile(_repeat(count, "counter_add", counter="n"))


def test_the_caps_count_ops_not_blocks():
    three = _chain(blk("on_noticed"), blk("monster_hp", lo=5, hi=9), blk("chance", percent=5))
    assert len(B.compile(three)[0].conds) == 3
    blocks = [blk("monster_hp", lo=5, hi=9)]
    blocks += [blk("chance", percent=5) for _ in range(B.SEAM_CONDS - 1)]
    with pytest.raises(ManifestError, match=f"{B.SEAM_CONDS + 1} conditions"):
        B.compile(_chain(blk("on_noticed"), *blocks))


def test_the_rule_fields_stay_once_a_path():
    port_manifest = _chain(
        blk("on_noticed"), blk("played_for", frames=1), blk("played_for", frames=2)
    )
    with pytest.raises(ManifestError, match="has two 'Played for at least' blocks"):
        B.compile(port_manifest)


@pytest.mark.parametrize(("low", "high"), [(30, 30), (40, 30), (0, 0)])
def test_monster_hp_needs_lo_under_hi(low, high):
    port_manifest = _chain(blk("on_noticed"), blk("monster_hp", lo=low, hi=high))
    M.check(port_manifest)
    with pytest.raises(ManifestError, match="b1 > b2 plays m: hp needs lo < hi"):
        B.compile(port_manifest)
    assert B.refused(port_manifest) == {"b1": "hp needs lo < hi", "b2": "hp needs lo < hi"}


@pytest.mark.parametrize(
    ("kind", "params", "why"),
    [
        ("counter_add", {"counter": "Bad"}, "is not a name"),
        ("counter_add", {"counter": "1up"}, "is not a name"),
        ("counter_add", {"counter": "a b"}, "is not a name"),
        ("counter_add", {"counter": ""}, "is not a name"),
        ("counter_add", {"counter": 3}, "is not a name"),
        ("counter_add", {}, "counter: missing"),
        ("flag_is", {"flag": "no-way"}, "is not a name"),
        ("on_signal", {"name": "Roar!"}, "is not a name"),
        ("on_signal", {}, "name: missing"),
        ("hunter_side", {"sides": []}, "is not a list of sides"),
        ("hunter_side", {"sides": ["up"]}, "is not a list of sides"),
        ("hunter_side", {"sides": "front"}, "is not a list of sides"),
        ("hunter_side", {}, "sides: missing"),
        ("chance", {"percent": 0}, "0 is under 1"),
        ("chance", {"percent": 101}, "101 is over 100"),
        ("monster_hp", {"lo": 101}, "101 is over 100"),
        ("monster_hp", {"hi": -1}, "-1 is under 0"),
        ("part_broken", {"part": 99}, "is not a part"),
        ("part_broken", {"part": 1, "state": "maybe"}, "expected one of"),
        ("counter_is", {"counter": "n", "value": 40000}, "40000 is over 32767"),
        ("counter_is", {"counter": "n", "test": "above"}, "expected one of"),
        ("counter_add", {"counter": "n", "by": 1.5}, "expected an integer"),
    ],
)
def test_bad_params(kind, params, why):
    with pytest.raises(ManifestError, match=why):
        M.check(graph({"b1": blk(kind, **params)}))


# no-play paths


def test_a_path_ending_at_an_effect_plays_nothing():
    port_manifest = _chain(blk("on_flinch"), blk("counter_add", counter="n"), play=None)
    assert B.paths(port_manifest) == [B.Path(("b1", "b2"), None, None)]
    assert B.compile(port_manifest) == [Rule(None, on="flinch", effects=[("var_add", 0, 1)])]
    assert B.loose(port_manifest) == [] and B.refused(port_manifest) == {}


def test_an_effect_that_plays_or_feeds_ends_no_path_of_its_own():
    port_manifest = _chain(blk("idle"), blk("counter_set", counter="n"))
    assert [path.play for path in B.paths(port_manifest)] == ["m"]
    port_manifest = _chain(
        blk("idle"), blk("counter_set", counter="n"), blk("chance", percent=9), play=None
    )
    assert B.paths(port_manifest) == [] and B.loose(port_manifest) == ["b1", "b2", "b3"]
    port_manifest.behaviour.blocks["b3"] = blk("counter_add", counter="n")
    port_manifest.behaviour.blocks["b2"].next = ["b3"]
    assert [path.blocks for path in B.paths(port_manifest)] == [("b1", "b2", "b3")]
    assert B.compile(port_manifest)[0].effects == [("var_set", 0, 0), ("var_add", 0, 1)]


def test_a_block_that_plays_and_ends_a_no_play_path_makes_both():
    port_manifest = graph(
        {
            "b1": blk("on_flinch", nxt=["b2", "b3"]),
            "b2": blk("counter_add", x=1, counter="n", play=["m"]),
            "b3": blk("counter_add", x=2, counter="n"),
        }
    )
    assert [(path.blocks, path.play) for path in B.paths(port_manifest)] == [
        (("b1", "b3"), None),
        (("b1", "b2"), "m"),
    ]


def test_a_non_effect_end_without_a_move_is_loose():
    port_manifest = _chain(blk("on_flinch"), blk("force"), play=None)
    assert B.paths(port_manifest) == [] and B.loose(port_manifest) == ["b1", "b2"]


def test_a_move_can_feed_a_no_play_path():
    port_manifest = graph({"b1": blk("flag_set", flag="seen")}, {"m": MoveNode((0, 0), ["b1"])})
    assert B.paths(port_manifest) == [B.Path(("b1",), None, "m")]
    assert B.compile(port_manifest) == [Rule(None, from_move="m", effects=[("var_set", 0, 1)])]


def test_a_no_play_path_waits_and_counts_like_any():
    port_manifest = _chain(
        blk("on_flinch"),
        blk("cooldown", frames=30),
        blk("limit", times=2),
        blk("counter_add", counter="n"),
        play=None,
    )
    assert [(rule.play, rule.cooldown, rule.count) for rule in B.compile(port_manifest)] == [
        (None, 30, 2)
    ]


def test_a_no_play_path_refuses_force_and_mode():
    for extra in (blk("force"), blk("mode", mode=1)):
        port_manifest = _chain(blk("on_flinch"), extra, blk("counter_add", counter="n"), play=None)
        M.check(port_manifest)
        with pytest.raises(ManifestError, match="plays nothing: force and mode go with a move"):
            B.compile(port_manifest)
        assert set(B.refused(port_manifest)) == {"b1", "b2", "b3"}


def test_a_rule_that_plays_nothing_needs_an_effect():
    port_manifest = _chain(blk("on_flinch"), blk("chance", percent=5), play=None)
    with pytest.raises(ManifestError, match="plays nothing and has no effect block"):
        B._rule(port_manifest, B.Path(("b1", "b2"), None, None))


def test_no_play_paths_come_first_whatever_the_canvas():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", y=0, play=["m"]),
            "b2": blk("on_flinch", y=500, nxt=["b3"]),
            "b3": blk("counter_add", x=300, y=500, counter="n"),
            "b4": blk("on_tail_cut", y=-50, nxt=["b5"]),
            "b5": blk("flag_set", x=300, y=-50, flag="f"),
            "b6": blk("on_combat_left", y=900, play=["n"]),
        }
    )
    assert [(path.blocks, path.play) for path in B.paths(port_manifest)] == [
        (("b4", "b5"), None),
        (("b2", "b3"), None),
        (("b1",), "m"),
        (("b6",), "n"),
    ]
    assert [rule.play for rule in B.compile(port_manifest)] == [None, None, "m", "n"]


def test_no_play_paths_sort_with_the_rest():
    port_manifest = graph(
        {
            "b1": blk("on_noticed", y=100, play=["m"]),
            "b2": blk("on_flinch", y=0, nxt=["b3"]),
            "b3": blk("counter_add", x=300, y=0, counter="n"),
            "b4": blk("on_tail_cut", y=200, play=["n"]),
        }
    )
    assert plays(port_manifest) == [None, "m", "n"]


# the board


def test_vars_and_signals_number_by_sorted_name():
    port_manifest = graph(
        {
            "b1": blk("on_signal", y=0, name="roar", play=["m"]),
            "b2": blk("on_signal", y=50, name="alarm", play=["n"]),
            "b3": blk("counter_is", y=100, counter="zeta", nxt=["b4"]),
            "b4": blk("counter_add", x=300, y=100, counter="alpha"),
            "b5": blk("flag_set", y=500, flag="mid"),
        }
    )
    assert B.signals(port_manifest) == {"alarm": 0, "roar": 1}
    assert B.vars(port_manifest) == {"alpha": 0, "mid": 1, "zeta": 2}, "a loose block's name counts"
    assert [rule.signal for rule in B.compile(port_manifest)] == [1, 0]
    assert B.vars(graph({})) == B.signals(graph({})) == {}


def test_names_are_every_value_of_the_type_sorted(monkeypatch):
    kind = B.Kind("t_boss", "effect", "Boss", (B.Param("flag", "var", "Flag", "boss"),))
    monkeypatch.setitem(B.KINDS, "t_boss", kind)
    port_manifest = graph(
        {
            "b1": blk("counter_add", counter="hits"),
            "b2": blk("flag_set", flag="armor"),
            "b3": blk("counter_is", counter="hits"),
            "b4": blk("t_boss"),
            "b5": blk("on_signal", name="rage"),
            "b6": blk("hunter_side", sides=["front"]),
            "b7": blk("no_such_kind", name="x"),
        }
    )
    assert B.names(port_manifest, "var") == ["armor", "boss", "hits"], "a default counts"
    assert B.names(port_manifest, "signal") == ["rage"]
    assert (
        B.names(port_manifest, "sides")
        == B.names(port_manifest, "int")
        == B.names(graph({}), "var")
        == []
    )
    assert B.vars(port_manifest) == {"armor": 0, "boss": 1, "hits": 2} and B.signals(
        port_manifest
    ) == {"rage": 0}


def test_a_name_is_one_index_everywhere():
    port_manifest = _chain(
        blk("on_flinch"),
        blk("counter_is", counter="b", test="below", value=3),
        blk("counter_add", counter="a"),
        blk("counter_set", counter="b", to=1),
        play=None,
    )
    rule = B.compile(port_manifest)[0]
    assert B.vars(port_manifest) == {"a": 0, "b": 1}
    assert (rule.conds, rule.effects) == (
        [("var_below", 1, 3)],
        [("var_add", 0, 1), ("var_set", 1, 1)],
    )


def test_a_signal_rule():
    port_manifest = _chain(blk("on_signal", name="roar"))
    assert B.compile(port_manifest) == [Rule("m", signal=0)]
    with pytest.raises(ManifestError, match="more than one event block"):
        B.compile(_chain(blk("on_signal", name="roar"), blk("on_flinch")))


def test_the_board_holds_so_many():
    def many(count, kind, key, play=None):
        blocks = {}
        for index in range(count):
            blocks[f"e{index}"] = blk("on_flinch", y=index, nxt=[f"c{index}"])
            blocks[f"c{index}"] = blk(
                kind, x=300, y=index, **{key: f"v{index}"}, play=[play] if play else []
            )
        return graph(blocks)

    assert len(B.vars(many(B.BOARD_VARS, "counter_add", "counter"))) == B.BOARD_VARS == 16
    B.compile(many(B.BOARD_VARS, "counter_add", "counter"))
    count = B.BOARD_VARS + 1
    with pytest.raises(ManifestError, match=f"{count} counters and flags, the board holds 16"):
        B.compile(many(count, "flag_set", "flag"))
    sigs = {
        f"s{index}": blk("on_signal", y=index, name=f"s{index}", play=["m"])
        for index in range(B.BOARD_SIGNALS)
    }
    B.compile(graph(sigs))
    sigs["more"] = blk("on_signal", y=99, name="more", play=["m"])
    with pytest.raises(ManifestError, match=f"{B.BOARD_SIGNALS + 1} signals, the board holds 16"):
        B.compile(graph(sigs))


def test_the_new_blocks_survive_a_round_trip():
    port_manifest = graph(
        {
            "b1": blk("on_signal", name="roar", nxt=["b2"]),
            "b2": blk("hunter_side", x=300, sides=["left", "behind"], nxt=["b3"]),
            "b3": blk("counter_is", x=600, counter="n", test="exactly", value=-4, nxt=["b4"]),
            "b4": blk("counter_add", x=900, counter="n", by=2, play=["m"]),
        }
    )
    back = M.loads(M.dumps(port_manifest))
    assert back == port_manifest and B.compile(back) == B.compile(port_manifest)


# schema 1

SCHEMA_1_RULES = (
    """
schema = 1
"""
    + BASE
    + """
[[rule]]
from_main = [1, 0]
min_frames = 30
dist = [100, 700]
closing = true
mode = 2
cooldown = 90
count = 3
play = "m"
label = "close in"

[[rule]]
from = "o"
dist = [0, 500]
play = "n"

[[rule]]
from = "o"
count = 1
play = "m"

[[rule]]
on = "flinch"
part = 2
force = true
play = "o"
label = "flinch"

[[rule]]
from = "m"
on = "noticed"
dist = [50, 1.0e9]
receding = true
play = "n"
"""
)
V1_RULES = [
    Rule(
        "m",
        from_main=[1, 0],
        min_frames=30,
        dist=(100.0, 700.0),
        closing=True,
        mode=2,
        cooldown=90,
        count=3,
        label="close in",
    ),
    Rule("n", from_move="o", dist=(0.0, 500.0)),
    Rule("m", from_move="o", count=1),
    Rule("o", on="flinch", part=2, force=True, label="flinch"),
    Rule("n", on="noticed", from_move="m", dist=(50.0, B.UNLIMITED_DIST), receding=True),
]


def test_v1_keeps_the_rules_in_order():
    port_manifest = M.loads(SCHEMA_1_RULES)
    assert B.compile(port_manifest) == V1_RULES
    assert B.loose(port_manifest) == []
    back = M.dumps(port_manifest)
    assert back.startswith("schema = 2\n") and "[[rule]]" not in back
    assert B.compile(M.loads(back)) == V1_RULES


def test_migrate_lays_a_chain_a_row():
    port_manifest = M.loads(SCHEMA_1_RULES)
    behaviour = port_manifest.behaviour
    first = [blk_.at for blk_ in behaviour.blocks.values() if blk_.at[0] == B.LEFT]
    assert first == [(B.LEFT, index * B.ROW) for index in range(5)]
    assert [x.kind for x in list(behaviour.blocks.values())[:6]] == [
        "host_state",
        "played_for",
        "distance",
        "hunter_moving",
        "mode",
        "cooldown",
    ]
    assert behaviour.blocks["b1"].label == "close in" and behaviour.blocks["b2"].label == ""
    assert behaviour.moves["o"].during == ["b8", "b9"] and behaviour.moves["o"].at[0] == 0
    assert behaviour.moves["n"].at[0] == B.LEFT + 7 * B.COLUMN


def test_migrate_grid_clears_the_nodes():
    """The studio draws a block up to 241 by 174 and a move 355 by 77."""
    assert B.COLUMN > 241 and B.ROW > 174 and B.LEFT > 355


def test_migrate_order_is_the_old_order_at_the_seam():
    rules = [{"play": "m", "on": "noticed", "cooldown": index + 1} for index in range(M.SEAM_RULES)]
    got = [rule.cooldown for rule in B.compile(_graph_of(rules))]
    assert got == list(range(1, M.SEAM_RULES + 1))


def _graph_of(rules):
    port_manifest = M.loads(BASE)
    port_manifest.behaviour = B.migrate(rules)
    return port_manifest


@pytest.mark.parametrize(
    ("rules", "why"),
    [
        (
            [{"play": "m", "on": "noticed"}, {"play": "n", "from": "m"}],
            r"rule\[1\]: from 'm' alone",
        ),
        ([{"play": "m"}], r"rule\[0\]: needs from, from_main or on"),
        ([{"play": "m", "on": "noticed", "typo": 1}], r"rule\[0\]: unknown key\(s\) typo"),
        ([{"on": "noticed"}], r"rule\[0\]: play: missing"),
    ],
)
def test_migrate_refuses_what_it_cannot_carry(rules, why):
    with pytest.raises(ManifestError, match=why):
        B.migrate(rules)


def test_migrate_has_no_conds_effects_or_signal():
    for key, value in (("conds", [["chance", 0, 5]]), ("effects", []), ("signal", 0)):
        rule = {"play": "m", "on": "noticed", key: value}
        with pytest.raises(ManifestError, match=rf"rule\[0\]: unknown key\(s\) {key}"):
            B.migrate([rule])


def test_migrate_nothing():
    assert B.migrate([]) == B.Behaviour()


# the ports


ZINOGRE = [  # the paths that play nothing, then the rest
    Rule(
        None,
        on="combat_entered",
        effects=[("var_set", 0, 1)],
        label="combat start -> set in_combat",
    ),
    Rule(
        None, on="combat_left", effects=[("var_set", 0, 0)], label="combat end -> clear in_combat"
    ),
    Rule(
        "lunge_stop",
        from_move="lunge",
        min_frames=15,
        dist=(250.0, 1000.0),
        receding=True,
        cooldown=30,
        label="just past you -> skid",
    ),
    Rule("lunge_stop", from_move="lunge", min_frames=75, cooldown=30, label="run budget by time"),
    Rule(
        "notice_howl",
        on="noticed",
        force=True,
        label="the notice: his howl at once, forced, so it does not wait for combat",
    ),
    Rule("flinch_head", on="part_broken", part=0, label="horns break -> head flinch"),
    Rule("topple_left", on="part_broken", part=4, label="left foreleg breaks -> topple left"),
    Rule("topple_right", on="part_broken", part=6, label="right foreleg breaks -> topple right"),
    Rule("break_howl", on="part_broken", label="a part breaks"),
    Rule("notice_howl", signal=0, label="a mod's roar -> howl"),
]


def test_zinogre_compiles_to_its_rules():
    """What stays of the hand-built rules: the brain picks the rest."""
    port_manifest = M.load(PORTS / "zinogre.toml")
    assert B.compile(port_manifest) == ZINOGRE
    assert B.loose(port_manifest) == [] and B.refused(port_manifest) == {}
    assert B.vars(port_manifest) == {"in_combat": 0} and B.signals(port_manifest) == {"roar": 0}
    skids = [rule for rule in ZINOGRE if rule.from_move and rule.play]
    assert len(skids) == 2
    assert all(not rule.conds and not rule.effects and rule.signal is None for rule in skids)
    assert len(ZINOGRE) <= B.SEAM_RULES
    assert not [rule for rule in ZINOGRE if rule.from_main == [0]], (
        "nothing picks from idle but the brain"
    )
    quiet = [index for index, rule in enumerate(ZINOGRE) if rule.play is None]
    assert quiet == [0, 1], "the rules that play nothing run first"


def test_zinogre_topples_end_in_the_stamp():
    port_manifest = M.load(PORTS / "zinogre.toml")
    for side in ("left", "right"):
        steps = sequence.chain(port_manifest, f"topple_{side}")
        assert steps == [f"topple_{side}", f"topple_{side}_2", f"topple_{side}_3", "stamp"]
        assert all(
            port_manifest.moves[name].own and not port_manifest.moves[name].steer.walls
            for name in steps[:-1]
        )
        assert (
            port_manifest.moves[steps[1]].length == 78
            and port_manifest.moves[steps[1]].carrier is None
        )
    assert sum(move.own for move in port_manifest.moves.values()) <= M.OWN_MOVES


def test_zinogre_cuts_its_tail_below_half():
    port_manifest = M.load(PORTS / "zinogre.toml")
    assert [name for name, part in port_manifest.parts.items() if part.sever_below] == ["tail"]
    assert port_manifest.parts["tail"].severable and port_manifest.parts["tail"].sever_below == 50
    assert port_manifest.behaviour.natural_rage


def test_enrage_and_calm_play_nothing_alone():
    port_manifest = _chain(blk("on_combat_entered"), blk("enrage"), play=None)
    assert B.compile(port_manifest) == [Rule(None, on="combat_entered", effects=[("enrage", 0, 0)])]
    assert B.KINDS["enrage"].role == B.KINDS["calm"].role == "effect"
    assert not B.KINDS["enrage"].params and not B.KINDS["calm"].params
    with pytest.raises(ManifestError, match="unknown param"):
        M.check(graph({"b1": blk("calm", by=1)}))


def test_natural_rage_is_on_unless_the_graph_says():
    port_manifest = graph({})
    assert port_manifest.behaviour.natural_rage and "natural_rage" not in M.dumps(port_manifest)
    port_manifest.behaviour.natural_rage = False
    assert "[behaviour]\nnatural_rage = false" in M.dumps(port_manifest)
    assert M.loads(M.dumps(port_manifest)).behaviour.natural_rage is False


def test_brute_has_no_rules():
    assert B.compile(M.load(PORTS / "brute_tigrex.toml")) == []
