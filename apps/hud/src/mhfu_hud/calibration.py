# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""World -> map-image projection per map, the map-section anchors, and the tunables the window
edits.

The packaged calibration.json carries the hand-measured anchors (world x/z -> pixel on the map
image) and the known area_index -> section pairs. The user's copy, written by `save`, lives in
`${XDG_CONFIG_HOME:-~/.config}/mhfu-hud/calibration.json` and wins over the package default.
Only the window thread owns a Calibration; the reader gets a frozen `SectionMap`.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import pygame

Anchor = tuple[float, float, float, float]
"""World x, world z, image x, image y."""
Affine = tuple[list[float], list[float]]

USER_KEYS = ("quest_map", "village_marker", "area_index_map")
"""What the user copy holds, so anchors keep coming from the package."""
FALLBACK_SECTION_SCALE = 0.030
"""Image px per world unit for a section with one anchor: the median of the snowy anchors."""


def user_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "mhfu-hud" / "calibration.json"


def _package_default() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        files(__package__).joinpath("calibration.json").read_text("utf-8")
    )
    return data


def _merge(base: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


# --- thin-plate spline ---


def _tps_u(radius_squared: float) -> float:
    """The thin-plate basis U(r) = r^2 log r, from r^2."""
    if radius_squared <= 1e-12:
        return 0.0
    return radius_squared * 0.5 * math.log(radius_squared)


class _TPS:
    """A 2D -> 2D thin-plate spline through N anchors, one spline per output axis."""

    def __init__(self, anchors: Sequence[Anchor]) -> None:
        self.anchors = list(anchors)
        anchor_count = len(anchors)
        size = anchor_count + 3
        kernel = [[0.0] * size for _ in range(size)]  # [K P; P^T 0]
        for index, (anchor_x, anchor_z, _, _) in enumerate(anchors):
            for other_index, (other_x, other_z, _, _) in enumerate(anchors):
                kernel[index][other_index] = _tps_u(
                    (anchor_x - other_x) ** 2 + (anchor_z - other_z) ** 2
                )
            kernel[index][anchor_count : anchor_count + 3] = [1.0, anchor_x, anchor_z]
            (
                kernel[anchor_count][index],
                kernel[anchor_count + 1][index],
                kernel[anchor_count + 2][index],
            ) = 1.0, anchor_x, anchor_z
        self.wpx = _solve(kernel, [anchor[2] for anchor in anchors] + [0.0] * 3)
        self.wpy = _solve(kernel, [anchor[3] for anchor in anchors] + [0.0] * 3)

    def evaluate(self, x: float, z: float) -> tuple[float, float]:
        anchor_count = len(self.anchors)
        pixel_x = (
            self.wpx[anchor_count] + self.wpx[anchor_count + 1] * x + self.wpx[anchor_count + 2] * z
        )
        pixel_y = (
            self.wpy[anchor_count] + self.wpy[anchor_count + 1] * x + self.wpy[anchor_count + 2] * z
        )
        for index, (anchor_x, anchor_z, _, _) in enumerate(self.anchors):
            basis = _tps_u((x - anchor_x) ** 2 + (z - anchor_z) ** 2)
            pixel_x += self.wpx[index] * basis
            pixel_y += self.wpy[index] * basis
        return pixel_x, pixel_y


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gauss-Jordan with partial pivoting on a copy; zeros for a singular system."""
    size = len(vector)
    augmented = [row[:] + [vector[row_index]] for row_index, row in enumerate(matrix)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            return [0.0] * size
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        inv = 1.0 / augmented[col][col]
        augmented[col] = [value * inv for value in augmented[col]]
        for row in range(size):
            factor = augmented[row][col]
            if row != col and factor != 0.0:
                augmented[row] = [
                    row_value - factor * pivot_value
                    for row_value, pivot_value in zip(augmented[row], augmented[col], strict=True)
                ]
    return [augmented[row_index][size] for row_index in range(size)]


# --- the reader's copy ---


@dataclass(frozen=True)
class SectionMap:
    """One map's anchors and known area_index pairs, frozen for the reader thread."""

    anchors: tuple[tuple[float, float, int | None], ...]
    """World x, world z and the section the anchor lies in (None when unlabelled)."""
    known: Mapping[int, int | None]
    """area_index -> section; None is the base camp."""

    def lookup(self, area_index: int) -> tuple[int | None, bool]:
        """(section, found); a found None is the base camp."""
        if area_index in self.known:
            return self.known[area_index], True
        return None, False

    def snap(self, x: float, z: float, max_dist: float) -> tuple[int | None, float]:
        """The section of the nearest anchor and its distance; None past `max_dist`.

        Each section has its own world frame, so this holds only on an entry point, right
        after a gate transition.
        """
        best: tuple[float, int | None] = (math.inf, None)
        for anchor_x, anchor_z, section in self.anchors:
            distance = math.hypot(x - anchor_x, z - anchor_z)
            if distance < best[0]:
                best = (distance, section)
        dist, section = best
        return (section if dist <= max_dist else None), dist


# --- the window's calibration ---


class Calibration:
    """The calibration the window edits; `save` writes the user copy at `path`."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or user_path()
        self.data: dict[str, Any] = {}
        self._cache: dict[tuple[str, int | None], Affine | None] = {}
        self._tps: dict[str, _TPS | None] = {}
        self.load()

    def load(self) -> None:
        try:
            user = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            user = {}
        self.data = _merge(
            _package_default(), {key: value for key, value in user.items() if key[:1] != "_"}
        )
        self._cache.clear()
        self._tps.clear()

    def save(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            user = {key: self.data[key] for key in USER_KEYS if key in self.data}
            self.path.write_text(json.dumps(user, indent=2) + "\n", "utf-8")
        except OSError:
            return False
        return True

    @property
    def quest(self) -> dict[str, Any]:
        quest_map: dict[str, Any] = self.data["quest_map"]
        return quest_map

    @property
    def village(self) -> dict[str, Any]:
        village_map: dict[str, Any] = self.data["village_marker"]
        return village_map

    def _anchors(self, slug: str) -> list[Anchor]:
        rows = self.data.get("map_anchors", {}).get(slug) or []
        return [
            (float(x), float(z), float(pixel_x), float(pixel_y)) for x, z, pixel_x, pixel_y in rows
        ]

    def _sections(self, slug: str) -> dict[tuple[int, int], int | None]:
        rows = self.data.get("anchor_sections", {}).get(slug) or []
        return {(round(x), round(z)): section for x, z, section in rows}

    def section_map(self, slug: str) -> SectionMap:
        sections = self._sections(slug)
        anchors = tuple(
            (x, z, sections.get((round(x), round(z)))) for x, z, _, _ in self._anchors(slug)
        )
        known = self.data.get("area_index_map", {}).get(slug) or {}
        return SectionMap(
            anchors, {int(area_index): section for area_index, section in known.items()}
        )

    def learn(self, slug: str, pairs: Mapping[int, int | None]) -> bool:
        """Add the area_index pairs not known yet; True when any was new."""
        table = self.data.setdefault("area_index_map", {}).setdefault(slug, {})
        new = {
            str(area_index): section
            for area_index, section in pairs.items()
            if str(area_index) not in table
        }
        table.update(new)
        return bool(new)

    # --- projection ---

    def has_anchors(self, slug: str) -> bool:
        return len(self._anchors(slug)) >= 4

    def map_native_size(self, slug: str) -> tuple[int, int] | None:
        size = self.data.get("map_native", {}).get(slug)
        return (int(size[0]), int(size[1])) if size and len(size) == 2 else None

    def world_to_image(self, slug: str, x: float, z: float) -> tuple[float, float] | None:
        """World x/z -> native image pixels through the whole map's spline."""
        if slug not in self._tps:
            anchors = self._anchors(slug)
            self._tps[slug] = _TPS(anchors) if len(anchors) >= 4 else None
        tps = self._tps[slug]
        return tps.evaluate(x, z) if tps else None

    def section_anchors(self, slug: str, section: int | None) -> list[Anchor]:
        sections = self._sections(slug)
        return [
            anchor
            for anchor in self._anchors(slug)
            if sections.get((round(anchor[0]), round(anchor[1]))) == section
        ]

    def _affine(self, slug: str, section: int) -> Affine | None:
        """Least-squares affine pixel = a*x + b*z + t over a section's anchors."""
        key = (slug, section)
        if key not in self._cache:
            anchors = self.section_anchors(slug, section)
            fit: Affine | None = None
            if len(anchors) >= 3:
                rows = [(x, z, 1.0, pixel_x, pixel_y) for x, z, pixel_x, pixel_y in anchors]
                ata = [
                    [
                        sum(row[row_index] * row[column_index] for row in rows)
                        for column_index in range(3)
                    ]
                    for row_index in range(3)
                ]
                atx = [sum(row[row_index] * row[3] for row in rows) for row_index in range(3)]
                aty = [sum(row[row_index] * row[4] for row in rows) for row_index in range(3)]
                fit = (_solve(ata, atx), _solve(ata, aty))
            self._cache[key] = fit
        return self._cache[key]

    def world_to_image_section(
        self, slug: str, section: int | None, x: float, z: float
    ) -> tuple[float, float] | None:
        """World x/z -> image pixels through `section`'s own anchors (sections have their own
        world frames): an affine fit from 3 anchors, a scaled offset from 1 or 2, else None."""
        if section is None:
            return None
        anchors = self.section_anchors(slug, section)
        if len(anchors) >= 3:
            fit = self._affine(slug, section)
            assert fit is not None
            x_coeffs, y_coeffs = fit
            return x_coeffs[0] * x + x_coeffs[1] * z + x_coeffs[2], y_coeffs[0] * x + y_coeffs[
                1
            ] * z + y_coeffs[2]
        if len(anchors) == 2:
            (first_x, first_z, apx, apy), (second_x, second_z, bpx, bpy) = anchors
            dw2 = (second_x - first_x) ** 2 + (second_z - first_z) ** 2
            if dw2 == 0:
                return apx, apy
            scale = math.sqrt(((bpx - apx) ** 2 + (bpy - apy) ** 2) / dw2)
            return apx + (x - first_x) * scale, apy + (z - first_z) * scale
        if len(anchors) == 1:
            first_x, first_z, apx, apy = anchors[0]
            fallback_scale = FALLBACK_SECTION_SCALE
            return apx + (x - first_x) * fallback_scale, apy + (z - first_z) * fallback_scale
        return None

    def section_centroid_pixel(self, slug: str, section: int | None) -> tuple[float, float] | None:
        anchors = self.section_anchors(slug, section) if section is not None else []
        if not anchors:
            return None
        anchor_count = len(anchors)
        return sum(anchor[2] for anchor in anchors) / anchor_count, sum(
            anchor[3] for anchor in anchors
        ) / anchor_count

    def world_to_map(
        self, rect: pygame.Rect, x: float, z: float, player_x: float, player_z: float
    ) -> tuple[float, float]:
        """World x/z -> a pixel in `rect`, for a map without anchors: centred on the player
        (`player_centered`) or on a fixed origin, scaled and rotated by the tunables."""
        quest_map = self.quest
        origin_x, origin_z = (
            (player_x, player_z)
            if quest_map["mode"] == "player_centered"
            else (
                quest_map["origin_x"],
                quest_map["origin_z"],
            )
        )
        delta_x, delta_z = x - origin_x, z - origin_z
        angle = math.radians(quest_map["rot_deg"])
        cos_angle, sin_angle, scale = math.cos(angle), math.sin(angle), quest_map["scale"]
        return rect.centerx + (delta_x * cos_angle - delta_z * sin_angle) * scale, rect.centery + (
            delta_x * sin_angle + delta_z * cos_angle
        ) * scale
