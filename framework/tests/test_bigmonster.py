# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""mhfu_entity_is_bigmonster reads the species row's big-monster bit (src/core/ai.cpp)."""

import ctypes
from collections.abc import Callable
from pathlib import Path

import pytest
from mhfu import addresses
from modkit_testing import scripts

FRAMEWORK = Path(__file__).resolve().parents[1]
ENTITY = 0x09000000  # noaddr


@pytest.fixture(scope="module")
def game(
    host_lib: Callable[..., ctypes.CDLL], tmp_path_factory: pytest.TempPathFactory
) -> ctypes.CDLL:
    tool = scripts.load(FRAMEWORK / "tools/hooks.py")
    gen = tmp_path_factory.mktemp("hooks")
    (gen / "hooks.gen.h").write_text(tool.render_ids(tool.load(FRAMEWORK / "hooks.toml")), "utf-8")
    return host_lib("src/core/ai.cpp", "tests/bigmonster_host.cpp", flags=(f"-I{gen}",))


@pytest.mark.parametrize(
    "species, flags, big",
    [(0x48, 0x4D, 1), (0x4B, 0x4D, 1), (0x3A, 0x1, 1), (0x46, 0x20, 0), (0x45, 0x0, 0)],
)
def test_the_species_rows_bit_answers(
    game: ctypes.CDLL, species: int, flags: int, big: int
) -> None:
    row = addresses.SPECIES_TABLE + species * addresses.SPECIES.stride
    game.host_word(row + addresses.SPECIES.FLAGS, flags)
    game.host_entity(ENTITY, species)
    assert game.mhfu_entity_is_bigmonster(ENTITY) == big


def test_no_entity_and_no_species_are_not_big(game: ctypes.CDLL) -> None:
    beyond = addresses.SPECIES_TABLE.count
    row = addresses.SPECIES_TABLE + beyond * addresses.SPECIES.stride
    game.host_word(row + addresses.SPECIES.FLAGS, 1)
    game.host_entity(ENTITY, beyond)
    assert game.mhfu_entity_is_bigmonster(ENTITY) == 0
    assert game.mhfu_entity_is_bigmonster(0) == 0


def test_every_chunk_of_the_loader_reaches_the_second_species_number(game: ctypes.CDLL) -> None:
    game.host_chunk.restype = ctypes.POINTER(ctypes.c_uint32)
    assert game.host_chunk(ENTITY, 0x800)[:2] == [ENTITY, 0x800]
