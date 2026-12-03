# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from dataclasses import dataclass, field
from typing import Any, Literal

from hypothesis import given
from hypothesis import strategies as st
from mhfu.scenario.codec import decode, encode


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
    class_: str = field(default="", metadata={"key": "class"})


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
    assert read({})[1] == ["x: missing key 'name'"]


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
