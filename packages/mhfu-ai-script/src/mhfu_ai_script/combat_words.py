# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The words of a combat sheet: moves, distances, situations and chances, from `Words`."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction

from mhfu import addresses

from mhfu_ai_script import catalogue as cat
from mhfu_ai_script import ir
from mhfu_ai_script.combat_model import Answer

__all__ = ["UNCERTAIN", "WORDS", "apart", "distance", "move_names", "percents", "phrase", "reach"]

UNCERTAIN = "(not certain in the game)"
WORDS = {
    "if_enraged": ("enraged", "calm"),
    "if_gauge_a_low": ("tired", "not tired"),
    "if_latch": ("latch set", "latch clear"),
    "if_quest_flag": ("quest flag", "no quest flag"),
    "if_aware": ("knows a hunter", "knows no hunter"),
    "if_mode0": ("mode 0", "not mode 0"),
    "if_mode1": ("mode 1", "not mode 1"),
    "if_mode2": ("mode 2", "not mode 2"),
    "if_mode4": ("mode 4", "not mode 4"),
    "if_target_drawn": (f"target {cat.SHOWN} in its area", f"target not {cat.SHOWN} in its area"),
    "if_target_noticed": ("target noticed", "target not noticed"),
    "if_hunter_here": (f"a hunter {cat.SHOWN} in its area", f"no hunter {cat.SHOWN} in its area"),
    "if_timer_a_done": ("timer A done", "timer A running"),
    "if_timer_b_done": ("timer B done", "timer B running"),
    "if_goal_elsewhere": ("goal in another area", "no goal in another area"),
    "if_never": ("never", ""),
}
"""Yes and no by test; a test without an entry is told by its catalogue line."""
_RANGES = ("touch", "near", "mid", "far", "beyond")
_OWN = re.compile(r"p3_(\d+)_(\d+)(?:_[acs]?\d+)*")
_PLACES = {
    "switch_section": ("in {}", "in another area", "section"),
    "switch_area": ("on {}", "on another map", "case"),
    "switch_dest_section": ("bound for {}", "bound for another area", "section"),
    "switch_dist": ("<{}", ">{}", "case"),
    "switch_yaw": ("angle up to {}", "angle beyond {}", "case"),
    "switch_hp": ("HP below {}", "HP above {}", "case"),
}
"""By switch, the words for a case and for none of them, which may name the last one."""


def percents(shares: Sequence[Fraction]) -> list[str]:
    """Whole percentages that add up as the shares do (largest remainder)."""
    exact = [share * 100 for share in shares]
    whole = [int(value) for value in exact]
    spare = round(sum(exact)) - sum(whole)
    for index in sorted(range(len(exact)), key=lambda index: whole[index] - exact[index])[:spare]:
        whole[index] += 1
    return [f"{value}%" for value in whole]


def move_names(main: int, sub: int, words: cat.Words) -> list[str]:
    """What a move pair plays; an own combo's two moves are two names."""
    name = words.pairs.get((main, sub))
    if name:
        return [_own(part) for part in name.split(" + ")]
    if main == addresses.OWN_MOVE_MAIN:
        return [f"own {sub}"]
    if main == addresses.OWN_COMBO_MAIN:
        return [f"own combo {sub}"]
    return [f"move {main}-{sub}"]


def _own(name: str) -> str:
    found = _OWN.fullmatch(name)
    return f"own {found[1]}-{found[2]}" if found else name


def _range(index: int, arms: int, words: cat.Words) -> tuple[str, float | None]:
    """What arm `index` of a distance range is called, and its limit."""
    named, limit = words.range_of(index, index == arms - 1)
    return named or (_RANGES[index] if arms == len(_RANGES) else f"range {index + 1}"), limit


def distance(index: int, arms: int, words: cat.Words) -> str:
    """Arm `index` of a distance range: `near <1000`, `beyond >5000`."""
    last = index == arms - 1
    name, limit = _range(index, arms, words)
    if limit is None or (last and limit < 0):
        return name
    if limit < 0:
        return f"{name} (never)"
    return f"{name} {'>' if last else '<'}{limit:g}"


def phrase(answer: Answer, words: cat.Words) -> str:
    """The words for one answer; empty for what is not worth saying."""
    name, arm, args = answer.opcode, answer.arm, dict(answer.args)
    if name == "switch_species":
        return ""
    if name == "repeat":
        return f"each of {args.get('count')} rounds"
    text = _place(answer, words) or _test(name, arm, args, words)
    return f"{text} {UNCERTAIN}" if name == "switch_enemy_var" else text


def reach(where: Iterable[Answer], words: cat.Words) -> tuple[float, float]:
    """The distances from the target that the answers `where` leave, the first not among them."""
    low, high = 0.0, math.inf
    for answer in where:
        args = dict(answer.args)
        if answer.opcode == "switch_range":
            limits = [words.limit(index) or 0.0 for index in range(answer.arm)]
            low = max(low, *limits, 0.0)
            last = answer.arm == int(str(args["arms"])) - 1
            high = min(high, math.inf if last else words.limit(answer.arm) or math.inf)
        elif answer.opcode == "switch_dist":
            low = max(low, 100.0 * (answer.past or 0))
            high = min(high, 100.0 * int(str(args["case"])) if "case" in args else math.inf)
    return low, high


def apart(where: Sequence[Answer], words: cat.Words) -> tuple[str, list[Answer]]:
    """Where several of the answers `where` are distances from the target, what they come to: what
    the range is called, and the limit that counts. And the answers that leaves to be told."""
    far = [answer for answer in where if answer.opcode in ("switch_range", "switch_dist")]
    low, high = reach(far, words)
    if len(far) < 2 or low >= high:
        return "", list(where)
    names = [
        _range(answer.arm, int(str(dict(answer.args)["arms"])), words)[0]
        for answer in far
        if answer.opcode == "switch_range"
    ]
    limit = f">{low:g}" if math.isinf(high) else f"<{high:g}"
    return " ".join([*names[-1:], limit]), [answer for answer in where if answer not in far]


def _place(answer: Answer, words: cat.Words) -> str:
    """The words for a test of where the hunter or the monster is; empty for any other."""
    name, arm, args = answer.opcode, answer.arm, dict(answer.args)
    yes = arm == -1
    if name == "switch_range":
        return distance(arm, int(str(args["arms"])), words)
    if name in ("if_dist_flat", "if_dist_3d"):
        far = 100 * int(str(args["dist"]))
        return f"{'<' if yes else '>'}{far}{' (3D)' if name == 'if_dist_3d' else ''}"
    if name == "if_hunter_zone":
        return f"hunter {'' if yes else 'not '}in part {args['zone']} of the area"
    if name == "if_off_facing":
        side = "over" if yes else "within"
        return f"hunter {side} {args['deg']} deg off its facing"
    if name == "if_target_in_arc":
        low, high = (f"{int(str(args[key])) * 360 / 256:g}" for key in ("lo", "hi"))
        return f"hunter {'in' if yes else 'outside'} the arc {low} to {high} deg"
    if name not in _PLACES:
        return ""
    there, elsewhere, key = _PLACES[name]
    if key not in args and answer.past is None:
        return elsewhere if "{}" not in elsewhere else ""
    there, value = (there, args[key]) if key in args else (elsewhere, answer.past or 0)
    if name == "switch_dist":
        return there.format(100 * int(str(value)))
    if name == "switch_yaw":
        return there.format(f"{int(str(value)) * 360 / 256:g} deg")
    return there.format(cat.value_text(name, key, value, words))


def _test(name: str, arm: int, args: Mapping[str, ir.Value], words: cat.Words) -> str:
    if name in WORDS:
        return WORDS[name][0 if arm == -1 else 1]
    if name == "if_combat_mode":
        inside = bool(args.get("mode")) == (arm == -1)
        return "in combat" if inside else "out of combat"
    values = {key: value for key, value in args.items() if key != "arms"}
    title = cat.entry_title(name)
    if arm > -1 and "arms" in args:
        cases = ", ".join(cat.value_text(name, key, value, words) for key, value in values.items())
        return f"{title.lower()}: {cases or 'none of these'}"
    said = cat.said(name, values, words) or title
    said = said[:1].lower() + said[1:]
    return said if arm == -1 else f"not: {said}"
