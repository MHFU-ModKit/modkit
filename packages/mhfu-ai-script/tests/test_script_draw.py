# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_ai_script import draw, edit, ir


def pick(weights, *inside):
    """A pick of `weights`, the first branch opening with `inside`."""
    return edit.random(
        [(weight, list(inside) * (index == 0)) for index, weight in enumerate(weights)]
    )


@pytest.mark.parametrize(
    ("weights", "low", "high", "want"),
    [
        ([5, 27], 0, 32, [range(5), range(5, 32)]),
        ([5, 27], 0, 8, [range(5), range(5, 8)]),
        ([5, 27], 8, 16, [range(0), range(8, 16)]),
        (
            [8, 0, 8],
            0,
            32,
            [range(8), range(0), range(8, 32)],
        ),  # a 0 is skipped, the last takes the rest
        ([4, 255, 4], 0, 32, [range(4), range(4, 32), range(0)]),
    ],
)
def test_spans(weights, low, high, want):
    assert draw.spans(weights, low, high) == want
    assert [draw.take(weights, position) for position in range(low, high)] == [
        index for index, span in enumerate(want) for _ in span
    ]


def test_nested_randoms_see_their_branch():
    leaf = pick([16, 16])
    mid = pick([8, 24], leaf)
    top = pick([16, 16], mid)
    assert draw.nested([top]) == {id(mid): range(16), id(leaf): range(8)}


def test_a_random_not_first_in_its_branch_is_not_nested():
    inner = pick([16, 16])
    top = pick([16, 16], edit.insn("nop"), inner)
    assert draw.nested([top]) == {}
    assert draw.nested([edit.random([(16, []), (16, [])]), inner]) == {}


def test_a_branch_no_draw_reaches_holds_no_nested_random():
    inner = pick([16, 16])
    assert draw.nested([edit.random([(0, [inner]), (32, [])])]) == {}


def test_a_shifted_random_is_not_a_parent():
    inner = pick([16, 16])
    shifted = edit.random([(16, [inner]), (16, [])], shift=2)
    assert draw.nested([shifted]) == {}


@pytest.mark.parametrize(
    ("weights", "whole", "want"),
    [
        ([25] * 4, 100, [8] * 4),
        ([24, 13, 6, 17, 8, 6, 16, 10], 100, [8, 4, 2, 5, 3, 2, 5, 3]),
        ([10], 100, [3]),
        ([0, 100], 100, [0, 32]),
        ([1, 99], 100, [1, 31]),
        ([1, 2, 3, 4], 10, [3, 6, 10, 13]),
        ([5, 5], 0, [16, 16]),
        ([0, 0], 0, [0, 0]),
    ],
)
def test_shares(weights, whole, want):
    assert draw.shares(weights, whole)[0] == want


@pytest.mark.parametrize(
    ("weights", "total", "want"),
    [([8, 8, 16], 20, [5, 5, 10]), ([1, 30], 2, [1, 1]), ([1, 1, 30], 2, [0, 0, 2])],
)
def test_shares_of_a_part(weights, total, want):
    assert draw.shares(weights, total=total)[0] == want


def test_shares_name_what_is_raised():
    assert draw.shares([1, 99], 100)[1] == [0]


def test_the_layout_gives_each_group_its_band():
    assert draw.layout([[3, 2], [4], [1, 5]]) == [(5, [3, 29]), (4, [32]), (6, [10, 22])]


def test_leaves_see_through_a_branch_that_is_a_random():
    split = edit.random([(20, [pick([6, 26])]), (12, [edit.insn("nop"), pick([16, 16])])])
    inner = split.arms[0].body[0]
    for number, arm in enumerate([*split.arms, *inner.arms]):
        arm.id = f"a{number}"
    assert draw.leaves(split) == {"a2": 6, "a3": 14, "a1": 12}


def test_a_branch_gives_way_to_a_plain_random_only():
    labelled = pick([6, 26])
    labelled.arms[0].args["weight"] = ir.Sym("x")
    for split in (
        edit.random([(20, [pick([6, 26])]), (12, [])], shift=5),
        edit.random([(20, [labelled]), (12, [])]),
    ):
        for number, arm in enumerate(split.arms):
            arm.id = f"a{number}"
        assert draw.leaves(split) == {"a0": 20, "a1": 12}


def test_leaves_of_a_branch_no_draw_reaches():
    split = edit.random([(0, [pick([16, 16])]), (32, [])])
    for number, arm in enumerate([*split.arms, *split.arms[0].body[0].arms]):
        arm.id = f"a{number}"
    assert draw.leaves(split) == {"a2": 0, "a3": 0, "a1": 32}
