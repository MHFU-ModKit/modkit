# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Render the hook table, hooks.toml, for hooks.cpp: hooks.gen.h names each row's id
(MHFU_HOOK_<NAME>) and hooks.gen.inc holds the rows in that order.

    python tools/hooks.py hooks.toml -o build/gen
"""

import argparse
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

KINDS = ("vtable", "word", "call", "detour")
WHENS = ("now", "quiet", "overlay_load")
CODES = ("data", "eboot", "overlay")
THREADS = ("game", "ai", "construction", "boot")
# what mhfu/hooks.h already calls MHFU_HOOK_<NAME>
RESERVED = ("OK", "CONFLICT", "NOSPACE", "BADARG", "COUNT")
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


_FIELDS = frozenset(field.name for field in fields(Hook)) - {"name"}
_REQUIRED = _FIELDS - {"slot", "callee", "displaced", "jit_cold", "direct"}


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
    if hook.kind in ("call", "detour"):
        shape = WRAPS.get(hook.stub)
        if shape is None or shape.call != (hook.kind == "call"):
            raise ValueError(f"a {hook.kind} row's stub is a wrap shape that fits it")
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


def render_ids(hooks: list[Hook]) -> str:
    lines = [
        "/* The hook table's ids, rendered from hooks.toml by tools/hooks.py. */",
        "#ifndef MHFU_HOOKS_GEN_H",
        "#define MHFU_HOOKS_GEN_H",
        "",
        "enum {",
        *(f"    {hook.symbol}," for hook in hooks),
        "    MHFU_HOOK_COUNT",
        "};",
        "",
        "#endif",
    ]
    return "\n".join(lines) + "\n"


def _flags(hook: Hook) -> str:
    shape = WRAPS[hook.stub] if hook.kind in ("call", "detour") else Wrap(False, False, False)
    flags = [
        flag
        for flag, wanted in (
            ("ROW_PRE", shape.pre),
            ("ROW_POST", shape.post),
            ("ROW_BASE", hook.field_site),
        )
        if wanted
    ]
    return " | ".join(flags) or "0"


def render_rows(hooks: list[Hook]) -> str:
    """One initializer per row, in id order, for hooks.cpp's table of hook_row_t."""
    lines = ["/* The hook table's rows, rendered from hooks.toml by tools/hooks.py. */"]
    for hook in hooks:
        site = "0" if hook.field_site else _symbol(hook.site)
        slot = _symbol(hook.slot) if hook.slot else "0"
        callee = _symbol(hook.callee) if hook.callee else "0"
        words = ", ".join(f"0x{word:08X}u" for word in hook.displaced) or "0"
        lines += [
            f"/* {hook.name} */",
            f"{{ ROW_{hook.kind.upper()}, WHEN_{hook.when.upper()}, {hook.word_count}, "
            f"{_flags(hook)}, {site}, {slot}, {callee}, {{ {words} }} }},",
        ]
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
