# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Render the hook table, hooks.toml, for hooks.cpp: hooks.gen.h names each row's id
(MHFU_HOOK_<NAME>) and declares the builders the rows name, and hooks.gen.inc holds the rows in
that order.

    python tools/hooks.py hooks.toml -o build/gen
"""

import argparse
import re
import tomllib
from dataclasses import dataclass, fields
from enum import IntEnum
from pathlib import Path
from typing import Any

from mhfu import addresses

KINDS = ("vtable", "word", "call", "detour")
WHENS = ("now", "quiet", "overlay_load")
CODES = ("data", "eboot", "overlay")
THREADS = ("game", "ai", "construction", "boot")
HEADER = Path(__file__).parents[1] / "include" / "mhfu" / "hooks.h"


def statuses(header: Path) -> dict[str, int]:
    """mhfu_hook_rc_t's members by name, MHFU_HOOK_ cut, each with the value header gives it;
    ValueError names a member without a decimal value."""
    enum = re.search(r"typedef enum \{(.*?)\} mhfu_hook_rc_t;", header.read_text("utf-8"), re.S)
    if enum is None:
        raise ValueError(f"{header} declares no mhfu_hook_rc_t")
    values = {}
    members = re.sub(r"/\*.*?\*/", "", enum.group(1), flags=re.S).split(",")
    for member in filter(str.strip, members):
        match = re.fullmatch(r"\s*MHFU_HOOK_(\w+)\s*=\s*(-?\d+)\s*", member)
        if match is None:
            raise ValueError(f"{header}: {member.strip()!r} is no MHFU_HOOK_<NAME> = <decimal>")
        values[match.group(1)] = int(match.group(2))
    return values


# what mhfu_hook_install returns (mhfu/hooks.h); a row's id is named apart from them and the count
Status = IntEnum("Status", statuses(HEADER))
RESERVED = (*Status.__members__, "COUNT")
# words a row of each kind displaces
DISPLACED = {"vtable": (0,), "call": (0,), "word": (1, 2), "detour": (2,)}


@dataclass(frozen=True)
class Wrap:
    """A wrapper shape (wrap.h): the helpers a site hands over, and whether the wrapper calls
    the original; one that does not runs the displaced words and resumes past them."""

    pre: bool
    post: bool
    call: bool


WRAPS = {
    "wrap.pre_call_post": Wrap(pre=True, post=True, call=True),
    "wrap.pre_call": Wrap(pre=True, post=False, call=True),
    "wrap.call_post": Wrap(pre=False, post=True, call=True),
    "wrap.call_only": Wrap(pre=False, post=False, call=True),
    "wrap.pre_detour": Wrap(pre=True, post=False, call=False),
}
# the stubs that are no wrap shape: the C builder (mhfu_hook_build_fn) hooks.cpp calls for each
BUILDERS = {
    "function": "mhfu_hook_function",
    "joint_fix": "mhfu_joint_fix_build",
    "em_vhook.ai": "mhfu_em_build_ai",
    "em_vhook.act": "mhfu_em_build_act",
    "em_vhook.events": "mhfu_em_build_events",
    "em_vhook.query": "mhfu_em_build_query",
}


@dataclass(frozen=True)
class Hook:
    """One row of hooks.toml; the file's header says what each field holds."""

    name: str
    site: str
    kind: str
    when: str
    code: str
    thread: str
    stub: str
    args: int
    module: str
    slot: str | None = None
    original: str | None = None
    callee: str | None = None
    displaced: tuple[int, ...] = ()
    jit_cold: str | None = None
    direct: str | None = None

    @property
    def symbol(self) -> str:
        return f"MHFU_HOOK_{self.name.upper()}"

    @property
    def field_site(self) -> bool:
        """The site is a struct field, whose value the installing site hands over."""
        return "." in self.site

    @property
    def word_count(self) -> int:
        """Words the patch writes."""
        return len(self.displaced) or 1

    @property
    def helpers(self) -> frozenset[str]:
        """The mhfu_hook_target_t fields a site hands over for this row: pre, post, call (a
        function run in the hooked one's place), base, and at (with cap and inputs, for a
        builder that builds in place)."""
        shape = WRAPS.get(self.stub)
        wanted = {
            "pre": bool(shape and shape.pre),
            "post": bool(shape and shape.post),
            "call": self.stub in ("wrap.call_only", "function"),
            "base": self.field_site,
            "at": self.stub in BUILDERS and self.stub != "function",
        }
        return frozenset(name for name, wants in wanted.items() if wants)


_FIELDS = frozenset(field.name for field in fields(Hook)) - {"name"}
_REQUIRED = _FIELDS - {"slot", "original", "callee", "displaced", "jit_cold", "direct"}


def _check(hook: Hook) -> None:
    for value, allowed in (
        (hook.kind, KINDS),
        (hook.when, WHENS),
        (hook.code, CODES),
        (hook.thread, THREADS),
    ):
        if value not in allowed:
            raise ValueError(f"{value!r} is not one of {allowed}")
    if len(hook.displaced) not in DISPLACED[hook.kind]:
        raise ValueError(f"a {hook.kind} row displaces {DISPLACED[hook.kind]} word(s)")
    if (hook.slot is None) == (hook.kind == "vtable"):
        raise ValueError("a slot belongs to vtable rows, and only to them")
    if (hook.callee is None) == (hook.kind == "call"):
        raise ValueError("a callee belongs to call rows, and only to them")
    if hook.original is not None:
        if hook.kind != "vtable":
            raise ValueError("an original belongs to vtable rows only")
        if hook.original not in addresses.table().addresses:
            raise ValueError(f"original {hook.original!r} is no addresses.toml key")
    shape = WRAPS.get(hook.stub)
    if shape is None and hook.stub not in BUILDERS:
        raise ValueError(f"stub {hook.stub!r} is no wrap shape and no builder")
    if hook.kind in ("call", "detour"):
        if shape is None or shape.call != (hook.kind == "call"):
            raise ValueError(f"a {hook.kind} row's stub is a wrap shape that fits it")
    elif shape is not None and (hook.kind == "word" or not shape.call):
        raise ValueError(f"a {hook.kind} row's stub is a builder or a wrap shape that calls")
    if hook.name.upper() in RESERVED or not hook.name.isidentifier() or not hook.name.islower():
        raise ValueError(f"a row name is a lower-case C identifier and not one of {RESERVED}")


def parse(data: dict[str, Any]) -> list[Hook]:
    """The rows of a parsed hooks.toml, in file order; ValueError names a malformed row."""
    if set(data) - {"hook"}:
        raise ValueError(f"unknown table(s) {sorted(set(data) - {'hook'})}")
    hooks = []
    for name, row in data.get("hook", {}).items():
        try:
            if set(row) - _FIELDS or _REQUIRED - set(row):
                raise ValueError(
                    f"unknown {sorted(set(row) - _FIELDS)}, missing {sorted(_REQUIRED - set(row))}"
                )
            hook = Hook(name=name, **{**row, "displaced": tuple(row.get("displaced", ()))})
            _check(hook)
        except ValueError as error:
            raise ValueError(f"hook.{name}: {error}") from None
        hooks.append(hook)
    return hooks


def load(path: Path) -> list[Hook]:
    """The rows of the hook table at `path`."""
    return parse(tomllib.loads(path.read_text(encoding="utf-8")))


def _symbol(key: str) -> str:
    """The addresses.gen.h name of an address key or of a STRUCT.FIELD offset."""
    return "MHFU_" + key.replace(".", "_")


def builder(hook: Hook) -> str:
    """The C function that builds the row's stub, or "0" for a wrap shape, which hooks.cpp
    builds itself."""
    return BUILDERS.get(hook.stub, "0")


def render_ids(hooks: list[Hook]) -> str:
    builders = sorted({builder(hook) for hook in hooks} - {"0"})
    lines = [
        "/* The hook table's ids and the builders its rows name, rendered from hooks.toml by",
        " * tools/hooks.py. */",
        "#ifndef MHFU_HOOKS_GEN_H",
        "#define MHFU_HOOKS_GEN_H",
        "",
        '#include "mhfu/hooks.h"',
        "",
        "enum {",
        *(f"    {hook.symbol}," for hook in hooks),
        "    MHFU_HOOK_COUNT",
        "};",
        "",
        "#ifdef __cplusplus",
        'extern "C" {',
        "#endif",
        *(f"mhfu_hook_build_fn {name};" for name in builders),
        "#ifdef __cplusplus",
        "}",
        "#endif",
        "",
        "#endif",
    ]
    return "\n".join(lines) + "\n"


# a row's helpers as hooks.cpp's flags
FLAGS = {
    "pre": "ROW_PRE",
    "post": "ROW_POST",
    "call": "ROW_FUNC",
    "base": "ROW_BASE",
    "at": "ROW_AT",
}


def _flags(hook: Hook) -> str:
    return " | ".join(flag for field, flag in FLAGS.items() if field in hook.helpers) or "0"


def render_rows(hooks: list[Hook]) -> str:
    """One initializer per row, in id order, for hooks.cpp's table of hook_row_t."""
    lines = ["/* The hook table's rows, rendered from hooks.toml by tools/hooks.py. */"]
    for hook in hooks:
        site = "0" if hook.field_site else _symbol(hook.site)
        slot, original, callee = (
            _symbol(key) if key else "0" for key in (hook.slot, hook.original, hook.callee)
        )
        words = ", ".join(f"0x{word:08X}u" for word in hook.displaced) or "0"
        lines.append(
            f'{{ "{hook.name}", ROW_{hook.kind.upper()}, WHEN_{hook.when.upper()}, '
            f"{hook.word_count}, {_flags(hook)}, {site}, {slot}, {original}, {callee}, "
            f"{{ {words} }}, {builder(hook)} }},"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("table", type=Path, help="hooks.toml")
    parser.add_argument("-o", "--out", type=Path, required=True, help="output directory")
    args = parser.parse_args(argv)
    hooks = load(args.table)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "hooks.gen.h").write_text(render_ids(hooks), encoding="utf-8")
    (args.out / "hooks.gen.inc").write_text(render_rows(hooks), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
