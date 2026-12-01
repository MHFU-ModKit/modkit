# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_sim.declarations import examples, merge, parse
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
