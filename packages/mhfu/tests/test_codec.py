# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import dataclass, field, fields
from typing import Any, Literal

from hypothesis import given
from hypothesis import strategies as st
from mhfu.codec import Codec, decode, encode, from_json, key_of, keyed, to_json


@dataclass(frozen=True)
class Inner:
    size: float = 1.0


@dataclass(frozen=True)
class Outer:
    name: str
    count: int = 1
    mode: Literal["a", "b"] = "a"
    pick: int | Literal["max"] | None = None
    tags: list[str] = field(default_factory=list)
    inner: Inner | None = None
    extra: dict[str, int] = field(default_factory=dict)
    anything: Any = None
    class_: str = field(default="", metadata=keyed("class"))
    pair: tuple[int, int] | None = None
    names: tuple[str, ...] = ()
    cache: int = field(default=0, metadata={"stored": False})


@dataclass(frozen=True, kw_only=True)
class Late(Inner):
    need: int


def read(data: object) -> tuple[Outer | None, list[str]]:
    problems: list[str] = []
    return decode(Outer, data, "x", problems), problems


def test_round_trip():
    outer = Outer("n", 2, "b", "max", ["t"], Inner(2.5), {"k": 3}, [1, "s"], "c")
    data = encode(outer)
    assert data["class"] == "c"
    assert read(data) == (outer, [])


def test_defaults_left_out():
    assert encode(Outer("n")) == {"name": "n"}
    assert encode(Outer("n"), defaults=True)["count"] == 1


def test_keys_keep_declaration_order():
    assert list(encode(Late(size=2.0, need=1))) == ["size", "need"]


def test_int_reads_as_float():
    assert decode(Inner, {"size": 2}, "x", []) == Inner(2.0)


def test_each_misfit_is_a_problem():
    value, problems = read(
        {
            "name": 1,
            "count": True,
            "mode": "c",
            "pick": "min",
            "tags": "t",
            "inner": 3,
            "extra": {"k": "v"},
            "stray": 0,
        }
    )
    assert value is None
    text = "\n".join(problems)
    for part in (
        "name: expected str",
        "count: expected int",
        "mode: 'c' is none",
        "pick: 'min' fits none",
        "tags: expected a list",
        "inner:",
        "extra.k",
        "unknown key 'stray'",
    ):
        assert part in text


def test_missing_required_key():
    assert read({})[1] == ["x.name: missing key"]


def test_path_names_the_key():
    assert read({"name": "n", "class": 3})[1] == ["x.class: expected str, got int 3"]
    assert read({"name": "n", "class_": ""})[1] == ["x: unknown key 'class_'"]


def test_bool_is_no_int():
    assert read({"name": "n", "pick": True})[1] == ["x.pick: True fits none of int, 'max'"]


def test_list_item_and_table_shape():
    assert "x.tags[1]" in "\n".join(read({"name": "n", "tags": ["a", 2]})[1])
    assert "expected a table" in "\n".join(read({"name": "n", "extra": []})[1])
    assert "expected a table" in read([])[1][0]


@given(
    st.text(max_size=5),
    st.integers(-5, 5),
    st.sampled_from(["a", "b"]),
    st.lists(st.text(max_size=3), max_size=3),
)
def test_round_trip_property(name, count, mode, tags):
    outer = Outer(name, count, mode, None, tags)
    assert read(encode(outer)) == (outer, [])


def test_keyed_is_the_key_of_the_field():
    assert [key_of(item) for item in fields(Outer) if item.name == "class_"] == ["class"]


def test_tuples_are_lists_of_their_length():
    outer = Outer("n", pair=(1, 2), names=("a", "b"))
    data = encode(outer)
    assert data == {"name": "n", "pair": [1, 2], "names": ["a", "b"]}
    assert read(data) == (outer, [])


def test_tuple_misfits_name_the_position():
    assert read({"name": "n", "pair": [1]})[1] == ["x.pair: expected 2 values, got [1]"]
    assert "x.pair[1]: expected int" in "\n".join(read({"name": "n", "pair": [1, "s"]})[1])
    assert "x.names[0]: expected str" in "\n".join(read({"name": "n", "names": [3]})[1])
    assert read({"name": "n", "names": "ab"})[1] == ["x.names: expected a list, got str"]


def test_an_unstored_field_is_not_data():
    assert encode(Outer("n", cache=4)) == {"name": "n"}
    assert read({"name": "n", "cache": 1})[1] == ["x: unknown key 'cache'"]


def test_no_path_for_the_root_reads_by_key():
    problems: list[str] = []
    decode(Outer, {}, "", problems)
    assert problems == ["name: missing key"]


def test_hooks_reshape_the_data_either_way():
    def shorthand(value):
        return {"size": value} if isinstance(value, int) else value

    def flat(table):
        return {"size": table["size"], "kind": "inner"}

    codec = Codec(read={Inner: shorthand}, write={Inner: flat})
    problems: list[str] = []
    assert codec.decode(Inner, 3, "x", problems) == Inner(3.0)
    assert codec.encode(Inner(3.0), defaults=True) == {"size": 3.0, "kind": "inner"}
    assert decode(Inner, 3, "x", problems) is None
    assert problems == ["x: expected a table, got int"]


def test_a_union_names_generic_members_whole():
    @dataclass
    class Either:
        value: tuple[int, int] | list[str]

    problems: list[str] = []
    decode(Either, {"value": 3}, "x", problems)
    assert problems == ["x.value: 3 fits none of tuple[int, int], list[str]"]


def test_json_round_trip_and_its_problems():
    text = to_json(Inner(3.0))
    assert text.endswith("\n") and text.startswith('{\n  "size": 3.0')
    problems: list[str] = []
    assert from_json(Inner, text, "x", problems) == Inner(3.0) and not problems
    assert from_json(Inner, "{", "x", problems) is None
    assert problems[0].startswith("x: not JSON: ")
    assert from_json(Inner, '{"size": "big"}', "y", problems) is None
    assert len(problems) == 2 and problems[1].startswith("y.size")
