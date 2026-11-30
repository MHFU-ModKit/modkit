# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""An edit list graded against a stage: what its writers would refuse or could not fit."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from mhfu.findings import Finding

from mhfu_map_edit import ops
from mhfu_map_edit.collision import plan
from mhfu_map_edit.file import StageFile
from mhfu_map_edit.mesh import edits
from mhfu_map_edit.ops import EDIT, EditOperation
from mhfu_map_edit.textures import build

__all__ = [
    "check",
    "evidence",
]


def check(
    edit_list: Sequence[EditOperation],
    *,
    base_dir: Path | None = None,
    stage: StageFile | None,
    where: str = "",
) -> list[Finding]:
    """`ops.check` and, with a stage and no error found, what the writers say about the list."""
    out = ops.check(edit_list, base_dir=base_dir, stage=stage, where=where)
    if stage is not None and not any(finding.level == "error" for finding in out):
        area = where or stage.label
        out += [
            _placed(finding, area) for finding in evidence(stage, edit_list, base_dir or Path("."))
        ]
    return out


def _placed(finding: Finding, area: str) -> Finding:
    """A writer's finding on an op, its place named for `area`, landing on the edit."""
    found_target = finding.target
    if (
        isinstance(found_target, tuple)
        and len(found_target) == 2
        and isinstance(found_target[1], int)
    ):
        return replace(finding, where=ops.place(area, found_target[1]), focus=EDIT)
    return finding


def evidence(stage: StageFile, edit_list: Sequence[EditOperation], base_dir: Path) -> list[Finding]:
    """What the writers say about the list on this stage."""
    out: list[Finding] = []
    for edit in edits(stage, edit_list, base_dir).values():
        out += edit.findings
    if any(ops.touches_collision(operation) for operation in edit_list):
        out += plan(stage, edit_list, base_dir).findings
    if any(ops.touches_textures(operation) for operation in edit_list):
        out += build(stage, edit_list, base_dir).findings
    return out
