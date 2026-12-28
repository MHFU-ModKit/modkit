# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A capacity in addresses.toml (OWN_MOVES, a pool, a move's keys) is raised by changing its
const: the C structs that mirror the generated layout still agree with it, or the host build of
their static_asserts fails."""

import tomllib
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

import pytest
from mhfu import addresses

FRAMEWORK = Path(__file__).parents[3]
MODULE = Path(__file__).parents[1]
SOURCES = (
    MODULE / "src" / "em_vhook.cpp",
    MODULE / "src" / "move.cpp",
    FRAMEWORK / "src" / "core" / "steer.cpp",
)


@pytest.mark.parametrize(
    ("const", "value"),
    [
        ("OWN_MOVES", 250),
        ("OWN_MOVES", 97),
        ("EM_COMBOS", 200),
        ("EM_KEYS", 8000),
        ("EM_SAMPLES", 901),
        ("EM_LUNGES", 33),
        ("EM_TURNS", 2001),
        ("STEER_KEYS", 301),
        ("STEER_SAMPLES", 201),
        ("STEER_TURNS", 201),
    ],
)
def test_a_raised_capacity_agrees_with_the_c_structs(
    const: str, value: int, host_compile: Callable[..., None]
) -> None:
    data = tomllib.loads(files("mhfu").joinpath("addresses.toml").read_text(encoding="utf-8"))
    data["const"][const]["value"] = value
    host_compile(
        SOURCES, "-fsyntax-only", "-Werror", header=addresses.RENDER["c"](addresses.parse(data))
    )
