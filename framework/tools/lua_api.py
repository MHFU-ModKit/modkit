# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Render the C side of the Lua API from the framework's declaration files (`*.d.lua`), as
`mhfu_sim.declarations` reads them, so completion and the registered table cannot disagree; and
the mods' sandbox from lua/sandbox.toml, as `mhfu_sim.sandbox` reads it for the simulator.

    python tools/lua_api.py lua/meta/mhfu.d.lua [more.d.lua ...] --sandbox lua/sandbox.toml \
        -o build/gen

writes lua_api.gen.h (the lb_<name> prototypes and MHFU_LUA_API_VERSION) and lua_api.gen.inc
(the function and constant tables, sorted by name, and the sandbox's lists, for the one file
that registers them).
"""

import argparse
from pathlib import Path

from mhfu_sim import sandbox
from mhfu_sim.declarations import Api, merge, parse
from mhfu_sim.sandbox import Sandbox


def render_header(api: Api) -> str:
    lines = [
        "/* The Lua API's C side, generated from the framework's declaration files by",
        " * tools/lua_api.py. */",
        "#ifndef MHFU_LUA_API_GEN_H",
        "#define MHFU_LUA_API_GEN_H",
        "",
        f"#define MHFU_LUA_API_VERSION {api.version}",
        "",
        *(f"int lb_{name}(lua_State *L);" for name in api.funcs),
        "",
        "#endif",
    ]
    return "\n".join(lines) + "\n"


def render_tables(api: Api) -> str:
    lines = [
        "/* mhfu's functions and constants, generated from the framework's declaration files",
        " * by tools/lua_api.py. Included by the one file that registers them. */",
        "static const luaL_Reg k_mhfu_funcs[] = {",
        *(f'    {{ "{name}", lb_{name} }},' for name in api.funcs),
        "    { 0, 0 },",
        "};",
        "",
        "static const struct { const char *name; lua_Integer value; } k_mhfu_consts[] = {",
    ]
    for constant in api.consts:
        value = f"(lua_Integer)({constant.symbol})" if constant.symbol else constant.literal
        lines.append(f'    {{ "{constant.name}", {value} }},')
    lines += ["    { 0, 0 },", "};", ""]
    for constant in api.consts:
        if constant.symbol:
            lines.append(
                f"static_assert((int32_t)({constant.symbol}) == (int32_t)({constant.literal}), "
                f'"declared as mhfu.{constant.name} = {constant.literal}");'
            )
    return "\n".join(lines) + "\n"


def render_sandbox(box: Sandbox) -> str:
    """The libraries lua_host opens, in order, and the globals it then removes."""
    lines = [
        "/* The mods' sandbox, generated from lua/sandbox.toml by tools/lua_api.py: the standard",
        " * libraries lua_host opens, in order, then the base library's globals it removes. */",
        "static const luaL_Reg k_sandbox_libs[] = {",
        *(f'    {{ "{lib}", luaopen_{"base" if lib == "_G" else lib} }},' for lib in box.libs),
        "    { 0, 0 },",
        "};",
        "",
        "static const char *const k_sandbox_removed[] = {",
        *(f'    "{name}",' for name in box.removed),
        "    0,",
        "};",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("decls", type=Path, nargs="+", metavar="decl")
    parser.add_argument("--sandbox", type=Path, required=True, help="lua/sandbox.toml")
    parser.add_argument("-o", "--out", type=Path, required=True, help="output directory")
    args = parser.parse_args(argv)
    apis = []
    for decl in args.decls:
        try:
            apis.append(parse(decl.read_text(encoding="utf-8")))
        except ValueError as error:
            raise ValueError(f"{decl}: {error}") from None
    api = merge(apis)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "lua_api.gen.h").write_text(render_header(api), encoding="utf-8")
    tables = render_tables(api) + "\n" + render_sandbox(sandbox.load(args.sandbox))
    (args.out / "lua_api.gen.inc").write_text(tables, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
