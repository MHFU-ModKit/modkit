# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The examples in the declaration files run on the simulator, fire the events they register and
call the function they document."""

import re
from pathlib import Path

import pytest
from mhfu_sim.declarations import FUNC, examples
from mhfu_sim.world import World
from modkit_ci import lua_tool

DECLS = [path.read_text(encoding="utf-8") for path in lua_tool.declarations()]
SECTION = re.compile(r"^-- .+ \(.+\) -+$")
EXAMPLES = [
    (name, code) for decl in DECLS for name, codes in examples(decl).items() for code in codes
]

# What an example needs that a function without a model does not give: the declared zero is false,
# nil or an empty table.
ANSWERS = {
    "em_installed": lambda: True,
    "em_status": lambda: {"brain_fires": 0, "last_main": 0, "last_sub": 0},
    "monster_state": lambda _ent: {"combat": False},
    "quest_has": lambda _quest, _species: True,
    "brain_install": lambda _path: 1,
    "npc_add": lambda _pac, _opts=None: 0,
}


def sections() -> dict[str, set[str]]:
    """Section comment -> the functions declared under it."""
    found: dict[str, set[str]] = {}
    for decl in DECLS:
        here = ""
        for line in decl.splitlines():
            if SECTION.match(line):
                here = line
                found[here] = set()
            elif match := FUNC.match(line):
                found[here].add(match[1])
    return found


def run(world: World, tmp_path: Path, name: str, code: str) -> None:
    """Loads the example as a mod, ticks it, and fires each event it registered."""
    world.spawn("Tigrex")  # the examples read slot 1
    for function, answer in ANSWERS.items():
        world.stub(function, answer)
    mod = tmp_path / "example.lua"
    mod.write_text(code, encoding="utf-8")
    assert world.load(mod), world.log
    world.advance(1.0)
    for event in sorted(world.events):
        if world.calls(event):
            world.fire(event)
    assert not [line for line in world.log if line.startswith("[lua_host]")], name


@pytest.mark.parametrize(
    ("name", "code"), EXAMPLES, ids=[f"{name}-{index}" for index, (name, _) in enumerate(EXAMPLES)]
)
def test_example_calls_its_function(world: World, tmp_path: Path, name: str, code: str) -> None:
    run(world, tmp_path, name, code)
    assert world.calls(name)


def test_every_section_has_an_example() -> None:
    documented = {name for name, _ in EXAMPLES}
    bare = [section for section, funcs in sections().items() if not funcs & documented]
    assert not bare
    assert len(sections()) >= 19


def test_examples_are_plain_ascii() -> None:
    assert all(code.isascii() for _, code in EXAMPLES)
