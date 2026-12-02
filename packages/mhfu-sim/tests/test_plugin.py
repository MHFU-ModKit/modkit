# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest


def test_the_fixture_is_a_fresh_world(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        def test_world(mhfu_world):
            assert mhfu_world.screen == 0
            assert mhfu_world.log == []
        """
    )
    pytester.runpytest_inprocess("-p", "no:cacheprovider", "-p", "no:asyncio").assert_outcomes(
        passed=1
    )
