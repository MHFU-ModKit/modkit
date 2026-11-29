# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""pylint plugin: the argument naming rule where invalid-name skips it."""

from __future__ import annotations

from astroid import nodes
from pylint.checkers import BaseChecker, utils
from pylint.lint import PyLinter


class SkippedArgumentNames(BaseChecker):
    """`argument-rgx` and `good-names` applied to the parameters invalid-name never checks."""

    name = "skipped-argument-names"
    msgs = {
        "C9101": (
            'Argument name "%s" of overriding method "%s" doesn\'t conform to argument-rgx',
            "override-argument-name",
            "invalid-name skips a method that overrides a base method (every `__init__` of a Qt "
            "subclass); its parameters still say what they hold.",
        ),
        "C9102": (
            'Lambda argument name "%s" doesn\'t conform to argument-rgx',
            "lambda-argument-name",
            "invalid-name never checks lambda parameters; they still say what they hold.",
        ),
        "C9103": (
            'Variadic argument name "%s" doesn\'t conform to argument-rgx',
            "variadic-argument-name",
            "invalid-name never checks `*args` and `**kwargs`; they still say what they hold.",
        ),
    }

    def _bad(self, name: str) -> bool:
        config = self.linter.config
        if config.argument_rgx is None or name in config.good_names:
            return False
        if any(rgx.match(name) for rgx in config.good_names_rgxs):
            return False
        return not config.argument_rgx.match(name)

    def _check(self, arguments: nodes.Arguments, message: str, *context: str) -> None:
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
            if self._bad(argument.name):
                self.add_message(message, node=argument, args=(argument.name, *context))

    def _check_variadic(self, arguments: nodes.Arguments) -> None:
        for variadic in (arguments.vararg_node, arguments.kwarg_node):
            if variadic is not None and self._bad(variadic.name):
                self.add_message("variadic-argument-name", node=variadic, args=(variadic.name,))

    @utils.only_required_for_messages("override-argument-name", "variadic-argument-name")
    def visit_functiondef(self, node: nodes.FunctionDef) -> None:
        if node.is_method() and utils.overrides_a_method(node.parent.frame(), node.name):
            self._check(node.args, "override-argument-name", node.name)
        self._check_variadic(node.args)

    visit_asyncfunctiondef = visit_functiondef

    @utils.only_required_for_messages("lambda-argument-name", "variadic-argument-name")
    def visit_lambda(self, node: nodes.Lambda) -> None:
        self._check(node.args, "lambda-argument-name")
        self._check_variadic(node.args)


def register(linter: PyLinter) -> None:
    linter.register_checker(SkippedArgumentNames(linter))
