# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which tier runs a scenario: why the simulator (tier A) cannot run a file.

    reasons = tiers.sim_problems(scenario)      # empty: `mhfu-sim scenario` can run it

The simulator runs the Lua host over zeroed memory: mods, spawned monsters, the player's cells,
the log. It has no framework status block, no monster AI, no floor, no controller, no
breakpoints and no random stream, so what needs one of them is named here. The live runner and
`mhfu-sim` both read this one answer; neither imports the other.
"""

from __future__ import annotations

import ast
from typing import Final

from mhfu.scenario.model import Scenario

__all__ = ["SIM_ACTIONS", "SIM_SOURCES", "sim_problems"]

SIM_ACTIONS: Final = ("teleport", "summon", "hold", "speed")
"""The `rig` actions the simulator plays (`hold` and `speed` change nothing there)."""
SIM_SOURCES: Final = ("log", "changes")
"""The event sources the simulator counts."""


def sim_problems(scenario: Scenario) -> list[str]:
    """Every reason tier A cannot run `scenario`; empty when it can."""
    found: list[str] = []
    _build(scenario, found)
    _setup(scenario, found)
    _steps(scenario, found)
    _reads(scenario, found)
    return found


def _build(scenario: Scenario, found: list[str]) -> None:
    build = scenario.build
    if build.prx != "checkout":
        found.append(f"build.prx = {build.prx!r}: the simulator is the checkout's Lua host")
    for key in ("ports", "port_assets", "brains"):
        if getattr(build, key):
            found.append(f"build.{key}: the simulator has no monster AI or port runtime")
    if build.bridge:
        found.append("build.bridge: the simulator has no command bridge")
    if scenario.start.state is not None:
        found.append("start.state: the simulator starts from nothing, not a savestate")
    if scenario.start.point is not None:
        found.append("start.point: the simulator has no stages to take the hunter to")


def _setup(scenario: Scenario, found: list[str]) -> None:
    if scenario.player.point is not None:
        found.append("player.point: the simulator has no map document or floor")
    if scenario.rng is not None:
        found.append("rng: the simulator has no random stream of the game's")


def _steps(scenario: Scenario, found: list[str]) -> None:
    for index, step in enumerate(scenario.step):
        if step.press is not None:
            found.append(f"step[{index}].press: the simulator has no controller")
        elif step.rig is not None and step.rig not in SIM_ACTIONS:
            found.append(f"step[{index}].rig = {step.rig!r}: not played by the simulator")


def _reads(scenario: Scenario, found: list[str]) -> None:
    texts = [*scenario.sampled(), *scenario.at_end()]
    if any(_names(text, "framework") for text in texts):
        found.append("framework: the simulator keeps no framework status block")
    for source in scenario.sources():
        if source.kind not in SIM_SOURCES:
            found.append(f"count {source.key or source}: the simulator counts only log and changes")


def _names(text: str, name: str) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name for node in ast.walk(ast.parse(text.strip()))
    )
