# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A script into the hunt under way: only monsters it belongs to get it, and what Send says."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mhfu import addresses
from mhfu.writes import Plan, Pushed, Refused
from mhfu_ai_script.build import Built
from mhfu_ai_script.editset import EditSet
from mhfu_port import manifest
from mhfu_port.donors import Prepared
from mhfu_studio.monster import hunt, move_game
from mhfu_studio.monster.port_build import Made
from ppsspp_debug import DebuggerError

from .conftest import PORT
from .test_brain_game import Attached, Space, monster, program, with_block, world

OWN = int(addresses.OWN_SPECIES)
GAME = Pushed(Plan(()), 0.0, where="the game")


@pytest.fixture
def built() -> Built:
    lift = program()
    return Built.from_lift(lift, EditSet.from_lift(lift))


class Push:
    def __init__(self, answer: Pushed | Exception = GAME) -> None:
        self.answer = answer
        self.onto: list[int] = []

    def __call__(self, session: Any, program: Any, image: Any, *, onto: int) -> Pushed:
        self.onto.append(onto)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize(
    ("mem", "port", "onto"),
    [
        (world(monster(75)), "", [75]),
        (world(monster(76)), "", []),
        (with_block(world(monster(75), monster(OWN)), "zinogre"), "zinogre", [OWN]),
        (with_block(world(monster(75), monster(OWN)), "zinogre"), "", [75]),
        (with_block(world(monster(75), monster(OWN)), "zinogre"), "brute", []),
        (with_block(world(monster(75)), "zinogre"), "zinogre", []),
        (world(monster(75)), "zinogre", []),
    ],
)
def test_only_whose_script_it_is(built: Built, mem: Space, port: str, onto: list[int]) -> None:
    push = Push()
    told = hunt.put(Attached(mem), push, built, port)
    assert push.onto == onto and told.runs == bool(onto)
    who = port or "Tigrex"
    assert told.says == (f"{who} runs it now" if onto else f"no {who} in the running game")


def test_a_port_that_stands_in_is_not_the_games_own(
    built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(addresses, "OWN_SPECIES_FAMILY", 5)  # as for a port on another base
    mem = with_block(world(monster(75)), "espinas", 75)
    for port, onto in (("espinas", [75]), ("", [])):
        push = Push()
        hunt.put(Attached(mem), push, built, port)
        assert push.onto == onto


def test_a_refusal_is_told(built: Built) -> None:
    mem = world(monster(75))
    told = hunt.put(Attached(mem), Push(Refused("no room")), built)
    assert told == (False, "the hunt keeps its script: no room")

    def nobody() -> Any:
        raise DebuggerError("version", "not attached")

    push = Push()
    told = hunt.put(nobody, push, built)
    assert told == (False, "the hunt keeps its script: version: not attached") and not push.onto
    told = hunt.put(Attached(mem), Push(DebuggerError("memory", "gone")), built)
    assert told == (
        False,
        "the hunt may run a part of it until the next quest load: memory: gone",
    )
    told = hunt.put(Attached(mem), Push(Pushed(Plan(()), 0.0, ["the container"])), built)
    assert not told.runs and "read back DIFFERS at the container" in told.says


def test_what_a_send_says() -> None:
    runs, none = hunt.Told(True, "Tigrex runs it now"), hunt.Told(False, "no Tigrex")
    assert hunt.said(None, None) == "On the memory stick: the next quest runs it"
    assert hunt.said(None, none).endswith("the next quest runs it; no Tigrex")
    assert hunt.said(None, runs).endswith("from now on; in the hunt Tigrex runs it now")
    assert hunt.said("no stick", runs) == (
        "In the hunt: Tigrex runs it now, until the next quest load. no stick"
    )
    with pytest.raises(ValueError, match="^no stick; no Tigrex$"):
        hunt.said("no stick", none)


def test_modules_go_to_the_model_they_were_built_with(tmp_path: Path) -> None:
    port = manifest.loads(PORT)
    made = Made(Prepared(port), SimpleNamespace(pac=b"this build"), None)  # type: ignore[arg-type]
    mods = tmp_path / "mods"
    assert "has no t's model" in (move_game.other_model(made, mods) or "")
    model = tmp_path / "inject" / port.port.pac
    model.parent.mkdir()
    model.write_bytes(b"another one")
    assert "another build of t's model" in (move_game.other_model(made, mods) or "")
    model.write_bytes(b"this build")
    assert move_game.other_model(made, mods) is None
