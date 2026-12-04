# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Markdown view of a scorecard: the only writer, ASCII only.

    text = markdown(card)

REGRESSED lines come first, then the port, build and overall line, a table per part, and the ten
worst clips with their sheet paths. A live row lists every run's value, never the median alone.
"""

from __future__ import annotations

from collections.abc import Sequence

from .model import ClipScore, Metric, Part, Regression, Scalar, Scorecard

__all__ = ["WORST_CLIPS", "markdown"]

WORST_CLIPS = 10


def markdown(card: Scorecard) -> str:
    """The card as Markdown text with a final newline."""
    lines = [_regressed(item) for item in card.regressions]
    lines += [""] if lines else []
    lines += [f"# {card.port}", "", f"Build: {card.build.id}", "", _overall_line(card), ""]
    for part in card.parts:
        lines += _part(part)
    return "\n".join(lines).rstrip("\n") + "\n"


def _regressed(item: Regression) -> str:
    change = f"{_value(item.before)} -> {_value(item.now)}"
    return f"REGRESSED {item.metric}: {change} ({item.test}; {item.rule})"


def _overall_line(card: Scorecard) -> str:
    overall = card.overall
    parts = ", ".join(f"{part.name} {_value(part.score)} {part.verdict}" for part in card.parts)
    gates = f"; failed gates: {', '.join(overall.gates)}" if overall.gates else ""
    return f"Overall: {overall.verdict.upper()} {_value(overall.score)} ({parts}){gates}"


def _part(part: Part) -> list[str]:
    lines = [
        f"## {part.name}",
        "",
        f"{part.verdict.upper()}, score {_value(part.score)}, weight {part.weight:g}",
        "",
    ]
    if part.metrics:
        lines += _table(
            ["Metric", "Value", "Unit", "Verdict", "Rule"],
            [
                [metric.id, _metric_value(metric), metric.unit, metric.verdict, metric.rule]
                for metric in part.metrics
            ],
        )
        lines.append("")
    if part.clips:
        lines += _worst(part.clips)
    return lines


def _metric_value(metric: Metric) -> str:
    text = _value(metric.value)
    if metric.runs:
        text += f" (runs {', '.join(_value(run) for run in metric.runs)}"
        if metric.interval is not None:
            low, high = metric.interval
            text += f"; interval {low:g} to {high:g}"
        text += ")"
    return text


def _worst(clips: Sequence[ClipScore]) -> list[str]:
    scored = sorted(
        (clip for clip in clips if clip.score is not None), key=lambda clip: clip.score or 0.0
    )
    rows = [
        [
            clip.clip,
            _value(clip.score),
            _lowest(clip),
            _value(clip.iou),
            f"[{clip.sheet}]({clip.sheet})",
        ]
        for clip in scored[:WORST_CLIPS]
    ]
    return [
        f"### Worst {len(rows)} clips",
        "",
        *_table(["Clip", "Score", "Lowest", "IoU", "Sheet"], rows),
        "",
    ]


def _lowest(clip: ClipScore) -> str:
    judged = {name: score for name, score in clip.scores.items() if score is not None}
    if not judged:
        return ""
    name = min(judged, key=lambda criterion: judged[criterion])
    return f"{name} {judged[name]}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    cells = [header, ["---"] * len(header), *rows]
    return ["| " + " | ".join(cell.replace("|", "/") for cell in row) + " |" for row in cells]


def _value(value: Scalar | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.4g}" if abs(value) < 1000 else f"{value:.0f}"
    return str(value)
