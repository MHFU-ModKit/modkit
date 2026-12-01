# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_sim import files
from mhfu_sim.declarations import (
    Typed,
    alternatives,
    examples,
    fun_params,
    merge,
    merge_types,
    parse,
    split_type,
    types,
)
from mhfu_sim.testing import DECLARATION, MODULE_DECLARATION


def test_parses_functions_and_constants() -> None:
    api = parse(DECLARATION)
    assert api.version == 3
    assert api.funcs == ("read_u8",)
    assert [(constant.name, constant.value, constant.symbol) for constant in api.consts] == [
        ("api_version", 3, None),
        ("CTRL_UP", 0x10, "PSP_CTRL_UP"),
    ]


@pytest.mark.parametrize(
    ("decl", "error"),
    [
        (DECLARATION.replace("---Reads a byte.\n", ""), "no doc line"),
        (DECLARATION + "\n---Again.\nfunction mhfu.read_u8(addr) end\n", "declared twice"),
    ],
)
def test_rejects(decl: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        parse(decl)


VERSIONED = MODULE_DECLARATION.replace("EM_MAX = 8 -- MHFU_EM_MAX", "api_version = 4")


def test_merge_sorts_by_name() -> None:
    api = merge([parse(DECLARATION), parse(MODULE_DECLARATION)])
    assert parse(MODULE_DECLARATION).version is None
    assert (api.version, api.funcs) == (3, ("em_play", "read_u8"))
    assert [constant.name for constant in api.consts] == ["CTRL_UP", "EM_MAX", "api_version"]


@pytest.mark.parametrize(
    ("decls", "error"),
    [
        (
            [DECLARATION, DECLARATION.replace("mhfu.api_version = 3", "mhfu.other = 3")],
            "read_u8 is declared",
        ),
        ([DECLARATION, VERSIONED], "api_version is declared"),
        ([MODULE_DECLARATION], "api_version is not declared"),
    ],
)
def test_merge_rejects(decls: list[str], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        merge([parse(decl) for decl in decls])


EXAMPLE = """---Reads a byte.
---
---```lua
---local x = mhfu.read_u8(0)
---
---if x then mhfu.log("x") end
---```
---@param addr integer
function mhfu.read_u8(addr) end
"""


def test_examples_by_function() -> None:
    twice = EXAMPLE.replace("---@param", "---```lua\n---mhfu.read_u8(1)\n---```\n---@param")
    assert examples(EXAMPLE) == {
        "read_u8": ['local x = mhfu.read_u8(0)\n\nif x then mhfu.log("x") end']
    }
    assert [example.strip() for example in examples(twice)["read_u8"]][1] == "mhfu.read_u8(1)"
    assert examples(DECLARATION) == {}


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (EXAMPLE.replace("---```\n", "\n", 1), "not closed"),
        (EXAMPLE.rsplit("---@param", 1)[0].replace("---```\n", ""), "not closed"),
        (EXAMPLE.replace("function mhfu.read_u8(addr) end", "mhfu.X = 1"), "not a function"),
        (EXAMPLE.replace("---@param addr integer\n", "\n"), "not a function"),
        (EXAMPLE + "---```\n", "without an opening"),
        (EXAMPLE + "---```lua\n---x\n---```\n", "no function"),
    ],
)
def test_examples_reject(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        examples(text)


TYPED = """---Sets a size.
---@param ent integer
---@param size? number scale, 1 by default
---@param opts {size?: number, char?: integer} size 1 unless given
---@return integer|nil old
---@return string
function mhfu.size(ent, size, opts) end

---Calls back.
---@param callback fun(ctx: mhfu.Ctx, value: integer): integer?
function mhfu.on_thing(callback) end

---@alias mhfu.Kind "a"|"b"

---What on_thing passes.
---@class mhfu.Ctx
---@field entity integer
---@field kind mhfu.Kind

---@class mhfu.Big: mhfu.Ctx
---@field extra? integer[] none by default

---@class mhfu.Ctx
---@field late boolean
"""


def test_types_reads_params_returns_classes_and_aliases() -> None:
    read = types(TYPED)
    size = read.functions["size"]
    assert size.params == (
        Typed("ent", "integer", False),
        Typed("size", "number", True),
        Typed("opts", "{size?: number, char?: integer}", False),
    )
    assert size.returns == ("integer|nil", "string")
    callback = read.functions["on_thing"].params[0]
    assert (callback.type, callback.optional) == (
        "fun(ctx: mhfu.Ctx, value: integer): integer?",
        False,
    )
    assert read.aliases == {"mhfu.Kind": '"a"|"b"'}
    assert [field.name for field in read.fields("mhfu.Big")] == ["entity", "kind", "late", "extra"]
    assert read.fields("mhfu.Big")[-1] == Typed("extra", "integer[]", True)


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (TYPED.replace("---@param ent integer\n", ""), "has no @param ent"),
        (TYPED.replace("---@param ent integer", "---@param other integer"), "other is not"),
        (TYPED.replace("---@return string", "---@param ent integer"), "@param ent twice"),
        (TYPED.replace("---@param ent integer", "---@param ent"), "is not `name type`"),
        (TYPED.replace("---@class mhfu.Ctx\n---@field entity", "---@field entity"), "outside"),
        (TYPED.replace("---@class mhfu.Big: mhfu.Ctx", "---@class :"), "is not a class"),
        (TYPED.replace("(ent, size, opts)", "(ent, (size))"), "names only"),
    ],
)
def test_types_rejects(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        types(text)


def test_merge_types_joins_classes() -> None:
    first, second = TYPED.split("---@class mhfu.Big")
    merged = merge_types([types(first), types("---@class mhfu.Big" + second)])
    assert [field.name for field in merged.fields("mhfu.Big")] == [
        "entity",
        "kind",
        "late",
        "extra",
    ]
    with pytest.raises(ValueError, match="size is declared in two"):
        merge_types([types(TYPED), types(TYPED)])
    with pytest.raises(ValueError, match="mhfu.Kind is declared in two"):
        merge_types([types('---@alias mhfu.Kind "a"\n')] * 2)


@pytest.mark.parametrize(
    ("text", "split"),
    [
        ("integer the address", ("integer", "the address")),
        ("fun(ctx: mhfu.Ctx): integer? why", ("fun(ctx: mhfu.Ctx): integer?", "why")),
        ("integer | nil  old", ("integer | nil", "old")),
        ('"a b"|"c" text', ('"a b"|"c"', "text")),
        ("[mhfu.EmCond, integer?]", ("[mhfu.EmCond, integer?]", "")),
    ],
)
def test_split_type(text: str, split: tuple[str, str]) -> None:
    assert split_type(text) == split


def test_alternatives_and_function_types() -> None:
    assert alternatives("mhfu.Move|integer") == ["mhfu.Move", "integer"]
    assert alternatives("integer[]?") == ["integer[]", "nil"]
    assert alternatives("fun(): integer|nil") == ["fun(): integer|nil"]
    assert fun_params("fun(ctx: mhfu.Ctx, value?: integer): integer?") == (
        Typed("ctx", "mhfu.Ctx", False),
        Typed("value", "integer", True),
    )
    assert fun_params("fun()") == ()
    with pytest.raises(ValueError, match="not a function type"):
        fun_params("integer")


def test_every_declared_function_is_typed() -> None:
    texts = [path.read_text(encoding="utf-8") for path in files.declarations()]
    typed = merge_types([types(text) for text in texts])
    assert sorted(typed.functions) == list(merge([parse(text) for text in texts]).funcs)
