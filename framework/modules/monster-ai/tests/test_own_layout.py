# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A capacity in addresses.toml (OWN_MOVES, a pool, a move's keys) is raised by changing its
const: the C structs that mirror the generated layout still agree with it, or the host build of
their static_asserts fails."""

import shutil
import subprocess
import tomllib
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
INCLUDES = (
    FRAMEWORK / "include",
    FRAMEWORK / "src" / "core",
    MODULE / "include",
    MODULE / "src",
)


@pytest.mark.parametrize(
    ("const", "value"),
    [
        ("OWN_MOVES", 160),
        ("OWN_MOVES", 97),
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
    const: str, value: int, tmp_path: Path
) -> None:
    compiler = shutil.which("c++")
    if compiler is None:
        pytest.skip("no host C++ compiler")
    data = tomllib.loads(files("mhfu").joinpath("addresses.toml").read_text(encoding="utf-8"))
    data["const"][const]["value"] = value
    (tmp_path / "addresses.gen.h").write_text(addresses.render_c(addresses.parse(data)))
    for src in SOURCES:
        subprocess.run(
            [compiler, "-std=gnu++17", "-fsyntax-only", "-Wall", "-Werror", "-DMHFU_HOST"]
            + [f"-I{include_dir}" for include_dir in (*INCLUDES, tmp_path)]
            + [str(src)],
            check=True,
        )
