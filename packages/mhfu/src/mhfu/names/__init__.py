# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Names for MHFU EU's code from the MHP2G decomp: the decomp names functions of the JP release
(ULJM-05500), and matching JP's code to EU's module by module carries each name over.

    table = build(Extracted.find(), Extracted.find(env="MHP2G_DATA"), Decomp.find())
    write(table)                       # to symbols.names_path(), which symbols.name() reads

The table is derived from both games and is never committed. Besides `names` it holds
`functions` (every matched EU function and its JP address, named or not: the JP address finds
its assembly in the decomp), `data` (named data the matched code refers to) and `coverage`.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rabbitizer import InstrId

from .. import files, symbols
from ..eboot import Eboot
from ..files import EM_SPECIES, Extracted
from ..mips import instructions
from ..overlay import Overlay
from .decomp import SHARED, Decomp, reach
from .demangle import demangle
from .match import MIN_RATIO, Match, Side, align, similarity

MODULES = (*SHARED, *(files.em_label(species) for species in EM_SPECIES))


class Module:
    """One module in both releases, and which JP function is which EU one."""

    def __init__(self, name: str, jp_code: Eboot | Overlay, eu_code: Eboot | Overlay) -> None:
        self.name, self.jp_image, self.eu_image = name, jp_code, eu_code
        self.jp_side, self.eu_side = Side(jp_code, jp_code.text), Side(eu_code, eu_code.text)
        self.matches = align(self.jp_side, self.eu_side)
        self.taken = {match.eu_start for match in self.matches.values()}

    def add(self, match: Match) -> None:
        self.matches[match.jp_start] = match
        self.taken.add(match.eu_start)

    def to_eu(self, address: int) -> tuple[int, Match] | None:
        """The EU address of JP code address `address`: a function start, or any instruction of a
        function matched to the same code."""
        function = self.jp_side.function_at(address)
        match = None if function is None else self.matches.get(function.start)
        if function is None or match is None:
            return None
        if address == function.start or self.same(match):
            return match.eu_start + address - function.start, match
        return None

    def same(self, match: Match) -> bool:
        return (
            self.jp_side.starts[match.jp_start].words == self.eu_side.starts[match.eu_start].words
        )


def build(
    eu_game: Extracted,
    jp_game: Extracted,
    decomp: Decomp,
    progress: Callable[[str], object] = lambda step: None,
) -> dict[str, Any]:
    """The names table, as JSON-ready data."""
    jp_code, eu_code = jp_game.code(files.JP_RELEASE), eu_game.code(files.EU_RELEASE)
    for name in MODULES:
        img = jp_code[name]
        decomp.check(name, img.file if isinstance(img, Overlay) else jp_game.boot.read_bytes())
    modules = {}
    for name in MODULES:
        progress(f"matching {name}")
        modules[name] = Module(name, jp_code[name], eu_code[name])
    calls = _propagate(modules)
    code = decomp.names({name: module.jp_side.text for name, module in modules.items()})
    names: dict[str, Any] = {}
    coverage: dict[str, Any] = {}
    for name, mod in modules.items():
        mapped = 0
        for address, symbol in sorted(code[name].items()):
            hit = mod.to_eu(address)
            if hit is None:
                continue
            mapped += 1
            eu_va, match = hit
            names[_hex(eu_va)] = {
                "name": demangle(symbol),
                "symbol": symbol,
                "how": match.how,
                "jp": _hex(address),
                "module": name,
            }
        hows = Counter(match.how for match in mod.matches.values())
        coverage[name] = {
            "jp_functions": len(mod.jp_side.functions),
            "eu_functions": len(mod.eu_side.functions),
            "matched": dict(sorted(hows.items())),
            "named": len(code[name]),
            "named_mapped": mapped,
        }
    coverage["calls"] = calls
    functions = {
        _hex(match.eu_start): {
            "jp": _hex(match.jp_start),
            "module": name,
            "how": match.how,
            "ratio": match.ratio,
        }
        for name, mod in modules.items()
        for match in sorted(mod.matches.values(), key=lambda match: match.eu_start)
    }
    return {
        "source": f"tclamb/mhp2g-decomp {decomp.commit}: ULJM-05500 code matched to ULES-01213",
        "names": names,
        "functions": functions,
        "data": _data(modules, decomp),
        "coverage": coverage,
    }


def write(table: dict[str, Any], path: Path | None = None) -> Path:
    path = path or symbols.names_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(table, indent=1) + "\n", encoding="utf-8")
    return path


def outbound(overlay: Overlay) -> Counter[int]:
    """Call sites by target of each jal from an em overlay out of its own code."""
    calls = (
        instruction
        for instruction in instructions(overlay, overlay.text.start, overlay.text.stop)
        if instruction.uniqueId == InstrId.cpu_jal
    )
    return Counter(
        target
        for target in (instruction.getInstrIndexAsVram() for instruction in calls)
        if target not in overlay.text
    )


def _hex(address: int) -> str:
    return f"0x{address:08X}"


def _owner(modules: dict[str, Module], caller: str, address: int, side: str) -> Module | None:
    """The module whose code `address` is, seen from code in `caller`."""
    for name in reach(caller):
        mod = modules[name]
        if address in (mod.jp_side if side == "jp" else mod.eu_side).text:
            return mod
    return None


def _propagate(modules: dict[str, Module]) -> dict[str, int]:
    """Match the callees of matched same-code pairs, call site by call site, until nothing
    changes; then count how many call sites of same-code pairs the matches agree with."""
    changed = True
    while changed:
        changed = False
        for mod in modules.values():
            for match in list(mod.matches.values()):
                for jp_target, eu_target in _callees(mod, match):
                    jp_module = _owner(modules, mod.name, jp_target, "jp")
                    eu_module = _owner(modules, mod.name, eu_target, "eu")
                    if (
                        jp_module is None
                        or jp_module is not eu_module
                        or jp_target in jp_module.matches
                        or eu_target in jp_module.taken
                    ):
                        continue
                    jp_function, eu_function = (
                        jp_module.jp_side.starts.get(jp_target),
                        jp_module.eu_side.starts.get(eu_target),
                    )
                    if jp_function is None or eu_function is None:
                        continue
                    # a site can call another function in EU (SJIS and UTF-8 variants)
                    if (ratio := similarity(jp_function, eu_function)) > MIN_RATIO:
                        jp_module.add(Match(jp_target, eu_target, "call", round(ratio, 3)))
                        changed = True
    stats: Counter[str] = Counter()
    for mod in modules.values():
        for match in mod.matches.values():
            for jp_target, eu_target in _callees(mod, match):
                jp_module = _owner(modules, mod.name, jp_target, "jp")
                hit = None if jp_module is None else jp_module.to_eu(jp_target)
                stats[
                    "unmatched" if hit is None else "agree" if hit[0] == eu_target else "disagree"
                ] += 1
    return dict(sorted(stats.items()))


def _callees(mod: Module, match: Match) -> list[tuple[int, int]]:
    """(JP target, EU target) at each call site of a same-code pair."""
    if not mod.same(match):
        return []
    jp_function, eu_function = (
        mod.jp_side.starts[match.jp_start],
        mod.eu_side.starts[match.eu_start],
    )
    return [
        (jp_target, eu_target)
        for (_, jp_target), (_, eu_target) in zip(
            mod.jp_side.calls(jp_function), mod.eu_side.calls(eu_function), strict=True
        )
    ]


def _data(modules: dict[str, Module], decomp: Decomp) -> dict[str, Any]:
    """Named data at the address each JP reference has in EU, from the lui/lo pairs of
    same-code pairs; `votes` is how many references agree, of `refs`."""
    spans = {name: _span(modules, name) for name in modules}
    seen: dict[tuple[str, int], Counter[int]] = defaultdict(Counter)
    for mod in modules.values():
        for match in mod.matches.values():
            if not mod.same(match):
                continue
            jp_pairs = mod.jp_side.pairs(mod.jp_side.starts[match.jp_start])
            eu_pairs = mod.eu_side.pairs(mod.eu_side.starts[match.eu_start])
            for key, jp_value in jp_pairs.items():
                owner = next((name for name in reach(mod.name) if jp_value in spans[name]), None)
                if key in eu_pairs and owner is not None:
                    seen[owner, jp_value][eu_pairs[key]] += 1
    named = decomp.names(spans)
    out = {}
    for (owner, jp_value), votes in sorted(seen.items()):
        symbol = named[owner].get(jp_value)
        if symbol is None or jp_value in modules[owner].jp_side.text:
            continue
        eu_value, vote_count = votes.most_common(1)[0]
        out[_hex(eu_value)] = {
            "name": demangle(symbol),
            "symbol": symbol,
            "jp": _hex(jp_value),
            "module": owner,
            "votes": vote_count,
            "refs": sum(votes.values()),
        }
    return out


def _span(modules: dict[str, Module], name: str) -> range:
    """Everything a module owns in JP memory: an overlay its image and bss; BOOT.BIN all below
    the overlays (its bss runs far past its image)."""
    img = modules[name].jp_image
    if isinstance(img, Overlay):
        return range(img.load, img.bss.stop)
    first = min(
        module.jp_image.base for module in modules.values() if isinstance(module.jp_image, Overlay)
    )
    return range(img.base, first)
