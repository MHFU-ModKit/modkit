# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from modkit_testing import RAM_BASE, RAM_SIZE


@pytest.fixture
def run(pytester, monkeypatch):
    def run(fixture, value):
        monkeypatch.delenv("MHFU_DATA", raising=False)
        monkeypatch.delenv("MHP3RD_DATA", raising=False)
        if value is not None:
            monkeypatch.setenv(fixture.upper(), str(value))
        pytester.makepyfile(f"def test_it({fixture}):\n    assert {fixture}.is_dir()\n")
        return pytester.runpytest("-p", "no:asyncio")

    return run


@pytest.mark.parametrize("fixture", ["mhfu_data", "mhp3rd_data"])
def test_skips_when_unset(run, fixture):
    run(fixture, None).assert_outcomes(skipped=1)


@pytest.mark.parametrize("fixture", ["mhfu_data", "mhp3rd_data"])
def test_resolves_when_set(run, fixture, tmp_path):
    run(fixture, tmp_path).assert_outcomes(passed=1)


@pytest.mark.parametrize("fixture", ["mhfu_data", "mhp3rd_data"])
def test_errors_when_not_a_directory(run, fixture, tmp_path):
    run(fixture, tmp_path / "missing").assert_outcomes(errors=1)


def test_game_is_the_extraction_the_variable_names(pytester, monkeypatch, tmp_path):
    (tmp_path / "data_files").mkdir()
    monkeypatch.setenv("MHFU_DATA", str(tmp_path))
    pytester.makepyfile(f"def test_it(game):\n    assert str(game.root) == {str(tmp_path)!r}\n")
    pytester.runpytest("-p", "no:asyncio").assert_outcomes(passed=1)


def test_ram_is_zeroed_game_memory(ram):
    assert (ram.base, len(ram.data)) == (RAM_BASE, RAM_SIZE)
    assert not any(ram.data[:64])
