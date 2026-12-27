# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from functools import partial

from hypothesis import given
from hypothesis import strategies as st
from mhfu.em.replay import Replay

ANSWERS = st.sampled_from([None, 0, 1, 0.0, -0.0, 1.0])


def walk(key, left, right):
    """Four calls, each to the one the answer before it leads to."""
    told = [key]
    while len(told) < 5:
        told.append((left if told[-1] else right)(len(told), told[-1]))
    return repr(told)


def heard(run, answers):
    """What `run` finds, and the calls it makes of two that share `answers`."""
    calls, left = [], iter(answers)

    def outside(name, *args):
        calls.append((name, *map(repr, args)))
        return next(left)

    return run(partial(outside, "left"), partial(outside, "right")), calls


@given(st.lists(st.tuples(st.integers(0, 1), st.tuples(*[ANSWERS] * 4)), max_size=12))
def test_same_as_unkept(runs):
    kept = Replay()
    for key, answers in runs:
        plain = partial(walk, key)
        assert heard(partial(kept.run, key, plain), answers) == heard(plain, answers)


def test_works_once_per_answers():
    kept, worked = Replay(), []

    def work(ask):
        worked.append(ask())
        return worked[-1]

    def found(*answers):
        return [kept.run("key", work, partial(int, answer)) for answer in answers]

    assert found(2, 3, 2, 3) == [2, 3, 2, 3] and worked == [2, 3]
    kept.forget()
    assert found(2) == [2] and worked == [2, 3, 2]
