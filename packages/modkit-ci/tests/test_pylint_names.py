# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The pylint checks for parameters invalid-name skips."""

from __future__ import annotations

import re

import astroid
from modkit_ci.pylint_names import SkippedArgumentNames
from pylint.testutils import CheckerTestCase, MessageTest

SOURCE = """
class Base:
    def __init__(self, workspace): ...
    def run(self, value): ...

class Child(Base):
    def __init__(self, {init}): ...  #@
    def run(self, {run}): ...  #@
    def own(self, ws): ...  #@
"""


class TestSkippedArgumentNames(CheckerTestCase):
    CHECKER_CLASS = SkippedArgumentNames
    CONFIG = {
        "argument_rgx": re.compile(r"^_*[^\W_]\w\w+$"),
        "good_names": ["_"],
        "good_names_rgxs": [re.compile("^x$")],
    }

    def _nodes(self, init: str, run: str) -> list[astroid.nodes.FunctionDef]:
        return list(astroid.extract_node(SOURCE.format(init=init, run=run)))

    def test_short_override_arguments_flagged(self) -> None:
        init, run, own = self._nodes("ws", "v")
        expected = [
            MessageTest("override-argument-name", node=init.args.args[1], args=("ws", "__init__")),
        ]
        with self.assertAddsMessages(*expected, ignore_position=True):
            self.checker.visit_functiondef(init)
        with self.assertAddsMessages(
            MessageTest("override-argument-name", node=run.args.args[1], args=("v", "run")),
            ignore_position=True,
        ):
            self.checker.visit_functiondef(run)
        with self.assertNoMessages():
            self.checker.visit_functiondef(own)  # not an override: invalid-name's case

    def test_descriptive_and_allowed_names_pass(self) -> None:
        init, run, _ = self._nodes("workspace", "x")
        with self.assertNoMessages():
            self.checker.visit_functiondef(init)
            self.checker.visit_functiondef(run)

    def test_lambda_arguments(self) -> None:
        short, descriptive = astroid.extract_node("lambda v: v  #@\nlambda value, x: value  #@")
        with self.assertAddsMessages(
            MessageTest("lambda-argument-name", node=short.args.args[0], args=("v",)),
            ignore_position=True,
        ):
            self.checker.visit_lambda(short)
        with self.assertNoMessages():
            self.checker.visit_lambda(descriptive)

    def test_variadic_arguments(self) -> None:
        short, descriptive = astroid.extract_node(
            "def short(*a, **kw): ...  #@\nlambda *args, **kwargs: args  #@"
        )
        with self.assertAddsMessages(
            MessageTest("variadic-argument-name", node=short.args.vararg_node, args=("a",)),
            MessageTest("variadic-argument-name", node=short.args.kwarg_node, args=("kw",)),
            ignore_position=True,
        ):
            self.checker.visit_functiondef(short)
        with self.assertNoMessages():
            self.checker.visit_lambda(descriptive)
