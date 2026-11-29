# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hand-over every `expanded` shares: findings to a reporter, the first error raised."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from mhfu.findings import Finding

from ..manifest import ManifestError


def hand_over(found: Iterable[Finding], report: Callable[[Finding], None] | None) -> None:
    """Pass each finding to `report`; `ManifestError` for the first error."""
    found = list(found)
    if report is not None:
        for finding in found:
            report(finding)
    errors = [finding for finding in found if finding.level == "error"]
    if errors:
        raise ManifestError(f"{errors[0].code}: {errors[0].message}")
