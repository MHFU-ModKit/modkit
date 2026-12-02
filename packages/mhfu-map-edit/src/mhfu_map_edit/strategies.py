# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Hypothesis strategies that build map documents, kept small.

Needs the `strategies` extra. A document a strategy draws has no folder: every stage has edits (a
save writes no other), and stages that share a list share one object."""

from typing import Any

from hypothesis import strategies as st
from mhfu import files
from mhfu.points import KINDS, Point

from mhfu_map_edit.document import MapDocument

__all__ = ["documents", "points", "stage_ops"]

Operation = dict[str, Any]

_NUMBER = st.floats(-1e5, 1e5, allow_nan=False)
_NAME = st.from_regex(r"[a-z][a-z0-9_]{0,7}", fullmatch=True)
_VEC3 = st.tuples(_NUMBER, _NUMBER, _NUMBER)
_BYTES = st.lists(st.integers(0, 255), min_size=4, max_size=4)
_MAP_KEYS = frozenset({"name", "row", "description"})


@st.composite
def stage_ops(draw: st.DrawFn) -> list[Operation]:
    """An edit list of mesh, collision and texture ops, each with the keys its kind takes."""
    vec = st.lists(_NUMBER, min_size=3, max_size=3)
    ops: list[st.SearchStrategy[Operation]] = [
        st.fixed_dictionaries(
            {
                "op": st.just("transform"),
                "sub": st.sampled_from([0, 2]),
                "group": st.integers(0, 9),
            },
            optional={
                "vertices": st.lists(st.integers(0, 99), max_size=4),
                "by": vec,
                "scale": vec,
            },
        ),
        st.fixed_dictionaries(
            {"op": st.just("move"), "group": st.none() | st.integers(0, 9), "by": vec},
            optional={"box": st.lists(_NUMBER, min_size=6, max_size=6), "solid": st.booleans()},
        ),
        st.fixed_dictionaries(
            {"op": st.just("material"), "mat": st.integers(0, 20), "rgba": _BYTES},
            optional={"texture": st.integers(0, 255)},
        ),
        st.fixed_dictionaries(
            {"op": st.just("collision"), "chunk": st.none() | st.integers(0, 40)},
            optional={
                "tri": st.integers(0, 90),
                "delete": st.booleans(),
                "flags": st.integers(0, 0xFF),
            },
        ),
        st.fixed_dictionaries({"op": st.just("texture"), "slot": st.integers(0, 40)}),
    ]
    return draw(st.lists(st.one_of(ops), min_size=1, max_size=3))


@st.composite
def points(draw: st.DrawFn) -> Point:
    """A point `Point.check` accepts: a climb has a heading, no other kind has."""
    kind = draw(st.sampled_from(KINDS))
    return Point(
        draw(_NAME),
        draw(st.sampled_from(sorted(files.STAGES))),
        draw(_VEC3),
        kind,
        draw(_NUMBER) if kind == "climb" else None,
        draw(st.text(max_size=12)),
    )


@st.composite
def documents(draw: st.DrawFn) -> MapDocument:
    """A document with stages (some sharing an edit list), points and extra `[map]` keys."""
    extra = draw(
        st.dictionaries(
            _NAME.filter(lambda key: key not in _MAP_KEYS),
            st.text(max_size=8) | st.integers(-9, 9) | st.booleans() | _NUMBER,
            max_size=2,
        )
    )
    doc = MapDocument(
        draw(_NAME), draw(st.none() | st.integers(0, 40)), None, draw(st.text(max_size=12)), extra
    )
    lists: dict[str, list[Operation]] = {}
    for number in draw(st.lists(st.integers(0, 300), unique=True, max_size=3)):
        file = draw(st.none() | st.sampled_from(["night.json", "twin.json"]))
        name = file or f"st{number:03d}.json"
        if name not in lists:
            lists[name] = draw(stage_ops())
        doc.ensure_stage(number, name, lists[name])
    for point in draw(st.lists(points(), unique_by=lambda point: point.name, max_size=3)):
        doc.put_point(point)
    return doc
