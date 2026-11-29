# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Write the framework family's module table, from the registry.

The family is the framework, then each module it carries (framework/modules/<m>) in registry
order.

    python tools/modules.py -o build/gen

writes modules.mk (MODULE_DIRS and DECLARATIONS, relative to framework/, for the Makefiles) and
modules.gen.inc (k_mhfu_modules: each member's id and version, which the PRX logs at boot).
Fails when two sources of one link group share a file name: a group links sorted by file name,
which keeps a file's place when it moves into a module.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from modkit_ci import lua_tool, registry
from modkit_ci.registry import Module, Registry

FRAMEWORK = Path(__file__).resolve().parents[1]
SOURCES = ("*.cpp", "*.S")  # what Makefile.psp compiles
# link group -> (the framework's own dir, the dir of it in each carried module)
LINK_GROUPS = {"core": ("src/core", "src"), "lua_host": ("mods/lua_host", "lua")}


def family(reg: Registry) -> tuple[Module, ...]:
    """The framework, then the modules it carries."""
    return (reg.get(lua_tool.FAMILY), *reg.carried(lua_tool.FAMILY))


def module_dirs(reg: Registry) -> list[str]:
    """The carried modules' dirs, relative to framework/."""
    framework = reg.get(lua_tool.FAMILY).path
    return [Path(module.path).relative_to(framework).as_posix() for module in family(reg)[1:]]


def check_link_groups(framework: Path, dirs: Sequence[str]) -> None:
    """Raise ValueError when two sources of one link group share a file name."""
    for group, (own, carried) in LINK_GROUPS.items():
        seen: dict[str, Path] = {}
        for source_dir in (own, *(f"{module_dir}/{carried}" for module_dir in dirs)):
            for pattern in SOURCES:
                for source in sorted((framework / source_dir).glob(pattern)):
                    other = seen.setdefault(source.name, source)
                    if other != source:
                        raise ValueError(
                            f"{group}: {other.relative_to(framework)} and "
                            f"{source.relative_to(framework)} share a file name"
                        )


def render_mk(reg: Registry) -> str:
    """modules.mk: the module dirs and the family's declaration files."""
    framework = reg.root / reg.get(lua_tool.FAMILY).path
    declarations = [path.relative_to(framework).as_posix() for path in lua_tool.declarations(reg)]
    return (
        "# The framework family, generated from the registry by tools/modules.py.\n"
        f"MODULE_DIRS  = {' '.join(module_dirs(reg))}\n"
        f"DECLARATIONS = {' '.join(declarations)}\n"
    )


def render_table(reg: Registry) -> str:
    """modules.gen.inc: k_mhfu_modules, one {id, version} row per family member."""
    rows = [f'    {{ "{module.name}", "{module.version}" }},' for module in family(reg)]
    lines = [
        "/* The framework family's modules, generated from the registry by tools/modules.py. */",
        "static const struct { const char *id; const char *version; } k_mhfu_modules[] = {",
        *rows,
        "};",
    ]
    return "\n".join(lines) + "\n"


def _write_if_changed(path: Path, text: str) -> None:
    # an unchanged table keeps its mtime, so bootstrap.cpp does not rebuild
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-o", "--out", type=Path, required=True, help="output directory")
    args = parser.parse_args(argv)
    reg = registry.load(FRAMEWORK.parent)
    check_link_groups(FRAMEWORK, module_dirs(reg))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "modules.mk").write_text(render_mk(reg), encoding="utf-8")
    _write_if_changed(args.out / "modules.gen.inc", render_table(reg))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
