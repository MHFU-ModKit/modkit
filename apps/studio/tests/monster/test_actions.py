# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path
from typing import Any

import pytest
from mhfu.em.intel import SpeciesIntel
from mhfu.structs import Screen
from mhfu_port import manifest
from mhfu_port.manifest import Claim, Manifest, Move
from mhfu_port.testing import table_text
from mhfu_sim.world import World
from mhfu_studio.monster import actions, clips
from mhfu_studio.monster.document import PortDocument

#: slot 1 the original's own clip, 2 an idle copy
COV = clips.Coverage(
    {
        1: clips.SlotCoverage(1, clips.CARRIED, 10, True),
        2: clips.SlotCoverage(2, clips.FILLER, 6, False),
    },
    has_source=True,
)


@pytest.fixture
def intel(intel75: SpeciesIntel, make_pair: Any) -> SpeciesIntel:
    """The synthetic em75 and three more: one an idle copy plays, one whose anim is picked
    live, one the census saw never entered."""
    more = [
        make_pair(2, 9, a1=[2], prev=[[0, 3]]),
        make_pair(4, 1, a1=[], a1_computed=True, prev=[[0, 3]]),
        make_pair(4, 2, a1=[1], prev=[[0, 3]], measured={"entered": 0}),
    ]
    return SpeciesIntel(intel75.doc | {"pairs": [*intel75.doc["pairs"], *more]})


def rows(port_manifest: Manifest, intel: SpeciesIntel) -> list[actions.ActionRow]:
    return actions.rows(port_manifest, intel, COV, intel.attacks, 75)


def test_rows(intel: SpeciesIntel, port_doc: PortDocument) -> None:
    action_rows = rows(port_doc.manifest, intel)
    assert [(row.group, row.pair, row.move) for row in action_rows] == [
        (actions.MOVE, (1, 4), "charge"),
        (actions.ATTACK, (3, 9), None),
        (actions.ENTERED, (0, 1), None),
        (actions.ENTERED, (0, 3), None),
        (actions.ENTERED, (0, 6), None),
        (actions.ENTERED, (2, 9), None),
        (actions.ENTERED, (4, 1), None),
    ], "(1,3) is entered by nothing known, (4,2) never"
    assert action_rows[1].alike == ((3, 10),) and action_rows[2].alike == ((0, 2),)
    assert action_rows[0].cells() == ["charge (1,4)", "walk", "group 2", "clip too short"]
    assert action_rows[1].cells() == ["(3,9) +1", "anim 14 · missing", "group 3", "–"]
    assert (
        action_rows[5].cells()[1] == "anim 2 · idle copy"
        and action_rows[6].cells()[1] == "picked while it runs"
    )
    assert (
        "Same code and anim as (3,10)" in action_rows[1].tip()
        and "Your move charge" in action_rows[0].tip()
    )


def test_plays_now(make: Any, intel: SpeciesIntel) -> None:
    port_manifest = make(
        """
[clips.bite]
slot = 2
impact_frame = 3

[moves.bite]
main = 3
sub = 9
clip = "bite"

[moves.rush]
main = 1
sub = 4
anim = 1
claim = 1
"""
    )
    bite = actions.plays_now(port_manifest, intel.pair(3, 9), 3, 9, None, COV)
    assert (bite.slot, bite.name, bite.move, bite.impact, bite.frames) == (2, "bite", "bite", 3, 6)
    via = actions.plays_now(port_manifest, intel.pair(1, 3), 1, 3, None, COV)
    assert via.claimed and via.text() == "anim 1 (via rush) · own clip"
    keeps = actions.plays_now(port_manifest, intel.pair(0, 6), 0, 6, None, clips.Coverage())
    assert keeps.kind is None and keeps.text() == "anim 14", "no build to look the anim up in"
    assert actions.plays_now(port_manifest, None, 9, 9, None, COV).text() == "keeps the last clip"
    assert (
        actions.bound_move(port_manifest, 3, 9) == "bite"
        and actions.claimer(port_manifest, 1, 30) == "rush"
    )


def test_plays_the_build_has_first(make_pair: Any, species: Any) -> None:
    species_intel = species([make_pair(1, 4, a1=[9, 2, 1])])
    now = actions.plays_now(None, species_intel.pair(1, 4), 1, 4, None, COV)
    assert (now.slot, now.also) == (2, (9, 1)), "the 3D view's anim, then the rest as listed"
    assert actions.plays_now(None, species_intel.pair(1, 4), 1, 4, None, clips.Coverage()).also == (
        2,
        1,
    )


def test_plays_the_entry_of_the_hosts_action(make: Any, make_pair: Any, species: Any) -> None:
    """em01's action 5 plays entry 6."""
    port_manifest = make("")
    port_manifest.port.host_species = 1
    species_intel = species([make_pair(1, 4, a1=[5])])
    now = actions.plays_now(port_manifest, species_intel.pair(1, 4), 1, 4, None, COV)
    assert now.slot == 6


def test_timing_in_the_row(make: Any, intel: SpeciesIntel) -> None:
    port_manifest = make(
        '[clips.walk]\nslot = 1\nimpact_frame = 7\n[moves.c]\nmain = 1\nsub = 4\nclip = "walk"'
    )
    row = rows(port_manifest, intel)[0]
    assert row.timing.text == "clip too short" and row.timing.level == "error"
    port_manifest.moves["c"].sub = 3
    assert rows(port_manifest, intel)[0].timing.text == "–"


# the moves as Lua

LUA = (
    table_text("clips.lunge_forward", slot=6)
    + table_text("clips.stop", slot=21)
    + table_text(
        "moves.lunge",
        main=1,
        sub=4,
        clip="lunge_forward",
        after="halt",
        hold_max=12,
        latch=2,
        min_gap=4,
        label="not in the Lua",
        claim={"main": [0, 1], "sub": 7},
    )
    + table_text("moves.halt", main=0, sub=3, clip="stop", claim=3)
    + table_text("moves.raw-anim", main=2, sub=1, anim=40)
)


def lua_fields(move: Move) -> tuple[object, ...]:
    """What `mhfu_port.lua` reads of a move."""
    claim = None if move.claim is None else (tuple(move.claim.mains), move.claim.sub)
    return move.main, move.sub, move.clip, move.anim, move.latch, move.after, move.hold_max, claim


def define(world: World, snippet: str) -> Any:
    """`snippet` through the framework's own `port.define`, on the simulator."""
    world.screen = Screen.IN_AREA  # `require` reads the stick only in an area
    world.lua.execute(
        f'port = require("mhfu_port").define{{ name = "t", species = 75,\n{snippet}\n}}'
    )
    return world.lua.globals().port


def back(port: Any) -> tuple[dict[str, int], dict[str, tuple[object, ...]]]:
    out = {}
    for name, lua_move in port.moves.items():
        lua_claim = lua_move.claim
        claim = None
        if lua_claim is not None:
            mains = (
                lua_claim.main if isinstance(lua_claim.main, int) else list(lua_claim.main.values())
            )
            claim = Claim(mains if isinstance(mains, list) else [mains], lua_claim.sub)
        move = Move(
            lua_move.main,
            lua_move.sub,
            lua_move.clip,
            lua_move.anim,
            lua_move.latch or 1,
            after=lua_move.after,
            hold_max=lua_move.hold_max,
        )
        move.claim = claim
        out[name] = lua_fields(move)
    return dict(port.clips.items()), out


def test_lua_round_trips(make: Any, mhfu_world: World) -> None:
    port_manifest = make(LUA)
    text = actions.lua_moves(port_manifest)
    assert 'halt = { main = 0, sub = 3, clip = "stop", claim = { main = { 3 } } },' in text
    assert "claim = { main = { 0, 1 }, sub = 7 }" in text and "label" not in text
    clips, moves = back(define(mhfu_world, text))
    assert clips == {} and "clips =" not in text, "the clips come from the layout module"
    assert moves == {
        name: lua_fields(move) for name, move in port_manifest.moves.items() if not move.own
    }
    assert actions.lua_moves(make("")) == ""


def test_lua_keyword_names(make: Any, mhfu_world: World) -> None:
    text = actions.lua_moves(
        make(LUA.replace('"halt"', '"end"').replace("moves.halt", "moves.end"))
    )
    assert '["end"] = ' in text
    assert "end" in back(define(mhfu_world, text))[1]


def test_lua_of_the_zinogre(ports: Path, mhfu_world: World) -> None:
    port_manifest = manifest.load(ports / "zinogre.toml")
    text = actions.lua_moves(port_manifest)
    assert text.startswith("-- from zinogre.toml") and "are in zinogre_clips.lua" in text
    clips, moves = back(define(mhfu_world, text))
    assert clips == {}
    assert moves == {
        name: lua_fields(move) for name, move in port_manifest.moves.items() if not move.own
    }
