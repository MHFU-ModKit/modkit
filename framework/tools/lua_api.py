# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Render the C side of the Lua API from the framework's declaration files (`*.d.lua`), as
`mhfu_sim.declarations` reads them, so completion and the registered table cannot disagree; the
host's constants from lua/host.toml, as `mhfu_sim.hostconfig` reads them for the simulator; and
the prelude the PRX embeds.

    python tools/lua_api.py lua/meta/mhfu.d.lua [more.d.lua ...] --host lua/host.toml -o build/gen
    python tools/lua_api.py --prelude lua/lib/_prelude.lua -o build/gen

The first writes lua_api.gen.h (the lb_<name> prototypes and MHFU_LUA_API_VERSION),
lua_api.gen.inc (the function and constant tables, sorted by name, and the sandbox's lists, for
the one file that registers them) and host.gen.h (the host's constants as defines). The second
writes prelude.lua.
"""

import argparse
from pathlib import Path

from mhfu_sim import files, hostconfig
from mhfu_sim.declarations import Api, merge, parse
from mhfu_sim.hostconfig import HostConfig, Sandbox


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
        "/* The mods' sandbox, generated from lua/host.toml by tools/lua_api.py: the standard",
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


def render_defines(config: HostConfig) -> str:
    """The host's constants as MHFU_HOST_* defines, and the package fields require drops."""
    dropped = ", ".join(f'"{name}"' for name in config.sandbox.package_removed)
    lines = [
        "/* The host's constants, generated from lua/host.toml by tools/lua_api.py. */",
        "#ifndef MHFU_HOST_GEN_H",
        "#define MHFU_HOST_GEN_H",
        "",
        f"#define MHFU_HOST_LOG_LINE {config.log.line}",
        f"#define MHFU_HOST_LOG_HELD {config.log.held}",
        f'#define MHFU_HOST_MODS_DIR "{config.scripts.mods_dir}"',
        f"#define MHFU_HOST_NAME_CAP {config.scripts.name_cap}",
        f"#define MHFU_HOST_PASS_MS {config.worker.pass_ms}",
        f"#define MHFU_HOST_TICK_PASSES {config.worker.tick_passes}",
        f"#define MHFU_HOST_ROAM_SETTLED {config.worker.roam_settled}",
        f"#define MHFU_HOST_ENTITIES_LISTED {config.bindings.entities_listed}",
        f"#define MHFU_HOST_PACKAGE_REMOVED {dropped}",
        f"#define MHFU_HOST_ENGAGED_THRESHOLD {config.entity.engaged_threshold!r}f",
        f"#define MHFU_HOST_ENGAGED_VALUE {config.entity.engaged_value!r}f",
        f"#define MHFU_HOST_AGGRO_AI_STATE {config.entity.aggro_ai_state}",
        f"#define MHFU_HOST_AGGRO_TARGET_ACQUIRED {config.entity.aggro_target_acquired}",
        "",
        "#endif",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("decls", type=Path, nargs="*", metavar="decl")
    parser.add_argument("--host", type=Path, help="lua/host.toml, with the declarations")
    parser.add_argument("--prelude", type=Path, help="lua/lib/_prelude.lua")
    parser.add_argument("-o", "--out", type=Path, required=True, help="output directory")
    args = parser.parse_args(argv)
    if bool(args.decls) != bool(args.host):
        parser.error("the declarations and --host come together")
    if not args.decls and not args.prelude:
        parser.error("nothing to render")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.prelude:
        (args.out / "prelude.lua").write_bytes(files.embedded_prelude(args.prelude).encode())
    if not args.decls:
        return 0
    apis = []
    for decl in args.decls:
        try:
            apis.append(parse(decl.read_text(encoding="utf-8")))
        except ValueError as error:
            raise ValueError(f"{decl}: {error}") from None
    api = merge(apis)
    config = hostconfig.load(args.host)
    (args.out / "lua_api.gen.h").write_text(render_header(api), encoding="utf-8")
    tables = render_tables(api) + "\n" + render_sandbox(config.sandbox)
    (args.out / "lua_api.gen.inc").write_text(tables, encoding="utf-8")
    (args.out / "host.gen.h").write_text(render_defines(config), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
