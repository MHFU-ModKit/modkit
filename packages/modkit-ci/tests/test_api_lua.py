# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Lua API model from doc JSON and the break and doc rules."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest
from mhfu_sim.declarations import block_fences, examples, parse
from modkit_ci import api_lua, luals, registry
from modkit_ci.api_lua import Alias, Class, Const, Field, Func, LuaApi, Param

FIXTURE = Path(__file__).parent / "fixtures" / "lua"
FAMILY = Path(__file__).parent / "fixtures" / "family"
REPO = Path(__file__).resolve().parents[3]
DIRS = ["meta", "lib"]


def _fixture_api(dirs: list[str] = DIRS) -> LuaApi:
    doc = json.loads((FIXTURE / "doc.json").read_text(encoding="utf-8"))
    return api_lua.model(doc, FIXTURE, dirs)


def test_funcs_ordered() -> None:
    names = [(func.file, func.line, func.name) for func in _fixture_api().funcs]
    assert names == sorted(names)
    assert [func.name for func in _fixture_api().funcs] == [
        "fx.helper",
        "fx.add",
        "fx.pair",
        "fx.bare",
    ]


def test_params_and_returns() -> None:
    add = {func.name: func for func in _fixture_api().funcs}["fx.add"]
    assert add.params == (
        Param("a", "integer", False, "first operand"),
        Param("b", "integer", True, "second operand"),
    )
    assert add.returns == ("integer",)
    assert (add.file, add.line) == ("meta/fx.d.lua", 31)


def test_multiple_returns_and_bare() -> None:
    funcs = {func.name: func for func in _fixture_api().funcs}
    assert funcs["fx.pair"].returns == ("integer", "integer")
    assert funcs["fx.bare"].desc == "" and funcs["fx.bare"].returns == ()


def test_example_split_from_desc() -> None:
    add = {func.name: func for func in _fixture_api().funcs}["fx.add"]
    assert add.desc == "Adds a to b."
    assert add.examples == ("local n = fx.add(1)",)


def test_example_blank_lines_and_two_fences() -> None:
    block = ["---Does it.", "---```lua", "---local a = 1", "---", "---use(a)", "---```"]
    block += ["---```lua", "---b()", "---```", "---@return true"]
    assert tuple(block_fences(block)) == ("local a = 1\n\nuse(a)", "b()")


def test_type_block_is_prose_not_example() -> None:
    raw = "Does it.\n\n```lua\nreturn:\n    | true\n```"
    assert api_lua._prose(raw) == "Does it."


@pytest.mark.parametrize("block", [["---```lua", "---x"], ["---```"]])
def test_unbalanced_fence_raises(block: list[str]) -> None:
    with pytest.raises(ValueError, match="fence|closed"):
        block_fences(block)


def test_examples_come_from_source(tmp_path: Path) -> None:
    src = ["---Doc.", "---```lua", "---f()", "---```", "---@return true", "function m.f() end"]
    src += ["", "---Doc.", "---@return true", "function m.g() end"]
    (tmp_path / "a.lua").write_text("\n".join(src), encoding="utf-8")
    cache: dict[str, list[str]] = {}
    assert api_lua._examples(tmp_path, "a.lua", 6, cache) == ("f()",)
    assert api_lua._examples(tmp_path, "a.lua", 10, cache) == ()


def test_consts_values_from_source() -> None:
    consts = {const.name: const for const in _fixture_api().consts}
    assert consts["fx.api_version"].value == "3"
    assert consts["fx.MAX"] == Const("fx.MAX", "8", "The item limit.", "meta/fx.d.lua", 15)
    assert consts["fx.MODE"].value == "{ A = 1, B = 2, }"


def test_classes_and_fields() -> None:
    classes = {cls.name: cls for cls in _fixture_api().classes}
    assert set(classes) == {"fx", "fx.Opts"}
    assert classes["fx"].fields == (
        Field("count", "integer", False, "how many"),
        Field("label", "string", True, "optional label"),
    )
    assert Field("name", "string", True, "the name") in classes["fx.Opts"].fields
    assert classes["fx.Opts"].desc == "Options of a call."


def test_dir_filter() -> None:
    assert "fx.outside" not in {func.name for func in _fixture_api().funcs}
    narrow = _fixture_api(["lib"])
    assert [func.name for func in narrow.funcs] == ["fx.helper"]
    assert narrow.classes == () and narrow.consts == ()
    assert "fx.outside" in {func.name for func in _fixture_api(["other"]).funcs}


def test_literal_values() -> None:
    assert api_lua._literal("{ A = 1, B = 0x2F, C = 'x', D = true }")
    assert not api_lua._literal("{ A = M.A }")
    assert not api_lua._literal("M.entity or {}")


# rules -------------------------------------------------------------------------------------


def test_alias_read_from_source() -> None:
    assert _fixture_api().aliases == (
        Alias(
            "fx.Mode",
            '"first"|"second"|"third"|"fourth"|"fifth"|"sixth"',
            "The run modes, more than LuaLS lists by default.",
            "meta/fx.d.lua",
            47,
        ),
    )


def test_field_keeps_alias_name() -> None:
    classes = {cls.name: cls for cls in _fixture_api().classes}
    assert Field("mode", "(fx.Mode)", True, "how it runs") in classes["fx.Opts"].fields


def _make_func(
    name: str = "m.f",
    params: tuple[Param, ...] = (),
    returns: tuple[str, ...] = (),
    **overrides: object,
) -> Func:
    base = {"desc": "d", "examples": ("x",), "file": "a.lua", "line": 1}
    return Func(name, params, returns, **{**base, **overrides})  # type: ignore[arg-type]


def _api(
    funcs: tuple[Func, ...] = (),
    consts: tuple[Const, ...] = (),
    classes: tuple[Class, ...] = (),
    aliases: tuple[Alias, ...] = (),
) -> LuaApi:
    return LuaApi(funcs, consts, classes, aliases)


def _make_const(name: str, value: str, desc: str = "d") -> Const:
    return Const(name, value, desc, "a.lua", 1)


def _make_class(name: str, *fields: Field, desc: str = "d") -> Class:
    return Class(name, fields, desc, "a.lua", 1)


def _kinds(base: LuaApi, head: LuaApi) -> list[tuple[str, str]]:
    return [(finding.kind, finding.message) for finding in api_lua.diff("m", base, head)]


def _breaks(base: LuaApi, head: LuaApi) -> list[str]:
    return [message for kind, message in _kinds(base, head) if kind == "break"]


def test_no_change_is_clean() -> None:
    api = _api(
        (_make_func(params=(Param("a", "integer", False, ""),)),),
        (_make_const("m.X", "1"),),
        (_make_class("m.K"),),
    )
    assert _kinds(api, api) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (_api((_make_func(),)), _api()),
        (_api(consts=(_make_const("m.X", "1"),)), _api()),
        (_api(classes=(_make_class("m.K"),)), _api()),
        (
            _api(classes=(_make_class("m.K", Field("n", "integer", False, "")),)),
            _api(classes=(_make_class("m.K"),)),
        ),
        (
            _api((_make_func(params=(Param("a", "integer", False, ""),)),)),
            _api((_make_func(params=(Param("a", "string", False, ""),)),)),
        ),
        (
            _api((_make_func(params=(Param("a", "integer", True, ""),)),)),
            _api((_make_func(params=(Param("a", "integer", False, ""),)),)),
        ),
        (_api((_make_func(),)), _api((_make_func(params=(Param("a", "integer", False, ""),)),))),
        (_api((_make_func(returns=("integer",)),)), _api((_make_func(),))),
        (_api((_make_func(returns=("integer",)),)), _api((_make_func(returns=("string",)),))),
        (_api(consts=(_make_const("m.X", "1"),)), _api(consts=(_make_const("m.X", "2"),))),
        (
            _api(classes=(_make_class("m.K", Field("n", "integer", False, "")),)),
            _api(classes=(_make_class("m.K", Field("n", "string", False, "")),)),
        ),
        (
            _api(classes=(_make_class("m.K", Field("n", "integer", False, "")),)),
            _api(classes=(_make_class("m.K", Field("n", "integer", True, "")),)),
        ),
        (
            _api((_make_func(params=(Param("fn", "fun(ev: integer)", False, ""),)),)),
            _api((_make_func(params=(Param("fn", "fun(ev: string)", False, ""),)),)),
        ),
    ],
    ids=[
        "func removed",
        "const removed",
        "class removed",
        "field removed",
        "param type",
        "optional to required",
        "required param added",
        "return removed",
        "return type",
        "const value",
        "field type",
        "field optional",
        "callback param type",
    ],
)
def test_breaks(old: LuaApi, new: LuaApi) -> None:
    assert _breaks(old, new)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (_api((_make_func(),)), _api((_make_func(params=(Param("a", "integer", True, ""),)),))),
        (_api((_make_func(),)), _api((_make_func(), _make_func("m.g")))),
        (
            _api(classes=(_make_class("m.K"),)),
            _api(classes=(_make_class("m.K", Field("n", "integer", False, "")),)),
        ),
        (
            _api((_make_func(returns=("integer",)),)),
            _api((_make_func(returns=("integer", "string")),)),
        ),
        (
            _api(consts=(_make_const("m.api_version", "1"),)),
            _api(consts=(_make_const("m.api_version", "2"),)),
        ),
        (
            _api(consts=(_make_const("m.T", "{ A = M.A }"),)),
            _api(consts=(_make_const("m.T", "{ A = M.B }"),)),
        ),
        (
            _api((_make_func(params=(Param("a", "integer", False, ""),)),)),
            _api((_make_func(params=(Param("z", "integer", False, ""),)),)),
        ),
        (
            _api((_make_func(params=(Param("fn", "fun(ev: integer, n?: integer)", False, ""),)),)),
            _api(
                (
                    _make_func(
                        params=(Param("fn", "fun(event: integer, count?: integer)", False, ""),)
                    ),
                )
            ),
        ),
    ],
    ids=[
        "trailing optional",
        "new function",
        "new field",
        "new return",
        "api_version",
        "non-literal const",
        "param renamed",
        "callback param renamed",
    ],
)
def test_not_breaks(old: LuaApi, new: LuaApi) -> None:
    assert _breaks(old, new) == []


@pytest.mark.parametrize(
    ("type_", "caller"),
    [
        (
            "fun(ctx: mhfu.SlotCtx, cur: integer):integer",
            "fun(_: mhfu.SlotCtx, _: integer):integer",
        ),
        ("fun(n?: integer, ...: any)", "fun(_?: integer, ...: any)"),
        ("fun(cb: fun(ev: integer))|nil", "fun(_: fun(_: integer))|nil"),
        ("fun(t: { a: integer, b: string })", "fun(_: { a: integer, b: string })"),
        ("table<string, integer>", "table<string, integer>"),
    ],
)
def test_caller_type_blanks_only_fun_params(type_: str, caller: str) -> None:
    assert api_lua._caller_type(type_) == caller


def test_doc_rules_on_new_items() -> None:
    base = _api()
    head = _api(
        (_make_func("m.a", desc=""), _make_func("m.b", examples=()), _make_func("m.ok")),
        (_make_const("m.X", "1", desc=""),),
        (_make_class("m.K", desc=""),),
        (Alias("m.Mode", '"a"|"b"', "", "a.lua", 1),),
    )
    docs = {message for kind, message in _kinds(base, head) if kind == "doc"}
    assert docs == {
        "function m.a has no description",
        "function m.b has no example",
        "constant m.X has no description",
        "class m.K has no description",
        "alias m.Mode has no description",
    }


def test_alias_change_and_removal_are_breaks() -> None:
    mode = Alias("m.Mode", '"a"|"b"', "Modes.", "a.lua", 1)
    kind = Alias("m.Kind", "integer", "Kinds.", "a.lua", 2)
    wider = Alias("m.Mode", '"a"|"b"|"c"', "Modes.", "a.lua", 1)
    assert _breaks(_api(aliases=(mode, kind)), _api(aliases=(wider,))) == [
        'alias m.Mode type "a"|"b" -> "a"|"b"|"c"',
        "alias m.Kind removed",
    ]


def test_removed_param_is_break() -> None:
    old = _api(
        (_make_func(params=(Param("a", "integer", False, ""), Param("b", "integer", True, ""))),)
    )
    new = _api((_make_func(params=(Param("a", "integer", False, ""),)),))
    assert _breaks(old, new) == ["m.f: param 2 (b) removed"]


def test_trailing_optional_param_added_is_not_break() -> None:
    old = _api((_make_func(params=(Param("a", "integer", False, ""),)),))
    new = _api(
        (_make_func(params=(Param("a", "integer", False, ""), Param("b", "integer", True, ""))),)
    )
    assert _breaks(old, new) == []


@pytest.mark.parametrize(
    ("type_", "breaks"),
    [
        ("{ a: integer?, b: { c: string, d: string }, e: string? }", False),
        ("{ b: { c: string, d: string }, a: integer? }", False),
        ("{ a: integer?, b: { c: string, d: string }, e: string }", True),
        ("{ a: integer? }", True),
        ("{ a: string?, b: { c: string, d: string } }", True),
        ("table", True),
    ],
    ids=["optional", "order", "required", "removed", "type", "no_fields"],
)
def test_a_table_parameter_may_gain_what_is_optional(type_: str, breaks: bool) -> None:
    old = "{ a: integer?, b: { c: string, d: string } }"
    apis = [_api((_make_func(params=(Param("t", one, False, ""),)),)) for one in (old, type_)]
    assert bool(_breaks(*apis)) is breaks


def test_doc_rule_example_removed() -> None:
    kinds = _kinds(_api((_make_func(),)), _api((_make_func(examples=()),)))
    assert kinds == [("doc", "m.f: example removed")]


def test_old_undocumented_not_flagged() -> None:
    old = _api((_make_func(desc="", examples=()),))
    assert _kinds(old, old) == []


def test_warning_when_version_stays() -> None:
    version = _make_const("m.api_version", "5")
    kinds = _kinds(
        _api((_make_func(),), (version,)), _api((_make_func(), _make_func("m.g")), (version,))
    )
    assert [kind for kind, _ in kinds] == ["warning"]


def test_no_warning_when_version_rises() -> None:
    old = _api((_make_func(),), (_make_const("m.api_version", "5"),))
    new = _api((_make_func(), _make_func("m.g")), (_make_const("m.api_version", "6"),))
    assert _kinds(old, new) == []


def test_no_warning_without_declaration_change() -> None:
    old = _api((_make_func(),), (_make_const("m.api_version", "5"),))
    new = _api((_make_func(desc="better"),), (_make_const("m.api_version", "5"),))
    assert _kinds(old, new) == []


def test_finding_location() -> None:
    new = _make_func(params=(Param("a", "integer", False, ""),), file="x/y.lua", line=7)
    (finding,) = api_lua.diff("m", _api((_make_func(),)), _api((new,)))
    assert (finding.module, finding.path, finding.line) == ("m", "x/y.lua", 7)


def test_check_skips_module_without_lua(registry_root: Path) -> None:
    alpha = registry.load(registry_root).get("alpha")
    assert api_lua.check(alpha, registry_root, registry_root) == []


# the framework family: one API over the framework and the modules it carries ----------------

CORE_DECLARATION = "framework/lua/meta/core.d.lua"
FIRST_DECLARATION = "framework/modules/mod-a/lua/meta/a.d.lua"
SECOND_DECLARATION = "framework/modules/mod-b/lua/meta/b.d.lua"
MOVE_BLOCK = """---Moves the core.
---
---```lua
---mhfu.core_move(1)
---```
---@param step integer
function mhfu.core_move(step) end
"""
A_ONE_BLOCK = """---Does the first thing of module A.
---
---```lua
---mhfu.a_one(1)
---```
---@param value integer
function mhfu.a_one(value) end
"""
NEW_NO_EXAMPLE = """
---Does the second thing of module B.
---@param value integer
function mhfu.b_two(value) end
"""


def _fake_load(root: Path, dirs: Sequence[str]) -> LuaApi:
    """The declaration files under `dirs` as a model, parsed by the framework's own parser."""
    funcs: list[Func] = []
    consts: list[Const] = []
    for directory in dirs:
        for path in sorted((root / directory).glob("*.d.lua")):
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(root).as_posix()
            parsed, found = parse(text), examples(text)
            for name in parsed.funcs:
                args = re.search(rf"function mhfu\.{name}\((.*)\) end", text)
                params = tuple(
                    Param(arg.strip(), "any", False, "")
                    for arg in (args[1] if args else "").split(",")
                    if arg.strip()
                )
                funcs.append(
                    Func(f"mhfu.{name}", params, (), "d", tuple(found.get(name, ())), rel, 1)
                )
            consts += [
                Const(f"mhfu.{const.name}", const.literal, "d", rel, 1) for const in parsed.consts
            ]
    return LuaApi(tuple(funcs), tuple(consts), ())


class Trees:
    """A base and a head copy of the fixture family."""

    def __init__(self, tmp_path: Path) -> None:
        self.base, self.head = tmp_path / "base", tmp_path / "head"
        shutil.copytree(FAMILY, self.base)
        shutil.copytree(FAMILY, self.head)
        self.reg = registry.load(self.head)

    def edit(self, rel: str, old: str, new: str) -> None:
        """Replace `old` by `new` in a head file."""
        path = self.head / rel
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def findings(self, name: str) -> list[tuple[str, str]]:
        """(kind, message) of the module's findings, head against base."""
        found = api_lua.check(self.reg.get(name), self.base, self.head)
        return [(finding.kind, finding.message) for finding in found]


@pytest.fixture
def trees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Trees:
    monkeypatch.setattr(api_lua, "load", _fake_load)
    return Trees(tmp_path)


MODULES = ("framework", "mod-a", "mod-b")


def test_family_unchanged_is_clean(trees: Trees) -> None:
    assert [trees.findings(name) for name in MODULES] == [[], [], []]


def test_family_function_moving_between_files_is_not_a_change(trees: Trees) -> None:
    trees.edit(CORE_DECLARATION, MOVE_BLOCK, "")
    trees.edit(
        FIRST_DECLARATION,
        "function mhfu.a_one(value) end\n",
        "function mhfu.a_one(value) end\n" + MOVE_BLOCK,
    )
    assert [trees.findings(name) for name in MODULES] == [[], [], []]


def test_family_removal_is_owned_by_the_file_of_the_function(trees: Trees) -> None:
    trees.edit(FIRST_DECLARATION, A_ONE_BLOCK, "")
    assert trees.findings("mod-b") == []
    assert [kind for kind, _ in trees.findings("framework")] == []
    assert ("break", "function mhfu.a_one removed") in trees.findings("mod-a")


def test_family_new_function_without_example_is_a_doc_finding_there(trees: Trees) -> None:
    trees.edit(
        SECOND_DECLARATION,
        "function mhfu.b_one(value) end\n",
        "function mhfu.b_one(value) end\n" + NEW_NO_EXAMPLE,
    )
    assert ("doc", "function mhfu.b_two has no example") in trees.findings("mod-b")
    assert trees.findings("framework") == [] and trees.findings("mod-a") == []


def test_family_version_warning_follows_own_declarations(trees: Trees) -> None:
    trees.edit(
        SECOND_DECLARATION,
        "function mhfu.b_one(value) end\n",
        "function mhfu.b_one(value, extra) end\n",
    )
    warning = ("warning", "declarations changed but api_version is still 1")
    assert warning in trees.findings("mod-b")
    assert trees.findings("framework") == [] and trees.findings("mod-a") == []


def test_family_version_rise_covers_every_module(trees: Trees) -> None:
    trees.edit(
        SECOND_DECLARATION,
        "function mhfu.b_one(value) end\n",
        "function mhfu.b_one(value, extra) end\n",
    )
    trees.edit(CORE_DECLARATION, "mhfu.api_version = 1", "mhfu.api_version = 2")
    assert not [kind for kind, _ in trees.findings("mod-b") if kind == "warning"]


def test_family_dir_missing_in_base_loads_nothing(trees: Trees) -> None:
    shutil.rmtree(trees.base / "framework/modules/mod-b")
    found = trees.findings("mod-b")
    assert ("doc", "function mhfu.b_one has no example") not in found
    assert [kind for kind, _ in found if kind == "break"] == []


def test_real_family_move_is_clean(trees: Trees, monkeypatch: pytest.MonkeyPatch) -> None:
    _need_luals()
    monkeypatch.undo()
    trees.edit(CORE_DECLARATION, MOVE_BLOCK, "")
    trees.edit(
        FIRST_DECLARATION,
        "function mhfu.a_one(value) end\n",
        "function mhfu.a_one(value) end\n" + MOVE_BLOCK,
    )
    assert [trees.findings(name) for name in MODULES] == [[], [], []]


# integration: needs the real LuaLS ---------------------------------------------------------


def _need_luals() -> None:
    try:
        luals.binary(lambda url: (_ for _ in ()).throw(OSError("offline")))
    except luals.LualsMissing:
        pytest.skip("LuaLS is not installed")


def test_real_doc_matches_fixture() -> None:
    _need_luals()
    assert api_lua.load(FIXTURE, DIRS) == _fixture_api()


def test_real_load_covers_registration_parser() -> None:
    _need_luals()
    text = (REPO / "framework/lua/meta/mhfu.d.lua").read_text(encoding="utf-8")
    parsed = parse(text)
    api = api_lua.load(REPO, ["framework/lua/meta", "framework/lua/lib"])
    funcs = {func.name for func in api.funcs}
    consts = {const.name for const in api.consts}
    assert [func for func in parsed.funcs if f"mhfu.{func}" not in funcs] == []
    assert [const.name for const in parsed.consts if f"mhfu.{const.name}" not in consts] == []
    assert api_lua._version(api) is not None


def test_real_check_against_itself() -> None:
    _need_luals()
    module = registry.load(REPO).get("framework")
    assert [finding for finding in api_lua.check(module, REPO, REPO) if finding.kind != "doc"] == []


def test_real_examples_match_lua_api() -> None:
    _need_luals()
    text = (REPO / "framework/lua/meta/mhfu.d.lua").read_text(encoding="utf-8")
    want = {f"mhfu.{name}": len(found) for name, found in examples(text).items()}
    api = api_lua.load(REPO, ["framework/lua/meta", "framework/lua/lib"])
    got = {func.name: len(func.examples) for func in api.funcs if func.examples}
    assert {name: count for name, count in got.items() if name.startswith("mhfu.")} == want
